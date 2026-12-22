"""Benannte Server für SSH (2026-12-09).

* Tabelle ``terminal_hosts`` (je Nutzer, gleicht sich zwischen Pi, Mac und PC ab). Ohne Passwort fragt SSH beim
  Verbinden selbst – oder man meldet sich mit dem Ægis-Schlüssel an (``keygen`` erzeugt ihn, ``copy_key_argv``
  überträgt ihn einmalig mit dem Passwort auf den Server).
* Seit 0.74.0 (Server-Skills, 2026-12-10) kann ein Passwort
  hinterlegt werden: AES-256-GCM-verschlüsselt (``core.keys``, zusätzlich zur verschlüsselten Datenbank), nie in einer
  Antwort, nie an ein Modell. Gebraucht wird es nur von ``fernbefehl.py`` (Server-Skills).
* Aus den Einträgen entsteht ``<data>/terminal/ssh_config``; die Wrapper ``ssh``/``scp``/``sftp`` in ``bin`` rufen das
  echte Programm mit ``-F`` auf. So geht in der Shell ``ssh <kurzname>`` – die eigene ``~/.ssh/config`` gilt weiter.
* Bekannte Server-Schlüssel (``known_hosts``) prüft SSH wie gewohnt; Ægis legt dafür eine eigene Datei an.
"""
from __future__ import annotations

import asyncio
import ipaddress
import re
import secrets
import shutil
import socket
import subprocess
import time
import unicodedata
from pathlib import Path
from typing import TYPE_CHECKING

from .sessions import IS_WINDOWS, TerminalError, terminal_dir

if TYPE_CHECKING:  # pragma: no cover
    from ..core import Core

KEY_NAME = "aegis_ed25519"
MAX_HOSTS = 100
_USER_RE = re.compile(r"^[A-Za-z0-9_][A-Za-z0-9_.\-]{0,63}$")
_HOST_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9.\-]{0,252}$")
_UMLAUTE = str.maketrans({"ä": "ae", "ö": "oe", "ü": "ue", "ß": "ss", "Ä": "ae", "Ö": "oe", "Ü": "ue", "æ": "ae", "Æ": "ae"})


def alias_of(name: str) -> str:
    """Kurzname für ``ssh <kurzname>``: „Pi im Wohnzimmer“ → ``pi-im-wohnzimmer``."""
    text = unicodedata.normalize("NFKD", name.translate(_UMLAUTE)).encode("ascii", "ignore").decode().lower()
    text = re.sub(r"[^a-z0-9]+", "-", text).strip("-")
    return text[:40] or "server"


def clean_host(value: str) -> str:
    host = (value or "").strip()
    if host.startswith("[") and host.endswith("]"):
        host = host[1:-1]
    try:
        return str(ipaddress.ip_address(host))
    except ValueError:
        pass
    if not _HOST_RE.match(host) or ".." in host:
        raise TerminalError("Bitte eine IP-Adresse oder einen Hostnamen angeben (z. B. 192.168.1.20 oder server.example).")
    return host.lower()


def _validate(core: "Core", user: dict, body: dict, host_id: str = "") -> dict:
    name = " ".join(str(body.get("name") or "").split())[:60]
    if not name:
        raise TerminalError("Bitte dem Server einen Namen geben.")
    host = clean_host(str(body.get("host") or ""))
    username = str(body.get("username") or "").strip()
    if username and not _USER_RE.match(username):
        raise TerminalError("Der Benutzername darf nur Buchstaben, Ziffern, Punkt, Unterstrich und Bindestrich enthalten.")
    try:
        port = int(body.get("port") or 22)
    except (TypeError, ValueError):
        port = 0
    if not 1 <= port <= 65535:
        raise TerminalError("Der Port muss zwischen 1 und 65535 liegen.")
    alias = alias_of(name)
    clash = core.db.one("SELECT id FROM terminal_hosts WHERE user_id = ? AND alias = ? AND id != ?",
                        (user["id"], alias, host_id))
    if clash:
        raise TerminalError(f"Es gibt schon einen Server mit dem Kurznamen „{alias}“ – bitte einen anderen Namen wählen.")
    note = str(body.get("note") or "").strip()[:300]
    data = {"name": name, "alias": alias, "host": host, "port": port, "username": username, "note": note}
    password = body.get("password")
    if body.get("forget_password"):
        data["password"] = ""
    elif password:
        if len(str(password)) > 512:
            raise TerminalError("Das Passwort ist zu lang.")
        data["password"] = core.keys.encrypt(str(password))
    return data


def _out(row: dict) -> dict:
    target = f"{row['username']}@{row['host']}" if row["username"] else row["host"]
    return {"id": row["id"], "name": row["name"], "alias": row["alias"], "host": row["host"], "port": row["port"],
            "username": row["username"], "note": row["note"], "created_at": row["created_at"],
            "last_used": row["last_used"], "target": target + (f":{row['port']}" if row["port"] != 22 else ""),
            "command": f"ssh {row['alias']}", "has_password": bool(row.get("password"))}


def secret_of(core: "Core", host_id: str) -> str:
    """Entschlüsseltes Passwort eines Servers (nur für fernbefehl.py – nie in eine Antwort)."""
    token = core.db.val("SELECT password FROM terminal_hosts WHERE id = ?", (host_id,)) or ""
    if not token:
        return ""
    try:
        return core.keys.decrypt(token)
    except Exception:  # noqa: BLE001 – auf einem anderen Gerät mit anderem Schlüssel verschlüsselt
        return ""


def host_by_id(core: "Core", host_id: str) -> dict | None:
    """Server unabhängig vom Besitzer (Server-Skills gehören dem Admin, der sie angelegt hat)."""
    row = core.db.one("SELECT * FROM terminal_hosts WHERE id = ?", (host_id,))
    return _out(row) if row else None


def list_hosts(core: "Core", user: dict) -> list[dict]:
    rows = core.db.q("SELECT * FROM terminal_hosts WHERE user_id = ? ORDER BY lower(name)", (user["id"],))
    return [_out(r) for r in rows]


def get_host(core: "Core", user: dict, ref: str) -> dict:
    """Server über ID, Kurznamen, Namen oder Adresse."""
    ref = (ref or "").strip()
    row = core.db.one("SELECT * FROM terminal_hosts WHERE user_id = ? AND (id = ? OR alias = ? OR lower(name) = lower(?) "
                      "OR host = ?) ORDER BY id = ? DESC LIMIT 1", (user["id"], ref, alias_of(ref), ref, ref, ref))
    if not row:
        raise TerminalError(f"Keinen gespeicherten Server „{ref}“ gefunden.")
    return _out(row)


def add_host(core: "Core", user: dict, body: dict) -> dict:
    if core.db.val("SELECT count(*) FROM terminal_hosts WHERE user_id = ?", (user["id"],)) >= MAX_HOSTS:
        raise TerminalError(f"Höchstens {MAX_HOSTS} Server.")
    data = _validate(core, user, body)
    host_id = secrets.token_hex(6)
    core.db.x("INSERT INTO terminal_hosts(id, user_id, name, alias, host, port, username, note, created_at, last_used, "
              "password) VALUES(?,?,?,?,?,?,?,?,?,0,?)", (host_id, user["id"], data["name"], data["alias"], data["host"],
                                                         data["port"], data["username"], data["note"], time.time(),
                                                         data.get("password", "")))
    core.audit("terminal_host", f"Server gespeichert: {data['name']} ({data['host']})", user)
    write_ssh_config(core, user)
    return get_host(core, user, host_id)


def update_host(core: "Core", user: dict, host_id: str, body: dict) -> dict:
    get_host(core, user, host_id)
    data = _validate(core, user, body, host_id)
    core.db.x("UPDATE terminal_hosts SET name = ?, alias = ?, host = ?, port = ?, username = ?, note = ? "
              "WHERE id = ? AND user_id = ?", (data["name"], data["alias"], data["host"], data["port"],
                                               data["username"], data["note"], host_id, user["id"]))
    if "password" in data:
        core.db.x("UPDATE terminal_hosts SET password = ? WHERE id = ? AND user_id = ?", (data["password"], host_id, user["id"]))
        core.audit("terminal_host", f"Passwort {'gelöscht' if not data['password'] else 'hinterlegt'}: {data['name']}", user)
    write_ssh_config(core, user)
    return get_host(core, user, host_id)


def remove_host(core: "Core", user: dict, host_id: str) -> None:
    host = get_host(core, user, host_id)
    core.db.x("DELETE FROM terminal_hosts WHERE id = ? AND user_id = ?", (host["id"], user["id"]))
    core.audit("terminal_host", f"Server entfernt: {host['name']}", user)
    write_ssh_config(core, user)


def touch(core: "Core", host_id: str) -> None:
    core.db.x("UPDATE terminal_hosts SET last_used = ? WHERE id = ?", (time.time(), host_id))


# --- SSH-Konfiguration, Schlüssel und Wrapper ---------------------------------------------------------------------
def key_path(core: "Core") -> Path:
    return terminal_dir(core) / KEY_NAME


def public_key(core: "Core") -> str:
    pub = key_path(core).with_suffix(".pub")
    return pub.read_text(encoding="utf-8").strip() if pub.exists() else ""


def keygen(core: "Core", user: dict) -> str:
    """Erzeugt den Ægis-Schlüssel (ed25519, ohne Passphrase, nur im Datenordner dieses Geräts)."""
    if public_key(core):
        return public_key(core)
    exe = shutil.which("ssh-keygen")
    if not exe:
        raise TerminalError("ssh-keygen ist auf diesem Gerät nicht installiert.")
    comment = "aegis@" + (re.sub(r"[^A-Za-z0-9.\-]", "", socket.gethostname()) or "geraet")
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    try:
        subprocess.run([exe, "-q", "-t", "ed25519", "-N", "", "-C", comment, "-f", str(key_path(core))],
                       check=True, capture_output=True, timeout=30, creationflags=flags)
    except (OSError, subprocess.SubprocessError) as exc:
        raise TerminalError(f"Der Schlüssel ließ sich nicht erzeugen: {exc}") from exc
    core.audit("terminal_key", "SSH-Schlüssel für das Terminal erzeugt", user)
    write_ssh_config(core, user)
    return public_key(core)


def _q(path: Path | str) -> str:
    return '"' + str(path).replace("\\", "/") + '"'


def ssh_config_text(core: "Core", user: dict) -> str:
    folder = terminal_dir(core)
    key = key_path(core)
    lines = ["# Von Ægis erzeugt (Terminal → Server) – Änderungen bitte in Ægis vornehmen.",
             "Include ~/.ssh/config", ""]
    for host in list_hosts(core, user):
        lines += [f"Host {host['alias']}", f"  HostName {host['host']}", f"  Port {host['port']}"]
        if host["username"]:
            lines.append(f"  User {host['username']}")
        if key.exists():
            lines.append(f"  IdentityFile {_q(key)}")
        lines.append("")
    lines += ["Host *", f"  UserKnownHostsFile {_q(folder / 'known_hosts')} ~/.ssh/known_hosts",
              "  ServerAliveInterval 30", ""]
    return "\n".join(lines)


def config_path(core: "Core") -> Path:
    return terminal_dir(core) / "ssh_config"


def write_ssh_config(core: "Core", user: dict) -> Path:
    path = config_path(core)
    path.write_text(ssh_config_text(core, user), encoding="utf-8")
    try:
        path.chmod(0o600)
    except OSError:
        pass
    return path


def _real(program: str, bin_dir: Path) -> str:
    import os

    paths = [p for p in (os.environ.get("PATH") or os.defpath).split(os.pathsep) if Path(p) != bin_dir]
    extra = ["/usr/bin", "/usr/local/bin", "/opt/homebrew/bin"] if not IS_WINDOWS else \
        [str(Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32" / "OpenSSH")]
    return shutil.which(program, path=os.pathsep.join(paths + extra)) or ""


RUN_SH = """#!/bin/sh
# Ægis: „run <werkzeug> …“ – führt ein Ægis-Werkzeug aus (Hilfe: run hilfe)
if [ -z "$AEGIS_TERMINAL_TOKEN" ]; then echo "run: nur im Ægis-Terminal verfügbar" >&2; exit 127; fi
if ! command -v curl >/dev/null 2>&1; then echo "run: curl fehlt auf diesem Gerät" >&2; exit 127; fi
cols=$(tput cols 2>/dev/null || echo 80)
printf '%s\\037' "$@" | curl -sS -N --no-buffer -X POST \\
  -H "X-Aegis-Terminal: $AEGIS_TERMINAL_TOKEN" -H "X-Aegis-Cols: $cols" \\
  -H "Content-Type: application/octet-stream" --data-binary @- "$AEGIS_TERMINAL_URL/api/terminal/run"
"""


def prepare_bin(core: "Core") -> Path:
    """``bin`` mit ``run`` und den SSH-Wrappern – wird bei jeder neuen Sitzung frisch geschrieben."""
    bin_dir = terminal_dir(core) / "bin"
    bin_dir.mkdir(exist_ok=True)
    config = config_path(core)
    if not config.exists():
        config.write_text("Include ~/.ssh/config\n", encoding="utf-8")
    if IS_WINDOWS:  # pragma: no cover – PowerShell-Profil übernimmt run/ssh, cmd bekommt .cmd-Wrapper
        for program in ("ssh", "scp", "sftp"):
            real = _real(program, bin_dir)
            if real:
                (bin_dir / f"{program}.cmd").write_text(f'@"{real}" -F "{config}" %*\r\n', encoding="utf-8")
        return bin_dir
    files = {"run": RUN_SH}
    for program in ("ssh", "scp", "sftp"):
        real = _real(program, bin_dir)
        files[program] = (f'#!/bin/sh\n# Ægis: {program} mit den gespeicherten Servern („{program} <kurzname>“)\n'
                          + (f'exec "{real}" -F "{config}" "$@"\n' if real else
                             f'echo "{program} ist auf diesem Gerät nicht installiert." >&2\nexit 127\n'))
    for name, text in files.items():
        path = bin_dir / name
        if not path.exists() or path.read_text(encoding="utf-8") != text:
            path.write_text(text, encoding="utf-8")
        path.chmod(0o700)
    return bin_dir


def write_powershell_profile(core: "Core") -> Path:  # pragma: no cover – nur Windows
    """PowerShell (Windows): ``run`` als Funktion (streamt über HttpClient), ``ssh`` mit Ægis-Konfiguration, Prompt."""
    bin_dir = terminal_dir(core) / "bin"
    config = config_path(core)
    real = {p: _real(p, bin_dir) for p in ("ssh", "scp", "sftp")}
    lines = [
        "[Console]::OutputEncoding = [Text.Encoding]::UTF8",
        "Add-Type -AssemblyName System.Net.Http",
        "function global:run {",
        "  $c = [Net.Http.HttpClient]::new(); $c.Timeout = [TimeSpan]::FromHours(6)",
        "  $r = [Net.Http.HttpRequestMessage]::new('POST', \"$env:AEGIS_TERMINAL_URL/api/terminal/run\")",
        "  $null = $r.Headers.TryAddWithoutValidation('X-Aegis-Terminal', $env:AEGIS_TERMINAL_TOKEN)",
        "  $null = $r.Headers.TryAddWithoutValidation('X-Aegis-Cols', [string]$Host.UI.RawUI.WindowSize.Width)",
        "  $body = ''; foreach ($a in $args) { $body += [string]$a + [char]31 }",
        "  $r.Content = [Net.Http.ByteArrayContent]::new([Text.Encoding]::UTF8.GetBytes($body))",
        "  $s = $c.SendAsync($r, [Net.Http.HttpCompletionOption]::ResponseHeadersRead).Result.Content.ReadAsStreamAsync().Result",
        "  $rd = [IO.StreamReader]::new($s, [Text.Encoding]::UTF8); $buf = [char[]]::new(4096)",
        "  while (($n = $rd.Read($buf, 0, 4096)) -gt 0) { [Console]::Write($buf, 0, $n) }",
        "}",
    ]
    for program, exe in real.items():
        if exe:
            lines.append(f"function global:{program} {{ & '{exe}' -F '{config}' @args }}")
    lines.append("function global:prompt { \"$([char]27)[38;2;79;209;255mægis$([char]27)[0m "
                 "$([char]27)[38;2;167;139;250m$($PWD.Path)$([char]27)[0m $([char]27)[38;2;79;209;255m❯$([char]27)[0m \" }")
    path = terminal_dir(core) / "aegis-profil.ps1"
    path.write_text("\r\n".join(lines) + "\r\n", encoding="utf-8-sig")
    return path


def ssh_argv(core: "Core", user: dict, host: dict) -> list[str]:
    write_ssh_config(core, user)
    exe = _real("ssh", terminal_dir(core) / "bin")
    if not exe:
        raise TerminalError("SSH ist auf diesem Gerät nicht installiert.")
    return [exe, "-F", str(config_path(core)), host["alias"]]


def copy_key_argv(core: "Core", user: dict, host: dict) -> list[str]:
    """Befehl, der den Ægis-Schlüssel einmalig auf den Server überträgt (fragt dort nach dem Passwort)."""
    pub = public_key(core) or keygen(core, user)
    argv = ssh_argv(core, user, host)
    remote = ("umask 077; mkdir -p ~/.ssh && touch ~/.ssh/authorized_keys && "
              f"(grep -qxF '{pub}' ~/.ssh/authorized_keys || echo '{pub}' >> ~/.ssh/authorized_keys) && "
              "echo 'Ægis-Schlüssel ist eingetragen – ab jetzt ohne Passwort.'")
    return [*argv, remote]


# --- Erreichbarkeit ----------------------------------------------------------------------------------------------
async def _reachable(host: str, port: int, timeout: float = 1.8) -> float | None:
    started = time.monotonic()
    try:
        _, writer = await asyncio.wait_for(asyncio.open_connection(host, port), timeout)
    except (OSError, asyncio.TimeoutError):
        return None
    writer.close()
    try:
        await writer.wait_closed()
    except OSError:
        pass
    return round((time.monotonic() - started) * 1000)


async def status(core: "Core", user: dict) -> dict:
    """Welche gespeicherten Server gerade erreichbar sind (TCP auf den SSH-Port, ohne Anmeldung)."""
    items = list_hosts(core, user)
    results = await asyncio.gather(*(_reachable(h["host"], h["port"]) for h in items))
    return {h["id"]: {"online": ms is not None, "ms": ms} for h, ms in zip(items, results)}
