"""Automatische Updates des Servers (aegis/selfupdate.py, deploy/selbst_update.py).

  GET  /api/server-update                Stand (auf dem Pi der eigene, in einer gekoppelten Mac-App der des Pi)
  POST /api/server-update/pruefen        sofort nach einer neuen Version suchen (und sie installieren)
  POST /api/server-update/pause          {"pausiert": true|false}
  GET  /api/server-update/beschaeftigt   nur für das Update auf demselben Rechner: Wäre ein Neustart gerade ungünstig?
  GET  /api/server-update/geraet         Mac/PC: Selbst-Bau aus dem Stand des Pi oder von GitHub (aegis/geraete_update.py)
  POST /api/server-update/geraet/jetzt   sofort laden, bauen bzw. die fertige App einsetzen
  POST /api/server-update/geraet/modus   {"modus": "automatisch"|"von_hand"}
"""
from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.concurrency import run_in_threadpool
from pydantic import BaseModel

from .. import geraete_update, selfupdate
from ..core import Core
from ..deps import client_ip, get_core, require_admin

router = APIRouter(prefix="/api/server-update", tags=["updates"])

# Kopfzeilen, die ein vorgeschalteter Proxy setzt (Caddy, „tailscale serve“): Dann kommt die Anfrage nicht vom
# Update auf diesem Rechner.
_PROXY_HEADERS = ("x-forwarded-for", "x-forwarded-host", "forwarded", "x-real-ip", "tailscale-user-login")


class PauseBody(BaseModel):
    pausiert: bool


class ModeBody(BaseModel):
    modus: str


def _fail(exc: selfupdate.SelfUpdateError) -> HTTPException:
    return HTTPException(exc.status, str(exc))


@router.get("")
async def overview(core: Core = Depends(get_core), _: dict = Depends(require_admin)):
    return await run_in_threadpool(selfupdate.overview, core)


@router.post("/pruefen")
async def check_now(request: Request, core: Core = Depends(get_core), admin: dict = Depends(require_admin)):
    try:
        result = await run_in_threadpool(selfupdate.check_now, core)
    except selfupdate.SelfUpdateError as exc:
        raise _fail(exc) from exc
    core.audit("server_update_requested", result.get("ort", ""), admin, client_ip(request))
    return result


@router.post("/pause")
async def pause(body: PauseBody, request: Request, core: Core = Depends(get_core),
                admin: dict = Depends(require_admin)):
    try:
        result = await run_in_threadpool(selfupdate.pause, core, body.pausiert)
    except selfupdate.SelfUpdateError as exc:
        raise _fail(exc) from exc
    core.audit("server_update_paused" if body.pausiert else "server_update_resumed", result.get("ort", ""), admin,
               client_ip(request))
    return result


@router.get("/beschaeftigt")
def busy(request: Request):
    host = request.client.host if request.client else ""
    if host not in ("127.0.0.1", "::1") or any(h in request.headers for h in _PROXY_HEADERS):
        raise HTTPException(404, "Not Found")
    reasons = selfupdate.busy_reasons(request.app.state)
    return {"beschaeftigt": bool(reasons), "gruende": reasons}


# --- Mac und PC bauen sich selbst aus dem Stand des Pi oder von GitHub ----------------------------------------------------------------
@router.get("/geraet")
async def device_status(request: Request, frisch: bool = False, core: Core = Depends(get_core),
                        _: dict = Depends(require_admin)):
    return await run_in_threadpool(geraete_update.updater(core, request.app.state).refresh, frisch)


@router.post("/geraet/jetzt")
async def device_now(request: Request, core: Core = Depends(get_core), admin: dict = Depends(require_admin)):
    worker = geraete_update.updater(core, request.app.state)
    try:
        result = await run_in_threadpool(worker.start, True)
    except geraete_update.DeviceUpdateError as exc:
        raise HTTPException(exc.status, str(exc)) from exc
    core.audit("device_update_requested", result.get("zustand", ""), admin, client_ip(request))
    return result


@router.post("/geraet/modus")
async def device_mode(body: ModeBody, request: Request, core: Core = Depends(get_core),
                      admin: dict = Depends(require_admin)):
    worker = geraete_update.updater(core, request.app.state)
    try:
        result = await run_in_threadpool(worker.set_mode, body.modus)
    except geraete_update.DeviceUpdateError as exc:
        raise HTTPException(exc.status, str(exc)) from exc
    core.audit("device_update_mode", body.modus, admin, client_ip(request))
    return result
