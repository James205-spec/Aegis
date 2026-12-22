"""Nutzerverwaltung (Admins) und Kollegenliste (alle)."""
from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel

from ..core import Core, public_user
from ..deps import client_ip, current_user, get_core, require_admin
from ..security import ROLES, hash_password, validate_email, validate_password
from .auth import create_user

router = APIRouter(prefix="/api", tags=["users"])


class UserCreate(BaseModel):
    name: str
    email: str
    password: str
    role: str = "mitarbeiter"
    department: str = ""


class UserUpdate(BaseModel):
    name: str | None = None
    email: str | None = None
    role: str | None = None
    department: str | None = None
    active: bool | None = None
    password: str | None = None


def _active_admins(core: Core) -> int:
    return core.db.val("SELECT count(*) FROM users WHERE role = 'admin' AND active = 1")


@router.get("/roles")
def roles(_: dict = Depends(current_user)):
    return [{"id": key, "label": label} for key, label in ROLES.items()]


@router.get("/colleagues")
def colleagues(_: dict = Depends(current_user), core: Core = Depends(get_core)):
    """Reduzierte Liste aller aktiven Kolleginnen und Kollegen (für Todo-Zuweisungen)."""
    rows = core.db.q("SELECT id, name, email, role, department FROM users WHERE active = 1 ORDER BY name")
    return rows


@router.get("/users")
def list_users(_: dict = Depends(require_admin), core: Core = Depends(get_core)):
    return [public_user(u) for u in core.db.q("SELECT * FROM users ORDER BY active DESC, name")]


@router.post("/users")
def add_user(body: UserCreate, request: Request, admin: dict = Depends(require_admin),
             core: Core = Depends(get_core)):
    if body.role not in ROLES:
        raise HTTPException(422, "Unbekannte Rolle.")
    user = create_user(core, body.name, body.email, body.password, body.role, body.department)
    core.audit("user_created", f"{user['email']} ({user['role']})", admin, client_ip(request))
    return public_user(user)


@router.patch("/users/{user_id}")
def update_user(user_id: int, body: UserUpdate, request: Request, admin: dict = Depends(require_admin),
                core: Core = Depends(get_core)):
    user = core.user_by_id(user_id)
    if not user:
        raise HTTPException(404, "Konto nicht gefunden.")
    changes: dict[str, object] = {}
    if body.name is not None:
        if not body.name.strip():
            raise HTTPException(422, "Bitte einen Namen angeben.")
        changes["name"] = body.name.strip()
    if body.email is not None and body.email.strip().lower() != user["email"]:
        email = body.email.strip().lower()
        if not validate_email(email):
            raise HTTPException(422, "Bitte eine gültige E-Mail-Adresse angeben.")
        if core.db.one("SELECT id FROM users WHERE email = ? AND id != ?", (email, user_id)):
            raise HTTPException(409, "Für diese E-Mail-Adresse gibt es bereits ein Konto.")
        changes["email"] = email
    if body.department is not None:
        changes["department"] = body.department.strip()
    if body.role is not None and body.role != user["role"]:
        if body.role not in ROLES:
            raise HTTPException(422, "Unbekannte Rolle.")
        if user["role"] == "admin" and user["active"] and _active_admins(core) <= 1:
            raise HTTPException(409, "Das letzte Administrator-Konto kann nicht herabgestuft werden.")
        changes["role"] = body.role
    if body.active is not None and bool(body.active) != bool(user["active"]):
        if not body.active and user["role"] == "admin" and _active_admins(core) <= 1:
            raise HTTPException(409, "Das letzte Administrator-Konto kann nicht deaktiviert werden.")
        changes["active"] = 1 if body.active else 0
    if body.password:
        problem = validate_password(body.password)
        if problem:
            raise HTTPException(422, problem)
        changes["password_hash"] = hash_password(body.password)
    if changes:
        cols = ", ".join(f"{k} = ?" for k in changes)
        core.db.x(f"UPDATE users SET {cols} WHERE id = ?", (*changes.values(), user_id))
        if "password_hash" in changes or changes.get("active") == 0:
            core.db.x("DELETE FROM sessions WHERE user_id = ?", (user_id,))
        detail = ", ".join(k for k in changes if k != "password_hash")
        if "password_hash" in changes:
            detail = (detail + ", " if detail else "") + "Passwort zurückgesetzt"
        core.audit("user_updated", f"{user['email']}: {detail}", admin, client_ip(request))
    return public_user(core.user_by_id(user_id))
