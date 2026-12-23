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
terminal on the server anyway (``aegis/team/code.py``). macOS and Windows have no such sandbox.

The restriction applies to the process that asks for it, and to everything it starts. So a small launcher
(``sandbox_run.py``) restricts itself and then becomes the program.

Not covered by Landlock: changing the mode or owner of files (``chmod``) and UDP. A program can therefore still disturb
the service, but not read or change its data.
"""
from __future__ import annotations

import glob
import json
import os
import shutil
import subprocess
import sys
from functools import lru_cache
from pathlib import Path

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
    return abi() >= STRICT_ABI


def offline() -> bool:
    """Do programs run without a network?"""
    return network_namespace() or abi() >= NET_ABI


def _inside(path: str, folder: str) -> bool:
    return path == folder or path.startswith(folder.rstrip("/") + "/")


def _readable(programs: tuple[str, ...], data_dir: str) -> list[str]:
    """Folders a program may read and run from. Tools outside /usr (e.g. /opt/node/bin/node) bring their own folder
    along – unless that would open up the data folder or a whole home folder."""
    home = os.path.realpath(os.path.expanduser("~"))
    private = [os.path.realpath(data_dir), "/etc", "/run", "/var", "/proc", "/tmp"]
    roots = [*SYSTEM, *(p for name in SETTINGS for p in glob.glob(f"/etc/{name}")), *FACTS]
    extra = {os.path.realpath(p) for p in (sys.prefix, sys.exec_prefix, sys.base_prefix, sys.base_exec_prefix)}
    for program in programs:
        found = shutil.which(program)
        if not found:
            continue
        for path in {os.path.abspath(found), os.path.realpath(found)}:
            folder = os.path.dirname(path)
            extra.add(os.path.dirname(folder) if os.path.basename(folder) in ("bin", "cmd") else path)
    for path in sorted(extra):
        if path == "/" or _inside(home, path) or any(_inside(p, path) for p in private):
            continue
        roots.append(path)
    data = private[0]
    return [p for p in roots if not _inside(data, os.path.realpath(p)) and os.path.exists(p)]


def wrap(cmd: list[str], folder: str, data_dir: str | os.PathLike, *, programs: tuple[str, ...] = (),
         network: bool = False, port: int | None = None) -> list[str]:
    """The command line that runs ``cmd`` in the sandbox, as far as this computer has one.

    ``folder`` is the only place the program may write to. ``network``: connections are allowed (installing packages,
    test server of an administrator). ``port``: without a network, but it may listen on this one port."""
    isolate = [] if network or port or not network_namespace() else ["unshare", "-rn"]
    if not abi():
        return [*isolate, *cmd]
    spec = {"write": [os.path.realpath(folder)], "read": _readable((cmd[0], *programs), str(data_dir)),
            "devices": [d for d in DEVICES if os.path.exists(d)], "network": network, "port": port or 0}
    return [*isolate, sys.executable, "-I", "-S", str(LAUNCHER), json.dumps(spec), *cmd]
