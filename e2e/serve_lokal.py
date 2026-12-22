"""Startet Ægis für den Oberflächentest „Lokale KI“ – mit nachgestelltem Ollama und Mac-Hardware.

- Ollama: ``tests/ollama_fake.FakeOllama`` (zwei Modelle installiert, Downloads mit sichtbarem Fortschritt).
- Hardware: ein MacBook Pro mit M3 Pro und 36 GB (``AEGIS_HARDWARE_FIXTURE``).
- ``AEGIS_LEAK_THINKING`` (tags/orphan/trailing): das Modell schreibt sein Nachdenken in den Antworttext – Ægis muss es
  ausblenden.
- Internet gibt es nicht; Mitteilungen nimmt ein nachgestellter Push-Dienst an.
(Die Tiefenrecherche gehört zur OSINT-Recherche: ``e2e/serve_tiefenrecherche.py``.)
"""
from __future__ import annotations

import json
import os
import sys
import tempfile
from pathlib import Path

import httpx
import uvicorn

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

M3_PRO = {"os": "macos", "os_version": "macOS 15.4", "machine": "arm64", "hostname": "Robins-MacBook-Pro",
          "cpu": "Apple M3 Pro", "chip": "M3 Pro", "cores": 12, "ram_gb": 36.0, "apple_silicon": True,
          "unified_memory": True, "gpu_cores": 18, "bandwidth_gbs": 150.0, "disk_free_gb": 412.0,
          "gpus": [{"name": "Apple M3 Pro (18 GPU-Kerne)", "vendor": "apple", "vram_gb": 24.1}]}

fixture = Path(tempfile.mkdtemp(prefix="aegis-hw-")) / "hw.json"
fixture.write_text(json.dumps(M3_PRO))
os.environ["AEGIS_HARDWARE_FIXTURE"] = str(fixture)

from aegis import push  # noqa: E402
from aegis.app import create_app  # noqa: E402
from aegis.config import Config  # noqa: E402
from tests.ollama_fake import FakeOllama  # noqa: E402


def main() -> None:
    config = Config.from_env()
    app = create_app(config)
    core = app.state.core
    fake = FakeOllama({"llama3.2:3b": 2.0, "qwen3:8b": 5.2}, pull_delay=float(os.environ.get("AEGIS_PULL_DELAY", "0.12")))
    fake.chat_delay = float(os.environ.get("AEGIS_CHAT_DELAY", "0.5"))
    fake.leak_thinking = os.environ.get("AEGIS_LEAK_THINKING", "")  # Modell schreibt Nachdenken in den Text

    def internet(request: httpx.Request) -> httpx.Response:
        if push.allowed_endpoint(str(request.url)):
            return httpx.Response(201)
        return httpx.Response(599, json={"error": "Im Test kein Internet"})

    fake.web = internet
    core.http_transport = fake.transport()

    uvicorn.run(app, host=config.host, port=config.port, log_level="warning")


if __name__ == "__main__":
    main()
