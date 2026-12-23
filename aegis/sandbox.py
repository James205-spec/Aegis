"""Keeps programs written by the AI team or by users away from the data of Ægis.

Programs from a code workspace run under the same system account as Ægis itself. File permissions therefore protect
nothing: such a program could read the master key, the databases or the environment of the server. On Linux this module
puts a **Landlock** sandbox around them. It needs no root and no namespaces, so it also works inside the hardened systemd
service and in Docker:

* files: programs and libraries of the system are readable, only the program's own temporary folder is writable;
  everything else (data folder, credentials, home folders, ``/proc`` of other processes) cannot be opened,
* network: no TCP connections (kernel 6.7+), plus a network namespace of its own where the system allows it,
* processes: no signals to processes outside, no abstract sockets (kernel 6.12+); reading or tracing them is refused.

``strict()`` says whether all of that is available. Without it only administrators may run programs – they can open a
terminal on the server anyway (``aegis/team/code.py``).

macOS and Windows bring their own part, one module each (``BACKENDS``), with the same three functions as here:
``strict()``, ``offline()`` and ``wrap()``. As long as a module is missing, programs there run without a sandbox and
``strict()`` says no. Everybody else only talks to this module.

The restriction applies to the process that asks for it, and to everything it starts. So a small launcher
(``sandbox_run.py``) restricts itself and then becomes the program.

Not covered by Landlock: changing the mode or owner of files (``chmod``) and UDP. A program can therefore still disturb
the service, but not read or change its data.
"""
from __future__ import annotations

import glob
import importlib
import json
import os
import shutil
import subprocess
import sys
from functools import lru_cache
from pathlib import Path
from types import ModuleType

# System → module with its part. The functions there take the same arguments and give the same answers as the ones below
BACKENDS = {"darwin": "sandbox_mac", "win32": "sandbox_windows"}
LAUNCHER = Path(__file__).with_name("sandbox_run.py")
STRICT_ABI = 6  # Linux 6.12: files including truncate, TCP, signals and abstract sockets
NET_ABI = 4     # Linux 6.7: TCP
# Programs and libraries. Of /etc only what programs need: a folder like /etc/aegis holds the settings of the service
SYSTEM = ("/usr", "/lib", "/lib32", "/lib64", "/libx32", "/bin", "/sbin", "/nix/store")
SETTINGS = ("ld.so.cache", "ld.so.conf", "ld.so.conf.d", "ld.so.preload", "alternatives", "ssl", "ca-certificates", "pki",
            "localtime", "timezone", "passwd", "group", "nsswitch.conf", "resolv.conf", "hosts", "host.conf", "gai.conf",
            "services", "protocols", "mime.types", "magic", "locale.alias", "os-release", "fonts", "php*", "perl", "R",
            "python3*", "java*", "lua", "bash.bashrc", "inputrc", "terminfo", "crypto-policies")
DEVICES = ("/dev/null", "/dev/zero", "/dev/full", "/dev/random", "/dev/urandom")
FACTS = ("/proc/meminfo", "/proc/cpuinfo", "/proc/stat", "/proc/version", "/proc/loadavg", "/proc/filesystems",
         "/sys/devices/system/cpu", "/sys/kernel/mm/transparent_hugepage")


def backend() -> ModuleType | None:
    """The part for macOS or Windows, None on Linux and where there is none (yet)."""
    name = BACKENDS.get(sys.platform)
    if not name:
        return None
    try:
        return importlib.import_module(f"{__package__}.{name}")
    except ModuleNotFoundError as exc:
        if exc.name != f"{__package__}.{name}":
            raise
        return None


@lru_cache(maxsize=1)
def abi() -> int:
    """Version of Landlock in this kernel, 0 without it (also when it is compiled in but switched off)."""
    if not sys.platform.startswith("linux"):
        return 0
    try:
        done = subprocess.run([sys.executable, "-I", "-S", str(LAUNCHER), "--abi"], capture_output=True, text=True,
                              timeout=20)
        return max(0, int(done.stdout.strip() or 0)) if done.returncode == 0 else 0
    except (OSError, ValueError, subprocess.SubprocessError):
        return 0


@lru_cache(maxsize=1)
def network_namespace() -> bool:
    """May a program get a network of its own (empty)? Needs user namespaces."""
    if not sys.platform.startswith("linux") or not shutil.which("unshare"):
        return False
    try:
        return subprocess.run(["unshare", "-rn", "true"], capture_output=True, timeout=5).returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


def strict() -> bool:
    """Are files, network and other processes all out of reach?"""
    other = backend()
    return other.strict() if other else abi() >= STRICT_ABI


def offline() -> bool:
    """Do programs run without a network?"""
    other = backend()
    return other.offline() if other else network_namespace() or abi() >= NET_ABI


def _inside(path: str, folder: str) -> bool:
    path, folder = os.path.normcase(path), os.path.normcase(folder)
    return path == folder or path.startswith(folder.rstrip(os.sep) + os.sep)


def _readable(programs: tuple[str, ...], data_dir: str) -> list[str]:
    """Folders a program may read and run from."""
    roots = [*SYSTEM, *(p for name in SETTINGS for p in glob.glob(f"/etc/{name}")), *FACTS,
             *tool_folders(programs, data_dir, ("/etc", "/run", "/var", "/proc", "/tmp"))]
    data = os.path.realpath(data_dir)
    return [p for p in roots if not _inside(data, os.path.realpath(p)) and os.path.exists(p)]


def tool_folders(programs: tuple[str, ...], data_dir: str, private: tuple[str, ...] = ()) -> list[str]:
    """Folders of Python and of the given programs, for all systems. Tools outside the system folders (e.g.
    /opt/node/bin/node) bring their own folder along – unless that would open up the data folder, a whole home folder or
    one of the ``private`` folders."""
    keep = [os.path.realpath(os.path.expanduser("~")), os.path.realpath(data_dir), *private]
    extra = {os.path.realpath(p) for p in (sys.prefix, sys.exec_prefix, sys.base_prefix, sys.base_exec_prefix)}
    for program in programs:
        found = shutil.which(program)
        if not found:
            continue
        for path in {os.path.abspath(found), os.path.realpath(found)}:
            folder = os.path.dirname(path)
            above = os.path.dirname(folder)
            if os.path.basename(folder) not in ("bin", "cmd"):
                extra.add(path)
            else:  # next to ~/.local/bin and ~/.cargo/bin lie data and tokens of other programs
                extra.add(folder if os.path.basename(above) in (".local", ".cargo") else above)
    return [path for path in sorted(extra) if os.path.dirname(path) != path and not any(_inside(p, path) for p in keep)]


def wrap(cmd: list[str], folder: str, data_dir: str | os.PathLike, *, programs: tuple[str, ...] = (),
         network: bool = False, port: int | None = None) -> list[str]:
    """The command line that runs ``cmd`` in the sandbox, as far as this computer has one.

    ``folder`` is the only place the program may write to. ``network``: connections are allowed (installing packages,
    test server of an administrator). ``port``: without a network, but it may listen on this one port."""
    other = backend()
    if other:
        return other.wrap(cmd, folder, data_dir, programs=programs, network=network, port=port)
    isolate = [] if network or port or not network_namespace() else ["unshare", "-rn"]
    if not abi():
        return [*isolate, *cmd]
    spec = {"write": [os.path.realpath(folder)], "read": _readable((cmd[0], *programs), str(data_dir)),
            "devices": [d for d in DEVICES if os.path.exists(d)], "network": network, "port": port or 0}
    return [*isolate, sys.executable, "-I", "-S", str(LAUNCHER), json.dumps(spec), *cmd]
