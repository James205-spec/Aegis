"""Server-Adresse und Umzug: Daten von der Mac-App (oder einem anderen Ægis) auf einen zentralen Server übertragen."""
from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.concurrency import run_in_threadpool
from pydantic import BaseModel, Field

from .. import __version__
from ..core import Core
from ..deps import client_ip, get_core, require_admin
from ..migration import MAX_ENVELOPE, MigrationError, Pusher, Receiver, summary

router = APIRouter(prefix="/api", tags=["umzug"])


def _pusher(request: Request) -> Pusher:
    state = request.app.state
    if getattr(state, "umzug_pusher", None) is None:
        state.umzug_pusher = Pusher(state.core)
    return state.umzug_pusher


def _receiver(request: Request) -> Receiver:
    state = request.app.state
    if getattr(state, "umzug_receiver", None) is None:
        state.umzug_receiver = Receiver(state.core)
    return state.umzug_receiver


def _fail(exc: MigrationError) -> HTTPException:
    return HTTPException(exc.status, str(exc))


@router.get("/server-info")
def server_info(request: Request, core: Core = Depends(get_core)):
    """Öffentlich und bewusst knapp: Damit prüfen Mac-App und Handy beim Eintragen einer Server-Adresse,
    ob dort wirklich ein Ægis läuft."""
    return {
        "app": "aegis",
        "version": __version__,
        "name": core.get("company_name"),
        "mode": "desktop" if core.config.desktop_token else "server",
        "setup_required": core.db.val("SELECT count(*) FROM users") == 0,
        "uebernahme_bereit": _receiver(request).ready(),
    }


# --- Quelle ------------------------------------------------------------------------------
class PushBody(BaseModel):
    address: str = Field(max_length=300)
    code: str = Field(max_length=60)
    sync: bool = False  # danach mit dem Server abgleichen (Mac rechnet weiter selbst)


@router.get("/migration")
def overview(request: Request, core: Core = Depends(get_core), _: dict = Depends(require_admin)):
    return {
        "mode": "desktop" if core.config.desktop_token else "server",
        "summary": summary(core),
        "push": _pusher(request).status(),
        "receive": {"ready": _receiver(request).ready()},
    }


@router.post("/migration/push")
def start_push(body: PushBody, request: Request, admin: dict = Depends(require_admin)):
    try:
        return _pusher(request).start(body.address, body.code, admin, pair=body.sync)
    except MigrationError as exc:
        raise _fail(exc) from exc


@router.get("/migration/push")
def push_status(request: Request, _: dict = Depends(require_admin)):
    return _pusher(request).status()


# --- Ziel (ohne Anmeldung: geschützt durch den Übernahme-Code) -----------------------------------
@router.post("/migration/import")
async def import_start(request: Request):
    if int(request.headers.get("content-length") or 0) > MAX_ENVELOPE:
        raise HTTPException(413, "Der Umschlag ist zu groß.")
    try:
        body = await request.json()
    except ValueError as exc:
        raise HTTPException(400, "Der Umschlag ist unlesbar.") from exc
    try:
        return await run_in_threadpool(_receiver(request).start, body.get("envelope") if isinstance(body, dict) else None)
    except MigrationError as exc:
        raise _fail(exc) from exc


@router.put("/migration/import/{session}/files/{index}")
async def import_file(session: str, index: int, request: Request):
    receiver = _receiver(request)
    try:
        upload = receiver.upload(session, index)
        try:
            async for chunk in request.stream():
                upload.write(chunk)
        except MigrationError:
            raise
        except Exception as exc:  # Verbindung abgebrochen
            upload.abort()
            raise MigrationError("Die Übertragung wurde unterbrochen.") from exc
        upload.finish()
        receiver.mark_done(session, index)
    except MigrationError as exc:
        raise _fail(exc) from exc
    return {"ok": True, "bytes": upload.received}


@router.post("/migration/import/{session}/finish")
async def import_finish(session: str, request: Request, core: Core = Depends(get_core)):
    try:
        result = await run_in_threadpool(_receiver(request).finish, session, client_ip(request))
    except MigrationError as exc:
        raise _fail(exc) from exc
    # Übernommene Einstellungen (z. B. Telegram-Bot) gelten ab sofort
    if core.config.background and core.telegram is not None:
        await core.telegram.stop()
        await core.telegram.start()
    return result
