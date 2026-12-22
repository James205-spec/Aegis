"""Model folder: where the local models live on this computer, open it in Explorer/Finder, drop new models in.

A page to open the folder of the local models and put another model in; downloads also work through Ollama.

Two folders
-----------
* **Ollama folder** (``ollama_dir``): where Ollama keeps its models (``OLLAMA_MODELS``, otherwise ``~/.ollama/models``;
  Linux service: ``/usr/share/ollama/.ollama/models``). ``manifests/`` names the models, ``blobs/`` holds the files
  under their checksum – the model weights of ``qwen3:8b`` are one ``sha256-…`` file there (``model_file``). Copying
  ``manifests`` and ``blobs`` of another computer into it is enough: Ollama lists those models right away.
* **Inbox** (``inbox_dir``): a plain folder for new models – in the app ``~/Ægis Modelle``, on a server
  ``<data>/modelle-eingang``. A ``.gguf`` file or a folder with Hugging-Face safetensors (``config.json`` +
  ``*.safetensors``) placed there becomes an Ollama model: by click, or by itself once the copy is complete
  (``local_inbox_auto``). The file stays where it is; Ollama keeps its own copy.

Opening a folder in Explorer/Finder only works where Ægis runs as an app on the same computer (``can_open``). The
paths come from Ægis itself, never from the request – the browser only says *which* folder.
"""
from __future__ import annotations

import asyncio
import ipaddress
import json
import logging
import os
import platform
import re
import shutil
import subprocess
import time
import urllib.request
import zipfile
from pathlib import Path
from typing import TYPE_CHECKING, Any
from urllib.parse import urlparse

from ..db import now
from . import models
from .ollama import OllamaError

if TYPE_CHECKING:  # pragma: no cover
    from ..core import Core
    from .service import LocalAI

log = logging.getLogger("aegis.localai.ordner")

INBOX_NAME = "Ægis Modelle"
MODEL_EXTENSIONS = (".gguf",)
FOLDER_FILES = (".safetensors", ".json", ".model", ".txt", ".tiktoken")
PARTIAL = (".part", ".crdownload", ".download", ".tmp", ".partial", ".opdownload")
STABLE_SECONDS = 8.0       # so long a file must keep its size before Ægis takes it over by itself
GGUF_MAGIC = b"GGUF"
MAX_LISTED = 60
OLLAMA_SETUP_URL = "https://ollama.com/download/OllamaSetup.exe"
OLLAMA_MAC_URL = "https://ollama.com/download/Ollama-darwin.zip"
OLLAMA_LINUX = "curl -fsSL https://ollama.com/install.sh | sh"


class FolderError(Exception):
    def __init__(self, message: str, status: int = 400):
        super().__init__(message)
        self.status = status


# --- Where the folders are --------------------------------------------------------------------------------------------
def _system() -> str:
    return {"Darwin": "macos", "Windows": "windows"}.get(platform.system(), "linux")


def _windows_user_env(name: str) -> str:
    """A user variable set in the Windows settings (Ollama reads ``OLLAMA_MODELS`` from there as well)."""
    if os.name != "nt":
        return ""
    try:
        import winreg  # type: ignore[import-not-found]

        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, "Environment") as key:
            return str(winreg.QueryValueEx(key, name)[0])
    except OSError:
        return ""


def ollama_dir() -> Path:
    """Ollama's model folder on this computer (even if it does not exist yet)."""
    custom = os.environ.get("OLLAMA_MODELS") or _windows_user_env("OLLAMA_MODELS")
    if custom:
        return Path(os.path.expandvars(custom)).expanduser()
    mine = Path.home() / ".ollama" / "models"
    service = Path("/usr/share/ollama/.ollama/models")  # Linux install script: Ollama runs as user "ollama"
    if _system() == "linux" and not mine.exists() and service.exists():
        return service
    return mine


def inbox_dir(core: "Core") -> Path:
    """The folder for new models: in the app next to the user's files, on a server in the data folder."""
    custom = os.environ.get("AEGIS_MODEL_INBOX")
    if custom:
        return Path(custom).expanduser()
    if core.config.desktop_token:
        return Path.home() / INBOX_NAME
    return Path(core.config.data_dir) / "modelle-eingang"


def _loopback(url: str) -> bool:
    host = (urlparse(url).hostname or "").lower()
    if host == "localhost":
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def ollama_here(core: "Core") -> bool:
    """Does Ollama run on this very computer (so its folder is on this disk)?"""
    return _loopback(core.get("ollama_url") or "http://127.0.0.1:11434")


def can_open(core: "Core") -> bool:
    """Explorer/Finder can only open where Ægis runs as an app on the user's own computer (not on the Pi)."""
    return bool(core.config.desktop_token) or os.environ.get("AEGIS_OPEN_FOLDERS") == "1"


def _launch(args: list[str]) -> None:
    """Starts Explorer, Finder or the file manager (separate function so tests can replace it)."""
    flags = 0x00000008 | 0x00000200 if os.name == "nt" else 0  # DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP
    subprocess.Popen(args, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, close_fds=True,  # noqa: S603
                     creationflags=flags, start_new_session=os.name != "nt")


def reveal(path: Path, select: bool = False) -> None:
    """Opens the folder – with ``select`` the folder of the file, with the file highlighted."""
    system = _system()
    if system == "windows":
        _launch(["explorer.exe", f"/select,{path}"] if select else ["explorer.exe", str(path)])
    elif system == "macos":
        _launch(["open", "-R", str(path)] if select else ["open", str(path)])
    else:
        opener = shutil.which("xdg-open") or shutil.which("gio")
        if not opener:
            raise FolderError("Auf diesem Rechner gibt es keinen Dateimanager, den Ægis öffnen kann.", 501)
        target = path.parent if select else path
        _launch([opener, "open", str(target)] if opener.endswith("gio") else [opener, str(target)])


# --- What is in the Ollama folder ---------------------------------------------------------------------------------------
def _manifest(root: Path, name: str) -> Path:
    """qwen3:8b → manifests/registry.ollama.ai/library/qwen3/8b; user/model:tag and hf.co/… likewise."""
    base, _, tag = name.partition(":")
    parts = [p for p in base.split("/") if p and p not in (".", "..")]
    if not parts:
        raise FolderError("Unbekanntes Modell.")
    if "." in parts[0] and len(parts) > 1:  # hf.co/…, eigene Registry
        host, rest = parts[0], parts[1:]
    else:
        host, rest = "registry.ollama.ai", (["library"] if len(parts) == 1 else []) + parts
    tag = re.sub(r"[^A-Za-z0-9._-]", "", tag or "latest") or "latest"
    return root / "manifests" / host / Path(*rest) / tag


def model_file(name: str, root: Path | None = None) -> Path | None:
    """The file with the weights of a model (a ``sha256-…`` file under ``blobs``), if this computer has it."""
    root = root or ollama_dir()
    try:
        data = json.loads(_manifest(root, name).read_text(encoding="utf-8"))
    except (OSError, ValueError, FolderError):
        return None
    for layer in data.get("layers") or []:
        if str(layer.get("mediaType", "")).endswith(".model"):
            digest = str(layer.get("digest") or "")
            if re.fullmatch(r"sha256:[a-f0-9]{64}", digest):
                blob = root / "blobs" / digest.replace(":", "-")
                return blob if blob.exists() else None
    return None


def _folder_bytes(path: Path) -> int:
    try:
        return sum(entry.stat().st_size for entry in os.scandir(path) if entry.is_file())
    except OSError:
        return 0


def _free_bytes(path: Path) -> int:
    probe = path
    while not probe.exists() and probe != probe.parent:
        probe = probe.parent
    try:
        return shutil.disk_usage(probe).free
    except OSError:
        return 0


# --- Inbox -----------------------------------------------------------------------------------------------------------
def _key(path: Path, size: int, mtime: float) -> str:
    return f"{path.name}|{size}|{int(mtime)}"


def suggest_label(filename: str) -> str:
    """„Qwen3-8B-Instruct-Q4_K_M.gguf“ → „Qwen3-8B-Instruct-Q4_K_M“."""
    stem = filename[:-5] if filename.lower().endswith(".gguf") else filename
    return models.clean_label(stem) or "Eigenes Modell"


def _gguf_ok(path: Path) -> bool:
    try:
        with open(path, "rb") as handle:
            return handle.read(4) == GGUF_MAGIC
    except OSError:
        return False


def _locked(path: Path) -> bool:
    """Windows: Explorer keeps a file locked while it is still being copied."""
    if os.name != "nt":
        return False
    try:
        with open(path, "ab"):
            return False
    except PermissionError:
        return True
    except OSError:
        return False


def _folder_model(path: Path) -> dict[str, Path]:
    """Files of a Hugging-Face folder (safetensors + config) or a folder with one GGUF file."""
    files = {p.relative_to(path).as_posix(): p for p in sorted(path.rglob("*"))
             if p.is_file() and not p.name.startswith(".") and p.suffix.lower() in FOLDER_FILES + MODEL_EXTENSIONS}
    ggufs = {k: v for k, v in files.items() if v.suffix.lower() == ".gguf"}
    if len(ggufs) == 1:
        return ggufs
    if any(p.suffix.lower() == ".safetensors" for p in files.values()) and "config.json" in files:
        return {k: v for k, v in files.items() if v.suffix.lower() != ".gguf"}
    return {}


class Modellordner:
    """Inbox state (what was taken over, what is running) and the takeover itself."""

    def __init__(self, service: "LocalAI"):
        self.service = service
        self.core = service.core
        self.jobs: dict[str, dict] = {}
        self._tasks: dict[str, asyncio.Task] = {}
        self._sizes: dict[str, tuple[int, float]] = {}  # name → (size, when first seen with that size)
        self.install: dict[str, Any] = {"status": "", "done": 0, "total": 0, "error": ""}

    # Taken-over files survive a restart (so nothing is imported twice) – per device, not synchronised
    def _done_file(self) -> Path:
        return Path(self.core.config.data_dir) / "lokale-ki" / "eingang.json"

    def _done(self) -> dict[str, dict]:
        try:
            data = json.loads(self._done_file().read_text(encoding="utf-8"))
            return data if isinstance(data, dict) else {}
        except (OSError, ValueError):
            return {}

    def _remember(self, key: str, entry: dict) -> None:
        done = self._done()
        done[key] = entry
        target = self._done_file()
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(json.dumps(dict(list(done.items())[-300:]), ensure_ascii=False, indent=1), encoding="utf-8")

    def auto(self) -> bool:
        return self.core.get_bool("local_inbox_auto")

    def entries(self) -> list[dict]:
        """What lies in the inbox right now – with state (new, still copying, running, taken over, error)."""
        root = inbox_dir(self.core)
        if not root.is_dir():
            return []
        done = self._done()
        out: list[dict] = []
        seen: set[str] = set()
        try:
            children = sorted(root.iterdir(), key=lambda p: p.name.lower())
        except OSError:
            return []
        for path in children:
            if path.name.startswith((".", "~")) or path.name.lower().endswith(PARTIAL):
                continue
            if path.is_file() and path.suffix.lower() in MODEL_EXTENSIONS:
                kind, files = "gguf", {path.name: path}
            elif path.is_dir():
                files = _folder_model(path)
                if not files:
                    continue
                kind = "gguf" if len(files) == 1 and next(iter(files.values())).suffix.lower() == ".gguf" else "safetensors"
            else:
                continue
            try:
                stats = [p.stat() for p in files.values()]
            except OSError:
                continue
            size = sum(s.st_size for s in stats)
            mtime = max(s.st_mtime for s in stats)
            key = _key(path, size, mtime)
            seen.add(path.name)
            previous = self._sizes.get(path.name)
            if not previous or previous[0] != size:
                self._sizes[path.name] = (size, time.monotonic())
            steady = time.monotonic() - self._sizes[path.name][1] >= STABLE_SECONDS and time.time() - mtime >= STABLE_SECONDS
            ready = steady and not any(_locked(p) for p in files.values())
            valid = kind != "gguf" or all(_gguf_ok(p) for p in files.values() if p.suffix.lower() == ".gguf")
            entry = {"key": key, "file": path.name, "kind": kind, "folder": path.is_dir(), "size": size,
                     "modified": mtime, "files": len(files), "label": suggest_label(path.name),
                     "state": "neu", "model": "", "error": "", "phase": "", "done": 0, "total": 0}
            job = self.jobs.get(key)
            if job:
                entry.update({k: job[k] for k in ("state", "model", "error", "phase", "done", "total", "label")})
            elif key in done:
                entry.update(state=done[key].get("state", "fertig"), model=done[key].get("model", ""),
                             label=done[key].get("label") or entry["label"], error=done[key].get("error", ""))
            elif not ready:
                entry["state"] = "kopiert"
            elif not valid:
                entry.update(state="ungueltig", error="Keine GGUF-Datei (die ersten Bytes passen nicht) – "
                                                      "unvollständig kopiert oder ein anderes Format?")
            out.append(entry)
            if len(out) >= MAX_LISTED:
                break
        for name in list(self._sizes):
            if name not in seen:
                self._sizes.pop(name, None)
        return out

    def _files(self, entry: dict) -> dict[str, Path]:
        path = inbox_dir(self.core) / entry["file"]
        return _folder_model(path) if path.is_dir() else {path.name: path}

    async def take(self, key: str, label: str = "", user: dict | None = None, auto: bool = False) -> dict:
        """Takes an inbox entry over into Ollama (on this computer's Ollama)."""
        entry = next((e for e in self.entries() if e["key"] == key), None)
        if entry is None:
            raise FolderError("Die Datei liegt nicht (mehr) im Modellordner.", 404)
        if entry["state"] in ("laeuft", "fertig"):  # läuft schon bzw. ist schon in Ollama – nie doppelt
            return entry
        if entry["state"] == "kopiert":
            raise FolderError("Die Datei wird noch kopiert – gleich noch einmal versuchen.", 409)
        if entry["state"] == "ungueltig":
            raise FolderError(entry["error"])
        node = await self.service.node("hier")
        if not node.get("online"):
            raise FolderError(f"Ollama läuft auf diesem Rechner nicht: {node.get('error') or 'keine Antwort'}", 503)
        label = models.clean_label(label) or entry["label"]
        name = models.copy_name(label, "x:latest", await self.service._taken_names())
        job = {**entry, "state": "laeuft", "model": name, "label": label, "phase": "prueft", "done": 0,
               "total": entry["size"] * 2, "error": "", "started": now()}
        self.jobs[key] = job
        self._tasks[key] = asyncio.create_task(self._run(key, job, self._files(entry), node))
        self.core.audit("lokal_import", f"{entry['file']} als {name}" + (" (automatisch)" if auto else ""), user)
        return job

    async def _run(self, key: str, job: dict, files: dict[str, Path], node: dict) -> None:
        def progress(phase: str, amount: int) -> None:
            job["phase"] = phase
            job["done"] = min(job["total"], job["done"] + amount)

        try:
            await self.service.client_for(node).import_files(job["model"], files, progress)
            models.register_model(self.core, job["model"], "eigen", label=job["label"],
                                  meta={"imported_from": job["file"], "imported_at": now()})
            job.update(state="fertig", phase="fertig", done=job["total"])
            self.service.note_name(job["model"])
        except asyncio.CancelledError:
            job.update(state="neu", phase="", error="")
            self.jobs.pop(key, None)
            return
        except (OllamaError, OSError) as exc:
            job.update(state="fehler", error=str(exc)[:300])
        except Exception as exc:  # noqa: BLE001
            log.exception("Modell aus dem Modellordner übernehmen")
            job.update(state="fehler", error=f"Unerwarteter Fehler: {exc.__class__.__name__}")
        finally:
            self.service.forget_nodes()
        self._remember(key, {"state": job["state"], "model": job["model"] if job["state"] == "fertig" else "",
                             "label": job["label"], "error": job["error"], "at": now()})
        self.jobs.pop(key, None)

    def forget(self, key: str) -> None:
        """Error entry → try again (by click or automatically)."""
        done = self._done()
        if done.pop(key, None) is not None:
            self._done_file().write_text(json.dumps(done, ensure_ascii=False, indent=1), encoding="utf-8")

    async def tick(self) -> int:
        """Automatic takeover: every new, completely copied model in the inbox becomes an Ollama model."""
        if not self.auto() or any(not t.done() for t in self._tasks.values()):
            return 0
        started = 0
        for entry in self.entries():
            if entry["state"] == "neu":
                try:
                    await self.take(entry["key"], auto=True)
                    started += 1
                except FolderError as exc:
                    log.info("Modellordner: %s nicht übernommen: %s", entry["file"], exc)
                break  # one at a time – each one reads the whole file
        return started

    async def loop(self, interval: float = 15.0) -> None:
        while True:
            await asyncio.sleep(interval)
            try:
                if inbox_dir(self.core).is_dir():
                    await self.tick()
            except Exception:  # noqa: BLE001 – the loop must keep running
                log.exception("Modellordner")

    # --- Overview for the page ----------------------------------------------------------------------------------------
    async def overview(self) -> dict:
        nodes = await self.service.nodes(stale_ok=True)
        here = next((n for n in nodes if n["id"] == "hier"), {"online": False, "models": [], "error": ""})
        root = ollama_dir()
        local = ollama_here(self.core)
        labels = models.labels(self.core)
        installed = []
        for m in here.get("models") or []:
            blob = model_file(m["name"], root) if local else None
            installed.append({"name": m["name"], "label": labels.get(m["name"]) or m["name"], "size": m["size"],
                              "file": blob.name if blob else "", "quant": (m.get("details") or {}).get("quantization_level", ""),
                              "family": (m.get("details") or {}).get("family", ""),
                              "imported": bool(((models.get(self.core, m["name"]) or {}).get("meta") or {}).get("imported_from"))})
        inbox = inbox_dir(self.core)
        return {
            "os": _system(), "can_open": can_open(self.core), "ollama_here": local,
            "ollama": {"online": bool(here.get("online")), "version": here.get("ollama", ""), "error": here.get("error", ""),
                       "url": self.core.get("ollama_url"), "installed": bool(ollama_program()) if can_open(self.core) else None},
            "ollama_dir": {"path": str(root), "exists": root.is_dir(), "bytes": _folder_bytes(root / "blobs") if local else 0,
                           "free": _free_bytes(root) if local else 0},
            "inbox": {"path": str(inbox), "exists": inbox.is_dir(), "free": _free_bytes(inbox), "auto": self.auto(),
                      "entries": self.entries()},
            "installed": installed, "downloads": [d for d in self.service.download_list() if d.get("node") == "hier"],
            "install": dict(self.install), "linux_command": OLLAMA_LINUX,
        }

    def open(self, what: str, model: str = "") -> dict:
        if not can_open(self.core):
            raise FolderError("Ordner öffnen geht nur in der Ægis-App auf dem Rechner selbst – hier läuft Ægis auf "
                              "einem anderen Gerät. Der Pfad steht auf der Seite.", 409)
        if what == "eingang":
            target = inbox_dir(self.core)
            target.mkdir(parents=True, exist_ok=True)
            reveal(target)
            return {"path": str(target)}
        if not ollama_here(self.core):
            raise FolderError("Ollama läuft auf einem anderen Rechner – dessen Ordner lässt sich hier nicht öffnen.", 409)
        root = ollama_dir()
        if what == "modell":
            blob = model_file(model, root)
            if not blob:
                raise FolderError(f"Die Datei von „{model}“ liegt nicht in {root}.", 404)
            reveal(blob, select=True)
            return {"path": str(blob)}
        if not root.is_dir():
            raise FolderError(f"Den Ollama-Ordner gibt es noch nicht ({root}) – erst ein Modell laden.", 404)
        reveal(root)
        return {"path": str(root)}

    # --- Install and start Ollama on this computer -------------------------------------------------------------------------
    def start_ollama(self) -> dict:
        if not can_open(self.core):
            raise FolderError("Ollama lässt sich nur in der Ægis-App auf dem Rechner selbst starten.", 409)
        program = ollama_program()
        if not program:
            raise FolderError("Ollama ist auf diesem Rechner nicht installiert.", 404)
        if _system() == "macos" and program.suffix == ".app":
            _launch(["open", "-a", str(program)])
        elif program.name.lower() == "ollama app.exe":
            _launch([str(program)])
        else:
            _launch([str(program), "serve"])
        self.service.forget_nodes()
        return {"started": True}

    def install_ollama(self) -> dict:
        """Downloads the official Ollama from ollama.com and installs it for this user (Windows: silent setup, Mac:
        Ollama.app to ~/Applications). Linux needs administrator rights – there the page shows the command."""
        if not can_open(self.core):
            raise FolderError("Ollama lässt sich nur in der Ægis-App auf dem Rechner selbst installieren. Auf dem Pi: "
                              + OLLAMA_LINUX, 409)
        system = _system()
        if system == "linux":
            raise FolderError(f"Unter Linux bitte im Terminal: {OLLAMA_LINUX}", 501)
        if self.install.get("status") == "laedt":
            return dict(self.install)
        self.install.update(status="laedt", done=0, total=0, error="", started=now())
        task = asyncio.get_running_loop().run_in_executor(None, self._install_blocking, system)
        task.add_done_callback(lambda _t: self.service.forget_nodes())
        return dict(self.install)

    def _download(self, url: str, target: Path) -> None:
        with urllib.request.urlopen(url, timeout=60) as response, open(target, "wb") as out:  # noqa: S310 – fixed URL
            self.install["total"] = int(response.headers.get("Content-Length") or 0)
            while chunk := response.read(1 << 20):
                out.write(chunk)
                self.install["done"] += len(chunk)

    def _install_blocking(self, system: str) -> None:
        temp = Path(os.environ.get("TEMP") or os.environ.get("TMPDIR") or "/tmp")
        try:
            if system == "windows":
                setup = temp / "OllamaSetup.exe"
                self._download(OLLAMA_SETUP_URL, setup)
                self.install["status"] = "installiert"
                code = subprocess.call([str(setup), "/VERYSILENT", "/SUPPRESSMSGBOXES", "/NORESTART"])  # noqa: S603
                if code != 0:
                    raise OSError(f"Der Ollama-Installer endete mit Code {code}.")
            else:
                archive = temp / "Ollama-darwin.zip"
                self._download(OLLAMA_MAC_URL, archive)
                self.install["status"] = "installiert"
                apps = Path.home() / "Applications"
                apps.mkdir(exist_ok=True)
                # ditto keeps the signature and the executable bits of the app (zipfile would lose them)
                if shutil.which("ditto"):
                    subprocess.check_call(["ditto", "-x", "-k", str(archive), str(apps)])  # noqa: S603, S607
                else:  # pragma: no cover – every Mac has ditto
                    with zipfile.ZipFile(archive) as bundle:
                        bundle.extractall(apps)
            program = ollama_program()
            if program:
                self.start_ollama()
            self.install.update(status="fertig", finished=now())
        except Exception as exc:  # noqa: BLE001
            log.warning("Ollama-Installation fehlgeschlagen: %s", exc)
            self.install.update(status="fehler", error=str(exc)[:300])

    # --- Upload from the browser (drag and drop onto the page) -------------------------------------------------------------
    def upload_target(self, filename: str) -> tuple[Path, Path]:
        name = Path(str(filename or "").replace("\\", "/")).name.strip()
        name = re.sub(r'[<>:"/\\|?*\x00-\x1f]+', "-", name).strip(" .")
        if not name.lower().endswith(".gguf") or len(name) > 160 or name.startswith("."):
            raise FolderError("Bitte eine .gguf-Datei ablegen (Ordner mit Safetensors direkt in den Modellordner "
                              "kopieren).")
        root = inbox_dir(self.core)
        root.mkdir(parents=True, exist_ok=True)
        final = root / name
        stem, n = final.stem, 2
        while final.exists():
            final = root / f"{stem} ({n}).gguf"
            n += 1
        return final, final.with_name(final.name + ".part")


def ollama_program() -> Path | None:
    """Where Ollama is installed: Windows the tray app, Mac Ollama.app, otherwise the program ``ollama``."""
    system = _system()
    if system == "windows":
        base = Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local") / "Programs" / "Ollama"
        for name in ("ollama app.exe", "ollama.exe"):
            if (base / name).exists():
                return base / name
    if system == "macos":
        for app in (Path("/Applications/Ollama.app"), Path.home() / "Applications" / "Ollama.app"):
            if app.exists():
                return app
    found = shutil.which("ollama")
    return Path(found) if found else None


def folder(service: "LocalAI") -> Modellordner:
    existing = getattr(service, "_ordner", None)
    if existing is None:
        existing = service._ordner = Modellordner(service)  # type: ignore[attr-defined]
    return existing

