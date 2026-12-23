"""Anmeldung, Ersteinrichtung, Profil."""
from __future__ import annotations

import secrets

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel, Field

from .. import attempts, einrichtung, farbwelt, navigation, sprache, winter
from ..core import Core, public_user
from ..db import now
from ..deps import COOKIE, client_ip, current_user, get_core, optional_user
from ..security import (
    MAX_PASSWORD_INPUT, hash_password, needs_rehash, new_token, token_hash, validate_email,
    validate_password, verify_password,
)

router = APIRouter(prefix="/api", tags=["auth"])

class Credentials(BaseModel):
    email: str = Field(max_length=254)
    password: str = Field(max_length=MAX_PASSWORD_INPUT)


class NewAccount(BaseModel):
    name: str = Field(max_length=200)
    email: str = Field(max_length=300)
    password: str = Field(max_length=MAX_PASSWORD_INPUT)


class FirstAccount(NewAccount):
    code: str = Field(default="", max_length=60)


class ProfileUpdate(BaseModel):
    name: str | None = None
    department: str | None = None


class PasswordChange(BaseModel):
    current_password: str = Field(max_length=MAX_PASSWORD_INPUT)
    new_password: str = Field(max_length=MAX_PASSWORD_INPUT)


def _start_session(core: Core, user: dict, request: Request, response: Response) -> None:
    token = new_token()
    ttl = core.config.session_days * 86400
    core.db.x(
        "INSERT INTO sessions(token_hash, user_id, created_at, expires_at, ip, user_agent) VALUES(?,?,?,?,?,?)",
        (token_hash(token), user["id"], now(), now() + ttl, client_ip(request),
         request.headers.get("user-agent", "")[:200]),
    )
    core.db.x("UPDATE users SET last_login_at = ? WHERE id = ?", (now(), user["id"]))
    core.db.x("DELETE FROM sessions WHERE expires_at < ?", (now(),))
    response.set_cookie(
        COOKIE, token, max_age=ttl, httponly=True, samesite="lax",
        secure=core.config.secure_cookies, path="/",
    )


def create_user(core: Core, name: str, email: str, password: str, role: str, department: str = "") -> dict:
    name, email = name.strip(), email.strip().lower()
    if not name:
        raise HTTPException(422, "Bitte einen Namen angeben.")
    if not validate_email(email):
        raise HTTPException(422, "Bitte eine gültige E-Mail-Adresse angeben.")
    problem = validate_password(password)
    if problem:
        raise HTTPException(422, problem)
    if core.db.one("SELECT id FROM users WHERE email = ?", (email,)):
        raise HTTPException(409, "Für diese E-Mail-Adresse gibt es bereits ein Konto.")
    user_id = core.db.x(
        "INSERT INTO users(email, name, password_hash, role, department, created_at) VALUES(?,?,?,?,?,?)",
        (email, name, hash_password(password), role, department.strip(), now()),
    )
    return core.user_by_id(user_id)


@router.get("/auth/status")
def status(core: Core = Depends(get_core), user: dict | None = Depends(optional_user)):
    fresh = core.db.val("SELECT count(*) FROM users") == 0
    return {
        "setup_required": fresh,
        "setup_code": fresh and bool(core.config.setup_code),
        "allow_registration": core.get_bool("allow_registration"),
        "company_name": core.get("company_name"),
        "user": public_user(user) if user else None,
        "features": navigation.features(core, user),
        "farbwelt": farbwelt.get(core, user) if user else farbwelt.DEFAULT,
        "sprache": sprache.get(core, user) if user else sprache.AUTO,
        "winter": winter.status(core, user),
    }


@router.post("/auth/setup")
def setup(body: FirstAccount, request: Request, response: Response, core: Core = Depends(get_core)):
    """Legt beim allerersten Start das Administrator-Konto an."""
    with core.db.tx():
        if core.db.val("SELECT count(*) FROM users") != 0:
            raise HTTPException(409, "Ægis ist bereits eingerichtet.")
        try:
            if not einrichtung.setup_code_ok(core, body.code):
                raise HTTPException(403, "Der Einrichtungs-Code stimmt nicht. Er steht am Ende der Installation.")
        except einrichtung.SetupError as exc:
            raise HTTPException(exc.status, str(exc)) from exc
        user = create_user(core, body.name, body.email, body.password, "admin")
        core.set("einrichtung", einrichtung.OPEN, user["id"])
    core.audit("setup", "Administrator-Konto angelegt", user, client_ip(request))
    _start_session(core, user, request, response)
    return public_user(user)


@router.post("/auth/register")
def register(body: NewAccount, request: Request, response: Response, core: Core = Depends(get_core)):
    if not core.get_bool("allow_registration"):
        raise HTTPException(403, "Die Selbstregistrierung ist deaktiviert.")
    if core.db.val("SELECT count(*) FROM users") == 0:
        raise HTTPException(409, "Bitte zuerst die Ersteinrichtung abschließen.")
    user = create_user(core, body.name, body.email, body.password, "mitarbeiter")
    core.audit("register", "", user, client_ip(request))
    _start_session(core, user, request, response)
    return public_user(user)


@router.post("/auth/login")
def login(body: Credentials, request: Request, response: Response, core: Core = Depends(get_core)):
    email = body.email.strip().lower()
    ip = client_ip(request)
    if not attempts.begin(core, f"mail:{email}"):
        raise HTTPException(429, attempts.MESSAGE)
    user = core.db.one("SELECT * FROM users WHERE email = ?", (email,))
    ok = verify_password(user["password_hash"] if user else None, body.password)
    if not ok or not user["active"]:
        core.audit("login_failed", email, None, ip)
        raise HTTPException(401, "E-Mail-Adresse oder Passwort ist falsch.")
    if needs_rehash(user["password_hash"]):
        core.db.x("UPDATE users SET password_hash = ? WHERE id = ?", (hash_password(body.password), user["id"]))
    attempts.succeeded(core, f"mail:{email}")
    _start_session(core, user, request, response)
    core.audit("login", "", user, ip)
    return public_user(user)


@router.post("/auth/logout")
def logout(request: Request, response: Response, core: Core = Depends(get_core)):
    token = request.cookies.get(COOKIE)
    if token:
        core.db.x("DELETE FROM sessions WHERE token_hash = ?", (token_hash(token),))
    response.delete_cookie(COOKIE, path="/")
    return {"ok": True}


@router.get("/me")
def me(user: dict = Depends(current_user)):
    return public_user(user)


@router.patch("/me")
def update_me(body: ProfileUpdate, user: dict = Depends(current_user), core: Core = Depends(get_core)):
    if body.name is not None:
        if not body.name.strip():
            raise HTTPException(422, "Bitte einen Namen angeben.")
        core.db.x("UPDATE users SET name = ? WHERE id = ?", (body.name.strip(), user["id"]))
    if body.department is not None:
        core.db.x("UPDATE users SET department = ? WHERE id = ?", (body.department.strip(), user["id"]))
    return public_user(core.user_by_id(user["id"]))


@router.post("/me/password")
def change_password(body: PasswordChange, request: Request, user: dict = Depends(current_user),
                    core: Core = Depends(get_core)):
    key = f"passwort:{user['id']}"
    if not attempts.begin(core, key):
        raise HTTPException(429, attempts.MESSAGE)
    if not verify_password(user["password_hash"], body.current_password):
        core.audit("password_change_failed", "", user, client_ip(request))
        raise HTTPException(403, "Das aktuelle Passwort ist falsch.")
    attempts.succeeded(core, key)
    problem = validate_password(body.new_password)
    if problem:
        raise HTTPException(422, problem)
    core.db.x("UPDATE users SET password_hash = ? WHERE id = ?", (hash_password(body.new_password), user["id"]))
    # Alle anderen Sitzungen beenden
    current = token_hash(request.cookies.get(COOKIE, ""))
    core.db.x("DELETE FROM sessions WHERE user_id = ? AND token_hash != ?", (user["id"], current))
    core.audit("password_changed", "", user, client_ip(request))
    return {"ok": True}


@router.post("/me/telegram-link")
def telegram_link(user: dict = Depends(current_user), core: Core = Depends(get_core)):
    """Erzeugt einen Einmal-Code, mit dem das Telegram-Konto verknüpft wird. Auf einem gekoppelten Gerät läuft der Bot
    auf dem Pi – dann erzeugt der Pi den Code (Codes reisen bewusst nicht mit dem Abgleich)."""
    if core.sync is not None and core.sync.is_client():
        from ..sync import SyncError

        try:
            return core.sync.remote("POST", "/api/sync/telegram-link", {"email": user["email"]})
        except SyncError as exc:
            raise HTTPException(exc.status if exc.status != 404 else 409,
                                "Der Telegram-Bot läuft auf dem Pi. " + str(exc)) from exc
    code = "".join(secrets.choice("ABCDEFGHJKLMNPQRSTUVWXYZ23456789") for _ in range(8))
    core.db.x("DELETE FROM telegram_links WHERE user_id = ? OR expires_at < ?", (user["id"], now()))
    core.db.x("INSERT INTO telegram_links(code, user_id, expires_at) VALUES(?,?,?)", (code, user["id"], now() + 900))
    bot = core.telegram.username if core.telegram is not None else ""
    return {"code": code, "bot_username": bot, "expires_in": 900}


@router.delete("/me/telegram")
def telegram_unlink(user: dict = Depends(current_user), core: Core = Depends(get_core)):
    core.db.x("UPDATE users SET telegram_chat_id = NULL, telegram_username = NULL WHERE id = ?", (user["id"],))
    return {"ok": True}


@router.get("/notifications")
def notifications(user: dict = Depends(current_user), core: Core = Depends(get_core)):
    rows = core.db.q(
        "SELECT id, text, link, read, created_at FROM notifications WHERE user_id = ? ORDER BY id DESC LIMIT 30",
        (user["id"],),
    )
    return {"items": rows, "unread": sum(1 for r in rows if not r["read"])}


@router.post("/notifications/read")
def notifications_read(user: dict = Depends(current_user), core: Core = Depends(get_core)):
    core.db.x("UPDATE notifications SET read = 1 WHERE user_id = ?", (user["id"],))
    return {"ok": True}
