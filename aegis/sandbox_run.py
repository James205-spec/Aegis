"""Launcher of the sandbox (``aegis/sandbox.py``): restricts itself with Landlock, then becomes the program.

    python -I -S sandbox_run.py --abi                 prints the version of Landlock in this kernel
    python -I -S sandbox_run.py <settings> <program> [arguments …]

Runs on its own: standard library only, nothing from Ægis. If the restriction fails, the program does not start.
"""
import ctypes
import json
import os
import stat
import sys

# The same numbers on every architecture
CREATE_RULESET, ADD_RULE, RESTRICT_SELF = 444, 445, 446
RULE_PATH, RULE_PORT = 1, 2
PR_SET_NO_NEW_PRIVS = 38

EXECUTE, WRITE_FILE, READ_FILE, READ_DIR = 1, 2, 4, 8
REFER, TRUNCATE, IOCTL_DEV = 1 << 13, 1 << 14, 1 << 15
FILE_RIGHTS = EXECUTE | WRITE_FILE | READ_FILE | TRUNCATE | IOCTL_DEV  # the others only make sense for folders
BIND, CONNECT = 1, 2
ABSTRACT_SOCKETS, SIGNALS = 1, 2


class Ruleset(ctypes.Structure):
    _fields_ = [("files", ctypes.c_uint64), ("network", ctypes.c_uint64), ("scoped", ctypes.c_uint64)]


class PathRule(ctypes.Structure):
    _pack_ = 1
    _layout_ = "ms"
    _fields_ = [("allowed", ctypes.c_uint64), ("parent", ctypes.c_int32)]


class PortRule(ctypes.Structure):
    _fields_ = [("allowed", ctypes.c_uint64), ("port", ctypes.c_uint64)]


libc = ctypes.CDLL(None, use_errno=True)


def call(number, *args):
    result = libc.syscall(ctypes.c_long(number), *args)
    if result < 0:
        code = ctypes.get_errno()
        raise OSError(code, os.strerror(code))
    return result


def abi():
    try:
        return call(CREATE_RULESET, None, ctypes.c_size_t(0), ctypes.c_uint32(1))
    except OSError:
        return 0


def handled(version):
    """Every kind of file access this kernel can restrict."""
    rights = (1 << 13) - 1
    if version >= 2:
        rights |= REFER
    if version >= 3:
        rights |= TRUNCATE
    if version >= 5:
        rights |= IOCTL_DEV
    return rights


def restrict(spec):
    version = abi()
    files = handled(version)
    rules = Ruleset(files, 0, 0)
    size = 8
    if version >= 4:
        size = 16
        rules.network = 0 if spec["network"] else BIND | CONNECT
    if version >= 6:
        size = 24
        rules.scoped = ABSTRACT_SOCKETS | SIGNALS
    ruleset = call(CREATE_RULESET, ctypes.byref(rules), ctypes.c_size_t(size), ctypes.c_uint32(0))

    def allow(path, rights):
        try:
            handle = os.open(path, os.O_PATH | os.O_CLOEXEC)
        except OSError:
            return  # not there: then nothing is allowed either
        try:
            if not stat.S_ISDIR(os.fstat(handle).st_mode):
                rights &= FILE_RIGHTS
            rule = PathRule(rights & files, handle)
            call(ADD_RULE, ctypes.c_int(ruleset), ctypes.c_int(RULE_PATH), ctypes.byref(rule), ctypes.c_uint32(0))
        finally:
            os.close(handle)

    for path in spec["read"]:
        allow(path, EXECUTE | READ_FILE | READ_DIR)
    allow("/proc/self", READ_FILE | READ_DIR)
    for path in spec["devices"]:
        allow(path, READ_FILE | WRITE_FILE | IOCTL_DEV)
    for path in spec["write"]:
        allow(path, files)
    if spec["port"] and rules.network:
        rule = PortRule(BIND, spec["port"])
        call(ADD_RULE, ctypes.c_int(ruleset), ctypes.c_int(RULE_PORT), ctypes.byref(rule), ctypes.c_uint32(0))
    if libc.prctl(PR_SET_NO_NEW_PRIVS, 1, 0, 0, 0) != 0:
        raise OSError(ctypes.get_errno(), "no new privileges")
    call(RESTRICT_SELF, ctypes.c_int(ruleset), ctypes.c_uint32(0))
    os.close(ruleset)


def main(argv):
    if argv[:1] == ["--abi"]:
        print(abi())
        return 0
    try:
        restrict(json.loads(argv[0]))
    except (OSError, ValueError, KeyError) as exc:
        print(f"Abschottung nicht möglich, das Programm startet nicht: {exc}", file=sys.stderr)
        return 126
    program = argv[1:]
    try:
        os.execvp(program[0], program)
    except OSError as exc:
        print(f"Programm „{program[0]}“ nicht gefunden." if isinstance(exc, FileNotFoundError) else
              f"Programm „{program[0]}“ lässt sich nicht starten: {exc.strerror}", file=sys.stderr)
    return 127


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
