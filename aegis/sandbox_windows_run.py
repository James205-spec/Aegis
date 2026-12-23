"""Launcher of the sandbox on Windows (``aegis/sandbox_windows.py``): starts one program in an AppContainer.

    python -I -S sandbox_windows_run.py <settings> <program> [arguments …]

Unlike on Linux a process can't lock itself in, so the launcher stays: it creates the program inside the container,
passes on its own input and output, waits, and returns the exit code. Everything the program starts belongs to one job
object. Its only handle is held here – however the launcher ends, Windows then ends the whole job with it.

Runs on its own: standard library only, nothing from Ægis. If the container can't be set up, the program does not start.
"""
import ctypes
import hashlib
import json
import os
import re
import shutil
import socket
import struct
import subprocess
import sys
import threading
from ctypes import wintypes
from pathlib import Path

RELAY = Path(__file__).with_name("sandbox_windows_relay.py")
SHIM = Path(__file__).with_name("sandbox_windows_shim.py")
READ, MODIFY = 0x1200A9, 0x1301BF  # read and execute / the same plus write and delete
INHERIT = 3  # files and folders below
ALL_PACKAGES = "S-1-15-2-1"
INTERNET = "S-1-15-3-1"  # the capability internetClient: out to the internet, neither the home network nor this computer
CONTAINERS = "aegis.run."  # names of the containers: this and a number made from the folder
# Need things no container gets (names of their own for shared memory, the device NUL)
IMPOSSIBLE = {
    "bash": "Bash läuft in der Abschottung von Windows nicht. Schreibe das Skript in Python oder PowerShell.",
    "go": "Go übersetzt in der Abschottung von Windows nicht. Nimm Python, JavaScript oder C.",
}
PROGRAMS = "aegisPrograms"  # own capability: whoever has it may read the folders of the language runtimes


def _sid(prefix: str, name: str, parts: int) -> str:
    digest = hashlib.sha256(name.encode("utf-16-le")).digest()
    return "-".join([prefix, *map(str, struct.unpack("<8I", digest)[:parts])])


def container_sid(name: str) -> str:
    """The identity of a container is derived from its name (like DeriveAppContainerSidFromAppContainerName)."""
    return _sid("S-1-15-2", name.lower(), 7)


def capability_sid(name: str) -> str:
    """Like DeriveCapabilitySidsFromName. Any program may ask for a capability of its own making: it only opens what
    somebody has explicitly granted to it."""
    return _sid("S-1-15-3-1024", name.upper(), 8)


class SidAndAttributes(ctypes.Structure):
    _fields_ = [("sid", ctypes.c_void_p), ("attributes", wintypes.DWORD)]


class SecurityCapabilities(ctypes.Structure):
    _fields_ = [("container", ctypes.c_void_p), ("capabilities", ctypes.POINTER(SidAndAttributes)),
                ("count", wintypes.DWORD), ("reserved", wintypes.DWORD)]


class StartupInfo(ctypes.Structure):
    _fields_ = [("cb", wintypes.DWORD), ("reserved", wintypes.LPWSTR), ("desktop", wintypes.LPWSTR),
                ("title", wintypes.LPWSTR), ("x", wintypes.DWORD), ("y", wintypes.DWORD), ("width", wintypes.DWORD),
                ("height", wintypes.DWORD), ("columns", wintypes.DWORD), ("rows", wintypes.DWORD),
                ("fill", wintypes.DWORD), ("flags", wintypes.DWORD), ("show", wintypes.WORD),
                ("reserved_size", wintypes.WORD), ("reserved_data", ctypes.c_void_p), ("stdin", wintypes.HANDLE),
                ("stdout", wintypes.HANDLE), ("stderr", wintypes.HANDLE), ("attributes", ctypes.c_void_p)]


class ProcessInfo(ctypes.Structure):
    _fields_ = [("process", wintypes.HANDLE), ("thread", wintypes.HANDLE), ("pid", wintypes.DWORD),
                ("tid", wintypes.DWORD)]


class JobLimits(ctypes.Structure):  # JOBOBJECT_EXTENDED_LIMIT_INFORMATION
    _fields_ = [("process_time", ctypes.c_int64), ("job_time", ctypes.c_int64), ("flags", wintypes.DWORD),
                ("min_working_set", ctypes.c_size_t), ("max_working_set", ctypes.c_size_t),
                ("processes", wintypes.DWORD), ("affinity", ctypes.c_size_t), ("priority", wintypes.DWORD),
                ("scheduling", wintypes.DWORD), ("io", ctypes.c_uint64 * 6), ("process_memory", ctypes.c_size_t),
                ("job_memory", ctypes.c_size_t), ("peak_process", ctypes.c_size_t), ("peak_job", ctypes.c_size_t)]


class SecurityAttributes(ctypes.Structure):
    _fields_ = [("size", wintypes.DWORD), ("descriptor", ctypes.c_void_p), ("inherit", wintypes.BOOL)]


class Trustee(ctypes.Structure):
    _fields_ = [("multiple", ctypes.c_void_p), ("operation", ctypes.c_int), ("form", ctypes.c_int),
                ("type", ctypes.c_int), ("name", ctypes.c_void_p)]


class ExplicitAccess(ctypes.Structure):
    _fields_ = [("rights", wintypes.DWORD), ("mode", ctypes.c_int), ("inheritance", wintypes.DWORD),
                ("trustee", Trustee)]


if os.name == "nt":
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    advapi32 = ctypes.WinDLL("advapi32", use_last_error=True)
    kernel32.GetStdHandle.restype = wintypes.HANDLE
    kernel32.GetStdHandle.argtypes = [wintypes.DWORD]
    kernel32.CreateJobObjectW.restype = wintypes.HANDLE
    kernel32.CreateJobObjectW.argtypes = [ctypes.c_void_p, wintypes.LPCWSTR]
    kernel32.SetInformationJobObject.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD]
    kernel32.SetHandleInformation.argtypes = [wintypes.HANDLE, wintypes.DWORD, wintypes.DWORD]
    kernel32.InitializeProcThreadAttributeList.argtypes = [ctypes.c_void_p, wintypes.DWORD, wintypes.DWORD,
                                                           ctypes.POINTER(ctypes.c_size_t)]
    kernel32.UpdateProcThreadAttribute.argtypes = [ctypes.c_void_p, wintypes.DWORD, ctypes.c_size_t, ctypes.c_void_p,
                                                   ctypes.c_size_t, ctypes.c_void_p, ctypes.c_void_p]
    kernel32.CreateProcessW.argtypes = [wintypes.LPCWSTR, wintypes.LPWSTR, ctypes.c_void_p, ctypes.c_void_p,
                                        wintypes.BOOL, wintypes.DWORD, ctypes.c_void_p, wintypes.LPCWSTR,
                                        ctypes.POINTER(StartupInfo), ctypes.POINTER(ProcessInfo)]
    kernel32.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
    kernel32.GetExitCodeProcess.argtypes = [wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD)]
    kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
    kernel32.ExitProcess.argtypes = [wintypes.UINT]
    kernel32.LocalFree.argtypes = [ctypes.c_void_p]
    kernel32.TerminateJobObject.argtypes = [wintypes.HANDLE, wintypes.UINT]
    userenv = ctypes.WinDLL("userenv")
    userenv.CreateAppContainerProfile.argtypes = [wintypes.LPCWSTR] * 3 + [ctypes.c_void_p, wintypes.DWORD,
                                                                           ctypes.POINTER(ctypes.c_void_p)]
    userenv.DeleteAppContainerProfile.argtypes = [wintypes.LPCWSTR]
    userenv.GetAppContainerFolderPath.argtypes = [wintypes.LPCWSTR, ctypes.POINTER(ctypes.c_wchar_p)]
    kernel32.OpenJobObjectW.restype = wintypes.HANDLE
    kernel32.OpenJobObjectW.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.LPCWSTR]
    user32 = ctypes.WinDLL("user32", use_last_error=True)
    user32.CreateDesktopW.restype = wintypes.HANDLE
    user32.CreateDesktopW.argtypes = [wintypes.LPCWSTR, wintypes.LPCWSTR, ctypes.c_void_p, wintypes.DWORD,
                                      wintypes.DWORD, ctypes.c_void_p]
    advapi32.ConvertStringSecurityDescriptorToSecurityDescriptorW.argtypes = [
        wintypes.LPCWSTR, wintypes.DWORD, ctypes.POINTER(ctypes.c_void_p), ctypes.c_void_p]
    advapi32.GetSecurityDescriptorDacl.argtypes = [ctypes.c_void_p] * 4
    advapi32.FreeSid.argtypes = [ctypes.c_void_p]
    advapi32.ConvertStringSidToSidW.argtypes = [wintypes.LPCWSTR, ctypes.POINTER(ctypes.c_void_p)]
    advapi32.GetNamedSecurityInfoW.argtypes = [wintypes.LPCWSTR, ctypes.c_int, wintypes.DWORD, ctypes.c_void_p,
                                               ctypes.c_void_p, ctypes.POINTER(ctypes.c_void_p), ctypes.c_void_p,
                                               ctypes.POINTER(ctypes.c_void_p)]
    advapi32.SetNamedSecurityInfoW.argtypes = [wintypes.LPWSTR, ctypes.c_int, wintypes.DWORD, ctypes.c_void_p,
                                               ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p]
    advapi32.SetEntriesInAclW.argtypes = [wintypes.ULONG, ctypes.POINTER(ExplicitAccess), ctypes.c_void_p,
                                          ctypes.POINTER(ctypes.c_void_p)]
    advapi32.ConvertSecurityDescriptorToStringSecurityDescriptorW.argtypes = [
        ctypes.c_void_p, wintypes.DWORD, wintypes.DWORD, ctypes.POINTER(wintypes.LPWSTR), ctypes.c_void_p]

FILE_OBJECT, REGISTRY_KEY, DACL = 1, 4, 4


def in_use(name: str) -> bool:
    job = kernel32.OpenJobObjectW(4, False, "Local\\" + name)
    if job:
        kernel32.CloseHandle(job)
    return bool(job)


def _check(ok) -> None:
    if not ok:
        raise ctypes.WinError(ctypes.get_last_error())


def _status(code: int) -> None:
    if code:
        raise ctypes.WinError(code)


def _to_sid(text: str) -> ctypes.c_void_p:
    sid = ctypes.c_void_p()
    _check(advapi32.ConvertStringSidToSidW(text, ctypes.byref(sid)))
    return sid


def permissions(path: str) -> str:
    """Who may do what with a file or folder, in the notation of Windows (SDDL)."""
    descriptor, text = ctypes.c_void_p(), wintypes.LPWSTR()
    _status(advapi32.GetNamedSecurityInfoW(path, FILE_OBJECT, DACL, None, None, None, None, ctypes.byref(descriptor)))
    try:
        _check(advapi32.ConvertSecurityDescriptorToStringSecurityDescriptorW(descriptor, 1, DACL, ctypes.byref(text), None))
        value = text.value or ""
        kernel32.LocalFree(ctypes.cast(text, ctypes.c_void_p))
        return value
    finally:
        kernel32.LocalFree(descriptor)


def grant(path: str, sid: str, rights: int) -> None:
    """Adds one entry to the permissions of a folder and everything in it; the existing ones stay."""
    dacl, descriptor, changed = ctypes.c_void_p(), ctypes.c_void_p(), ctypes.c_void_p()
    _status(advapi32.GetNamedSecurityInfoW(path, FILE_OBJECT, DACL, None, None, ctypes.byref(dacl), None,
                                           ctypes.byref(descriptor)))
    owner = _to_sid(sid)
    try:
        entry = ExplicitAccess(rights, 1, INHERIT if os.path.isdir(path) else 0, Trustee(None, 0, 0, 0, owner))
        _status(advapi32.SetEntriesInAclW(1, ctypes.byref(entry), dacl, ctypes.byref(changed)))
        _status(advapi32.SetNamedSecurityInfoW(path, FILE_OBJECT, DACL, None, None, changed, None))
    finally:
        for pointer in (owner, changed, descriptor):
            if pointer:
                kernel32.LocalFree(pointer)


def _descriptor(text: str) -> ctypes.c_void_p:
    descriptor = ctypes.c_void_p()
    _check(advapi32.ConvertStringSecurityDescriptorToSecurityDescriptorW(text, 1, ctypes.byref(descriptor), None))
    return descriptor


def hide_key(key: str) -> None:
    """Closes a registry key to containers. A label or an entry that forbids it is not enough: Windows skips both where
    an entry lets every app in. So exactly these entries go, and the key no longer inherits them."""
    descriptor, text = ctypes.c_void_p(), wintypes.LPWSTR()
    _status(advapi32.GetNamedSecurityInfoW(key, REGISTRY_KEY, DACL, None, None, None, None, ctypes.byref(descriptor)))
    _check(advapi32.ConvertSecurityDescriptorToStringSecurityDescriptorW(descriptor, 1, DACL, ctypes.byref(text), None))
    entries = re.findall(r"\([^()]*\)", text.value or "")
    others = [entry for entry in entries if not re.search(r";(AC|S-1-15-[23]-[\d-]+)\)$", entry)]
    print(text.value, others)
    if len(others) in (0, len(entries)):
        return
    changed = _descriptor("D:P" + "".join(others))
    present, dacl, default = wintypes.BOOL(), ctypes.c_void_p(), wintypes.BOOL()
    _check(advapi32.GetSecurityDescriptorDacl(changed, ctypes.byref(present), ctypes.byref(dacl), ctypes.byref(default)))
    _status(advapi32.SetNamedSecurityInfoW(key, REGISTRY_KEY, DACL | 0x80000000, None, None, dacl, None))


def own_desktop(name: str, sid: str) -> int:
    """An invisible desktop for the program: on the one of the user it could take pictures of the screen. The label (low
    integrity) is the level every container runs at."""
    descriptor = _descriptor(f"D:(A;;GA;;;OW)(A;;GA;;;{sid})S:(ML;;NW;;;LW)")
    attributes = SecurityAttributes(ctypes.sizeof(SecurityAttributes), descriptor, False)
    desktop = user32.CreateDesktopW(name, None, None, 0, 0x10000000, ctypes.byref(attributes))
    _check(desktop)
    return desktop


class Container:
    """One container with its job. The identity depends on the folder: translating and running a program are two
    starts in the same folder, and the second one must not have to change permissions again – by then the folder holds
    what the program has put there."""

    def __init__(self, spec: dict) -> None:
        folder = os.path.realpath(spec["folder"])
        self.name = CONTAINERS + hashlib.sha256(folder.lower().encode()).hexdigest()[:32]
        sid, created = container_sid(self.name), ctypes.c_void_p()
        # The name of the job tells whether a container is still in use (sandbox_windows.sweep)
        self.job = wintypes.HANDLE(kernel32.CreateJobObjectW(None, "Local\\" + self.name))
        _check(self.job)
        # Windows only starts containers it has registered (a key in the registry and an empty folder of its own)
        result = userenv.CreateAppContainerProfile(self.name, "Ægis", "Ægis", None, 0, ctypes.byref(created))
        if created:
            advapi32.FreeSid(created)
        if result and result & 0xFFFFFFFF != 0x800700B7:  # it exists already
            raise ctypes.WinError(result & 0xFFFF)
        own = ctypes.c_wchar_p()
        if userenv.GetAppContainerFolderPath(sid, ctypes.byref(own)):
            raise OSError("the container has no folder")
        self.folder = own.value
        if sid not in permissions(folder):
            grant(folder, sid, MODIFY)
        self.sid = _to_sid(sid)
        names = [capability_sid(PROGRAMS), *([INTERNET] if spec["network"] else [])]
        self.sids = [_to_sid(name) for name in names]
        self.desktop = own_desktop(self.name, sid)
        self.entries = (SidAndAttributes * len(names))(*(SidAndAttributes(sid, 4) for sid in self.sids))
        self.capabilities = SecurityCapabilities(self.sid, self.entries, len(names), 0)
        limits = JobLimits()
        # ends with its last handle, number of processes, memory of all together, no error dialogs
        limits.flags = 0x2000 | 0x8 | 0x200 | 0x400
        limits.processes, limits.job_memory = spec["processes"], spec["memory"]
        _check(kernel32.SetInformationJobObject(self.job, 9, ctypes.byref(limits), ctypes.sizeof(limits)))
        # none of: windows of others, clipboard, display settings, desktops, shutting down
        if os.environ.get("AEGIS_X") == "ui":
            _check(kernel32.SetInformationJobObject(self.job, 4, ctypes.byref(wintypes.DWORD(0xFF)), 4))

    def start(self, cmd: list[str], stdin: int, stdout: int, stderr: int) -> int:
        """Starts a program in the container; only these three handles are passed on. Returns the process handle."""
        streams = [h for h in dict.fromkeys((stdin, stdout, stderr)) if h]
        for handle in streams:
            _check(kernel32.SetHandleInformation(handle, 1, 1))
        handles = (wintypes.HANDLE * len(streams))(*streams)
        jobs = (wintypes.HANDLE * 1)(self.job)
        wanted = [(0x20009, self.capabilities), (0x2000D, jobs)] + ([(0x20002, handles)] if streams else [])
        size = ctypes.c_size_t()
        kernel32.InitializeProcThreadAttributeList(None, len(wanted), 0, ctypes.byref(size))
        attributes = ctypes.create_string_buffer(size.value)
        _check(kernel32.InitializeProcThreadAttributeList(attributes, len(wanted), 0, ctypes.byref(size)))
        for key, value in wanted:
            _check(kernel32.UpdateProcThreadAttribute(attributes, 0, key, ctypes.byref(value), ctypes.sizeof(value),
                                                      None, None))
        info = StartupInfo(cb=ctypes.sizeof(StartupInfo), flags=0x100, desktop=self.name, stdin=stdin, stdout=stdout, stderr=stderr,
                           attributes=ctypes.cast(attributes, ctypes.c_void_p))
        process = ProcessInfo()
        line = ctypes.create_unicode_buffer(subprocess.list2cmdline(cmd))
        # extended start information, no console window
        _check(kernel32.CreateProcessW(None, line, None, None, bool(streams), 0x80000 | 0x08000000, None, None,
                                       ctypes.byref(info), ctypes.byref(process)))
        kernel32.CloseHandle(process.thread)
        return process.process


    def end(self, code: int) -> None:
        """Ends what the program has left running and removes the registration."""
        kernel32.TerminateJobObject(self.job, code)
        userenv.DeleteAppContainerProfile(self.name)


def bridge(container: Container, port: int, inner: int) -> None:
    """Windows lets nobody outside connect to a port inside a container. So a small helper inside talks to the test
    server and passes everything through a pipe; only when the server answers does this side open the port."""
    import msvcrt

    import importlib.util

    module = importlib.util.spec_from_file_location("relay", RELAY)
    relay = importlib.util.module_from_spec(module)
    module.loader.exec_module(relay)
    (down_read, down_write), (up_read, up_write) = os.pipe(), os.pipe()
    python = [sys.executable, "-I", "-S", "-c", RELAY.read_text(encoding="utf-8"), str(inner)]
    container.start(console_python(python), msvcrt.get_osfhandle(down_read), msvcrt.get_osfhandle(up_write), 0)
    os.close(down_read)
    os.close(up_write)
    threading.Thread(target=relay.outside, args=(os.fdopen(up_read, "rb"), os.fdopen(down_write, "wb"), port),
                     daemon=True).start()


def console_python(cmd: list[str]) -> list[str]:
    """The app runs with pythonw.exe; programs whose output is wanted need python.exe next to it."""
    folder, name = os.path.split(cmd[0])
    sibling = os.path.join(folder, "python.exe")
    return [sibling, *cmd[1:]] if name.lower() == "pythonw.exe" and os.path.isfile(sibling) else cmd


def free_port() -> int:
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return probe.getsockname()[1]


# Node reads other programs through named pipes with names a container may not use – and tries again for ever.
# An error is better than a program that hangs. Without output to read (stdio "inherit" or "ignore") they do run.
NODE_SHIM = """
const child = require('child_process'), fs = require('fs'), os = require('os'), path = require('path');
const nothing = () => fs.openSync(path.join(os.tmpdir(), 'nul.txt'), 'a+');
const allowed = (options, standard) => {
  let stdio = (options && options.stdio) || standard;
  if (!Array.isArray(stdio)) stdio = [stdio, stdio, stdio];
  stdio = stdio.map((one) => (one === 'ignore' ? nothing() : one));
  if (stdio.some((one) => one == null || one === 'pipe' || one === 'overlapped' || one === 'ipc'))
    throw new Error("In der Abschottung von Windows kann Node die Ausgabe anderer Programme nicht lesen (stdio 'inherit' geht).");
  return { ...options, stdio };
};
const { ChildProcess } = child, start = ChildProcess.prototype.spawn;
ChildProcess.prototype.spawn = function (options) { return start.call(this, allowed(options, 'pipe')); };
const sync = child.spawnSync;
child.spawnSync = (file, args, options) => {
  if (!Array.isArray(args)) [args, options] = [[], args];
  return sync(file, args, allowed(options, 'pipe'));
};
for (const name of ['execSync', 'execFileSync']) {
  const run = child[name];
  child[name] = (file, ...rest) => {
    const last = rest.length - 1, given = last >= 0 && rest[last] && !Array.isArray(rest[last]) ? rest.pop() : {};
    return run(file, ...rest, allowed(given, 'pipe'));
  };
}
"""


def environment(container: Container, port: int, inner: int) -> None:
    """The environment comes from Ægis (already without its secrets); here only what the container changes."""
    own = container.folder  # <local app data>/Packages/<name>/AC, Windows itself sets TEMP to the folder Temp in it
    for folder in ("Temp", "shim"):
        os.makedirs(os.path.join(own, folder), exist_ok=True)
    shutil.copyfile(SHIM, os.path.join(own, "shim", "sitecustomize.py"))
    node = os.path.join(own, "shim", "node.js")
    Path(node).write_text(NODE_SHIM, encoding="utf-8")
    os.environ.pop("__PYVENV_LAUNCHER__", None)
    os.environ.update({"LOCALAPPDATA": str(Path(own).parents[2]), "APPDATA": own, "TMPDIR": os.path.join(own, "Temp"),
                       "PYTHONPATH": os.path.join(own, "shim"),
                       # Node resolves every folder up to C:\\Users, which the container may not look at
                       "NODE_OPTIONS": "--preserve-symlinks --preserve-symlinks-main --require "
                                       + json.dumps(node, ensure_ascii=False)})
    for name, value in list(os.environ.items()):
        if port and value == str(port):
            os.environ[name] = str(inner)


def with_shim(cmd: list[str]) -> list[str]:
    """``python -I`` would skip the shim. The parts of -I that matter here (nothing from the current folder, no folder
    of the user) stay; the environment is a clean one anyway."""
    if os.path.basename(cmd[0]).lower() == "python.exe" and cmd[1:2] == ["-I"]:
        return [cmd[0], "-s", "-P", *cmd[2:]]
    if os.path.basename(cmd[0]).lower() == "node.exe" and "--test" in cmd:  # else one more Node per file, read by pipe
        return [cmd[0], "--experimental-test-isolation=none", *cmd[1:]]
    return cmd


def complain(text: str) -> None:
    try:
        os.write(2, (text + "\n").encode())
    except OSError:
        pass


def main(argv: list[str]) -> int:
    try:
        spec, cmd = json.loads(argv[0]), console_python(argv[1:])
        reason = IMPOSSIBLE.get(os.path.splitext(os.path.basename(cmd[0]))[0].lower())
        if reason:
            complain(reason)
            return 126
        found = shutil.which(cmd[0])
        if not found:
            complain(f"Programm „{cmd[0]}“ nicht gefunden.")
            return 127
        container = Container(spec)
        inner = free_port() if spec["port"] else 0
        environment(container, spec["port"], inner)
    except (OSError, ValueError, KeyError, IndexError) as exc:
        complain(f"Abschottung nicht möglich, das Programm startet nicht: {exc}")
        return 126
    try:
        streams = [kernel32.GetStdHandle(number & 0xFFFFFFFF) or 0 for number in (-10, -11, -12)]
        process = container.start(with_shim([found, *cmd[1:]]), *streams)
        if spec["port"]:
            bridge(container, spec["port"], inner)
    except OSError as exc:
        container.end(126)
        complain(f"Programm „{cmd[0]}“ lässt sich nicht abgeschottet starten: {exc}")
        return 126
    kernel32.WaitForSingleObject(process, 0xFFFFFFFF)
    code = wintypes.DWORD()
    kernel32.GetExitCodeProcess(process, ctypes.byref(code))
    if code.value >= 0xC0000000:
        complain(f"Das Programm ist abgestürzt ({code.value:#x}). Manche Programme vertragen die Abschottung von Windows nicht.")
    container.end(code.value)
    kernel32.ExitProcess(code.value)  # exit codes like 0xC0000005 are too big for sys.exit
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
