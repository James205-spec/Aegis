"""Umzug auf einen zentralen Server, z. B. einen Raspberry Pi im Tailscale-Netz.

Ablauf
------
1. Der Installer auf dem Pi legt einen **Übernahme-Code** an (20 Zeichen, 100 Bit Zufall, 24 Stunden gültig).
   Solange er gilt und der Pi noch keine Konten hat, nimmt der Pi genau eine Übernahme an.
2. Die **Quelle** (z. B. die Mac-App) kopiert jede Datenbank mit ``sqlcipher_export`` in eine neue Datei, die mit
   einem zufälligen **Transportschlüssel** AES-256-verschlüsselt ist – nichts liegt im Klartext auf der Platte.
   Feldweise verschlüsselte Werte (API-Keys) werden in dieser Kopie entschlüsselt, damit das Ziel sie mit seinem
   eigenen Schlüssel neu verschlüsseln kann.
3. Transportschlüssel, Dateiliste und SHA-256-Prüfsummen stehen im **Umschlag**. Den versiegelt die Quelle mit
   AES-256-GCM unter einem Schlüssel, der per scrypt aus dem Übernahme-Code abgeleitet ist. Ohne den Code lässt
   sich weder der Umschlag noch eine Datei öffnen – auch nicht von jemandem, der die Verbindung mitliest.
4. Das **Ziel** öffnet den Umschlag, nimmt die Dateien entgegen, prüft jede Prüfsumme, verschlüsselt jede
   Datenbank mit seinem eigenen Hauptschlüssel neu und übernimmt sie ohne Neustart. Der Code ist danach verbraucht.

Die Daten auf der Quelle bleiben unverändert erhalten.
"""
from __future__ import annotations

import base64
import binascii
import hashlib
import json
import logging
import os
import re
import secrets
import shutil
import threading
import time
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any, Callable
from urllib.parse import urlparse

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.scrypt import Scrypt

from . import __version__
from .crypto import KeyRing
from .db import Database, DatabaseError

if TYPE_CHECKING:  # pragma: no cover
    import httpx

    from .core import Core

log = logging.getLogger("aegis.umzug")

FORMAT = "aegis-umzug-1"
CODE_FILE = "uebernahme.json"
STAGING_DIR = "uebernahme-eingang"
READY_DIR = "uebernahme-bereit"
MARKER = "umzug.json"
OUTBOX_PREFIX = "umzug-ausgang-"
CODE_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"  # 32 Zeichen, ohne die verwechselbaren 0/O und 1/I
CODE_LENGTH = 20  # 20 × 5 Bit = 100 Bit
CODE_HOURS = 24
MAX_ATTEMPTS = 5
CHUNK = 1 << 20
MAX_ENVELOPE = 8 * 1024 * 1024
ENCRYPTED_PREFIX = "aes256gcm:v1:"
_KB_FILE = re.compile(r"^kb/([A-Za-z0-9_-]{1,64})\.db$")
_IDENT = re.compile(r"^[A-Za-z_][A-Za-z0-9_]{0,63}$")
# Diese Dateien ersetzt ein Umzug; alles andere im Datenverzeichnis bleibt, wie es ist.
_MAIN_FILES = ("aegis.db", "aegis.db-wal", "aegis.db-shm")


class MigrationError(Exception):
    def __init__(self, message: str, status: int = 400):
        super().__init__(message)
        self.status = status


def _b64(data: bytes) -> str:
    return base64.b64encode(data).decode()


def _unb64(text: Any) -> bytes:
    if not isinstance(text, str):
        raise ValueError("kein Text")
    return base64.b64decode(text, validate=True)


def _write_private(path: Path, text: str) -> None:
    """Schreibt atomar eine Datei, die nur der Eigentümer lesen darf."""
    tmp = path.with_name(path.name + ".tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        fh.write(text)
    os.replace(tmp, path)


# --- Übernahme-Code -----------------------------------------------------------------------
def new_code() -> str:
    raw = "".join(secrets.choice(CODE_ALPHABET) for _ in range(CODE_LENGTH))
    return "-".join(raw[i:i + 4] for i in range(0, CODE_LENGTH, 4))


def normalize_code(code: str) -> str:
    raw = re.sub(r"[\s\-–]", "", code or "").upper()
    if len(raw) != CODE_LENGTH or any(c not in CODE_ALPHABET for c in raw):
        raise MigrationError("Der Übernahme-Code hat das Format XXXX-XXXX-XXXX-XXXX-XXXX (steht am Ende der Installation).")
    return raw


def format_code(code: str) -> str:
    raw = normalize_code(code)
    return "-".join(raw[i:i + 4] for i in range(0, CODE_LENGTH, 4))


def create_code(data_dir: Path, *, replace: bool = False, hours: float = CODE_HOURS) -> str:
    """Legt einen neuen Übernahme-Code an (ein früherer verfällt). ``replace`` erlaubt, vorhandene Daten zu ersetzen."""
    data_dir.mkdir(parents=True, exist_ok=True)
    code = new_code()
    _write_private(data_dir / CODE_FILE, json.dumps({
        "code": normalize_code(code), "created_at": time.time(), "expires_at": time.time() + hours * 3600,
        "replace": bool(replace), "attempts": 0,
    }))
    return code


def pending_code(data_dir: Path) -> dict | None:
    """Der gültige Übernahme-Code oder ``None`` (abgelaufene oder zu oft falsch eingegebene Codes werden gelöscht)."""
    path = data_dir / CODE_FILE
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        valid = (isinstance(data, dict) and isinstance(data.get("code"), str)
                 and float(data.get("expires_at", 0)) > time.time() and int(data.get("attempts", 0)) < MAX_ATTEMPTS)
    except (OSError, ValueError, TypeError):
        return None
    if not valid:
        path.unlink(missing_ok=True)
        return None
    return data


def clear_code(data_dir: Path) -> None:
    (data_dir / CODE_FILE).unlink(missing_ok=True)


# --- Umschlag ------------------------------------------------------------------------------
def _code_key(code: str, salt: bytes) -> bytes:
    return Scrypt(salt=salt, length=32, n=2 ** 15, r=8, p=1).derive(normalize_code(code).encode())


def seal(manifest: dict, code: str) -> dict:
    salt, nonce = secrets.token_bytes(16), secrets.token_bytes(12)
    data = AESGCM(_code_key(code, salt)).encrypt(nonce, json.dumps(manifest).encode(), FORMAT.encode())
    return {"format": FORMAT, "salt": _b64(salt), "nonce": _b64(nonce), "data": _b64(data)}


def unseal(envelope: Any, code: str) -> dict:
    if not isinstance(envelope, dict):
        raise MigrationError("Der Umschlag ist unlesbar.")
    if envelope.get("format") != FORMAT:
        raise MigrationError("Unbekanntes Umzugsformat. Bitte Ægis auf beiden Geräten auf den neuesten Stand bringen.")
    try:
        salt, nonce, data = _unb64(envelope.get("salt")), _unb64(envelope.get("nonce")), _unb64(envelope.get("data"))
    except (ValueError, binascii.Error) as exc:
        raise MigrationError("Der Umschlag ist unlesbar.") from exc
    if len(salt) != 16 or len(nonce) != 12:
        raise MigrationError("Der Umschlag ist unlesbar.")
    try:
        plain = AESGCM(_code_key(code, salt)).decrypt(nonce, data, FORMAT.encode())
    except InvalidTag as exc:
        raise MigrationError("Der Übernahme-Code passt nicht.", 403) from exc
    manifest = json.loads(plain)
    if not isinstance(manifest, dict):
        raise MigrationError("Der Umschlag ist unlesbar.")
    return manifest


def purpose_for(name: str) -> str:
    """Wofür der Schlüssel einer Datei abgeleitet wird – immer aus dem Dateinamen, nie aus dem Umschlag."""
    if name == "aegis.db":
        return "db:main"
    match = _KB_FILE.match(name)
    if match:
        return f"db:kb:{match.group(1)}"
    raise MigrationError(f"Unerwartete Datei im Umzug: {name}")


# --- Quelle: Daten verpacken ---------------------------------------------------------------
def _tables(db: Database) -> list[str]:
    rows = db.q("SELECT name, sql FROM sqlite_master WHERE type = 'table' AND name NOT LIKE 'sqlite_%'")
    return [r["name"] for r in rows if _IDENT.match(r["name"]) and "VIRTUAL TABLE" not in (r["sql"] or "").upper()]


def _decrypt_fields(db: Database, keys: KeyRing) -> list[list]:
    """Entschlüsselt in einer (selbst verschlüsselten) Kopie alle AES-GCM-Feldwerte und merkt sich, wo sie standen."""
    found: list[list] = []
    for table in _tables(db):
        columns = [c["name"] for c in db.q(f'PRAGMA table_info("{table}")') if _IDENT.match(c["name"])]
        for column in columns:
            try:
                rows = db.q(f'SELECT rowid AS rid, "{column}" AS v FROM "{table}" '
                            f"WHERE typeof(\"{column}\") = 'text' AND substr(\"{column}\", 1, {len(ENCRYPTED_PREFIX)}) = ?",
                            (ENCRYPTED_PREFIX,))
            except DatabaseError:
                continue
            except Exception:  # noqa: BLE001 – z. B. Tabellen ohne rowid
                continue
            for row in rows:
                try:
                    plain = keys.decrypt(row["v"])
                except Exception:  # noqa: BLE001 – nicht mit diesem Schlüssel verschlüsselt: so lassen
                    continue
                db.x(f'UPDATE "{table}" SET "{column}" = ? WHERE rowid = ?', (plain, row["rid"]))
                found.append([table, column, row["rid"]])
    return found


# Kopplungen gehören zum Gerät, nicht zu den Daten: Gerätegeheimnisse reisen nie mit
_DEVICE_TABLES = ("sync_devices", "sync_client", "sync_cursors", "sync_pending")


@contextmanager
def _untracked(db: Database):
    """Änderungen an einer Kopie (Entschlüsseln, Neuverschlüsseln) zählen nicht als Änderung für den Abgleich."""
    tracked = "sync_meta" in _tables(db)
    if tracked:
        db.x("UPDATE sync_meta SET applying = 1")
    try:
        yield
    finally:
        if tracked:
            db.x("UPDATE sync_meta SET applying = 0")


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as fh:
        while chunk := fh.read(CHUNK):
            digest.update(chunk)
    return digest.hexdigest()


def _kb_ids(core: "Core") -> list[str]:
    ids = []
    for row in core.db.q("SELECT id FROM knowledge_bases ORDER BY created_at"):
        if _KB_FILE.match(f"kb/{row['id']}.db") and (core.config.data_dir / "kb" / f"{row['id']}.db").is_file():
            ids.append(row["id"])
    return ids


def summary(core: "Core") -> dict:
    """Was ein Umzug mitnimmt – für die Anzeige vorher und die Bestätigung danach."""
    data_dir = core.config.data_dir
    kb_ids = _kb_ids(core)
    documents = 0
    size = sum((data_dir / name).stat().st_size for name in _MAIN_FILES if (data_dir / name).is_file())
    for kb_id in kb_ids:
        documents += len(core.kb.documents(kb_id)) if core.kb is not None else 0
        for suffix in ("", "-wal"):
            path = data_dir / "kb" / f"{kb_id}.db{suffix}"
            size += path.stat().st_size if path.is_file() else 0
    count = lambda table: core.db.val(f"SELECT count(*) FROM {table}")  # noqa: E731
    return {
        "users": count("users"), "knowledge_bases": len(kb_ids), "documents": documents,
        "conversations": count("conversations"), "todos": count("todos"), "bytes": size,
    }


@dataclass
class Bundle:
    dir: Path
    manifest: dict  # enthält den Transportschlüssel – nur versiegelt verschicken
    files: list[tuple[str, Path]]

    @property
    def total(self) -> int:
        return sum(path.stat().st_size for _, path in self.files)


def export_bundle(core: "Core", work_dir: Path) -> Bundle:
    """Kopiert alle Datenbanken, verschlüsselt mit einem neuen Transportschlüssel, nach ``work_dir``."""
    work_dir.mkdir(mode=0o700, parents=True)
    transfer = secrets.token_bytes(32)
    ring = KeyRing(transfer)
    # A connection of its own for every database: the running Ægis keeps answering while a large copy is written
    main = Database(core.config.data_dir / "aegis.db", core.keys.derive("db:main"))
    sources: list[tuple[str, Database, bool]] = [("aegis.db", main, True)]
    for kb_id in _kb_ids(core):
        # Eigene Verbindung nur zum Lesen; die laufende Ægis-Instanz arbeitet ungestört weiter
        path = core.config.data_dir / "kb" / f"{kb_id}.db"
        sources.append((f"kb/{kb_id}.db", Database(path, core.keys.derive(f"db:kb:{kb_id}")), True))
    files: list[tuple[str, Path]] = []
    entries: list[dict] = []
    reencrypt: dict[str, list] = {}
    counts = {"knowledge_bases": len(sources) - 1, "documents": 0}  # taken from the copies: what a restore must show again
    try:
        for index, (name, source, _) in enumerate(sources):
            target = work_dir / f"{index:03d}.db"
            source.export_to(target, ring.derive(purpose_for(name)))
            copy = Database(target, ring.derive(purpose_for(name)))
            try:
                with copy.tx(), _untracked(copy):
                    if name == "aegis.db":
                        # Anmeldungen gelten nur auf dem Gerät, auf dem sie entstanden sind
                        copy.x("DELETE FROM sessions")
                        copy.x("DELETE FROM login_attempts")
                        present = set(_tables(copy))
                        for table in _DEVICE_TABLES:
                            if table in present:
                                copy.x(f"DELETE FROM {table}")
                    fields = _decrypt_fields(copy, core.keys)
                    if name == "aegis.db":
                        counts.update({t: copy.val(f"SELECT count(*) FROM {t}") for t in ("users", "conversations", "todos")})
                    else:
                        counts["documents"] += copy.val("SELECT count(*) FROM documents")
            finally:
                copy.close()
            if fields:
                reencrypt[name] = fields
            files.append((name, target))
            entries.append({"name": name, "size": target.stat().st_size, "sha256": _sha256(target)})
    finally:
        for _, source, own in sources:
            if own:
                source.close()
    manifest = {
        "format": FORMAT, "created_at": time.time(), "version": __version__, "transfer_key": transfer.hex(),
        "files": entries, "reencrypt": reencrypt, "summary": summary(core),
        "counts": counts,
    }
    return Bundle(work_dir, manifest, files)


# --- Quelle: an den Server schicken ------------------------------------------------------------
def normalize_address(address: str) -> str:
    """Macht aus „aegis-pi“, „100.101.1.2“ oder „aegis-pi.tail1234.ts.net“ eine Server-Adresse (Standard: HTTPS)."""
    text = (address or "").strip()
    if not text:
        raise MigrationError("Bitte die Adresse des Servers eintragen.")
    if "://" not in text:
        text = "https://" + text
    try:
        parsed = urlparse(text)
        port = parsed.port
    except ValueError as exc:
        raise MigrationError("Die Adresse ist ungültig.") from exc
    host = parsed.hostname or ""
    if parsed.scheme not in ("http", "https") or not host or parsed.username or parsed.password \
            or not re.fullmatch(r"[A-Za-z0-9.\-:]+", host):
        raise MigrationError("Die Adresse ist ungültig. Beispiel: aegis-pi.tail1234.ts.net oder 100.101.102.103")
    if ":" in host:
        host = f"[{host}]"
    return f"{parsed.scheme}://{host}{f':{port}' if port else ''}"


ClientFactory = Callable[[str, bool], "httpx.Client"]


def default_client(base: str, verify: bool) -> "httpx.Client":
    import httpx

    return httpx.Client(base_url=base, verify=verify, follow_redirects=False,
                        timeout=httpx.Timeout(30.0, read=900.0, write=300.0),
                        headers={"User-Agent": f"Aegis/{__version__} (Umzug)"})


def _detail(response: "httpx.Response") -> str:
    try:
        detail = response.json().get("detail")
        if isinstance(detail, str):
            return detail
    except Exception:  # noqa: BLE001
        pass
    return f"Der Server antwortet mit Fehler {response.status_code}."


def _connect(factory: ClientFactory, base: str) -> tuple["httpx.Client", dict, bool]:
    """Verbindet sich und fragt, ob dort ein Ægis auf Daten wartet.

    Zuerst mit Zertifikatsprüfung. Scheitert nur die (eigenes Zertifikat des Pi, nackte IP-Adresse), geht es ohne
    weiter: Umschlag und Dateien sind ohnehin Ende-zu-Ende mit dem Übernahme-Code verschlüsselt.
    """
    import httpx

    verified = True
    client = factory(base, True)
    try:
        response = client.get("/api/server-info")
    except httpx.ConnectError as exc:
        client.close()
        text = str(exc).lower()
        if "certificate" not in text and "ssl" not in text and "tls" not in text:
            raise MigrationError(f"{base} ist nicht erreichbar. Läuft der Pi, und ist Tailscale auf beiden Geräten an?") from exc
        verified = False
        client = factory(base, False)
        try:
            response = client.get("/api/server-info")
        except httpx.HTTPError as exc2:
            client.close()
            raise MigrationError(f"{base} ist nicht erreichbar.") from exc2
    except httpx.HTTPError as exc:
        client.close()
        raise MigrationError(f"{base} ist nicht erreichbar. Läuft der Pi, und ist Tailscale auf beiden Geräten an?") from exc
    try:
        info = response.json() if response.status_code == 200 else {}
    except ValueError:
        info = {}
    if info.get("app") != "aegis":
        client.close()
        if 300 <= response.status_code < 400:
            raise MigrationError("Der Server leitet um. Bitte die Adresse mit https:// eintragen.")
        raise MigrationError(f"Unter {base} läuft kein Ægis-Server.")
    return client, info, verified


def push(core: "Core", address: str, code: str, *, client_factory: ClientFactory | None = None,
         progress: Callable[..., None] = lambda **_: None, pair: bool = False) -> dict:
    """Schickt alle Daten an einen Ægis-Server, der mit diesem Übernahme-Code auf sie wartet. Mit ``pair`` koppelt
    sich dieses Gerät danach mit dem Server und gleicht ab sofort in beide Richtungen ab (aegis/sync.py)."""
    from .sync import FieldCipher, SyncError, check_address, device_name

    base = normalize_address(address)
    code = normalize_code(code)
    if pair:
        try:
            check_address(base)
        except SyncError as exc:
            raise MigrationError(str(exc)) from exc
    progress(step="pruefen", message=f"Verbindung zu {base} …")
    client, info, verified = _connect(client_factory or default_client, base)
    try:
        if info.get("mode") == "desktop":
            raise MigrationError("Das Ziel ist selbst eine Mac-App. Daten lassen sich nur auf einen Server übertragen.")
        if not info.get("uebernahme_bereit"):
            raise MigrationError("Der Server wartet gerade nicht auf Daten. Auf dem Pi einen neuen Übernahme-Code "
                                 "erzeugen:  sudo ./deploy/install.sh --uebernahme", 409)
        progress(step="packen", message="Datenbanken werden verschlüsselt verpackt …")
        work = core.config.data_dir / f"{OUTBOX_PREFIX}{secrets.token_hex(6)}"
        try:
            pushed: dict[str, int] = {}
            if pair:
                node = core.sync.enable()
                pushed = core.sync.seqs()  # Stand beim Verpacken; was danach kommt, holt der erste Abgleich nach
            bundle = export_bundle(core, work)
            if pair:
                bundle.manifest["pair"] = {"name": device_name(), "node": node}
            total, sent = bundle.total, 0
            progress(step="senden", message="Daten werden übertragen …", sent=0, total=total)
            response = client.post("/api/migration/import", json={"envelope": seal(bundle.manifest, code)})
            if response.status_code != 200:
                raise MigrationError(_detail(response), response.status_code)
            session = response.json()["session"]
            for index, (_, path) in enumerate(bundle.files):
                size = path.stat().st_size

                def chunks(path: Path = path):
                    nonlocal sent
                    with path.open("rb") as fh:
                        while chunk := fh.read(CHUNK):
                            sent += len(chunk)
                            progress(sent=sent, total=total)
                            yield chunk

                response = client.put(f"/api/migration/import/{session}/files/{index}", content=chunks(),
                                      headers={"Content-Type": "application/octet-stream", "Content-Length": str(size)})
                if response.status_code != 200:
                    raise MigrationError(_detail(response), response.status_code)
            progress(step="uebernehmen", message="Der Server verschlüsselt die Daten mit seinem eigenen Schlüssel …",
                     sent=total, total=total)
            response = client.post(f"/api/migration/import/{session}/finish")
            if response.status_code != 200:
                raise MigrationError(_detail(response), response.status_code)
            result = response.json()
        finally:
            shutil.rmtree(work, ignore_errors=True)
    finally:
        client.close()
    paired = False
    if pair and isinstance(result.get("pair"), str):
        # Zugang zum Abgleich – versiegelt mit dem Transportschlüssel, den nur beide Seiten kennen
        creds = json.loads(FieldCipher(bundle.manifest["transfer_key"]).open(result["pair"], "pair"))
        core.sync.finish_pairing(base, creds, pushed)
        paired = True
    return {"server_url": base, "server_name": result.get("name") or info.get("name", ""), "certificate_verified": verified,
            "summary": result.get("summary", bundle.manifest["summary"]), "bytes": total, "paired": paired,
            "pair_requested": pair}


class Pusher:
    """Führt einen Umzug im Hintergrund aus und hält den Fortschritt für die Oberfläche bereit."""

    def __init__(self, core: "Core"):
        self.core = core
        self._lock = threading.Lock()
        self._state: dict = {"state": "bereit"}
        self.client_factory: ClientFactory | None = None  # Tests setzen hier einen eigenen Client
        self._thread: threading.Thread | None = None

    def status(self) -> dict:
        with self._lock:
            return dict(self._state)

    def _update(self, **values: Any) -> None:
        with self._lock:
            self._state.update(values)

    def start(self, address: str, code: str, user: dict | None = None, pair: bool = False) -> dict:
        base = normalize_address(address)
        normalize_code(code)
        with self._lock:
            if self._state.get("state") == "laeuft":
                raise MigrationError("Ein Umzug läuft bereits.", 409)
            self._state = {"state": "laeuft", "step": "pruefen", "message": "Verbindung wird aufgebaut …",
                           "sent": 0, "total": 0, "server_url": base, "started_at": time.time()}
        self._thread = threading.Thread(target=self._run, args=(base, code, user, pair), name="aegis-umzug",
                                        daemon=True)
        self._thread.start()
        return self.status()

    def wait(self, timeout: float | None = None) -> dict:
        if self._thread is not None:
            self._thread.join(timeout)
        return self.status()

    def _run(self, base: str, code: str, user: dict | None, pair: bool = False) -> None:
        try:
            result = push(self.core, base, code, client_factory=self.client_factory, progress=self._update, pair=pair)
        except MigrationError as exc:
            self._update(state="fehler", message=str(exc), finished_at=time.time())
            return
        except Exception as exc:  # noqa: BLE001
            log.exception("Umzug fehlgeschlagen")
            self._update(state="fehler", message=f"Der Umzug ist fehlgeschlagen: {exc}", finished_at=time.time())
            return
        self._update(state="fertig", step="fertig", message="Alle Daten sind auf dem Server.", finished_at=time.time(),
                     **result)
        try:
            self.core.audit("server_export", f"Daten an {base} übertragen", user)
        except Exception:  # noqa: BLE001
            log.exception("Protokolleintrag zum Umzug")


# --- Ziel: Daten annehmen --------------------------------------------------------------------
def _validate_manifest(manifest: dict) -> list[dict]:
    files = manifest.get("files")
    key = manifest.get("transfer_key")
    if manifest.get("format") != FORMAT or not isinstance(files, list) or not files or len(files) > 10_000 \
            or not isinstance(key, str) or not re.fullmatch(r"[0-9a-f]{64}", key):
        raise MigrationError("Der Umschlag ist unvollständig.")
    names = set()
    for entry in files:
        if not isinstance(entry, dict) or not isinstance(entry.get("name"), str) \
                or not isinstance(entry.get("size"), int) or entry["size"] < 0 \
                or not isinstance(entry.get("sha256"), str) or not re.fullmatch(r"[0-9a-f]{64}", entry["sha256"]):
            raise MigrationError("Der Umschlag ist unvollständig.")
        purpose_for(entry["name"])
        if entry["name"] in names:
            raise MigrationError("Eine Datei steht doppelt im Umschlag.")
        names.add(entry["name"])
    if "aegis.db" not in names:
        raise MigrationError("Die Hauptdatenbank fehlt im Umzug.")
    if not isinstance(manifest.get("reencrypt", {}), dict):
        raise MigrationError("Der Umschlag ist unvollständig.")
    return files


class Upload:
    """Nimmt eine Datei entgegen und prüft Größe und SHA-256 gegen den Umschlag."""

    def __init__(self, path: Path, size: int, sha256: str):
        self.path, self.size, self.expected = path, size, sha256
        self.received = 0
        self._digest = hashlib.sha256()
        self._fh = path.open("wb")

    def write(self, chunk: bytes) -> None:
        self.received += len(chunk)
        if self.received > self.size:
            self.abort()
            raise MigrationError("Die Datei ist größer als angekündigt.")
        self._digest.update(chunk)
        self._fh.write(chunk)

    def abort(self) -> None:
        self._fh.close()
        self.path.unlink(missing_ok=True)

    def finish(self) -> None:
        self._fh.close()
        if self.received != self.size or not secrets.compare_digest(self._digest.hexdigest(), self.expected):
            self.path.unlink(missing_ok=True)
            raise MigrationError("Die Datei kam beschädigt an (Prüfsumme stimmt nicht). Bitte den Umzug wiederholen.")


class Receiver:
    """Serverseite: wartet mit einem Übernahme-Code auf genau einen Umzug."""

    def __init__(self, core: "Core"):
        self.core = core
        self._lock = threading.RLock()
        self._session: dict | None = None

    @property
    def data_dir(self) -> Path:
        return self.core.config.data_dir

    def _users(self) -> int:
        return int(self.core.db.val("SELECT count(*) FROM users") or 0)

    def ready(self) -> bool:
        """Würde dieser Server gerade Daten annehmen?"""
        if self.core.config.desktop_token:
            return False
        code = pending_code(self.data_dir)
        return bool(code) and (code.get("replace") or self._users() == 0)

    def start(self, envelope: Any) -> dict:
        if self.core.config.desktop_token:
            raise MigrationError("Nicht gefunden.", 404)
        with self._lock:
            code = pending_code(self.data_dir)
            if not code:
                raise MigrationError("Dieser Server wartet gerade nicht auf Daten. Auf dem Pi einen neuen "
                                     "Übernahme-Code erzeugen:  sudo ./deploy/install.sh --uebernahme", 409)
            if self._users() and not code.get("replace"):
                raise MigrationError("Auf diesem Server gibt es schon Konten. Zum Ersetzen auf dem Pi:  "
                                     "sudo ./deploy/install.sh --uebernahme", 409)
            try:
                manifest = unseal(envelope, code["code"])
            except MigrationError as exc:
                if exc.status == 403:
                    code["attempts"] = int(code.get("attempts", 0)) + 1
                    left = MAX_ATTEMPTS - code["attempts"]
                    if left <= 0:
                        clear_code(self.data_dir)
                        raise MigrationError("Der Übernahme-Code passt nicht und ist jetzt gesperrt. Auf dem Pi einen "
                                             "neuen erzeugen:  sudo ./deploy/install.sh --uebernahme", 403) from exc
                    _write_private(self.data_dir / CODE_FILE, json.dumps(code))
                    raise MigrationError(f"Der Übernahme-Code passt nicht. Noch {left} Versuche.", 403) from exc
                raise
            files = _validate_manifest(manifest)
            staging_root = self.data_dir / STAGING_DIR
            shutil.rmtree(staging_root, ignore_errors=True)  # nur ein Umzug zur Zeit
            session = secrets.token_urlsafe(24)
            staging = staging_root / session
            staging.mkdir(mode=0o700, parents=True)
            self._session = {"id": session, "dir": staging, "manifest": manifest, "files": files,
                             "done": [False] * len(files), "replace": bool(code.get("replace"))}
            return {"session": session, "files": len(files), "summary": manifest.get("summary", {})}

    def _get(self, session: str) -> dict:
        current = self._session
        if not current or not secrets.compare_digest(current["id"], session):
            raise MigrationError("Dieser Umzug ist nicht mehr gültig. Bitte neu starten.", 404)
        return current

    def upload(self, session: str, index: int) -> Upload:
        with self._lock:
            current = self._get(session)
            if not 0 <= index < len(current["files"]):
                raise MigrationError("Unbekannte Datei.", 404)
            entry = current["files"][index]
            current["done"][index] = False
            return Upload(current["dir"] / f"{index:03d}.db", entry["size"], entry["sha256"])

    def mark_done(self, session: str, index: int) -> None:
        with self._lock:
            self._get(session)["done"][index] = True

    def finish(self, session: str, user_ip: str = "") -> dict:
        with self._lock:
            current = self._get(session)
            if not all(current["done"]):
                raise MigrationError("Es fehlen noch Dateien.", 409)
            manifest = current["manifest"]
            install_files(self.core, [(entry["name"], current["dir"] / f"{index:03d}.db")
                                      for index, entry in enumerate(current["files"])], manifest,
                          replace=current["replace"])
            clear_code(self.data_dir)
            shutil.rmtree(self.data_dir / STAGING_DIR, ignore_errors=True)
            self._session = None
            summary_ = manifest.get("summary", {})
            self.core.audit("server_import", f"Daten von Ægis {manifest.get('version', '?')} übernommen: "
                            f"{summary_.get('users', 0)} Konten, {summary_.get('knowledge_bases', 0)} Wissensdatenbanken",
                            ip=user_ip)
            log.info("Umzug übernommen: %s", summary_)
            result = {"ok": True, "summary": summary_, "name": self.core.get("company_name")}
            pair = manifest.get("pair")
            if isinstance(pair, dict):
                # Die Quelle arbeitet weiter und gleicht ab: Gerät anlegen, Zugang versiegelt zurückgeben
                from .sync import FieldCipher

                creds = self.core.sync.create_device(str(pair.get("name") or "Mac-App"), str(pair.get("node") or ""))
                result["pair"] = FieldCipher(manifest["transfer_key"]).seal(json.dumps(creds), "pair")
                self.core.audit("sync_device_added", f"Gerät „{creds.get('name', '')}“ beim Umzug gekoppelt", ip=user_ip)
            return result



def _rekey(core: "Core", source: Path, target: Path, name: str, ring: KeyRing, fields: Any) -> None:
    """Kopiert eine empfangene Datenbank unter dem eigenen Hauptschlüssel und verschlüsselt API-Keys & Co. neu."""
    purpose = purpose_for(name)
    target.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    try:
        db = Database(source, ring.derive(purpose))
    except DatabaseError as exc:
        raise MigrationError(f"{name} lässt sich nicht öffnen – stimmen beide Ægis-Versionen?") from exc
    try:
        if db.val("PRAGMA quick_check") != "ok":
            raise MigrationError(f"{name} ist beschädigt.")
        db.export_to(target, core.keys.derive(purpose))
    finally:
        db.close()
    if not fields:
        return
    if not isinstance(fields, list):
        raise MigrationError("Der Umschlag ist unvollständig.")
    out = Database(target, core.keys.derive(purpose))
    try:
        tables = set(_tables(out))
        columns: dict[str, set[str]] = {}
        with out.tx(), _untracked(out):
            for field in fields:
                if not (isinstance(field, list) and len(field) == 3 and isinstance(field[2], int)):
                    raise MigrationError("Der Umschlag ist unvollständig.")
                table, column, rowid = field
                if table not in tables:
                    continue
                if table not in columns:
                    columns[table] = {c["name"] for c in out.q(f'PRAGMA table_info("{table}")')}
                if column not in columns[table] or not _IDENT.match(column):
                    continue
                value = out.val(f'SELECT "{column}" FROM "{table}" WHERE rowid = ?', (rowid,))
                if isinstance(value, str) and value and not value.startswith(ENCRYPTED_PREFIX):
                    out.x(f'UPDATE "{table}" SET "{column}" = ? WHERE rowid = ?', (core.keys.encrypt(value), rowid))
    finally:
        out.close()


def install_files(core: "Core", staged: list[tuple[str, Path]], manifest: dict, *, replace: bool) -> None:
    """Verschlüsselt empfangene Datenbanken mit dem eigenen Hauptschlüssel neu und setzt sie ohne Neustart ein.
    Mit ``replace`` bleiben die bisherigen Daten als Sicherung im Datenverzeichnis liegen."""
    data_dir = core.config.data_dir
    ring = KeyRing(bytes.fromhex(manifest["transfer_key"]))
    ready_tmp = data_dir / f"{READY_DIR}.tmp"
    shutil.rmtree(ready_tmp, ignore_errors=True)
    ready_tmp.mkdir(mode=0o700)
    try:
        for name, path in staged:
            _rekey(core, path, ready_tmp / name, name, ring, manifest.get("reencrypt", {}).get(name, []))
    except (DatabaseError, MigrationError):
        shutil.rmtree(ready_tmp, ignore_errors=True)
        raise
    except Exception as exc:  # noqa: BLE001 – z. B. beschädigte Datenbank
        shutil.rmtree(ready_tmp, ignore_errors=True)
        log.exception("Umzug: Neuverschlüsselung")
        raise MigrationError(f"Die Daten ließen sich nicht übernehmen: {exc}") from exc
    _write_private(ready_tmp / MARKER, json.dumps({
        "state": "bereit", "received_at": time.time(), "source_version": manifest.get("version", ""),
        "summary": manifest.get("summary", {}), "replace": replace,
    }))
    shutil.rmtree(data_dir / READY_DIR, ignore_errors=True)
    os.replace(ready_tmp, data_dir / READY_DIR)
    core.reopen(adopt=True)  # übernimmt die neuen Datenbanken sofort, mit eigener Gerätekennung für den Abgleich


def install_snapshot(core: "Core", staged: list[tuple[str, Path]], manifest: dict) -> dict:
    """Mac-App: den Stand des Pi übernehmen (beim Koppeln). Die bisherigen Daten bleiben als Sicherung liegen."""
    files = _validate_manifest(manifest)
    names = [entry["name"] for entry in files]
    if sorted(names) != sorted(name for name, _ in staged):
        raise MigrationError("Der Stand vom Pi ist unvollständig.")
    install_files(core, staged, manifest, replace=True)
    return manifest.get("summary", {})


def apply_pending(data_dir: Path) -> dict | None:
    """Setzt eine fertig empfangene Übernahme an ihren Platz. Läuft beim Start und direkt nach dem Empfang.

    Arbeitet in zwei Schritten mit Zwischenstand in ``umzug.json`` und kann deshalb nach einem Absturz an der
    Stelle weitermachen, an der er unterbrochen wurde.
    """
    shutil.rmtree(data_dir / f"{READY_DIR}.tmp", ignore_errors=True)
    for leftover in data_dir.glob(f"{OUTBOX_PREFIX}*"):
        shutil.rmtree(leftover, ignore_errors=True)
    ready = data_dir / READY_DIR
    marker = ready / MARKER
    if not marker.is_file():
        if ready.exists():
            shutil.rmtree(ready, ignore_errors=True)
        return None
    info = json.loads(marker.read_text(encoding="utf-8"))
    backup = data_dir / info.setdefault("backup", f"vor-uebernahme-{time.strftime('%Y%m%d-%H%M%S')}")
    if info.get("state") == "bereit":
        backup.mkdir(mode=0o700, exist_ok=True)
        for name in _MAIN_FILES:
            if (data_dir / name).exists():
                os.replace(data_dir / name, backup / name)
        if (data_dir / "kb").exists():
            if (backup / "kb").exists():
                shutil.rmtree(backup / "kb")
            os.replace(data_dir / "kb", backup / "kb")
        info["state"] = "gesichert"
        _write_private(marker, json.dumps(info))
    if info.get("state") == "gesichert":
        for item in sorted(ready.rglob("*")):
            if item.is_file() and item != marker:
                dest = data_dir / item.relative_to(ready)
                dest.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
                os.replace(item, dest)
        (data_dir / "kb").mkdir(mode=0o700, exist_ok=True)
        info["state"] = "fertig"
        _write_private(marker, json.dumps(info))
    shutil.rmtree(ready, ignore_errors=True)
    if not info.get("replace"):
        # Frische Installation: Die leere Ausgangsdatenbank braucht niemand mehr
        shutil.rmtree(backup, ignore_errors=True)
    else:
        log.warning("Bisherige Daten vor der Übernahme gesichert: %s", backup)
    return info


# --- Kommandozeile (für den Installer) -------------------------------------------------------
def main(argv: list[str] | None = None) -> int:
    import argparse

    parser = argparse.ArgumentParser(prog="python -m aegis.migration",
                                     description="Übernahme-Code für einen Umzug auf diesen Server anlegen.")
    sub = parser.add_subparsers(dest="command", required=True)
    code = sub.add_parser("code", help="neuen Übernahme-Code anlegen und ausgeben")
    code.add_argument("--ersetzen", action="store_true", help="vorhandene Daten dürfen ersetzt werden")
    code.add_argument("--stunden", type=float, default=CODE_HOURS, help="Gültigkeit in Stunden (Standard 24)")
    sub.add_parser("status", help="zeigen, ob ein Übernahme-Code gilt")
    args = parser.parse_args(argv)
    data_dir = Path(os.environ.get("AEGIS_DATA_DIR", "./data")).resolve()
    if args.command == "code":
        print(create_code(data_dir, replace=args.ersetzen, hours=args.stunden))
        return 0
    pending = pending_code(data_dir)
    if not pending:
        print("Kein gültiger Übernahme-Code.")
        return 1
    print(f"Übernahme-Code gültig bis {time.strftime('%d.%m.%Y %H:%M', time.localtime(pending['expires_at']))}.")
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
