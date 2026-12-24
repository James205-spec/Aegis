"""Connection, recordings and tasks. Everything belongs to exactly one user; administrators don't see it either.

The rows sync between the user's devices. Only the device in ``plaud_accounts.host`` fetches: the sign-in stays there.
"""
from __future__ import annotations

import datetime as dt
import hashlib
import json
import re
import secrets
from typing import TYPE_CHECKING

from ..db import now
from . import PlaudError

if TYPE_CHECKING:
    from ..core import Core

WAITING, READY, WITHOUT, DELETED = "wartet", "fertig", "ohne_text", "geloescht"
TASK_STATUS = ("offen", "erledigt", "verworfen")
_LIST = ("id, title, started_at, seconds, status, summary, short, marks, seen, analysed_by, created_at, "
         "(SELECT count(*) FROM recording_tasks t WHERE t.recording_id = r.id AND t.status = 'offen') AS open_tasks")


def allowed(core: "Core", user: dict | None) -> bool:
    return bool(user) and core.get_bool("plaud_enabled")


def account(core: "Core", user_id: int) -> dict | None:
    return core.db.one("SELECT * FROM plaud_accounts WHERE user_id = ? ORDER BY updated_at DESC LIMIT 1", (user_id,))


def state(core: "Core", account_id: str, **fields) -> dict:
    """Reads and changes the notes about the last run."""
    kept = json.loads(core.db.val("SELECT state FROM plaud_accounts WHERE id = ?", (account_id,)) or "{}")
    if fields:
        kept |= fields
        core.db.x("UPDATE plaud_accounts SET state = ? WHERE id = ?", (json.dumps(kept, ensure_ascii=False), account_id))
    return kept


def connect(core: "Core", user: dict, host: str) -> dict:
    """Remembers the connection. An earlier one of the same user ends – on whichever device it was."""
    account_id = secrets.token_urlsafe(9)
    with core.db.tx():
        core.db.x("DELETE FROM plaud_accounts WHERE user_id = ?", (user["id"],))
        core.db.x("INSERT INTO plaud_accounts(id, user_id, host, created_at, updated_at) VALUES(?,?,?,?,?)",
                  (account_id, user["id"], host, now(), now()))
    core.audit("plaud_verbunden", host, user)
    return account(core, user["id"])


def disconnect(core: "Core", user: dict, with_recordings: bool = False) -> None:
    with core.db.tx():
        core.db.x("DELETE FROM plaud_accounts WHERE user_id = ?", (user["id"],))
        if with_recordings:
            core.db.x("DELETE FROM recordings WHERE user_id = ?", (user["id"],))
    core.audit("plaud_getrennt", "mit Aufnahmen" if with_recordings else "", user)


# --- Recordings ----------------------------------------------------------------------------------------------------------
def _id(user: dict, plaud_id: str) -> str:
    """The same on every device, so a recording never arrives twice."""
    return hashlib.sha256(f"{user['email']}|{plaud_id}".encode()).hexdigest()[:20]


def note(core: "Core", user: dict, rows: list[dict]) -> tuple[int, int]:
    """Remembers recordings from Plaud's list: (new ones, changed ones). Their text is fetched afterwards."""
    new = changed = 0
    with core.db.tx():
        for row in rows:
            rec_id = _id(user, row["plaud_id"])
            known = core.db.one("SELECT title, version, status FROM recordings WHERE id = ?", (rec_id,))
            if known is None:
                core.db.x("INSERT INTO recordings(id, user_id, plaud_id, title, started_at, seconds, version, status, next_try, "
                          "created_at, updated_at) VALUES(?,?,?,?,?,?,?,?,0,?,?)",
                          (rec_id, user["id"], row["plaud_id"], row["title"], row["started_at"], row["seconds"], row["version"],
                           WAITING, now(), now()))
                new += 1
            elif known["status"] != DELETED and (row["version"] != known["version"] or (row["title"] and row["title"] != known["title"])):
                # renamed, transcribed or summarised again in Plaud: read it again, keep the old text until then
                core.db.x("UPDATE recordings SET title = ?, version = ?, next_try = 0, tries = 0, again = 1, updated_at = ? WHERE id = ?",
                          (row["title"] or known["title"], row["version"], now(), rec_id))
                changed += 1
    return new, changed


def due(core: "Core", user_id: int, limit: int) -> list[dict]:
    return core.db.q("SELECT * FROM recordings WHERE user_id = ? AND (status = ? OR again = 1) AND status != ? AND next_try <= ? "
                     "ORDER BY started_at DESC LIMIT ?", (user_id, WAITING, DELETED, now(), limit))


def plain(segments: list[dict], times: bool = False) -> str:
    """The transcript as text, one line per turn."""
    lines, who = [], None
    for seg in segments:
        head = f"[{clock(seg['s'])}] " if times else ""
        if seg["w"] and seg["w"] != who:
            head += f"{seg['w']}: "
        who = seg["w"]
        lines.append(head + seg["t"])
    return "\n".join(lines)


def clock(ms: float) -> str:
    seconds = int(ms // 1000)
    hours, rest = divmod(seconds, 3600)
    return f"{hours}:{rest // 60:02d}:{rest % 60:02d}" if hours else f"{rest // 60:02d}:{rest % 60:02d}"


def _short(summary: str) -> str:
    text = re.sub(r"^[#>*\-\s|]+|[*_`|]+", "", re.sub(r"^#+ .*$", "", summary, flags=re.M), flags=re.M)
    return " ".join(text.split())[:240]


def keep_text(core: "Core", rec_id: str, data: dict) -> None:
    """Stores what Plaud has. A summary Ægis wrote itself stays until Plaud has one."""
    own = data["summary"] and {"summary": data["summary"], "short": _short(data["summary"]), "summary_by": ""}
    fields = {"segments": json.dumps(data["segments"], ensure_ascii=False), "body": plain(data["segments"]),
              "marks": json.dumps(data["marks"], ensure_ascii=False), "status": READY, "again": 0, "updated_at": now()} | (own or {})
    core.db.x(f"UPDATE recordings SET {', '.join(f'{k} = ?' for k in fields)}, title = CASE WHEN title = '' THEN ? ELSE title END, "
              "started_at = coalesce(started_at, ?), seconds = max(seconds, ?) WHERE id = ? AND status != ?",
              (*fields.values(), data.get("title") or "", data.get("started_at"), data.get("seconds") or 0, rec_id, DELETED))


def keep_summary(core: "Core", rec_id: str, summary: str, by: str) -> None:
    core.db.x("UPDATE recordings SET summary = ?, short = ?, summary_by = ?, updated_at = ? WHERE id = ? AND (summary = '' OR summary_by != '')",
              (summary, _short(summary), by, now(), rec_id))


def later(core: "Core", rec: dict, give_up_after: float) -> None:
    """No text yet: look again after 5, 10, 20 … minutes, at most every 6 hours; give up after some days."""
    if rec["status"] == READY:  # the text we have stays; the change is looked at only a few times
        done = rec["tries"] >= 5
        core.db.x("UPDATE recordings SET tries = tries + 1, next_try = ?, again = ? WHERE id = ?",
                  (now() + 300 * 2 ** min(rec["tries"], 6), 0 if done else 1, rec["id"]))
        return
    old = now() - rec["created_at"] > give_up_after
    core.db.x("UPDATE recordings SET tries = tries + 1, next_try = ?, status = ?, again = 0, updated_at = ? WHERE id = ?",
              (now() + min(21600, 300 * 2 ** min(rec["tries"], 7)), WITHOUT if old else WAITING, now(), rec["id"]))


def row(core: "Core", user: dict, rec_id: str) -> dict:
    found = core.db.one("SELECT * FROM recordings WHERE id = ? AND user_id = ? AND status != ?", (rec_id, user["id"], DELETED))
    if not found:
        raise PlaudError("Aufnahme nicht gefunden.", 404)
    return found


def _out(rec: dict) -> dict:
    return {"id": rec["id"], "title": rec["title"], "started_at": rec["started_at"], "seconds": rec["seconds"], "status": rec["status"],
            "preview": rec["short"], "seen": bool(rec["seen"]), "open_tasks": rec["open_tasks"], "marks": len(json.loads(rec["marks"] or "[]"))}


def listing(core: "Core", user: dict, query: str = "", limit: int = 40, offset: int = 0) -> dict:
    where, args = "user_id = ? AND status != ?", [user["id"], DELETED]
    for word in query.split()[:8]:
        like = "%" + word.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
        where += " AND (title LIKE ? ESCAPE '\\' OR body LIKE ? ESCAPE '\\' OR summary LIKE ? ESCAPE '\\')"
        args += [like] * 3
    rows = core.db.q(f"SELECT {_LIST} FROM recordings r WHERE {where} ORDER BY coalesce(started_at, created_at) DESC LIMIT ? OFFSET ?",
                     (*args, max(1, min(100, limit)), max(0, offset)))
    return {"items": [_out(r) for r in rows], "total": core.db.val(f"SELECT count(*) FROM recordings r WHERE {where}", args) or 0}


def places(rec: dict, query: str, limit: int = 6) -> list[dict]:
    """Where in the recording the words are said, best places first."""
    words = [w.lower() for w in query.split() if len(w) > 1]
    hits = []
    for i, seg in enumerate(json.loads(rec["segments"] or "[]")):
        score = sum(word in seg["t"].lower() for word in words)
        if score:
            hits.append((-score, i, seg))
    return [{"zeit": clock(seg["s"]), "wer": seg["w"], "text": seg["t"][:400]} for _, _, seg in sorted(hits, key=lambda h: h[:2])[:limit]]


def detail(core: "Core", user: dict, rec_id: str) -> dict:
    rec = row(core, user, rec_id)
    if not rec["seen"]:
        core.db.x("UPDATE recordings SET seen = 1 WHERE id = ?", (rec_id,))
    found = tasks(core, user, rec_id=rec_id, status="")
    return {"id": rec["id"], "title": rec["title"], "started_at": rec["started_at"], "seconds": rec["seconds"], "status": rec["status"],
            "summary": rec["summary"], "summary_by": rec["summary_by"], "segments": json.loads(rec["segments"] or "[]"), "marks": json.loads(rec["marks"] or "[]"),
            "analysed": rec["analysed"], "analysed_by": rec["analysed_by"], "tasks": found,
            "open_tasks": sum(t["status"] == "offen" for t in found)}


def delete(core: "Core", user: dict, rec_id: str) -> None:
    """Empties the recording here. The row stays as a reminder not to fetch it again; in Plaud nothing changes."""
    rec = row(core, user, rec_id)
    with core.db.tx():
        core.db.x("DELETE FROM recording_tasks WHERE recording_id = ?", (rec_id,))
        core.db.x("UPDATE recordings SET title = '', segments = '[]', body = '', summary = '', short = '', marks = '[]', status = ?, "
                  "again = 0, updated_at = ? WHERE id = ?", (DELETED, now(), rec_id))
    core.audit("aufnahme_geloescht", rec["title"], user)


def markdown(rec: dict) -> str:
    """The whole recording as a document, for a knowledge database or as a file."""
    when = dt.datetime.fromtimestamp(rec["started_at"]).strftime("%d.%m.%Y %H:%M") if rec["started_at"] else ""
    parts = [f"# {rec['title'] or 'Aufnahme'}", " · ".join(x for x in (when, f"{max(1, round(rec['seconds'] / 60))} Min.") if x)]
    if rec["summary"]:
        parts += ["## Zusammenfassung", rec["summary"]]
    if rec["segments"] not in ("", "[]"):
        parts += ["## Mitschrift", plain(json.loads(rec["segments"]), times=True).replace("\n", "\n\n")]
    return "\n\n".join(parts) + "\n"


def file_name(rec: dict) -> str:
    day = dt.datetime.fromtimestamp(rec["started_at"]).strftime("%Y-%m-%d ") if rec["started_at"] else ""
    title = re.sub(r"[^\w .,()-]+", "-", rec["title"] or "Aufnahme").strip(" .-")[:90]
    return f"{day}{title}.md"


def to_knowledge(core: "Core", user: dict, rec_id: str, kb_id: str) -> dict:
    """Puts the text into a knowledge database the user may file into. Everybody with access to it can then read it."""
    from ..rag.routing import can_file

    rec = row(core, user, rec_id)
    if rec["status"] != READY:
        raise PlaudError("Diese Aufnahme hat noch keinen Text.")
    if not can_file(user, core.kb.require(kb_id, user)):
        raise PlaudError("In diese Wissensdatenbank darfst du nichts ablegen.", 403)
    made = core.kb.file_created(kb_id, file_name(rec), "text/markdown", markdown(rec).encode(), user["id"])
    core.audit("aufnahme_ins_wissen", f"{rec['title']} → {made['kb_name']}", user)
    return made


# --- Tasks ---------------------------------------------------------------------------------------------------------------
def set_tasks(core: "Core", user: dict, rec_id: str, found: list[dict], by: str) -> list[dict]:
    """Stores what was found. Tasks somebody has already decided about stay as they are."""
    with core.db.tx():
        core.db.x("DELETE FROM recording_tasks WHERE recording_id = ? AND status = 'offen' AND todo_id IS NULL", (rec_id,))
        kept = {r["title"].lower() for r in core.db.q("SELECT title FROM recording_tasks WHERE recording_id = ?", (rec_id,))}
        for task in found:
            if task["title"].lower() in kept:
                continue
            kept.add(task["title"].lower())
            core.db.x("INSERT INTO recording_tasks(id, user_id, recording_id, title, person, due_date, at_ms, quote, status, created_at, "
                      "updated_at) VALUES(?,?,?,?,?,?,?,?,'offen',?,?)",
                      (secrets.token_urlsafe(9), user["id"], rec_id, task["title"], task["person"], task["due_date"], task["at_ms"],
                       task["quote"], now(), now()))
        core.db.x("UPDATE recordings SET analysed = 1, analysed_by = ?, updated_at = ? WHERE id = ?", (by, now(), rec_id))
    return tasks(core, user, rec_id=rec_id)


def tasks(core: "Core", user: dict, rec_id: str = "", status: str = "offen", limit: int = 100) -> list[dict]:
    where, args = "t.user_id = ? AND r.status != ?", [user["id"], DELETED]
    if rec_id:
        where += " AND t.recording_id = ?"
        args.append(rec_id)
    if status:
        where += " AND t.status = ?"
        args.append(status)
    order = "t.at_ms" if rec_id else "t.due_date IS NULL, t.due_date, r.started_at DESC, t.at_ms"
    return core.db.q("SELECT t.id, t.recording_id, t.title, t.person, t.due_date, t.at_ms, t.quote, t.status, t.todo_id, "
                     "r.title AS recording FROM recording_tasks t JOIN recordings r ON r.id = t.recording_id "
                     f"WHERE {where} ORDER BY {order} LIMIT ?", (*args, limit))


def _task(core: "Core", user: dict, task_id: str) -> dict:
    found = core.db.one("SELECT t.*, r.title AS recording, r.started_at FROM recording_tasks t JOIN recordings r ON r.id = t.recording_id "
                        "WHERE t.id = ? AND t.user_id = ?", (task_id, user["id"]))
    if not found:
        raise PlaudError("Aufgabe nicht gefunden.", 404)
    return found


def set_task(core: "Core", user: dict, task_id: str, status: str) -> None:
    _task(core, user, task_id)
    if status not in TASK_STATUS:
        raise PlaudError("Möglich sind: offen, erledigt, verworfen.")
    core.db.x("UPDATE recording_tasks SET status = ?, updated_at = ? WHERE id = ?", (status, now(), task_id))


def to_board(core: "Core", user: dict, task_id: str) -> int:
    """Puts a task on the task board, once. Returns its number there."""
    from .. import todos

    task = _task(core, user, task_id)
    if task["todo_id"] and core.db.val("SELECT 1 FROM todos WHERE id = ?", (task["todo_id"],)):
        return task["todo_id"]
    when = dt.datetime.fromtimestamp(task["started_at"]).strftime("%d.%m.%Y") if task["started_at"] else ""
    lines = [f"Zuständig laut Aufnahme: {task['person']}" if task["person"] else "", f"„{task['quote']}“" if task["quote"] else "",
             f"Aufnahme{' vom ' + when if when else ''}: [{task['recording'] or 'öffnen'}](#/aufnahmen/{task['recording_id']}?t={task['at_ms']})"]
    try:
        todo = todos.create_todo(core, user, task["title"], "\n\n".join(line for line in lines if line), user["id"], task["due_date"])
    except todos.TodoError as exc:
        raise PlaudError(str(exc)) from exc
    core.db.x("UPDATE recording_tasks SET todo_id = ?, status = 'erledigt', updated_at = ? WHERE id = ?", (todo["id"], now(), task_id))
    return todo["id"]


def stats(core: "Core", user: dict) -> dict:
    return core.db.one("SELECT count(*) AS total, coalesce(sum(seconds), 0) AS seconds, coalesce(sum(status = 'wartet'), 0) AS waiting, "
                       "coalesce(sum(seen = 0 AND status = 'fertig'), 0) AS unseen FROM recordings WHERE user_id = ? AND status != ?",
                       (user["id"], DELETED)) | {"open_tasks": core.db.val(
                           "SELECT count(*) FROM recording_tasks WHERE user_id = ? AND status = 'offen'", (user["id"],)) or 0}
