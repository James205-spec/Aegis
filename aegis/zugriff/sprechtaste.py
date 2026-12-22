"""Push-to-talk for the Mac and PC app (nightly list D15, 0.117.0).

Hold a key anywhere on the computer (Mac: right ⌘, Windows: right Ctrl), speak, let go: what was said becomes the next
message in the chat. „Stopp“ ends everything Ægis is doing on this computer.

The key is read by asking for its state 40 times a second – no key logger, no other key is looked at. (On the Mac the
number of key presses so far is asked for too, not which keys: ⌘C is a shortcut, not speaking.) Recording and
transcription are those of the chat (``voice.js``, ``/api/voice/transcribe``); this module only says when the key goes down
and up. While the key is held and until the words are understood, running steps wait: whoever starts to speak does not
want Ægis to click on meanwhile.

Off by default; the owner switches it on, on the computer itself. Spoken words are a chat message like any other: „ja“
allows nothing, only the button does.
"""
from __future__ import annotations

import ctypes
import logging
import os
import re
import threading
import time
from pathlib import Path
from typing import TYPE_CHECKING, Callable

from . import plattform
from .waechter import WAECHTER

if TYPE_CHECKING:  # pragma: no cover
    from ..core import Core

log = logging.getLogger("aegis.zugriff")

TAKT = 0.025
HALTEN = 0.25  # shorter is an ordinary press of the key, not speaking
LAENGSTE = 120.0  # a stuck key must not record for ever
VERSTEHEN = 15.0  # steps wait at most this long for the words after the key was let go
SEITE_WEG = 5.0  # a page that has not asked for this long is closed

_STOPP = {"stopp", "stop", "halt", "anhalten", "aufhören", "abbrechen", "abbruch", "stoppen", "cancel", "schluss"}
_DAZU = {"ægis", "aegis", "ägis", "egis", "bitte", "sofort", "jetzt", "mal", "nein", "it", "please", "now", "und", "das", "alles"}


def ist_stopp(text: str) -> bool:
    """„Stopp!“, „Ægis, halt“, „nein, hör auf“ – but not „halte den Termin fest“ or „stopp die Zeit für den Lauf“."""
    words = re.findall(r"[^\W\d_]+", str(text or "").lower().replace("hör auf", "aufhören").replace("hoer auf", "aufhören"))
    return bool(words) and len(words) <= 6 and any(w in _STOPP for w in words) and all(w in _STOPP | _DAZU for w in words)


# --- The key ----------------------------------------------------------------------------------------------------------
def _taste() -> Callable[[], bool] | None:
    """Says whether the key is down right now – ``None`` where there is no such key."""
    if path := os.environ.get("AEGIS_ZUGRIFF_TASTE"):  # rebuilt computer (tests, pictures): down while this file exists
        return Path(path).exists
    if os.environ.get("AEGIS_ZUGRIFF_FAKE"):
        return lambda: False
    system = plattform.system_name()
    if system == "windows":  # pragma: no cover – Windows
        state = ctypes.WinDLL("user32").GetAsyncKeyState  # type: ignore[attr-defined]
        state.restype, state.argtypes = ctypes.c_short, [ctypes.c_int]
        return lambda: bool(state(0xA3) & 0x8000)  # VK_RCONTROL; AltGr reports the left one
    if system == "mac":  # pragma: no cover – macOS
        lib = ctypes.CDLL("/System/Library/Frameworks/CoreGraphics.framework/CoreGraphics")
        lib.CGEventSourceKeyState.restype = ctypes.c_bool
        lib.CGEventSourceKeyState.argtypes = [ctypes.c_int32, ctypes.c_uint16]
        return lambda: bool(lib.CGEventSourceKeyState(0, 54))  # kVK_RightCommand
    return None


def _anschlaege() -> Callable[[], int]:
    """How many keys were pressed so far (Mac only, modifiers do not count) – to tell ⌘C from speaking."""
    if os.environ.get("AEGIS_ZUGRIFF_FAKE") or plattform.system_name() != "mac":
        return lambda: 0
    lib = ctypes.CDLL("/System/Library/Frameworks/CoreGraphics.framework/CoreGraphics")  # pragma: no cover – macOS
    lib.CGEventSourceCounterForEventType.restype = ctypes.c_uint32
    lib.CGEventSourceCounterForEventType.argtypes = [ctypes.c_int32, ctypes.c_uint32]
    return lambda: int(lib.CGEventSourceCounterForEventType(0, 10))  # kCGEventKeyDown


class Sprechtaste:
    """Watches the key while switched on. ``nr`` counts the changes, so a waiting page never misses one."""

    def __init__(self, taste: Callable[[], bool], text: str = "", anschlaege: Callable[[], int] = lambda: 0):
        self._taste, self._anschlaege, self.text = taste, anschlaege, text
        self.nr = 0
        self.gedrueckt = False
        self._seite, self._gesehen = "", 0.0  # the page that listens
        self._bedingung = threading.Condition()
        self._stop = threading.Event()
        self._faden = threading.Thread(target=self._lauf, daemon=True, name="aegis-sprechtaste")
        self._faden.start()

    def beenden(self) -> None:
        self._stop.set()
        self._melden(False)
        WAECHTER.weiter()

    @property
    def lebt(self) -> bool:
        return self._faden.is_alive() and not self._stop.is_set()

    def _melden(self, down: bool) -> None:
        with self._bedingung:
            if self.gedrueckt == down:
                return
            self.gedrueckt = down
            self.nr += 1
            self._bedingung.notify_all()
        if down:
            WAECHTER.pausieren()
            WAECHTER.ansage = self.text
            WAECHTER.an("sprechen")
        else:
            WAECHTER.pausieren(VERSTEHEN)
            WAECHTER.aus("sprechen")

    def _lauf(self) -> None:
        since, typed = 0.0, 0
        blocked = False
        while not self._stop.wait(TAKT):
            try:
                down = self._taste()
            except Exception:  # noqa: BLE001
                log.exception("Sprechtaste")
                return
            t = time.monotonic()
            if not down:
                since, blocked = 0.0, False
                self._melden(False)
            elif not blocked:
                if not since:
                    since, typed = t, self._anschlaege()
                if not self.gedrueckt and self._anschlaege() != typed:
                    blocked = True  # a shortcut with this key
                elif t - since >= LAENGSTE:
                    blocked = True
                    self._melden(False)
                elif t - since >= HALTEN:
                    self._melden(True)

    def warten(self, nr: int, timeout: float, seite: str = "") -> dict:
        """For the long poll of the page: returns at once when something has changed since ``nr``. Only one page listens
        – with the app and a browser tab open, a sentence must not arrive twice."""
        t = time.monotonic()
        if self._seite not in ("", seite) and t - self._gesehen < SEITE_WEG:
            self._stop.wait(min(timeout, 3.0))
            return {"nr": nr, "gedrueckt": False}
        self._seite, self._gesehen = seite, t + timeout
        with self._bedingung:
            if nr == self.nr:
                self._bedingung.wait_for(lambda: self.nr != nr or self._stop.is_set(), timeout)
            return {"nr": self.nr, "gedrueckt": self.gedrueckt}


_TASTE: Sprechtaste | None = None
_sperre = threading.Lock()


def pruefen(core: "Core", user_id: int | None = None) -> Sprechtaste | None:
    """Start or end the watching according to the setting on this computer."""
    global _TASTE
    from .. import sprache
    from . import service

    cfg = service.load_local(core)
    wanted = service.local_device(core) and cfg["sprechtaste"]
    with _sperre:
        if _TASTE is not None and (not wanted or not _TASTE.lebt):
            _TASTE.beenden()
            _TASTE = None
        if wanted and _TASTE is None and (key := _taste()):
            code = sprache.get(core, {"id": user_id or cfg["owner_id"]}) if user_id or cfg["owner_id"] else ""
            _TASTE = Sprechtaste(key, sprache.catalog(code or sprache.SOURCE)["zugriff.sprechen.rahmen"],
                                 _anschlaege())
        return _TASTE


def gesprochen(core: "Core", user: dict, text: str) -> dict:
    """The words are understood. „Stopp“ ends the running steps and the live sessions; everything else is a message."""
    from . import service

    if not ist_stopp(text):
        WAECHTER.weiter()
        return {"stopp": False, "beendet": 0}
    if service.local_device(core) and service.load_local(core)["owner_id"] == user["id"]:
        WAECHTER.stoppen("sprache", melden=False)
    WAECHTER.weiter()
    return {"stopp": True, "beendet": service.beende_sitzung(core, user, via="sprache")}
