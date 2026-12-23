"""Loaded by every Python in a container (``sitecustomize``, laid there by ``aegis/sandbox_windows_run.py``).

Some things Python does without being asked fail in a container. Without these detours pytest, ``subprocess.DEVNULL``,
``tempfile.mkdtemp``, asyncio and multiprocessing would not work:

* the device NUL is closed,
* named pipes are only allowed below ``LOCAL``,
* a folder with the mode 0o700 only lets the account in, not the container,
* asking for a closed folder (such as the ones above the current one) is an error instead of "not there".
"""
import os
import sys
import tempfile


def _null():
    """A file instead of the device: reads nothing, and what is written to it goes with the container."""
    path = os.path.join(tempfile.gettempdir(), "nul.txt")
    with open(path, "ab"):
        pass
    return path


def _local(name):
    prefix = "\\\\.\\pipe\\"
    return prefix + "LOCAL\\" + name[len(prefix):] if name.startswith(prefix) and "\\LOCAL\\" not in name else name


def _pipes():
    import _winapi

    create, connect = _winapi.CreateNamedPipe, _winapi.CreateFile
    _winapi.CreateNamedPipe = lambda name, *rest: create(_local(name), *rest)
    _winapi.CreateFile = lambda name, *rest: connect(_local(name), *rest)


def _folders():
    make = os.mkdir

    def mkdir(path, mode=0o777, *, dir_fd=None):
        return make(path, 0o777 if mode == 0o700 else mode)

    os.mkdir = mkdir


def _hidden(look):
    def looked(path, *args, **options):
        try:
            return look(path, *args, **options)
        except PermissionError as exc:
            raise FileNotFoundError(2, "No such file or directory", path) from exc

    return looked


if sys.platform == "win32":
    os.devnull = _null()
    os.stat, os.lstat = _hidden(os.stat), _hidden(os.lstat)
    _folders()
    _pipes()
