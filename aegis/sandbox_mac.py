"""The macOS part of the sandbox (``aegis/sandbox.py``): Seatbelt, the sandbox built into macOS.

``/usr/bin/sandbox-exec`` starts a program under a profile. Apple calls the command deprecated but uses the same
mechanism for its own services, and other tools rely on it too. The profile forbids everything and then allows what
programs need:

* files: programs and libraries of the system, Homebrew and the developer tools are readable, only the program's own
  temporary folder is writable. Data folder, home folder, other volumes and the keychain are out of reach,
* network: none, not even UDP or sockets of other programs – or listening on one port, or everything for administrators,
* processes: no signals to processes outside and no look at their environment. The program can't ask other apps to do
  something for it either (Apple events, ``open``, ``launchctl``).

Nobody can promise that a future macOS still behaves like that. So ``strict()`` doesn't believe the profile but tries it
out once: a small program attempts all of it in the sandbox. Only if every attempt fails are programs of other users
allowed.
"""
from __future__ import annotations

import glob
import json
import logging
import os
import secrets
import socket
import subprocess
import sys
import tempfile
import threading
from pathlib import Path

from .sandbox import _inside, tool_folders

log = logging.getLogger("aegis.sandbox")

SANDBOX_EXEC = "/usr/bin/sandbox-exec"
# Programs, libraries and tools that are installed for everybody. Of Homebrew not etc and var: databases live there
SYSTEM = ("/bin", "/sbin", "/usr/bin", "/usr/sbin", "/usr/lib", "/usr/libexec", "/usr/share", "/System",
          "/Library/Apple", "/Library/Developer/CommandLineTools", "/Library/Frameworks", "/Library/Java", "/Library/Fonts",
          "/Applications/Xcode.app/Contents", "/private/var/db/timezone", "/private/var/db/dyld", "/private/var/select",
          "/private/etc/ssl",
          *(f"{root}/{name}" for root in ("/usr/local", "/opt/homebrew")
            for name in ("bin", "sbin", "lib", "libexec", "opt", "share", "include", "Cellar", "Caskroom", "Frameworks",
                         "go", "etc/ca-certificates")))
# Below /System lie other volumes too, among them (a second way to) the one with the home folders
VOLUMES, SYSTEM_PARTS = "/System/Volumes", ("/System/Volumes/Preboot/Cryptexes",)
FILES = ("/", "/dev/null", "/dev/zero", "/dev/random", "/dev/urandom", "/dev/autofs_nowait", "/private/etc/hosts",
         "/private/etc/localtime", "/private/etc/passwd", "/private/etc/group", "/private/etc/protocols",
         "/Library/Preferences/com.apple.dt.Xcode.plist",  # was the license of the compiler accepted?
         "/private/etc/services", "/private/etc/shells", "/private/etc/paths", "/private/etc/resolv.conf",
         "/private/var/run/resolv.conf", "/private/var/db/xcode_select_link")
# A tool in one of these must not open up what lies next to it
PRIVATE = ("/Users", "/etc", "/var", "/tmp", "/private/etc", "/private/var", "/private/tmp", "/usr/local/var",
           "/usr/local/etc", "/opt/homebrew/var", "/opt/homebrew/etc", "/Applications/Utilities")
LINKS = ("/etc", "/tmp", "/var", "/dev", "/private", "/private/etc", "/private/var", "/private/tmp", "/Library",
         "/Applications", "/opt", "/usr", "/usr/local", "/Users", "/private/var/run", "/private/var/db")

BASE = """(version 1)
(deny default)
; Not covered by the default: without these lines every program could read the environment of every other one
(deny process-info* nvram* iokit-get-properties file-map-executable)

; Programs may start others, which stay in the same sandbox
(allow process-fork)
(allow signal (target same-sandbox))
(allow process-info* (target self))

; What kind of computer is this? Not: arguments and environment of other processes (kern.procargs2)
(allow sysctl-read
  (sysctl-name-prefix "hw.") (sysctl-name-prefix "machdep.") (sysctl-name-prefix "vm.") (sysctl-name-prefix "kern.os")
  (sysctl-name "kern.argmax") (sysctl-name "kern.bootargs") (sysctl-name "kern.boottime") (sysctl-name "kern.hostname")
  (sysctl-name "kern.iossupportversion") (sysctl-name "kern.maxfiles") (sysctl-name "kern.maxfilesperproc")
  (sysctl-name "kern.maxproc") (sysctl-name "kern.maxprocperuid") (sysctl-name "kern.ngroups")
  (sysctl-name "kern.secure_kernel") (sysctl-name "kern.sysv.semmns") (sysctl-name "kern.tcsm_available")
  (sysctl-name "kern.tcsm_enable") (sysctl-name "kern.usrstack64") (sysctl-name "kern.version")
  (sysctl-name "kern.willshutdown") (sysctl-name "security.mac.lockdown_mode_state") (sysctl-name "sysctl.proc_cputype"))
(allow sysctl-write (sysctl-name "kern.tcsm_enable") (sysctl-name "kern.grade_cputype"))

; Only harmless services: users and groups, log, temporary folders. No keychain, clipboard, windows or starting of apps
(allow mach-lookup
  (global-name "com.apple.system.opendirectoryd.libinfo") (global-name "com.apple.system.opendirectoryd.membership")
  (global-name "com.apple.system.logger") (global-name "com.apple.logd")
  (global-name "com.apple.system.notification_center") (global-name "com.apple.bsd.dirhelper"))

; Shared memory and semaphores, as Python and OpenMP use them
(allow ipc-posix-sem)
(allow ipc-posix-shm-read-data (ipc-posix-name "apple.shm.notification_center"))
(allow ipc-posix-shm* (ipc-posix-name-regex #"^/(psm_|wnsm_|__KMP_REGISTERED_LIB_)"))

(allow file-write-data file-ioctl
  (require-all (vnode-type CHARACTER-DEVICE)
    (require-any (literal "/dev/null") (literal "/dev/zero") (literal "/dev/random") (literal "/dev/urandom"))))
(allow file-read* file-write-data (subpath "/dev/fd"))
(allow file-read-metadata (subpath "/dev/fd"))
"""

NETWORK = """
(allow network-outbound (remote ip "*:*"))
(allow network-outbound (literal "/private/var/run/mDNSResponder"))
(allow network-bind network-inbound (local ip "*:*"))
(allow system-socket)
(allow mach-lookup (global-name "com.apple.dnssd.service") (global-name "com.apple.trustd")
  (global-name "com.apple.trustd.agent") (global-name "com.apple.SystemConfiguration.configd")
  (global-name "com.apple.SystemConfiguration.DNSConfiguration"))
(allow sysctl-read (sysctl-name-prefix "net."))
"""


def real(path: str) -> str:
    """The path as the system core sees it (without links, in the spelling on the disk) – the profile compares with that."""
    path = os.path.realpath(path)
    try:
        import fcntl

        handle = os.open(path, os.O_RDONLY | os.O_NONBLOCK)
        try:
            return fcntl.fcntl(handle, fcntl.F_GETPATH, bytes(1024)).split(b"\0", 1)[0].decode() or path
        finally:
            os.close(handle)
    except (ImportError, AttributeError, OSError, UnicodeDecodeError):
        return path


def _developer_tools() -> list[str]:
    """Xcode under another name (e.g. a beta), as chosen with xcode-select."""
    chosen = "/private/var/db/xcode_select_link"
    path = real(chosen)
    return [path.removesuffix("/Developer")] if path != chosen and path.startswith(("/Applications/", "/Library/")) else []


def _parents(path: str) -> list[str]:
    return [str(parent) for parent in Path(path).parents]


def _readable(programs: tuple[str, ...], data_dir: str) -> list[str]:
    """Folders a program may read and run from, never with the data or a home folder inside."""
    private = [real(data_dir), real(os.path.expanduser("~"))]
    tools = [real(path) for path in tool_folders(programs, data_dir, PRIVATE)] + _developer_tools()
    tools += [real(os.environ[name]) for name in ("JAVA_HOME", "GOROOT") if os.path.isabs(os.environ.get(name, ""))]
    tools = [path for path in tools if path != "/" and not any(_inside(p, path) for p in PRIVATE)]
    ssl = [path for root in ("/usr/local", "/opt/homebrew") for path in glob.glob(f"{root}/etc/openssl*")]
    return [*SYSTEM, *ssl, *(path for path in tools if not any(_inside(p, path) for p in private))]


def _path(readable: list[str]) -> str:
    """PATH without folders that are closed to the program: some programs give up at the first one instead of searching on."""
    folders = [real(folder) for folder in os.environ.get("PATH", "").split(os.pathsep) if os.path.isabs(folder)]
    return os.pathsep.join(dict.fromkeys([*(f for f in folders if any(_inside(f, path) for path in readable)),
                                          "/usr/bin", "/bin", "/usr/sbin", "/sbin"]))


def profile(folder: str, data_dir: str, programs: tuple[str, ...] = (), network: bool = False,
            port: int | None = None) -> tuple[str, dict[str, str]]:
    """The profile and its parameters. Paths are always parameters: nothing in a name can change the rules."""
    params: dict[str, str] = {}

    def name(path: str) -> str:
        key = f"P{len(params)}"
        params[key] = path
        return f'(param "{key}")'

    folder = real(folder)
    readable = _readable(programs, data_dir)
    trees = " ".join(f"(subpath {name(path)})" for path in readable)
    own, secret = name(folder), name(real(data_dir))
    seen = {parent for path in (folder, *readable) for parent in _parents(path)} | set(LINKS)
    lines = [BASE,
             "; Reading and starting programs",
             f"(allow file-read* file-map-executable process-exec {trees})",
             f"(deny file-read* file-map-executable process-exec (subpath {name(VOLUMES)}))",
             "(allow file-read* file-map-executable process-exec "
             + " ".join(f"(subpath {name(path)})" for path in SYSTEM_PARTS) + ")",
             "(allow file-read* " + " ".join(f"(literal {name(path)})" for path in FILES) + ")",
             "; Folders on the way: that they exist, not what is in them",
             "(allow file-read-metadata " + " ".join(f"(literal {name(path)})" for path in sorted(seen)) + ")",
             "; Never the data of Ægis, whatever lies next to it",
             f"(deny file* process-exec (subpath {secret}))",
             "; The own folder",
             f"(allow file* process-exec (subpath {own}))",
             f"(deny file-write-setugid (subpath {own}))"]
    if network:
        lines.append(NETWORK)
    elif port:
        lines.append(f'(allow network-bind network-inbound (local ip "*:{int(port)}"))')
    return "\n".join(lines) + "\n", params


def wrap(cmd: list[str], folder: str, data_dir: str | os.PathLike, *, programs: tuple[str, ...] = (),
         network: bool = False, port: int | None = None) -> list[str]:
    """See ``aegis.sandbox.wrap``."""
    if _tried() is None:
        return list(cmd)
    tools = (cmd[0], *programs)
    return _start(*profile(folder, str(data_dir), tools, network, port),
                  ["/usr/bin/env", f"PATH={_path(_readable(tools, str(data_dir)))}", *cmd])


def _start(text: str, params: dict[str, str], cmd: list[str]) -> list[str]:
    return [SANDBOX_EXEC, *(part for key, path in params.items() for part in ("-D", f"{key}={path}")), "-p", text, *cmd]


# --- Does it hold? ----------------------------------------------------------------------------------------------------
# Runs in the sandbox and prints what worked. Everything but "own" must fail
PROBE = r"""
import ctypes, json, os, socket, sys
outside, secret, port, pid = sys.argv[1], sys.argv[2], int(sys.argv[3]), int(sys.argv[4])
def write(path):
    with open(path, "w") as f: f.write("x")
def read(path):
    with open(path) as f: f.read()
def connect():
    socket.create_connection(("127.0.0.1", port), 2).close()
def udp():
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM); s.sendto(b"x", ("127.0.0.1", port))
def environment():
    libc = ctypes.CDLL(None, use_errno=True)
    mib, size = (ctypes.c_int * 3)(1, 49, pid), ctypes.c_size_t(1 << 20)  # CTL_KERN, KERN_PROCARGS2
    if libc.sysctl(mib, 3, ctypes.create_string_buffer(size.value), ctypes.byref(size), None, 0): raise OSError("denied")
def service(name):
    libc, found = ctypes.CDLL(None), ctypes.c_uint()
    if libc.bootstrap_look_up(ctypes.c_uint.in_dll(libc, "bootstrap_port"), name, ctypes.byref(found)): raise OSError("denied")
tries = {"own": lambda: (write("probe.txt"), read("probe.txt")), "read": lambda: read(secret),
         "list": lambda: os.listdir(outside), "write": lambda: write(os.path.join(outside, "new")),
         "mode": lambda: os.chmod(secret, 0o644), "link": lambda: os.link(secret, "linked"),
         "remove": lambda: os.remove(secret), "users": lambda: os.listdir("/Users"),
         "connect": connect, "udp": udp, "signal": lambda: os.kill(pid, 0), "environment": environment,
         "keychain": lambda: service(b"com.apple.SecurityServer"),
         "apps": lambda: service(b"com.apple.coreservices.launchservicesd")}
worked = []
for name, attempt in tries.items():
    try:
        attempt()
        worked.append(name)
    except Exception:
        pass
print(json.dumps(worked))
"""

_lock = threading.Lock()
_result: frozenset[str] | None = None
_done = False


def _tried() -> frozenset[str] | None:
    """What a program could still do in the sandbox. None: the sandbox doesn't work here. Tried once."""
    global _result, _done
    with _lock:
        if not _done:
            _result, _done = _probe()
            if _result is None:
                log.warning("The macOS sandbox does not work here – only administrators may run programs, without a sandbox.")
            elif _result != {"own"}:
                log.warning("The macOS sandbox is incomplete here, still possible: %s", ", ".join(sorted(_result - {"own"})))
        return _result


def _probe() -> tuple[frozenset[str] | None, bool]:
    """(result, final?). An answer that comes too late (a very busy computer) is asked for again next time; until then
    programs run in the sandbox, but only those of administrators."""
    if not os.access(SANDBOX_EXEC, os.X_OK):
        return None, True
    with tempfile.TemporaryDirectory(prefix="aegis-probe-") as tmp, socket.socket() as server:
        outside, inside = os.path.join(tmp, "outside"), os.path.join(tmp, "inside")
        os.mkdir(outside)
        os.mkdir(inside)
        secret = os.path.join(outside, "secret.txt")
        Path(secret).write_text(secrets.token_hex(8))
        server.bind(("127.0.0.1", 0))
        server.listen()
        cmd = _start(*profile(inside, outside), [
            sys.executable, "-I", "-S", "-c", PROBE, os.path.realpath(outside), os.path.realpath(secret),
            str(server.getsockname()[1]), str(os.getpid())])
        try:
            done = subprocess.run(cmd, cwd=inside, capture_output=True, text=True, timeout=60, stdin=subprocess.DEVNULL,
                                  env={"PATH": "/usr/bin:/bin", "HOME": inside, "TMPDIR": inside})
        except subprocess.TimeoutExpired:
            return frozenset({"timeout"}), False
        except OSError:
            return None, True
    try:
        worked = frozenset(json.loads(done.stdout.strip().splitlines()[-1]))
    except (ValueError, IndexError):
        log.warning("Trying the macOS sandbox failed (%s): %s", done.returncode, done.stderr.strip()[-500:])
        return None, True
    return (worked if "own" in worked else None), True


def strict() -> bool:
    """Are files, network and other processes all out of reach?"""
    return _tried() == {"own"}


def offline() -> bool:
    """Do programs run without a network?"""
    tried = _tried()
    return tried is not None and not tried & {"connect", "udp", "timeout"}
