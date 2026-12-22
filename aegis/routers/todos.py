"""Aufgaben-API für das Todo-Board."""
from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from .. import todos as service
from ..core import Core
from ..deps import current_user, get_core

router = APIRouter(prefix="/api/todos", tags=["aufgaben"])


class TodoCreate(BaseModel):
    title: str
    description: str = ""
    assignee_id: int | None = None
    due_date: str | None = None
    priority: str = "normal"
    status: str = "offen"


class TodoUpdate(BaseModel):
    title: str | None = None
    description: str | None = None
    assignee_id: int | None = None
    due_date: str | None = None
    priority: str | None = None
    status: str | None = None


class CommentBody(BaseModel):
    text: str


def _wrap(fn, *args, **kwargs):
    try:
        return fn(*args, **kwargs)
    except service.TodoError as exc:
        raise HTTPException(exc.status, str(exc)) from exc


@router.get("")
def list_todos(scope: str = "sichtbar", status: str | None = None, user: dict = Depends(current_user),
               core: Core = Depends(get_core)):
    return _wrap(service.list_todos, core, user, scope, status)


@router.post("")
def create_todo(body: TodoCreate, user: dict = Depends(current_user), core: Core = Depends(get_core)):
    return _wrap(service.create_todo, core, user, body.title, body.description, body.assignee_id,
                 body.due_date, body.priority, body.status)


@router.patch("/{todo_id}")
def update_todo(todo_id: int, body: TodoUpdate, user: dict = Depends(current_user),
                core: Core = Depends(get_core)):
    return _wrap(service.update_todo, core, user, todo_id, **body.model_dump(exclude_unset=True))


@router.delete("/{todo_id}")
def delete_todo(todo_id: int, user: dict = Depends(current_user), core: Core = Depends(get_core)):
    _wrap(service.delete_todo, core, user, todo_id)
    return {"ok": True}


@router.get("/{todo_id}/comments")
def list_comments(todo_id: int, user: dict = Depends(current_user), core: Core = Depends(get_core)):
    return _wrap(service.comments, core, user, todo_id)


@router.post("/{todo_id}/comments")
def add_comment(todo_id: int, body: CommentBody, user: dict = Depends(current_user),
                core: Core = Depends(get_core)):
    return _wrap(service.add_comment, core, user, todo_id, body.text)
