"""Telegram: "/gedaechtnis" shows what Ægis remembers, "/gedaechtnis <name>" everything about one entry, and the switches."""
from __future__ import annotations

from typing import TYPE_CHECKING

from . import erinnern, graph, store

if TYPE_CHECKING:
    from ..core import Core


async def answer(core: "Core", user: dict, argument: str) -> str:
    argument = argument.strip()
    if argument.lower() in ("an", "ein", "aus"):
        on = store.set_auto(core, user["id"], argument.lower() != "aus")["auto"]
        return "Ægis merkt sich ab jetzt wieder Personen, Orte und Themen aus Ihren Gesprächen." if on else \
            "Ægis merkt sich ab jetzt nichts mehr von selbst. Das bisherige Wissensnetz bleibt."
    if argument.lower().startswith("vergiss "):
        name = argument[8:].strip()
        hits = store.find(core, user["id"], name)
        if len(hits) != 1:
            names = ", ".join(n["name"] for n in hits[:6])
            return f"Das passt auf mehrere Einträge: {names}" if hits else f"Zu „{name}“ steht nichts im Wissensnetz."
        store.forget(core, user["id"], hits[0]["id"])
        graph.touch(core, user["id"])
        return f"Aus dem Wissensnetz gelöscht: {hits[0]['name']}"
    if argument:
        found = erinnern.find(core, user, argument, limit=4)
        return erinnern.as_text(found, 12) if found else f"Zu „{argument}“ steht nichts im Wissensnetz."
    lines = []
    rows = core.db.q("SELECT text FROM memories WHERE user_id = ? ORDER BY id", (user["id"],))
    if rows:
        lines += ["Das habe ich mir über Sie gemerkt:", *(f"• {r['text']}" for r in rows)]
    known = [n for n in store.nodes(core, user["id"]) if n["kind"] != "ich"]
    if known:
        known.sort(key=lambda n: -(n["last_seen"] or 0))
        lines += ["", "Aus dem Wissensnetz:"] if lines else ["Aus dem Wissensnetz:"]
        for kind, title in (("person", "Personen"), ("ort", "Orte"), ("thema", "Themen"), ("firma", "Firmen")):
            names = [n["name"] for n in known if n["kind"] == kind]
            if names:
                lines.append(f"• {title}: " + ", ".join(names[:12]) + (" …" if len(names) > 12 else ""))
        lines += ["", "Mehr zu einem Eintrag: /gedaechtnis und der Name."]
    return "\n".join(lines) if lines else "Ich habe mir noch nichts dauerhaft gemerkt."
