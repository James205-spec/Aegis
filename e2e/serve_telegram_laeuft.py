"""Startet Ægis für den Oberflächentest „Telegram-Anfragen unter Läuft gerade“ (aegis/anfragen.py).

Die Bot-API von Telegram ist nachgestellt. ``POST /e2e/telegram`` schickt eine Nachricht wie von Robins Handy an den
echten Bot (``TelegramBot.handle_update``); die Antwort des Agenten ist ein Drehbuch (Nachdenken, OSINT-Werkzeug,
Text), das je ``POST /e2e/weiter`` einen Abschnitt weitergeht – so lässt sich der Zwischenstand fotografieren.
"""
from __future__ import annotations

import asyncio
import json
import logging
import sys
from pathlib import Path

import httpx
import uvicorn

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from aegis.app import create_app  # noqa: E402
from aegis import telegram as telegram_module  # noqa: E402,I001 – erst nach der App (Importreihenfolge)
from aegis.config import Config  # noqa: E402
from aegis.db import now  # noqa: E402

ANSWER = ("Die **Polarstern Logistik GmbH** ist im Handelsregister Hamburg eingetragen (HRB 123456), "
          "Geschäftsführerin ist Hanna Wendelmoor. Die Website polarstern-logistik.example ist seit 2014 registriert, "
          "das Impressum passt zu den Registerdaten.")


def fake_bot(request: httpx.Request) -> httpx.Response:
    method = request.url.path.rsplit("/", 1)[-1]
    if method == "getMe":
        return httpx.Response(200, json={"ok": True, "result": {"username": "aegis_nordlicht_bot"}})
    return httpx.Response(200, json={"ok": True, "result": {"message_id": 1}})


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    config = Config.from_env()
    app = create_app(config)
    core = app.state.core
    core.http_transport = httpx.MockTransport(fake_bot)
    gates: list[asyncio.Event] = []  # je /e2e/weiter geht es einen Abschnitt weiter

    breakdown = {"system": 2400, "tools": 5200, "history": 0, "user": 14, "knowledge": 0, "tool_results": 0, "answer": 0}

    def done_step(step_id: int, ms: int, tokens: int, result: str) -> dict:
        breakdown["tool_results"] += tokens
        return {"type": "step_done", "id": step_id, "ok": True, "ms": ms, "tokens": tokens, "result": result,
                "sources": [], "files": [], "charts": [], "drops": [], "breakdown": dict(breakdown)}

    async def scripted_agent(core_, user, conversation_id, text, channel="web", emit=None, **kwargs):
        t = now()
        breakdown['tool_results'] = 0
        core_.db.x("INSERT INTO messages(conversation_id, role, content, created_at) VALUES(?,?,?,?)",
                   (conversation_id, "user", text, t))
        core_.db.x("UPDATE conversations SET title = ?, updated_at = ? WHERE id = ?",
                   ("Polarstern prüfen", t, conversation_id))
        await emit({"type": "start", "provider": "mistral", "model": "ministral-14b-2512", "context_window": 256000})
        steps = [{"kind": "tool", "id": 1, "name": "search_web", "label": "Websuche",
                  "args": {"query": "Polarstern Logistik GmbH Hamburg"}},
                 {"kind": "tool", "id": 2, "name": "osint_company", "label": "OSINT-Prüfung: Firma",
                  "args": {"name": "Polarstern Logistik GmbH"}}]
        await asyncio.sleep(0.3)
        await emit({"type": "step", **steps[0]})
        await asyncio.sleep(0.3)
        await emit(done_step(1, 812, 640, "6 Treffer, u. a. handelsregister.example"))
        await emit({"type": "step", **steps[1]})
        await gates[0].wait()
        await emit(done_step(2, 2140, 1180, "Handelsregister, Impressum und Domain stimmen überein"))
        await emit({"type": "delta", "text": ANSWER[:118]})
        await gates[1].wait()
        await emit({"type": "delta", "text": ANSWER[118:]})
        meta = {"provider": "mistral", "model": "ministral-14b-2512", "steps": steps, "context_window": 256000,
                "breakdown": breakdown}
        core_.db.x("INSERT INTO messages(conversation_id, role, content, meta, created_at) VALUES(?,?,?,?,?)",
                   (conversation_id, "assistant", ANSWER, json.dumps(meta), now()))
        message = {"content": ANSWER, "meta": meta}
        await emit({"type": "done", "message": message})
        return message

    telegram_module.run_agent = scripted_agent

    @app.post("/e2e/telegram")
    async def send():
        core.set("telegram_bot_token", "E2E-TOKEN")
        core.set("telegram_enabled", "1")
        admin = core.db.one("SELECT * FROM users WHERE role = 'admin'")
        core.db.x("UPDATE users SET telegram_chat_id = '4711' WHERE id = ?", (admin["id"],))
        if not core.telegram.running:
            await core.telegram.start(poll=False)
        gates[:] = [asyncio.Event(), asyncio.Event()]
        update = {"update_id": 1, "message": {"chat": {"id": 4711, "type": "private"}, "from": {"username": "robin"},
                                              "text": "Wie zuverlässig liefert Polarstern Logistik?"}}
        task = asyncio.create_task(core.telegram.handle_update(update))
        app.state.tasks.add(task)
        task.add_done_callback(app.state.tasks.discard)
        return {"ok": True}

    @app.post("/e2e/weiter")
    async def weiter():
        next((g for g in gates if not g.is_set()), asyncio.Event()).set()
        return {"ok": True}

    uvicorn.run(app, host=config.host, port=config.port, log_level="warning")


if __name__ == "__main__":
    main()
