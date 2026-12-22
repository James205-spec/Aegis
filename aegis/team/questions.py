"""Fragen der KI-Mitarbeiter an den Nutzer – per Telegram und in Ægis beantwortbar.

Kai stellt im Auto-Modus Fragen mit ``team_frage``, wartet aber nicht darauf: Die Frage geht per Telegram raus
(„Kai (Projekt Wetter-App) fragt: …“), der Nutzer antwortet einfach auf diese Nachricht (Antworten-Funktion von Telegram)
oder in Ægis auf der Projektseite. Die Antwort fließt in die nächste Runde bzw. Aufgabe ein.
"""
from __future__ import annotations

import logging
import secrets
from typing import TYPE_CHECKING

from ..db import now
from .service import TeamError

if TYPE_CHECKING:
    from ..core import Core

log = logging.getLogger("aegis.team.questions")


def _out(core: "Core", row: dict) -> dict:
    agent = core.db.one("SELECT name, avatar FROM team_agents WHERE id = ?", (row["agent_id"],))
    project = core.db.val("SELECT name FROM team_projects WHERE id = ?", (row["project_id"],)) if row["project_id"] else ""
    return {"id": row["id"], "agent_id": row["agent_id"], "agent": agent["name"] if agent else "",
            "project_id": row["project_id"], "project": project or "", "task_id": row["task_id"],
            "question": row["question"], "answer": row["answer"], "asked_at": row["asked_at"],
            "answered_at": row["answered_at"], "used": bool(row.get("used", 0)),
            "via_telegram": bool(row["telegram_message_id"])}


async def ask(core: "Core", user_id: int, agent: dict, question: str, project_id: str = "", task_id: str = "") -> dict:
    question = " ".join((question or "").split())[:800]
    if len(question) < 5:
        raise TeamError("Die Frage ist zu kurz.")
    recent = core.db.val("SELECT count(*) FROM team_questions WHERE agent_id = ? AND answered_at IS NULL AND "
                         "asked_at > ?", (agent["id"], now() - 3600))
    if recent >= 5:
        raise TeamError("Es sind schon fünf Fragen offen – erst die Antworten abwarten und an etwas anderem arbeiten.")
    qid = secrets.token_hex(5)
    core.db.x("INSERT INTO team_questions(id, user_id, agent_id, project_id, task_id, question, asked_at) "
              "VALUES(?,?,?,?,?,?,?)", (qid, user_id, agent["id"], project_id, task_id, question, now()))
    sent = await _send(core, user_id, agent, question, project_id)
    if sent:
        core.db.x("UPDATE team_questions SET telegram_message_id = ? WHERE id = ?", (sent, qid))
    return _out(core, core.db.one("SELECT * FROM team_questions WHERE id = ?", (qid,)))


async def _send(core: "Core", user_id: int, agent: dict, question: str, project_id: str) -> int | None:
    bot = core.telegram
    user = core.user_by_id(user_id)
    if bot is None or not bot.running or not user or not user.get("telegram_chat_id"):
        return None
    project = core.db.val("SELECT name FROM team_projects WHERE id = ?", (project_id,)) if project_id else ""
    where = f" (Projekt „{project}“)" if project else ""
    text = (f"**{agent['name']}{where} fragt:** {question}\n\nAntworte einfach auf diese Nachricht – ich arbeite "
            "inzwischen an etwas anderem weiter.")
    try:
        return await bot.send_text(user["telegram_chat_id"], text)
    except Exception:  # noqa: BLE001 – ohne Telegram bleibt die Frage in Ægis sichtbar
        log.exception("Frage per Telegram")
        return None


def answer(core: "Core", user: dict, question_id: str, text: str) -> dict:
    row = core.db.one("SELECT * FROM team_questions WHERE id = ?", (question_id,))
    if not row or (user.get("role") != "admin" and row["user_id"] != user["id"]):
        raise TeamError("Frage nicht gefunden.", 404)
    text = (text or "").strip()[:4000]
    if not text:
        raise TeamError("Bitte eine Antwort eingeben.")
    core.db.x("UPDATE team_questions SET answer = ?, answered_at = ? WHERE id = ?", (text, now(), question_id))
    from .service import team

    team(core).wake.set()
    return _out(core, core.db.one("SELECT * FROM team_questions WHERE id = ?", (question_id,)))


def by_telegram_reply(core: "Core", user: dict, message_id: int | None) -> dict | None:
    if not message_id:
        return None
    row = core.db.one("SELECT * FROM team_questions WHERE user_id = ? AND telegram_message_id = ?",
                      (user["id"], message_id))
    return _out(core, row) if row else None


def open_for(core: "Core", user_id: int | None = None, project_id: str = "") -> list[dict]:
    where, args = ["answered_at IS NULL"], []
    if user_id is not None:
        where.append("user_id = ?")
        args.append(user_id)
    if project_id:
        where.append("project_id = ?")
        args.append(project_id)
    return [_out(core, r) for r in core.db.q(f"SELECT * FROM team_questions WHERE {' AND '.join(where)} "
                                             "ORDER BY asked_at DESC LIMIT 30", tuple(args))]


def list_for(core: "Core", project_id: str = "", limit: int = 20, answered: bool | None = None) -> list[dict]:
    where, args = ["project_id = ?"], [project_id]
    if answered is True:
        where.append("answered_at IS NOT NULL")
    elif answered is False:
        where.append("answered_at IS NULL")
    rows = core.db.q(f"SELECT * FROM team_questions WHERE {' AND '.join(where)} ORDER BY asked_at DESC LIMIT ?",
                     (*args, limit))
    return [_out(core, r) for r in rows]


def mark_used(core: "Core", project_id: str) -> None:
    """Beantwortete Fragen, die in eine Aufgabe eingeflossen sind, nicht noch einmal mitgeben."""
    core.db.x("UPDATE team_questions SET used = 1 WHERE project_id = ? AND answered_at IS NOT NULL", (project_id,))
