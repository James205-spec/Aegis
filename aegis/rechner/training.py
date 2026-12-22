"""Training auf dem Ægis KI-Rechner (seit 0.33.0): Feintuning mit der NVIDIA-Grafikkarte des PCs.

Ægis (Mac oder Pi) schickt einen fertig vorbereiteten Auftrag – Beispiele im Chat-Format, Einstellungen, Name des
neuen Modells – und fragt den Fortschritt ab. Der KI-Rechner
1. richtet auf Wunsch die Trainingswerkzeuge ein: ``uv`` (ein einzelnes Programm von Astral) legt eine eigene
   Python-Umgebung an und installiert PyTorch mit CUDA, transformers und peft (rund 5 GB, einmalig),
2. trainiert mit ``aegis/finetune/cuda_worker.py`` (LoRA, DoRA oder Voll-Training) – unabhängig davon, ob der Mac
   währenddessen an ist; Ægis holt sich das Ergebnis, sobald es wieder da ist,
3. vergleicht Vorher/Nachher, löscht die Beispiele sofort danach und
4. legt das neue Modell direkt im Ollama des PCs an (Adapter oder verschmolzen und auf 4 Bit quantisiert).

Ein Auftrag zur Zeit; vor dem Training gibt der KI-Rechner den Grafikspeicher frei, den Ollama belegt. Nur
Standardbibliothek – das Windows-Paket enthält kein PyTorch, das kommt erst mit den Werkzeugen.
"""
from __future__ import annotations

import hashlib
import http.client
import json
import logging
import os
import platform
import re
import shutil
import subprocess
import sys
import tarfile
import threading
import time
import urllib.request
import zipfile
from pathlib import Path
from typing import Any, Callable
from urllib.parse import urlsplit

from . import gguf, wache

log = logging.getLogger("aegis.rechner.training")

MARK = "@@AEGIS "
MIN_VRAM = 6.0
MAX_EVENTS = 20000
JOB_ID = re.compile(r"[a-f0-9]{12}")
MODEL_NAME = re.compile(r"[a-z0-9][a-z0-9._-]{0,80}(:[a-z0-9._-]{1,40})?")
UV_URL = "https://github.com/astral-sh/uv/releases/latest/download/{asset}"
TORCH_INDEX = "https://download.pytorch.org/whl/{flavor}"
PACKAGES = ["transformers>=4.51,<5", "peft>=0.15", "accelerate>=1.6", "safetensors", "huggingface_hub", "sentencepiece",
            "protobuf", "tqdm", "pillow"]
_NO_WINDOW = 0x08000000 if os.name == "nt" else 0  # CREATE_NO_WINDOW – keine aufblitzenden Konsolenfenster


def _console_python() -> str:
    """python.exe statt pythonw.exe (die Windows-App läuft mit pythonw – ohne Konsole kommt keine Ausgabe an)."""
    exe = Path(sys.executable)
    if exe.name.lower() == "pythonw.exe" and (exe.parent / "python.exe").is_file():
        return str(exe.parent / "python.exe")
    return str(exe)


class TrainingError(Exception):
    def __init__(self, message: str, status: int = 400, extra: dict | None = None):
        super().__init__(message)
        self.status = status
        self.extra = extra or {}


class Stalled(Exception):
    """Der Worker hing bzw. reagierte nach „Beenden“ nicht mehr und wurde beendet (seit 0.64)."""

    def __init__(self, message: str, finish: bool = False, kicked: bool = False, paused: bool = False):
        super().__init__(message)
        self.paused = paused
        self.finish = finish
        self.kicked = kicked


class Cancelled(Exception):
    pass


def capability(hw: dict) -> dict:
    """Kann dieser PC trainieren? NVIDIA mit mindestens 6 GB Grafikspeicher."""
    nvidia = [g for g in hw.get("gpus") or [] if str(g.get("vendor", "")).lower() == "nvidia"]
    best = max(nvidia, key=lambda g: float(g.get("vram_gb") or 0), default=None)
    if best and float(best.get("vram_gb") or 0) >= MIN_VRAM:
        return {"can_train": True, "backend": "cuda", "gpu": best.get("name", ""), "vram_gb": float(best["vram_gb"]),
                "reason": f"{best.get('name', 'NVIDIA')} – Training mit PyTorch und CUDA."}
    if best:
        return {"can_train": False, "backend": "", "gpu": best.get("name", ""), "vram_gb": float(best.get("vram_gb") or 0),
                "reason": f"{best.get('name')} hat zu wenig Grafikspeicher (mindestens {MIN_VRAM:.0f} GB)."}
    if hw.get("apple_silicon") or hw.get("os") == "macos":
        return {"can_train": False, "backend": "", "gpu": "", "vram_gb": 0.0,
                "reason": "Auf einem Mac trainiert Ægis selbst mit MLX – dafür braucht es den KI-Rechner nicht."}
    return {"can_train": False, "backend": "", "gpu": "", "vram_gb": 0.0,
            "reason": "Keine NVIDIA-Grafikkarte gefunden. Training braucht eine NVIDIA-Karte mit 6 GB oder mehr."}


def torch_flavor(hw: dict) -> str:
    """Passender PyTorch-Build: RTX 50 (Blackwell) braucht CUDA 12.8, ältere Karten laufen mit 12.6."""
    names = " ".join(str(g.get("name", "")) for g in hw.get("gpus") or []).upper()
    return "cu128" if re.search(r"RTX\s*50\d\d|BLACKWELL|RTX PRO \d000", names) else "cu126"


def explain(message: str, tail: list[str]) -> str:
    text = " ".join(tail[-6:]) + " " + message
    if re.search(r"CUDA out of memory|OutOfMemoryError|out of memory", text, re.I):
        return ("Der Grafikspeicher hat nicht gereicht. Wählen Sie ein kleineres Modell oder „Schnell“ – oder "
                "schließen Sie Spiele und andere Programme, die die Grafikkarte nutzen.")
    if re.search(r"(ConnectError|ConnectionError|Max retries|getaddrinfo|offline mode|LocalEntryNotFound)", text, re.I):
        return "Das Basismodell konnte nicht von Hugging Face geladen werden – bitte die Internetverbindung des PCs prüfen."
    if re.search(r"gated repo|401 Client Error|Access to model .* is restricted", text, re.I):
        return "Dieses Basismodell braucht eine Freigabe bei Hugging Face. Bitte ein anderes Basismodell wählen."
    if "No module named" in text:
        return "Die Trainingswerkzeuge sind unvollständig. Bitte auf der Statusseite des KI-Rechners neu einrichten."
    return message[:400]


# --- Ollama (nur 127.0.0.1) ----------------------------------------------------------------------------------------
def _http(base: str, method: str, path: str, body: Any = None, headers: dict | None = None,
          timeout: float = 30.0) -> tuple[int, bytes]:
    parts = urlsplit(base)
    conn = http.client.HTTPConnection(parts.hostname or "127.0.0.1", parts.port or 11434, timeout=timeout)
    try:
        if isinstance(body, (dict, list)):
            body = json.dumps(body).encode()
            headers = {"Content-Type": "application/json", **(headers or {})}
        conn.request(method, path, body=body, headers=headers or {})
        response = conn.getresponse()
        return response.status, response.read()
    finally:
        conn.close()


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as fh:
        while chunk := fh.read(1 << 20):
            digest.update(chunk)
    return digest.hexdigest()


def upload_blob(base: str, path: Path) -> str:
    digest = "sha256:" + _sha256(path)
    status, _ = _http(base, "HEAD", f"/api/blobs/{digest}")
    if status == 200:
        return digest
    with open(path, "rb") as fh:
        status, data = _http(base, "POST", f"/api/blobs/{digest}", body=fh,
                             headers={"Content-Length": str(path.stat().st_size)}, timeout=1800)
    if status >= 400:
        raise TrainingError(f"Ollama nimmt die Datei {path.name} nicht an: {data[:200].decode(errors='replace')}", 502)
    return digest


def base_setup(base: str, model: str) -> tuple[dict, list[str]]:
    """How the base model in this PC's Ollama talks: template, renderer and parser (newer families bring those instead
    of a template, see ``gguf.chat_setup``) and its stop words. Merged models get exactly these instead of guessed ones."""
    if not model:
        return {}, []
    try:
        status, data = _http(base, "POST", "/api/show", {"model": model}, timeout=15)
        info = json.loads(data or b"{}") if status == 200 else {}
    except (OSError, ValueError):
        return {}, []
    stops: list[str] = []
    for line in str(info.get("parameters") or "").splitlines():
        parts = line.strip().split(None, 1)
        if len(parts) == 2 and parts[0] == "stop":
            value = parts[1].strip()
            if len(value) >= 2 and value[0] == value[-1] == '"':
                value = value[1:-1]
            if value and value not in stops:
                stops.append(value)
    return gguf.chat_setup(info), stops


def base_template(base: str, model: str) -> tuple[str, list[str]]:
    """Chat-Vorlage und Stopp-Zeichen eines Modells im Ollama dieses PCs (wie ``finetune.probe.base_template``)."""
    setup, stops = base_setup(base, model)
    return str(setup.get("template") or ""), stops


def ollama_version(base: str) -> str:
    try:
        status, data = _http(base, "GET", "/api/version", timeout=5)
        return str(json.loads(data or b"{}").get("version") or "") if status == 200 else ""
    except (OSError, ValueError, AttributeError):
        return ""


def ollama_create(base: str, name: str, *, base_model: str = "", adapter_dir: Path | None = None,
                  model_dir: Path | None = None, quantize: str = "", system: str = "",
                  parameters: dict | None = None, template: str = "", consume: bool = False,
                  setup: dict | None = None) -> None:
    """Wie ``OllamaClient.create_model`` in Ægis – nur mit Standardbibliothek, gegen das Ollama auf diesem PC.

    ``consume``: Jede Datei aus ``model_dir`` wird gelöscht, sobald Ollama sie hat – ein verschmolzenes 32B-Modell liegt
    sonst zweimal mit 65 GB auf der Platte."""
    body: dict[str, Any] = {"model": name, "stream": False, **(setup or {})}
    if base_model and not model_dir:
        body["from"] = base_model
    if system:
        body["system"] = system
    if parameters:
        body["parameters"] = parameters
    if quantize and model_dir:
        body["quantize"] = quantize
    if template:
        body["template"] = template
    if adapter_dir:
        files = sorted(p for p in Path(adapter_dir).iterdir() if p.is_file() and p.suffix in (".safetensors", ".json"))
        if not any(p.suffix == ".safetensors" for p in files):
            raise TrainingError("Im Ergebnis des Trainings fehlt der Adapter.", 500)
        body["adapters"] = {p.name: upload_blob(base, p) for p in files}
    if model_dir:
        root = Path(model_dir)
        files = sorted(p for p in root.rglob("*") if p.is_file() and not p.name.startswith(".")
                       and p.suffix in (".safetensors", ".gguf", ".json", ".model", ".txt", ".tiktoken", ".jinja")
                       and p.name not in ("trainable.pt",))
        if not any(p.suffix in (".safetensors", ".gguf") for p in files):
            raise TrainingError("Im verschmolzenen Modell fehlen die Gewichte.", 500)
        body["files"] = {}
        for p in files:
            body["files"][str(p.relative_to(root)).replace("\\", "/")] = upload_blob(base, p)
            if consume:
                p.unlink(missing_ok=True)
    status, data = _http(base, "POST", "/api/create", body, timeout=7200)
    text = data.decode(errors="replace")
    if status >= 400:
        try:
            text = json.loads(text).get("error") or text
        except ValueError:
            pass
        raise TrainingError(f"Ollama: {text[:300]}", 502)
    for line in text.splitlines():
        try:
            event = json.loads(line)
        except ValueError:
            continue
        if isinstance(event, dict) and event.get("error"):
            raise TrainingError(f"Ollama: {str(event['error'])[:300]}", 502)


# --- Werkzeuge und Aufträge ----------------------------------------------------------------------------------------
class Training:
    def __init__(self, folder: Path, ollama_url: str, hardware: Callable[[], dict]):
        self.root = Path(folder) / "training"
        self.root.mkdir(parents=True, exist_ok=True)
        self.ollama_url = ollama_url
        self.hardware = hardware
        self.lock = threading.RLock()
        self.tools: dict[str, Any] = {"state": "", "lines": [], "error": "", "started": 0.0}
        self._ready: tuple[float, dict] | None = None
        self._checking = False
        self.jobs: dict[str, dict] = {}
        self.current = ""
        self._procs: dict[str, subprocess.Popen] = {}
        self._builds: dict[str, gguf.Runner] = {}  # running GGUF tools, so that cancelling ends them too
        self._cancel: set[str] = set()
        self._load()

    # Ordner
    @property
    def tools_dir(self) -> Path:
        return self.root / "werkzeuge"

    def job_dir(self, job_id: str) -> Path:
        if not JOB_ID.fullmatch(job_id or ""):
            raise TrainingError("Ungültige Auftragskennung.", 400)
        return self.root / "auftraege" / job_id

    def env_python(self) -> Path:
        env = self.tools_dir / "env"
        return env / "Scripts" / "python.exe" if os.name == "nt" else env / "bin" / "python"

    def python(self) -> str:
        override = os.environ.get("AEGIS_RECHNER_TRAIN_PYTHON", "").strip()
        if override:
            return override
        path = self.env_python()
        return str(path) if path.exists() else ""

    @staticmethod
    def worker() -> str:
        override = os.environ.get("AEGIS_RECHNER_TRAIN_WORKER", "").strip()
        if override:
            return override
        if getattr(sys, "frozen", False):  # PyInstaller legt die Datei neben das Programm
            return str(Path(getattr(sys, "_MEIPASS", Path(sys.executable).parent)) / "cuda_worker.py")
        return str(Path(__file__).resolve().parents[1] / "finetune" / "cuda_worker.py")

    def _env(self) -> dict:
        # USERNAME/USER/LOGNAME: ohne sie fällt getpass.getuser() unter Windows auf „import pwd“ zurück, und schon
        # „import transformers“ scheitert („No module named 'pwd'“) – die Werkzeuge galten dann als „starten nicht“.
        # PROCESSOR_ARCHITECTURE & Co. braucht platform.machine() unter Windows.
        keep = ("PATH", "PATHEXT", "SYSTEMROOT", "SYSTEMDRIVE", "WINDIR", "COMSPEC", "TEMP", "TMP", "HOME",
                "USERPROFILE", "HOMEDRIVE", "HOMEPATH", "LOCALAPPDATA", "APPDATA", "PROGRAMDATA", "PROGRAMFILES",
                "PROGRAMFILES(X86)", "COMPUTERNAME", "NUMBER_OF_PROCESSORS", "PROCESSOR_ARCHITECTURE",
                "PROCESSOR_ARCHITEW6432", "PROCESSOR_IDENTIFIER", "USERNAME", "USERDOMAIN", "USER", "LOGNAME", "LANG",
                "CUDA_PATH", "CUDA_VISIBLE_DEVICES", "HTTP_PROXY", "HTTPS_PROXY", "NO_PROXY", "SSL_CERT_FILE",
                "REQUESTS_CA_BUNDLE")
        env = {k: v for k, v in os.environ.items() if k.upper() in keep or k.startswith("AEGIS_FAKE_")}
        env.update(HF_HOME=str(self.root / "hf"), HF_HUB_DISABLE_TELEMETRY="1", TOKENIZERS_PARALLELISM="false",
                   PYTHONUNBUFFERED="1", PYTHONIOENCODING="utf-8", NO_COLOR="1",
                   PYTORCH_CUDA_ALLOC_CONF="expandable_segments:True",
                   UV_CACHE_DIR=str(self.tools_dir / "cache"), UV_PYTHON_INSTALL_DIR=str(self.tools_dir / "python"))
        return env

    # Werkzeuge
    def tools_status(self, refresh: bool = False, wait: bool = False) -> dict:
        """Sind torch/transformers/peft da? Die Prüfung startet Python (dauert Sekunden) – darum im Hintergrund und
        zwischengespeichert, damit ``/aegis/info`` schnell bleibt."""
        cached = self._ready
        if cached and not refresh and time.time() - cached[0] < 120:
            return cached[1]
        if wait:
            self._check()
        elif not self._checking:
            threading.Thread(target=self._check, daemon=True, name="training-check").start()
        return (self._ready or (0, {"ready": False, "checking": True, "versions": ""}))[1]

    def _check(self) -> None:
        self._checking = True
        try:
            python = self.python()
            result: dict[str, Any] = {"ready": False, "versions": "", "cuda": False, "python": bool(python)}
            if python:
                try:
                    proc = subprocess.run(  # noqa: S603
                        [python, "-I", "-c", "import torch, transformers, peft; print(torch.__version__, "
                         "transformers.__version__, peft.__version__, torch.cuda.is_available())"],
                        capture_output=True, text=True, timeout=180, env=self._env(), creationflags=_NO_WINDOW)
                    words = proc.stdout.strip().split()
                    if proc.returncode == 0 and words:
                        result.update(ready=True, versions=" ".join(words[:3]), cuda=words[-1] == "True")
                except (OSError, subprocess.TimeoutExpired) as exc:
                    log.warning("Prüfung der Trainingswerkzeuge: %s", exc)
            result["size_mb"] = round(_size(self.tools_dir) / 1024 ** 2)
            self._ready = (time.time(), result)
        finally:
            self._checking = False

    def setup_tools(self) -> dict:
        cap = capability(self.hardware())
        if not cap["can_train"] and not os.environ.get("AEGIS_RECHNER_TRAIN_PYTHON"):
            raise TrainingError(cap["reason"], 409)
        with self.lock:
            if self.tools["state"] == "laeuft":
                return self.tools_public()
            self.tools = {"state": "laeuft", "lines": ["Trainingswerkzeuge werden eingerichtet …"], "error": "",
                          "started": time.time()}
        threading.Thread(target=self._setup, daemon=True, name="training-setup").start()
        return self.tools_public()

    def _line(self, text: str) -> None:
        text = text.strip()
        if text:
            self.tools["lines"] = (self.tools["lines"] + [text[:200]])[-40:]

    def _run_tool(self, *cmd: str) -> None:
        self._line("› " + " ".join(Path(cmd[0]).name if i == 0 else c for i, c in enumerate(cmd)))
        proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,  # noqa: S603
                                encoding="utf-8", errors="replace", env=self._env(), creationflags=_NO_WINDOW)
        assert proc.stdout
        for line in proc.stdout:
            self._line(line)
        if proc.wait() != 0:
            raise TrainingError(f"{Path(cmd[0]).name} {cmd[1]} ist fehlgeschlagen (Code {proc.returncode}).", 500)

    def _uv(self) -> str:
        override = os.environ.get("AEGIS_RECHNER_UV", "").strip() or shutil.which("uv") or ""
        if override:
            return override
        folder = self.tools_dir / "uv"
        exe = folder / ("uv.exe" if os.name == "nt" else "uv")
        if exe.exists():
            return str(exe)
        machine = platform.machine().lower()
        arch = "aarch64" if machine in ("arm64", "aarch64") else "x86_64"
        if os.name == "nt":
            asset = f"uv-{arch}-pc-windows-msvc.zip"
        elif sys.platform == "darwin":
            asset = f"uv-{arch}-apple-darwin.tar.gz"
        else:
            asset = f"uv-{arch}-unknown-linux-gnu.tar.gz"
        folder.mkdir(parents=True, exist_ok=True)
        archive = folder / asset
        self._line(f"Lade uv ({asset}) …")
        with urllib.request.urlopen(UV_URL.format(asset=asset), timeout=120) as response, open(archive, "wb") as out:  # noqa: S310
            shutil.copyfileobj(response, out)
        names = ("uv.exe", "uv")
        if asset.endswith(".zip"):
            with zipfile.ZipFile(archive) as zf:
                for member in zf.namelist():
                    if Path(member).name in names:
                        exe.write_bytes(zf.read(member))
        else:
            with tarfile.open(archive) as tf:
                for member in tf.getmembers():
                    if Path(member.name).name in names and member.isfile():
                        exe.write_bytes(tf.extractfile(member).read())  # type: ignore[union-attr]
        archive.unlink(missing_ok=True)
        if not exe.exists():
            raise TrainingError("uv ließ sich nicht entpacken.", 500)
        exe.chmod(0o755)
        return str(exe)

    def _venv_command(self, uv: str, env_dir: Path) -> list[str]:
        """Befehl, der die Python-Umgebung für das Training anlegt.

        Unter Windows mit dem Python, in dem der KI-Rechner selbst läuft (in der Windows-App Python 3.12 aus
        python-build-standalone): ``uv venv --python 3.12`` lädt dort ein eigenes Python und legt dafür eine Verknüpfung
        (Junction) ``cpython-3.12-windows-x86_64-none`` an. Durch die lässt Windows 11 den KI-Rechner nicht hindurch
        („Der Pfad kann nicht durchlaufen werden“, Schutz vor umgelenkten Pfaden) – das Einrichten scheiterte auf
        einem neuen PC. ``python -m venv`` braucht keine Verknüpfung; Pakete installiert danach wie bisher uv."""
        if os.name == "nt":
            return [_console_python(), "-I", "-m", "venv", "--without-pip", str(env_dir)]
        return [uv, "venv", "--python", "3.12", "--seed", str(env_dir)]

    def _env_runs(self) -> bool:
        try:
            proc = subprocess.run([str(self.env_python()), "-I", "-c", "pass"], capture_output=True,  # noqa: S603
                                  timeout=60, env=self._env(), creationflags=_NO_WINDOW)
            return proc.returncode == 0
        except (OSError, subprocess.TimeoutExpired):
            return False

    def _setup(self) -> None:
        try:
            uv = self._uv()
            env_dir = self.tools_dir / "env"
            if self.env_python().exists() and not self._env_runs():
                self._line("Die alte Python-Umgebung startet nicht mehr – sie wird neu angelegt …")
                shutil.rmtree(env_dir, ignore_errors=True)
            if not self.env_python().exists():
                self._run_tool(*self._venv_command(uv, env_dir))
            python = str(self.env_python())
            hw = self.hardware()
            flavor = torch_flavor(hw) if capability(hw)["can_train"] else "cpu"
            self._line(f"PyTorch für {flavor.upper()} (der größte Teil, rund 3 GB) …")
            self._run_tool(uv, "pip", "install", "--python", python, "torch", "--index-url",
                           TORCH_INDEX.format(flavor=flavor))
            extra = ["bitsandbytes>=0.45"] if flavor != "cpu" else []
            self._run_tool(uv, "pip", "install", "--python", python, *PACKAGES, *extra)
            try:
                self._run_tool(uv, "cache", "clean")
            except TrainingError:
                pass
            self._check()
            ready = (self._ready or (0, {}))[1]
            if not ready.get("ready"):
                raise TrainingError("Die Werkzeuge sind installiert, starten aber nicht. Bitte erneut einrichten.", 500)
            self._line(f"Fertig: {ready.get('versions')}" + (" mit CUDA" if ready.get("cuda") else " (ohne CUDA)"))
            self.tools.update(state="fertig", error="")
        except Exception as exc:  # noqa: BLE001
            log.warning("Einrichten der Trainingswerkzeuge: %s", exc)
            self.tools.update(state="fehler", error=str(exc)[:300])

    def remove_tools(self, weights: bool = False) -> dict:
        if self.current:
            raise TrainingError("Während eines Trainings lassen sich die Werkzeuge nicht entfernen.", 409)
        freed = _size(self.tools_dir) + (_size(self.root / "hf") if weights else 0)
        shutil.rmtree(self.tools_dir, ignore_errors=True)
        if weights:
            shutil.rmtree(self.root / "hf", ignore_errors=True)
        self._ready = None
        self.tools = {"state": "", "lines": [], "error": "", "started": 0.0}
        return {"freed_mb": round(freed / 1024 ** 2)}

    def tools_public(self) -> dict:
        status = self.tools_status()
        return {"ready": bool(status.get("ready")), "checking": bool(status.get("checking")),
                "versions": status.get("versions", ""), "cuda": bool(status.get("cuda")),
                "size_mb": status.get("size_mb", 0), "state": self.tools["state"], "error": self.tools["error"],
                "lines": self.tools["lines"][-12:]}

    def summary(self) -> dict:
        """Kurzfassung für ``/aegis/info`` und die Statusseite."""
        cap = capability(self.hardware())
        job = self.jobs.get(self.current) if self.current else None
        out = {**cap, "tools": self.tools_public(), "running": self.current, "pictures": True, "merges": True,  # can train with screens (T16)
               "reads": True,  # reads knowledge bases before the examples (T15)
               "objectives": ["dpo", "orpo", "simpo", "kto", "grpo"],  # what this version can train besides plain learning (T8, T9)
               "weights_gb": round(_size(self.root / "hf") / 1024 ** 3, 1)}
        if os.environ.get("AEGIS_RECHNER_TRAIN_PYTHON") and not cap["can_train"]:
            out.update(can_train=True, backend="cuda")  # Tests: nachgestellte Werkzeuge
        if job:
            out["job"] = self.public(job, events=False)
        return out

    # Aufträge
    def _load(self) -> None:
        folder = self.root / "auftraege"
        if not folder.exists():
            return
        for state in folder.glob("*/auftrag.json"):
            try:
                job = json.loads(state.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                continue
            if job.get("status") == "laeuft":  # der KI-Rechner wurde während des Trainings beendet
                job.update(status="unterbrochen", phase="", error="Der KI-Rechner wurde während des Trainings beendet.")
                shutil.rmtree(state.parent / "data", ignore_errors=True)  # examples: Ægis sends them again
            job["events"] = []
            job["offset"] = int(job.get("offset") or 0) + int(job.get("event_count") or 0)
            self.jobs[job["id"]] = job
            self._save(job)

    def _save(self, job: dict) -> None:
        if self.jobs.get(job["id"]) is not job:
            return  # inzwischen gelöscht
        folder = self.job_dir(job["id"])
        folder.mkdir(parents=True, exist_ok=True)
        data = {k: v for k, v in job.items() if k != "events"}
        data["event_count"] = len(job["events"])
        tmp = folder / "auftrag.tmp"
        tmp.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
        os.replace(tmp, folder / "auftrag.json")

    def public(self, job: dict, since: int | None = None, events: bool = True) -> dict:
        out = {k: job.get(k) for k in ("id", "name", "driver", "status", "phase", "error", "result", "started",
                                       "finished", "progress", "model_name", "kicked", "paused")}
        if events:
            offset = int(job.get("offset") or 0)
            start = max(0, (since or 0) - offset)
            items = job["events"][start:start + 2000]
            out["events"] = items
            out["cursor"] = offset + start + len(items)
        return out

    def start(self, spec: dict) -> dict:
        job_id = str(spec.get("id") or "")
        self.job_dir(job_id)
        deploy = spec.get("deploy") or {}
        if deploy.get("model_name") and not MODEL_NAME.fullmatch(str(deploy["model_name"])):
            raise TrainingError("Ungültiger Modellname.", 400)
        importing = spec.get("kind") == "import"  # fertiges Modell vom Mac übernehmen: nur bereitstellen
        if importing:
            if not isinstance(spec.get("files"), dict) or not deploy.get("model_name"):
                raise TrainingError("Unvollständiger Auftrag.", 400)
            spec.setdefault("data", {})
        if not isinstance(spec.get("args"), dict) or not isinstance(spec.get("data"), dict):
            raise TrainingError("Unvollständiger Auftrag.", 400)
        with self.lock:
            existing = self.jobs.get(job_id)
            if existing and existing["status"] in ("laeuft", "fertig"):
                return self.public(existing, since=int(spec.get("since") or 0))  # schon da: weiter verfolgen
            if self.current and self.current != job_id:
                running = self.jobs.get(self.current) or {}
                raise TrainingError(f"Der KI-Rechner trainiert gerade „{running.get('name', '')}“.", 409,
                                    {"running": self.current, "driver": running.get("driver", "")})
            needs_tools = not importing or deploy.get("mode") == "fused"  # einen Adapter nimmt Ollama auch so
            if needs_tools and not self.tools_status(wait=True).get("ready"):
                raise TrainingError("Auf dem KI-Rechner fehlen die Trainingswerkzeuge – bitte zuerst einrichten.", 409)
            folder = self.job_dir(job_id)
            if importing and folder.exists():
                shutil.rmtree(folder / "adapter", ignore_errors=True)
            folder.mkdir(parents=True, exist_ok=True)
            try:
                if importing:
                    _unpack(spec["files"], folder / "adapter")
                elif spec.get("adapter_files"):  # merged from several trainings (T13): there is nothing to train
                    shutil.rmtree(folder / "adapter", ignore_errors=True)
                    _unpack(spec["adapter_files"], folder / "adapter")
                elif spec.get("resume_files"):  # Vorgänger vom Mac (umgewandelt): hier weitertrainieren
                    shutil.rmtree(folder / "parent", ignore_errors=True)
                    _unpack(spec["resume_files"], folder / "parent")
            except (ValueError, OSError) as exc:
                raise TrainingError(f"Der übertragene Adapter ist unbrauchbar: {exc}", 400) from exc
            data = folder / "data"
            data.mkdir(exist_ok=True)
            for name in ("train", "valid", "test", "pairs_train", "pairs_valid", "tasks_train", "tasks_valid",  # Präferenz- und Belohnungstraining
                         "texts_train", "texts_valid"):  # texts from the knowledge bases (T15)
                items = spec["data"].get(name) or []
                if items:
                    path = data / f"{name}.jsonl"
                    # Ein Eintrag ist der Verlauf (Liste) oder – bei Werkzeug-Abläufen – {"messages", "tools"}
                    path.write_text("\n".join(json.dumps(m if isinstance(m, dict) else {"messages": m},
                                                         ensure_ascii=False) for m in items) + "\n", encoding="utf-8")
                    _private(path)
            if spec.get("sample"):  # sample text for the importance matrix: own file, gone after building (T14)
                self._keep_sample(folder, str(spec["sample"]))
            (folder / wache.FINISH_FILE).unlink(missing_ok=True)  # altes „Beenden“ gilt nicht für den neuen Lauf
            job = {"id": job_id, "name": str(spec.get("name") or "")[:80], "driver": str(spec.get("driver") or "")[:80],
                   "status": "laeuft", "phase": "vorbereiten", "error": "", "result": {}, "started": time.time(),
                   "finished": 0, "progress": {"iters": int(spec["args"].get("iters") or 0)}, "events": [], "offset": 0,
                   "model_name": str(deploy.get("model_name") or ""), "kind": "import" if importing else "training",
                   "spec": {k: v for k, v in spec.items() if k not in ("data", "files", "resume_files", "adapter_files", "sample")}}
            self.jobs[job_id] = job
            self.current = job_id
            self._cancel.discard(job_id)
            job.pop("kick", None)
            job.pop("finish_at", None)
            self._save(job)
        threading.Thread(target=self._run, args=(job,), daemon=True, name=f"training-{job_id}").start()
        return self.public(job, since=0)

    def get(self, job_id: str, since: int = 0) -> dict:
        job = self.jobs.get(job_id)
        if not job:
            raise TrainingError("Diesen Auftrag kennt der KI-Rechner nicht.", 404)
        return self.public(job, since)

    def cancel(self, job_id: str) -> dict:
        job = self.jobs.get(job_id)
        if not job:
            raise TrainingError("Diesen Auftrag kennt der KI-Rechner nicht.", 404)
        if job["status"] == "laeuft":
            self._cancel.add(job_id)
            proc = self._procs.get(job_id)
            if proc and proc.poll() is None:
                proc.terminate()
            building = self._builds.get(job_id)
            if building:
                building.cancel()
        return self.public(job, events=False)

    def finish(self, job_id: str) -> dict:
        """„Jetzt beenden und verschmelzen“: Der Worker hört nach dem laufenden Schritt auf und speichert seinen Stand,
        danach wird wie gewohnt verglichen, verschmolzen und bereitgestellt. Reagiert er nicht (hängt), beendet ihn der
        KI-Rechner nach ``wache.FINISH_GRACE`` und nimmt den letzten Zwischenstand (seit 0.64)."""
        job = self.jobs.get(job_id)
        if not job:
            raise TrainingError("Diesen Auftrag kennt der KI-Rechner nicht.", 404)
        if job["status"] == "laeuft" and not job.get("finish_at"):
            job["finish_at"] = time.time()
            try:
                (self.job_dir(job_id) / wache.FINISH_FILE).write_text(str(time.time()), encoding="utf-8")
            except OSError as exc:
                log.warning("Training %s: Beenden-Marke: %s", job_id, exc)
        return self.public(job, events=False)

    def kick(self, job_id: str) -> dict:
        """„Ab Zwischenstand neu ansetzen“: den (hängenden) Worker sofort beenden – Ægis setzt ab dem letzten
        Zwischenstand fort."""
        job = self.jobs.get(job_id)
        if not job:
            raise TrainingError("Diesen Auftrag kennt der KI-Rechner nicht.", 404)
        if job["status"] == "laeuft":
            job["kick"] = True
            proc = self._procs.get(job_id)
            if proc and proc.poll() is None:
                proc.kill()
        return self.public(job, events=False)

    def storage(self, job_id: str) -> dict:
        """Wo das Ergebnis dieses Trainings auf dem PC liegt – zum Mitnehmen, woanders Weitertrainieren und
        Zurückkopieren (2026-12-08)."""
        folder = self.job_dir(job_id)
        adapter = folder / "adapter"
        files = []
        if adapter.exists():
            for item in sorted(adapter.iterdir()):
                if item.is_file() and item.suffix in (".safetensors", ".json", ".pt", ".model", ".txt", ".jinja"):
                    files.append({"name": item.name, "bytes": item.stat().st_size, "mtime": item.stat().st_mtime})
        job = self.jobs.get(job_id) or {}
        method = ((job.get("spec") or {}).get("args") or {}).get("fine_tune_type", "lora")
        return {"id": job_id, "adapter": str(adapter.resolve()) if adapter.exists() else str(adapter),
                "exists": adapter.exists(), "files": files, "method": method, "folder": str(folder),
                "hf_home": self._env().get("HF_HOME", ""), "ollama_models": ollama_models_dir(),
                "system": platform.system(), "model_name": job.get("model_name", "")}

    def delete(self, job_id: str) -> dict:
        folder = self.job_dir(job_id)
        if job_id in self.jobs and self.jobs[job_id]["status"] == "laeuft":
            self.cancel(job_id)
            for _ in range(50):
                if self.current != job_id:
                    break
                time.sleep(0.1)
        self.jobs.pop(job_id, None)
        shutil.rmtree(folder, ignore_errors=True)
        return {"deleted": job_id}

    def adapter_files(self, job_id: str) -> dict:
        """Ergebnis eines Trainings (LoRA/DoRA-Adapter im PEFT-Format) zum Mitnehmen – damit Mac und andere Rechner
        dasselbe Modell bereitstellen oder weitertrainieren können."""
        job = self.jobs.get(job_id)
        if not job:
            raise TrainingError("Diesen Auftrag kennt der KI-Rechner nicht.", 404)
        folder = self.job_dir(job_id) / "adapter"
        if job.get("status") != "fertig" or not (folder / "adapter_model.safetensors").exists():
            raise TrainingError("Für dieses Training liegt kein Adapter vor (Voll-Training oder nicht fertig).", 409)
        import base64

        files = {name: base64.b64encode((folder / name).read_bytes()).decode()
                 for name in ("adapter_model.safetensors", "adapter_config.json") if (folder / name).exists()}
        return {"id": job_id, "format": "peft", "files": files}

    def redeploy(self, job_id: str, deploy: dict) -> dict:
        job = self.jobs.get(job_id)
        if not job:
            raise TrainingError("Diesen Auftrag kennt der KI-Rechner nicht.", 404)
        with self.lock:
            if self.current:
                raise TrainingError("Der KI-Rechner ist gerade beschäftigt.", 409)
            if not (self.job_dir(job_id) / "adapter").exists():
                raise TrainingError("Das Ergebnis dieses Trainings liegt nicht mehr auf dem KI-Rechner.", 404)
            if deploy.get("model_name") and not MODEL_NAME.fullmatch(str(deploy["model_name"])):
                raise TrainingError("Ungültiger Modellname.", 400)
            deploy = dict(deploy)
            sample = str(deploy.pop("sample", "") or "")
            if sample:
                self._keep_sample(self.job_dir(job_id), sample)
            job["spec"]["deploy"] = {**(job["spec"].get("deploy") or {}), **deploy}
            job["model_name"] = job["spec"]["deploy"].get("model_name", job["model_name"])
            job.update(status="laeuft", phase="bereitstellen", error="")
            self.current = job_id

        def run() -> None:
            try:
                self._deploy(job)
                job["status"] = "fertig"
            except Exception as exc:  # noqa: BLE001
                job["result"].update(deployed=False, deploy_error=str(exc)[:300])
                job["status"] = "fertig"
            finally:
                job["phase"] = ""
                self.current = ""
                self._save(job)

        threading.Thread(target=run, daemon=True, name=f"deploy-{job_id}").start()
        return self.public(job, events=False)

    # Ausführen
    def _event(self, job: dict, event: dict) -> None:
        kind = event.get("event")
        if kind == "phase":
            job["phase"] = event.get("phase", job["phase"])
        elif kind == "train":
            job["progress"].update(iteration=event.get("iteration"), loss=event.get("loss"),
                                   tokens_per_sec=event.get("tokens_per_sec"))
        elif kind == "checkpoint":
            job["progress"]["checkpoint"] = event.get("iteration")
        job["events"].append(event)
        if len(job["events"]) > MAX_EVENTS:
            drop = len(job["events"]) - MAX_EVENTS
            del job["events"][:drop]
            job["offset"] = int(job.get("offset") or 0) + drop

    def _worker(self, job: dict, command: str, payload: dict, timeout: float = 0, watch: bool = False) -> dict:
        folder = self.job_dir(job["id"])
        path = folder / f"{command}.json"
        path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
        _private(path)
        python = self.python()
        if not python:
            raise TrainingError("Auf dem KI-Rechner fehlen die Trainingswerkzeuge.", 409)
        flag = folder / wache.FINISH_FILE
        if watch and not job.get("finish_at"):
            flag.unlink(missing_ok=True)
        proc = subprocess.Popen([python, "-I", self.worker(), command, str(path)], cwd=str(folder),  # noqa: S603
                                stdout=subprocess.PIPE, stderr=subprocess.STDOUT, env=self._env(),
                                creationflags=_NO_WINDOW)
        self._procs[job["id"]] = proc
        tail: list[str] = []
        final: dict = {}
        timer = threading.Timer(timeout, proc.kill) if timeout else None
        if timer:
            timer.start()
        guard = wache.Watch()
        stalled: list[Stalled] = []
        done = threading.Event()

        def watchdog() -> None:
            """Wache (seit 0.64): hängt der Worker oder reagiert er nach „Beenden“ nicht, wird er beendet."""
            while not done.wait(min(1.0, 200 * wache.scale())):
                if proc.poll() is not None:
                    return
                moment = time.time()
                if job.get("kick"):
                    stalled.append(Stalled("Auf Wunsch ab dem letzten Zwischenstand neu angesetzt.", kicked=True))
                elif job.get("finish_at"):  # Beenden hat Vorrang vor dem Neuansetzen
                    if moment - job["finish_at"] > wache.finish_grace():
                        stalled.append(Stalled("Das Training hat auf „Beenden“ nicht mehr reagiert – der KI-Rechner "
                                               "nimmt den letzten Zwischenstand.", finish=True))
                elif guard.stalled(moment):
                    it = int((job.get("progress") or {}).get("iteration") or 0)
                    stalled.append(Stalled(wache.stall_text(guard.silent(moment), it)))
                if stalled:
                    log.warning("Training %s: %s", job["id"], stalled[0])
                    proc.kill()
                    return

        if watch:
            threading.Thread(target=watchdog, daemon=True, name=f"wache-{job['id']}").start()
        try:
            assert proc.stdout
            for raw in proc.stdout:
                guard.beat()
                line = raw.decode("utf-8", errors="replace").rstrip()
                if line.startswith(MARK):
                    try:
                        event = json.loads(line[len(MARK):])
                    except ValueError:
                        continue
                    if event.get("event") in ("done", "error", "paused"):
                        final = event
                    else:
                        if event.get("event") == "phase":
                            guard.phase = str(event.get("phase") or "")
                        elif event.get("event") in ("train", "checkpoint", "alive"):
                            guard.step()
                        self._event(job, event)
                elif line.strip():
                    tail[:] = (tail + [line.strip()[:300]])[-25:]
            proc.wait()
        finally:
            done.set()
            if timer:
                timer.cancel()
            self._procs.pop(job["id"], None)
            path.unlink(missing_ok=True)
        if job["id"] in self._cancel:
            raise Cancelled()
        if final.get("event") == "paused":  # end of the night (roadmap T17): goes on from the exact checkpoint later
            raise Stalled("Die Nacht ist vorbei. Das Training geht in der nächsten Nacht genau hier weiter.", kicked=True, paused=True)
        if stalled and final.get("event") != "done":
            raise stalled[0]
        broken = watch and wache.crashed(proc.returncode, final, " ".join(tail[-6:]) + " " + str(final.get("message") or ""))
        if broken and wache.can_resume(str(folder / "adapter")):
            raise Stalled(broken)
        if proc.returncode != 0 or final.get("event") == "error":
            message = final.get("message") or (tail[-1] if tail else f"Fehlercode {proc.returncode}")
            log.warning("Training %s/%s: %s | %s", job["id"], command, message, " / ".join(tail[-5:]))
            raise TrainingError(explain(str(message), tail), 500)
        return final

    def _need_pillow(self) -> None:
        """Training with pictures (T16) draws the screens here. Tools set up before that came without Pillow."""
        python = self.python()
        found = subprocess.run([python, "-I", "-c", "import PIL"], capture_output=True, timeout=120,  # noqa: S603
                               env=self._env(), creationflags=_NO_WINDOW)
        if found.returncode:
            self._run_tool(self._uv(), "pip", "install", "--python", python, "pillow")

    def _free_gpu(self) -> None:
        """Modelle, die Ollama gerade im Grafikspeicher hält, entladen – sonst reicht der Speicher oft nicht."""
        try:
            status, data = _http(self.ollama_url, "GET", "/api/ps", timeout=3)
            if status != 200:
                return
            for item in json.loads(data or b"{}").get("models") or []:
                name = item.get("name") or item.get("model")
                if name:
                    _http(self.ollama_url, "POST", "/api/generate", {"model": name, "keep_alive": 0}, timeout=20)
        except (OSError, ValueError, http.client.HTTPException):
            pass

    def _run(self, job: dict) -> None:
        folder = self.job_dir(job["id"])
        data = folder / "data"
        spec = job["spec"]
        try:
            if spec.get("kind") == "import":
                job["phase"] = "bereitstellen"
                if (spec.get("deploy") or {}).get("mode") == "fused":
                    self._free_gpu()
                self._deploy(job)
                job.update(status="fertig", phase="")
                return
            if (spec.get("extra") or {}).get("bilder"):
                self._need_pillow()
            self._free_gpu()
            args = dict(spec["args"])
            args.update(data=str(data), adapter_path=str(folder / "adapter"))
            resume = str(spec.get("resume_job") or "")
            if (folder / "parent" / "adapter_model.safetensors").exists():
                args["resume_adapter"] = str(folder / "parent")
            elif resume:
                source = self.job_dir(resume) / "adapter"
                if not source.exists():
                    raise TrainingError("Das Ergebnis des Vorgänger-Trainings liegt nicht auf diesem KI-Rechner.", 409)
                args["resume_adapter"] = str(source)
            # Continue this training: with an exact checkpoint the worker restores everything itself (and needs the parent
            # above, if there is one); otherwise from the last adapter – not once more from the parent (until 0.102)
            adapter = str(folder / "adapter")
            if spec.get("resume") and not wache.has_state(adapter) and wache.has_checkpoint(adapter):
                if not (folder / "adapter" / "adapter_model.safetensors").exists():
                    wache.use_best(adapter)  # nur ein bester Stand liegt da: von dort weiter
                args["resume_adapter"] = adapter
            if spec.get("finish_only"):  # nur aus dem Zwischenstand fertigstellen (seit 0.64)
                trained = self._from_checkpoint(job, "Aus dem Zwischenstand fertiggestellt.", forced=False)
            else:
                try:
                    trained = self._worker(job, "train", {"args": args, "extra": spec.get("extra") or {}}, watch=True)
                except Stalled as exc:
                    if not exc.finish:  # Ægis setzt ab dem letzten Zwischenstand fort
                        job.update(status="unterbrochen", phase="", error=str(exc)[:500], kicked=exc.kicked, paused=exc.paused)
                        return
                    trained = self._from_checkpoint(job, str(exc))
            job["result"]["trained"] = {k: trained.get(k) for k in ("stopped_early", "best_iteration", "best_loss",
                                                                     "elapsed", "device", "quantized", "technik",
                                                                     "finished_by_user", "forced", "last_iteration",
                                                                     "last_abs", "best_abs",
                                                                     "note")}
            job["result"]["paths"] = {"adapter": str((folder / "adapter").resolve()), "system": platform.system()}
            compare = spec.get("compare") or {}
            if trained.get("forced"):  # hing: nicht noch vergleichen, gleich verschmelzen und bereitstellen
                job["result"]["compare_error"] = "übersprungen – aus dem Zwischenstand fertiggestellt."
            elif compare.get("prompts") or compare.get("tool_prompts") or compare.get("klicks"):
                job["phase"] = "vergleich"
                try:
                    out = self._worker(job, "compare", {"model": args["model"], "adapter_path": args["adapter_path"],
                                                        "prompts": compare.get("prompts") or [],
                                                        "tool_prompts": compare.get("tool_prompts") or [],
                                                        "klicks": compare.get("klicks") or [],
                                                        "max_tokens": int(compare.get("max_tokens") or 260),
                                                        "method": args.get("fine_tune_type", "lora"),
                                                        "quantize": (spec.get("extra") or {}).get("quantize", ""),
                                                        "swap": int((spec.get("extra") or {}).get("swap") or 0)},
                                       timeout=3600)
                    job["result"]["compare"] = {"before": out.get("before", []), "after": out.get("after", []),
                                                "tools_before": out.get("tools_before", []),
                                                "tools_after": out.get("tools_after", []),
                                                "klicks_before": out.get("klicks_before", []),
                                                "klicks_after": out.get("klicks_after", [])}
                except TrainingError as exc:
                    job["result"]["compare_error"] = str(exc)
            shutil.rmtree(data, ignore_errors=True)  # Beispiele nur so lange im Klartext wie nötig
            job["result"]["adapter_mb"] = round(_size(folder / "adapter") / 1024 ** 2, 1)
            config = folder / "adapter" / "adapter_config.json"
            if config.exists():
                try:
                    targets = json.loads(config.read_text(encoding="utf-8")).get("target_modules")
                    job["result"]["targets"] = targets if isinstance(targets, list) else [str(targets)[:120]]
                except ValueError:
                    pass
            if (spec.get("deploy") or {}).get("model_name"):
                try:
                    self._deploy(job)
                except Cancelled:
                    raise
                except Exception as exc:  # noqa: BLE001 – Training ist trotzdem fertig, Bereitstellen lässt sich wiederholen
                    job["result"].update(deployed=False, deploy_error=str(exc)[:300])
            job.update(status="fertig", phase="")
        except Cancelled:
            job.update(status="abgebrochen", phase="")
        except Exception as exc:  # noqa: BLE001
            log.warning("Training %s: %s", job["id"], exc)
            job.update(status="fehler", phase="", error=str(exc)[:500])
        finally:
            shutil.rmtree(data, ignore_errors=True)
            shutil.rmtree(folder / "fused", ignore_errors=True)
            (folder / SAMPLE_FILE).unlink(missing_ok=True)
            job["finished"] = time.time()
            self._cancel.discard(job["id"])
            self._save(job)
            self.current = ""

    def _from_checkpoint(self, job: dict, note: str, forced: bool = True) -> dict:
        """Bester bzw. letzter Zwischenstand wird das Ergebnis (der Worker hing nach „Beenden“ oder es soll nur
        fertiggestellt werden)."""
        adapter = self.job_dir(job["id"]) / "adapter"
        if not wache.has_checkpoint(str(adapter)):
            raise TrainingError("Es gibt noch keinen Zwischenstand zum Verschmelzen – das Training hatte noch keinen "
                                "abgelegt.", 409)
        used_best = wache.use_best(str(adapter))
        config = adapter / "adapter_config.json"
        if config.exists():  # im Zwischenstand steht der Cache-Pfad dieses PCs als Basismodell (wie im Worker)
            try:
                cfg = json.loads(config.read_text(encoding="utf-8"))
                base = str((job["spec"].get("args") or {}).get("model") or "")
                if base and os.path.isdir(str(cfg.get("base_model_name_or_path") or "")):
                    cfg["base_model_name_or_path"] = base
                    config.write_text(json.dumps(cfg, indent=2), encoding="utf-8")
            except (OSError, ValueError):
                pass
        progress = job.get("progress") or {}
        return {"stopped_early": True, "finished_by_user": True, "forced": forced, "note": note,
                "last_iteration": int(progress.get("checkpoint") or 0), "best_iteration": 0, "best_loss": None,
                "used_best": used_best}

    @staticmethod
    def _keep_sample(folder: Path, text: str) -> None:
        path = folder / SAMPLE_FILE
        path.touch(mode=0o600)
        path.write_text(text[:gguf.MAX_SAMPLE], encoding="utf-8")
        _private(path)

    def _memory_gb(self) -> float:
        return float((self.hardware() or {}).get("ram_gb") or 0)

    def _usable_gb(self) -> float:
        """Graphics memory this PC runs its models in (without a card: half the main memory)."""
        return float(capability(self.hardware()).get("vram_gb") or 0) or self._memory_gb() * 0.5

    def _build_gguf(self, job: dict, model_dir: Path, consume: bool) -> dict:
        """Merged weights → one compressed GGUF file with importance matrix (roadmap T14)."""
        folder, deploy = self.job_dir(job["id"]), job["spec"].get("deploy") or {}
        sample = folder / SAMPLE_FILE
        runner = gguf.Runner(self._env())
        self._builds[job["id"]] = runner

        def step(name: str, share: float | None) -> None:
            job["phase"] = name

        try:
            self._free_gpu()  # the matrix wants the graphics card for itself
            step("werkzeuge", None)
            tools = gguf.ensure_tools(self.tools_dir / "llama.cpp")
            text = sample.read_text(encoding="utf-8") if sample.exists() else ""
            return gguf.build(model_dir, folder / "gguf", tools=tools, python=self.python(),
                              quant=gguf.pick(float(deploy.get("params_b") or 0) or 8.0, self._usable_gb(),
                                              str(deploy.get("quant") or "auto")),
                              sample=text, vision=bool(deploy.get("vision")), memory_gb=self._memory_gb(),
                              runner=runner, consume=consume, step=step)
        except gguf.Cancelled:
            raise Cancelled() from None
        finally:
            self._builds.pop(job["id"], None)

    def _deploy(self, job: dict) -> None:
        folder = self.job_dir(job["id"])
        spec = job["spec"]
        deploy = spec.get("deploy") or {}
        method = spec["args"].get("fine_tune_type", "lora")
        mode = deploy.get("mode") or "adapter"
        adapter = folder / "adapter"
        base = str(deploy.get("base") or "")
        old = gguf.takes_adapters(ollama_version(self.ollama_url))  # up to 0.34.0; later ones only take GGUF files
        wish = str(deploy.get("quant") or "auto")
        fallback = ""
        info: dict = {}

        def merged() -> None:
            """Merge, build the GGUF file and create the model from it."""
            nonlocal info
            weights = adapter if method == "full" else folder / "fused"
            if method != "full":
                job["phase"] = "verschmelzen"
                self._worker(job, "fuse", {"model": spec["args"]["model"], "adapter_path": str(adapter),
                                           "out_path": str(weights)}, timeout=7200)
            try:
                info = self._build_gguf(job, weights, consume=method != "full" and not old)
            except (gguf.GgufError, OSError) as exc:
                if not old:
                    raise TrainingError(f"Die Modelldatei ließ sich nicht bauen: {exc}", 502) from exc
                log.info("Training %s: GGUF: %s – Ollama wandelt selbst um", job["id"], exc)
                shutil.rmtree(folder / "gguf", ignore_errors=True)
                job["phase"] = "bereitstellen"
                self._create(job, base, None, weights, deploy, quantize="q4_K_M")
                return
            shutil.rmtree(folder / "fused", ignore_errors=True)
            job["phase"] = "bereitstellen"
            self._create(job, base, None, folder / "gguf", deploy)

        try:
            if method == "full" or mode == "fused" or not old or wish in gguf.BITS:
                mode = "fused"
                merged()
            else:
                mode = "adapter"
                job["phase"] = "bereitstellen"
                self._need_base(job, base)
                try:
                    self._create(job, base, adapter, None, deploy)
                except TrainingError as exc:
                    # Ollama nimmt den Adapter nicht an (Architektur, Version): dann verschmolzen bereitstellen (seit 0.45)
                    if method not in ("lora", "dora") or "not found" in str(exc).lower():
                        raise
                    fallback = (f"Ollama hat den Adapter nicht angenommen ({str(exc).removeprefix('Ollama: ')[:160]}). "
                                "Ægis hat es deshalb verschmolzen bereitgestellt.")
                    log.info("Training %s: %s", job["id"], fallback)
                    mode = "fused"
                    merged()
        finally:
            shutil.rmtree(folder / "fused", ignore_errors=True)
            shutil.rmtree(folder / "gguf", ignore_errors=True)
            (folder / SAMPLE_FILE).unlink(missing_ok=True)
        job["result"].update(deployed=True, deploy_error="", deploy_mode=mode, deployed_at=time.time(),
                             deploy_fallback=fallback)
        job["result"].pop("gguf", None)
        if info:
            job["result"]["gguf"] = gguf.public(info)

    def _need_base(self, job: dict, base: str) -> None:
        """An adapter sits on the base model – fetch it into this PC's Ollama if it is missing."""
        if not base:
            return
        status, data = _http(self.ollama_url, "GET", "/api/tags", timeout=5)
        names = {m.get("name") for m in json.loads(data or b"{}").get("models") or []} if status == 200 else set()
        if base in names or f"{base}:latest" in names:
            return
        job["phase"] = "basismodell"
        status, data = _http(self.ollama_url, "POST", "/api/pull", {"model": base, "stream": False}, timeout=7200)
        if status >= 400:
            raise TrainingError(f"Basismodell {base} ließ sich nicht laden: {data[:200].decode(errors='replace')}", 502)
        job["phase"] = "bereitstellen"

    def _create(self, job: dict, base: str, adapter: Path | None, model_dir: Path | None, deploy: dict,
                quantize: str = "") -> None:
        parameters = dict(deploy.get("parameters") or {})
        setup: dict = {}
        if model_dir:
            setup, stops = base_setup(self.ollama_url, base)
            setup = {**(deploy.get("setup") or {}), **setup}  # base model not in this Ollama: what Ægis knows about it
            if stops:
                parameters["stop"] = stops
        ollama_create(self.ollama_url, job["model_name"], base_model=base, adapter_dir=adapter, model_dir=model_dir,
                      quantize=quantize, system=str(deploy.get("system") or ""), parameters=parameters or None,
                      setup=setup, consume=bool(model_dir) and model_dir.name == "gguf")


SAMPLE_FILE = "probetext.txt"  # sample text for the importance matrix (examples in clear text: gone after building)
ADAPTER_FILES = ("adapter_model.safetensors", "adapter_config.json")


def ollama_models_dir() -> str:
    """Wo Ollama auf diesem Rechner seine Modelle ablegt (OLLAMA_MODELS, sonst ~/.ollama/models)."""
    custom = os.environ.get("OLLAMA_MODELS", "").strip()
    if custom:
        return custom
    return str(Path.home() / ".ollama" / "models")


def _unpack(files: dict, folder: Path) -> None:
    import base64

    if not isinstance(files, dict) or set(files) != set(ADAPTER_FILES):
        raise ValueError("erwartet adapter_model.safetensors und adapter_config.json")
    folder.mkdir(parents=True, exist_ok=True)
    for name in ADAPTER_FILES:
        (folder / name).write_bytes(base64.b64decode(str(files[name]), validate=True))
        _private(folder / name)
    json.loads((folder / "adapter_config.json").read_text(encoding="utf-8"))


def _private(path: Path) -> None:
    try:
        os.chmod(path, 0o600)
    except OSError:
        pass


def _size(folder: Path) -> int:
    if not folder.exists():
        return 0
    total = 0
    for root, _, files in os.walk(folder):
        for name in files:
            try:
                total += os.path.getsize(os.path.join(root, name))
            except OSError:
                pass
    return total
