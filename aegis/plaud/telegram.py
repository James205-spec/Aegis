"""Telegram: "/aufnahmen" lists the latest recordings, a number opens one; fetching, searching and tasks as words."""
from __future__ import annotations

import datetime as dt
from typing import TYPE_CHECKING

from . import PlaudError, abruf, arten, auswerten, store, themen

if TYPE_CHECKING:
    from ..core import Core


def when(rec: dict) -> str:
    return dt.datetime.fromtimestamp(rec["started_at"]).strftime("%d.%m. %H:%M") if rec["started_at"] else ""


def _line(number: int, rec: dict) -> str:
    title, date, kind = rec["title"] or "Aufnahme", when(rec) or "–", rec["kind"]
    if kind == arten.TODO:
        return f"{number}. {title} (To-dos, {date})"
    if kind == arten.CALL:
        return f"{number}. {title} (Telefonat, {date})"
    if kind == arten.MEETING:
        return f"{number}. {title} (Besprechung, {date})"
    if kind == arten.NOTE:
        return f"{number}. {title} (Notiz, {date})"
    return f"{number}. {title} ({date})"


HEADINGS = {"absprachen": "Vereinbart:", "offen": "Offen geblieben:", "themen": "Themen:", "beschluesse": "Beschlüsse:", "gedanken": "Kernpunkte:"}


def _report(rec: dict) -> list[str]:
    """Call note, minutes or note without Markdown, or Plaud's summary."""
    report, kind = rec["report"], rec["kind"]
    lines = [report["worum"]] if report.get("worum") else []
    if report.get("mit"):
        names = ", ".join(report["mit"])
        lines.append(f"Dabei: {names}")
    for part in report.get("teile") or []:
        lines += ["", HEADINGS.get(part["art"], ""), *(f"• {p['t']}" for p in part["punkte"])]
    return lines or ([] if kind == arten.TODO and rec["tasks"] else [rec["summary"][:2500] or store.plain(rec["segments"])[:2500] or "Noch keine Mitschrift."])


def _tasks(items: list[dict]) -> list[str]:
    lines = []
    for item in items:
        task = f"{item['title']} ({item['person']})" if item["person"] else item["title"]
        date = f"{dt.date.fromisoformat(item['due_date']):%d.%m.%Y}" if item["due_date"] else ""
        lines.append(f"• {task}, bis {date}" if date else f"• {task}")
    return lines


def _topics(core: "Core", user: dict, link: str) -> str:
    topics = themen.listing(core, user)
    if not topics:
        return "Noch keine Themen. Ægis legt eins an, sobald mehrere Aufnahmen vom selben handeln."
    lines = [f"{number}. {topic['name']} ({topic['recordings']} Aufnahmen)" if topic["recordings"] != 1 else f"{number}. {topic['name']} (1 Aufnahme)"
             for number, topic in enumerate(topics[:20], 1)]
    return "\n".join(["Deine Themen:", *lines, "", "Lesen: /aufnahmen thema 1", "", link])


def _topic(core: "Core", user: dict, wanted: str, link: str) -> str:
    topic = themen.detail(core, user, themen.parse(core, user, wanted))
    lines = [topic["name"], "", topic["stand"] or topic["about"] or "Die Gedanken in diesem Thema sind noch nicht geordnet."]
    for branch in topic["aeste"]:
        lines += ["", f"{branch['titel']}:", *(f"• {p['t']}" for p in branch["punkte"])]
    if topic["offen"]:
        lines += ["", "Offene Fragen:", *(f"• {p['t']}" for p in topic["offen"])]
    if steps := [s for s in topic["schritte"] if s["status"] == "offen"]:
        lines += ["", "Nächste Schritte:", *(f"• {s['t']}" for s in steps)]
    if tasks := [t for t in topic["tasks"] if t["status"] == "offen"]:
        lines += ["", "Aufgaben:", *_tasks(tasks)]
    return "\n".join([*lines, "", f"{link}/thema/{topic['id']}"])


async def _correct(core: "Core", user: dict, number: int, text: str) -> str:
    """"/aufnahmen 2 telefonat": the second recording is a phone call."""
    kind = arten.parse(text)
    if not kind:
        return "Möglich sind: To-dos, Telefonat, Besprechung, Notiz."
    rec_id = next((r for r, n in store.ranks(core, user).items() if n == number), "")
    if not rec_id:
        return "Diese Aufnahme gibt es nicht."
    rec = store.set_kind(core, user, rec_id, kind)
    if rec["segments"] != "[]" and core.get_bool("plaud_ai_enabled") and auswerten.target(core):
        await auswerten.run(core, user, rec_id)
    return "Geändert.\n\n" + await answer(core, user, str(number))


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
        if word in ("themen", "topics") or (word in ("thema", "topic") and not rest):
            return _topics(core, user, link)
        if word in ("thema", "topic"):
            return _topic(core, user, rest, link)
        if word.isdigit() and rest:
            return await _correct(core, user, int(word[:6]), rest)
        if word.isdigit():
            rows = store.listing(core, user, "", 1, max(0, int(word[:6]) - 1))["items"]
            if not rows:
                return "Diese Aufnahme gibt es nicht."
            rec = store.detail(core, user, rows[0]["id"])
            lines = [_line(int(word[:6]), rec), "", *_report(rec)]
            if board := [t for t in rec["tasks"] if t["todo_id"]]:
                lines += ["", "Im Aufgaben-Board:", *_tasks(board)]
            if open_tasks := [t for t in rec["tasks"] if t["status"] == "offen"]:
                lines += ["", "Aufgaben:", *_tasks(open_tasks)]
            return "\n".join([*lines, "", f"{link}/{rec['id']}"])
        query = rest if word in ("suche", "suchen", "search") else argument.strip()
        kind = arten.parse(argument)
        rows, rank = store.listing(core, user, "" if kind else query, 8, kind=kind)["items"], store.ranks(core, user)
        if not rows:
            return "Nichts gefunden." if query else abruf.status_text(core, user)
        return "\n".join([f"Treffer für „{query}“:" if query else "Neueste Aufnahmen:", *(_line(rank[r["id"]], r) for r in rows), "",
                          *([] if query else ["Lesen: /aufnahmen 1", "Suchen: /aufnahmen suche Begriff",
                                               "Filtern: /aufnahmen todos, telefonate, besprechungen, notizen", "Art ändern: /aufnahmen 1 telefonat",
                                               "Mehr: /aufnahmen themen, /aufnahmen aufgaben, /aufnahmen abrufen", ""]), link])
    except PlaudError as exc:
        return str(exc)
