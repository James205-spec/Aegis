"""Startet Ægis für den Oberflächentest „OSINT-Tiefenrecherche mit lokaler KI“ – ohne Internet und ohne Schlüssel.

- OSINT-Quellen (Handelsregister, GLEIF, DNS, OpenStreetMap, Sanktionslisten …): ``tests/osint_fixtures.py``.
- Lokales Modell: ``tests/ollama_fake.FakeOllama`` mit qwen3:8b auf einem MacBook Pro M3 Pro.
- Internet der Tiefenrecherche (Suchdienst und Webseiten zur Polarstern Logistik GmbH) und die Antworten des lokalen
  Modells darauf: ``tests/research_fake.py``.
- ``POST /e2e/recherche`` startet die Warteschlange der Tiefenrecherche (im Test läuft kein Hintergrund),
  ``POST /e2e/tempo`` macht Modell und Suchdienst schneller oder langsamer, ``POST /e2e/klein`` lässt das Modell
  wie ein kleines lokales Modell antworten (``tests/research_fake.SmallModel``).
"""
from __future__ import annotations

import asyncio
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
from aegis.agent import tools as agent_tools  # noqa: E402
from aegis.app import create_app  # noqa: E402
from aegis.config import Config  # noqa: E402
from aegis.localai import research as research_mod  # noqa: E402
from aegis.osint import net  # noqa: E402
from tests import osint_fixtures as fx  # noqa: E402
from tests.ollama_fake import FakeOllama  # noqa: E402
from tests.research_fake import PAGES, ResearchWeb, SmallModel  # noqa: E402

PAGE_HOSTS = {url.split("/")[2] for url in PAGES}


def main() -> None:
    net.is_public_ip = fx.is_public_ip_for_tests
    net.resolve_public = lambda host: host.endswith(".example") or host in (
        "rdap.db.ripe.net", "rdap.verisign.com", "shz.de", "www.shz.de", "scontent-fra5-1.xx.fbcdn.net",
        "panoramax.openstreetmap.fr")
    config = Config.from_env()
    app = create_app(config)
    core = app.state.core
    fake = FakeOllama({"qwen3:8b": 5.2, "llama3.2:3b": 2.0})
    fake.chat_delay = float(os.environ.get("AEGIS_CHAT_DELAY", "0.5"))
    web = ResearchWeb()

    def internet(request: httpx.Request) -> httpx.Response:
        if request.url.host == "html.duckduckgo.com" or request.url.host in PAGE_HOSTS:
            return web(request)
        if push.allowed_endpoint(str(request.url)):
            return httpx.Response(201)
        return fx.handler(request)

    fake.web = internet
    core.http_transport = fake.transport()
    agent_tools.is_public_host = lambda host: host in PAGE_HOSTS or host.endswith(".example")
    research_mod.PAUSE_SEARCH = float(os.environ.get("AEGIS_SEARCH_PAUSE", "0.6"))
    research_mod.PAUSE_PAGE = 0.3
    tasks: list[asyncio.Task] = []

    @app.post("/e2e/recherche")
    async def start_research_loop():
        if not tasks:
            tasks.append(asyncio.create_task(research_mod.research(core).loop()))
        research_mod.research(core).wake.set()
        return {"ok": True}

    @app.post("/e2e/tempo")
    async def tempo(body: dict):
        fake.chat_delay = float(body.get("chat_delay", fake.chat_delay))
        research_mod.PAUSE_SEARCH = float(body.get("search_pause", research_mod.PAUSE_SEARCH))
        return {"ok": True}

    @app.post("/e2e/klein")
    async def small(body: dict):
        fake.hook = SmallModel(fail_summary=bool(body.get("fail_summary", True))) if body.get("on", True) else None
        return {"ok": True}

    uvicorn.run(app, host=config.host, port=config.port, log_level="warning")


if __name__ == "__main__":
    main()
