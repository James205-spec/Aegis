"""Startet Ægis für den Oberflächentest „Rechner-Verbund“ (seit 0.43.0): Pi, Mac und Windows-PC.

- Pi: eigenes Ægis (ohne Ollama) auf einem freien Port, mit zwei gekoppelten Geräten.
- Mac: das Ægis, das der Browser öffnet (``AEGIS_PORT``), MacBook Pro M3 Pro, Ollama nachgestellt.
- PC: Ægis ohne Oberfläche („ROBINS PC“, RTX 4090), holt sich wie die Windows-App Aufträge beim Pi ab und rechnet
  ganze Chat-Läufe mit seinem (nachgestellten) Ollama.
Mac und PC hängen über echtes HTTP am Pi – wie im Heimnetz oder über Tailscale.
"""
from __future__ import annotations

import asyncio
import json
import os
import socket
import sys
import tempfile
import threading
import time
from pathlib import Path

import httpx
import uvicorn

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

M3_PRO = {"os": "macos", "os_version": "macOS 15.4", "machine": "arm64", "hostname": "Robins-MacBook-Pro",
          "cpu": "Apple M3 Pro", "chip": "M3 Pro", "cores": 12, "ram_gb": 36.0, "apple_silicon": True,
          "unified_memory": True, "gpu_cores": 18, "bandwidth_gbs": 150.0, "disk_free_gb": 412.0,
          "gpus": [{"name": "Apple M3 Pro (18 GPU-Kerne)", "vendor": "apple", "vram_gb": 24.1}]}
WINDOWS_PC = {"os": "windows", "os_version": "Windows 11", "machine": "AMD64", "hostname": "ROBINS-PC",
              "cpu": "AMD Ryzen 9 7950X 16-Core Processor", "chip": "AMD Ryzen 9 7950X 16-Core Processor", "cores": 32,
              "ram_gb": 64.0, "bandwidth_gbs": 70.0, "disk_free_gb": 1460.0,
              "gpus": [{"name": "NVIDIA GeForce RTX 4090", "vendor": "nvidia", "vram_gb": 24.0, "bandwidth_gbs": 1008}]}
ADMIN = ("Robin Falk", "robin@nordlicht.example", "Nordlicht-Admin-2026")

work = Path(tempfile.mkdtemp(prefix="aegis-verbund-e2e-"))
(work / "hw.json").write_text(json.dumps(M3_PRO))
os.environ["AEGIS_HARDWARE_FIXTURE"] = str(work / "hw.json")

from aegis.app import create_app  # noqa: E402
from aegis.config import Config  # noqa: E402
from aegis.localai import hardware, relay  # noqa: E402
from aegis.localai.service import local_ai  # noqa: E402
from aegis.routers.auth import create_user  # noqa: E402
from tests.conftest import standalone_core  # noqa: E402
from tests.ollama_fake import FakeOllama  # noqa: E402

relay.POLL_WAIT = 2.0  # im Test schneller nachsehen (sonst 25 Sekunden)


def free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


class Slow(httpx.AsyncBaseTransport):
    """Der PC denkt vor dem ersten Wort kurz nach – damit „Rechnet auf ROBINS PC“ im Bild zu sehen ist."""

    def __init__(self, inner, delay: float):
        self.inner, self.delay = inner, delay

    async def handle_async_request(self, request):
        if request.url.path == "/api/chat" and self.delay:
            await asyncio.sleep(self.delay)
        return await self.inner.handle_async_request(request)


def serve(app, port: int) -> None:
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning"))
    threading.Thread(target=server.run, daemon=True).start()
    while not server.started:
        time.sleep(0.05)


def main() -> None:
    # Pi
    pi_port = free_port()
    pi_app = create_app(Config(data_dir=work / "pi", background=False, demo_delay=0.0))
    pi = pi_app.state.core
    pi_fake = FakeOllama({})
    pi_fake.online = False
    pi.http_transport = pi_fake.transport()
    create_user(pi, *ADMIN, "admin")
    serve(pi_app, pi_port)
    pi_url = f"http://127.0.0.1:{pi_port}"
    mac_device = pi.sync.create_device("Robins MacBook Pro")
    pc_device = pi.sync.create_device("ROBINS PC")

    # PC: Ægis ohne Fenster, holt Aufträge beim Pi ab (eigener Thread mit eigener Ereignisschleife)
    pc = standalone_core(Config(data_dir=work / "pc", background=False, demo_delay=0.0))
    pc_fake = FakeOllama({"qwen3:14b": 9.3, "qwen3:32b": 20.2, "gpt-oss:20b": 13.8}, tps=61.0)
    pc_fake.chat_delay = float(os.environ.get("AEGIS_PC_CHAT_DELAY", "1.6"))
    pc.http_transport = Slow(pc_fake.transport(), float(os.environ.get("AEGIS_PC_FIRST_DELAY", "2.5")))
    create_user(pc, *ADMIN, "admin")
    for key, value in (("ai_mode", "lokal"), ("local_model", "qwen3:14b"), ("local_share", "1")):
        pc.set(key, value)
    pc.sync.enable()
    pc.sync.save_client(pi_url, {"device_id": pc_device["device_id"], "secret": pc_device["secret"], "seqs": {}})
    pc_worker = local_ai(pc).worker
    pc_report = pc_worker.report

    async def report_pc():
        out = await pc_report()
        return {**out, "name": "ROBINS PC", "hardware": hardware.finish(dict(WINDOWS_PC))}

    pc_worker.report = report_pc
    threading.Thread(target=lambda: asyncio.run(pc_worker.loop()), daemon=True).start()

    # Mac: das Ægis im Browser
    config = Config.from_env()
    app = create_app(config)
    core = app.state.core
    mac_fake = FakeOllama({"llama3.2:3b": 2.0, "qwen3:8b": 5.2})
    mac_fake.chat_delay = 0.3
    core.http_transport = mac_fake.transport()
    core.sync.enable()
    core.sync.save_client(pi_url, {"device_id": mac_device["device_id"], "secret": mac_device["secret"], "seqs": {}})
    core.set("local_share", "1")
    mac_worker = local_ai(core).worker
    mac_report = mac_worker.report

    async def report_mac():
        return {**await mac_report(), "name": "Robins MacBook Pro"}

    mac_worker.report = report_mac

    started: list = []

    @app.get("/e2e/verbund")
    async def e2e_verbund():
        if not started:  # ohne Hintergrunddienste (AEGIS_BACKGROUND=0) den Abruf beim Pi hier starten
            started.append(asyncio.get_running_loop().create_task(mac_worker.loop()))
        local_ai(core).forget_nodes()
        return {"pc": f"geraet:{pc_device['device_id']}", "mac_sees": [n["name"] for n in local_ai(core).worker.verbund],
                "pc_chats": sum(1 for r in pc_fake.requests if r[1] == "/api/chat"),
                "mac_chats": sum(1 for r in mac_fake.requests if r[1] == "/api/chat"),
                "pc_messages": pc.db.val("SELECT count(*) FROM messages")}

    uvicorn.run(app, host=config.host, port=config.port, log_level="warning")


if __name__ == "__main__":
    main()
