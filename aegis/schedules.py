"""Geplante Aufträge: Ægis erledigt wiederkehrende oder terminierte Aufgaben selbstständig.

Ein Auftrag ist eine gespeicherte Anweisung („Fasse jeden Montag um 8 Uhr meine offenen
Aufgaben zusammen“). Zum Zeitpunkt läuft derselbe Agent wie im Chat – mit den Rechten des
Kontos, das den Auftrag angelegt hat. Das Ergebnis landet in einer eigenen Unterhaltung, als
Benachrichtigung in der Oberfläche und, falls verknüpft, in Telegram.
"""
from __future__ import annotations

import asyncio
import calendar
import datetime as dt
import logging
import re

from .core import Core
from .db import now

log = logging.getLogger("aegis.schedules")

RHYTHMS = {"einmalig": "Einmalig", "taeglich": "Täglich", "werktags": "Werktags", "woechentlich": "Wöchentlich",
           "monatlich": "Monatlich"}
_ALIASES = {"once": "einmalig", "einmal": "einmalig", "daily": "taeglich", "täglich": "taeglich",
            "weekdays": "werktags", "weekly": "woechentlich", "wöchentlich": "woechentlich", "monthly": "monatlich"}
WEEKDAYS = ["Montag", "Dienstag", "Mittwoch", "Donnerstag", "Freitag", "Samstag", "Sonntag"]
MAX_PER_USER = 25
_running: set[asyncio.Task] = set()


class ScheduleError(Exception):
    pass


def parse_weekday(value) -> int | None:
    if value is None or value == "":
        return None
    if isinstance(value, int) or str(value).strip().isdigit():
        number = int(value)
        if 0 <= number <= 6:
            return number
        raise ScheduleError("Wochentag bitte als Namen angeben, z. B. Montag.")
    text = str(value).strip().lower()
    english = ["monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"]
    for index, name in enumerate(WEEKDAYS):
        if text.startswith(name.lower()[:2]) or text == english[index] or text == english[index][:3]:
            return index
    raise ScheduleError(f"Wochentag „{value}“ nicht erkannt.")


def _parse_time(value: str) -> tuple[int, int]:
    match = re.fullmatch(r"\s*(\d{1,2})(?:[:.](\d{2}))?\s*(?:uhr)?\s*", str(value or ""), re.IGNORECASE)
    if not match or int(match.group(1)) > 23 or int(match.group(2) or 0) > 59:
        raise ScheduleError("Uhrzeit bitte als HH:MM angeben, z. B. 08:00.")
    return int(match.group(1)), int(match.group(2) or 0)


def _parse_date(value: str) -> dt.date:
    for fmt in ("%Y-%m-%d", "%d.%m.%Y"):
        try:
            return dt.datetime.strptime(str(value).strip()[:10], fmt).date()
        except ValueError:
            continue
    raise ScheduleError("Datum bitte als JJJJ-MM-TT angeben.")


def next_run(rhythm: str, time: str, weekday: int | None, day: int | None, run_date: str | None,
             after: dt.datetime) -> dt.datetime | None:
    """Der nächste Ausführungszeitpunkt nach ``after`` (Ortszeit des Servers) oder ``None``."""
    hour, minute = _parse_time(time)
    if rhythm == "einmalig":
        when = dt.datetime.combine(_parse_date(run_date or ""), dt.time(hour, minute))
        return when if when > after else None
    candidate = after.replace(hour=hour, minute=minute, second=0, microsecond=0)
    for offset in range(0, 400):
        current = candidate + dt.timedelta(days=offset)
        if current <= after:
            continue
        if rhythm == "taeglich":
            return current
        if rhythm == "werktags" and current.weekday() < 5:
            return current
        if rhythm == "woechentlich" and current.weekday() == (weekday or 0):
            return current
        if rhythm == "monatlich":
            last = calendar.monthrange(current.year, current.month)[1]
            if current.day == min(day or 1, last):
                return current
    return None


def describe(schedule: dict) -> str:
    time = schedule["time"]
    rhythm = schedule["rhythm"]
    if rhythm == "einmalig":
        date = schedule.get("run_date") or ""
        try:
            date = _parse_date(date).strftime("%d.%m.%Y")
        except ScheduleError:
            pass
        return f"Einmalig am {date} um {time} Uhr"
    if rhythm == "taeglich":
        return f"Täglich um {time} Uhr"
    if rhythm == "werktags":
        return f"Montag bis Freitag um {time} Uhr"
    if rhythm == "woechentlich":
        return f"Jeden {WEEKDAYS[schedule.get('weekday') or 0]} um {time} Uhr"
    return f"Monatlich am {schedule.get('day') or 1}. um {time} Uhr"


def public(schedule: dict) -> dict:
    return {
        "id": schedule["id"], "title": schedule["title"], "prompt": schedule["prompt"], "rhythm": schedule["rhythm"],
        "time": schedule["time"], "weekday": schedule["weekday"], "day": schedule["day"],
        "run_date": schedule["run_date"], "enabled": bool(schedule["enabled"]), "next_run": schedule["next_run"],
        "last_run": schedule["last_run"], "last_status": schedule["last_status"],
        "conversation_id": schedule["conversation_id"], "description": describe(schedule),
    }


def list_for(core: Core, user: dict) -> list[dict]:
    rows = core.db.q("SELECT * FROM schedules WHERE user_id = ? ORDER BY enabled DESC, next_run IS NULL, next_run",
                     (user["id"],))
    return [public(row) for row in rows]


def create(core: Core, user: dict, title: str, prompt: str, rhythm: str, time: str = "08:00",
           weekday=None, day: int | None = None, date: str | None = None) -> dict:
    title, prompt = (title or "").strip()[:120], (prompt or "").strip()
    rhythm = _ALIASES.get((rhythm or "").strip().lower(), (rhythm or "").strip().lower())
    if not prompt:
        raise ScheduleError("Es fehlt die Anweisung, was Ægis erledigen soll.")
    if len(prompt) > 4000:
        raise ScheduleError("Die Anweisung ist zu lang (höchstens 4.000 Zeichen).")
    if rhythm not in RHYTHMS:
        raise ScheduleError(f"Rhythmus unbekannt. Möglich: {', '.join(RHYTHMS)}")
    hour, minute = _parse_time(time)
    time = f"{hour:02d}:{minute:02d}"
    weekday_no = parse_weekday(weekday) if rhythm == "woechentlich" else None
    if rhythm == "woechentlich" and weekday_no is None:
        raise ScheduleError("Für einen wöchentlichen Auftrag fehlt der Wochentag.")
    day_no = None
    if rhythm == "monatlich":
        try:
            day_no = int(day or 1)
        except (TypeError, ValueError) as exc:
            raise ScheduleError("Tag des Monats bitte als Zahl von 1 bis 31 angeben.") from exc
        if not 1 <= day_no <= 31:
            raise ScheduleError("Tag des Monats bitte als Zahl von 1 bis 31 angeben.")
    run_date = None
    if rhythm == "einmalig":
        run_date = _parse_date(date or dt.date.today().isoformat()).isoformat()
    upcoming = next_run(rhythm, time, weekday_no, day_no, run_date, dt.datetime.now())
    if upcoming is None:
        raise ScheduleError("Der Zeitpunkt liegt in der Vergangenheit.")
    if core.db.val("SELECT count(*) FROM schedules WHERE user_id = ?", (user["id"],)) >= MAX_PER_USER:
        raise ScheduleError(f"Es sind höchstens {MAX_PER_USER} Aufträge je Konto möglich.")
    schedule_id = core.db.x(
        "INSERT INTO schedules(user_id, title, prompt, rhythm, time, weekday, day, run_date, next_run, created_at) "
        "VALUES(?,?,?,?,?,?,?,?,?,?)",
        (user["id"], title or prompt[:60], prompt, rhythm, time, weekday_no, day_no, run_date,
         upcoming.timestamp(), now()),
    )
    core.audit("schedule_created", title or prompt[:60], user)
    return public(core.db.one("SELECT * FROM schedules WHERE id = ?", (schedule_id,)))


def _own(core: Core, user: dict, schedule_id: int) -> dict:
    row = core.db.one("SELECT * FROM schedules WHERE id = ? AND user_id = ?", (schedule_id, user["id"]))
    if not row:
        raise ScheduleError("Auftrag nicht gefunden.")
    return row


def set_enabled(core: Core, user: dict, schedule_id: int, enabled: bool) -> dict:
    row = _own(core, user, schedule_id)
    upcoming = None
    if enabled:
        upcoming = next_run(row["rhythm"], row["time"], row["weekday"], row["day"], row["run_date"],
                            dt.datetime.now())
        if upcoming is None:
            raise ScheduleError("Der Zeitpunkt dieses einmaligen Auftrags liegt in der Vergangenheit.")
    core.db.x("UPDATE schedules SET enabled = ?, next_run = ? WHERE id = ?",
              (int(enabled), upcoming.timestamp() if upcoming else None, schedule_id))
    return public(core.db.one("SELECT * FROM schedules WHERE id = ?", (schedule_id,)))


def delete(core: Core, user: dict, schedule_id: int) -> dict:
    row = _own(core, user, schedule_id)
    core.db.x("DELETE FROM schedules WHERE id = ?", (schedule_id,))
    core.audit("schedule_deleted", row["title"], user)
    return public(row)


async def run(core: Core, schedule_id: int) -> dict | None:
    """Führt einen Auftrag jetzt aus. Liefert die Antwortnachricht des Agenten."""
    from .agent.runner import create_conversation, run_agent  # spät importiert: vermeidet einen Importzyklus

    schedule = core.db.one("SELECT * FROM schedules WHERE id = ?", (schedule_id,))
    if not schedule:
        return None
    user = core.user_by_id(schedule["user_id"])
    if not user or not user["active"]:
        core.db.x("UPDATE schedules SET enabled = 0, next_run = NULL WHERE id = ?", (schedule_id,))
        return None
    conv_id = schedule["conversation_id"]
    if not conv_id or not core.db.one("SELECT id FROM conversations WHERE id = ?", (conv_id,)):
        conv_id = create_conversation(core, user["id"], "auftrag", f"Auftrag: {schedule['title']}"[:80])["id"]
        core.db.x("UPDATE schedules SET conversation_id = ? WHERE id = ?", (conv_id, schedule_id))
    message = await run_agent(core, user, conv_id, schedule["prompt"], channel="auftrag")
    failed = bool(message["meta"].get("error"))
    core.db.x("UPDATE schedules SET last_run = ?, last_status = ? WHERE id = ?",
              (now(), "fehler" if failed else "ok", schedule_id))
    text = (f"Auftrag „{schedule['title']}“ ist fehlgeschlagen." if failed
            else f"Auftrag „{schedule['title']}“ ist erledigt.")
    core.notify(user["id"], text, link=f"#/chat/{conv_id}", push=False)
    if core.telegram is not None:
        try:
            await core.telegram.deliver(user, message, heading=f"**Auftrag: {schedule['title']}**")
        except Exception as exc:  # noqa: BLE001 – die Zustellung darf den Auftrag nicht scheitern lassen
            log.warning("Auftrag %s: Telegram-Zustellung fehlgeschlagen: %s", schedule_id, exc)
    return message


def run_due(core: Core) -> list[asyncio.Task]:
    """Startet alle fälligen Aufträge. Der nächste Termin wird vor dem Start gesetzt (kein Doppellauf)."""
    tasks = []
    for row in core.db.q("SELECT * FROM schedules WHERE enabled = 1 AND next_run IS NOT NULL AND next_run <= ?",
                         (now(),)):
        upcoming = None
        if row["rhythm"] != "einmalig":
            upcoming = next_run(row["rhythm"], row["time"], row["weekday"], row["day"], row["run_date"],
                                dt.datetime.now())
        core.db.x("UPDATE schedules SET next_run = ?, enabled = ? WHERE id = ?",
                  (upcoming.timestamp() if upcoming else None, int(upcoming is not None), row["id"]))
        task = asyncio.create_task(_safe_run(core, row["id"]))
        _running.add(task)
        task.add_done_callback(_running.discard)
        tasks.append(task)
    return tasks


async def _safe_run(core: Core, schedule_id: int) -> None:
    try:
        await run(core, schedule_id)
    except Exception:  # noqa: BLE001
        log.exception("Auftrag %s fehlgeschlagen", schedule_id)
        core.db.x("UPDATE schedules SET last_run = ?, last_status = 'fehler' WHERE id = ?", (now(), schedule_id))
