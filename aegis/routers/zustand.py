"""Health page (aegis/zustand.py).

  GET  /api/zustand            every device, service and background loop – on a paired Mac/PC also the server's
  POST /api/zustand/beheben    {"punkt": key, "ort": "hier" | "server"} → repairs and looks again
"""
from __future__ import annotations

from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field

from .. import zustand
from ..core import Core
from ..deps import client_ip, get_core, require_admin

router = APIRouter(prefix="/api/zustand", tags=["health"])


class RepairIn(BaseModel):
    punkt: str = Field(max_length=120)
    ort: Literal["hier", "server"] = "hier"


@router.get("")
async def overview(core: Core = Depends(get_core), _: dict = Depends(require_admin)):
    return await zustand.overview(core)


@router.post("/beheben")
async def repair(body: RepairIn, request: Request, core: Core = Depends(get_core), admin: dict = Depends(require_admin)):
    if body.ort == "server" and not core.sync.is_client():
        raise HTTPException(409, "Dieses Gerät ist mit keinem Server gekoppelt.")
    core.audit("health_repair", f"{body.punkt} ({body.ort})", admin, client_ip(request))
    try:
        await (zustand.repair_on_server if body.ort == "server" else zustand.repair)(core, body.punkt)
    except zustand.HealthError as exc:
        raise HTTPException(exc.status, str(exc)) from exc
    return await zustand.overview(core)
