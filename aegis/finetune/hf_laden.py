"""Basismodelle von Hugging Face laden – mit Größe, Tempo, Restzeit, Stillstandserkennung und Wiederaufnahme.

Wird von ``mlx_worker.py`` (Mac) und ``cuda_worker.py`` (KI-Rechner) benutzt und läuft wie sie im Python der
Trainingswerkzeuge: nur Standardbibliothek und ``huggingface_hub``, kein Import aus Ægis.

Warum so (2026-11-28): ``snapshot_download`` meldet über ``tqdm_class``
nur, wie viele *Dateien* fertig sind. Bei Qwen3-4B sind acht kleine Dateien nach Sekunden da, danach laden zwei
Teile mit je ~4 GB – der Zähler stand minutenlang auf 7 bzw. 8 von 10, obwohl 16 MB/s ankamen. Darum:

- Vorher fragt Ægis die Dateiliste mit Größen ab (``model_info(files_metadata=True)``) und misst dann selbst auf
  der Platte nach (fertige Dateien im Snapshot, angefangene ``<sha>.incomplete`` im Blob-Ordner). Das klappt mit
  jeder ``huggingface_hub``-Version und mit Xet-Downloads. Wo die Bibliothek Byte-Balken je Datei führt, zählen
  die (eine vorab angelegte, aber noch leere Datei täuscht so keinen Fortschritt vor).
- Der eigentliche Download läuft als Kindprozess (``python -I hf_laden.py …``). Kommt mehrere Minuten kein Byte an,
  beendet Ægis ihn und setzt neu an – angefangene Dateien laufen dort weiter, wo sie standen. Bricht der Download
  mit einem Fehler ab (WLAN weg, Zeitüberschreitung), genauso, mit wachsender Pause.

Meldet über ``report(**daten)``: ``done``/``total`` (Dateien), ``bytes``/``total_bytes``, ``speed`` (Byte/s),
``eta`` (s), ``files`` (laufende große Dateien mit eigenem Stand und Tempo), ``repo``, ``stalled`` (s ohne Fortschritt),
``restarts`` und ``note``.
"""
from __future__ import annotations

import fnmatch
import json
import os
import subprocess
import sys
import threading
import time
from collections import deque
from typing import Any, Callable

PATTERNS = ["*.json", "*.safetensors", "*.model", "*.txt", "*.jinja", "*.tiktoken", "tokenizer*"]
BAR = "@@BAR "
OK = "@@OK "
ERR = "@@ERR "

STALL_WARN = 90        # so lange ohne neues Byte → Hinweis „kommt nichts an“
STALL_RESTART = 300    # so lange ohne neues Byte → Download beenden und neu ansetzen
MAX_RESTARTS = 8       # danach aufgeben (mit verständlicher Meldung)
WINDOW = 15.0          # Sekunden, über die das Tempo gemittelt wird
EMIT_EVERY = 2.0


class DownloadError(RuntimeError):
    """Download endgültig gescheitert (nach mehreren Anläufen)."""


# --- Dateiliste und Cache ------------------------------------------------------------------------------------------
def _matches(name: str, patterns: list[str]) -> bool:
    return any(fnmatch.fnmatch(name, p) for p in patterns)


def _sha(sibling: Any) -> str:
    """Blob-Name im Cache: bei großen Dateien der SHA-256 aus LFS, sonst die Git-Blob-ID (beides = ETag)."""
    lfs = getattr(sibling, "lfs", None)
    if lfs is not None:
        value = lfs.get("sha256") if isinstance(lfs, dict) else getattr(lfs, "sha256", None)
        if value:
            return str(value)
    return str(getattr(sibling, "blob_id", "") or "")


def plan(repo: str, patterns: list[str] | None = None, api: Any = None) -> dict:
    """Commit und Dateien (Name, Größe, Blob-Name) – nur die, die das Training braucht."""
    if api is None:
        from huggingface_hub import HfApi

        api = HfApi()
    info = api.model_info(repo, files_metadata=True)
    files = []
    for s in getattr(info, "siblings", None) or []:
        name = getattr(s, "rfilename", "")
        if name and _matches(name, patterns or PATTERNS):
            files.append({"name": name, "size": int(getattr(s, "size", 0) or 0), "sha": _sha(s)})
    return {"repo": repo, "commit": str(getattr(info, "sha", "") or ""), "files": files}


def cache_root() -> str:
    try:
        from huggingface_hub import constants

        return str(constants.HF_HUB_CACHE)
    except Exception:  # noqa: BLE001 – ohne Bibliothek gilt dieselbe Regel wie in huggingface_hub
        if os.environ.get("HF_HUB_CACHE"):
            return os.environ["HF_HUB_CACHE"]
        home = os.environ.get("HF_HOME") or os.path.join(os.path.expanduser("~"), ".cache", "huggingface")
        return os.path.join(home, "hub")


def repo_dir(repo: str, root: str | None = None) -> str:
    return os.path.join(root or cache_root(), "models--" + repo.replace("/", "--"))


def _real_size(path: str) -> int:
    """Wirklich geschriebene Bytes – eine vorab auf volle Länge angelegte (dünn belegte) Datei zählt nicht voll."""
    try:
        st = os.stat(path)
    except OSError:
        return 0
    size = st.st_size
    blocks = getattr(st, "st_blocks", None)
    if blocks:
        size = min(size, blocks * 512)
    return int(size)


def _bar_name(desc: str) -> str:
    """Balkentext → Dateiname (huggingface_hub kürzt lange Namen vorn mit „(…)“)."""
    desc = (desc or "").strip().rstrip(":").strip()
    for cut in ("(…)", "(...)"):
        if desc.startswith(cut):
            desc = desc[len(cut):]
    return desc.strip()


# --- Messen --------------------------------------------------------------------------------------------------------
class Meter:
    """Misst den Stand auf der Platte (plus Byte-Balken des Kindprozesses) und rechnet Tempo und Restzeit."""

    def __init__(self, p: dict, root: str | None = None, clock: Callable[[], float] = time.monotonic):
        self.plan = p
        self.dir = repo_dir(p["repo"], root)
        self.clock = clock
        self.total_bytes = sum(f["size"] for f in p["files"])
        self.samples: deque = deque()
        self.per_file: dict[str, deque] = {}
        self.last_bytes = -1
        self.last_change = clock()

    def _snapshot(self) -> str:
        return os.path.join(self.dir, "snapshots", self.plan["commit"])

    def complete(self) -> bool:
        snap = self._snapshot()
        return bool(self.plan["commit"]) and all(os.path.exists(os.path.join(snap, f["name"])) for f in self.plan["files"])

    def _partials(self) -> dict[str, int]:
        out: dict[str, int] = {}
        try:
            entries = list(os.scandir(os.path.join(self.dir, "blobs")))
        except OSError:
            return out
        for entry in entries:
            if entry.name.endswith(".incomplete"):
                key = entry.name.split(".", 1)[0]
                out[key] = max(out.get(key, 0), _real_size(entry.path))
        return out

    def measure(self, bars: dict | None = None) -> dict:
        now = self.clock()
        snap = self._snapshot()
        partial = self._partials()
        by_bar: dict[str, int] = {}
        for bar in (bars or {}).values():
            if bar.get("unit") == "B" and bar.get("desc"):
                by_bar[_bar_name(bar["desc"])] = int(bar.get("n") or 0)
        done_files, done_bytes, running = 0, 0, []
        for f in self.plan["files"]:
            if os.path.exists(os.path.join(snap, f["name"])):
                done_files += 1
                done_bytes += f["size"]
                continue
            got = partial.get(f["sha"], 0) if f["sha"] else 0
            for shown, n in by_bar.items():  # Byte-Balken der Bibliothek, wenn es einen zu dieser Datei gibt
                if shown and (f["name"] == shown or f["name"].endswith(shown)):
                    got = n
                    break
            got = min(got, f["size"]) if f["size"] else got
            done_bytes += got
            if got or f["size"] >= 50 * 1024 ** 2:
                running.append((f, got))
        if done_bytes > self.last_bytes:
            self.last_change = now
            self.last_bytes = done_bytes
        self.samples.append((now, done_bytes))
        while len(self.samples) > 2 and now - self.samples[0][0] > WINDOW:
            self.samples.popleft()
        speed = _rate(self.samples)
        files = []
        for f, got in sorted(running, key=lambda item: -item[0]["size"])[:4]:
            hist = self.per_file.setdefault(f["name"], deque())
            hist.append((now, got))
            while len(hist) > 2 and now - hist[0][0] > WINDOW:
                hist.popleft()
            files.append({"name": f["name"], "bytes": got, "total": f["size"], "speed": round(_rate(hist))})
        left = max(0, self.total_bytes - done_bytes)
        return {"done": done_files, "total": len(self.plan["files"]), "bytes": done_bytes,
                "total_bytes": self.total_bytes, "speed": round(speed), "eta": round(left / speed) if speed > 1 and left else 0,
                "files": files, "repo": self.plan["repo"], "stalled": round(now - self.last_change)}


def _rate(samples: deque) -> float:
    if len(samples) < 2:
        return 0.0
    (t0, b0), (t1, b1) = samples[0], samples[-1]
    return max(0.0, (b1 - b0) / (t1 - t0)) if t1 - t0 >= 1.0 else 0.0


# --- Ablauf --------------------------------------------------------------------------------------------------------
def _child_command(p: dict, patterns: list[str]) -> list[str]:
    return [sys.executable, "-I", os.path.abspath(__file__), p["repo"], p["commit"], *patterns]


def _start(cmd: list[str]) -> subprocess.Popen:
    flags = 0x08000000 if os.name == "nt" else 0  # CREATE_NO_WINDOW: kein Konsolenfenster unter Windows
    env = dict(os.environ, PYTHONIOENCODING="utf-8", PYTHONUNBUFFERED="1")
    return subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, stdin=subprocess.DEVNULL,
                            env=env, creationflags=flags)


def download(repo: str, report: Callable[..., None], patterns: list[str] | None = None, *, root: str | None = None,
             api: Any = None, command: Callable[[dict, list[str]], list[str]] | None = None,
             stall_warn: float = STALL_WARN, stall_restart: float = STALL_RESTART, max_restarts: int = MAX_RESTARTS,
             poll: float = 1.0, pause: Callable[[int], float] | None = None) -> str:
    """Lädt ``repo`` in den Hugging-Face-Cache und gibt den Snapshot-Ordner zurück."""
    patterns = patterns or PATTERNS
    p = plan(repo, patterns, api)
    meter = Meter(p, root)
    snapshot = os.path.join(meter.dir, "snapshots", p["commit"])
    if meter.complete():
        return snapshot
    restarts, note = 0, ""
    while True:
        proc = _start((command or _child_command)(p, patterns))
        bars: dict = {}
        result: dict = {}

        def read(stream=proc.stdout, bars=bars, result=result) -> None:
            for raw in stream:  # type: ignore[union-attr]
                line = raw.decode("utf-8", "replace").rstrip()
                if line.startswith(BAR):
                    try:
                        bar = json.loads(line[len(BAR):])
                        bars[bar.get("id")] = bar
                    except ValueError:
                        pass
                elif line.startswith(OK):
                    result["path"] = line[len(OK):]
                elif line.startswith(ERR):
                    result["error"] = line[len(ERR):]

        reader = threading.Thread(target=read, daemon=True)
        reader.start()
        last_emit = 0.0
        stuck = False
        while proc.poll() is None:
            time.sleep(poll)
            state = meter.measure(bars)
            if state["stalled"] >= stall_restart:
                stuck = True
                proc.kill()
                break
            if time.monotonic() - last_emit >= EMIT_EVERY:
                _send(report, state, stall_warn, restarts, note)
                last_emit = time.monotonic()
        proc.wait()
        reader.join(timeout=5)
        if proc.returncode == 0 and (result.get("path") or meter.complete()):
            state = meter.measure(bars)
            _send(report, state, stall_warn, restarts, "")
            return result.get("path") or snapshot
        restarts += 1
        minutes = round(stall_restart / 60)
        reason = f"seit {minutes} Min. kam nichts mehr an" if stuck else (result.get("error") or f"Fehlercode {proc.returncode}")
        if restarts > max_restarts:
            raise DownloadError(f"Das Basismodell {repo} ließ sich nach {max_restarts} Anläufen nicht laden ({reason}). "
                                "Bitte Internetverbindung prüfen und das Training neu starten – schon geladene Teile "
                                "bleiben erhalten, der Download setzt dort fort.")
        note = f"Neu angesetzt ({restarts}. Mal): {reason[:160]} – geht dort weiter, wo es stand."
        meter.last_change = meter.clock()  # Wartezeit vor dem Neustart zählt nicht als Stillstand
        _send(report, meter.measure(bars), stall_warn, restarts, note)
        time.sleep((pause or (lambda n: min(60.0, 5.0 * 2 ** (n - 1))))(restarts))
        meter.last_change = meter.clock()


def _send(report: Callable[..., None], state: dict, stall_warn: float, restarts: int, note: str) -> None:
    state = dict(state, restarts=restarts, note=note)
    if state["stalled"] < stall_warn:
        state["stalled"] = 0
    try:
        report(**state)
    except Exception:  # noqa: BLE001 – eine kaputte Fortschrittsmeldung darf den Download nicht abbrechen
        pass


def ensure(repo: str, report: Callable[..., None], patterns: list[str] | None = None) -> str:
    """Wie ``download``; fällt auf das einfache ``snapshot_download`` zurück, wenn keine Dateiliste zu bekommen
    ist (z. B. ohne Netz, aber schon im Cache)."""
    try:
        return download(repo, report, patterns)
    except DownloadError:
        raise
    except Exception:  # noqa: BLE001 – Dateiliste/Cache unbekannt: wie bisher laden
        from huggingface_hub import snapshot_download

        return snapshot_download(repo, allow_patterns=patterns or PATTERNS)


# --- Kindprozess ---------------------------------------------------------------------------------------------------
def _child(argv: list[str]) -> int:
    repo, revision, *patterns = argv
    try:
        from huggingface_hub import snapshot_download

        try:  # Byte-Balken je Datei mitlesen (gibt es je nach Version; sonst misst der Elternprozess die Platte)
            from huggingface_hub.utils import tqdm as hf_tqdm

            original = hf_tqdm.update
            seen: dict[int, float] = {}

            def update(self, n=1):  # type: ignore[no-untyped-def]
                out = original(self, n)
                now = time.monotonic()
                if now - seen.get(id(self), 0) >= 0.5 or (self.total and self.n >= self.total):
                    seen[id(self)] = now
                    sys.stdout.write(BAR + json.dumps({"id": id(self), "desc": str(self.desc or ""), "n": int(self.n or 0),
                                                       "total": int(self.total or 0), "unit": str(self.unit or "")},
                                                      ensure_ascii=False) + "\n")
                    sys.stdout.flush()
                return out

            hf_tqdm.update = update  # type: ignore[method-assign]
        except Exception:  # noqa: BLE001
            pass
        path = snapshot_download(repo, revision=revision or None, allow_patterns=patterns or PATTERNS)
    except Exception as exc:  # noqa: BLE001
        sys.stdout.write(ERR + f"{type(exc).__name__}: {exc}"[:400].replace("\n", " ") + "\n")
        sys.stdout.flush()
        return 1
    sys.stdout.write(OK + str(path) + "\n")
    sys.stdout.flush()
    return 0


if __name__ == "__main__":
    sys.exit(_child(sys.argv[1:]))
