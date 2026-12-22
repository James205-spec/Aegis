"""Ægis for the UI test "Health page" (e2e/zustand.mjs). POST /e2e/kaputt breaks one loop, one document and logs an error;
a paired Mac and a Windows PC that sleeps are added. Everything the page shows and repairs is real."""
from __future__ import annotations

import asyncio
import logging
import os
import sys
import time
from pathlib import Path

import uvicorn

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from aegis import sicherung, zustand  # noqa: E402
from aegis.app import create_app  # noqa: E402
from aegis.config import Config  # noqa: E402

sicherung.device_label = lambda: "aegis-pi"
zustand.shutil = type("Disk", (), {"disk_usage": staticmethod(lambda _: type("U", (), {"free": 187 * 1024**3, "total": 234 * 1024**3}))})
app = create_app(Config.from_env())
core = app.state.core


@app.post("/e2e/kaputt")
async def break_things():
    if not core.db.val("SELECT count(*) FROM knowledge_bases"):
        kb = core.kb.create("Handbuch", "", ["admin"], None) if hasattr(core.kb, "create") else None
        kb_id = kb["id"] if isinstance(kb, dict) else kb
        core.kb.add_document(kb_id, "Urlaub.txt", "text/plain", "Jede Person hat 30 Tage Urlaub im Jahr.".encode(), None)
        await core.kb.wait_idle()
        core.sync.enable()
        for name, ago in (("Robins MacBook Pro", 20), ("RobinsPC", 5 * 3600)):
            device = core.sync.create_device(name)
            core.db.x("UPDATE sync_devices SET last_seen = ? WHERE name = ?", (time.time() - ago, name))
            assert device
    for kb in core.db.q("SELECT id FROM knowledge_bases"):
        core.kb._db(kb["id"]).x("UPDATE documents SET status = 'fehler', error = 'broken for the test'")

    loop = core.loops.entries["radar"]
    real = loop.factory if not getattr(loop, "stuck", False) else loop.real

    async def stuck():
        await asyncio.Event().wait()

    core.loops.start("radar", stuck, idle=0)
    await asyncio.sleep(0.1)
    entry = core.loops.entries["radar"]
    entry.pulse -= 1860
    entry.idle, entry.factory, entry.real, entry.stuck = 900, real, real, True
    if not core.errors.latest():
        logging.getLogger("aegis.radar").error("Source OpenAI News: HTTP 503 for https://news.example/feed?token=geheim-4711")
    return {"ok": True}


if __name__ == "__main__":
    uvicorn.run(app, host="127.0.0.1", port=int(os.environ["AEGIS_PORT"]), log_level="warning")
