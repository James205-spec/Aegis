"""Telegram und KI-Team: Nachrichten (auch transkribierte Sprachnachrichten) an Ægis oder einen KI-Mitarbeiter.

Reihenfolge:
  1. Offene Rückfrage eines Mitarbeiters beantworten („Im Blick behalten?“ → Ja/Nein, Anlass einer Personenprüfung).
  2. Rechercheauftrag erkennen („Prüfe die Firma Y“, „Finde Person X, du hast vier Stunden“) → Auftrag an den
     angesprochenen bzw. den Recherche-Mitarbeiter; bei Personen fragt er nach Anlass und Anhaltspunkten (Ort, Firma,
     Websites). Bericht erst nach der Tiefenrecherche. Ausnahmen, die Ægis selbst sofort erledigt: „kurze Suche
     reicht“ ohne Namen und eine offene Recherche-Akte.
  3. Mitarbeiter mit Namen angesprochen („Vera, was hast du über X?“) → Gespräch mit ihm.
  4. Passt die Nachricht eindeutig zu einem Mitarbeiter (Stichwörter seiner Rolle, z. B. „Skript“ → Kai) → an ihn.
  5. Sonst: Ægis (wie bisher).

Mitarbeiter schreiben in Telegram immer mit ihrem Namen vorneweg und kaum Emojis; Ægis bleibt der normale Chatbot.
"""
from __future__ import annotations

import datetime as dt
import logging
import re
from typing import TYPE_CHECKING

from . import intent
from .service import KINDS, TeamError, team

if TYPE_CHECKING:
    from ..telegram import TelegramBot

log = logging.getLogger("aegis.team")

PURPOSE_HINTS = (("lieferant", "lieferantenpruefung"), ("sanktion", "sanktionspruefung"))


def _purpose(kind: str, note: str, agent: dict) -> str:
    low = (note or "").lower()
    for word, purpose in PURPOSE_HINTS:
        if word in low:
            return purpose
    return (agent["settings"].get("purposes") or {}).get(kind) or ""


def _clock(minutes: int) -> str:
    end = dt.datetime.now() + dt.timedelta(minutes=minutes)
    return end.strftime("%H:%M") if end.date() == dt.date.today() else end.strftime("%d.%m. %H:%M")


def _duration(minutes: int) -> str:
    if minutes % 60 == 0:
        hours = minutes // 60
        return "eine Stunde" if hours == 1 else f"{hours} Stunden"
    if minutes > 60:
        return f"{minutes // 60} Std. {minutes % 60} Min."
    return f"{minutes} Minuten"


async def _confirm(bot: "TelegramBot", chat_id: str, agent: dict, task: dict) -> None:
    svc = team(bot.core)
    ok, reason = await svc.ready(agent)
    what = {"person": "nach", "firma": "zur Firma", "domain": "zur Domain", "ip": "zur IP-Adresse"}.get(task["kind"], "zu")
    if task.get("quick"):
        text = (f"{agent['name']}: Verstanden – ich schaue mir {task['target']} kurz an (nur die Standardprüfung, "
                "ohne Tiefenrecherche)")
        text += "." if ok else ", sobald ich loslegen kann."
    elif not task["budget_minutes"]:  # Programmieren: ohne Zeitbudget, fertig, wenn es fertig ist
        text = (f"{agent['name']}: Verstanden – ich mache mich an „{task['target']}“ und melde mich, sobald es fertig "
                "ist. Mit /status siehst du, wie weit ich bin.")
    else:
        text = (f"{agent['name']}: Verstanden – ich recherchiere {what} {task['target']} und nehme mir dafür "
                f"{_duration(task['budget_minutes'])}")
        text += f" (bis etwa {_clock(task['budget_minutes'])} Uhr)." if ok else "."
        text += " Erst die Standardprüfung, dann die Tiefenrecherche – den Bericht bekommst du danach."
    hints = task.get("hints") or {}
    if hints:
        bits = [hints.get("ort") or (hints.get("location") or {}).get("label", ""), hints.get("firma", ""),
                ", ".join(hints.get("websites", [])[:3]), hints.get("geburtsjahr", ""), hints.get("weitere", "")]
        text += "\nAnhaltspunkte: " + "; ".join(b for b in bits if b) + "."
    if not ok:
        text += f"\nNoch nicht gestartet: {reason}"
    text += "\nDie Akte schicke ich dir hier als PDF; in Ægis liegt sie unter Akten."
    await bot.send_text(chat_id, text, False)


def _hints_question(agent: dict, target: str) -> str:
    return (f"{agent['name']}: Liegen dir Anhaltspunkte zu {target} vor? Zum Beispiel ungefährer Ort, Firma, "
            "Geburtsjahr oder Websites, auf denen die Person öffentlich zu finden ist (Firmenseite, Verein, Presse). "
            "Schreib einfach alles in eine Nachricht – oder „weiter“, dann lege ich ohne los.")


async def _start_mission(bot: "TelegramBot", chat_id: str, user: dict, agent: dict, mission: intent.Mission,
                         asked_hints: bool = False) -> bool:
    svc = team(bot.core)
    note = mission.note
    payload = {"agent_id": agent["id"], "kind": mission.kind, "target": mission.target, "minutes": mission.minutes,
               "watch": mission.watch, "quick": mission.quick, "hints": mission.hints or {}, "note": note}
    if mission.kind == "person" and len(note) < 10:
        svc.set_pending(user["id"], "anlass", payload)
        await bot.send_text(chat_id, f"{agent['name']}: Mache ich gern. Kurz noch: Was ist der geschäftliche Anlass "
                                     f"für die Prüfung von {mission.target}? (z. B. „Pachtvertrag Hofstelle, Termin am "
                                     "28.11.“) Der Anlass wird protokolliert – mit deiner Antwort bestätigst du das "
                                     "berechtigte Interesse.", False)
        return True
    if mission.kind == "person" and not mission.hints and not asked_hints:
        svc.set_pending(user["id"], "hinweise", payload)
        await bot.send_text(chat_id, _hints_question(agent, mission.target), False)
        return True
    try:
        task = svc.create_task(user, agent["id"], mission.kind, mission.target, mission.minutes, note,
                               channel="telegram", purpose=_purpose(mission.kind, note, agent),
                               hints=mission.hints, quick=mission.quick)
    except TeamError as exc:
        await bot.send_text(chat_id, f"{agent['name']}: Das kann ich so nicht starten – {exc}", False)
        return True
    if mission.watch:
        svc.update_state(task["id"], watch_requested=True)
    await _confirm(bot, chat_id, agent, task)
    return True


async def _answer_pending(bot: "TelegramBot", chat_id: str, user: dict, text: str) -> bool:
    svc = team(bot.core)
    pending = svc.pending(user["id"])
    if not pending:
        return False
    payload = pending["payload"]
    if pending["kind"] == "watch":
        if intent.yes(text):
            svc.clear_pending(user["id"])
            try:
                watch = svc.create_watch(user, task_id=payload["task_id"], channel="telegram")
            except TeamError as exc:
                await bot.send_text(chat_id, f"Das hat nicht geklappt: {exc}", False)
                return True
            when = dt.datetime.fromtimestamp(watch["next_run"]).strftime("%d.%m.") if watch["next_run"] else "bald"
            await bot.send_text(chat_id, f"{watch['agent_name']}: Gut, ich behalte {watch['target']} im Blick. "
                                         f"Nächste Runde ab {when}, sobald der Rechner an ist – jedes Mal mit einem "
                                         "neuen Ansatz. Ich melde mich, wenn ich etwas Neues finde.\n"
                                         "Beenden: „Hör auf, X zu beobachten“ oder in Ægis unter AI Team.", False)
            return True
        if intent.no(text):
            svc.clear_pending(user["id"])
            await bot.send_text(chat_id, "Alles klar, ich lasse es dabei. Die Akte bleibt in Ægis.", False)
            return True
        svc.clear_pending(user["id"])  # etwas anderes gefragt: Rückfrage verfällt
        return False
    if pending["kind"] in ("anlass", "hinweise"):
        if pending["kind"] == "anlass" and intent.no(text) and len(text) < 30:
            svc.clear_pending(user["id"])
            await bot.send_text(chat_id, "Gut, dann starte ich die Personenprüfung nicht.", False)
            return True
        if intent.parse_mission(text) or text.startswith("/"):
            svc.clear_pending(user["id"])
            return False
        if pending["kind"] == "anlass" and len(text.strip()) < 10:
            await bot.send_text(chat_id, "Bitte den Anlass in ein, zwei Sätzen (mindestens zehn Zeichen).", False)
            return True
        svc.clear_pending(user["id"])
        try:
            agent = svc.agent(payload["agent_id"])
        except TeamError:
            return False
        note = payload.get("note") or ""
        hints = dict(payload.get("hints") or {})
        if pending["kind"] == "anlass":
            note = text.strip()[:400]
        else:
            hints.update(intent.parse_hints(text))
        mission = intent.Mission(payload["kind"], payload["target"], payload.get("minutes"), note,
                                 bool(payload.get("watch")), bool(payload.get("quick")), hints or None)
        return await _start_mission(bot, chat_id, user, agent, mission, asked_hints=pending["kind"] == "hinweise")
    return False


_STOP_WATCH = re.compile(r"\b(?:hör|hoer)\s+auf,?\s+(.+?)\s+zu\s+beobachten\b|\b(?:nicht\s+mehr\s+im\s+blick|"
                         r"beobachtung\s+beenden)\b(?:\s*:?\s*(.+))?", re.IGNORECASE)


async def _stop_watch(bot: "TelegramBot", chat_id: str, user: dict, text: str) -> bool:
    match = _STOP_WATCH.search(text)
    if not match:
        return False
    target = (match.group(1) or match.group(2) or "").strip(" .!?„“\"")
    svc = team(bot.core)
    watches = [w for w in svc.list_watches(user) if w["enabled"]]
    hits = [w for w in watches if target and target.lower() in w["target"].lower()] if target else watches[:1] \
        if len(watches) == 1 else []
    if len(hits) != 1:
        names = ", ".join(w["target"] for w in watches) or "nichts"
        await bot.send_text(chat_id, f"Welche Beobachtung soll ich beenden? Im Blick sind gerade: {names}.", False)
        return True
    svc.update_watch(user, hits[0]["id"], enabled=False)
    await bot.send_text(chat_id, f"{hits[0]['agent_name']}: Ich beobachte {hits[0]['target']} nicht mehr.", False)
    return True


async def route(bot: "TelegramBot", chat_id: str, user: dict, text: str, spoken: bool = False) -> bool:
    """True, wenn die Nachricht erledigt ist (Rückfrage, Auftrag oder Gespräch mit einem Mitarbeiter)."""
    core = bot.core
    if not core.get_bool("team_routing") or not text:
        return False
    svc = team(core)
    svc.seed()
    if await _answer_pending(bot, chat_id, user, text):
        return True
    agents = svc.list_agents(enabled_only=True)
    if not agents:
        return False
    if await _stop_watch(bot, chat_id, user, text):
        return True
    addressed = intent.addressed(text, [a["name"] for a in agents])
    agent = next((a for a in agents if addressed and a["name"].lower() == addressed[0].lower()), None)
    body = addressed[1] if addressed else text
    mission = intent.parse_mission(body)
    # Ægis prüft, wer den Auftrag übernehmen kann: Rechercheaufträge gehen an den Recherche-Mitarbeiter (Bericht erst
    # nach der Tiefenrecherche). „Kurze Suche reicht“ ohne Namen erledigt Ægis selbst sofort; ebenso, solange eine
    # Recherche-Akte offen ist (dort landet die Prüfung direkt in der Akte).
    if mission:
        from ..osint import service as osint

        worker = agent if agent and agent["settings"].get("missions") else svc.research_agent()
        handled_by_aegis = agent is None and (mission.quick or _dossier_open(core, user))
        if worker and not handled_by_aegis and osint.allowed(core, user):
            return await _start_mission(bot, chat_id, user, worker, mission)
    if agent is None:
        match = svc.match_agent(text)
        agent = match["agent"] if match and not match.get("mission") else None
        body = text
    if agent is None:
        return False
    conv_id = svc.conversation(user, agent, channel="telegram")
    await bot.answer_as(chat_id, user, body or text, conv_id, agent, spoken=spoken)
    return True


def _dossier_open(core, user: dict) -> bool:
    row = core.db.one("SELECT dossier_id FROM conversations WHERE user_id = ? AND channel = 'telegram' AND "
                      "agent_id = '' ORDER BY updated_at DESC LIMIT 1", (user["id"],))
    return bool(row and row["dossier_id"])


def team_overview(core, user: dict) -> str:
    """/team: wer im Team ist, was gerade läuft, was im Blick ist."""
    svc = team(core)
    agents = svc.list_agents()
    if not agents:
        return "Noch keine KI-Mitarbeiter. In Ægis unter AI Team anlegen."
    lines = ["Ægis: Dein KI-Team"]
    for agent in agents:
        current = agent.get("current")
        status = ("pausiert" if not agent["enabled"] else
                  f"arbeitet an {current['kind_label']} {current['target']} ({current['phase_label'] or current['status_label']}, "
                  f"{current['progress']} %)"
                  if current else "bereit")
        lines.append(f"• {agent['name']}" + (f" – {agent['role']}" if agent["role"] else "") + f" · {status}")
    watches = [w for w in svc.list_watches(user) if w["enabled"]]
    if watches:
        lines += ["", "Im Blick:"] + [f"• {w['target']} ({w['kind_label']}, {w['agent_name']}) – nächste Runde "
                                         + (dt.datetime.fromtimestamp(w["next_run"]).strftime("%d.%m.")
                                            if w["next_run"] else "bald") for w in watches[:10]]
    akten = svc.list_akten(user, limit=5)
    if akten:
        lines += ["", "Neueste Akten:"] + [f"• {a['title']} – {a['agent']['name'] if a['agent'] else 'Ægis'}, "
                                              f"{dt.datetime.fromtimestamp(a['created_at']).strftime('%d.%m. %H:%M')}"
                                              for a in akten]
    lines += ["", "Auftrag geben: „Vera, finde Person Max Muster wegen Pachtvertrag, du hast vier Stunden“ oder „Kai, "
                  "bau mir ein Skript, das …“ – gern auch als Sprachnachricht. Alles, was gerade läuft: /status"]
    return "\n".join(lines)


__all__ = ["route", "team_overview", "KINDS"]
