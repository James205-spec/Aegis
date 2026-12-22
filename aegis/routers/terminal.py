"""Terminal (aegis/terminal): Shell-Sitzungen, ``run``-Befehle, gespeicherte SSH-Server."""
from __future__ import annotations

import asyncio
import json
import platform
import shlex
import socket

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel

from ..core import Core
from ..db import now
from ..deps import COOKIE, client_ip, current_user, get_core, optional_user, require_admin
from ..security import token_hash, verify_password
from .. import servertext
from ..terminal import befehle, hosts, sessions
from ..terminal.sessions import TerminalError

router = APIRouter(prefix="/api/terminal", tags=["terminal"])
MAX_ATTEMPTS = 5
LOCK_SECONDS = 15 * 60
TOKEN_HEADER = "x-aegis-terminal"


def _fail(exc: Exception, code: int = 400) -> HTTPException:
    return HTTPException(code, str(exc))


def _session_key(request: Request) -> str:
    return token_hash(request.cookies.get(COOKIE) or "")


def shell_user(request: Request, user: dict = Depends(current_user), core: Core = Depends(get_core)) -> dict:
    """Admin mit freigegebener Shell, der das Terminal in dieser Anmeldung entsperrt hat."""
    if not sessions.shell_allowed(core, user):
        raise HTTPException(403, "Die Shell ist nur für Administratoren freigegeben.")
    if not sessions.unlocked(core, _session_key(request)):
        raise HTTPException(423, "Terminal gesperrt – bitte mit dem Anmeldepasswort entsperren.")
    return user


@router.get("")
def overview(request: Request, user: dict = Depends(current_user), core: Core = Depends(get_core)):
    shell = sessions.shell_allowed(core, user)
    unlocked = shell and sessions.unlocked(core, _session_key(request))
    return {
        "shell": shell, "admin": user["role"] == "admin", "shell_enabled": core.get("terminal_shell") != "aus",
        "unlocked": unlocked, "mode": sessions.available_mode() if shell else "konsole",
        "device": {"name": socket.gethostname(), "system": f"{platform.system()} {platform.release()}",
                   "machine": platform.machine()},
        "sessions": [s.out() for s in sessions.list_for(core, user)] if unlocked else [],
        "hosts": hosts.list_hosts(core, user) if shell else [],
        "public_key": hosts.public_key(core) if unlocked else "",
        "help": [{"usage": u, "text": t, "example": e} for u, t, e in befehle.HELP],
    }


class UnlockBody(BaseModel):
    password: str


@router.post("/entsperren")
def unlock(body: UnlockBody, request: Request, user: dict = Depends(current_user), core: Core = Depends(get_core)):
    if not sessions.shell_allowed(core, user):
        raise HTTPException(403, "Die Shell ist nur für Administratoren freigegeben.")
    key = f"terminal:{user['id']}"
    since = now() - LOCK_SECONDS
    core.db.x("DELETE FROM login_attempts WHERE ts < ?", (since,))
    if core.db.val("SELECT count(*) FROM login_attempts WHERE key = ? AND ts >= ?", (key, since)) >= MAX_ATTEMPTS:
        raise HTTPException(429, "Zu viele Fehlversuche. Bitte in 15 Minuten erneut versuchen.")
    if not verify_password(user["password_hash"], body.password):
        core.db.x("INSERT INTO login_attempts(key, ts) VALUES(?,?)", (key, now()))
        core.audit("terminal_unlock_failed", "", user, client_ip(request))
        raise HTTPException(403, "Das Passwort stimmt nicht.")  # 401 hieße „abgemeldet“
    core.db.x("DELETE FROM login_attempts WHERE key = ?", (key,))
    until = sessions.unlock(core, _session_key(request))
    core.audit("terminal_unlock", "", user, client_ip(request))
    return {"ok": True, "until": until}


@router.post("/sperren")
def lock(request: Request, user: dict = Depends(current_user), core: Core = Depends(get_core)):
    sessions.lock(core, _session_key(request))
    return {"ok": True}


class SettingsBody(BaseModel):
    shell: bool


@router.put("/einstellungen")
def settings(body: SettingsBody, user: dict = Depends(require_admin), core: Core = Depends(get_core)):
    core.set("terminal_shell", "an" if body.shell else "aus", user["id"])
    core.audit("terminal_settings", f"Shell {'an' if body.shell else 'aus'}", user)
    if not body.shell:
        sessions.close_all(core)
    return {"ok": True, "shell_enabled": body.shell}


# --- Sitzungen -----------------------------------------------------------------------------------------------------
class SessionBody(BaseModel):
    cols: int = 100
    rows: int = 30
    host_id: str = ""
    action: str = "shell"  # shell | ssh | schluessel


@router.get("/sitzungen")
def list_sessions(user: dict = Depends(shell_user), core: Core = Depends(get_core)):
    return [s.out() for s in sessions.list_for(core, user)]


@router.post("/sitzungen")
async def create_session(body: SessionBody, user: dict = Depends(shell_user), core: Core = Depends(get_core)):
    try:
        hosts.write_ssh_config(core, user)
        if body.action in ("ssh", "schluessel"):
            host = hosts.get_host(core, user, body.host_id)
            argv = hosts.ssh_argv(core, user, host) if body.action == "ssh" else hosts.copy_key_argv(core, user, host)
            label = host["name"] if body.action == "ssh" else f"Schlüssel → {host['name']}"
            session = sessions.spawn(core, user, kind="ssh" if body.action == "ssh" else "befehl", argv=argv,
                                     label=label, cols=body.cols, rows=body.rows, host_id=host["id"])
            hosts.touch(core, host["id"])
        else:
            name = socket.gethostname() or "Shell"
            shells = sum(1 for s in sessions.list_for(core, user) if s.kind == "shell" and s.ended_at is None)
            session = sessions.spawn(core, user, kind="shell", label=f"{name} {shells + 1}" if shells else name,
                                     cols=body.cols, rows=body.rows)
    except TerminalError as exc:
        raise _fail(exc) from exc
    return session.out()


def _session(core: Core, user: dict, session_id: str) -> sessions.Session:
    try:
        return sessions.get(core, user, session_id)
    except TerminalError as exc:
        raise _fail(exc, 404) from exc


@router.get("/sitzungen/{session_id}/ausgabe")
async def output(session_id: str, ab: int = 0, user: dict = Depends(shell_user), core: Core = Depends(get_core)):
    """Ausgabe als NDJSON-Strom ab Stelle ``ab``: ``{"o": text, "n": stelle}``, am Ende ``{"exit": code}``."""
    session = _session(core, user, session_id)

    async def stream():
        offset = max(0, ab)
        session.attached += 1
        try:
            if offset < session.end - sessions.MAX_BUFFER or offset > session.end:
                offset = 0
            while True:
                end, text = session.read_from(offset)
                if text:
                    offset = end
                    yield json.dumps({"o": text, "n": end}, ensure_ascii=False) + "\n"
                elif session.ended_at is not None:
                    yield json.dumps({"exit": session.exit_code, "n": offset}) + "\n"
                    return
                else:
                    yield "{}\n"  # Lebenszeichen (Proxys schließen stille Verbindungen)
                session.seen_at = now()
                await session.wait(offset, 15)
                await asyncio.sleep(0.003)  # kleine Bündelung: viele Mini-Häppchen ergeben eine Zeile, Tippen bleibt sofort
        finally:
            session.attached -= 1
            session.seen_at = now()

    return StreamingResponse(stream(), media_type="application/x-ndjson",
                             headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"})


class InputBody(BaseModel):
    data: str


@router.post("/sitzungen/{session_id}/eingabe")
def send_input(session_id: str, body: InputBody, user: dict = Depends(shell_user), core: Core = Depends(get_core)):
    session = _session(core, user, session_id)
    if len(body.data) > sessions.MAX_INPUT:
        raise HTTPException(413, "Zu viel auf einmal eingefügt.")
    try:
        session.write(body.data)
    except (TerminalError, OSError) as exc:
        raise _fail(exc, 409) from exc
    return {"ok": True}


class SizeBody(BaseModel):
    cols: int
    rows: int


@router.post("/sitzungen/{session_id}/groesse")
def resize(session_id: str, body: SizeBody, user: dict = Depends(shell_user), core: Core = Depends(get_core)):
    session = _session(core, user, session_id)
    session.resize(max(20, min(body.cols, 400)), max(5, min(body.rows, 200)))
    return {"ok": True}


@router.delete("/sitzungen/{session_id}")
def close_session(session_id: str, user: dict = Depends(shell_user), core: Core = Depends(get_core)):
    session = _session(core, user, session_id)
    session.close()
    sessions.registry(core).pop(session.id, None)  # der Prozess endet im Hintergrund (SIGHUP, notfalls SIGKILL)
    return {"ok": True}


# --- run -----------------------------------------------------------------------------------------------------------
class RunBody(BaseModel):
    line: str = ""
    args: list[str] | None = None
    cols: int = 80


@router.post("/run")
async def run_command(request: Request, core: Core = Depends(get_core), user: dict | None = Depends(optional_user)):
    """``run …`` – aus der Shell (``bin/run``: Schlüssel der Sitzung, Argumente durch \\x1f getrennt) oder aus der
    Ægis-Konsole der Oberfläche (angemeldet, JSON ``{line}``). Antwort: farbiger Text, Stück für Stück."""
    token = request.headers.get(TOKEN_HEADER) or ""
    cols = 80
    if token:
        session = sessions.by_token(core, token)
        if not session:
            raise HTTPException(401, "Unbekannte Terminal-Sitzung.")
        user = core.user_by_id(session.user_id)
        if not user or not user.get("active"):
            raise HTTPException(401, "Nicht angemeldet.")
        raw = (await request.body()).decode("utf-8", "replace")
        args = [a for a in raw.split("\x1f")]
        if args and args[-1] == "":
            args.pop()
        try:
            cols = int(request.headers.get("x-aegis-cols") or 80)
        except ValueError:
            cols = 80
    else:
        if user is None:
            raise HTTPException(401, "Nicht angemeldet.")
        try:
            body = RunBody(**json.loads(await request.body() or b"{}"))
        except (ValueError, TypeError) as exc:
            raise HTTPException(400, "Ungültiger Befehl.") from exc
        if body.args is not None:
            args = body.args
        else:
            try:
                args = shlex.split(body.line)
            except ValueError as exc:
                raise HTTPException(400, f"Befehl nicht lesbar: {exc}") from exc
        cols = body.cols
    if len(args) > 64 or sum(len(a) for a in args) > 4000:
        raise HTTPException(413, "Befehl zu lang.")

    lang = servertext.user_language(core, user)  # `run` in the shell sends no language header: the account's choice

    async def stream():
        with servertext.using(lang):
            async for chunk in befehle.run(core, user, args, cols):
                yield chunk.encode("utf-8")

    return StreamingResponse(stream(), media_type="application/octet-stream",
                             headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"})


# --- Server --------------------------------------------------------------------------------------------------------
class HostBody(BaseModel):
    name: str
    host: str
    port: int = 22
    username: str = ""
    note: str = ""
    password: str | None = None  # wird verschlüsselt gespeichert und nie zurückgegeben
    forget_password: bool = False


@router.get("/server")
def list_hosts(user: dict = Depends(require_admin), core: Core = Depends(get_core)):
    return hosts.list_hosts(core, user)


@router.get("/server/status")
async def host_status(user: dict = Depends(require_admin), core: Core = Depends(get_core)):
    return await hosts.status(core, user)


@router.post("/server")
def add_host(body: HostBody, user: dict = Depends(require_admin), core: Core = Depends(get_core)):
    try:
        return hosts.add_host(core, user, body.model_dump())
    except TerminalError as exc:
        raise _fail(exc) from exc


@router.put("/server/{host_id}")
def update_host(host_id: str, body: HostBody, user: dict = Depends(require_admin), core: Core = Depends(get_core)):
    try:
        return hosts.update_host(core, user, host_id, body.model_dump())
    except TerminalError as exc:
        raise _fail(exc) from exc


@router.delete("/server/{host_id}")
def remove_host(host_id: str, user: dict = Depends(require_admin), core: Core = Depends(get_core)):
    try:
        hosts.remove_host(core, user, host_id)
    except TerminalError as exc:
        raise _fail(exc, 404) from exc
    return {"ok": True}


@router.post("/schluessel")
def make_key(user: dict = Depends(shell_user), core: Core = Depends(get_core)):
    try:
        return {"public_key": hosts.keygen(core, user)}
    except TerminalError as exc:
        raise _fail(exc) from exc
