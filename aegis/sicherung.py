"""Automatic encrypted backups to an external disk, with a weekly restore test (P1, nightly list).

What a backup is
----------------
Every backup is a folder of its own on the disk: a complete copy of each database plus an envelope. It is built the same
way as a move to another server (aegis/migration.py): the databases are copied with ``sqlcipher_export`` under a random
transport key, so nothing is ever written in plain text, and the values encrypted with this device's master key (API keys)
are made portable inside that encrypted copy. The envelope holds the transport key, the file list and the checksums. It is
sealed with AES-256-GCM under a key derived with scrypt from the **backup code**.

That code is the whole point: the master key lives on the SD card and is lost together with it. The code is shown exactly
once, belongs on paper or in a password manager, and opens the backups on any new device. Ægis keeps only the derived key,
encrypted with the master key, to be able to back up and test without asking.

Weekly restore test
-------------------
A backup nobody has restored is a hope. Once a week Ægis reads the newest backup back from the disk, checks every checksum
and every page, restores the databases under a throw-away key into a temporary folder, opens them like after a real restore
and compares the numbers with the ones noted while backing up.

Not included: downloaded and trained models (large, can be fetched or trained again).
"""
from __future__ import annotations

import asyncio
import base64
import hashlib
import json
import logging
import os
import re
import secrets
import shutil
import socket
import sys
import threading
import time
from pathlib import Path
from types import SimpleNamespace
from typing import TYPE_CHECKING, Any

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.scrypt import Scrypt

from . import __version__, migration
from .crypto import KeyRing
from .db import MAIN_SCHEMA, Database

if TYPE_CHECKING:
    from .core import Core

log = logging.getLogger("aegis.sicherung")

FORMAT = "aegis-sicherung-1"
FOLDER = "sicherung"               # in the data directory: configuration and status of this device
TARGET_DIR = "Aegis-Sicherung"     # on the disk, below it one folder per Ægis
MARKER = "aegis-sicherung.json"    # proves that the disk is really there and not just its empty mount point
ENVELOPE = "umschlag.json"
UNFINISHED = ".neu-"
_NAME = re.compile(r"^\d{4}-\d{2}-\d{2}_\d{6}$")

DAILY, WEEKLY, MONTHLY = 7, 4, 6   # how many backups stay: the newest of each day, week and month
KEEP_AT_LEAST = 2
TEST_EVERY = 7 * 86400
RETRY_AFTER = 3600
WARN_AFTER = 2 * 86400             # this long without a backup: tell the administrators
TICK = 300
RESERVE = 200 * 1024 * 1024        # stays free on every disk
PSEUDO_FS = {"proc", "sysfs", "tmpfs", "devtmpfs", "devpts", "cgroup", "cgroup2", "overlay", "squashfs", "autofs", "ramfs",
             "mqueue", "debugfs", "tracefs", "securityfs", "pstore", "bpf", "fusectl", "configfs", "binfmt_misc", "nsfs",
             "efivarfs", "hugetlbfs", "rpc_pipefs", "fuse.portal", "fuse.gvfsd-fuse"}


class BackupError(Exception):
    def __init__(self, message: str, status: int = 400):
        super().__init__(message)
        self.status = status


def _b64(data: bytes) -> str:
    return base64.b64encode(data).decode()


def code_key(code: str, salt: bytes) -> bytes:
    return Scrypt(salt=salt, length=32, n=2 ** 15, r=8, p=1).derive(migration.normalize_code(code).encode())


def _normalize(code: str) -> str:
    try:
        return migration.normalize_code(code)
    except migration.MigrationError as exc:
        raise BackupError("Der Sicherungs-Code hat das Format XXXX-XXXX-XXXX-XXXX-XXXX.") from exc


def seal(manifest: dict, key: bytes, salt: bytes, **public: Any) -> dict:
    nonce = secrets.token_bytes(12)
    data = AESGCM(key).encrypt(nonce, json.dumps(manifest).encode(), FORMAT.encode())
    return {"format": FORMAT, **public, "salt": _b64(salt), "nonce": _b64(nonce), "data": _b64(data)}


def unseal(envelope: dict, key: bytes) -> dict:
    try:
        plain = AESGCM(key).decrypt(base64.b64decode(envelope["nonce"]), base64.b64decode(envelope["data"]), FORMAT.encode())
        manifest = json.loads(plain)
    except InvalidTag as exc:
        raise BackupError("Der Sicherungs-Code passt nicht zu dieser Sicherung.", 403) from exc
    except (KeyError, ValueError, TypeError) as exc:
        raise BackupError("Der Umschlag der Sicherung ist unlesbar.") from exc
    return manifest


def read_envelope(folder: Path) -> dict:
    try:
        envelope = json.loads((folder / ENVELOPE).read_text(encoding="utf-8"))
        if envelope.get("format") != FORMAT:
            raise ValueError("format")
        base64.b64decode(envelope["salt"])
    except (OSError, ValueError, KeyError, TypeError, AttributeError) as exc:
        raise BackupError("In diesem Ordner liegt keine lesbare Ægis-Sicherung.", 404) from exc
    return envelope


def _sync_file(path: Path) -> None:
    """Really on the disk, not only in the cache – someone may pull the plug right afterwards."""
    try:
        fd = os.open(path, os.O_RDWR if os.name == "nt" else os.O_RDONLY)
    except OSError:
        return
    try:
        os.fsync(fd)
    except OSError:
        pass
    finally:
        os.close(fd)


def _copy(source: Path, target: Path) -> None:
    with source.open("rb") as src, target.open("wb") as dst:
        shutil.copyfileobj(src, dst, migration.CHUNK)
        dst.flush()
        os.fsync(dst.fileno())


# --- Disks ------------------------------------------------------------------------------------------------------------
def _unescape(text: str) -> str:
    return re.sub(r"\\([0-7]{3})", lambda m: chr(int(m.group(1), 8)), text)


def mount_points() -> list[Path]:
    """External disks the operating system has mounted."""
    if sys.platform == "darwin":
        root = Path("/Volumes")
        return [p for p in sorted(root.iterdir()) if p.is_dir() and not p.is_symlink()] if root.is_dir() else []
    if os.name == "nt":
        system = os.environ.get("SystemDrive", "C:").upper()
        return [Path(f"{letter}:\\") for letter in "DEFGHIJKLMNOPQRSTUVWXYZ"
                if f"{letter}:" != system and os.path.exists(f"{letter}:\\")]
    found: list[Path] = []
    try:
        lines = Path("/proc/self/mounts").read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return found
    for line in lines:
        parts = line.split()
        if len(parts) < 3 or parts[2] in PSEUDO_FS:
            continue
        path = _unescape(parts[1])
        if path.startswith(("/media/", "/mnt/", "/run/media/")) and Path(path) not in found:
            found.append(Path(path))
    return sorted(found)


def _disk(core: "Core", path: Path) -> dict:
    usage = shutil.disk_usage(path)
    same = os.stat(path).st_dev == os.stat(core.config.data_dir).st_dev
    return {"pfad": str(path), "frei": usage.free, "gesamt": usage.total, "gleiche_platte": same,
            # deploy/backup-disk.sh gives Ægis only its own folder on the disk, not the whole disk
            "beschreibbar": os.access(path, os.W_OK) or os.access(path / TARGET_DIR, os.W_OK)}


def targets(core: "Core") -> list[dict]:
    out = []
    for path in mount_points():
        try:
            out.append(_disk(core, path))
        except OSError:
            continue
    return out


def _backups_in(folder: Path) -> list[Path]:
    """Finished backups, newest first. Unfinished ones have another name and never count."""
    try:
        return sorted((p for p in folder.iterdir() if _NAME.match(p.name) and (p / ENVELOPE).is_file()), reverse=True)
    except OSError:
        return []


def _entry(path: Path) -> dict:
    try:
        envelope = read_envelope(path)
    except BackupError:
        return {"ordner": str(path), "name": path.name, "am": None, "bytes": 0, "lesbar": False}
    return {"ordner": str(path), "name": path.name, "am": envelope.get("created_at"), "bytes": envelope.get("bytes", 0),
            "version": envelope.get("version", ""), "geraet": envelope.get("device", ""), "lesbar": True}


def found_backups(root: Path | None = None) -> list[dict]:
    """Backups of any Ægis on the connected disks (or below ``root``) – for restoring on a new device."""
    roots = [root] if root else mount_points()
    out: list[dict] = []
    for base in roots:
        if _NAME.match(base.name) and (base / ENVELOPE).is_file():
            out.append(_entry(base))
            continue
        for parent in (base / TARGET_DIR, base):
            try:
                folders = [parent, *(p for p in parent.iterdir() if p.is_dir())]
            except OSError:
                continue
            hits = [_entry(p) for folder in folders for p in _backups_in(folder)]
            if hits:
                out += hits
                break
    return sorted((e for e in out if e["lesbar"]), key=lambda e: e["am"] or 0, reverse=True)


# --- Service ------------------------------------------------------------------------------------------------------------
class BackupService:
    def __init__(self, core: "Core"):
        self.core = core
        self.base = core.config.data_dir / FOLDER
        self._lock = threading.Lock()   # one run at a time
        self._state = threading.Lock()  # reading and writing config.json
        self.running: dict | None = None

    # --- Configuration ---
    @property
    def _file(self) -> Path:
        return self.base / "config.json"

    def config(self) -> dict:
        try:
            data = json.loads(self._file.read_text(encoding="utf-8"))
            return data if isinstance(data, dict) else {}
        except (OSError, ValueError):
            return {}

    def _save(self, **values: Any) -> dict:
        with self._state:
            data = {**self.config(), **values}
            self.base.mkdir(mode=0o700, parents=True, exist_ok=True)
            migration._write_private(self._file, json.dumps(data))
            return data

    def configured(self) -> bool:
        return bool(self.config().get("key"))

    def _key(self) -> tuple[bytes, bytes]:
        config = self.config()
        if not config.get("key"):
            raise BackupError("Es ist noch keine Sicherung eingerichtet.", 409)
        return base64.b64decode(self.core.keys.decrypt(config["key"])), base64.b64decode(config["salt"])

    def setup(self, path: str, code: str = "") -> dict:
        """Chooses the disk and creates the backup code (returned once, never again). With ``code`` an existing one is
        kept, e.g. after a restore."""
        root = Path((path or "").strip()).expanduser()
        if not path or not root.is_absolute() or not root.is_dir():
            raise BackupError("Diesen Ordner gibt es nicht. Ist die Festplatte angeschlossen?")
        root = root.resolve()
        data = self.core.config.data_dir.resolve()
        if root == data or data in root.parents:
            raise BackupError("Die Sicherung darf nicht im Datenordner von Ægis liegen.")
        with self._lock:
            old = self.config()
            node = old.get("id") or secrets.token_hex(4)
            own = root / TARGET_DIR / f"{_slug(device_label())}-{node}"
            try:
                own.mkdir(mode=0o700, parents=True, exist_ok=True)
                marker = own / MARKER
                marker.write_text(json.dumps({"format": FORMAT, "id": node}), encoding="utf-8")
                _sync_file(marker)
            except OSError as exc:
                raise BackupError("Ægis darf auf diese Festplatte nicht schreiben. Auf dem Pi einmal ausführen:  "
                                  "sudo ./deploy/install.sh --sicherung /dev/sda1  (Name der Platte: lsblk)", 403) from exc
            shown = ""
            if code or not old.get("key"):
                raw = _normalize(code) if code else migration.normalize_code(migration.new_code())
                salt = secrets.token_bytes(16)
                self._save(key=self.core.keys.encrypt(_b64(code_key(raw, salt))), salt=_b64(salt))
                shown = "" if code else migration.format_code(raw)
            self._save(ziel=str(root), ordner=str(own), id=node, an=True, stunde=old.get("stunde", 3), fehler="",
                       fehler_seit=None, eingerichtet_am=old.get("eingerichtet_am") or time.time())
        return {**self.status(), "code": shown}

    def configure(self, *, on: bool | None = None, hour: int | None = None) -> dict:
        self._key()
        values: dict[str, Any] = {}
        if on is not None:
            values["an"] = bool(on)
        if hour is not None:
            if not 0 <= int(hour) <= 23:
                raise BackupError("Die Uhrzeit liegt zwischen 0 und 23.")
            values["stunde"] = int(hour)
        self._save(**values)
        return self.status()

    def new_code(self) -> dict:
        """A new code for all backups from now on; older ones keep opening with the old code."""
        self._key()
        with self._lock:
            raw, salt = migration.normalize_code(migration.new_code()), secrets.token_bytes(16)
            self._save(key=self.core.keys.encrypt(_b64(code_key(raw, salt))), salt=_b64(salt))
        return {**self.status(), "code": migration.format_code(raw)}

    def check_code(self, code: str) -> bool:
        key, salt = self._key()
        return secrets.compare_digest(code_key(_normalize(code), salt), key)

    # --- Where ---
    def folder(self) -> Path:
        """This device's folder on the disk – only if the disk is really connected."""
        config = self.config()
        own = Path(config.get("ordner") or "/nonexistent")
        try:
            marker = json.loads((own / MARKER).read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            raise BackupError("Die Sicherungs-Festplatte ist nicht angeschlossen.", 409) from exc
        if marker.get("id") != config.get("id"):
            raise BackupError("Auf der Festplatte liegen Sicherungen eines anderen Ægis.", 409)
        return own

    # --- Back up ---
    def _step(self, kind: str, step: str, percent: float) -> None:
        self.running = {"art": kind, "schritt": step, "prozent": round(percent), "seit": (self.running or {}).get("seit") or time.time()}

    def backup(self) -> dict:
        """One complete backup. Raises BackupError; the caller records it (``run``)."""
        key, salt = self._key()
        own = self.folder()
        data_dir = self.core.config.data_dir
        size = migration.summary(self.core)["bytes"]
        for where, label in ((data_dir, "auf dem Gerät"), (own, "auf der Sicherungs-Festplatte")):
            while shutil.disk_usage(where).free < size * 1.1 + RESERVE:
                backups = _backups_in(own)
                if where is own and len(backups) > KEEP_AT_LEAST:
                    shutil.rmtree(backups[-1], ignore_errors=True)
                    continue
                raise BackupError(f"Zu wenig Platz {label}: nötig sind etwa {round((size * 1.1 + RESERVE) / 1e6)} MB.", 507)
        for leftover in own.glob(f"{UNFINISHED}*"):
            shutil.rmtree(leftover, ignore_errors=True)
        work = data_dir / f"{migration.OUTBOX_PREFIX}{secrets.token_hex(6)}"  # leftovers are removed at the next start
        created = time.time()
        fresh = own / f"{UNFINISHED}{secrets.token_hex(4)}"
        try:
            self._step("sicherung", "packen", 5)
            bundle = migration.export_bundle(self.core, work)
            fresh.mkdir(mode=0o700)
            done, total = 0, max(1, bundle.total)
            for index, (_, path) in enumerate(bundle.files):
                self._step("sicherung", "kopieren", 40 + 50 * done / total)
                _copy(path, fresh / f"{index:03d}.db")
                done += path.stat().st_size
            self._step("sicherung", "abschliessen", 92)
            envelope = seal(bundle.manifest, key, salt, created_at=created, version=__version__, bytes=bundle.total,
                            device=device_label())
            (fresh / ENVELOPE).write_text(json.dumps(envelope), encoding="utf-8")
            _sync_file(fresh / ENVELOPE)
            name = time.strftime("%Y-%m-%d_%H%M%S", time.localtime(created))
            while (own / name).exists():  # two runs within one second
                created += 1
                name = time.strftime("%Y-%m-%d_%H%M%S", time.localtime(created))
            os.replace(fresh, own / name)
            if os.name != "nt":
                _sync_file(own)
        finally:
            shutil.rmtree(work, ignore_errors=True)
            shutil.rmtree(fresh, ignore_errors=True)
        self.prune(own)
        return _entry(own / name)

    @staticmethod
    def prune(own: Path) -> list[str]:
        """Keeps the newest backup of each of the last days, weeks and months; everything else goes."""
        backups = _backups_in(own)
        keep = set(backups[:KEEP_AT_LEAST])
        for pattern, limit in (("%Y-%m-%d", DAILY), ("%G-%V", WEEKLY), ("%Y-%m", MONTHLY)):
            seen: set[str] = set()
            for path in backups:
                slot = time.strftime(pattern, time.strptime(path.name, "%Y-%m-%d_%H%M%S"))
                if slot not in seen and len(seen) < limit:
                    seen.add(slot)
                    keep.add(path)
        gone = [path for path in backups if path not in keep]
        for path in gone:
            shutil.rmtree(path, ignore_errors=True)
        return [path.name for path in gone]

    # --- Restore test ---
    def _load(self, folder: Path, key: bytes, kind: str) -> tuple[dict, list[tuple[str, Path]]]:
        """Opens the envelope and checks every file on the disk against its size and checksum."""
        manifest = unseal(read_envelope(folder), key)
        try:
            files = migration._validate_manifest(manifest)
        except migration.MigrationError as exc:
            raise BackupError("Der Umschlag der Sicherung ist unvollständig.") from exc
        staged = []
        for index, entry in enumerate(files):
            self._step(kind, "lesen", 5 + 45 * index / len(files))
            path = folder / f"{index:03d}.db"
            if not path.is_file() or path.stat().st_size != entry["size"] or _sha256_uncached(path) != entry["sha256"]:
                raise BackupError(f"Die Sicherung ist beschädigt: {entry['name']} stimmt nicht mit der Prüfsumme überein.")
            staged.append((entry["name"], path))
        return manifest, staged

    def test(self, folder: Path | None = None) -> dict:
        """The restore test: newest backup → temporary folder → open it like after a real restore → compare."""
        key, _ = self._key()
        if folder is None:
            backups = _backups_in(self.folder())
            if not backups:
                raise BackupError("Es gibt noch keine Sicherung zum Prüfen.", 409)
            folder = backups[0]
        manifest, staged = self._load(folder, key, "probe")
        size = sum(entry["size"] for entry in manifest["files"])
        data_dir = self.core.config.data_dir
        if shutil.disk_usage(data_dir).free < size * 2.2 + RESERVE:
            raise BackupError("Zu wenig Platz auf dem Gerät für die Probe-Wiederherstellung.", 507)
        work = data_dir / f"{migration.OUTBOX_PREFIX}{secrets.token_hex(6)}"
        try:
            work.mkdir(mode=0o700)
            ring = KeyRing(bytes.fromhex(manifest["transfer_key"]))
            stranger = SimpleNamespace(keys=KeyRing(secrets.token_bytes(32)))  # a new device with a new master key
            restored: dict[str, Path] = {}
            for index, (name, path) in enumerate(staged):
                self._step("probe", "wiederherstellen", 50 + 40 * index / len(staged))
                local = work / f"{index:03d}.eingang"  # SQLite writes next to an open database – never on the backup itself
                _copy(path, local)
                migration._rekey(stranger, local, work / "neu" / name, name, ring, manifest.get("reencrypt", {}).get(name, []))
                local.unlink(missing_ok=True)
                restored[name] = work / "neu" / name
            self._step("probe", "vergleichen", 92)
            counts = _count(restored, stranger.keys)
            wrong = [name for name, number in manifest.get("counts", {}).items() if counts.get(name) != number]
            if wrong:
                raise BackupError(f"Die wiederhergestellten Daten sind nicht vollständig ({', '.join(wrong)}).")
        except migration.MigrationError as exc:
            raise BackupError(str(exc)) from exc
        finally:
            shutil.rmtree(work, ignore_errors=True)
        return {"name": folder.name, "zahlen": counts}

    # --- Restore ---
    def restore(self, folder: str, code: str, *, replace: bool, continue_backups: bool = True) -> dict:
        """Puts a backup in place. The present data stays in the data directory (``vor-uebernahme-…``) if ``replace``."""
        path = Path((folder or "").strip())
        if not path.is_absolute():
            raise BackupError("Diese Sicherung gibt es nicht.", 404)
        envelope = read_envelope(path)
        raw = _normalize(code)
        if not self._lock.acquire(blocking=False):
            raise BackupError("Es läuft gerade eine Sicherung oder Prüfung. Bitte gleich noch einmal.", 409)
        try:
            self._step("wiederherstellen", "lesen", 2)
            manifest, staged = self._load(path, code_key(raw, base64.b64decode(envelope["salt"])), "wiederherstellen")
            size = sum(entry["size"] for entry in manifest["files"])
            if shutil.disk_usage(self.core.config.data_dir).free < size * 2.2 + RESERVE:
                raise BackupError("Zu wenig Platz auf dem Gerät für die Wiederherstellung.", 507)
            work = self.core.config.data_dir / f"{migration.OUTBOX_PREFIX}{secrets.token_hex(6)}"
            try:
                work.mkdir(mode=0o700)
                local = []
                for index, (name, source) in enumerate(staged):
                    self._step("wiederherstellen", "kopieren", 50 + 30 * index / len(staged))
                    _copy(source, work / f"{index:03d}.db")
                    local.append((name, work / f"{index:03d}.db"))
                self._step("wiederherstellen", "einsetzen", 85)
                migration.install_files(self.core, local, manifest, replace=replace)
            except migration.MigrationError as exc:
                raise BackupError(str(exc)) from exc
            finally:
                shutil.rmtree(work, ignore_errors=True)
        finally:
            self.running = None
            self._lock.release()
        summary = manifest.get("summary", {})
        self.core.audit("backup_restored", f"{path.name}: {summary.get('users', 0)} Konten, "
                        f"{summary.get('knowledge_bases', 0)} Wissensdatenbanken")
        if continue_backups and not self.configured() and path.parent.parent.name == TARGET_DIR:
            try:  # new device, same disk, same code: carry on without setting anything up again
                self.setup(str(path.parent.parent.parent), raw)
            except BackupError:
                log.warning("Backups could not be continued on the same disk", exc_info=True)
        return {"ok": True, "summary": summary, "version": manifest.get("version", "")}

    # --- Runs ---
    def run(self, kind: str) -> dict:
        """``sicherung`` or ``probe`` with its result noted for the status. Never raises BackupError."""
        if not self._lock.acquire(blocking=False):
            return self.status()
        started = time.time()
        try:
            self.running = None
            self._step(kind, "start", 1)
            result = self.backup() if kind == "sicherung" else self.test()
        except Exception as exc:  # noqa: BLE001 – a full or unplugged disk raises all kinds of OSError
            if not isinstance(exc, BackupError):
                log.exception("Backup (%s)", kind)
            text = str(exc) if isinstance(exc, BackupError) else f"{type(exc).__name__}: {exc}"
            if kind == "sicherung":
                self._save(fehler=text, fehler_seit=self.config().get("fehler_seit") or started, versuch_am=started)
            else:
                self._save(probe={"am": started, "ok": False, "meldung": text}, probe_versuch_am=started)
                self._tell(f"probe:{int(started)}", f"Probe-Wiederherstellung fehlgeschlagen: {text}")
        else:
            if kind == "sicherung":
                self._save(fehler="", fehler_seit=None, versuch_am=started, letzte=result, letzte_dauer=time.time() - started)
            else:
                self._save(probe={"am": started, "ok": True, "name": result["name"], "zahlen": result["zahlen"],
                                  "dauer": time.time() - started}, probe_versuch_am=started)
        finally:
            self.running = None
            self._lock.release()
        return self.status()

    def start(self, kind: str) -> dict:
        self._key()
        if self._lock.locked():
            raise BackupError("Es läuft gerade schon eine Sicherung oder Prüfung.", 409)
        self.folder()
        threading.Thread(target=self.run, args=(kind,), name=f"aegis-{kind}", daemon=True).start()
        for _ in range(40):  # the answer should already say that it runs
            if self.running:
                break
            time.sleep(0.01)
        return self.status()

    # --- Schedule ---
    def due(self, now: float | None = None) -> str:
        """What is to be done now: ``sicherung``, ``probe`` or nothing."""
        now = time.time() if now is None else now
        config = self.config()
        if not config.get("key") or not config.get("an", True) or self.core.sync.is_client():
            return ""
        if config.get("fehler") and now - (config.get("versuch_am") or 0) < RETRY_AFTER:
            return ""
        day = time.localtime(now)
        slot = time.mktime((day.tm_year, day.tm_mon, day.tm_mday, int(config.get("stunde", 3)), 0, 0, 0, 0, -1))
        if slot > now:
            slot -= 86400
        last = (config.get("letzte") or {}).get("am") or 0
        if last < slot:
            return "sicherung"
        probe = config.get("probe") or {}
        wait = TEST_EVERY if probe.get("ok") else 86400
        if now - (config.get("probe_versuch_am") or 0) >= wait:
            return "probe"
        return ""

    def tick(self, now: float | None = None) -> str:
        now = time.time() if now is None else now
        todo = self.due(now)
        if todo:
            self.run(todo)
        self.warn(now)
        return todo

    def warn(self, now: float) -> None:
        config = self.config()
        if not config.get("key") or not config.get("an", True) or self.core.sync.is_client():
            return
        last = (config.get("letzte") or {}).get("am") or config.get("eingerichtet_am") or now
        if now - last > WARN_AFTER:
            reason = f" Grund: {config['fehler']}" if config.get("fehler") else ""
            self._tell(f"alt:{int(last)}", f"Seit {round((now - last) / 86400)} Tagen gibt es keine neue Sicherung von Ægis.{reason}")

    def _tell(self, key: str, text: str) -> None:
        """One message per incident, to every administrator (bell, phone, Telegram)."""
        if self.config().get("gemeldet") == key:
            return
        self._save(gemeldet=key)
        for row in self.core.db.q("SELECT id FROM users WHERE role = 'admin' AND active = 1"):
            self.core.notify(row["id"], text, "/#/einstellungen?tab=sicherung", title="Ægis-Sicherung", urgent=True)

    async def loop(self) -> None:
        await asyncio.sleep(120)
        while True:
            try:
                await asyncio.to_thread(self.tick)
            except Exception:  # noqa: BLE001
                log.exception("Backup loop")
            await asyncio.sleep(TICK)

    # --- Status ---
    def status(self) -> dict:
        config = self.config()
        base = {"version": __version__, "geraet": device_label(), "datenmenge": migration.summary(self.core)["bytes"],
                "gekoppelt": self.core.sync.is_client()}
        if not config.get("key"):
            return {**base, "eingerichtet": False, "zustand": "aus", "platten": targets(self.core)}
        out: dict[str, Any] = {
            **base, "eingerichtet": True, "an": config.get("an", True), "stunde": config.get("stunde", 3),
            "ziel": config.get("ziel", ""), "letzte": config.get("letzte"), "letzte_dauer": config.get("letzte_dauer"),
            "probe": config.get("probe"), "fehler": config.get("fehler", ""), "laeuft": self.running,
            "sicherungen": [], "platte": None, "platten": targets(self.core),
        }
        try:
            own = self.folder()
            out["sicherungen"] = [_entry(path) for path in _backups_in(own)]
            out["platte"] = _disk(self.core, own)
            connected = True
        except (BackupError, OSError):
            connected = False
        last = (out["letzte"] or {}).get("am") or 0
        late = time.time() - (last or config.get("eingerichtet_am") or time.time()) > WARN_AFTER
        out["zustand"] = ("laeuft" if self.running else "pausiert" if not out["an"] else "platte_fehlt" if not connected
                          else "fehler" if out["fehler"] or (out["probe"] or {}).get("ok") is False
                          else "veraltet" if late else "ok" if last else "neu")
        return out


def _slug(text: str) -> str:
    return re.sub(r"[^A-Za-z0-9-]+", "-", text).strip("-")[:40] or "aegis"


def device_label() -> str:
    try:
        return socket.gethostname().split(".")[0] or "aegis"
    except OSError:  # pragma: no cover
        return "aegis"


def _sha256_uncached(path: Path) -> str:
    """Checksum of what is on the disk: the system is asked to forget its cached copy first."""
    digest = hashlib.sha256()
    with path.open("rb") as fh:
        if hasattr(os, "posix_fadvise"):
            try:
                os.posix_fadvise(fh.fileno(), 0, 0, os.POSIX_FADV_DONTNEED)
            except OSError:
                pass
        while chunk := fh.read(migration.CHUNK):
            digest.update(chunk)
    return digest.hexdigest()


def _count(files: dict[str, Path], keys: KeyRing) -> dict:
    main = Database(files["aegis.db"], keys.derive("db:main"), MAIN_SCHEMA)
    try:
        counts = {name: main.val(f"SELECT count(*) FROM {table}") for name, table in
                  (("users", "users"), ("conversations", "conversations"), ("todos", "todos"))}
        # the sealed values must open with the new device's key
        for row in main.q("SELECT value FROM settings"):
            if KeyRing.is_encrypted(str(row["value"])):
                keys.decrypt(row["value"])
    finally:
        main.close()
    counts["documents"] = counts["knowledge_bases"] = 0
    for name, path in files.items():
        if name == "aegis.db":
            continue
        kb = Database(path, keys.derive(migration.purpose_for(name)))
        try:
            counts["documents"] += kb.val("SELECT count(*) FROM documents")
        finally:
            kb.close()
        counts["knowledge_bases"] += 1
    return counts


def backups(core: "Core") -> BackupService:
    service = getattr(core, "_backups", None)
    if service is None:
        service = core._backups = BackupService(core)
    return service


# --- Mac and PC show the server's backups -----------------------------------------------------------------------------
_SUMMARY = ("eingerichtet", "zustand", "an", "stunde", "ziel", "letzte", "probe", "fehler", "laeuft", "platte", "geraet", "datenmenge",
            "sicherungen")


def summary(core: "Core") -> dict:
    status = backups(core).status()
    return {key: status[key] for key in _SUMMARY if key in status}


def overview(core: "Core") -> dict:
    """On the server its own state, on a paired Mac or PC the server's – there the data is complete."""
    if not core.sync.is_client():
        return {"ort": "hier", **backups(core).status()}
    from .sync import SyncError

    where = (core.sync.client() or {}).get("server_name") or "Pi"
    try:
        return {"ort": "server", "server": where, "erreichbar": True, **core.sync.remote("GET", "/api/sync/sicherung", timeout=6)}
    except SyncError as exc:
        return {"ort": "server", "server": where, "erreichbar": False, "eingerichtet": False, "zustand": "unbekannt", "meldung": str(exc)}


def start(core: "Core", kind: str) -> dict:
    if kind not in ("sicherung", "probe"):
        raise BackupError("Unbekannte Aktion.")
    if not core.sync.is_client():
        return {"ort": "hier", **backups(core).start(kind)}
    from .sync import SyncError

    try:
        return {"ort": "server", "erreichbar": True, **core.sync.remote("POST", "/api/sync/sicherung/start", {"art": kind})}
    except SyncError as exc:
        raise BackupError(str(exc), 502 if exc.status >= 500 else exc.status) from exc


def progress_items(core: "Core", user: dict) -> list[dict]:
    """For /status in Telegram, the chat and “Läuft gerade”."""
    running = backups(core).running
    if user.get("role") != "admin" or not running:
        return []
    title = {"probe": "Probe-Wiederherstellung", "wiederherstellen": "Wiederherstellung"}.get(running["art"], "Sicherung")
    return [{"titel": title, "prozent": running["prozent"], "stand": "", "link": "#/einstellungen?tab=sicherung"}]


# --- Command line -------------------------------------------------------------------------------------------------------
def main(argv: list[str] | None = None) -> int:
    import argparse

    parser = argparse.ArgumentParser(prog="python -m aegis.sicherung", description="Ægis-Sicherungen ansehen.")
    parser.add_argument("ordner", nargs="?", help="Festplatte oder Ordner (Standard: alle angeschlossenen Festplatten)")
    args = parser.parse_args(argv)
    hits = found_backups(Path(args.ordner).resolve() if args.ordner else None)
    for hit in hits:
        when = time.strftime("%d.%m.%Y %H:%M", time.localtime(hit["am"])) if hit["am"] else "?"
        print(f"{when}  {hit['bytes'] / 1e6:8.1f} MB  Ægis {hit.get('version') or '?'}  {hit['ordner']}")
    if not hits:
        print("Keine Ægis-Sicherung gefunden.")
    return 0 if hits else 1


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
