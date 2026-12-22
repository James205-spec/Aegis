"""Befehle auf gespeicherten Servern ausführen – für Server-Skills und den freien Terminal-Skill des Agenten
(2026-12-10).

* Verbindung über ``asyncssh`` (reines Python, läuft auf Pi, Mac und Windows gleich): erst mit dem Ægis-Schlüssel,
  sonst mit dem hinterlegten Passwort (``hosts.secret_of``, AES-256-GCM). Kein SSH-Agent, keine Schlüssel aus ~/.ssh.
* Server-Schlüssel: dieselbe ``known_hosts``-Datei wie das Terminal. Unbekannter Server → Schlüssel beim ersten Mal
  merken (wie ``StrictHostKeyChecking=accept-new``); geänderter Schlüssel → Abbruch, nie stillschweigend weiter.
* Ohne Pseudo-Terminal (keine Rückfragen möglich), mit Zeitlimit je Befehl. Die Ausgabe wird für das Modell gekürzt
  und von Farbcodes befreit.
* „Dieses Gerät“ (nur freier Skill): Befehl als Dienstnutzer von Ægis, mit derselben bereinigten Umgebung wie die Shell.
"""
from __future__ import annotations

import asyncio
import logging
import os
import re
import time
from typing import TYPE_CHECKING

from . import hosts
from .sessions import IS_WINDOWS, TerminalError, terminal_dir

if TYPE_CHECKING:  # pragma: no cover
    from ..core import Core

CONNECT_TIMEOUT = 12
DEFAULT_TIMEOUT = 120
MAX_TIMEOUT = 1800
MAX_OUTPUT = 12_000  # Zeichen je Schritt, die das Modell sieht
LOCAL = "dieses-geraet"
logging.getLogger("asyncssh").setLevel(logging.WARNING)  # sonst steht jede Verbindung mit Befehl im Ægis-Log
_ANSI = re.compile(r"\x1b\[[0-9;?]*[ -/]*[@-~]|\x1b\][^\x07\x1b]*(\x07|\x1b\\)|\r(?!\n)")


def clean_output(text: str, limit: int = MAX_OUTPUT) -> str:
    text = _ANSI.sub("", text or "").replace("\r\n", "\n")
    if len(text) <= limit:
        return text
    head = limit // 3
    return f"{text[:head]}\n… ({len(text) - limit} Zeichen ausgelassen) …\n{text[-(limit - head):]}"


def known_hosts_path(core: "Core"):
    return terminal_dir(core) / "known_hosts"


def _pattern(host: dict) -> str:
    return host["host"] if int(host["port"]) == 22 else f"[{host['host']}]:{host['port']}"


def _trusted(core: "Core", host: dict):
    """Gemerkte Schlüssel dieses Servers (leer = noch nie verbunden)."""
    import asyncssh

    path = known_hosts_path(core)
    if not path.exists():
        return None
    try:
        known = asyncssh.read_known_hosts(str(path))
        keys = known.match(host["host"], "", int(host["port"]))
    except (OSError, ValueError, asyncssh.Error):
        return None
    return keys if (keys[0] or keys[1]) else None


def _remember(core: "Core", host: dict, key) -> None:
    line = f"{_pattern(host)} {key.export_public_key('openssh').decode().strip()}\n"
    path = known_hosts_path(core)
    with path.open("a", encoding="utf-8") as fh:
        fh.write(line)
    try:
        path.chmod(0o600)
    except OSError:
        pass


async def connect(core: "Core", host: dict):
    """SSH-Verbindung zu einem gespeicherten Server (Aufrufer schließt sie mit ``async with``)."""
    try:
        import asyncssh
    except ImportError as exc:  # pragma: no cover – steht in requirements.txt
        raise TerminalError("Für Server-Skills fehlt das Paket asyncssh (Update einspielen).") from exc
    password = hosts.secret_of(core, host["id"])
    key = hosts.key_path(core)
    keys = [str(key)] if key.exists() else []
    if not keys and not password:
        raise TerminalError(f"Für „{host['name']}“ ist weder ein Passwort hinterlegt noch der Ægis-Schlüssel "
                            "übertragen. Bitte im Terminal beim Server das Passwort eintragen.")
    trusted = _trusted(core, host)
    options = {"port": int(host["port"]), "username": host["username"] or None, "password": password or None,
               "client_keys": keys or (), "agent_path": None, "known_hosts": trusted if trusted else None,
               "connect_timeout": CONNECT_TIMEOUT, "login_timeout": CONNECT_TIMEOUT, "preferred_auth": "publickey,keyboard-interactive,password"}
    try:
        conn = await asyncssh.connect(host["host"], **options)
    except asyncssh.HostKeyNotVerifiable as exc:
        raise TerminalError(f"Der Server-Schlüssel von „{host['name']}“ hat sich geändert – aus Sicherheit abgebrochen. "
                            "War das Absicht (Server neu aufgesetzt), im Terminal einmal per ssh verbinden und den "
                            "alten Eintrag aus known_hosts entfernen.") from exc
    except asyncssh.PermissionDenied as exc:
        raise TerminalError(f"Anmeldung an „{host['name']}“ abgelehnt – Benutzer oder Passwort stimmen nicht.") from exc
    except (OSError, asyncio.TimeoutError, asyncssh.Error) as exc:
        raise TerminalError(f"„{host['name']}“ ({host['target']}) ist nicht erreichbar: {exc}") from exc
    if not trusted:
        server_key = conn.get_server_host_key()
        if server_key is not None:
            _remember(core, host, server_key)
    hosts.touch(core, host["id"])
    return conn


async def run_on_host(core: "Core", host: dict, commands: list[str], *, timeout: int = DEFAULT_TIMEOUT,
                      stop_on_error: bool = True) -> list[dict]:
    """Führt die Befehle nacheinander in einer Verbindung aus. Jeder Befehl läuft in einer eigenen Shell des Servers."""
    import asyncssh

    timeout = max(5, min(int(timeout or DEFAULT_TIMEOUT), MAX_TIMEOUT))
    results: list[dict] = []
    conn = await connect(core, host)
    async with conn:
        for number, command in enumerate(commands, 1):
            started = time.monotonic()
            entry = {"schritt": number, "befehl": command}
            try:
                done = await conn.run(command, check=False, timeout=timeout)
                entry.update(exit=done.exit_status if done.exit_status is not None else -1,
                             ausgabe=clean_output(f"{done.stdout or ''}{done.stderr or ''}"))
            except asyncssh.TimeoutError as exc:
                entry.update(exit=-1, ausgabe=clean_output(f"{exc.stdout or ''}{exc.stderr or ''}"),
                             fehler=f"Abgebrochen nach {timeout} s (Zeitlimit).")
            except (OSError, asyncssh.Error) as exc:
                entry.update(exit=-1, ausgabe="", fehler=f"Verbindung abgebrochen: {exc}")
            entry["dauer_s"] = round(time.monotonic() - started, 2)
            results.append(entry)
            if stop_on_error and entry["exit"] != 0:
                break
    return results


async def run_local(core: "Core", command: str, *, timeout: int = DEFAULT_TIMEOUT) -> dict:
    """Ein Befehl auf dem Gerät, auf dem Ægis läuft (nur freier Terminal-Skill, nur Admins)."""
    from .sessions import _home

    secret = {"CREDENTIALS_DIRECTORY", "NOTIFY_SOCKET", "LISTEN_FDS", "LISTEN_PID", "LISTEN_FDNAMES", "INVOCATION_ID",
              "PYTHONHOME", "PYTHONPATH", "PYTHONSTARTUP"}
    env = {k: v for k, v in os.environ.items() if not k.upper().startswith("AEGIS_") and k.upper() not in secret}
    env.setdefault("LANG", "C.UTF-8")
    timeout = max(5, min(int(timeout or DEFAULT_TIMEOUT), MAX_TIMEOUT))
    started = time.monotonic()
    kwargs = {"creationflags": 0x08000000} if IS_WINDOWS else {"start_new_session": True}
    proc = await asyncio.create_subprocess_shell(command, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT,
                                                 stdin=asyncio.subprocess.DEVNULL, env=env, cwd=_home(env, core), **kwargs)
    entry = {"schritt": 1, "befehl": command}
    try:
        out, _ = await asyncio.wait_for(proc.communicate(), timeout)
        entry.update(exit=proc.returncode, ausgabe=clean_output(out.decode("utf-8", "replace")))
    except asyncio.TimeoutError:
        proc.kill()
        await proc.wait()
        entry.update(exit=-1, ausgabe="", fehler=f"Abgebrochen nach {timeout} s (Zeitlimit).")
    entry["dauer_s"] = round(time.monotonic() - started, 2)
    return entry
