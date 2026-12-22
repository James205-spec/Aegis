"""Backups to an external disk (aegis/sicherung.py).

  GET  /api/sicherung                    state (on a paired Mac/PC: the server's)
  POST /api/sicherung/einrichten         {"ziel": "/mnt/…"} → backup code, shown once
  POST /api/sicherung/einstellungen      {"an": true, "stunde": 3}
  POST /api/sicherung/start              {"art": "sicherung" | "probe"}
  POST /api/sicherung/code/pruefen       does the written-down code still fit?
  POST /api/sicherung/code/neu           new code for all backups from now on (admin password)
  GET  /api/sicherung/gefunden           backups on the connected disks (administrators, or before the first account)
  POST /api/sicherung/wiederherstellen   {"ordner", "code", "passwort"}
"""
from __future__ import annotations

from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.concurrency import run_in_threadpool
from pydantic import BaseModel, Field

from .. import sicherung
from ..core import Core
from ..db import now
from ..deps import client_ip, get_core, optional_user, require_admin
from ..security import verify_password
from ..sicherung import BackupError

router = APIRouter(prefix="/api/sicherung", tags=["backups"])
MAX_ATTEMPTS, LOCK_SECONDS = 5, 900


class SetupIn(BaseModel):
    ziel: str = Field(max_length=1000)
    code: str = Field("", max_length=60)


class OptionsIn(BaseModel):
    an: bool | None = None
    stunde: int | None = Field(None, ge=0, le=23)


class StartIn(BaseModel):
    art: str


class CodeIn(BaseModel):
    code: str = Field(max_length=60)


class PasswordIn(BaseModel):
    passwort: str = Field("", max_length=256)


class RestoreIn(BaseModel):
    ordner: str = Field(max_length=1000)
    code: str = Field(max_length=60)
    passwort: str = Field("", max_length=256)


def _fail(exc: BackupError) -> HTTPException:
    return HTTPException(exc.status, str(exc))


def _own(core: Core) -> sicherung.BackupService:
    if core.sync.is_client():
        raise HTTPException(409, "Dieses Gerät ist mit einem Server gekoppelt – gesichert wird dort.")
    return sicherung.backups(core)


def _confirm(core: Core, admin: dict, password: str, request: Request) -> None:
    key = f"sicherung:{admin['id']}"
    since = now() - LOCK_SECONDS
    if core.db.val("SELECT count(*) FROM login_attempts WHERE key = ? AND ts >= ?", (key, since)) >= MAX_ATTEMPTS:
        raise HTTPException(429, "Zu viele Fehlversuche. Bitte in 15 Minuten erneut versuchen.")
    if not verify_password(admin["password_hash"], password):
        core.db.x("INSERT INTO login_attempts(key, ts) VALUES(?,?)", (key, now()))
        core.audit("backup_password_wrong", "", admin, client_ip(request))
        raise HTTPException(403, "Das Passwort stimmt nicht.")
    core.db.x("DELETE FROM login_attempts WHERE key = ?", (key,))


def _empty(core: Core) -> bool:
    return core.db.val("SELECT count(*) FROM users") == 0


@router.get("")
async def overview(core: Core = Depends(get_core), _: dict = Depends(require_admin)):
    return await run_in_threadpool(sicherung.overview, core)


@router.post("/einrichten")
async def setup(body: SetupIn, request: Request, core: Core = Depends(get_core), admin: dict = Depends(require_admin)):
    try:
        result = await run_in_threadpool(_own(core).setup, body.ziel, body.code)
    except BackupError as exc:
        raise _fail(exc) from exc
    core.audit("backup_configured", body.ziel, admin, client_ip(request))
    return {"ort": "hier", **result}


@router.post("/einstellungen")
async def options(body: OptionsIn, request: Request, core: Core = Depends(get_core), admin: dict = Depends(require_admin)):
    try:
        result = await run_in_threadpool(lambda: _own(core).configure(on=body.an, hour=body.stunde))
    except BackupError as exc:
        raise _fail(exc) from exc
    core.audit("backup_configured", "", admin, client_ip(request))
    return {"ort": "hier", **result}


@router.post("/start")
async def start(body: StartIn, request: Request, core: Core = Depends(get_core), admin: dict = Depends(require_admin)):
    try:
        result = await run_in_threadpool(sicherung.start, core, body.art)
    except BackupError as exc:
        raise _fail(exc) from exc
    core.audit("backup_started", body.art, admin, client_ip(request))
    return result


@router.post("/code/pruefen")
async def check_code(body: CodeIn, core: Core = Depends(get_core), _: dict = Depends(require_admin)):
    try:
        return {"passt": await run_in_threadpool(_own(core).check_code, body.code)}
    except BackupError as exc:
        raise _fail(exc) from exc


@router.post("/code/neu")
async def new_code(body: PasswordIn, request: Request, core: Core = Depends(get_core), admin: dict = Depends(require_admin)):
    service = _own(core)
    _confirm(core, admin, body.passwort, request)
    try:
        result = await run_in_threadpool(service.new_code)
    except BackupError as exc:
        raise _fail(exc) from exc
    core.audit("backup_code_changed", "", admin, client_ip(request))
    return {"ort": "hier", **result}


@router.get("/gefunden")
async def found(request: Request, ordner: str = "", core: Core = Depends(get_core), user: dict | None = Depends(optional_user)):
    admin = bool(user and user["role"] == "admin")
    if not admin and not _empty(core):
        raise HTTPException(401, "Nicht angemeldet.")
    root = None
    if ordner:
        # Before the first account anyone in the network could ask – then only the connected disks, except in the app
        if not admin and not core.config.desktop_token:
            raise HTTPException(403, "Vor der Ersteinrichtung werden nur angeschlossene Festplatten durchsucht.")
        root = Path(ordner)
        if not root.is_absolute() or not root.is_dir():
            raise HTTPException(404, "Diesen Ordner gibt es nicht.")
    return {"sicherungen": (await run_in_threadpool(sicherung.found_backups, root))[:200]}


@router.post("/wiederherstellen")
async def restore(body: RestoreIn, request: Request, core: Core = Depends(get_core), user: dict | None = Depends(optional_user)):
    empty = _empty(core)
    service = _own(core)
    if not empty:
        if not user or user["role"] != "admin":
            raise HTTPException(401 if not user else 403, "Nur Administratoren können eine Sicherung einspielen.")
        _confirm(core, user, body.passwort, request)
    try:
        return await run_in_threadpool(lambda: service.restore(body.ordner, body.code, replace=not empty))
    except BackupError as exc:
        raise _fail(exc) from exc
