"""„Localhost“ für Projekte: die App aus dem Projektordner in Ægis starten und testen (2026-11-22).

* **Statisch** (nur HTML/CSS/JS): Ægis liefert die Dateien direkt aus dem Projektordner aus – kein Prozess.
* **Mit Server** (``server.py``, ``app.py``, ``server.js``, ``npm start`` oder ein eigener Startbefehl): Ægis schreibt
  die Dateien in einen temporären Ordner, startet den Server auf einem freien Port nur auf 127.0.0.1 (Umgebungsvariable
  ``PORT``) und reicht Anfragen durch.

Beides läuft unter einer signierten, ablaufenden Adresse (``/api/team/live/<projekt>/<ablauf>/<signatur>/…``) mit
``Content-Security-Policy: sandbox`` – die App läuft in einem fremden Ursprung und kommt nicht an die Anmeldung von
Ægis. In HTML-Seiten werden absolute Pfade („/api/…“, „/style.css“) auf den Projektpfad umgebogen (auch für
``fetch``), damit Apps ohne Anpassung laufen.

Der Server läuft ohne Schlüssel von Ægis (leere Umgebung), mit Speichergrenze, unter Linux in der Sandbox
(``aegis/sandbox.py``: kein Zugriff auf die Daten von Ægis) und hört nach 30 Minuten ohne Zugriff von selbst auf. Projekte
von Nutzern ohne Administratorrechte dürfen dabei nur auf ihrem Port hören, nicht ins Netz; ohne vollständige Sandbox
starten für sie nur statische Seiten. Administratoren können Testserver in den Einstellungen abschalten (``team_live_servers``).
"""
from __future__ import annotations

import asyncio
import collections
import hashlib
import hmac
import json
import logging
import os
import re
import shlex
import shutil
import socket
import sys
import tempfile
import time
from dataclasses import dataclass, field
from typing import TYPE_CHECKING

from .. import sandbox
from . import code

if TYPE_CHECKING:
    from ..core import Core

log = logging.getLogger("aegis.team.live")

IDLE_SECONDS = 30 * 60
START_WAIT = 25.0
URL_SECONDS = 6 * 3600
LIVE_CSP = ("sandbox allow-scripts allow-forms allow-modals allow-popups allow-downloads; default-src 'self' data: "
            "blob: 'unsafe-inline' 'unsafe-eval' https:; connect-src 'self' https: wss:; frame-ancestors 'self'")
_HOP = {"connection", "keep-alive", "proxy-authenticate", "proxy-authorization", "te", "trailers",
        "transfer-encoding", "upgrade", "content-length", "content-encoding", "host"}


@dataclass
class Server:
    project_id: str
    command: str
    port: int
    folder: str
    proc: asyncio.subprocess.Process | None = None
    started_at: float = field(default_factory=time.time)
    last_used: float = field(default_factory=time.time)
    log: collections.deque = field(default_factory=lambda: collections.deque(maxlen=300))
    error: str = ""


SERVERS: dict[str, Server] = {}


def allowed(core: "Core") -> bool:
    return core.get_bool("team_live_servers")


# --- Startbefehl erkennen ---------------------------------------------------------------------------------------------
def detect(core: "Core", project: dict) -> dict:
    """Wie startet die App? ``{"mode": "server"|"static"|"none", "command": …, "why": …}``"""
    if project.get("command"):
        return {"mode": "server", "command": project["command"], "why": "eigener Startbefehl"}
    workspace = code.workspace_for_project(project["id"])
    files = {f["path"]: f for f in code.listing(core, workspace)}

    def text(path: str) -> str:
        try:
            return code.read_text(core, workspace, path)[:60000]
        except code.CodeError:
            return ""

    if "package.json" in files:
        try:
            pkg = json.loads(text("package.json") or "{}")
        except ValueError:
            pkg = {}
        scripts = pkg.get("scripts") or {}
        for name in ("start", "dev", "serve"):
            if scripts.get(name):
                return {"mode": "server", "command": f"npm run {name}", "why": f"package.json → {name}",
                        "install": bool(pkg.get("dependencies") or pkg.get("devDependencies"))}
    for path in ("server.js", "app.js", "index.js", "main.js", "server.mjs", "app.mjs"):
        if path in files and re.search(r"\.listen\(|createServer|express\(", text(path)):
            return {"mode": "server", "command": f"node {path}", "why": f"{path} startet einen Server"}
    for path in ("server.py", "app.py", "main.py", "run.py", "manage.py"):
        if path in files and re.search(r"http\.server|flask|fastapi|uvicorn|aiohttp|bottle|serve_forever|socketserver",
                                       text(path), re.IGNORECASE):
            return {"mode": "server", "command": f"python {path}", "why": f"{path} startet einen Server"}
    if any(p.lower() in ("index.html", "index.htm") for p in files):
        return {"mode": "static", "command": "", "why": "index.html – wird direkt ausgeliefert"}
    if any(p.lower().endswith((".html", ".htm")) for p in files):
        return {"mode": "static", "command": "", "why": "HTML-Dateien – werden direkt ausgeliefert"}
    return {"mode": "none", "command": "", "why": "Weder index.html noch ein Server im Projekt."}


# --- Adresse ----------------------------------------------------------------------------------------------------------
def _secret(core: "Core") -> bytes:
    return code._secret(core)  # noqa: SLF001 – dasselbe Geheimnis wie die Code-Vorschau


def sign(core: "Core", project_id: str, expires: int) -> str:
    return hmac.new(_secret(core), f"live:{project_id}:{expires}".encode(), hashlib.sha256).hexdigest()[:32]


def check(core: "Core", project_id: str, expires: int, signature: str) -> bool:
    return expires >= time.time() and hmac.compare_digest(sign(core, project_id, expires), signature or "")


def prefix(core: "Core", project_id: str) -> str:
    expires = int(time.time()) + URL_SECONDS
    return f"/api/team/live/{project_id}/{expires}/{sign(core, project_id, expires)}/"


def url(core: "Core", project_id: str) -> str:
    return prefix(core, project_id)


# --- Starten und stoppen ----------------------------------------------------------------------------------------------
def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def _limits():
    if os.name != "posix":
        return None
    processes = code._process_limit() if sys.platform.startswith("linux") else 0  # noqa: SLF001

    def apply() -> None:
        import resource

        for limit, value in ((resource.RLIMIT_FSIZE, 200 * 1024 * 1024), (resource.RLIMIT_CORE, 0)):
            try:
                resource.setrlimit(limit, (value, value))
            except (ValueError, OSError):
                pass
        if sys.platform.startswith("linux"):
            try:
                resource.setrlimit(resource.RLIMIT_AS, (3 * 1024 ** 3, 3 * 1024 ** 3))
                if processes:
                    resource.setrlimit(resource.RLIMIT_NPROC, (processes, processes))
            except (ValueError, OSError):
                pass
        os.setsid()
    return apply


def _argv(command: str) -> list[str]:
    argv = shlex.split(command, posix=os.name != "nt")
    if argv and argv[0] in ("python", "python3", "py"):
        argv[0] = sys.executable
    return argv


async def _pump(server: Server, stream: asyncio.StreamReader | None, tag: str) -> None:
    if stream is None:
        return
    while True:
        line = await stream.readline()
        if not line:
            return
        server.log.append(f"{tag}{line.decode('utf-8', errors='replace').rstrip()[:500]}")


async def _wait_port(server: Server) -> bool:
    end = time.time() + START_WAIT
    while time.time() < end:
        if server.proc and server.proc.returncode is not None:
            return False
        try:
            _, writer = await asyncio.wait_for(asyncio.open_connection("127.0.0.1", server.port), timeout=1)
            writer.close()
            return True
        except (OSError, asyncio.TimeoutError):
            await asyncio.sleep(0.25)
    return False


NO_SANDBOX = ("Testserver mit eigenem Programm dürfen auf diesem Server nur Administratoren starten: Das System kann fremde "
              "Programme nicht vollständig abschotten (nötig ist Linux ab Kernel 6.12 mit Landlock).")


def _command(core: "Core", argv: list[str], folder: str, admin: bool, port: int) -> list[str]:
    if admin:
        return sandbox.wrap(argv, folder, core.config.data_dir, programs=("node", "npm"), network=True)
    return sandbox.wrap(argv, folder, core.config.data_dir, programs=("node", "npm"), port=port)


async def start(core: "Core", project: dict) -> dict:
    if not allowed(core):
        raise code.CodeError("Testserver sind in den Einstellungen abgeschaltet (Einstellungen → KI).")
    await stop(project["id"])
    plan = detect(core, project)
    if plan["mode"] == "static":
        return status(core, project["id"], plan)
    if plan["mode"] == "none":
        raise code.CodeError(plan["why"] + " Lege eine index.html an oder einen Server, der auf PORT hört.")
    # Es zählt, wem das Projekt gehört (sein Code läuft), nicht wer auf „Starten“ drückt
    owner = core.user_by_id(project["user_id"])
    admin = bool(owner) and owner["role"] == "admin"
    await asyncio.to_thread(sandbox.offline)  # beim ersten Mal wird geprüft, was das System kann
    if not admin and not await asyncio.to_thread(sandbox.strict):
        raise code.CodeError(NO_SANDBOX)
    if not admin and plan.get("install"):
        raise code.CodeError("Pakete aus dem Internet (npm install) gibt es nur in Projekten von Administratoren. Schreibe "
                             "den Server ohne Abhängigkeiten.")
    folder = tempfile.mkdtemp(prefix="aegis-live-")
    code.materialize(core, code.workspace_for_project(project["id"]), folder)
    server = Server(project["id"], plan["command"], _free_port(), folder)
    SERVERS[project["id"]] = server
    env = code._env(folder)  # noqa: SLF001 – dieselbe leere Umgebung wie beim Ausführen
    env.update({"PORT": str(server.port), "HOST": "127.0.0.1", "BASE_PATH": "/", "NODE_ENV": "development",
                "FLASK_RUN_PORT": str(server.port), "PYTHONUNBUFFERED": "1"})
    limits = await asyncio.to_thread(_limits)
    try:
        if plan.get("install") and shutil.which("npm") and not os.path.isdir(os.path.join(folder, "node_modules")):
            server.log.append("$ npm install")
            install = await asyncio.create_subprocess_exec(
                *_command(core, ["npm", "install", "--no-audit", "--no-fund"], folder, admin, server.port), cwd=folder, env=env, stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.STDOUT, preexec_fn=limits)
            out, _ = await asyncio.wait_for(install.communicate(), timeout=300)
            server.log.extend(out.decode("utf-8", errors="replace").splitlines()[-40:])
        server.log.append(f"$ {plan['command']}  (PORT={server.port})")
        server.proc = await asyncio.create_subprocess_exec(
            *_command(core, _argv(plan["command"]), folder, admin, server.port), cwd=folder, env=env, stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE, stdin=asyncio.subprocess.DEVNULL, preexec_fn=limits)
    except (OSError, ValueError, asyncio.TimeoutError) as exc:
        server.error = f"Start fehlgeschlagen: {exc}"
        await stop(project["id"], keep=True)
        return status(core, project["id"])
    asyncio.get_running_loop().create_task(_pump(server, server.proc.stdout, ""))
    asyncio.get_running_loop().create_task(_pump(server, server.proc.stderr, "! "))
    if not await _wait_port(server):
        await asyncio.sleep(0.3)
        code_ = server.proc.returncode
        server.error = ("Der Server hat sich beendet" + (f" (Rückgabewert {code_})" if code_ is not None else "")
                        if code_ is not None else f"Der Server hört nach {int(START_WAIT)} Sekunden nicht auf "
                        f"Port {server.port} – liest er die Umgebungsvariable PORT?")
        await stop(project["id"], keep=True)
    return status(core, project["id"])


async def stop(project_id: str, keep: bool = False) -> None:
    server = SERVERS.get(project_id)
    if not server:
        return
    if server.proc and server.proc.returncode is None:
        try:
            if os.name == "posix":
                os.killpg(server.proc.pid, 15)
            else:
                server.proc.terminate()
            await asyncio.wait_for(server.proc.wait(), timeout=5)
        except (ProcessLookupError, PermissionError, OSError):
            pass
        except asyncio.TimeoutError:
            try:
                os.killpg(server.proc.pid, 9) if os.name == "posix" else server.proc.kill()
            except (ProcessLookupError, PermissionError, OSError):
                pass
    shutil.rmtree(server.folder, ignore_errors=True)
    server.proc = None
    if not keep:
        SERVERS.pop(project_id, None)


def stop_sync(project_id: str) -> None:
    server = SERVERS.pop(project_id, None)
    if server and server.proc and server.proc.returncode is None:
        try:
            os.killpg(server.proc.pid, 9) if os.name == "posix" else server.proc.kill()
        except (ProcessLookupError, PermissionError, OSError):
            pass
    if server:
        shutil.rmtree(server.folder, ignore_errors=True)


async def reap() -> None:
    """Vom Takt des KI-Teams: Server ohne Zugriff seit 30 Minuten beenden."""
    for project_id, server in list(SERVERS.items()):
        if server.proc is None or server.proc.returncode is not None or time.time() - server.last_used > IDLE_SECONDS:
            if server.proc is not None or time.time() - server.last_used > IDLE_SECONDS:
                await stop(project_id)


def running(project_id: str) -> Server | None:
    server = SERVERS.get(project_id)
    return server if server and server.proc and server.proc.returncode is None else None


def status(core: "Core", project_id: str, plan: dict | None = None) -> dict:
    server = SERVERS.get(project_id)
    if server and server.proc and server.proc.returncode is None:
        return {"running": True, "mode": "server", "command": server.command, "port": server.port,
                "since": server.started_at, "log": list(server.log)[-80:], "error": ""}
    if server and server.error:
        return {"running": False, "mode": "server", "command": server.command, "port": None, "since": None,
                "log": list(server.log)[-80:], "error": server.error}
    return {"running": False, "mode": (plan or {}).get("mode", ""), "command": (plan or {}).get("command", ""),
            "port": None, "since": None, "log": [], "error": ""}


# --- Durchreichen -----------------------------------------------------------------------------------------------------
_INJECT = ("<script>(function(){var P=%s;function fix(u){return typeof u==='string'&&u.charAt(0)==='/'&&u.charAt(1)"
           "!=='/'?P+u.slice(1):u}var f=window.fetch;if(f)window.fetch=function(i,o){return f.call(this,typeof i==="
           "'string'?fix(i):i,o)};var x=XMLHttpRequest.prototype.open;XMLHttpRequest.prototype.open=function(m,u){"
           "arguments[1]=fix(u);return x.apply(this,arguments)}})();</script>")


def rewrite_html(html: str, base: str) -> str:
    """Absolute Pfade in HTML (href/src/action) und in fetch/XHR auf die Projektadresse umbiegen."""
    html = re.sub(r'(\s(?:href|src|action|poster)\s*=\s*["\'])/(?!/)', lambda m: m.group(1) + base, html,
                  flags=re.IGNORECASE)
    script = _INJECT % json.dumps(base)
    match = re.search(r"<head[^>]*>", html, re.IGNORECASE)
    return html[:match.end()] + script + html[match.end():] if match else script + html


def headers_for(content_type: str) -> dict:
    return {"Content-Security-Policy": LIVE_CSP, "X-Content-Type-Options": "nosniff", "Referrer-Policy": "no-referrer",
            "Cache-Control": "no-store", "Content-Type": content_type,
            # Die Seite läuft im Sandbox-Ursprung („null“): damit fetch() die eigene App erreicht. Keine Cookies –
            # die signierte Adresse ist der Zugang.
            "Access-Control-Allow-Origin": "*"}


def static_file(core: "Core", project_id: str, path: str) -> tuple[bytes, str]:
    workspace = code.workspace_for_project(project_id)
    path = path.strip("/") or "index.html"
    try:
        data, _ = code.read(core, workspace, path)
    except code.CodeError:
        try:
            path = path.rstrip("/") + "/index.html"
            data, _ = code.read(core, workspace, path)
        except code.CodeError:
            raise
    return data, code.mime_for(path)
