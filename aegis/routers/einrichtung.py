"""Guided first start (aegis/einrichtung.py)."""
from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field

from .. import einrichtung
from ..core import Core
from ..deps import client_ip, get_core, require_admin

router = APIRouter(prefix="/api/einrichtung", tags=["einrichtung"])


class ChoiceIn(BaseModel):
    art: str = Field(pattern="^(schluessel|lokal|demo)$")
    anbieter: str = Field(default="", max_length=20)
    schluessel: str = Field(default="", max_length=400)
    modell: str = Field(default="", max_length=120)


@router.get("")
async def overview(_: dict = Depends(require_admin), core: Core = Depends(get_core)):
    return await einrichtung.state(core)


@router.post("/ki")
async def choose(body: ChoiceIn, request: Request, admin: dict = Depends(require_admin), core: Core = Depends(get_core)):
    try:
        return await einrichtung.choose(core, admin, body.art, provider=body.anbieter, key=body.schluessel, model=body.modell,
                                        ip=client_ip(request))
    except einrichtung.SetupError as exc:
        raise HTTPException(exc.status, str(exc)) from exc


@router.post("/fertig")
def done(admin: dict = Depends(require_admin), core: Core = Depends(get_core)):
    core.set("einrichtung", einrichtung.DONE, admin["id"])
    return {"ok": True}
