"""FastAPI-Abhängigkeiten: Kern, angemeldeter Nutzer, Rollenprüfung."""
from __future__ import annotations

from fastapi import Depends, HTTPException, Request

from .core import Core
from .db import now
from .security import role_at_least, token_hash

COOKIE = "aegis_session"


def get_core(request: Request) -> Core:
    return request.app.state.core


def client_ip(request: Request) -> str:
    return request.client.host if request.client else ""


def optional_user(request: Request, core: Core = Depends(get_core)) -> dict | None:
    token = request.cookies.get(COOKIE)
    if not token:
        return None
    row = core.db.one(
        "SELECT u.*, s.expires_at AS session_expires FROM sessions s "
        "JOIN users u ON u.id = s.user_id WHERE s.token_hash = ?",
        (token_hash(token),),
    )
    if not row or row["session_expires"] < now() or not row["active"]:
        return None
    return row


def current_user(user: dict | None = Depends(optional_user)) -> dict:
    if user is None:
        raise HTTPException(401, "Nicht angemeldet.")
    return user


def require(minimum: str):
    """Abhängigkeit, die mindestens die angegebene Rolle verlangt."""

    def dep(user: dict = Depends(current_user)) -> dict:
        if not role_at_least(user["role"], minimum):
            raise HTTPException(403, "Dafür fehlt die Berechtigung.")
        return user

    return dep


require_admin = require("admin")
require_manager = require("manager")
