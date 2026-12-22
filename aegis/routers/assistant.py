"""Persönlicher Bereich: Tagesübersicht, Gedächtnis und geplante Aufträge."""
from __future__ import annotations

import asyncio
import datetime as dt
import re

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel

from .. import schedules as schedule_service
from .. import todos as todo_service
from ..agent.tools import MAX_MEMORIES
from ..core import Core
from ..db import now
from ..deps import current_user, get_core

router = APIRouter(prefix="/api", tags=["assistant"])


@router.get("/overview")
def overview(user: dict = Depends(current_user), core: Core = Depends(get_core)):
    """Was heute ansteht – für den Arbeitsbereich neben dem Chat."""
    today = dt.date.today().isoformat()
    open_todos = [t for t in todo_service.list_todos(core, user, "meine") if t["status"] != "erledigt"]
    open_todos.sort(key=lambda t: (t["due_date"] is None, t["due_date"] or "", t["priority"] != "hoch"))
    reminders = core.db.q("SELECT id, text, due_at FROM reminders WHERE user_id = ? AND sent = 0 ORDER BY due_at "
                          "LIMIT 5", (user["id"],))
    plans = [s for s in schedule_service.list_for(core, user) if s["enabled"]]
    memories = core.db.q("SELECT id, text, created_at FROM memories WHERE user_id = ? ORDER BY id DESC",
                         (user["id"],))
    return {
        "today": today,
        "todos": [{"id": t["id"], "title": t["title"], "due_date": t["due_date"], "priority": t["priority"],
                   "status": t["status"], "overdue": bool(t["due_date"] and t["due_date"] < today)}
                  for t in open_todos[:6]],
        "todo_count": len(open_todos),
        "overdue_count": sum(1 for t in open_todos if t["due_date"] and t["due_date"] < today),
        "reminders": reminders,
        "schedules": plans[:5],
        "schedule_count": len(plans),
        "memories": memories,
    }


# --- Gedächtnis --------------------------------------------------------------
class MemoryBody(BaseModel):
    text: str


@router.get("/memories")
def list_memories(user: dict = Depends(current_user), core: Core = Depends(get_core)):
    return core.db.q("SELECT id, text, created_at FROM memories WHERE user_id = ? ORDER BY id DESC", (user["id"],))


@router.post("/memories")
def add_memory(body: MemoryBody, user: dict = Depends(current_user), core: Core = Depends(get_core)):
    text = re.sub(r"\s+", " ", body.text).strip()[:300]
    if len(text) < 3:
        raise HTTPException(422, "Bitte einen Satz eingeben, den sich Ægis merken soll.")
    if core.db.val("SELECT count(*) FROM memories WHERE user_id = ?", (user["id"],)) >= MAX_MEMORIES:
        raise HTTPException(409, f"Das Gedächtnis fasst höchstens {MAX_MEMORIES} Einträge. Bitte zuerst etwas löschen.")
    memory_id = core.db.x("INSERT INTO memories(user_id, text, created_at) VALUES(?,?,?)", (user["id"], text, now()))
    return core.db.one("SELECT id, text, created_at FROM memories WHERE id = ?", (memory_id,))


@router.delete("/memories/{memory_id}")
def delete_memory(memory_id: int, user: dict = Depends(current_user), core: Core = Depends(get_core)):
    if not core.db.one("SELECT id FROM memories WHERE id = ? AND user_id = ?", (memory_id, user["id"])):
        raise HTTPException(404, "Eintrag nicht gefunden.")
    core.db.x("DELETE FROM memories WHERE id = ?", (memory_id,))
    return {"ok": True}


@router.delete("/memories")
def clear_memories(user: dict = Depends(current_user), core: Core = Depends(get_core)):
    core.db.x("DELETE FROM memories WHERE user_id = ?", (user["id"],))
    return {"ok": True}


# --- Geplante Aufträge -------------------------------------------------------
class ScheduleBody(BaseModel):
    title: str = ""
    prompt: str
    rhythm: str
    time: str = "08:00"
    weekday: int | str | None = None
    day: int | None = None
    date: str | None = None


class ScheduleToggle(BaseModel):
    enabled: bool


def _guard(call, *args):
    try:
        return call(*args)
    except schedule_service.ScheduleError as exc:
        raise HTTPException(404 if "nicht gefunden" in str(exc) else 422, str(exc)) from exc


@router.get("/schedules")
def list_schedules(user: dict = Depends(current_user), core: Core = Depends(get_core)):
    return schedule_service.list_for(core, user)


@router.post("/schedules")
def add_schedule(body: ScheduleBody, user: dict = Depends(current_user), core: Core = Depends(get_core)):
    return _guard(schedule_service.create, core, user, body.title, body.prompt, body.rhythm, body.time,
                  body.weekday, body.day, body.date)


@router.patch("/schedules/{schedule_id}")
def toggle_schedule(schedule_id: int, body: ScheduleToggle, user: dict = Depends(current_user),
                    core: Core = Depends(get_core)):
    return _guard(schedule_service.set_enabled, core, user, schedule_id, body.enabled)


@router.delete("/schedules/{schedule_id}")
def remove_schedule(schedule_id: int, user: dict = Depends(current_user), core: Core = Depends(get_core)):
    _guard(schedule_service.delete, core, user, schedule_id)
    return {"ok": True}


@router.post("/schedules/{schedule_id}/run")
async def run_schedule(schedule_id: int, request: Request, user: dict = Depends(current_user),
                       core: Core = Depends(get_core)):
    """Führt einen Auftrag sofort aus (im Hintergrund). Das Ergebnis erscheint als Benachrichtigung."""
    if not core.db.one("SELECT id FROM schedules WHERE id = ? AND user_id = ?", (schedule_id, user["id"])):
        raise HTTPException(404, "Auftrag nicht gefunden.")
    active: set = request.app.state.running_schedules
    if schedule_id in active:
        raise HTTPException(409, "Dieser Auftrag läuft gerade.")
    active.add(schedule_id)

    async def work() -> None:
        try:
            await schedule_service.run(core, schedule_id)
        finally:
            active.discard(schedule_id)

    task = asyncio.create_task(work())
    tasks: set = request.app.state.tasks
    tasks.add(task)
    task.add_done_callback(tasks.discard)
    return {"started": True}
