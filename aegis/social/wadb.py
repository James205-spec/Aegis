"""WhatsApp-Chats direkt aus der Datenbank der offiziellen WhatsApp-App lesen – nur lesen, nie schreiben.

Fundorte mit derselben Datenbank (``ChatStorage.sqlite``, Core Data, Tabellen ``ZWA…``):

* **WhatsApp für Mac** (die offizielle App aus dem App Store bzw. von whatsapp.com) legt sie unverschlüsselt in
  ``~/Library/Group Containers/group.net.whatsapp.WhatsApp.shared/`` ab. Die App ist ein verknüpftes Gerät
  des Telefons und bekommt alle neuen Nachrichten in Echtzeit – Ægis liest sie von dort alle paar Minuten.
* **iPhone-Backup im Finder** (unverschlüsselt): ``~/Library/Application Support/MobileSync/Backup/<Gerät>/``.
  Die Datei liegt dort unter ihrem SHA-1-Namen; ``Manifest.db`` verrät, welcher es ist. Unter Windows legen die
  App „Apple-Geräte“ und iTunes dieselben Backups an (``%USERPROFILE%\\Apple\\MobileSync\\Backup`` bzw.
  ``%APPDATA%\\Apple Computer\\MobileSync\\Backup``) – die liest Ægis genauso.

**WhatsApp für Windows** (Microsoft Store, Paket ``5319275A.WhatsAppDesktop_…``, die Beta und die alte Installation
unter ``%APPDATA%\\WhatsApp``) findet Ægis ebenfalls selbst. Ehrlich: Diese App speichert die Chats verschlüsselt
(eigene verschlüsselte Datenbanken bzw. der verschlüsselte Speicher von WhatsApp Web). Ægis umgeht diese
Verschlüsselung nicht. Findet Ægis dort doch eine lesbare Datenbank im bekannten Format, gleicht es sie wie auf dem
Mac ab; sonst sagt Ægis genau das und schlägt iPhone-Backup oder Eingangsordner vor (siehe :func:`inspect_windows`).

Ægis verbindet sich dabei nie mit WhatsApp und nutzt kein Protokoll von WhatsApp. Gelesen wird eine Kopie
(Momentaufnahme mit WAL-Datei in einem privaten Temp-Ordner), die danach sofort gelöscht wird – so stört Ægis die
laufende WhatsApp-App nicht und liest trotzdem auch die letzten, noch nicht zurückgeschriebenen Nachrichten.
"""
from __future__ import annotations

import contextlib
import hashlib
import os
import plistlib
import shutil
import sqlite3
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path

from . import parser

APPLE_EPOCH = 978307200                    # 2001-01-01 UTC in Unix-Sekunden
GROUP_ID = "group.net.whatsapp.WhatsApp.shared"
BACKUP_DOMAIN = f"AppDomainGroup-{GROUP_ID}"
DB_NAME = "ChatStorage.sqlite"
MAX_MEDIA_FILE = parser.MAX_MEDIA_FILE

# ZWAMESSAGE.ZMESSAGETYPE → Art in Ægis (wie beim Export). 6 = Systemhinweis, wird übersprungen.
MESSAGE_KINDS = {0: "text", 1: "bild", 2: "video", 3: "audio", 4: "kontakt", 5: "standort", 7: "text",
                 8: "dokument", 10: "anruf", 11: "gif", 13: "gif", 14: "geloescht", 15: "sticker", 46: "umfrage"}
SKIP_TYPES = {6}


class WaDbError(Exception):
    """Fehler mit verständlicher Meldung."""


def mac_container() -> Path:
    return Path.home() / "Library" / "Group Containers" / GROUP_ID


def backup_root() -> Path:
    return Path.home() / "Library" / "Application Support" / "MobileSync" / "Backup"


def _env_dir(name: str, fallback: Path | None = None) -> Path | None:
    value = os.environ.get(name, "").strip()
    return Path(value) if value else fallback


def backup_roots() -> list[Path]:
    """Alle üblichen Orte für iPhone-Backups: Finder (Mac), Apple-Geräte/iTunes aus dem Store, klassisches iTunes."""
    roots = [backup_root()]
    profile = _env_dir("USERPROFILE", Path.home())
    roaming = _env_dir("APPDATA")
    if profile:
        roots.append(profile / "Apple" / "MobileSync" / "Backup")
    if roaming:
        roots.append(roaming / "Apple Computer" / "MobileSync" / "Backup")
    out: list[Path] = []
    for root in roots:
        if root not in out:
            out.append(root)
    return out


def is_windows() -> bool:
    return os.name == "nt"


# --- WhatsApp für Windows --------------------------------------------------------------------
# Paketnamen im Microsoft Store: die normale App und die Beta (beide vom Herausgeber 5319275A = WhatsApp Inc.)
WINDOWS_PACKAGES = {"5319275A.WhatsAppDesktop_": "Microsoft Store", "5319275A.51895FA4EA97F_": "Beta"}
SQLITE_MAGIC = b"SQLite format 3\x00"
_DB_SUFFIXES = {".db", ".sqlite", ".sqlite3"}
_SKIP_DIRS = {"cache", "code cache", "gpucache", "dawncache", "grshadercache", "shadercache", "crashpad", "logs",
              "service worker", "tempstate", "ac", "blob_storage"}


def windows_roots() -> list[tuple[str, Path]]:
    """Ordner von WhatsApp für Windows auf diesem PC: Store-App, Beta, alte Installation (ohne etwas zu lesen)."""
    found: list[tuple[str, Path]] = []
    local = _env_dir("LOCALAPPDATA")
    roaming = _env_dir("APPDATA")
    packages = local / "Packages" if local else None
    with contextlib.suppress(OSError):
        if packages and packages.is_dir():
            for folder in sorted(packages.iterdir()):
                for prefix, variant in WINDOWS_PACKAGES.items():
                    if folder.name.startswith(prefix) and folder.is_dir():
                        found.append((variant, folder))
    with contextlib.suppress(OSError):
        if roaming and (roaming / "WhatsApp").is_dir():
            found.append(("alte Installation", roaming / "WhatsApp"))
    return found


def _windows_label(variant: str) -> str:
    return "WhatsApp für Windows" + (f" ({variant})" if variant else "")


def _walk_files(root: Path, depth: int = 7, limit: int = 4000):
    """Dateien unter ``root`` (ohne Cache-Ordner), begrenzt – die Ordner von WhatsApp können groß werden."""
    stack = [(root, 0)]
    seen = 0
    while stack:
        folder, level = stack.pop()
        try:
            entries = list(os.scandir(folder))
        except OSError:
            continue
        for entry in entries:
            seen += 1
            if seen > limit:
                return
            try:
                if entry.is_dir(follow_symlinks=False):
                    if level < depth and entry.name.lower() not in _SKIP_DIRS:
                        stack.append((Path(entry.path), level + 1))
                elif entry.is_file(follow_symlinks=False):
                    yield Path(entry.path)
            except OSError:
                continue


_probes: dict[tuple, bool] = {}


def _has_message_tables(path: Path) -> bool:
    """Ist eine (unverschlüsselte) SQLite-Datei eine WhatsApp-Datenbank im bekannten Format? Liest eine Kopie
    (gemerkt je Größe und Änderungszeit, damit das Öffnen der Seite nicht jedes Mal kopiert)."""
    try:
        info = path.stat()
    except OSError:
        return False
    key = (str(path), info.st_size, info.st_mtime_ns)
    if key not in _probes:
        if len(_probes) > 256:
            _probes.clear()
        _probes[key] = _probe(path)
    return _probes[key]


def _probe(path: Path) -> bool:
    folder = tempfile.mkdtemp(prefix="aegis-wa-pruef-")
    try:
        target = Path(folder) / "probe.sqlite"
        shutil.copyfile(path, target)
        with contextlib.closing(sqlite3.connect(f"file:{target}?mode=ro", uri=True)) as conn:
            tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
        return {"ZWAMESSAGE", "ZWACHATSESSION"} <= tables
    except (OSError, sqlite3.DatabaseError):
        return False
    finally:
        shutil.rmtree(folder, ignore_errors=True)


def inspect_windows(root: Path) -> dict:
    """Schaut in den Ordner von WhatsApp für Windows und sagt ehrlich, ob Ægis die Chats lesen kann.

    Ergebnis ``state``: ``lesbar`` (Datenbank im bekannten Format gefunden, ``database`` ist ihr Pfad),
    ``verschluesselt`` (Datenbanken ohne SQLite-Kopf – verschlüsselt), ``webspeicher`` (Chats im verschlüsselten
    Speicher von WhatsApp Web/WebView2), ``leer`` (noch keine Chats – App nicht verknüpft) oder ``gesperrt``."""
    encrypted: list[str] = []
    plain: list[str] = []
    web = False
    try:
        for path in _walk_files(root):
            lower = [part.lower() for part in path.parts]
            if any(part.endswith(".indexeddb.leveldb") for part in lower) or "ebwebview" in lower:
                web = True
                continue
            if path.suffix.lower() not in _DB_SUFFIXES:
                continue
            try:
                if path.stat().st_size < 512:
                    continue
                with path.open("rb") as handle:
                    head = handle.read(16)
            except PermissionError:
                encrypted.append(path.name)  # gesperrt oder geschützt – lesen geht so oder so nicht
                continue
            except OSError:
                continue
            if head == SQLITE_MAGIC:
                if _has_message_tables(path):
                    return {"state": "lesbar", "database": str(path), "reason": ""}
                plain.append(path.name)
            else:
                encrypted.append(path.name)
    except PermissionError:
        return {"state": "gesperrt", "database": None, "reason": windows_permission_hint()}
    if encrypted:
        names = ", ".join(sorted(set(encrypted))[:4])
        return {"state": "verschluesselt", "database": None, "files": sorted(set(encrypted))[:12],
                "reason": f"WhatsApp für Windows ist installiert, speichert die Chats aber verschlüsselt ({names}). "
                          "Den Schlüssel gibt WhatsApp nicht heraus, und Ægis umgeht diese Verschlüsselung nicht."}
    if web:
        return {"state": "webspeicher", "database": None,
                "reason": "WhatsApp für Windows ist installiert. Diese Version speichert die Chats wie WhatsApp Web im "
                          "verschlüsselten Speicher des eingebauten Browsers – Ægis kann sie dort nicht lesen und umgeht "
                          "die Verschlüsselung nicht."}
    return {"state": "leer", "database": None,
            "reason": "WhatsApp für Windows ist installiert, hat aber noch keine Chats gespeichert. Ist die App schon mit "
                      "dem Telefon verknüpft?" + (f" (Nur Einstellungsdateien gefunden: {', '.join(plain[:3])}.)" if plain else "")}


WINDOWS_FALLBACK = ("So kommen Ihre Chats trotzdem automatisch in Ægis: ein unverschlüsseltes iPhone-Backup über die "
                    "App „Apple-Geräte“ bzw. iTunes auf diesem PC (Ægis findet es selbst), Exporte in den Eingangsordner "
                    "(z. B. per „Chat exportieren“ in iCloud Drive oder OneDrive) oder der Abgleich auf dem Mac – was der "
                    "Mac übernimmt, kommt über den Pi auch hierher.")


def wall(apple_ts: float | None) -> float | None:
    """Core-Data-Zeit → Wanduhr-Sekunden (Ortszeit als UTC), wie bei den Exporten."""
    if not apple_ts:
        return None
    unix = float(apple_ts) + APPLE_EPOCH
    try:
        offset = time.localtime(unix).tm_gmtoff or 0
    except (OverflowError, OSError, ValueError):
        return None
    return unix + offset


def phone_of(jid: str) -> str:
    """„4917612345678@s.whatsapp.net“ → „+4917612345678“ (nur echte Nummern, nicht @lid)."""
    user, _, host = (jid or "").partition("@")
    return f"+{user}" if host == "s.whatsapp.net" and user.isdigit() else ""


def chat_kind(jid: str) -> str | None:
    """einzel | gruppe | None (Status, Broadcast-Listen, Kanäle – nicht übernehmen)."""
    host = (jid or "").partition("@")[2]
    if host in ("s.whatsapp.net", "lid", "c.us"):
        return "einzel"
    if host == "g.us":
        return "gruppe"
    return None


# --- Fundorte ----------------------------------------------------------------------------
@dataclass
class Location:
    kind: str           # mac | iphone | windows
    path: Path          # Ordner (Group Container bzw. Backup) oder direkt die Datenbankdatei (.sqlite/.db)
    label: str = ""

    def database(self) -> Path:
        if self.kind == "iphone":
            return self._backup_file(DB_NAME)
        return self.path if self.path.suffix.lower() in _DB_SUFFIXES else self.path / DB_NAME

    def media(self, relative: str) -> Path | None:
        """Datei zu ``ZMEDIALOCALPATH`` – nur innerhalb des Fundorts."""
        relative = (relative or "").lstrip("/")
        if not relative or ".." in Path(relative).parts:
            return None
        if self.kind == "iphone":
            for candidate in (relative, f"Message/{relative}"):
                with contextlib.suppress(WaDbError):
                    return self._backup_file(candidate)
            return None
        base = self.path.parent if self.path.suffix.lower() in _DB_SUFFIXES else self.path
        for candidate in (base / relative, base / "Message" / relative):
            if candidate.is_file():
                return candidate
        return None

    def _backup_file(self, relative: str) -> Path:
        file_id = hashlib.sha1(f"{BACKUP_DOMAIN}-{relative}".encode()).hexdigest()
        target = self.path / file_id[:2] / file_id
        if target.is_file():
            return target
        manifest = self.path / "Manifest.db"
        if manifest.is_file():
            with contextlib.closing(sqlite3.connect(f"file:{manifest}?mode=ro", uri=True)) as conn:
                row = conn.execute("SELECT fileID FROM Files WHERE domain = ? AND relativePath = ?",
                                   (BACKUP_DOMAIN, relative)).fetchone()
            if row:
                target = self.path / row[0][:2] / row[0]
                if target.is_file():
                    return target
        raise WaDbError(f"Im iPhone-Backup fehlt {relative}.")


def backup_encrypted(path: Path) -> bool:
    try:
        with (path / "Manifest.plist").open("rb") as handle:
            return bool(plistlib.load(handle).get("IsEncrypted"))
    except (OSError, plistlib.InvalidFileException, ValueError):
        return False


def _backup_label(path: Path) -> str:
    try:
        with (path / "Info.plist").open("rb") as handle:
            info = plistlib.load(handle)
        name = info.get("Device Name") or info.get("Display Name") or "iPhone"
        date = info.get("Last Backup Date")
        return f"{name}" + (f", Backup vom {date:%d.%m.%Y %H:%M}" if date else "")
    except (OSError, plistlib.InvalidFileException, ValueError, AttributeError):
        return f"iPhone-Backup {path.name[:8]}"


def resolve(kind: str, path: str) -> Location:
    """Prüft einen angegebenen Pfad und liefert den Fundort – mit klaren Meldungen, was fehlt."""
    if kind == "windows":
        return _resolve_windows(path)
    raw = Path(os.path.expandvars(os.path.expanduser(path.strip()))) if path.strip() else (mac_container() if kind == "mac" else None)
    if raw is None:
        raise WaDbError("Bitte den Ordner des iPhone-Backups angeben.")
    try:
        exists = raw.exists()
    except PermissionError as exc:
        raise WaDbError(permission_hint()) from exc
    if not exists:
        if kind == "mac":
            raise WaDbError("WhatsApp für Mac wurde auf diesem Rechner nicht gefunden. Installieren Sie die offizielle App "
                            "(App Store oder whatsapp.com/download), verknüpfen Sie sie mit Ihrem Telefon und warten Sie, "
                            "bis die Chats geladen sind.")
        raise WaDbError(f"Der Ordner „{raw}“ existiert nicht.")
    if kind == "iphone":
        if not (raw / "Manifest.db").is_file():
            raise WaDbError("Das ist kein iPhone-Backup-Ordner (Manifest.db fehlt).")
        if backup_encrypted(raw):
            raise WaDbError("Dieses iPhone-Backup ist verschlüsselt. Ægis liest nur unverschlüsselte Backups – "
                            + ("schalten Sie in „Apple-Geräte“ bzw. iTunes „Lokales Backup verschlüsseln“ aus und sichern "
                               "Sie neu, oder nutzen Sie den Eingangsordner." if is_windows() else
                               "nutzen Sie stattdessen WhatsApp für Mac."))
        location = Location("iphone", raw, _backup_label(raw))
    else:
        location = Location("mac", raw, "WhatsApp für Mac")
    try:
        database = location.database()
        if not database.is_file():
            raise WaDbError("In diesem Ordner liegt keine WhatsApp-Datenbank (ChatStorage.sqlite). Ist WhatsApp für Mac "
                            "schon mit dem Telefon verknüpft?")
        with database.open("rb"):
            pass
    except PermissionError as exc:
        raise WaDbError(permission_hint()) from exc
    return location


def _resolve_windows(path: str) -> Location:
    if path.strip():
        raw = Path(os.path.expandvars(os.path.expanduser(path.strip())))
        if not raw.exists():
            raise WaDbError(f"Der Ordner „{raw}“ existiert nicht.")
        if raw.is_file():
            try:
                with raw.open("rb") as handle:
                    plain = handle.read(16) == SQLITE_MAGIC
            except PermissionError as exc:
                raise WaDbError(windows_permission_hint()) from exc
            if raw.suffix.lower() in _DB_SUFFIXES and plain:
                return Location("windows", raw, "WhatsApp für Windows")  # Tabellen prüft snapshot()
            raise WaDbError("Diese Datei ist keine lesbare WhatsApp-Datenbank (verschlüsselt oder anderes Format). "
                            + WINDOWS_FALLBACK)
        variant = next((v for prefix, v in WINDOWS_PACKAGES.items() if raw.name.startswith(prefix)), "")
        roots = [(variant, raw)]
    else:
        roots = windows_roots()
        if not roots:
            raise WaDbError("WhatsApp für Windows wurde auf diesem PC nicht gefunden (weder die App aus dem Microsoft "
                            "Store noch eine ältere Installation). " + WINDOWS_FALLBACK)
    reasons = []
    for variant, root in roots:
        info = inspect_windows(root)
        if info["state"] == "lesbar":
            return Location("windows", Path(info["database"]), _windows_label(variant))
        reasons.append(info["reason"])
    raise WaDbError(f"{reasons[0]} {WINDOWS_FALLBACK}")


def windows_permission_hint() -> str:
    return ("Windows hat den Zugriff auf die Daten von WhatsApp verweigert (die Datei ist gesperrt, solange WhatsApp sie "
            "schreibt). Ægis versucht es beim nächsten Abgleich noch einmal.")


def permission_hint() -> str:
    if is_windows():
        return windows_permission_hint()
    return ("macOS hat den Zugriff auf die Daten von WhatsApp verweigert. Öffnen Sie Systemeinstellungen → Datenschutz & "
            "Sicherheit → Festplattenvollzugriff und schalten Sie Ægis ein (oder bestätigen Sie die Frage „Ægis möchte auf "
            "Daten anderer Apps zugreifen“). Danach Ægis neu starten.")


def discover() -> list[dict]:
    """Fundorte auf diesem Rechner: WhatsApp für Mac, WhatsApp für Windows (mit ehrlichem Lesbar-Befund) und
    iPhone-Backups (Finder, Apple-Geräte, iTunes). Liest keine Nachrichten."""
    found: list[dict] = []
    container = mac_container()
    with contextlib.suppress(OSError):
        if (container / DB_NAME).exists():
            found.append({"kind": "mac", "path": str(container), "label": "WhatsApp für Mac"})
    for variant, root in windows_roots():
        info = inspect_windows(root)
        found.append({"kind": "windows", "path": str(root), "label": _windows_label(variant),
                      "readable": info["state"] == "lesbar", "status": info["state"], "reason": info["reason"],
                      "fallback": "" if info["state"] == "lesbar" else WINDOWS_FALLBACK})
    backups: list[Path] = []
    for root in backup_roots():
        with contextlib.suppress(OSError):
            if root.is_dir():
                backups += [f for f in root.iterdir() if (f / "Manifest.db").is_file()]
    with contextlib.suppress(OSError):
        for folder in sorted(backups, key=lambda p: -p.stat().st_mtime)[:6]:
            found.append({"kind": "iphone", "path": str(folder), "label": _backup_label(folder),
                          "encrypted": backup_encrypted(folder)})
    return found


def cloud_folders() -> list[dict]:
    """Cloud-Ordner auf diesem Rechner, in die das Telefon Exporte legen kann (Vorschläge für den Eingangsordner)."""
    out: list[dict] = []
    profile = _env_dir("USERPROFILE", Path.home())
    candidates = [("iCloud Drive", profile / "iCloudDrive" if profile else None),
                  ("iCloud Drive", Path.home() / "Library" / "Mobile Documents" / "com~apple~CloudDocs"),
                  ("OneDrive", _env_dir("OneDrive") or (profile / "OneDrive" if profile else None))]
    for label, folder in candidates:
        with contextlib.suppress(OSError):
            if folder and folder.is_dir() and all(c["path"] != str(folder) for c in out):
                out.append({"label": label, "path": str(folder)})
    return out


# --- Lesen -------------------------------------------------------------------------------
@contextlib.contextmanager
def snapshot(location: Location):
    """Öffnet eine Kopie der Datenbank (mit ``-wal``), die danach sofort gelöscht wird."""
    try:
        source = location.database()
    except PermissionError as exc:
        raise WaDbError(permission_hint()) from exc
    folder = tempfile.mkdtemp(prefix="aegis-wa-")
    os.chmod(folder, 0o700)
    try:
        target = Path(folder) / DB_NAME
        try:
            shutil.copyfile(source, target)
            if location.kind in ("mac", "windows"):
                for suffix in ("-wal", "-shm"):
                    side = Path(f"{source}{suffix}")
                    if side.is_file():
                        shutil.copyfile(side, f"{target}{suffix}")
        except PermissionError as exc:
            raise WaDbError(permission_hint()) from exc
        except OSError as exc:
            raise WaDbError(f"Die WhatsApp-Datenbank konnte nicht gelesen werden: {exc.strerror or exc}") from exc
        conn = sqlite3.connect(str(target))
        conn.row_factory = sqlite3.Row
        try:
            tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
        except sqlite3.DatabaseError as exc:
            conn.close()
            raise WaDbError("Die WhatsApp-Datenbank ist nicht lesbar (gerade in Arbeit?). Ægis versucht es gleich "
                            "noch einmal.") from exc
        if not {"ZWAMESSAGE", "ZWACHATSESSION"} <= tables:
            conn.close()
            raise WaDbError("Das ist keine WhatsApp-Datenbank (Tabellen ZWAMESSAGE/ZWACHATSESSION fehlen).")
        try:
            yield Reader(conn, tables, location)
        finally:
            conn.close()
    finally:
        shutil.rmtree(folder, ignore_errors=True)


@dataclass
class DbMessage:
    pk: int
    message: parser.Message
    is_me: bool
    media_path: str = ""


class Reader:
    def __init__(self, conn: sqlite3.Connection, tables: set[str], location: Location):
        self.conn = conn
        self.tables = tables
        self.location = location
        self._cols: dict[str, set[str]] = {}
        self._names: dict[str, str] | None = None

    def cols(self, table: str) -> set[str]:
        if table not in self._cols:
            self._cols[table] = {r[1] for r in self.conn.execute(f'PRAGMA table_info("{table}")')} \
                if table in self.tables else set()
        return self._cols[table]

    def _col(self, table: str, alias: str, column: str, fallback: str = "NULL") -> str:
        return f"{alias}.{column}" if column in self.cols(table) else fallback

    def names(self) -> dict[str, str]:
        """JID → Anzeigename: Name im Adressbuch (Einzelchat, Gruppenmitglied), sonst selbst gewählter WhatsApp-Name."""
        if self._names is not None:
            return self._names
        names: dict[str, str] = {}
        if "ZWAPROFILEPUSHNAME" in self.tables and {"ZJID", "ZPUSHNAME"} <= self.cols("ZWAPROFILEPUSHNAME"):
            for row in self.conn.execute("SELECT ZJID, ZPUSHNAME FROM ZWAPROFILEPUSHNAME"):
                if row[0] and row[1]:
                    names[row[0]] = f"~{str(row[1]).strip()}"
        if "ZWAGROUPMEMBER" in self.tables and "ZCONTACTNAME" in self.cols("ZWAGROUPMEMBER"):
            for row in self.conn.execute("SELECT ZMEMBERJID, ZCONTACTNAME FROM ZWAGROUPMEMBER WHERE ZCONTACTNAME != ''"):
                if row[0] and row[1]:
                    names[row[0]] = str(row[1]).strip()
        for row in self.conn.execute("SELECT ZCONTACTJID, ZPARTNERNAME FROM ZWACHATSESSION"):
            if row[0] and row[1] and chat_kind(row[0]) == "einzel":
                names[row[0]] = str(row[1]).strip()
        self._names = names
        return names

    def name_of(self, jid: str) -> str:
        return self.names().get(jid or "") or phone_of(jid) or (jid or "Unbekannt").partition("@")[0]

    def chats(self) -> list[dict]:
        """Alle Einzel- und Gruppenchats mit Zahl der Nachrichten und letzter Nachricht."""
        removed = self._col("ZWACHATSESSION", "s", "ZREMOVED", "0")
        session_type = self._col("ZWACHATSESSION", "s", "ZSESSIONTYPE", "0")
        rows = self.conn.execute(
            f"SELECT s.Z_PK AS pk, s.ZCONTACTJID AS jid, s.ZPARTNERNAME AS name, {session_type} AS stype, "
            f"{removed} AS removed, count(m.Z_PK) AS n, max(m.ZMESSAGEDATE) AS last, max(m.Z_PK) AS max_pk "
            "FROM ZWACHATSESSION s LEFT JOIN ZWAMESSAGE m ON m.ZCHATSESSION = s.Z_PK "
            f"AND coalesce(m.ZMESSAGETYPE, 0) NOT IN ({','.join(str(t) for t in SKIP_TYPES)}) "
            "GROUP BY s.Z_PK").fetchall()
        out = []
        for row in rows:
            kind = chat_kind(row["jid"])
            if not kind or row["removed"] or (row["stype"] or 0) not in (0, 1) or not row["n"]:
                continue
            title = str(row["name"] or "").strip() or self.name_of(row["jid"])
            out.append({"key": row["jid"], "title": title[:120], "kind": kind, "messages": row["n"],
                        "last_ts": wall(row["last"]), "max_pk": row["max_pk"] or 0, "phone": phone_of(row["jid"])})
        return sorted(out, key=lambda c: -(c["last_ts"] or 0))

    def messages(self, jid: str, after_pk: int = 0, me_name: str = "Ich", limit: int = 200_000) -> list[DbMessage]:
        """Nachrichten eines Chats nach ``after_pk`` (älteste zuerst) als Export-Nachrichten."""
        media_join = ""
        media_cols = "NULL AS mpath, NULL AS mtitle, NULL AS lat, NULL AS lon"
        if "ZWAMEDIAITEM" in self.tables and "ZMEDIAITEM" in self.cols("ZWAMESSAGE"):
            media_join = "LEFT JOIN ZWAMEDIAITEM i ON i.Z_PK = m.ZMEDIAITEM"
            media_cols = (f"{self._col('ZWAMEDIAITEM', 'i', 'ZMEDIALOCALPATH')} AS mpath, "
                          f"{self._col('ZWAMEDIAITEM', 'i', 'ZTITLE')} AS mtitle, "
                          f"{self._col('ZWAMEDIAITEM', 'i', 'ZLATITUDE')} AS lat, "
                          f"{self._col('ZWAMEDIAITEM', 'i', 'ZLONGITUDE')} AS lon")
        member_join, member_col = "", "NULL AS member_jid"
        if "ZWAGROUPMEMBER" in self.tables and "ZGROUPMEMBER" in self.cols("ZWAMESSAGE"):
            member_join = "LEFT JOIN ZWAGROUPMEMBER g ON g.Z_PK = m.ZGROUPMEMBER"
            member_col = "g.ZMEMBERJID AS member_jid"
        rows = self.conn.execute(
            f"SELECT m.Z_PK AS pk, m.ZISFROMME AS me, m.ZMESSAGEDATE AS date, m.ZMESSAGETYPE AS type, m.ZTEXT AS text, "
            f"{self._col('ZWAMESSAGE', 'm', 'ZFROMJID')} AS from_jid, {member_col}, {media_cols} "
            f"FROM ZWAMESSAGE m JOIN ZWACHATSESSION s ON s.Z_PK = m.ZCHATSESSION {media_join} {member_join} "
            "WHERE s.ZCONTACTJID = ? AND m.Z_PK > ? ORDER BY m.ZMESSAGEDATE, m.Z_PK LIMIT ?",
            (jid, int(after_pk or 0), int(limit))).fetchall()
        group = chat_kind(jid) == "gruppe"
        partner = self.name_of(jid)
        out: list[DbMessage] = []
        for row in rows:
            msg_type = row["type"] or 0
            ts = wall(row["date"])
            if msg_type in SKIP_TYPES or ts is None:
                continue
            kind = MESSAGE_KINDS.get(msg_type, "medien")
            is_me = bool(row["me"])
            if is_me:
                sender = me_name
            elif group:
                sender = self.name_of(row["member_jid"] or row["from_jid"] or "")
            else:
                sender = partner
            text = str(row["text"] or "").strip()
            media_path = str(row["mpath"] or "")
            media_name = Path(media_path).name if media_path else ""
            if kind in ("bild", "video", "audio", "dokument", "sticker", "gif"):
                caption = str(row["mtitle"] or "").strip()
                text = caption if kind != "dokument" else (text or caption)
                if kind == "audio":
                    text = ""
            elif kind == "standort":
                text = ""
            elif kind == "kontakt":
                text = ""
            elif kind == "anruf":
                text = text or "Verpasster Anruf"
            elif kind == "geloescht":
                text = ""
            elif kind == "text" and not text:
                continue
            out.append(DbMessage(row["pk"], parser.Message(ts=ts, sender=sender[:80], text=text[:20000], kind=kind,
                                                           media=media_name), is_me, media_path))
        return out

    def read_media(self, relative: str) -> bytes | None:
        target = self.location.media(relative)
        if not target:
            return None
        try:
            if target.stat().st_size > MAX_MEDIA_FILE:
                return None
            return target.read_bytes()
        except OSError:
            return None
