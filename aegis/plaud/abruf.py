"""Fetches recordings from Plaud: every few minutes on the device that holds the sign-in, and on request.

A run first reads Plaud's list (names and lengths only) and then the text of what is new. Plaud needs a while to transcribe, so
a recording without a transcript is looked at again later. The first run takes many recordings in steps of ``PER_RUN``.
"""
from __future__ import annotations

import asyncio
import json
import logging
import socket
import time
from typing import TYPE_CHECKING

from .. import voice
from ..db import now
from . import Busy, PlaudError, SignInNeeded, arten, auswerten, client, store, themen

if TYPE_CHECKING:
    from ..core import Core

log = logging.getLogger("aegis.plaud")

PER_RUN = 25
MAX_LIST_PAGES = 100
GIVE_UP_AFTER = 14 * 86400      # no transcript after two weeks: Plaud was never asked to make one
READ_BY_AI_UP_TO = 30 * 86400   # older recordings are only analysed on request
MAX_AUDIO = 300 * 1024 * 1024

_locks: dict[str, asyncio.Lock] = {}
_background: set[asyncio.Task] = set()


def host() -> str:
    return (socket.gethostname() or "").split(".")[0].lower()[:80]


def _lock(core: "Core", user_id: int) -> asyncio.Lock:
    return _locks.setdefault(f"{id(core)}:{user_id}", asyncio.Lock())


def running(core: "Core", user_id: int) -> bool:
    return _lock(core, user_id).locked()


def in_background(work) -> None:
    async def quietly() -> None:
        try:
            await work
        except PlaudError as exc:
            log.info("Plaud: %s", exc)
        except Exception:  # noqa: BLE001 – nobody waits for the answer, so at least the log has it
            log.exception("Plaud")

    task = asyncio.get_running_loop().create_task(quietly())
    _background.add(task)
    task.add_done_callback(_background.discard)


def overview(core: "Core", user: dict) -> dict:
    """Everything the page shows about the connection."""
    row = store.account(core, user["id"])
    model = auswerten.target(core)
    out = {"connected": False, "stats": store.stats(core, user), "ai": core.get_bool("plaud_ai_enabled") and model is not None,
           "model": model[1] if model else "", "host": host()}
    if row:
        kept = json.loads(row["state"] or "{}")
        here = row["host"] == host()
        out |= {"connected": True, "here": here, "device": row["host"], "label": row["label"], "last_run": row["last_run"],
                "running": here and running(core, user["id"]), "error": kept.get("error", ""),
                "sign_in": bool(kept.get("sign_in")) or (here and not client.signed_in(core, user["id"])),
                "interval": _interval(core) // 60, "connected_at": row["created_at"], "done": kept.get("done") or 0,
                "total": kept.get("total") or 0}
    return out


def _interval(core: "Core") -> int:
    return max(5, core.get_int("plaud_interval_min", 15)) * 60


def _mine(core: "Core", user: dict) -> dict:
    row = store.account(core, user["id"])
    if not row:
        raise PlaudError("Plaud ist noch nicht verbunden. Das geht auf der Seite Aufnahmen mit „Mit Plaud verbinden“.")
    if row["host"] != host():
        raise PlaudError(f"Plaud ist auf dem Gerät „{row['host']}“ verbunden. Das geht nur dort.", 409)
    return row


def check(core: "Core", user: dict) -> None:
    """Can a run start now?"""
    _mine(core, user)
    if not client.signed_in(core, user["id"]):
        raise SignInNeeded()
    if running(core, user["id"]):
        raise PlaudError("Der Abruf läuft gerade.", 409)


async def connected(core: "Core", user_id: int) -> None:
    """After a successful sign-in: remember the connection and start reading."""
    user = core.user_by_id(user_id)
    store.connect(core, user, host())
    in_background(run(core, user))


async def disconnect(core: "Core", user: dict, with_recordings: bool = False) -> None:
    await client.sign_out(core, user["id"])
    store.disconnect(core, user, with_recordings)


# --- One run -------------------------------------------------------------------------------------------------------------
async def run(core: "Core", user: dict) -> dict:
    """Fetches what is new: {"neu", "gelesen", "wartet"}."""
    row = _mine(core, user)
    lock = _lock(core, user["id"])
    if lock.locked():
        raise PlaudError("Der Abruf läuft gerade.", 409)
    async with lock:
        core.db.x("UPDATE plaud_accounts SET last_run = ? WHERE id = ?", (now(), row["id"]))
        try:
            result = await _fetch(core, user, row)
        except SignInNeeded as exc:
            if not store.state(core, row["id"]).get("sign_in"):
                core.notify(user["id"], "Plaud möchte, dass du dich neu anmeldest. Bis dahin kommen keine neuen Aufnahmen.", "#/aufnahmen")
            store.state(core, row["id"], sign_in=True, error=str(exc))
            raise
        except Busy as exc:
            store.state(core, row["id"], not_before=now() + min(3600, max(30, exc.wait)), error="")
            raise
        except PlaudError as exc:
            store.state(core, row["id"], error=str(exc))
            raise
        store.state(core, row["id"], sign_in=False, error="", not_before=0)
        return result


async def _fetch(core: "Core", user: dict, row: dict) -> dict:
    kept = store.state(core, row["id"])
    reader = client.Reader(core, user["id"], kept.get("style", ""))
    if not kept.get("asked_name"):
        try:
            label = await reader.account()
        except client.ToolFailed:
            label = ""
        core.db.x("UPDATE plaud_accounts SET label = ? WHERE id = ?", (label, row["id"]))
        store.state(core, row["id"], asked_name=True)
    new, cursor, first = 0, "", not kept.get("complete")
    for _ in range(MAX_LIST_PAGES):
        rows, cursor = await reader.page(cursor)
        store.state(core, row["id"], style=reader.style)
        added, changed = store.note(core, user, rows)
        new += added
        if not cursor or not (first or added or changed):  # newest first: a page without news ends the search
            break
    store.state(core, row["id"], complete=True)

    done = []
    todo = store.due(core, user["id"], PER_RUN)
    for number, rec in enumerate(todo):
        store.state(core, row["id"], done=number, total=len(todo))
        try:
            data = await reader.read(rec["plaud_id"])
        except client.ToolFailed as exc:  # this one recording is broken or gone; the others still come
            log.info("Plaud recording: %s", exc)
            store.later(core, rec, GIVE_UP_AFTER)
            continue
        if not data["segments"] and not data["summary"]:
            store.later(core, rec, GIVE_UP_AFTER)
            continue
        store.keep_text(core, rec["id"], data)
        if rec["status"] != store.READY:
            done.append(rec["id"])
        if not data["summary"] and rec["tries"] < 5:  # Plaud writes the summary after the transcript: look again
            store.later(core, rec | {"status": store.READY}, GIVE_UP_AFTER)
    store.state(core, row["id"], done=0, total=0, more=len(todo) == PER_RUN)
    await _analyse(core, user)
    topics = await themen.update(core, user)
    _tell(core, user, done, first)
    _tell_topics(core, user, topics)
    return {"neu": new, "gelesen": len(done), "wartet": store.stats(core, user)["waiting"]}


async def _analyse(core: "Core", user: dict) -> None:
    """Everything recent that nobody has looked at yet: new recordings, and those from before Ægis knew kinds of recordings."""
    if not core.get_bool("plaud_ai_enabled") or auswerten.target(core) is None:
        return
    for rec in core.db.q("SELECT id FROM recordings WHERE user_id = ? AND status = ? AND kind = '' AND segments != '[]' AND "
                         "coalesce(started_at, created_at) >= ? ORDER BY started_at DESC LIMIT ?",
                         (user["id"], store.READY, now() - READ_BY_AI_UP_TO, PER_RUN)):
        try:
            await auswerten.run(core, user, rec["id"])
        except auswerten.Useless as exc:
            log.info("Plaud analysis: %s", exc)
        except PlaudError as exc:  # the model cannot be reached: the rest waits for the next run
            log.info("Plaud analysis: %s", exc)
            break


def _tell(core: "Core", user: dict, ids: list[str], first: bool) -> None:
    if not ids:
        return
    if first or len(ids) > 3:
        core.notify(user["id"], f"{len(ids)} Aufnahmen von Plaud sind da.", "#/aufnahmen")
        return
    for rec_id in ids:
        rec = store.row(core, user, rec_id)
        core.notify(user["id"], _headline(rec, store.tasks(core, user, rec_id=rec_id, status="")), f"#/aufnahmen/{rec_id}")


def _tell_topics(core: "Core", user: dict, ids: list[str]) -> None:
    if len(ids) > 2:
        core.notify(user["id"], f"Ægis hat deine Aufnahmen zu {len(ids)} Themen zusammengeführt.", "#/aufnahmen")
        return
    for topic in (t for t in themen.listing(core, user) if t["id"] in ids):
        core.notify(user["id"], f"Neues Thema: {topic['name']} ({topic['recordings']} Aufnahmen)", f"#/aufnahmen/thema/{topic['id']}")


def _headline(rec: dict, tasks: list[dict]) -> str:
    """What came in and what Ægis made of it, in one line."""
    title, count = rec["title"] or "ohne Titel", sum(t["status"] == "offen" for t in tasks)
    board = sum(bool(t["todo_id"]) for t in tasks)
    if rec["kind"] == arten.TODO and board:
        return f"Neue To-dos: {title} ({board} stehen im Aufgaben-Board)" if board > 1 else f"Neue To-dos: {title} (1 steht im Aufgaben-Board)"
    if rec["kind"] == arten.TODO:
        return f"Neue To-dos: {title} ({count} erkannt)" if count else f"Neue To-dos: {title}"
    if rec["kind"] == arten.CALL:
        return f"Neues Telefonat: {title} (Gesprächsnotiz und {count} Aufgaben)" if count > 1 else \
            f"Neues Telefonat: {title} (Gesprächsnotiz und 1 Aufgabe)" if count else f"Neues Telefonat: {title} (Gesprächsnotiz ist fertig)"
    if rec["kind"] == arten.MEETING:
        return f"Neue Besprechung: {title} (Protokoll und {count} Aufgaben)" if count > 1 else \
            f"Neue Besprechung: {title} (Protokoll und 1 Aufgabe)" if count else f"Neue Besprechung: {title} (Protokoll ist fertig)"
    if rec["kind"] == arten.NOTE and not count:
        return f"Neue Notiz: {title}"
    return f"Neue Aufnahme: {title} ({count} Aufgaben erkannt)" if count > 1 else \
        f"Neue Aufnahme: {title} (1 Aufgabe erkannt)" if count else f"Neue Aufnahme: {title}"


# --- Sound ---------------------------------------------------------------------------------------------------------------
async def audio_link(core: "Core", user: dict, rec_id: str) -> str:
    row = _mine(core, user)
    rec = store.row(core, user, rec_id)
    return await client.Reader(core, user["id"], store.state(core, row["id"]).get("style", "")).audio_url(rec["plaud_id"])


async def transcribe(core: "Core", user: dict, rec_id: str) -> None:
    """Writes the transcript with Ægis's own speech recognition, for recordings Plaud has not transcribed."""
    if not core.get_bool("voice_enabled"):
        raise PlaudError("Die Sprachfunktionen sind ausgeschaltet.", 403)
    link = await audio_link(core, user, rec_id)
    data = await client.download(core, link, MAX_AUDIO)
    try:
        heard = await voice.transcribe(core, client.sound_name(link), data)
    except voice.VoiceError as exc:
        raise PlaudError(str(exc), 502) from exc
    if not heard.text:
        raise PlaudError("In dieser Aufnahme ist keine Sprache zu hören.")
    store.keep_text(core, rec_id, {"segments": client.from_text(heard.text), "summary": "", "marks": []})
    if core.get_bool("plaud_ai_enabled") and auswerten.target(core):
        await auswerten.run(core, user, rec_id)


# --- Every few minutes ------------------------------------------------------------------------------------------------------
async def run_due(core: "Core") -> int:
    if not core.get_bool("plaud_enabled"):
        return 0
    count = 0
    for row in core.db.q("SELECT * FROM plaud_accounts WHERE host = ?", (host(),)):
        kept = json.loads(row["state"] or "{}")
        wait = 60 if kept.get("more") else _interval(core)
        if kept.get("sign_in") or (row["last_run"] or 0) + wait > now() or kept.get("not_before", 0) > now():
            continue
        user = core.db.one("SELECT * FROM users WHERE id = ? AND active = 1", (row["user_id"],))
        if not user:
            continue
        try:
            await run(core, user)
            count += 1
        except PlaudError as exc:
            log.info("Plaud: %s", exc)
    # connected on another device since then: the old sign-in here is no longer needed
    for owner in core.db.q("SELECT owner FROM vault_local WHERE owner LIKE 'plaud:%'"):
        user_id = int(owner["owner"].split(":")[1])
        row = store.account(core, user_id)
        if row and row["host"] != host():
            await client.sign_out(core, user_id)
    return count


async def loop(core: "Core") -> None:
    await asyncio.sleep(25)
    while True:
        try:
            await run_due(core)
        except Exception:  # noqa: BLE001
            log.exception("Plaud")
        await asyncio.sleep(60)


# --- For /status, chat and Telegram ------------------------------------------------------------------------------------------
def progress_items(core: "Core", user: dict) -> list[dict]:
    row = store.account(core, user["id"])
    if not row or not running(core, user["id"]):
        return []
    kept = json.loads(row["state"] or "{}")
    total, done = kept.get("total") or 0, kept.get("done") or 0
    number = done + 1
    return [{"titel": "Aufnahmen von Plaud", "prozent": 100 * done / total if total else None,
             "stand": f"liest {number} von {total}" if total else "sucht neue Aufnahmen", "link": "#/aufnahmen"}]


def status_text(core: "Core", user: dict) -> str:
    view = overview(core, user)
    if not view["connected"]:
        return "Plaud ist noch nicht verbunden. Das geht in Ægis auf der Seite Aufnahmen mit „Mit Plaud verbinden“."
    if view["sign_in"]:
        return "Plaud möchte eine neue Anmeldung. Das geht in Ægis auf der Seite Aufnahmen."
    when = time.strftime("%d.%m. um %H:%M Uhr", time.localtime(view["last_run"])) if view["last_run"] else "noch nie"
    if view["error"]:
        return f"Plaud ist verbunden, letzter Abruf: {when}. Fehler: {view['error']}"
    return f"Plaud ist verbunden, letzter Abruf: {when}."
