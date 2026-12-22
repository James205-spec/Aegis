"""Desktop-Zugriff im Chat und über Telegram: Ægis bittet darum, den Mac oder PC zu bedienen.

Das Werkzeug stellt nur die Anfrage. Ausgeführt wird erst, wenn der Nutzer auf „Erlauben“ tippt – im Chat auf der
Karte unter der Antwort oder in Telegram. Ein „Ja“ im Text genügt nicht, und erlauben kann das Modell nie selbst."""
from __future__ import annotations

import asyncio

from ..zugriff import ablauf, aktionen, messung, service
from ..zugriff.aktionen import RECHTE, ZugriffError
from .control import _act, _norm
from .tools import _STR, Tool, ToolContext, _obj


def _who(ctx: ToolContext) -> str:
    row = ctx.core.db.one("SELECT a.name FROM conversations c JOIN team_agents a ON a.id = c.agent_id WHERE c.id = ?",
                          (ctx.conversation_id,)) if ctx.conversation_id else None
    return row["name"] if row else "Ægis"


def _device(d: dict) -> dict:
    return {"name": d["name"], "system": d["system_label"], "freigegeben": d["aktiv"], "erreichbar": d["online"],
            "darf": [RECHTE[r] for r in d["rechte"]] if d["aktiv"] else [], "ist_dieser_rechner": d["hier"]}


async def desktop_zugriff(ctx: ToolContext, action: str = "anfragen", geraet: str = "", schritte: list | None = None,
                          anlass: str = "", zugriff_id: str = "", aktion: str = "", programm: str = "", ziel: str = "",
                          text: str = "", **_: object) -> dict:
    act = _norm(action)
    try:
        if act in ("geraete", "rechner", "liste", "anzeigen"):
            found = await asyncio.to_thread(service.devices, ctx.core, ctx.user)
            tempo = messung.kurz(messung.zeiten(ctx.core, ctx.user))
            running = [{"rechner": s["geraet"], "ansehen": f"#/live/{s['id']}"}
                       for s in service.sitzungen(ctx.core, ctx.user)]
            return {"rechner": [_device(d) for d in found], **({"live_sitzungen": running} if running else {}), **({"dauer_je_schritt": tempo} if tempo else {}),
                    "hinweis": "Freigeben lässt sich ein Rechner nur dort: Ægis-App auf dem Mac oder PC → Einstellungen "
                               "→ Desktop-Zugriff." if not found else "Für einen Zugriff action=anfragen mit Schritten."}
        if act in ("status", "ergebnis"):
            if zugriff_id:
                data = service.get(ctx.core, ctx.user, zugriff_id)
            else:
                recent = service.history(ctx.core, ctx.user, 1)
                if not recent:
                    return {"fehler": "Es gab noch keinen Desktop-Zugriff."}
                data = recent[0]
            return {"zugriff_id": data["id"], "rechner": data["geraet"]["name"], "stand": data["status_text"],
                    "schritte": ergebnis(data) or [s["text"] for s in data["schritte"]],
                    "dauer": messung.dauer_text(sum(s.get("ms") or 0 for s in data["ergebnis"])),
                    "fehler": data["fehler"], "bilder": len(data["dateien"])}
        if act not in ("anfragen", "zugreifen", "ausfuehren", "bitte", ""):
            return {"fehler": "Unbekannte Aktion. Möglich: anfragen, geraete, status."}
        steps = schritte
        if not steps and aktion:  # ein einzelner Schritt direkt als Argument
            steps = [{"aktion": aktion, "programm": programm, "ziel": ziel, "text": text}]
        data = await asyncio.to_thread(service.create, ctx.core, ctx.user, geraet, steps, anlass,
                                       ctx.conversation_id, ctx.channel, _who(ctx))
    except ZugriffError as exc:
        return {"fehler": str(exc)}
    return await _angefragt(ctx, data)


async def _angefragt(ctx: ToolContext, data: dict) -> dict:
    """The request exists: show its card, and wait for the result where no card is needed."""
    if data["id"] not in [z["id"] for z in ctx.zugriffe]:
        ctx.zugriffe.append({"id": data["id"]})
    if data["status"] == "erlaubt":  # Live-Sitzung oder Überschreibung: gleich auf das Ergebnis warten
        return await sofort(ctx, data)
    where = wo_erlauben(ctx.channel in ("telegram", "auftrag"),
                        ctx.core.get_bool("zugriff_telegram") and bool(ctx.user.get("telegram_chat_id")))
    return wartet(data["id"], data["geraet"]["name"], data["geraet"].get("online", False),
                  [s["text"] for s in data["schritte"]], where)


async def desktop_ablauf(ctx: ToolContext, action: str = "liste", name: str = "", neuer_name: str = "",
                         ersetzen: bool = False, **_: object) -> dict:
    """Recorded workflows (nightly list D16). Starting one is a request like any other: the owner presses „Erlauben“."""
    act = _norm(action)
    core, user = ctx.core, ctx.user
    try:
        if act in ("liste", "anzeigen", ""):
            return {"ablaeufe": [{"name": a["name"], "rechner": a["geraet"], "schritte": a["schritte"]}
                                 for a in ablauf.liste(core, user)]}
        if act in ("speichern", "aufnehmen", "merken"):
            saved = await asyncio.to_thread(ablauf.speichern, core, user, name, "", ctx.conversation_id, None, ersetzen)
            return {"gespeichert": saved["name"], "rechner": saved["geraet"], "schritte": saved["schritte"],
                    "hinweis": "Nenn kurz die Schritte. Wiederholen: „Starte den Ablauf …“."}
        if act not in ("starten", "wiederholen", "ausfuehren", "umbenennen", "loeschen"):
            return {"fehler": "Unbekannte Aktion. Möglich: liste, speichern, starten, umbenennen, loeschen."}
        row = ablauf.finden(core, user, name)
        if act == "umbenennen":
            return {"umbenannt": ablauf.umbenennen(core, user, row["id"], neuer_name)["name"], "vorher": row["name"]}
        if act == "loeschen":
            ablauf.loeschen(core, user, row["id"])
            return {"geloescht": row["name"]}
        data = await asyncio.to_thread(ablauf.starten, core, user, row["id"], ctx.conversation_id, ctx.channel, _who(ctx))
    except ZugriffError as exc:
        return {"fehler": str(exc)}
    return await _angefragt(ctx, data)


WARTEN = 25.0  # so lange wartet das Werkzeug auf das Ergebnis eines schon erlaubten Zugriffs


def ergebnis(data: dict) -> list[dict]:
    return [{"schritt": s["text"], "ok": s["ok"], "ergebnis": str(s.get("ergebnis") or "")[:6100 if s.get("zeichen") else 1500]}
            for s in data["ergebnis"]]


async def sofort(ctx: ToolContext, data: dict) -> dict:
    """Schon erlaubt (Live-Sitzung oder Sicherheits-Überschreibung): Ergebnis abwarten und direkt zurückgeben, damit
    das Modell im selben Zug den nächsten Schritt planen kann."""
    sitzung = data.get("sitzung") or {}
    durch = ("die Live-Sitzung" if data["decided_via"].startswith(service.VIA_SITZUNG)
             else "die Sicherheits-Überschreibung des Admins")
    # Nur warten, wenn der Rechner erreichbar ist – sonst gleich ehrlich sagen, dass es später läuft
    done = await service.warte_auf_ergebnis(ctx.core, ctx.user, data["id"],
                                            WARTEN if data["geraet"].get("online") else 0.0)
    base = {"erlaubt": True, "durch": durch, "zugriff_id": done["id"], "rechner": done["geraet"]["name"]}
    if sitzung.get("aktiv"):
        base["sitzung_bis"] = sitzung["ends_at"]
    if done["status"] in ("erledigt", "fehler"):
        return base | {
            "fertig": True, "schritte": ergebnis(done), "fehler": done["fehler"], "bilder": len(done["dateien"]),
            "hinweis": "Das Ergebnis steht hier und als Nachricht im Gespräch. " +
                       ("Weitere Schritte in diesem Chat laufen ohne neue Karte, solange die Live-Sitzung läuft – "
                        "plane direkt den nächsten Schritt. " if sitzung.get("aktiv") else "") +
                       ("Ein Schritt ist fehlgeschlagen: erkläre kurz, was nicht ging." if done["fehler"] else "")}
    return base | {"fertig": False, "stand": done["status_text"],
                   "schritte": [s["text"] for s in done["schritte"]],
                   "hinweis": f"Der Zugriff ist ohne Karte erlaubt (durch {durch}), aber „{done['geraet']['name']}“ "
                              "hat noch nicht geantwortet"
                              + ("" if done["geraet"].get("online") else " (gerade nicht erreichbar)") +
                              ". Das Ergebnis erscheint von selbst im Gespräch; Details liefert action=status."}


def wo_erlauben(telegram: bool, auch_telegram: bool = False) -> str:
    return ("in Telegram (Knöpfe unter meiner Nachricht)" if telegram
            else "auf der Karte unter dieser Antwort" + (" oder in Telegram" if auch_telegram else ""))


def wartet(zugriff_id: str, rechner: str, erreichbar: bool, schritte: list[str], where: str) -> dict:
    """Ergebnis einer Anfrage – auch der Feintuning-Datensatz „Mac und Windows“ baut seine Abläufe damit."""
    return {
        "wartet_auf_erlaubnis": True, "zugriff_id": zugriff_id, "rechner": rechner, "rechner_erreichbar": erreichbar,
        "schritte": schritte,
        "hinweis": f"Noch ist NICHTS passiert. Sag dem Nutzer in einem Satz, was du vorhast, und dass er {where} auf "
                   "„Erlauben“ tippen muss. Ein „Ja“ im Chat reicht nicht, und du kannst nicht selbst erlauben – stell "
                   "die Anfrage deshalb nicht noch einmal. Das Ergebnis erscheint danach von selbst im Gespräch; "
                   "Details liefert action=status.",
    }


_STEP = {
    "type": "object",
    "properties": {
        "aktion": _STR,  # all names are in the description – a list here as well would cost 80 tokens in every chat
        "programm": _STR, "ziel": _STR, "text": _STR,
        "tasten": {"type": "string", "description": "z. B. „Cmd+S“"},
        "element": _STR, "nummer": {"type": "integer"}, "bereich": {"type": "string", "enum": ["fenster", "alle"]},
        "x": {"type": "integer"}, "y": {"type": "integer"}, "doppelt": {"type": "boolean"},
        "nach": _STR, "menge": {"type": "integer"}, "sekunden": {"type": "integer"},
    },
    "required": ["aktion"],
}

ZUGRIFF_TOOLS: list[Tool] = [
    Tool("desktop_zugriff", "Desktop-Zugriff (nur mit Erlaubnis)",
         "Den Mac oder Windows-PC des Nutzers bedienen. JEDER Zugriff braucht vorher die "
         "Erlaubnis des Nutzers per Knopf – dieses Werkzeug stellt nur die Anfrage. Alle Schritte (max. 12) in EINE "
         "Anfrage: [{aktion: oeffnen, programm: Rechner}, {aktion: tippen, text: 12*7=}, {aktion: klicken, "
         "element: Speichern}]. Danach meldet der Rechner, was sich geändert hat. Schritte: bildschirm (bereich=fenster: "
         "vorderes; nummer = Monitor) | fenster (offene) | programme (installierte) | elemente (Knöpfe, Felder, Menüs vorne mit "
         "Mitte x/y) | oeffnen, vordergrund, beenden (programm) | datei (ziel = Pfad im Benutzerordner oder "
         "https-Adresse) | browser (ziel = https-Adresse: Webseite schnell bedienen, die nächsten Schritte gelten ihr) | "
         "seite (liest ihren Text) | tippen, einfuegen (text; einfuegen für lange) | kopieren (liest Markiertes) | tasten | klicken, "
         "zeigen (element = Name, bei mehreren Treffern nummer; sonst x, y aus der Liste) | auswaehlen (element = "
         "Aufklappmenü, text = Eintrag) | scrollen (menge, minus = hoch) | ziehen (element, nach) | zusehen (wartet, bis sich nichts mehr ändert) | warten (sekunden). "
         "Terminal, PowerShell und Ähnliches sind gesperrt. In einer Live-Sitzung "
         "kommt das Ergebnis sofort. action=geraete: freigegebene Rechner, action=status: letztes Ergebnis.",
         _obj({"action": _act("anfragen", "geraete", "status", default="anfragen"),
               "geraet": {"type": "string", "description": "„mac“, „pc“ oder Name; leer = einziger"},
               "schritte": {"type": "array", "items": _STEP},
               "anlass": {"type": "string", "description": "Warum, ein kurzer Satz"},
               "zugriff_id": _STR}),
         desktop_zugriff, category="Desktop"),
    Tool("desktop_ablauf", "Gespeicherte Desktop-Abläufe",
         "Abläufe am Mac oder PC: speichern merkt sich, was in diesem Chat gerade am Rechner ausgeführt wurde, unter einem "
         "Namen („Speichere das als Ablauf …“); starten wiederholt es Schritt für Schritt ohne neue Planung – der Nutzer "
         "erlaubt es wieder per Knopf. liste, umbenennen (neuer_name), loeschen.",
         _obj({"action": _act("liste", "speichern", "starten", "umbenennen", "loeschen", default="liste"),
               "name": _STR, "neuer_name": _STR,
               "ersetzen": {"type": "boolean", "description": "gleichnamigen Ablauf überschreiben, nur auf Wunsch"}}),
         desktop_ablauf, category="Desktop"),
]
