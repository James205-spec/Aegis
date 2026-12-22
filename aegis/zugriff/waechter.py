"""Stop at once, and show that Ægis is in control (nightly list D9, 0.101.0).

While a live session runs, or while a request types and clicks, a thin coloured frame lies around the screen with a
banner „Ægis steuert diesen Rechner“. Two things on the computer itself stop everything immediately:

* **Esc twice** (within 0.7 s) – at any time while the frame is visible,
* **moving the mouse** – while steps that operate the computer are running (can be switched off on this computer).

Stopping ends the live session, skips the remaining steps and interrupts a step that is still typing or waiting.

Nothing is recorded: Ægis only asks the system 60 times a second „is Esc down?“ and „where is the pointer?“. No keyboard
hook, no other key. Its own clicks and key presses are announced (``Steuerung.eigen``) and therefore never count as the
user's.
"""
from __future__ import annotations

import contextlib
import ctypes
import json
import logging
import subprocess
import sys
import threading
import time
from collections import deque
from typing import Callable, Iterator

log = logging.getLogger("aegis.zugriff.waechter")

DOPPELT = 0.7  # seconds between the two presses of Esc
MAUS_WEG = 40.0  # points the pointer has to travel …
MAUS_ZEIT = 0.5  # … within this time – a knock against the desk is less
MAUS_RUHE = 0.4  # the mouse counts only after it lay still this long (the hand that pressed „Erlauben“ is still moving)
MAUS_SPAETESTENS = 2.0  # … or after this long in any case
TAKT = 0.016
FARBE = (0x6D, 0x5C, 0xFF)  # violet from the Ægis logo

ESC, MAUS = "esc", "maus"
GRUND = {ESC: "Sie haben am Rechner zweimal Esc gedrückt.", MAUS: "Sie haben am Rechner die Maus bewegt.",
         "sprache": "Sie haben „Stopp“ gesagt.",
         "fern": "Sie haben die Live-Sitzung beendet."}


class Erkennung:
    """Turns „Esc down?“ and „pointer at x, y“ into „stop“. No system calls – the tests feed it by hand."""

    def __init__(self) -> None:
        self._unten = False
        self._letztes_esc = -9.0
        self._weg: deque[tuple[float, float]] = deque()
        self._pos: tuple[float, float] | None = None
        self._ruhig_seit = 0.0
        self._scharf = False
        self._start: float | None = None  # when mouse watching began; None = mouse does not count

    def maus_an(self, t: float) -> None:
        self._start, self._ruhig_seit, self._scharf = t, t, False
        self._weg.clear()

    def maus_aus(self) -> None:
        self._start, self._scharf = None, False

    def vergessen(self) -> None:
        """Ægis itself just moved the pointer or pressed a key: start from the next reading."""
        self._pos = None
        self._weg.clear()
        self._unten = True  # an Esc that is still down was ours; only the next press counts
        self._letztes_esc = -9.0

    def pruefen(self, t: float, esc: bool, pos: tuple[float, float] | None) -> str:
        if esc and not self._unten:
            if t - self._letztes_esc <= DOPPELT:
                self._unten, self._letztes_esc = True, -9.0
                return ESC
            self._letztes_esc = t
        self._unten = esc
        old, self._pos = self._pos, pos
        if self._start is None or pos is None or old is None:
            return ""
        step = ((pos[0] - old[0]) ** 2 + (pos[1] - old[1]) ** 2) ** 0.5
        if step:
            self._ruhig_seit = t
        if not self._scharf:
            self._scharf = t - self._ruhig_seit >= MAUS_RUHE or t - self._start >= MAUS_SPAETESTENS
            return ""
        if step:
            self._weg.append((t, step))
        while self._weg and t - self._weg[0][0] > MAUS_ZEIT:
            self._weg.popleft()
        return MAUS if sum(s for _, s in self._weg) >= MAUS_WEG else ""


class Anzeige:
    """What the platforms provide: read Esc and pointer, draw the frame. All calls come from the watching thread."""

    def oeffnen(self, text: str) -> None: ...
    def schliessen(self) -> None: ...
    def pumpen(self) -> None: ...
    def esc(self) -> bool: return False
    def zeiger(self) -> tuple[float, float] | None: return None


class Waechter:
    """One per computer. Visible while at least one reason exists (session, running request)."""

    def __init__(self, anzeige: Callable[[], Anzeige], beim_stopp: Callable[[str], None] | None = None):
        self._neu = anzeige
        self.beim_stopp = beim_stopp
        self.text = "Ægis steuert diesen Rechner · Esc zweimal = Stopp"
        self.ansage = ""  # banner while the owner speaks and nothing else is going on (nightly list D15)
        self._gruende: set[str] = set()
        self._lock = threading.RLock()
        self._thread: threading.Thread | None = None
        self._erkennung = Erkennung()
        self._eigen = 0
        self.gestoppt = ""  # reason since the last request began
        self._halt = threading.Event()
        self._pause_bis = 0.0  # monotonic; the owner is speaking (nightly list D15)

    # --- when to watch -------------------------------------------------------------------------------------------
    def an(self, grund: str) -> None:
        with self._lock:
            self._gruende.add(grund)
            if self._thread is None or not self._thread.is_alive():
                self._thread = threading.Thread(target=self._lauf, daemon=True, name="aegis-waechter")
                self._thread.start()

    def aus(self, grund: str) -> None:
        with self._lock:
            self._gruende.discard(grund)

    @property
    def sichtbar(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    @contextlib.contextmanager
    def anfrage(self, handelt: bool, maus: bool = True) -> Iterator[None]:
        """Around the steps of one request. ``handelt``: it opens, types or clicks – then the frame shows also without
        a live session, and the mouse stops it."""
        with self._lock:
            self.gestoppt = ""
            self._halt.clear()
        if handelt:
            self.an("anfrage")
            if maus:
                self._erkennung.maus_an(time.monotonic())
        try:
            yield
        finally:
            self._erkennung.maus_aus()
            self.aus("anfrage")

    # --- Ægis' own input -------------------------------------------------------------------------------------------
    @contextlib.contextmanager
    def eigen(self) -> Iterator[None]:
        with self._lock:
            self._eigen += 1
        try:
            yield
        finally:
            with self._lock:
                self._eigen -= 1
                self._erkennung.vergessen()

    # --- stopping ----------------------------------------------------------------------------------------------------
    def pausieren(self, hoechstens: float = 120.0) -> None:
        """The owner is speaking: running steps wait before their next action, but never longer than ``hoechstens``."""
        self._pause_bis = time.monotonic() + hoechstens

    def weiter(self) -> None:
        self._pause_bis = 0.0

    def abwarten(self) -> None:
        """Called before every step and inside long ones."""
        while not self.gestoppt and time.monotonic() < self._pause_bis:
            self._halt.wait(0.03)

    def stoppen(self, grund: str, melden: bool = True) -> None:
        with self._lock:
            if self.gestoppt:
                return
            self.gestoppt = grund
            self._halt.set()
            self._erkennung.maus_aus()
        log.info("Desktop-Zugriff am Rechner gestoppt (%s)", grund)
        if self.beim_stopp and melden:
            threading.Thread(target=self._melden, args=(grund,), daemon=True).start()  # never block the watching

    def _melden(self, grund: str) -> None:
        try:
            self.beim_stopp(grund)  # type: ignore[misc]
        except Exception:  # noqa: BLE001
            log.exception("Stopp melden")

    def warten(self, sekunden: float) -> bool:
        """Sleep that ends at once when the user stops. ``True`` = stopped."""
        return self._halt.wait(sekunden)

    def _lauf(self) -> None:
        shown = self._neu()
        try:
            try:
                shown.oeffnen(self.ansage if self.ansage and self._gruende == {"sprechen"} else self.text)
            except Exception:  # noqa: BLE001 – without a frame the stop keys still work
                log.exception("Rahmen anzeigen")
            while True:
                with self._lock:
                    if not self._gruende:
                        self._thread = None
                        return
                    reason = ""
                    if not self._eigen:
                        reason = self._erkennung.pruefen(time.monotonic(), shown.esc(), shown.zeiger())
                if reason:
                    self.stoppen(reason)
                shown.pumpen()
                time.sleep(TAKT)
        except Exception:  # noqa: BLE001
            log.exception("Wächter")
        finally:
            with contextlib.suppress(Exception):
                shown.schliessen()


# --- Windows ------------------------------------------------------------------------------------------------------------
class WindowsAnzeige(Anzeige):
    """Five small windows of Ægis' own process: four edges and the banner. Always on top, never active, clicks pass
    through, and invisible in screenshots (Windows 10 2004 or newer)."""

    def __init__(self) -> None:
        self._fenster: list[int] = []
        self._refs: list = []

    def _lib(self):
        from ctypes import wintypes as w

        user32 = ctypes.WinDLL("user32", use_last_error=True)  # type: ignore[attr-defined]
        gdi32 = ctypes.WinDLL("gdi32")  # type: ignore[attr-defined]
        p = ctypes.c_void_p
        for lib, name, result, args in (
                (user32, "CreateWindowExW", p, [w.DWORD, w.LPCWSTR, w.LPCWSTR, w.DWORD, ctypes.c_int, ctypes.c_int,
                                                ctypes.c_int, ctypes.c_int, p, p, p, p]),
                (user32, "DefWindowProcW", ctypes.c_ssize_t, [p, w.UINT, ctypes.c_size_t, ctypes.c_ssize_t]),
                (user32, "SetLayeredWindowAttributes", w.BOOL, [p, w.DWORD, w.BYTE, w.DWORD]),
                (user32, "SetWindowDisplayAffinity", w.BOOL, [p, w.DWORD]),
                (user32, "ShowWindow", w.BOOL, [p, ctypes.c_int]), (user32, "DestroyWindow", w.BOOL, [p]),
                (user32, "SetWindowRgn", ctypes.c_int, [p, p, w.BOOL]),
                (user32, "GetClientRect", w.BOOL, [p, p]), (user32, "BeginPaint", p, [p, p]),
                (user32, "EndPaint", w.BOOL, [p, p]), (user32, "UpdateWindow", w.BOOL, [p]),
                (user32, "DrawTextW", ctypes.c_int, [p, w.LPCWSTR, ctypes.c_int, p, w.UINT]),
                (user32, "PeekMessageW", w.BOOL, [p, p, w.UINT, w.UINT, w.UINT]),
                (user32, "DispatchMessageW", ctypes.c_ssize_t, [p]),
                (user32, "GetAsyncKeyState", ctypes.c_short, [ctypes.c_int]),
                (gdi32, "CreateSolidBrush", p, [w.DWORD]), (gdi32, "SelectObject", p, [p, p]),
                (gdi32, "SetTextColor", w.DWORD, [p, w.DWORD]), (gdi32, "SetBkMode", ctypes.c_int, [p, ctypes.c_int]),
                (gdi32, "CreateRoundRectRgn", p, [ctypes.c_int] * 6),
                (gdi32, "CreateFontW", p, [ctypes.c_int] * 5 + [w.DWORD] * 8 + [w.LPCWSTR])):
            func = getattr(lib, name)
            func.restype, func.argtypes = result, args
        return user32, gdi32, w

    def oeffnen(self, text: str) -> None:
        self._user32, gdi32, w = user32, _, _ = self._lib()
        proc_type = ctypes.WINFUNCTYPE(  # type: ignore[attr-defined]
            ctypes.c_ssize_t, ctypes.c_void_p, w.UINT, ctypes.c_size_t, ctypes.c_ssize_t)

        class WNDCLASS(ctypes.Structure):
            _fields_ = [("style", w.UINT), ("proc", proc_type), ("a", ctypes.c_int), ("b", ctypes.c_int),
                        ("instance", ctypes.c_void_p), ("icon", ctypes.c_void_p), ("cursor", ctypes.c_void_p),
                        ("brush", ctypes.c_void_p), ("menu", w.LPCWSTR), ("name", w.LPCWSTR)]

        class PAINT(ctypes.Structure):
            _fields_ = [("hdc", ctypes.c_void_p), ("erase", w.BOOL), ("rect", w.RECT), ("c", w.BOOL), ("d", w.BOOL),
                        ("reserved", ctypes.c_byte * 32)]

        from . import schirm

        schirm.windows_dpi()  # this thread owns the windows: they count real pixels on every monitor
        screens = schirm.windows_schirme()
        color = FARBE[0] | FARBE[1] << 8 | FARBE[2] << 16
        banner: dict[int, int] = {}  # window → font in the size of its monitor

        def proc(hwnd, msg, wp, lp):
            if msg == 0x000F and hwnd in banner:  # WM_PAINT
                ps, rect = PAINT(), w.RECT()
                hdc = user32.BeginPaint(hwnd, ctypes.byref(ps))
                user32.GetClientRect(hwnd, ctypes.byref(rect))
                gdi32.SelectObject(hdc, banner[hwnd])
                gdi32.SetTextColor(hdc, 0xFFFFFF)
                gdi32.SetBkMode(hdc, 1)
                user32.DrawTextW(hdc, text, -1, ctypes.byref(rect), 0x1 | 0x4 | 0x20)  # centred, one line
                user32.EndPaint(hwnd, ctypes.byref(ps))
                return 0
            return user32.DefWindowProcW(hwnd, msg, wp, lp)

        callback = proc_type(proc)
        name = f"AegisRahmen{threading.get_ident()}"
        cls = WNDCLASS(proc=callback, brush=gdi32.CreateSolidBrush(color), name=name)
        self._refs = [callback, cls]
        user32.RegisterClassW(ctypes.byref(cls))
        style = 0x80000 | 0x20 | 0x8 | 0x80 | 0x08000000  # layered, click-through, topmost, no taskbar, never active
        for screen in screens:  # frame and banner on every monitor (D17)
            left, top, width, height = (int(v) for v in screen.rect)
            scale = max(1.0, min(3.0, height / 1080))
            edge, bar_w, bar_h = round(4 * scale), round((len(text) * 8 + 48) * scale), round(32 * scale)
            boxes = [(left, top, width, edge), (left, top + height - edge, width, edge), (left, top, edge, height),
                     (left + width - edge, top, edge, height),
                     (left + (width - bar_w) // 2, top, bar_w, bar_h)]
            for i, (x, y, b, h) in enumerate(boxes):
                hwnd = user32.CreateWindowExW(style, name, "Ægis", 0x80000000, x, y, b, h, None, None, None, None)
                if not hwnd:
                    continue
                self._fenster.append(hwnd)
                if i == 4:
                    banner[hwnd] = gdi32.CreateFontW(-round(15 * scale), 0, 0, 0, 600, 0, 0, 0, 1, 0, 0, 5, 0, "Segoe UI")
                    # rounded at the bottom only: the region starts above the window
                    user32.SetWindowRgn(hwnd, gdi32.CreateRoundRectRgn(0, -bar_h, b + 1, h + 1, h // 2, h // 2), False)
                user32.SetLayeredWindowAttributes(hwnd, 0, 235, 0x2)
                user32.SetWindowDisplayAffinity(hwnd, 0x11)  # not in screenshots – where Windows can do that
                user32.ShowWindow(hwnd, 4)  # show without activating
                user32.UpdateWindow(hwnd)

    def schliessen(self) -> None:
        for hwnd in self._fenster:
            self._user32.DestroyWindow(hwnd)
        self._fenster = []
        self.pumpen()

    def pumpen(self) -> None:
        msg = ctypes.create_string_buffer(64)
        while self._user32.PeekMessageW(ctypes.byref(msg), None, 0, 0, 1):
            self._user32.DispatchMessageW(ctypes.byref(msg))

    def esc(self) -> bool:
        # high bit: down right now; low bit: pressed since the last question – so even the quickest tap is noticed
        return bool(self._user32.GetAsyncKeyState(0x1B) & 0x8001)

    def zeiger(self) -> tuple[float, float] | None:
        from ctypes import wintypes

        point = wintypes.POINT()
        return (float(point.x), float(point.y)) if self._user32.GetCursorPos(ctypes.byref(point)) else None


# --- macOS ----------------------------------------------------------------------------------------------------------------
# A second, short-lived osascript draws the frame; ending the process removes it. It also ends by itself when Ægis is gone.
_JXA_RAHMEN = """
ObjC.import('AppKit');
const a = JSON.parse($.NSProcessInfo.processInfo.environment.objectForKey('AEGIS_ARGS').js);
const app = $.NSApplication.sharedApplication;
app.setActivationPolicy($.NSApplicationActivationPolicyAccessory);
const color = $.NSColor.colorWithSRGBRedGreenBlueAlpha(a.farbe[0] / 255, a.farbe[1] / 255, a.farbe[2] / 255, 0.92);
const keep = [];
function panel(x, y, w, h) {
  const p = $.NSPanel.alloc.initWithContentRectStyleMaskBackingDefer($.NSMakeRect(x, y, w, h), 128, 2, false);
  p.setLevel(25); p.setOpaque(false); p.setBackgroundColor(color); p.setIgnoresMouseEvents(true); p.setHasShadow(false);
  p.setHidesOnDeactivate(false); p.setSharingType(0); p.setCollectionBehavior(1 | 16 | 256);
  p.setReleasedWhenClosed(false); keep.push(p); return p;
}
const screens = $.NSScreen.screens;
for (let i = 0; i < screens.count; i++) {  // frame and banner on every monitor (D17)
  const f = screens.objectAtIndex(i).frame;
  const X = f.origin.x, Y = f.origin.y, W = f.size.width, H = f.size.height, E = 4;
  panel(X, Y, W, E); panel(X, Y + H - E, W, E); panel(X, Y, E, H); panel(X + W - E, Y, E, H);
  const label = $.NSTextField.labelWithString(a.text);
  label.setFont($.NSFont.systemFontOfSizeWeight(13, 0.3)); label.setTextColor($.NSColor.whiteColor); label.sizeToFit;
  const lw = label.frame.size.width, lh = label.frame.size.height, bw = lw + 36, bh = 28;
  const top = screens.objectAtIndex(i).visibleFrame;
  const b = panel(X + (W - bw) / 2, top.origin.y + top.size.height - bh, bw, bh);
  b.setBackgroundColor($.NSColor.clearColor);
  b.contentView.setWantsLayer(true); b.contentView.layer.setBackgroundColor(color.CGColor);
  b.contentView.layer.setCornerRadius(9);
  label.setFrameOrigin($.NSMakePoint(18, (bh - lh) / 2)); b.contentView.addSubview(label);
}
keep.forEach(p => p.orderFrontRegardless);
const parent = $.NSProcessInfo.processInfo.environment.objectForKey('AEGIS_PID').js | 0;
while ($.NSRunningApplication && $.kill(parent, 0) === 0) {
  $.NSRunLoop.currentRunLoop.runUntilDate($.NSDate.dateWithTimeIntervalSinceNow(0.5));
}
"""


class MacAnzeige(Anzeige):
    def __init__(self) -> None:
        self._proc: subprocess.Popen | None = None
        lib = ctypes.CDLL("/System/Library/Frameworks/CoreGraphics.framework/CoreGraphics")

        class Point(ctypes.Structure):
            _fields_ = [("x", ctypes.c_double), ("y", ctypes.c_double)]

        void = ctypes.c_void_p
        lib.CGEventCreate.restype, lib.CGEventCreate.argtypes = void, [void]
        lib.CGEventGetLocation.restype, lib.CGEventGetLocation.argtypes = Point, [void]
        lib.CGEventSourceKeyState.restype = ctypes.c_bool
        lib.CGEventSourceKeyState.argtypes = [ctypes.c_int32, ctypes.c_uint16]
        self._cg = lib
        self._cf = ctypes.CDLL("/System/Library/Frameworks/CoreFoundation.framework/CoreFoundation")
        self._cf.CFRelease.restype, self._cf.CFRelease.argtypes = None, [void]

    def oeffnen(self, text: str) -> None:
        import os

        self._proc = subprocess.Popen(
            ["/usr/bin/osascript", "-l", "JavaScript", "-e", "ObjC.bindFunction('kill', ['int', ['int', 'int']]);\n"
             + _JXA_RAHMEN],
            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            env={**os.environ, "AEGIS_ARGS": json.dumps({"text": text, "farbe": FARBE}), "AEGIS_PID": str(os.getpid())})

    def schliessen(self) -> None:
        if self._proc is not None:
            self._proc.terminate()
            try:
                self._proc.wait(timeout=2)
            except subprocess.TimeoutExpired:
                self._proc.kill()
            self._proc = None

    def esc(self) -> bool:
        return bool(self._cg.CGEventSourceKeyState(0, 53))  # 0 = combined session state

    def zeiger(self) -> tuple[float, float] | None:
        event = self._cg.CGEventCreate(None)
        if not event:
            return None
        try:
            point = self._cg.CGEventGetLocation(event)
            return point.x, point.y
        finally:
            self._cf.CFRelease(event)


def anzeige() -> Anzeige:
    import os

    if os.environ.get("AEGIS_ZUGRIFF_FAKE", "").strip():
        return Anzeige()  # simulated computer: nothing to draw, nothing to read
    if sys.platform == "darwin":
        return MacAnzeige()
    if os.name == "nt":
        return WindowsAnzeige()
    return Anzeige()


WAECHTER = Waechter(anzeige)
