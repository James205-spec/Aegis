"""Loaded by every Python in a container (``sitecustomize``, laid there by ``aegis/sandbox_windows_run.py``).

A container may not open the device NUL and may only create named pipes below ``LOCAL``. Python uses both without being
asked: pytest and ``subprocess.DEVNULL`` need NUL, asyncio and multiprocessing pipes. Without these detours they fail.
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


if sys.platform == "win32":
    os.devnull = _null()
    _pipes()
