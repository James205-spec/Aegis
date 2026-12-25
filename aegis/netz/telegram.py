"""Telegram: "/gedaechtnis" shows what Ægis remembers, "/gedaechtnis <name>" everything about one entry, and the switches."""
from __future__ import annotations

from typing import TYPE_CHECKING

from . import aufnahmen, erinnern, graph, store, whatsapp

if TYPE_CHECKING:
    from ..core import Core


def _number(value: int) -> str:
    return f"{value:,}".replace(",", ".")


def _whatsapp(core: "Core", user: dict, wish: str) -> str:
    """/gedaechtnis whatsapp: how far the chats are read; "an" and "aus" switch it."""
    if wish in ("an", "ein", "lesen", "aus"):
        try:
            whatsapp.set_on(core, user, wish != "aus")
        except store.NetzError as exc:
            return str(exc)
    state = whatsapp.status(core, user)
    if state is None:
        return "Es sind noch keine WhatsApp-Chats eingelesen."
    if not state["on"]:
        if wish == "aus":
            return "Ægis liest keine WhatsApp-Chats mehr für das Wissensnetz. Was schon gemerkt ist, bleibt."
        return (f"Ihre WhatsApp-Chats ({_number(state['messages'])} Nachrichten) sind noch nicht ins Wissensnetz gelesen.\n"
                "Zum Starten: /gedaechtnis whatsapp an")
    if state["left"]:
        return (f"Ægis liest Ihre WhatsApp-Chats: noch {_number(state['left'])} von {_number(state['messages'])} Nachrichten.\n"
                "Zum Anhalten: /gedaechtnis whatsapp aus")
    return f"Alle WhatsApp-Chats sind gelesen ({_number(state['messages'])} Nachrichten). Neue Nachrichten kommen von selbst dazu."


def _recordings(core: "Core", user: dict, wish: str) -> str:
    """/gedaechtnis aufnahmen: how many recordings are read; "an", "aus", and "alle" for the older ones."""
    if wish in ("an", "ein", "aus"):
        aufnahmen.set_on(core, user, wish != "aus")
    if wish in ("alle", "all"):
        try:
            aufnahmen.read_older(core, user)
        except store.NetzError as exc:
            return str(exc)
    state = aufnahmen.status(core, user)
    if state is None:
        return "Es sind noch keine Aufnahmen da."
    if not state["on"]:
        return "Ægis liest keine Aufnahmen für das Wissensnetz. Was schon gemerkt ist, bleibt.\nZum Einschalten: /gedaechtnis aufnahmen an"
    lines = [f"Ægis liest Ihre Aufnahmen ins Wissensnetz: noch {_number(state['left'])} von {_number(state['total'])}." if state["left"] else
             f"Im Wissensnetz gelesen: {_number(state['read'])} von {_number(state['total'])} Aufnahmen."]
    if not store.prefs(core, user["id"])["auto"]:
        lines.append("Bitte zuerst „Automatisch merken“ einschalten.")
    if not state["model"]:
        lines.append("Dafür ist kein Sprachmodell eingerichtet (Einstellungen → Aufnahmen).")
    if state["older"]:
        lines.append(f"Älter als 30 Tage und noch nicht gelesen: {_number(state['older'])}\nAuch diese lesen: /gedaechtnis aufnahmen alle")
    return "\n".join([*lines, "Zum Ausschalten: /gedaechtnis aufnahmen aus"])


async def answer(core: "Core", user: dict, argument: str) -> str:
    argument = argument.strip()
    if argument.lower() in ("an", "ein", "aus"):
        on = store.set_auto(core, user["id"], argument.lower() != "aus")["auto"]
        return "Ægis merkt sich ab jetzt wieder Personen, Orte und Themen aus Ihren Gesprächen." if on else \
            "Ægis merkt sich ab jetzt nichts mehr von selbst. Das bisherige Wissensnetz bleibt."
    if argument.lower().split(" ")[0] == "whatsapp":
        return _whatsapp(core, user, argument.lower().removeprefix("whatsapp").strip())
    if argument.lower().split(" ")[0] in ("aufnahmen", "recordings"):
        return _recordings(core, user, " ".join(argument.lower().split(" ")[1:]).strip())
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
        for kind, title in (("person", "Personen"), ("ort", "Orte"), ("thema", "Themen"), ("ereignis", "Ereignisse"), ("firma", "Firmen")):
            names = [n["name"] for n in known if n["kind"] == kind]
            if names:
                lines.append(f"• {title}: " + ", ".join(names[:12]) + (" …" if len(names) > 12 else ""))
        lines += ["", "Mehr zu einem Eintrag: /gedaechtnis und der Name."]
        if aufnahmen.status(core, user):
            lines.append("Was aus Tonaufnahmen gelesen ist: /gedaechtnis aufnahmen")
    return "\n".join(lines) if lines else "Ich habe mir noch nichts dauerhaft gemerkt."
