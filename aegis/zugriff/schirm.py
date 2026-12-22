"""Screenshots taken inside the Ægis process (nightly list D8, 0.98.0).

Before, every screenshot started a program (macOS: ``screencapture``, Windows: drawing in PowerShell), wrote a PNG file
in full resolution to disk and read it back. Now Ægis asks the system directly – macOS: CoreGraphics through ``ctypes``,
Windows: GDI through Pillow – and the picture stays in memory until it is a small JPEG.

A picture always comes with its place on the desktop: ``rect`` = (left, top, width, height) in screen points, the unit in
which clicks are counted. From that every point of the picture can be turned into a click point (``Abbild``), also when
the picture shows only the front window.
"""
from __future__ import annotations

import ctypes
import ctypes.util
import io
from dataclasses import dataclass
from typing import TYPE_CHECKING

if TYPE_CHECKING:  # pragma: no cover
    from PIL.Image import Image

Rect = tuple[float, float, float, float]

KANTE = 1600  # longest edge of a stored screenshot: text stays readable, vision models scale down anyway
QUALITAET = 78


@dataclass(frozen=True)
class Abbild:
    """How a point of the picture maps to the screen: ``screen = origin + point * faktor``."""

    faktor: float = 1.0
    x0: float = 0.0
    y0: float = 0.0

    def punkt(self, x: float, y: float) -> tuple[int, int]:
        return round(self.x0 + x * self.faktor), round(self.y0 + y * self.faktor)

    def bild(self, x: float, y: float) -> tuple[float, float]:
        return (x - self.x0) / self.faktor, (y - self.y0) / self.faktor

    @classmethod
    def aus(cls, data: dict) -> "Abbild":
        return cls(float(data.get("faktor") or 1.0), float(data.get("x0") or 0.0), float(data.get("y0") or 0.0))

    def als_dict(self) -> dict:
        return {"faktor": self.faktor, "x0": self.x0, "y0": self.y0}


@dataclass(frozen=True)
class Schirm:
    """One monitor (nightly list D17). ``rect`` is its place in the points clicks count in: the main one starts at 0, 0,
    monitors to the left of it or above have negative numbers. ``faktor``: pixels per point (Retina 2) or the scaling
    Windows is set to there (1.5 = 150 %) – only for showing, the coordinates already contain it."""

    nr: int
    rect: Rect
    faktor: float = 1.0

    def als_dict(self) -> dict:
        return {"nr": self.nr, "x": round(self.rect[0]), "y": round(self.rect[1]), "breite": round(self.rect[2]),
                "hoehe": round(self.rect[3]), "faktor": round(self.faktor, 2)}


def ordnen(rects: list[tuple[Rect, float]]) -> list[Schirm]:
    """Numbered as the user counts: the main monitor first, then from left to right."""
    rects = sorted(set(rects), key=lambda r: (r[0][:2] != (0.0, 0.0), r[0][0], r[0][1]))
    return [Schirm(i, rect, faktor) for i, (rect, faktor) in enumerate(rects, 1)]


def gesamt(schirme: list[Schirm]) -> Rect:
    left, top = min(s.rect[0] for s in schirme), min(s.rect[1] for s in schirme)
    return (left, top, max(s.rect[0] + s.rect[2] for s in schirme) - left,
            max(s.rect[1] + s.rect[3] for s in schirme) - top)


def bei(schirme: list[Schirm], rect: Rect | None) -> Schirm:
    """The monitor that shows most of ``rect`` (the front window) – else the main one."""
    def shown(s: Schirm) -> float:
        left, top = max(rect[0], s.rect[0]), max(rect[1], s.rect[1])
        return max(0.0, min(rect[0] + rect[2], s.rect[0] + s.rect[2]) - left) * \
            max(0.0, min(rect[1] + rect[3], s.rect[1] + s.rect[3]) - top)
    best = max(schirme, key=shown) if rect else schirme[0]
    return best if rect and shown(best) > 0 else schirme[0]


def zuschneiden(rect: Rect, grenze: Rect) -> Rect | None:
    """The part of ``rect`` inside ``grenze`` – ``None`` when next to nothing is left (window minimised, off screen)."""
    left, top = max(rect[0], grenze[0]), max(rect[1], grenze[1])
    right = min(rect[0] + rect[2], grenze[0] + grenze[2])
    bottom = min(rect[1] + rect[3], grenze[1] + grenze[3])
    if right - left < 40 or bottom - top < 40:
        return None
    return left, top, right - left, bottom - top


def abbild(rect: Rect, kante: int = KANTE) -> Abbild:
    """The mapping a picture of ``rect`` will have (see ``als_jpeg``), without taking it."""
    return Abbild(max(1.0, max(rect[2], rect[3]) / kante), rect[0], rect[1])


def als_jpeg(image: "Image", rect: Rect, kante: int = KANTE, qualitaet: int = QUALITAET) -> tuple[bytes, dict]:
    """Scale to what is needed (never more than one pixel per screen point) and encode. ``info`` holds the size of the
    picture and the mapping of ``Abbild``."""
    from PIL import Image as pil

    width, height = image.size
    scale = min(1.0, rect[2] / width, kante / max(width, height))
    target = (max(1, round(width * scale)), max(1, round(height * scale)))
    if target != (width, height):
        # HAMMING: twice as fast as LANCZOS here (25 instead of 57 ms for 2960 → 1480) and just as readable
        image = image.resize(target, pil.Resampling.HAMMING)
    out = io.BytesIO()
    image.convert("RGB").save(out, "JPEG", quality=qualitaet)
    return out.getvalue(), {"breite": target[0], "hoehe": target[1], "faktor": rect[2] / target[0], "x0": rect[0],
                            "y0": rect[1]}


# --- Windows ----------------------------------------------------------------------------------------------------------
def windows_dpi() -> None:
    """Count real pixels on every monitor, whatever its scaling. „System aware“ (before D17) is right only on monitors
    with the scaling of the main one; elsewhere Windows hands out converted numbers and clicks land beside the target.
    Set per thread: that works even when the process was already set to something else."""
    user32 = ctypes.windll.user32  # type: ignore[attr-defined]
    try:
        func = user32.SetThreadDpiAwarenessContext
        func.restype, func.argtypes = ctypes.c_void_p, [ctypes.c_void_p]
        if func(ctypes.c_void_p(-4)) or func(ctypes.c_void_p(-3)):  # per monitor v2, v1
            return
    except AttributeError:  # before Windows 10 1607
        pass
    user32.SetProcessDPIAware()


def windows_schirme() -> list[Schirm]:
    from ctypes import wintypes as w

    user32 = ctypes.WinDLL("user32")  # type: ignore[attr-defined] – own handle: the argument types stay ours
    found: list[tuple[Rect, float]] = []
    void = ctypes.c_void_p
    proc = ctypes.WINFUNCTYPE(w.BOOL, void, void, ctypes.POINTER(w.RECT), ctypes.c_ssize_t)  # type: ignore[attr-defined]

    def one(monitor, _dc, rect, _data) -> bool:
        r = rect.contents
        dpi = w.UINT(96)
        try:
            ctypes.WinDLL("shcore").GetDpiForMonitor(void(monitor), 0, ctypes.byref(dpi),  # type: ignore[attr-defined]
                                                     ctypes.byref(w.UINT()))
        except (OSError, AttributeError):
            pass
        found.append(((float(r.left), float(r.top), float(r.right - r.left), float(r.bottom - r.top)),
                      (dpi.value or 96) / 96))
        return True

    user32.EnumDisplayMonitors.argtypes = [void, void, proc, ctypes.c_ssize_t]
    user32.EnumDisplayMonitors(None, None, proc(one), 0)
    return ordnen(found) or [Schirm(1, windows_haupt())]


def windows_haupt() -> Rect:
    user32 = ctypes.windll.user32  # type: ignore[attr-defined]
    return 0.0, 0.0, float(user32.GetSystemMetrics(0)), float(user32.GetSystemMetrics(1))


def windows_fenster() -> Rect | None:
    """Visible frame of the front window (without the invisible resize border Windows 10 and 11 add)."""
    from ctypes import wintypes

    user32 = ctypes.windll.user32  # type: ignore[attr-defined]
    hwnd = user32.GetForegroundWindow()
    if not hwnd or user32.IsIconic(hwnd):
        return None
    rect = wintypes.RECT()
    try:
        failed = ctypes.windll.dwmapi.DwmGetWindowAttribute(  # type: ignore[attr-defined]
            wintypes.HWND(hwnd), 9, ctypes.byref(rect), ctypes.sizeof(rect))  # DWMWA_EXTENDED_FRAME_BOUNDS
    except OSError:
        failed = 1
    if failed and not user32.GetWindowRect(wintypes.HWND(hwnd), ctypes.byref(rect)):
        return None
    return float(rect.left), float(rect.top), float(rect.right - rect.left), float(rect.bottom - rect.top)


def windows_bild(rect: Rect) -> "Image":
    from PIL import ImageGrab

    left, top, width, height = (round(v) for v in rect)
    return ImageGrab.grab((left, top, left + width, top + height), all_screens=True)


# --- macOS ------------------------------------------------------------------------------------------------------------
class _CGRect(ctypes.Structure):  # CGPoint and CGSize flattened: same memory layout, passed the same way
    _fields_ = [("x", ctypes.c_double), ("y", ctypes.c_double), ("b", ctypes.c_double), ("h", ctypes.c_double)]


_cg = None


def _coregraphics():
    global _cg
    if _cg is None:
        lib = ctypes.CDLL("/System/Library/Frameworks/CoreGraphics.framework/CoreGraphics")
        void = ctypes.c_void_p
        size = ctypes.c_size_t
        for name, result, args in (
                ("CGMainDisplayID", ctypes.c_uint32, []),
                ("CGDisplayBounds", _CGRect, [ctypes.c_uint32]),
                ("CGGetActiveDisplayList", ctypes.c_int32, [ctypes.c_uint32, void, void]),
                ("CGDisplayCopyDisplayMode", void, [ctypes.c_uint32]),
                ("CGDisplayModeGetWidth", size, [void]), ("CGDisplayModeGetPixelWidth", size, [void]),
                ("CGDisplayModeRelease", None, [void]),
                ("CGPreflightScreenCaptureAccess", ctypes.c_bool, []),
                ("CGWindowListCreateImage", void, [_CGRect, ctypes.c_uint32, ctypes.c_uint32, ctypes.c_uint32]),
                ("CGImageGetWidth", size, [void]), ("CGImageGetHeight", size, [void]),
                ("CGImageGetBytesPerRow", size, [void]), ("CGImageGetBitsPerPixel", size, [void]),
                ("CGImageGetDataProvider", void, [void]), ("CGDataProviderCopyData", void, [void]),
                ("CGImageRelease", None, [void])):
            func = getattr(lib, name)
            func.restype, func.argtypes = result, args
        cf = ctypes.CDLL("/System/Library/Frameworks/CoreFoundation.framework/CoreFoundation")
        for name, result, args in (("CFDataGetLength", ctypes.c_long, [void]), ("CFDataGetBytePtr", void, [void]),
                                   ("CFRelease", None, [void])):
            func = getattr(cf, name)
            func.restype, func.argtypes = result, args
        _cg = (lib, cf)
    return _cg


def mac_haupt() -> Rect:
    lib, _ = _coregraphics()
    r = lib.CGDisplayBounds(lib.CGMainDisplayID())
    return r.x, r.y, r.b, r.h


def mac_schirme() -> list[Schirm]:
    lib, _ = _coregraphics()
    ids, count = (ctypes.c_uint32 * 16)(), ctypes.c_uint32()
    if lib.CGGetActiveDisplayList(16, ids, ctypes.byref(count)):
        return [Schirm(1, mac_haupt())]
    found = []
    for display in ids[:count.value]:
        r = lib.CGDisplayBounds(display)
        scale = 1.0
        if mode := lib.CGDisplayCopyDisplayMode(display):
            scale = lib.CGDisplayModeGetPixelWidth(mode) / (lib.CGDisplayModeGetWidth(mode) or 1)
            lib.CGDisplayModeRelease(mode)
        found.append(((r.x, r.y, r.b, r.h), scale))
    return ordnen(found) or [Schirm(1, mac_haupt())]


def mac_bild(rect: Rect) -> "Image | None":
    """``None`` when macOS does not hand out a picture this way (permission missing, call removed in a later macOS) –
    the caller then uses ``screencapture``, which also makes macOS ask for the permission."""
    from PIL import Image as pil

    lib, cf = _coregraphics()
    if not lib.CGPreflightScreenCaptureAccess():
        return None
    # 1 = on-screen windows only; 16 = one pixel per point: no Retina picture that would only be scaled down again
    image = lib.CGWindowListCreateImage(_CGRect(*rect), 1, 0, 16)
    if not image:
        return None
    try:
        width, height = lib.CGImageGetWidth(image), lib.CGImageGetHeight(image)
        if lib.CGImageGetBitsPerPixel(image) != 32 or width < 2 or height < 2:
            return None
        data = lib.CGDataProviderCopyData(lib.CGImageGetDataProvider(image))
        if not data:
            return None
        try:
            raw = ctypes.string_at(cf.CFDataGetBytePtr(data), cf.CFDataGetLength(data))
        finally:
            cf.CFRelease(data)
        return pil.frombuffer("RGB", (width, height), raw, "raw", "BGRX", lib.CGImageGetBytesPerRow(image), 1)
    finally:
        lib.CGImageRelease(image)
