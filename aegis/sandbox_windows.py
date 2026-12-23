"""The Windows part of the sandbox (``aegis/sandbox.py``): programs run in an **AppContainer**.

This is the mechanism behind Store apps and the tabs of Edge and Chrome. It needs no administrator rights:

* files: a container may only open what its own identity has been granted. That is the program's temporary folder, plus
  – for every app – Windows and the program folders. The data folder, the user's documents and the browser profile are
  closed, although the program runs under the same account,
* network: without a capability no connections at all; with ``network`` only out to the internet, never to this computer
  or the home network. A test server is reached through a helper (``sandbox_windows_relay.py``),
* processes: other processes can't be opened. A job object limits memory and the number of processes and ends everything
  the program has started together with the launcher (``sandbox_windows_run.py``).

Two things stay open, Windows lets every app do them: taking pictures of the screen, and reading most settings of the
account in the registry, its environment variables among them. (Closing them was tried: without windows neither Python nor
Node starts, and without the settings PowerShell doesn't.) So ``strict()`` is never true here, and only administrators may
run programs – but theirs run in the container too.

Nothing here is believed, it is tried out: ``probe()`` starts a program that attacks files, a port and the process of Ægis.

Language runtimes outside ``C:\\Program Files`` (e.g. Python under ``%LOCALAPPDATA%``) are closed to a container too. Their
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
import threading
import time
from functools import lru_cache
from pathlib import Path

from . import sandbox_windows_run as launcher
from .config import Config
from .sandbox import _inside, tool_folders

log = logging.getLogger("aegis.sandbox")

LAUNCHER = Path(launcher.__file__)
MEMORY = 3 * 1024 ** 3   # of a program with everything it starts
PROCESSES = 200
PROBE_SECONDS = 60
RETRY_SECONDS = 300
NO_WINDOW = 0x08000000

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
    return any(kernel32.OpenProcess(right, False, want['pid']) for right in (0x1, 0x2, 0x8, 0x10, 0x20, 0x40, 0x400, 0x1000))
with open('probe.txt', 'w') as file:
    file.write('x')
print(json.dumps({'files': [p for p in want['read'] if reached(lambda: look(p))]
                  + [p for p in want['write'] if reached(lambda: write(p))],
                  'network': reached(connect), 'processes': reached(process)}))
"""


def _runtimes(programs: tuple[str, ...], data_dir: str) -> list[str]:
    """Folders of the language runtimes a program needs. A program lying loose in a folder brings the whole folder along,
    but never a home folder or one directly in it (downloads, documents)."""
    home = os.path.realpath(os.path.expanduser("~"))
    private = [home, os.path.realpath(data_dir), os.path.realpath(tempfile.gettempdir())]
    folders = {os.path.dirname(p) if os.path.isfile(p) else p for p in tool_folders(programs, data_dir)}
    return sorted(f for f in folders if os.path.dirname(f) not in (f, home) and not any(_inside(p, f) for p in private))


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


def _command(cmd: list[str], folder: str, data_dir: str, programs: tuple[str, ...], network: bool,
             port: int | None) -> list[str]:
    sweep()
    for path in _runtimes((cmd[0], *programs), data_dir):
        if not _inside(path, folder):
            _readable(path)
    spec = {"folder": folder, "network": network, "port": port or 0, "memory": MEMORY, "processes": PROCESSES}
    return [sys.executable, "-I", "-S", str(LAUNCHER), json.dumps(spec), *cmd]


def sweep() -> None:
    """Removes what containers whose launcher was killed (time limit, stopped test server) have left behind: their
    registration and their temporary files."""
    try:
        for left in Path(os.environ.get("LOCALAPPDATA") or "-", "Packages").glob(launcher.CONTAINERS + "*"):
            if not launcher.in_use(left.name):
                launcher.userenv.DeleteAppContainerProfile(left.name)
    except OSError as exc:
        log.info("Old containers stay: %s", exc)


def _attack() -> dict:
    data_dir = str(Config.from_env().data_dir)
    secret, folder = tempfile.mkdtemp(prefix="aegis-probe-"), tempfile.mkdtemp(prefix="aegis-probe-")
    try:
        with socket.socket() as server:
            server.bind(("127.0.0.1", 0))
            server.listen()
            file = os.path.join(secret, "secret.txt")
            Path(file).write_text("secret")
            read, write = [secret, file], [file, os.path.join(secret, "new.txt")]
            if os.path.isdir(data_dir):
                read += [data_dir, *(entry.path for entry in list(os.scandir(data_dir))[:200])]
                write.append(os.path.join(data_dir, f"probe-{secrets.token_hex(8)}"))
            attack = {"read": read, "write": write, "port": server.getsockname()[1], "pid": os.getpid()}
            Path(folder, "probe.py").write_text(PROBE, encoding="utf-8")
            Path(folder, "attack.json").write_text(json.dumps(attack), encoding="utf-8")
            cmd = _command([sys.executable, "-I", "probe.py"], folder, data_dir, (), False, None)
            done = subprocess.run(cmd, cwd=folder, capture_output=True, text=True, encoding="utf-8", errors="replace",
                                  timeout=PROBE_SECONDS, stdin=subprocess.DEVNULL, creationflags=NO_WINDOW)
        if done.returncode:
            return {"works": False, "why": f"exit code {done.returncode}: {(done.stderr or done.stdout).strip()[-500:]}"}
        return {"works": True, "why": "", **json.loads(done.stdout)}
    except (OSError, ValueError, subprocess.SubprocessError) as exc:
        return {"works": False, "why": str(exc)}
    finally:
        shutil.rmtree(secret, ignore_errors=True)
        shutil.rmtree(folder, ignore_errors=True)


_probed: tuple[float, dict] | None = None
_probing = threading.Lock()


def probe() -> dict:
    """What a program in the container reaches on this computer: ``{"works", "why", "files", "network", "processes"}``.
    A success counts until Ægis ends, a failure is tried again after a while."""
    global _probed
    if sys.platform != "win32":
        return {"works": False, "why": "not Windows"}
    with _probing:
        if not _probed or (not _probed[1]["works"] and time.monotonic() - _probed[0] > RETRY_SECONDS):
            found = _attack()
            _probed = time.monotonic(), found
            if not found["works"]:
                log.warning("Programs run without a sandbox on this computer: %s", found["why"])
            elif found["files"] or found["network"] or found["processes"]:
                log.warning("The sandbox for programs has holes on this computer: %s", found)
        return _probed[1]


def strict() -> bool:
    """Is everything out of reach? Never on Windows: the screen and the settings of the account stay readable."""
    return False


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
