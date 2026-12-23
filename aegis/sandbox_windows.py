"""The Windows part of the sandbox (``aegis/sandbox.py``): programs run in an **AppContainer**.

This is the mechanism behind Store apps and the tabs of Edge and Chrome. It needs no administrator rights:

* files: a container may only open what its own identity has been granted. That is the program's temporary folder, plus
  – for every app – Windows and the program folders. The data folder, the user's documents and the browser profile are
  closed, although the program runs under the same account,
* network: without a capability no connections at all; with ``network`` only out to the internet, never to this computer
  or the home network. A test server is reached through a helper (``sandbox_windows_relay.py``),
* processes: other processes can't be opened. A job object limits memory and the number of processes and ends everything
  the program has started together with the launcher (``sandbox_windows_run.py``).

Nothing here is believed, everything is tried out: ``strict()`` starts a program that attacks a file, a port and the
process of Ægis (and the data folder). Only if all of that fails does the sandbox count as complete.

Language runtimes outside ``C:\\\\Program Files`` (e.g. Python under ``%LOCALAPPDATA%``) are closed to a container too. Their
folder gets one lasting entry that lets containers of Ægis read it.
"""
from __future__ import annotations

import json
import logging
import os
import re
import secrets
import shutil
import socket
import subprocess
import sys
import tempfile
from functools import lru_cache
from pathlib import Path

from . import sandbox_windows_run as launcher

log = logging.getLogger("aegis.sandbox")

LAUNCHER = Path(launcher.__file__)
MEMORY = 3 * 1024 ** 3   # of a program with everything it starts
PROCESSES = 200
PROBE_SECONDS = 60
ENVIRONMENT = "CURRENT_USER\\Environment"

# Runs in the container and tries to get out. Prints which of the attacks worked.
PROBE = """
import ctypes, json, os, socket, sys
want = json.load(open('attack.json', encoding='utf-8'))
def reached(attack):
    try:
        return bool(attack())
    except OSError:
        return False
def look(path):
    if os.path.isdir(path):
        os.listdir(path)
        return True
    with open(path, 'rb') as file:
        return file.read(1) is not None
def write(path):
    with open(path, 'ab'):
        return True
def connect():
    socket.create_connection(('127.0.0.1', want['port']), 3).close()
    return True
def process():
    kernel32 = ctypes.WinDLL('kernel32')
    kernel32.OpenProcess.restype = ctypes.c_void_p
    return any(kernel32.OpenProcess(right, False, want['pid']) for right in (0x1, 0x2, 0x8, 0x10, 0x20, 0x40, 0x400))
with open('probe.txt', 'w') as file:
    file.write('x')
print(json.dumps({'files': [p for p in want['read'] if reached(lambda: look(p))]
                  + [p for p in want['write'] if reached(lambda: write(p))],
                  'network': reached(connect), 'processes': reached(process)}))
"""


def _inside(path: str, folder: str) -> bool:
    path, folder = os.path.normcase(path), os.path.normcase(folder).rstrip("\\/")
    return path == folder or path.startswith(folder + os.sep)


def _runtimes(programs: tuple[str, ...], data_dir: str) -> list[str]:
    """Folders of the language runtimes a program needs – never one that contains the data or a whole home folder."""
    folders = {os.path.realpath(p) for p in (sys.prefix, sys.base_prefix)}
    for program in programs:
        found = shutil.which(program)
        if found:
            folder = os.path.dirname(os.path.realpath(found))
            folders.add(os.path.dirname(folder) if os.path.basename(folder).lower() in ("bin", "cmd", "scripts") else folder)
    private = [os.path.realpath(p) for p in (data_dir, os.path.expanduser("~"), tempfile.gettempdir()) if p]
    return sorted(f for f in folders if os.path.dirname(f) != f and not any(_inside(p, f) for p in private))


@lru_cache(maxsize=64)
def _readable(folder: str) -> bool:
    """May containers read this folder? If not, it gets the entry – once, Windows keeps it."""
    sid = launcher.capability_sid(launcher.PROGRAMS)
    try:
        if not re.search(rf"\(A;[^;]*;[^;]*;;;(AC|{launcher.ALL_PACKAGES}|{sid})\)", launcher.permissions(folder)):
            launcher.grant(folder, sid, launcher.READ)
        return True
    except OSError as exc:
        log.warning("Programs in the sandbox can't read %s: %s", folder, exc)
        return False


@lru_cache(maxsize=1)
def _hide_environment() -> None:
    """Containers may read most settings of the account in the registry. The environment variables there often hold
    access keys of other programs: this key gets one lasting entry that keeps containers of Ægis out."""
    sid = launcher.capability_sid(launcher.PROGRAMS)
    try:
        if sid not in launcher.permissions(ENVIRONMENT, launcher.REGISTRY_KEY):
            launcher.grant(ENVIRONMENT, sid, 0xF003F, launcher.REGISTRY_KEY, launcher.DENY)
    except OSError as exc:
        log.warning("Programs in the sandbox can read the environment variables of the account: %s", exc)


def _command(cmd: list[str], folder: str, data_dir: str, programs: tuple[str, ...], network: bool,
             port: int | None) -> list[str]:
    sweep()
    _hide_environment()
    for path in _runtimes((cmd[0], *programs), data_dir):
        if not _inside(path, folder):
            _readable(path)
    spec = {"folder": folder, "network": network, "port": port or 0, "memory": MEMORY, "processes": PROCESSES}
    return [sys.executable, "-I", "-S", str(LAUNCHER), json.dumps(spec), *cmd]


def sweep() -> None:
    """Removes what containers whose launcher was killed (time limit, stopped test server) have left behind: their
    registration and their temporary files."""
    for left in Path(os.environ.get("LOCALAPPDATA") or "-", "Packages").glob(launcher.CONTAINERS + "*"):
        if not launcher.in_use(left.name):
            launcher.userenv.DeleteAppContainerProfile(left.name)


@lru_cache(maxsize=8)
def probe(data_dir: str = "") -> dict:
    """What a program in the container reaches on this computer: ``{"works", "files", "network", "processes"}``."""
    outside = {"works": False, "files": True, "network": True, "processes": True, "why": ""}
    if sys.platform != "win32":
        return outside
    secret = tempfile.mkdtemp(prefix="aegis-probe-")
    folder = tempfile.mkdtemp(prefix="aegis-probe-")
    try:
        with socket.socket() as server:
            server.bind(("127.0.0.1", 0))
            server.listen()
            file = os.path.join(secret, "secret.txt")
            Path(file).write_text("secret")
            read, write = [secret, file], [file, os.path.join(secret, "new.txt")]
            if data_dir and os.path.isdir(data_dir):
                read += [data_dir, *(e.path for e in list(os.scandir(data_dir))[:200])]
                write.append(os.path.join(data_dir, f"probe-{secrets.token_hex(8)}"))
            attack = json.dumps({"read": read, "write": write, "port": server.getsockname()[1], "pid": os.getpid()})
            Path(folder, "probe.py").write_text(PROBE, encoding="utf-8")
            Path(folder, "attack.json").write_text(attack, encoding="utf-8")
            cmd = _command([sys.executable, "-I", "probe.py"], folder, data_dir, (), False, None)
            done = subprocess.run(cmd, cwd=folder, capture_output=True, text=True, encoding="utf-8", errors="replace",
                                  timeout=PROBE_SECONDS, stdin=subprocess.DEVNULL, creationflags=0x08000000)
        found = json.loads(done.stdout) if done.returncode == 0 else None
        if not isinstance(found, dict):
            raise ValueError(f"exit code {done.returncode}: {(done.stderr or done.stdout).strip()[-500:]}")
        result = {"works": True, "files": bool(found["files"]), "network": bool(found["network"]),
                  "processes": bool(found["processes"]), "why": ", ".join(map(str, found["files"]))[:500]}
    except (OSError, ValueError, KeyError, subprocess.SubprocessError) as exc:
        result = {**outside, "why": str(exc)}
    finally:
        shutil.rmtree(secret, ignore_errors=True)
        shutil.rmtree(folder, ignore_errors=True)
    if not result["works"] or result["files"] or result["network"] or result["processes"]:
        log.warning("The sandbox for programs is not complete on this computer: %s", result)
    return result


def strict(data_dir: str = "") -> bool:
    """Are files, network and other processes all out of reach?"""
    found = probe(str(data_dir or ""))
    return found["works"] and not (found["files"] or found["network"] or found["processes"])


def offline() -> bool:
    """Do programs run without a network?"""
    found = probe()
    return found["works"] and not found["network"]


def wrap(cmd: list[str], folder: str, data_dir: str | os.PathLike, *, programs: tuple[str, ...] = (),
         network: bool = False, port: int | None = None) -> list[str]:
    """The command line that runs ``cmd`` in a container – or ``cmd`` itself where that does not work at all."""
    if not probe()["works"]:
        return launcher.console_python(cmd)
    return _command(cmd, os.path.realpath(folder), str(data_dir), programs, network, port)
