"""Starts Ægis for the UI test "Hardware-Check and Modellordner" (e2e/modellordner.mjs).

- Hardware: a Windows PC with an RTX 4070 Ti (12 GB) and 32 GB memory (``AEGIS_HARDWARE_FIXTURE``).
- Ollama: ``tests/ollama_fake.FakeOllama`` with two models; their manifests and weights lie in a temporary Ollama
  folder (``OLLAMA_MODELS``) like on a real computer, so "Im Explorer zeigen" finds the file.
- Inbox (``AEGIS_MODEL_INBOX``): a new GGUF file, a safetensors folder and a file that is already in Ollama. The files
  are sparse – they show their real size without using disk space.
- Explorer is not started: ``ordner._launch`` only notes what would have been opened (``GET /e2e/geoeffnet``).
"""
from __future__ import annotations

import hashlib
import json
import os
import sys
import tempfile
from pathlib import Path

import uvicorn

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

PC = {"os": "windows", "os_version": "Windows 11 Pro 24H2", "machine": "AMD64", "hostname": "KI-PC",
      "cpu": "AMD Ryzen 7 7800X3D", "chip": "AMD Ryzen 7 7800X3D", "cores": 16, "ram_gb": 32.0, "apple_silicon": False,
      "unified_memory": False, "gpu_cores": 0, "bandwidth_gbs": 70.0, "disk_free_gb": 731.0,
      "gpus": [{"name": "NVIDIA GeForce RTX 4070 Ti", "vendor": "nvidia", "vram_gb": 12.0, "bandwidth_gbs": 504.0}]}
work = Path(tempfile.mkdtemp(prefix="aegis-ordner-"))
(work / "hw.json").write_text(json.dumps(PC))
os.environ["AEGIS_HARDWARE_FIXTURE"] = str(work / "hw.json")
os.environ["AEGIS_MODEL_INBOX"] = str(work / "Ægis Modelle")
os.environ["OLLAMA_MODELS"] = str(work / "ollama" / "models")
os.environ["AEGIS_OPEN_FOLDERS"] = "1"

from fastapi.responses import JSONResponse  # noqa: E402

from aegis.app import create_app  # noqa: E402
from aegis.config import Config  # noqa: E402
from aegis.localai import ordner  # noqa: E402
from tests.ollama_fake import FakeOllama  # noqa: E402

GB = 1024 ** 3
opened: list[list[str]] = []
ordner._launch = opened.append
ordner._system = lambda: "windows"


def sparse(path: Path, size: float, head: bytes = b"GGUF\x03\x00\x00\x00") -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "wb") as handle:
        handle.write(head)
        handle.truncate(int(size * GB))


def ollama_model(store: Path, name: str, size: float) -> None:
    digest = hashlib.sha256(name.encode()).hexdigest()
    sparse(store / "blobs" / f"sha256-{digest}", size)
    manifest = ordner._manifest(store, name)
    manifest.parent.mkdir(parents=True, exist_ok=True)
    manifest.write_text(json.dumps({"layers": [{"mediaType": "application/vnd.ollama.image.model",
                                                "digest": f"sha256:{digest}"}]}))


def main() -> None:
    config = Config.from_env()
    app = create_app(config)
    core = app.state.core
    fake = FakeOllama({"llama3.2:3b": 2.0, "qwen3:8b": 5.2}, pull_delay=float(os.environ.get("AEGIS_PULL_DELAY", "0.3")))
    core.http_transport = fake.transport()
    store = Path(os.environ["OLLAMA_MODELS"])
    ollama_model(store, "llama3.2:3b", 2.0)
    ollama_model(store, "qwen3:8b", 5.2)
    inbox = Path(os.environ["AEGIS_MODEL_INBOX"])
    sparse(inbox / "Mistral-Nemo-Instruct-12B-Q4_K_M.gguf", 7.1)
    sparse(inbox / "Phi-4-mini-Q5_K_M.gguf", 2.8)
    folder = inbox / "Qwen3-1.7B-Firmenwissen"
    (folder / "config.json").parent.mkdir(parents=True, exist_ok=True)
    (folder / "config.json").write_text('{"architectures": ["Qwen3ForCausalLM"]}')
    (folder / "tokenizer.json").write_text("{}")
    sparse(folder / "model.safetensors", 3.4, b"\x00" * 8)
    # Phi-4 mini lies in Ollama already (taken over earlier)
    phi = inbox / "Phi-4-mini-Q5_K_M.gguf"
    stat = phi.stat()
    done = Path(config.data_dir) / "lokale-ki" / "eingang.json"
    done.parent.mkdir(parents=True, exist_ok=True)
    done.write_text(json.dumps({ordner._key(phi, stat.st_size, stat.st_mtime): {
        "state": "fertig", "model": "phi-4-mini:latest", "label": "Phi-4 mini", "error": ""}}))
    ordner.STABLE_SECONDS = 0.0
    os.utime(phi, (stat.st_atime, stat.st_mtime))

    @app.get("/e2e/geoeffnet")
    async def was_opened():
        return JSONResponse(opened)

    uvicorn.run(app, host=config.host, port=config.port, log_level="warning")


if __name__ == "__main__":
    main()
