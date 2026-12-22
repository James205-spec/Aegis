"""The Windows clipboard for „einfuegen“ and „kopieren“ (nightly list D10, 0.104.0) – ``user32`` through ``ctypes``.

Ægis borrows the clipboard: what was in it is saved first (all formats that are plain memory: text, pictures, files …)
and put back afterwards. Text that Ægis pastes is marked so that the Windows clipboard history and its cloud sync leave
it out. On the Mac the helper does the same with ``NSPasteboard`` (``plattform.py``).
"""
from __future__ import annotations

import contextlib
import ctypes
import time
from typing import Iterator

from .aktionen import ZugriffError

TEXT = 13  # CF_UNICODETEXT
# Formats that are not a block of memory: bitmap, metafile, palette, enhanced metafile, owner display … Windows derives
# a bitmap again from the CF_DIB that is saved.
_KEIN_SPEICHER = {2, 3, 9, 14, 0x80, 0x82, 0x83, 0x8E}
GRENZE = 40 * 1024 * 1024
_NICHT_MERKEN = ("ExcludeClipboardContentFromMonitorProcessing", "CanIncludeInClipboardHistory",
                 "CanUploadToCloudClipboard")
_libs = None


def _lib():
    global _libs
    if _libs is None:
        from ctypes import wintypes as w

        user32 = ctypes.WinDLL("user32", use_last_error=True)  # type: ignore[attr-defined]
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)  # type: ignore[attr-defined]
        p = ctypes.c_void_p
        for lib, name, result, args in (
                (user32, "OpenClipboard", w.BOOL, [p]), (user32, "CloseClipboard", w.BOOL, []),
                (user32, "EmptyClipboard", w.BOOL, []), (user32, "GetClipboardData", p, [w.UINT]),
                (user32, "SetClipboardData", p, [w.UINT, p]), (user32, "EnumClipboardFormats", w.UINT, [w.UINT]),
                (user32, "GetClipboardSequenceNumber", w.DWORD, []),
                (user32, "RegisterClipboardFormatW", w.UINT, [w.LPCWSTR]),
                (kernel32, "GlobalAlloc", p, [w.UINT, ctypes.c_size_t]), (kernel32, "GlobalLock", p, [p]),
                (kernel32, "GlobalUnlock", w.BOOL, [p]), (kernel32, "GlobalSize", ctypes.c_size_t, [p]),
                (kernel32, "GlobalFree", p, [p])):
            func = getattr(lib, name)
            func.restype, func.argtypes = result, args
        _libs = (user32, kernel32)
    return _libs


@contextlib.contextmanager
def _offen() -> Iterator[None]:
    user32, _ = _lib()
    for _ in range(40):  # another program may hold it for a moment
        if user32.OpenClipboard(None):
            break
        time.sleep(0.025)
    else:
        raise ZugriffError("Die Zwischenablage ist gerade von einem anderen Programm belegt.")
    try:
        yield
    finally:
        user32.CloseClipboard()


def marke() -> int:
    """Changes with every new content."""
    return int(_lib()[0].GetClipboardSequenceNumber())


def _bytes(fmt: int) -> bytes | None:
    user32, kernel32 = _lib()
    handle = user32.GetClipboardData(fmt)
    size = kernel32.GlobalSize(handle) if handle else 0
    if not size or size > GRENZE:
        return None
    pointer = kernel32.GlobalLock(handle)
    if not pointer:
        return None
    try:
        return ctypes.string_at(pointer, size)
    finally:
        kernel32.GlobalUnlock(handle)


def _setzen(fmt: int, data: bytes) -> None:
    user32, kernel32 = _lib()
    handle = kernel32.GlobalAlloc(0x0002, max(1, len(data)))  # GMEM_MOVEABLE
    if not handle:
        return
    pointer = kernel32.GlobalLock(handle)
    ctypes.memmove(pointer, data, len(data))
    kernel32.GlobalUnlock(handle)
    if not user32.SetClipboardData(fmt, handle):  # on success the memory belongs to Windows
        kernel32.GlobalFree(handle)


def sichern() -> list[tuple[int, bytes]]:
    user32, _ = _lib()
    out: list[tuple[int, bytes]] = []
    with _offen():
        fmt = user32.EnumClipboardFormats(0)
        while fmt:
            if fmt not in _KEIN_SPEICHER and not 0x300 <= fmt <= 0x3FF and (data := _bytes(fmt)) is not None:
                out.append((fmt, data))
            fmt = user32.EnumClipboardFormats(fmt)
    return out


def zurueck(content: list[tuple[int, bytes]]) -> None:
    with _offen():
        _lib()[0].EmptyClipboard()
        for fmt, data in content:
            _setzen(fmt, data)


def text() -> str:
    with _offen():
        data = _bytes(TEXT)
    return (data or b"").decode("utf-16-le", "replace").split("\0")[0].replace("\r\n", "\n")


def text_setzen(value: str) -> None:
    user32, _ = _lib()
    with _offen():
        user32.EmptyClipboard()
        _setzen(TEXT, (value.replace("\r\n", "\n").replace("\n", "\r\n") + "\0").encode("utf-16-le"))
        for name in _NICHT_MERKEN:
            _setzen(user32.RegisterClipboardFormatW(name), (0).to_bytes(4, "little"))
