"""Startet Ægis für den Oberflächentest „Alle Geräte gleich“ (0.61.0, e2e/angleichen.mjs): Pi, Mac und Windows-PC.

- Pi: eigenes Ægis (ohne Ollama), Mac und PC sind gekoppelt; er hat Telegram-Kosten des Monats.
- PC („ROBINS PC“, RTX 4090): Qwen 3 14B, die Exemplare „Vera“ (dort trainiert) und „Kai“ (frisch), Llama 3.3 70B.
- Mac (das Ægis im Browser, MacBook Pro M3 Pro, 36 GB): nur Qwen 3 8B. Er soll sehen, was ihm fehlt, „Vera“ holen,
  im Hintergrund angleichen – Llama 3.3 70B passt nicht und wird nur angeboten. Verbrauch & Kosten rechnet der Pi.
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
from datetime import date, timedelta
from pathlib import Path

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
GB = 1024 ** 3

work = Path(tempfile.mkdtemp(prefix="aegis-angleichen-e2e-"))
(work / "hw.json").write_text(json.dumps(M3_PRO))
os.environ["AEGIS_HARDWARE_FIXTURE"] = str(work / "hw.json")

from aegis import usage  # noqa: E402
from aegis.app import create_app  # noqa: E402
from aegis.config import Config  # noqa: E402
from aegis.db import now  # noqa: E402
from aegis.localai import hardware, models, relay  # noqa: E402
from aegis.localai.service import local_ai  # noqa: E402
from aegis.routers.auth import create_user  # noqa: E402
from tests.conftest import standalone_core  # noqa: E402
from tests.ollama_fake import FakeOllama  # noqa: E402

relay.POLL_WAIT = 2.0  # im Test schneller nachsehen (sonst 25 Sekunden)


def free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def serve(app, port: int) -> None:
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning"))
    threading.Thread(target=server.run, daemon=True).start()
    while not server.started:
        time.sleep(0.05)


def spend(core, provider: str, model: str, area: str, tin: int, tout: int, calls: int, day: str) -> None:
    """Verbrauch eines Tages eintragen (wie ihn usage.record über den Monat sammelt)."""
    node = core.sync.node()
    core.db.x("INSERT INTO usage_daily(id, day, node, provider, model, area, calls, tokens_in, tokens_out, estimated, "
              "updated_at) VALUES(?,?,?,?,?,?,?,?,?,0,?)",
              ("|".join((node, day, provider, model, area)), day, node, provider, model, area, calls, tin, tout, now()))


def vera(core) -> None:
    """„Vera“ – ein Exemplar von Qwen 3 14B, auf dem PC trainiert (Register und Trainings gleichen sich ab)."""
    stamp = now()
    core.db.x("INSERT OR IGNORE INTO ft_datasets(id, name, kind, description, status, created_at, updated_at) "
              "VALUES(?,?,?,?,?,?,?)", ("ds-vera", "Vera – OSINT-Recherche", "frei", "Recherche-Akten", "fertig",
                                         stamp, stamp))
    models.register_model(core, "vera:14b", "kopie", label="Vera", base="qwen3:14b", meta={"copy_of": "qwen3:14b"})
    # „Kai“ – ein frisches Exemplar ohne Training, am PC angelegt
    models.register_model(core, "kai:14b", "kopie", label="Kai", base="qwen3:14b", meta={"copy_of": "qwen3:14b"})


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
    today = date.today()
    for offset, (tin, tout, calls) in enumerate([(310_000, 42_000, 18), (520_000, 61_000, 27), (880_000, 120_000, 41)]):
        day = (today - timedelta(days=offset)).isoformat()
        spend(pi, "mistral", "ministral-14b-2512", "telegram", tin, tout, calls, day)

    # PC: Ægis ohne Fenster, meldet sich beim Pi (eigener Thread mit eigener Ereignisschleife)
    pc = standalone_core(Config(data_dir=work / "pc", background=False, demo_delay=0.0))
    pc_fake = FakeOllama({"qwen3:14b": 9.3, "vera:14b": 9.3, "kai:14b": 9.3, "llama3.3:70b": 43.0}, tps=61.0)
    import hashlib

    pc_fake.digests["kai:14b"] = hashlib.sha256(b"qwen3:14b").hexdigest()  # frische Kopie = dieselben Dateien
    pc.http_transport = pc_fake.transport()
    create_user(pc, *ADMIN, "admin")
    pc.set("local_share", "1")
    vera(pc)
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
    mac_fake = FakeOllama({"qwen3:8b": 5.2}, pull_delay=float(os.environ.get("AEGIS_PULL_DELAY", "0.25")))
    core.http_transport = mac_fake.transport()
    core.sync.enable()
    core.sync.save_client(pi_url, {"device_id": mac_device["device_id"], "secret": mac_device["secret"], "seqs": {}})
    core.set("local_share", "1")
    core.set("local_mirror", "fragen")
    vera(core)
    # Training von Vera – auf dem PC gelaufen; der Mac hat es noch nicht
    stamp = now()
    core.db.x("INSERT INTO ft_jobs(id, dataset_id, name, base_key, params, status, device, result, model_name, "
              "created_at, finished_at) VALUES(?,?,?,?,?,?,?,?,?,?,?)",
              ("a0b1c2d3e4f5", "ds-vera", "Vera", "qwen3-14b",
               json.dumps({"exemplar": "vera:14b", "exemplar_label": "Vera", "method": "lora"}), "fertig",
               "pc-knoten", json.dumps({"deployed": True}), "vera:14b", stamp - 7200, stamp - 3600))
    core.db.x("INSERT OR REPLACE INTO ft_devices(id, name, hardware, can_train, tools, last_seen) VALUES(?,?,?,?,?,?)",
              ("pc-knoten", "ROBINS PC", json.dumps(WINDOWS_PC), 1, "bereit", stamp))
    for offset, (tin, tout, calls) in enumerate([(640_000, 210_000, 22), (410_000, 150_000, 15)]):
        day = (today - timedelta(days=offset)).isoformat()
        spend(core, "mistral", "mistral-large-latest", "chat", tin, tout, calls, day)
    spend(core, "ollama", "qwen3:8b", "chat", 900_000, 260_000, 33, today.isoformat())
    mac_worker = local_ai(core).worker
    mac_report = mac_worker.report

    async def report_mac():
        return {**await mac_report(), "name": "Robins MacBook Pro"}

    mac_worker.report = report_mac
    started: list = []

    @app.get("/e2e/angleichen")
    async def e2e_angleichen(tick: int = 0):
        if not started:  # ohne Hintergrunddienste (AEGIS_BACKGROUND=0) den Abruf beim Pi hier starten
            started.append(asyncio.get_running_loop().create_task(mac_worker.loop()))
        local_ai(core).forget_nodes()
        if tick:
            await local_ai(core).angleich.tick()
        usage.forget_remote()
        return {"mac_sees": [n["name"] for n in mac_worker.verbund], "mac_models": sorted(mac_fake.models)}

    uvicorn.run(app, host=config.host, port=config.port, log_level="warning")


if __name__ == "__main__":
    main()
