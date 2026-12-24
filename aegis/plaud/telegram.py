"""Telegram: "/aufnahmen" lists the latest recordings, a number opens one; fetching, searching and tasks as words."""
from __future__ import annotations

import datetime as dt
from typing import TYPE_CHECKING

from . import PlaudError, abruf, store

if TYPE_CHECKING:
    from ..core import Core


def when(rec: dict) -> str:
    return dt.datetime.fromtimestamp(rec["started_at"]).strftime("%d.%m. %H:%M") if rec["started_at"] else ""


def _line(number: int, rec: dict) -> str:
    title = rec["title"] or "Aufnahme"
    return f"{number}. {title}" + (f" ({when(rec)})" if rec["started_at"] else "")


def _tasks(items: list[dict]) -> list[str]:
    return [f"• {t['title']}" + (f" ({t['person']})" if t["person"] else "")
            + (f", bis {dt.date.fromisoformat(t['due_date']):%d.%m.%Y}" if t["due_date"] else "") for t in items]


async def answer(core: "Core", user: dict, argument: str) -> str:
    if not store.allowed(core, user):
        return "Die Aufnahmen sind ausgeschaltet."
    word, _, rest = argument.strip().partition(" ")
    word, rest, link = word.lower(), rest.strip(), f"{core.base_url()}/#/aufnahmen"
    try:
        if word in ("abrufen", "abruf", "holen", "neu", "sync", "fetch"):
            result = await abruf.run(core, user)
            text = "Eine neue Aufnahme ist da." if result["gelesen"] == 1 else \
                f"{result['gelesen']} neue Aufnahmen sind da." if result["gelesen"] else "Keine neuen Aufnahmen."
            if result["wartet"]:
                text += f"\nBei Plaud noch ohne Mitschrift: {result['wartet']}"
            return text
        if word in ("aufgaben", "aufgabe", "tasks"):
            items = store.tasks(core, user, limit=20)
            return "\n".join(["Offene Aufgaben aus Aufnahmen:", *_tasks(items), "", link]) if items else "Keine offenen Aufgaben aus Aufnahmen."
        if word.isdigit():
            rows = store.listing(core, user, "", 1, max(0, int(word[:6]) - 1))["items"]
            if not rows:
                return "Diese Aufnahme gibt es nicht."
            rec = store.detail(core, user, rows[0]["id"])
            lines = [_line(int(word[:6]), rec), "", rec["summary"][:2500] or store.plain(rec["segments"])[:2500] or "Noch keine Mitschrift."]
            if open_tasks := [t for t in rec["tasks"] if t["status"] == "offen"]:
                lines += ["", "Aufgaben:", *_tasks(open_tasks)]
            return "\n".join([*lines, "", f"{link}/{rec['id']}"])
        query = rest if word in ("suche", "suchen", "search") else argument.strip()
        rows = store.listing(core, user, query, 8)["items"]
        if not rows:
            return "Nichts gefunden." if query else abruf.status_text(core, user)
        return "\n".join([f"Treffer für „{query}“:" if query else "Neueste Aufnahmen:", *(_line(i, r) for i, r in enumerate(rows, 1)), "",
                          *([] if query else ["Lesen: /aufnahmen 1", "Suchen: /aufnahmen suche Begriff", "Mehr: /aufnahmen aufgaben, /aufnahmen abrufen", ""]), link])
    except PlaudError as exc:
        return str(exc)
