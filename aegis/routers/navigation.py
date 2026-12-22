"""Linke Spalte personalisieren (aegis/navigation.py): Katalog, eigene Reihenfolge, Shop."""
from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from .. import navigation
from ..core import Core
from ..deps import current_user, get_core

router = APIRouter(prefix="/api/navigation", tags=["navigation"])


class LayoutBody(BaseModel):
    pinned: list[str]


@router.get("")
def get_layout(user: dict = Depends(current_user), core: Core = Depends(get_core)):
    return navigation.layout(core, user)


@router.put("")
def put_layout(body: LayoutBody, user: dict = Depends(current_user), core: Core = Depends(get_core)):
    try:
        return navigation.save(core, user, body.pinned)
    except navigation.NavError as exc:
        raise HTTPException(400, str(exc)) from exc


@router.post("/gesehen")
def seen(user: dict = Depends(current_user), core: Core = Depends(get_core)):
    return navigation.mark_seen(core, user)


@router.delete("")
def reset(user: dict = Depends(current_user), core: Core = Depends(get_core)):
    return navigation.reset(core, user)
