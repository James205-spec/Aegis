"""Chat tool for Christmas (aegis/weihnachten): advent calendar, gift ideas, greetings over Telegram."""
from __future__ import annotations

from datetime import datetime
from typing import TYPE_CHECKING

from ..rag.store import CLOUD_GUARD
from ..weihnachten import OCCASIONS, WeihnachtenError, geschenke, gruesse, kalender
from .control import _CONFIRM, _confirm
from .tools import _INT, _STR, Tool, _obj

if TYPE_CHECKING:
    from .tools import ToolContext

ACTIONS = ("kalender", "tuerchen", "geschenkideen", "geschenkliste", "geschenk_status", "gruss_entwurf", "gruss_senden", "gruesse")


def _idea(idea: dict) -> dict:
    return {"nummer": idea["id"][:6], "person": idea["person"], "idee": idea["title"], "warum": idea["why"],
            "preis_geschaetzt": geschenke.price_text(idea), "stand": geschenke.STATUS[idea["status"]]}


def _when(text: str) -> float | None:
    if not (text or "").strip():
        return None
    try:
        return datetime.fromisoformat(text.strip()).timestamp()
    except ValueError as exc:
        raise WeihnachtenError("Bitte den Zeitpunkt als Datum mit Uhrzeit angeben, zum Beispiel 2026-12-24T09:00.") from exc


async def weihnachten(ctx: "ToolContext", aktion: str = "kalender", nummer: int = 0, person: str = "", budget: int = 0, anlass: str = "",
                      hinweis: str = "", idee: str = "", stand: str = "", ton: str = "", text: str = "", wann: str = "", bestaetigung: bool = False) -> dict:
    core, user = ctx.core, ctx.user
    private = not CLOUD_GUARD.get()  # an answer over an API never sees what is marked "local AI only"
    link = f"{core.base_url()}/#/weihnachten"
    try:
        if aktion == "kalender":
            state = kalender.status(core, user)
            return {"jahr": state["year"], "heute": state["today"], "geoeffnet": state["opened"], "noch_zu_oeffnen": [d["nr"] for d in state["doors"] if d["ready"] and not d["opened"]], "link": link}
        if aktion == "tuerchen":
            nr = int(nummer or 0) or kalender.next_door(core, user)
            if not nr:
                return {"hinweis": "Alle Türchen, die schon aufgehen, sind offen.", "link": link}
            door = kalender.open_door(core, user, nr)
            return {"tuerchen": nr, "titel": door["title"], "tipp": door["text"], "ausprobieren": door["ask"] or (f"{core.base_url()}/{door['link']}" if door["link"] else ""), "link": link}
        if aktion == "geschenkideen":
            if idee.strip():
                geschenke.add(core, user, person, idee, anlass)
                return {"gespeichert": idee, "person": person, "link": f"{link}/geschenke"}
            result = await geschenke.suggest(core, user, person, budget=budget, occasion=anlass, hint=hinweis, private=private)
            fresh = [_idea(i) for i in result["ideas"] if i["id"] in result["added"]]
            return {"person": result["person"]["name"], "ideen": fresh, "link": f"{link}/geschenke",
                    "hinweis": "Preise sind grobe Schätzungen." + (" Einige Angaben sind nur für die lokale KI freigegeben und blieben außen vor." if result["left_out"] else "")}
        if aktion in ("geschenkliste", "geschenk_status"):
            rows = [i for i in geschenke.ideas(core, user, geschenke.person(core, user, person)["id"] if person else None) if private or not i["privat"]]
            if aktion == "geschenkliste":
                return {"ideen": [_idea(i) for i in rows[:40]], "link": f"{link}/geschenke"}
            want = idee.strip().lower()
            hits = [i for i in rows if want and (i["id"].startswith(want) or want in i["title"].lower())]
            if len(hits) != 1:
                return {"fehler": "Bitte die Geschenkidee genau nennen.", "auswahl": [_idea(i) for i in (hits or rows)[:10]]}
            geschenke.set_status(core, user, hits[0]["id"], stand.strip().lower())
            return {"idee": hits[0]["title"], "stand": geschenke.STATUS[stand.strip().lower()]}
        if aktion == "gruss_entwurf":
            made = await gruesse.draft(core, user, person, occasion=anlass, tone=ton, hint=hinweis, private=private)
            return {"fuer": made["name"], "entwurf": made["content"], "hinweis": "Entwurf wörtlich zeigen und fragen, ob er so raus soll. "
                    + ("Ægis kann ihn über Telegram zustellen (aktion=gruss_senden)." if made["recipient"] else
                       "Diese Person hat Telegram nicht mit Ægis verbunden: gruss_senden schickt den Text in den eigenen Telegram-Chat zum Weiterleiten.")}
        if aktion == "gruss_senden":
            to = gruesse.account(core, user, person)
            at = _when(wann)
            target, checked, _ = gruesse.check(core, user, to["id"] if to else user["id"], text, at)
            place = f"an {target['name']} über Telegram" if to else "in den eigenen Telegram-Chat zum Weiterleiten"
            time = f" am {datetime.fromtimestamp(at):%d.%m.%Y um %H:%M} Uhr" if at else ""
            wait = _confirm(ctx, "gruss_senden", {"an": target["id"], "text": checked, "at": at}, f"Diesen Gruß{time} {place} schicken?\n\n{checked}", bestaetigung)
            if wait is not None:
                return wait
            sent = await gruesse.send(core, user, target["id"], checked, name=person, at=at)
            return {"stand": sent["status"], "an": target["name"], "fehler": sent["error"]} if sent["error"] else {"stand": sent["status"], "an": target["name"]}
        if aktion == "gruesse":
            return {"gruesse": [{"fuer": g["name"], "stand": g["status"], "wann": f"{datetime.fromtimestamp(g['sent_at'] or g['send_at']):%d.%m.%Y %H:%M}", "text": g["content"][:200]}
                                for g in gruesse.listing(core, user)[:20]], "link": f"{link}/gruesse"}
        return {"fehler": "Unbekannte Aktion. Möglich: " + ", ".join(ACTIONS)}
    except WeihnachtenError as exc:
        return {"fehler": str(exc)}


WEIHNACHTEN_TOOLS = [
    Tool("weihnachten", "Weihnachten",
         "Adventskalender (kalender = Stand, tuerchen = Türchen öffnen, ohne nummer das nächste), Geschenkideen für Personen aus dem Wissensnetz "
         "(geschenkideen schlägt vor, mit idee wird eine eigene gespeichert; geschenkliste; geschenk_status mit idee und stand) und persönliche Grüße über "
         "Telegram, auch zu Neujahr oder Geburtstag (gruss_entwurf schreibt, gruss_senden verschickt den fertigen text nach Rückfrage, mit wann zu einem "
         "Zeitpunkt; gruesse = Liste).",
         _obj({"aktion": {"type": "string", "enum": list(ACTIONS), "default": "kalender"},
               "nummer": {**_INT, "description": "Türchen 1 bis 24"},
               "person": {**_STR, "description": "Name der Person"},
               "budget": {**_INT, "description": "Höchstens so viele Euro je Geschenk"},
               "anlass": {"type": "string", "enum": list(OCCASIONS)},
               "hinweis": {**_STR, "description": "Was zusätzlich zu beachten ist"},
               "idee": {**_STR, "description": "Eigene Geschenkidee oder die gemeinte Idee"},
               "stand": {"type": "string", "enum": list(geschenke.STATUS)},
               "ton": {"type": "string", "enum": list(gruesse.TONES)},
               "text": {**_STR, "description": "Fertiger Gruß, so wie der Nutzer ihn gesehen hat"},
               "wann": {**_STR, "description": "Zeitpunkt, z. B. 2026-12-24T09:00; leer = sofort"},
               "bestaetigung": _CONFIRM}, ["aktion"]),
         weihnachten, "Persönlich"),
]
