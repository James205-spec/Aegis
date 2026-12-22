"""Trainingspakete: Ein fertig trainiertes Modell reist über den Pi auf jedes Gerät (seit 0.68.0).

Auf einem Rechner trainierte Modelle sollen auch auf den anderen ankommen.

Bis 0.64 holte sich ein Gerät ein woanders trainiertes Modell nur direkt beim Gerät, das trainiert hatte – über den Pi
als Vermittler, Stück für Stück. Das ging nur, wenn beide gleichzeitig an waren, und nur mit LoRA-Adaptern. DoRA- und
Voll-Trainings (und Varianten, die mit DoRA gewonnen hatten) blieben für immer auf dem Rechner, der trainiert hatte.

Jetzt legt das trainierende Gerät jedes neueste Training als **Paket** auf dem Pi ab (wie der Pi auch die Daten
vorhält). Jedes andere Gerät holt es von dort, wann immer es an ist – auch wenn der Mac längst zugeklappt ist:

- **Adapter-Paket** (LoRA, das Ollama auf das Basismodell setzt): ``adapter_model.safetensors`` + ``adapter_config.json``,
  wenige MB. Das Basismodell lädt das Gerät selbst.
- **Modell-Paket** (DoRA, Voll-Training, verschmolzenes LoRA): die fertige, quantisierte Modelldatei aus Ollama
  (``model.gguf``), dazu Chat-Vorlage, Systemanweisung und Parameter. Kein Verschmelzen auf dem Zielgerät, kein MLX,
  kein KI-Rechner nötig – das Gerät legt das Modell direkt in sein Ollama.

Jede Datei trägt Größe und SHA-256; der Pi prüft beim Abschließen, das Zielgerät beim Laden. Hoch- und Herunterladen
setzen nach einem Abbruch an der letzten Stelle fort. Auf dem Pi liegt je Modell nur das neueste Training; ist dort zu
wenig Platz, bleibt der direkte Weg über den Pi als Vermittler (dann muss das andere Gerät an sein).
"""
from __future__ import annotations

import hashlib
import json
import logging
import re
import shutil
import time
from pathlib import Path
from typing import Any, Iterator

log = logging.getLogger("aegis.finetune.paket")

VERSION = 1
CHUNK = 8 * 1024 * 1024                  # so groß ist ein Stück beim Hochladen
MAX_FILE_BYTES = 80 * 1024 ** 3          # größer ist kein lokales Modell
SPARE_BYTES = 8 * 1024 ** 3              # so viel Platz bleibt auf dem Pi immer frei
STALE_PARTIAL = 3 * 86400                # halb hochgeladene Pakete räumt der Pi danach weg
BUSY_PARTIAL = 15 * 60                   # so lange gilt ein halbes Paket als „wird gerade hochgeladen“
ARTEN = ("adapter", "modell")
JOB_RE = re.compile(r"[a-f0-9]{12}")
NAME_RE = re.compile(r"[a-z0-9][a-z0-9_.-]{0,80}")
ADAPTER_FILES = ("adapter_model.safetensors", "adapter_config.json")


class PaketError(Exception):
    def __init__(self, message: str, status: int = 400):
        super().__init__(message)
        self.status = status


def valid_job(job_id: str) -> str:
    if not JOB_RE.fullmatch(job_id or ""):
        raise PaketError("Ungültige Auftragskennung.", 400)
    return job_id


def valid_name(name: str) -> str:
    if not NAME_RE.fullmatch(name or "") or name == "manifest.json" or name.endswith(".teil"):
        raise PaketError("Ungültiger Dateiname im Paket.", 400)
    return name


# --- Modelldatei aus Ollama lesen ------------------------------------------------------------------------------
_FROM = re.compile(r"^(FROM|ADAPTER)\s+(.+?)\s*$", re.M)
_SYSTEM = re.compile(r'^SYSTEM\s+(?:"""(.*?)"""|"(.*?)"|(.+?))\s*$', re.M | re.S)


def parse_modelfile(text: str) -> dict:
    """Pfade der Gewichte (``FROM /…/blobs/sha256-…``) und Adapter aus Ollamas Modelfile (``/api/show``) – nur echte
    Dateipfade, keine Modellnamen."""
    out: dict[str, Any] = {"from": [], "adapters": [], "system": ""}
    for kind, value in _FROM.findall(text or ""):
        value = value.strip().strip('"')
        if not (value.startswith("/") or re.match(r"^[A-Za-z]:[\\/]", value)):
            continue  # „FROM qwen3:8b“ – ein Modellname, keine Datei
        out["from" if kind == "FROM" else "adapters"].append(value)
    match = _SYSTEM.search(text or "")
    if match:
        out["system"] = next((g for g in match.groups() if g is not None), "").strip()
    return out


def parse_parameters(text: str) -> dict:
    """``/api/show`` gibt die Parameter als Text („temperature 0.3“ / „stop "<|im_end|>"“) – zurück in ein dict."""
    out: dict[str, Any] = {}
    for line in (text or "").splitlines():
        parts = line.strip().split(None, 1)
        if len(parts) != 2:
            continue
        key, raw = parts[0], parts[1].strip()
        try:
            value: Any = json.loads(raw)
        except ValueError:
            value = raw
        if key == "stop":
            out.setdefault("stop", []).append(str(value))
        else:
            out[key] = value
    return out


def blob_digest(path: Path) -> str:
    """Ollama benennt seine Dateien nach der Prüfsumme (``sha256-<hex>``) – dann muss niemand 5 GB neu rechnen."""
    match = re.fullmatch(r"sha256[-:]([a-f0-9]{64})", path.name)
    return match.group(1) if match else ""


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for block in iter(lambda: handle.read(4 * 1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def total_bytes(manifest: dict) -> int:
    return sum(int(f.get("size") or 0) for f in (manifest.get("files") or {}).values())


def check_manifest(manifest: Any) -> dict:
    if not isinstance(manifest, dict) or manifest.get("art") not in ARTEN:
        raise PaketError("Unbekannte Paketart.", 400)
    valid_job(str(manifest.get("job") or ""))
    files = manifest.get("files")
    if not isinstance(files, dict) or not files or len(files) > 8:
        raise PaketError("Das Paket enthält keine Dateien.", 400)
    for name, info in files.items():
        valid_name(name)
        if not isinstance(info, dict) or not isinstance(info.get("size"), int) or \
                not 0 <= info["size"] <= MAX_FILE_BYTES or not re.fullmatch(r"[a-f0-9]{64}", str(info.get("sha256"))):
            raise PaketError(f"Ungültige Angaben zu {name}.", 400)
    if manifest["art"] == "adapter" and not set(ADAPTER_FILES) <= set(files):
        raise PaketError("Im Adapter-Paket fehlt der Adapter.", 400)
    if manifest["art"] == "modell" and "model.gguf" not in files:
        raise PaketError("Im Modell-Paket fehlt die Modelldatei.", 400)
    return manifest


# --- Pi: Ablage -------------------------------------------------------------------------------------------------
def root(core: Any) -> Path:
    return Path(core.config.data_dir) / "trainingspakete"


def _folder(core: Any, job_id: str) -> Path:
    return root(core) / valid_job(job_id)


def _read_manifest(folder: Path) -> dict | None:
    try:
        return json.loads((folder / "manifest.json").read_text("utf-8"))
    except (OSError, ValueError):
        return None


def listing(core: Any) -> dict:
    """Was auf dem Pi liegt: fertige Pakete (mit Manifest) und halb hochgeladene Dateien (zum Fortsetzen)."""
    base = root(core)
    pakete, teile = [], {}
    if base.is_dir():
        for folder in sorted(base.iterdir()):
            if not folder.is_dir() or not JOB_RE.fullmatch(folder.name):
                continue
            manifest = _read_manifest(folder)
            if manifest:
                pakete.append({**manifest, "bytes": total_bytes(manifest)})
                continue
            parts = {p.name.removesuffix(".teil"): p.stat().st_size for p in folder.iterdir() if p.is_file()}
            if parts:
                newest = max(p.stat().st_mtime for p in folder.iterdir() if p.is_file())
                teile[folder.name] = {"dateien": parts, "aktiv": time.time() - newest < BUSY_PARTIAL}
    try:
        free = shutil.disk_usage(base if base.is_dir() else Path(core.config.data_dir)).free
    except OSError:
        free = 0
    return {"pakete": pakete, "teile": teile, "frei": max(0, free - SPARE_BYTES)}


def write_piece(core: Any, job_id: str, name: str, offset: int, total: int, chunks: Iterator[bytes]) -> int:
    """Ein Stück einer Datei anhängen. ``offset`` muss zum bisherigen Stand passen (sonst 409 mit dem Stand) –
    so setzt ein abgebrochenes Hochladen genau dort fort. ``total``: angekündigte Größe der ganzen Datei."""
    folder = _folder(core, job_id)
    valid_name(name)
    if _read_manifest(folder):
        raise PaketError("Dieses Paket liegt schon vollständig auf dem Pi.", 409)
    if not 0 <= total <= MAX_FILE_BYTES:
        raise PaketError("Die Datei ist zu groß.", 413)
    folder.mkdir(parents=True, exist_ok=True)
    try:
        folder.parent.chmod(0o700)
        folder.chmod(0o700)
    except OSError:  # pragma: no cover – Windows
        pass
    part = folder / (name + ".teil")
    have = part.stat().st_size if part.exists() else 0
    if offset != have:
        raise PaketError(f"stand:{have}", 409)
    free = shutil.disk_usage(folder).free
    if total - have > free - SPARE_BYTES:
        raise PaketError(f"Auf dem Pi ist nicht genug Platz für das Modell ({(total - have) / 1024 ** 3:.1f} GB "
                         f"nötig, {max(0, free - SPARE_BYTES) / 1024 ** 3:.1f} GB frei).", 507)
    written = have
    with open(part, "ab") as handle:
        for chunk in chunks:
            written += len(chunk)
            if written > total:
                handle.truncate(have)
                raise PaketError("Mehr Daten als angekündigt.", 400)
            handle.write(chunk)
    return written


def finish(core: Any, job_id: str, manifest: dict) -> dict:
    """Paket abschließen: Größe und Prüfsumme jeder Datei prüfen, dann gilt es als vollständig. Ältere Trainings
    desselben Modells räumt der Pi danach weg."""
    folder = _folder(core, job_id)
    check_manifest(manifest)
    if manifest["job"] != job_id:
        raise PaketError("Das Manifest gehört zu einem anderen Training.", 400)
    if _read_manifest(folder):
        return {"ok": True, "schon_da": True}
    for name, info in manifest["files"].items():
        part = folder / (name + ".teil")
        if not part.exists() or part.stat().st_size != info["size"]:
            raise PaketError(f"{name} ist noch nicht vollständig hochgeladen.", 409)
        if sha256_file(part) != info["sha256"]:
            part.unlink(missing_ok=True)
            raise PaketError(f"{name} kam beschädigt an – bitte neu hochladen.", 422)
    for name in manifest["files"]:
        (folder / (name + ".teil")).replace(folder / name)
    stored = {k: v for k, v in manifest.items() if k != "bytes"}
    stored["abgelegt"] = time.time()
    tmp = folder / "manifest.json.neu"
    tmp.write_text(json.dumps(stored, ensure_ascii=False), "utf-8")
    tmp.replace(folder / "manifest.json")
    prune(core)
    return {"ok": True}


def prune(core: Any, removed: set[str] | None = None) -> list[str]:
    """Je Modell nur das neueste Training behalten; halbe Pakete nach drei Tagen weg; über Ægis gelöschte Modelle weg."""
    base = root(core)
    if not base.is_dir():
        return []
    if removed is None:
        try:
            raw = json.loads(core.get("local_mirror_removed") or "{}")
            removed = set(raw) if isinstance(raw, dict) else set()
        except (ValueError, TypeError, AttributeError):
            removed = set()
    gone: list[str] = []
    complete: dict[str, list[tuple[float, str]]] = {}
    for folder in (f for f in base.iterdir() if f.is_dir() and JOB_RE.fullmatch(f.name)):
        manifest = _read_manifest(folder)
        if not manifest:
            files = [p for p in folder.iterdir() if p.is_file()]
            if not files or time.time() - max(p.stat().st_mtime for p in files) > STALE_PARTIAL:
                gone.append(folder.name)
            continue
        name = str(manifest.get("model_name") or "").removesuffix(":latest")
        if name in removed or f"{name}:latest" in removed:
            gone.append(folder.name)
            continue
        complete.setdefault(name, []).append((float(manifest.get("finished_at") or 0), folder.name))
    for entries in complete.values():
        entries.sort()
        gone.extend(job_id for _, job_id in entries[:-1])
    for job_id in gone:
        shutil.rmtree(base / job_id, ignore_errors=True)
    return gone


def file_path(core: Any, job_id: str, name: str) -> Path:
    folder = _folder(core, job_id)
    manifest = _read_manifest(folder)
    if not manifest or valid_name(name) not in (manifest.get("files") or {}):
        raise PaketError("Dieses Paket liegt nicht auf dem Pi.", 404)
    return folder / name


def read_from(path: Path, offset: int) -> Iterator[bytes]:
    with open(path, "rb") as handle:
        handle.seek(max(0, offset))
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            yield block


# --- Gerät: hoch- und herunterladen (über die Geräte-Anmeldung des Abgleichs) -----------------------------------
def _client(core: Any):
    sync = core.sync
    row = sync.client() if sync.is_client() else None
    if not row:
        raise PaketError("Dieses Gerät ist mit keinem Pi gekoppelt.", 409)
    headers, _ = sync._auth(row)  # noqa: SLF001 – dieselbe Geräte-Anmeldung wie der Abgleich
    return sync._http(row["url"]), headers  # noqa: SLF001


def _detail(response: Any) -> str:
    try:
        return str(response.json().get("detail") or "")
    except Exception:  # noqa: BLE001
        return ""


def pi_listing(core: Any) -> dict:
    client, headers = _client(core)
    try:
        response = client.get("/api/sync/trainingspakete", headers=headers)
    finally:
        client.close()
    if response.status_code == 404:
        raise PaketError("Der Pi kennt Trainingspakete noch nicht (ältere Ægis-Version).", 404)
    if response.status_code != 200:
        raise PaketError(_detail(response) or f"Pi antwortet mit {response.status_code}.", response.status_code)
    return response.json()


def upload(core: Any, manifest: dict, files: dict[str, Path], progress=None) -> None:
    """Ein Paket auf den Pi legen – setzt bei einem Abbruch dort fort, wo der Pi steht."""
    check_manifest(manifest)
    job_id = manifest["job"]
    state = pi_listing(core)
    if any(p.get("job") == job_id for p in state.get("pakete") or []):
        return
    have = ((state.get("teile") or {}).get(job_id) or {}).get("dateien") or {}
    total = total_bytes(manifest)
    if total - sum(have.values()) > int(state.get("frei") or 0):
        raise PaketError("Auf dem Pi ist nicht genug Platz für dieses Modell.", 507)
    sent = sum(have.values())
    client, headers = _client(core)
    try:
        for name, path in files.items():
            size = manifest["files"][name]["size"]
            offset = int(have.get(name) or 0)
            if offset > size:
                offset = 0
            with open(path, "rb") as handle:
                handle.seek(offset)
                while offset < size:
                    data = handle.read(CHUNK)
                    if not data:
                        raise PaketError(f"{path.name} ist kürzer als erwartet.", 500)
                    response = client.put(f"/api/sync/trainingspakete/{job_id}/{name}", headers=headers,
                                          params={"offset": offset, "total": size}, content=data)
                    if response.status_code == 409 and _detail(response).startswith("stand:"):
                        offset = int(_detail(response).split(":", 1)[1])  # Pi steht woanders: dort weitermachen
                        handle.seek(offset)
                        continue
                    if response.status_code != 200:
                        raise PaketError(_detail(response) or f"Pi antwortet mit {response.status_code}.",
                                         response.status_code)
                    offset += len(data)
                    sent += len(data)
                    if progress:
                        progress(sent, total)
        response = client.post(f"/api/sync/trainingspakete/{job_id}", headers=headers, json=manifest,
                               timeout=1800)
        if response.status_code != 200:
            raise PaketError(_detail(response) or f"Pi antwortet mit {response.status_code}.", response.status_code)
    finally:
        client.close()


def download(core: Any, manifest: dict, target: Path, progress=None) -> Path:
    """Ein Paket vom Pi nach ``target`` laden (fortsetzbar, jede Datei mit Prüfsumme)."""
    check_manifest(manifest)
    job_id = manifest["job"]
    target.mkdir(parents=True, exist_ok=True)
    total, done = total_bytes(manifest), 0
    client, headers = _client(core)
    try:
        for name, info in manifest["files"].items():
            final = target / name
            if final.exists() and final.stat().st_size == info["size"] and sha256_file(final) == info["sha256"]:
                done += info["size"]
                continue
            part = target / (name + ".teil")
            offset = part.stat().st_size if part.exists() else 0
            if offset > info["size"]:
                part.unlink()
                offset = 0
            done += offset
            if offset < info["size"]:
                with client.stream("GET", f"/api/sync/trainingspakete/{job_id}/{name}", headers=headers,
                                   params={"offset": offset}) as response:
                    if response.status_code != 200:
                        response.read()
                        raise PaketError(_detail(response) or f"Pi antwortet mit {response.status_code}.",
                                         response.status_code)
                    with open(part, "ab") as handle:
                        for chunk in response.iter_bytes():
                            handle.write(chunk)
                            done += len(chunk)
                            if progress:
                                progress(done, total)
            if part.stat().st_size != info["size"] or sha256_file(part) != info["sha256"]:
                part.unlink(missing_ok=True)
                raise PaketError(f"{name} kam beschädigt an – Ægis lädt es noch einmal.", 422)
            part.replace(final)
    finally:
        client.close()
    (target / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False), "utf-8")
    return target
