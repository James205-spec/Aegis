"""Aufgaben (Todos) – gemeinsame Logik für Oberfläche, Agent und Telegram.

Sichtbarkeit: Mitarbeiter sehen Aufgaben, die sie erstellt haben oder die ihnen
zugewiesen sind. Teamleitung und Administratoren sehen alle.
"""
from __future__ import annotations

import datetime as dt

from .core import Core
from .db import now
from .security import role_at_least

STATUSES = {"offen": "Offen", "in_arbeit": "In Arbeit", "erledigt": "Erledigt"}
PRIORITIES = {"niedrig": "Niedrig", "normal": "Normal", "hoch": "Hoch"}

_SELECT = """
SELECT t.*, c.name AS creator_name, a.name AS assignee_name, a.email AS assignee_email,
       (SELECT count(*) FROM todo_comments tc WHERE tc.todo_id = t.id) AS comment_count
FROM todos t
JOIN users c ON c.id = t.creator_id
LEFT JOIN users a ON a.id = t.assignee_id
"""


class TodoError(Exception):
    def __init__(self, message: str, status: int = 422):
        super().__init__(message)
        self.status = status


def _normalize_status(value: str) -> str:
    key = value.strip().lower().replace(" ", "_").replace("-", "_")
    aliases = {"open": "offen", "todo": "offen", "in_progress": "in_arbeit", "doing": "in_arbeit",
               "done": "erledigt", "fertig": "erledigt", "abgeschlossen": "erledigt"}
    key = aliases.get(key, key)
    if key not in STATUSES:
        raise TodoError("Unbekannter Status. Möglich: offen, in_arbeit, erledigt.")
    return key


def _normalize_priority(value: str) -> str:
    key = value.strip().lower()
    key = {"low": "niedrig", "high": "hoch", "medium": "normal", "mittel": "normal", "dringend": "hoch"}.get(key, key)
    if key not in PRIORITIES:
        raise TodoError("Unbekannte Priorität. Möglich: niedrig, normal, hoch.")
    return key


def _normalize_date(value: str | None) -> str | None:
    if not value:
        return None
    value = value.strip()
    for fmt in ("%Y-%m-%d", "%d.%m.%Y", "%d.%m.%y"):
        try:
            return dt.datetime.strptime(value[:10], fmt).date().isoformat()
        except ValueError:
            continue
    raise TodoError("Das Fälligkeitsdatum bitte als JJJJ-MM-TT angeben.")


def can_see(user: dict, todo: dict) -> bool:
    return role_at_least(user["role"], "manager") or user["id"] in (todo["creator_id"], todo["assignee_id"])


def get_todo(core: Core, user: dict, todo_id: int) -> dict:
    todo = core.db.one(_SELECT + " WHERE t.id = ?", (todo_id,))
    if not todo or not can_see(user, todo):
        raise TodoError("Aufgabe nicht gefunden.", 404)
    return todo


def list_todos(core: Core, user: dict, scope: str = "sichtbar", status: str | None = None) -> list[dict]:
    where, params = [], []
    is_lead = role_at_least(user["role"], "manager")
    if scope == "meine":
        where.append("t.assignee_id = ?")
        params.append(user["id"])
    elif scope == "erstellt":
        where.append("t.creator_id = ?")
        params.append(user["id"])
    elif not is_lead:  # „alle“ bzw. „sichtbar“ für Mitarbeiter: nur eigene
        where.append("(t.assignee_id = ? OR t.creator_id = ?)")
        params += [user["id"], user["id"]]
    if status:
        where.append("t.status = ?")
        params.append(_normalize_status(status))
    sql = _SELECT + (" WHERE " + " AND ".join(where) if where else "")
    sql += (" ORDER BY (t.status = 'erledigt'), CASE t.priority WHEN 'hoch' THEN 0 WHEN 'normal' THEN 1 ELSE 2 END, "
            "t.due_date IS NULL, t.due_date, t.id DESC")
    return core.db.q(sql, params)


def create_todo(core: Core, actor: dict, title: str, description: str = "", assignee_id: int | None = None,
                due_date: str | None = None, priority: str = "normal", status: str = "offen") -> dict:
    title = (title or "").strip()
    if not title:
        raise TodoError("Bitte einen Titel angeben.")
    if assignee_id is None:
        assignee_id = actor["id"]
    assignee = core.db.one("SELECT id, name FROM users WHERE id = ? AND active = 1", (assignee_id,))
    if not assignee:
        raise TodoError("Die zugewiesene Person wurde nicht gefunden.")
    todo_id = core.db.x(
        "INSERT INTO todos(title, description, status, priority, due_date, creator_id, assignee_id, created_at, "
        "updated_at) VALUES(?,?,?,?,?,?,?,?,?)",
        (title[:200], (description or "").strip(), _normalize_status(status), _normalize_priority(priority),
         _normalize_date(due_date), actor["id"], assignee_id, now(), now()),
    )
    if assignee_id != actor["id"]:
        core.notify(assignee_id, f"{actor['name']} hat Ihnen eine Aufgabe zugewiesen: {title[:120]}", "#/aufgaben")
    return get_todo(core, actor, todo_id)


def update_todo(core: Core, actor: dict, todo_id: int, **changes) -> dict:
    todo = get_todo(core, actor, todo_id)
    sets: dict[str, object] = {}
    if changes.get("title") is not None:
        if not changes["title"].strip():
            raise TodoError("Bitte einen Titel angeben.")
        sets["title"] = changes["title"].strip()[:200]
    if changes.get("description") is not None:
        sets["description"] = changes["description"].strip()
    if changes.get("priority") is not None:
        sets["priority"] = _normalize_priority(changes["priority"])
    if "due_date" in changes and changes["due_date"] is not None:
        sets["due_date"] = _normalize_date(changes["due_date"]) if changes["due_date"] else None
    if changes.get("status") is not None:
        status = _normalize_status(changes["status"])
        if status != todo["status"]:
            sets["status"] = status
            sets["completed_at"] = now() if status == "erledigt" else None
    new_assignee = changes.get("assignee_id")
    if new_assignee is not None and new_assignee != todo["assignee_id"]:
        if not core.db.one("SELECT id FROM users WHERE id = ? AND active = 1", (new_assignee,)):
            raise TodoError("Die zugewiesene Person wurde nicht gefunden.")
        sets["assignee_id"] = new_assignee
    if sets:
        sets["updated_at"] = now()
        cols = ", ".join(f"{k} = ?" for k in sets)
        core.db.x(f"UPDATE todos SET {cols} WHERE id = ?", (*sets.values(), todo_id))
        if "assignee_id" in sets and sets["assignee_id"] != actor["id"]:
            core.notify(sets["assignee_id"], f"{actor['name']} hat Ihnen eine Aufgabe zugewiesen: {todo['title'][:120]}",
                        "#/aufgaben")
        if sets.get("status") == "erledigt" and todo["creator_id"] != actor["id"]:
            core.notify(todo["creator_id"], f"{actor['name']} hat „{todo['title'][:120]}“ erledigt.", "#/aufgaben")
    return core.db.one(_SELECT + " WHERE t.id = ?", (todo_id,))


def delete_todo(core: Core, actor: dict, todo_id: int) -> None:
    todo = get_todo(core, actor, todo_id)
    if todo["creator_id"] != actor["id"] and not role_at_least(actor["role"], "manager"):
        raise TodoError("Nur die erstellende Person oder die Teamleitung kann Aufgaben löschen.", 403)
    core.db.x("DELETE FROM todos WHERE id = ?", (todo_id,))


def add_comment(core: Core, actor: dict, todo_id: int, text: str) -> dict:
    todo = get_todo(core, actor, todo_id)
    text = (text or "").strip()
    if not text:
        raise TodoError("Bitte einen Kommentar eingeben.")
    comment_id = core.db.x("INSERT INTO todo_comments(todo_id, user_id, text, created_at) VALUES(?,?,?,?)",
                           (todo_id, actor["id"], text[:2000], now()))
    for target in {todo["creator_id"], todo["assignee_id"]} - {actor["id"], None}:
        core.notify(target, f"{actor['name']} hat „{todo['title'][:80]}“ kommentiert.", "#/aufgaben")
    return core.db.one("SELECT tc.*, u.name AS user_name FROM todo_comments tc JOIN users u ON u.id = tc.user_id "
                       "WHERE tc.id = ?", (comment_id,))


def comments(core: Core, actor: dict, todo_id: int) -> list[dict]:
    get_todo(core, actor, todo_id)
    return core.db.q("SELECT tc.*, u.name AS user_name FROM todo_comments tc JOIN users u ON u.id = tc.user_id "
                     "WHERE tc.todo_id = ? ORDER BY tc.id", (todo_id,))
