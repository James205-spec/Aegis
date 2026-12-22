"""Sicherheits-Überschreibung: Status fürs Banner, Admin-Passwort festlegen, Dauer/Telegram, sofort beenden.

Einschalten gibt es hier nicht – nur über das getippte Kommando im Chat (routers/chat.py) oder, wenn erlaubt, in
Telegram. Passwort festlegen, ändern oder entfernen verlangt zusätzlich das Anmeldepasswort des Admins."""
from __future__ import annotations

import asyncio

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from .. import ueberschreibung
from ..core import Core
from ..deps import current_user, get_core, require_admin

router = APIRouter(prefix="/api/ueberschreibung", tags=["ueberschreibung"])


class PasswordBody(BaseModel):
    anmeldepasswort: str
    passwort: str = ""


class RemoveBody(BaseModel):
    anmeldepasswort: str


class OptionsBody(BaseModel):
    minuten: int | None = None
    telegram: bool | None = None


@router.get("")
def get_status(user: dict = Depends(current_user), core: Core = Depends(get_core)):
    return ueberschreibung.status(core, user)


@router.put("/passwort")
async def put_password(body: PasswordBody, admin: dict = Depends(require_admin), core: Core = Depends(get_core)):
    try:
        return await asyncio.to_thread(ueberschreibung.set_password, core, admin, body.anmeldepasswort, body.passwort)
    except ueberschreibung.UeberschreibungError as exc:
        raise HTTPException(422, str(exc)) from exc


@router.post("/passwort/entfernen")
async def remove_password(body: RemoveBody, admin: dict = Depends(require_admin), core: Core = Depends(get_core)):
    try:
        return await asyncio.to_thread(ueberschreibung.remove_password, core, admin, body.anmeldepasswort)
    except ueberschreibung.UeberschreibungError as exc:
        raise HTTPException(422, str(exc)) from exc


@router.put("/einstellungen")
def put_options(body: OptionsBody, admin: dict = Depends(require_admin), core: Core = Depends(get_core)):
    try:
        return ueberschreibung.set_options(core, admin, body.minuten, body.telegram)
    except ueberschreibung.UeberschreibungError as exc:
        raise HTTPException(422, str(exc)) from exc


@router.post("/beenden")
def end_now(user: dict = Depends(current_user), core: Core = Depends(get_core)):
    """Sofort beenden – macht Ægis nur vorsichtiger, deshalb ohne Passwort."""
    ended = ueberschreibung.beenden(core, user, "web")
    return {**ueberschreibung.status(core, user), "beendet": ended}
