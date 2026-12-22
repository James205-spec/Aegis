"""Startet Ægis für den Oberflächentest „AI Team“ – ohne Internet und ohne Schlüssel.

Wie ``e2e/serve_tiefenrecherche.py`` (OSINT-Quellen, lokales Modell, Internet der Tiefenrecherche nachgestellt), dazu:
- ``POST /e2e/team`` startet den Takt des KI-Teams und die Warteschlange der Tiefenrecherche (im Test läuft kein
  Hintergrund).
- ``POST /e2e/vergessen`` lässt eine Beobachtung die Hälfte ihrer bekannten Funde vergessen – die nächste Runde
  findet dann „Neues“ (so sieht die Akte einer Folgerunde mit Neuigkeiten aus).
- ``POST /e2e/rechner`` schaltet den „Rechner“ an oder aus (lokale Mitarbeiter warten, solange er aus ist).
- ``AEGIS_E2E_KAI=1``: Kai baut die HTML-Übersicht über einen Stellvertreter statt eines Sprachmodells
  (``e2e/kai_stub.py``).
- ``AEGIS_E2E_PROJEKT=1``: Kai und Vera arbeiten in Projekten über Stellvertreter (``e2e/kai_projekt_stub.py``),
  ``POST /e2e/chat-kai`` legt einen Chat an, in dem Kai eine HTML-Seite baut, ``POST /e2e/auto-jetzt`` überspringt
  die Pause des Auto-Modus.
- ``AEGIS_E2E_SCHWACH=1``: Kai läuft mit einem absichtlich schwachen Modell (``e2e/kai_schwach_stub.py``),
  ``POST /e2e/chat-kai-schwach`` lässt ihn im Chat eine Seite „bauen“.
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
from aegis.team.service import team  # noqa: E402
from tests import osint_fixtures as fx  # noqa: E402
from tests.ollama_fake import FakeOllama  # noqa: E402
from tests.research_fake import PAGES, ResearchWeb  # noqa: E402

PAGE_HOSTS = {url.split("/")[2] for url in PAGES}


def main() -> None:
    net.is_public_ip = fx.is_public_ip_for_tests
    net.resolve_public = lambda host: host.endswith(".example") or host in (
        "rdap.db.ripe.net", "rdap.verisign.com", "shz.de", "www.shz.de", "panoramax.openstreetmap.fr")
    config = Config.from_env()
    app = create_app(config)
    core = app.state.core
    fake = FakeOllama({"qwen3:8b": 5.2, "llama3.2:3b": 2.0})
    fake.chat_delay = float(os.environ.get("AEGIS_CHAT_DELAY", "0.05"))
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
    research_mod.PAUSE_SEARCH = float(os.environ.get("AEGIS_SEARCH_PAUSE", "0.15"))
    research_mod.PAUSE_PAGE = 0.05
    tasks: list[asyncio.Task] = []
    svc = team(core)
    real_compute = svc.compute
    switch = {"on": True}

    async def compute(fresh: bool = False) -> dict:
        if switch["on"]:
            return await real_compute(fresh)
        return {"lokal": False, "model": core.get("local_model"), "nodes": [{"name": "Robins-MacBook-Pro", "online": False}],
                "reason": "Der lokale Rechner ist gerade aus – lokale Mitarbeiter legen los, sobald er an ist."}

    svc.compute = compute
    if os.environ.get("AEGIS_E2E_KAI") == "1":
        from e2e import kai_stub

        kai_stub.install(core)
    if os.environ.get("AEGIS_E2E_PROJEKT") == "1":
        from e2e import kai_projekt_stub

        kai_projekt_stub.install(core)

        @app.post("/e2e/chat-kai")
        async def chat_kai(body: dict):
            user = core.db.one("SELECT * FROM users WHERE role = 'admin'")
            return {"conversation_id": await kai_projekt_stub.chat_preview(core, user, body.get("text", ""))}

        @app.post("/e2e/auto-jetzt")
        async def auto_now(body: dict):
            from aegis.team import projects

            projects.save_state(core, body["project_id"], last_round_at=0)
            svc.wake.set()
            return {"ok": True}

    if os.environ.get("AEGIS_E2E_SCHWACH") == "1":
        from aegis.agent.runner import create_conversation, run_agent
        from e2e import kai_schwach_stub

        kai_schwach_stub.install(core)

        @app.post("/e2e/chat-kai-schwach")
        async def chat_kai_weak(body: dict):
            user = core.db.one("SELECT * FROM users WHERE role = 'admin'")
            conv = create_conversation(core, user["id"], "web", "Kai")
            core.db.x("UPDATE conversations SET agent_id = 'kai' WHERE id = ?", (conv["id"],))
            await run_agent(core, dict(user), conv["id"], body.get("text", ""))
            return {"conversation_id": conv["id"]}

    @app.post("/e2e/team")
    async def start_loops():
        if not tasks:
            tasks.append(asyncio.create_task(research_mod.research(core).loop()))
            tasks.append(asyncio.create_task(svc.loop()))
        svc.wake.set()
        research_mod.research(core).wake.set()
        return {"ok": True}

    @app.post("/e2e/rechner")
    async def computer(body: dict):
        switch["on"] = bool(body.get("on", True))
        svc._compute = None  # noqa: SLF001
        svc.wake.set()
        return {"ok": True}

    @app.post("/e2e/vergessen")
    async def forget(body: dict):
        row = core.db.one("SELECT known FROM team_watches WHERE id = ?", (body["watch_id"],))
        known = json.loads(row["known"] or "[]")
        core.db.x("UPDATE team_watches SET known = ? WHERE id = ?",
                  (json.dumps(known[: len(known) // 2]), body["watch_id"]))
        return {"ok": True, "known": len(known) // 2}

    uvicorn.run(app, host=config.host, port=config.port, log_level="warning")


if __name__ == "__main__":
    main()
