"""Den Rechner bedienen – auf macOS und Windows mit Bordmitteln, ohne Zusatzprogramme.

macOS: CoreGraphics (``schirm.py``, sonst ``screencapture``) für Bildschirmfotos, ``open`` für Programme, Dateien und Webseiten, JavaScript for Automation
(``osascript -l JavaScript``) für Programmliste, Beenden, Tippen, Tasten und Klicks. macOS fragt beim ersten Mal nach
„Bildschirmaufnahme“ (Bildschirmfoto) und „Bedienungshilfen“ (Tippen, Klicken) für die Ægis-App.

Windows: GDI (``schirm.py``) für Bildschirmfotos, ``Get-Process``/``Get-StartApps`` für Programme,
``user32.dll`` (SendInput, SetCursorPos) für Tippen, Tasten und Klicks.

Seit 0.88.0 (Ausbauliste D4) läuft je Rechner ein dauerhafter Helfer (``helfer.py``): eine PowerShell bzw. ein
``osascript``, die einmal starten und dann Anfrage um Anfrage beantworten – statt für jede Aktion einen neuen Prozess
(0,3 bis über 1 s Startzeit). Fällt der Helfer aus, geht es mit einem Prozess je Aktion weiter.

Alle Befehle laufen als Argumentliste (nie über eine Shell), Werte gehen als Umgebungsvariablen bzw. JSON hinein –
so kann kein Programmname und kein eingetippter Text einen Befehl einschleusen.
"""
from __future__ import annotations

import base64
import io
import json
import logging
import os
import platform
import subprocess
import sys
import threading
import tempfile
import time
from pathlib import Path
from typing import TYPE_CHECKING, Callable

from . import ablage, schirm
from .aktionen import GESPERRT, ZugriffError
from .helfer import Helfer, HelferKaputt
from .waechter import GRUND, WAECHTER

if TYPE_CHECKING:  # pragma: no cover
    from PIL.Image import Image

log = logging.getLogger("aegis.zugriff")


def system_name() -> str:
    forced = os.environ.get("AEGIS_ZUGRIFF_FAKE", "").strip().lower()
    if forced in ("mac", "windows", "linux"):
        return forced
    if sys.platform == "darwin":
        return "mac"
    if os.name == "nt":
        return "windows"
    return "linux"


SYSTEM_LABEL = {"mac": "Mac", "windows": "Windows-PC", "linux": "Linux-Rechner"}


def _run(cmd: list[str], timeout: float = 20.0, env: dict | None = None) -> subprocess.CompletedProcess:
    flags = 0x08000000 if os.name == "nt" else 0  # CREATE_NO_WINDOW: kein Konsolenfenster aufblitzen lassen
    return subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, env={**os.environ, **(env or {})},
                          creationflags=flags)


_runner: Callable[..., subprocess.CompletedProcess] = _run


def _call(cmd: list[str], what: str, timeout: float = 20.0, env: dict | None = None) -> str:
    try:
        result = _runner(cmd, timeout=timeout, env=env)
    except FileNotFoundError:
        raise ZugriffError(f"{what}: Das nötige Systemprogramm fehlt auf diesem Rechner.") from None
    except subprocess.TimeoutExpired:
        raise ZugriffError(f"{what}: Der Rechner hat nicht rechtzeitig reagiert.") from None
    if result.returncode != 0:
        detail = (result.stderr or result.stdout or "").strip().splitlines()
        raise ZugriffError(f"{what} hat nicht geklappt" + (f": {detail[-1][:200]}" if detail else "."))
    return result.stdout or ""


def verkleinern(data: bytes, logisch: int = 0) -> tuple[bytes, dict]:
    """Bildschirmfoto aus einer Datei (Rückfall ``screencapture``) als JPEG. ``logisch`` = Breite des Bildschirms in
    Punkten (Retina: halb so viele wie Pixel) – daraus folgt ``faktor``, der Bildpunkte in Klickpunkte umrechnet."""
    from PIL import Image

    image = Image.open(io.BytesIO(data))
    image.load()
    width, height = image.size
    screen = logisch or width
    return schirm.als_jpeg(image, (0.0, 0.0, float(screen), height * screen / width))


class Gestoppt(ZugriffError):
    """The user stopped Ægis on the computer itself (Esc twice or the mouse, nightly list D9)."""


def nicht_gestoppt() -> None:
    """Long steps (typing, waiting) ask this in between, so a stop does not have to wait for their end."""
    WAECHTER.abwarten()
    if WAECHTER.gestoppt:
        raise Gestoppt(f"Gestoppt – {GRUND[WAECHTER.gestoppt]}")


class Steuerung:
    system = "linux"

    def _nicht(self) -> ZugriffError:
        return ZugriffError("Auf diesem Rechner gibt es keinen Bildschirm, den Ægis bedienen könnte. Desktop-Zugriff "
                            "geht auf dem Mac und dem Windows-PC mit der Ægis-App.")

    blick: "Callable[[str, list[dict]], dict | None] | None" = None  # a click model looks for names nobody reports (D13)

    def bildschirm(self, bereich: str = "") -> tuple[bytes, dict]:
        """Screenshot as JPEG plus its size and place (``schirm.Abbild``). ``bereich="fenster"``: only the front window –
        less to encode, send and look at; without a usable front window the whole screen."""
        found = self.aufnahme(bereich)
        if found is None:
            raise self._nicht()
        image, rect = found
        return schirm.als_jpeg(image, rect)

    def aufnahme(self, bereich: str = "") -> "tuple[Image, schirm.Rect] | None":
        """The picture itself, taken in this process, and its place in screen points. ``None``: not possible here."""
        return None

    def bildschirme(self) -> list[schirm.Schirm]:
        """All monitors, the main one first (nightly list D17)."""
        return []

    def flaeche(self, bereich: str = "") -> schirm.Rect:
        """What a picture shows: the monitor with the front window, „fenster“, „alle“, or a monitor by its number."""
        screens = self.bildschirme()
        if bereich == "alle":
            return schirm.gesamt(screens)
        if bereich.isdigit():
            if not 1 <= int(bereich) <= len(screens):
                raise ZugriffError(f"Einen Bildschirm {bereich} gibt es hier nicht – angeschlossen: {len(screens)}.")
            return screens[int(bereich) - 1].rect
        if bereich != "fenster" and len(screens) < 2:
            return screens[0].rect
        frame = self.rahmen()
        if bereich == "fenster" and frame and (cut := schirm.zuschneiden(frame, schirm.gesamt(screens))):
            return cut
        return schirm.bei(screens, frame).rect

    def schirm_vorne(self, frisch: bool = True) -> str:
        """Number of the monitor with the front window, "" with only one. ``frisch=False``: up to 0.7 s old will do."""
        when, nr = getattr(self, "_schirm_vorne", (-9.0, ""))
        if frisch or time.monotonic() - when > 0.7:
            screens = self.bildschirme()
            nr = str(schirm.bei(screens, self.rahmen()).nr) if len(screens) > 1 else ""
            self._schirm_vorne = (time.monotonic(), nr)
        return nr

    def rahmen(self) -> "schirm.Rect | None":
        """Place and size of the front window (web: of the visible page) in the points clicks count in (D16)."""
        return None

    def fenster(self) -> list[dict]:
        raise self._nicht()

    def programme(self) -> list[str]:
        raise self._nicht()

    def elemente(self) -> dict:
        """Vorderes Fenster: ``{"programm", "titel", "items": [{rolle, name, x, y, b, h, zusatz}]}`` – Ecke und Größe in
        Bildschirmpunkten, so wie die Bedienungshilfen sie melden (umgerechnet wird in ``elemente.aufbereiten``)."""
        raise self._nicht()

    def oeffnen(self, programm: str, ziel: str = "") -> None:
        raise self._nicht()

    def datei(self, ziel: str) -> None:
        raise self._nicht()

    def vordergrund(self, programm: str) -> None:
        raise self._nicht()

    def beenden(self, programm: str) -> None:
        raise self._nicht()

    def tippen(self, text: str) -> None:
        raise self._nicht()

    def tasten(self, keys: list[str]) -> None:
        raise self._nicht()

    def klicken(self, x: int, y: int, doppelt: bool = False, rechts: bool = False) -> None:
        raise self._nicht()

    def scrollen(self, richtung: str, menge: int, x: int | None = None, y: int | None = None) -> None:
        raise self._nicht()

    def ziehen(self, x: int, y: int, nach_x: int, nach_y: int) -> None:
        raise self._nicht()

    def zeigen(self, x: int, y: int) -> None:
        raise self._nicht()

    # Clipboard (nightly list D10): borrowed – what was in it comes back afterwards
    def _ablage_sichern(self) -> object:
        raise self._nicht()

    def _ablage_zurueck(self, content: object) -> None:
        raise self._nicht()

    def _ablage_text(self) -> tuple[str, int]:
        """The text in the clipboard and a number that changes with every new content."""
        raise self._nicht()

    def _ablage_setzen(self, text: str) -> None:
        raise self._nicht()

    def _befehl(self, key: str) -> None:
        self.tasten(["cmd" if self.system == "mac" else "ctrl", key])

    def einfuegen(self, text: str) -> None:
        """Paste instead of typing: a long text arrives at once, and line breaks do not press Enter."""
        before = self._ablage_sichern()
        try:
            self._ablage_setzen(text)
            self._befehl("v")
            time.sleep(EINFUEGE_ZEIT)  # the program fetches the text itself – only then may the old content return
        finally:
            self._ablage_zurueck(before)

    def kopieren(self) -> str:
        """The marked text. Only what this copy command brought – never what the clipboard held before (that could be a
        password from a password manager)."""
        before, mark = self._ablage_sichern(), self._ablage_text()[1]
        try:
            self._befehl("c")
            end = time.monotonic() + 1.0
            while True:
                time.sleep(0.04)
                text, now_ = self._ablage_text()
                if now_ != mark:
                    break
                if time.monotonic() >= end:
                    raise ZugriffError("Es ist nichts markiert (oder das Programm lässt kein Kopieren zu). Erst markieren, "
                                       "z. B. mit " + ("Cmd+A." if self.system == "mac" else "Strg+A."))
        finally:
            self._ablage_zurueck(before)
        if not text:
            raise ZugriffError("Kopiert wurde kein Text (vielleicht ein Bild oder eine Datei).")
        return text

    def auswaehlen(self, name: str, option: str, rolle: str = "", nummer: int = 0) -> str:
        """Open a pop-up menu and pick an entry: click it when the open list reports it, else type its name and press
        Enter – both systems jump to the entry that way."""
        from . import elemente as _elemente

        hit = self.suchen(name, rolle, nummer)
        self.klicken(round(hit["mx"]), round(hit["my"]))
        end = time.monotonic() + 0.8
        while time.monotonic() < end:
            time.sleep(0.08)
            nicht_gestoppt()
            listed = [i for i in (self.elemente() or {}).get("items") or []
                      if _elemente.rolle(i.get("rolle"), i.get("unterrolle")) in ("Menüeintrag", "Listeneintrag", "Eintrag")]
            try:
                entry = _elemente.finden(listed, option)
            except ValueError:
                continue
            self.klicken(round(entry["mx"]), round(entry["my"]))
            return entry["name"]
        self.tippen(option)
        self.tasten(["enter"])
        return ""

    def suchen(self, name: str, rolle: str = "", nummer: int = 0) -> dict:
        """Find an element of the front window by its name (nightly list D6) – one accessibility read. Returns it with
        ``rolle_text`` and its centre ``mx``/``my`` in screen points."""
        from . import elemente as _elemente

        raw = self.elemente() or {}
        try:
            hit = _elemente.finden(raw.get("items") or [], name, rolle, nummer)
        except _elemente.NichtGefunden as exc:
            hit = self.blick(name, raw.get("items") or []) if self.blick and not nummer else None
            if hit is None:
                raise ZugriffError(str(exc)) from None
        except ValueError as exc:
            raise ZugriffError(str(exc)) from None
        if GESPERRT.search(hit["name"]):  # „Term“ could find the Dock icon „Terminal“
            raise ZugriffError(f"„{hit['name']}“ führt Befehle aus oder verändert das System – darauf klickt Ægis nie, "
                               "auch nicht mit Erlaubnis.")
        return hit | {"programm": raw.get("programm") or ""}

    def klicken_element(self, name: str, rolle: str = "", nummer: int = 0, doppelt: bool = False,
                        rechts: bool = False) -> dict:
        """Click by name: one accessibility read and one click, instead of screenshot → model reads coordinates → click.
        Returns the element that was clicked."""
        hit = self.suchen(name, rolle, nummer)
        self.klicken(round(hit["mx"]), round(hit["my"]), doppelt, rechts)
        return {key: hit[key] for key in ("name", "rolle_text", "mx", "my", "programm", "modell", "modell_ms") if key in hit}

    def vorne(self) -> dict | None:
        """Front program and window title ``{"programm", "titel"}`` – ``None`` when this computer cannot tell."""
        return None

    def _vorne_sicher(self) -> dict | None:
        try:
            return self.vorne()
        except Exception:  # noqa: BLE001 – asking must never break a step
            return None

    def warte_bereit(self, programm: str, vorher: dict | None, timeout: float) -> dict:
        """Wait until ``programm`` is in front (or, without a name, until the front window changed) – instead of a fixed
        pause (nightly list D5). Ready also counts when the front changed from ``vorher`` (an app whose name differs
        from what the model wrote, e.g. „Calculator“ vs. „Rechner“). Returns ``{"bereit": True|False|None, "ms"}``;
        ``None`` = this computer cannot tell, so the old fixed pause was used."""
        start = time.monotonic()
        nicht_gestoppt()
        current = self._vorne_sicher()
        if current is None or (not programm and vorher is None):
            time.sleep(PAUSE_OHNE_SICHT)
            return {"bereit": None, "ms": round((time.monotonic() - start) * 1000)}
        while True:
            if current is not None and (passt(programm, current) or (
                    vorher is not None and _schluessel(current) != _schluessel(vorher) and current.get("programm"))):
                time.sleep(RUHE)  # the window is there – give it a moment to take keyboard focus
                return {"bereit": True, "ms": round((time.monotonic() - start) * 1000), "vorne": current}
            if time.monotonic() - start >= timeout:
                return {"bereit": False, "ms": round((time.monotonic() - start) * 1000), "vorne": current}
            time.sleep(TAKT)
            nicht_gestoppt()
            current = self._vorne_sicher()


PAUSE_OHNE_SICHT = 0.8  # the old fixed pause, only where the front program cannot be read
EINFUEGE_ZEIT = 0.4
RUHE = 0.15
TAKT = 0.08


def _norm_name(text: object) -> str:
    name = str(text or "").strip().lower()
    for suffix in (".exe", ".app"):
        if name.endswith(suffix):
            name = name[: -len(suffix)]
    return name


def _schluessel(front: dict | None) -> tuple:
    return (_norm_name((front or {}).get("programm")), str((front or {}).get("titel") or ""))


def passt(programm: str, front: dict | None) -> bool:
    """Is ``programm`` (as the model wrote it) the front program? Name in either direction, or in the window title."""
    want = _norm_name(programm)
    if not want or not front:
        return False
    name = _norm_name(front.get("programm"))
    title = str(front.get("titel") or "").lower()
    return bool(name) and (want in name or (len(name) >= 3 and name in want)) or want in title


def pfad_im_home(ziel: str) -> str:
    """Dateien und Ordner nur im Benutzerordner (Dokumente, Schreibtisch, Downloads …)."""
    if ziel.lower().startswith(("http://", "https://")):
        return ziel
    path = Path(os.path.expanduser(ziel)).resolve()
    home = Path.home().resolve()
    if path != home and home not in path.parents:
        raise ZugriffError(f"Ægis öffnet nur Dateien und Ordner in Ihrem Benutzerordner ({home}).")
    if not path.exists():
        raise ZugriffError(f"„{path}“ gibt es nicht.")
    return str(path)


# --- Helper process (roadmap D4) ------------------------------------------------------------------------------------
# Each operation is written once (below) and used two ways: inside the long-running helper (fast, the normal case) and
# as a single process for this one action (fallback when the helper cannot start or has died).
def _helfer_bereit_aus() -> bool:
    return os.environ.get("AEGIS_ZUGRIFF_HELFER", "").strip().lower() in ("0", "aus", "off", "nein")


class _MitHelfer(Steuerung):
    """Shared by Mac and Windows: run an operation in the helper, fall back to one process per action."""

    def __init__(self):
        self._helfer: Helfer | None = None
        self._kaputt_bis = 0.0  # after the helper failed to start: one process per action for a while

    def _neuer_helfer(self) -> Helfer:  # pragma: no cover – per system
        raise NotImplementedError

    def _einzeln(self, op: str, args: dict, what: str, timeout: float) -> str:  # pragma: no cover – per system
        raise NotImplementedError

    def helfer(self) -> Helfer | None:
        if _helfer_bereit_aus() or time.monotonic() < self._kaputt_bis:
            return None
        if self._helfer is None:
            self._helfer = self._neuer_helfer()
        return self._helfer

    def vorwaermen(self) -> bool:
        """Start the helper in advance (e.g. when a live session begins), so the first step does not wait for it."""
        helper = self.helfer()
        if helper is None:
            return False
        try:
            helper.starten()
            return True
        except HelferKaputt as exc:
            log.warning("%s", exc)
            self._kaputt_bis = time.monotonic() + 300
            return False

    def _op(self, op: str, args: dict, what: str, timeout: float = 20.0) -> str:
        helper = self.helfer()
        if helper is not None:
            try:
                return helper.aufrufen(op, args, timeout)
            except HelferKaputt as exc:
                log.warning("%s – weiter mit einem Prozess je Aktion", exc)
                if helper.starts >= 3:  # keeps failing: leave it alone for five minutes
                    self._kaputt_bis = time.monotonic() + 300
            except ZugriffError as exc:
                raise ZugriffError(f"{what} hat nicht geklappt: {exc}") from None
        return self._einzeln(op, args, what, timeout)

    def beenden_helfer(self) -> None:
        if self._helfer is not None:
            self._helfer.beenden()


# --- macOS ------------------------------------------------------------------------------------------------------------
_JXA_VORSPANN = "ObjC.import('Foundation'); ObjC.import('AppKit'); ObjC.import('CoreGraphics');\n"
# Each body gets the values as ``a`` and returns a string.
_JXA_OPS = {
    "programme": """
const apps = $.NSWorkspace.sharedWorkspace.runningApplications;
const front = $.NSWorkspace.sharedWorkspace.frontmostApplication;
const out = [];
for (let i = 0; i < apps.count; i++) {
  const app = apps.objectAtIndex(i);
  if (app.activationPolicy !== $.NSApplicationActivationPolicyRegular) continue;
  out.push({programm: ObjC.unwrap(app.localizedName), vorne: front && app.processIdentifier === front.processIdentifier});
}
return JSON.stringify(out);
""",
    "fensterrahmen": """
const front = $.NSWorkspace.sharedWorkspace.frontmostApplication;
const pid = front ? front.processIdentifier : 0;
const list = ObjC.deepUnwrap(ObjC.castRefToObject($.CGWindowListCopyWindowInfo(1 | 16, 0))) || [];
const w = list.find(i => i.kCGWindowOwnerPID === pid && i.kCGWindowLayer === 0 && i.kCGWindowAlpha !== 0);
if (!w) return '';
const b = w.kCGWindowBounds;
return JSON.stringify([b.X, b.Y, b.Width, b.Height]);
""",
    "breite": "return String($.NSScreen.mainScreen.frame.size.width);",
    "vorne": """
const f = $.NSWorkspace.sharedWorkspace.frontmostApplication;
return JSON.stringify({programm: f ? ObjC.unwrap(f.localizedName) : '', titel: ''});
""",
    "beenden": "Application(a.app).quit(); return 'ok';",
    "tippen": """
const se = Application('System Events');
const lines = String(a.text).split('\\n');
lines.forEach((line, i) => { if (line) se.keystroke(line); if (i < lines.length - 1) se.keyCode(36); });
return 'ok';
""",
    "tasten": """
const spec = a.tasten;
const codes = {enter: 36, tab: 48, esc: 53, space: 49, backspace: 51, delete: 117, up: 126, down: 125, left: 123,
  right: 124, home: 115, end: 119, pageup: 116, pagedown: 121, f1: 122, f2: 120, f3: 99, f4: 118, f5: 96, f6: 97,
  f7: 98, f8: 100, f9: 101, f10: 109, f11: 103, f12: 111};
const mods = {cmd: 'command down', ctrl: 'control down', alt: 'option down', shift: 'shift down'};
const using = spec.filter(k => mods[k]).map(k => mods[k]);
const key = spec.filter(k => !mods[k] && k !== 'win')[0];
const se = Application('System Events');
if (!key) throw new Error('Nur Zusatztasten');
if (codes[key] !== undefined) se.keyCode(codes[key], {using}); else se.keystroke(key, {using});
return 'ok';
""",
    "klick": """
const p = $.CGPointMake(Number(a.x), Number(a.y));
const right = !!a.rechts, twice = !!a.doppelt;
const down = right ? $.kCGEventRightMouseDown : $.kCGEventLeftMouseDown;
const up = right ? $.kCGEventRightMouseUp : $.kCGEventLeftMouseUp;
const button = right ? $.kCGMouseButtonRight : $.kCGMouseButtonLeft;
$.CGEventPost($.kCGHIDEventTap, $.CGEventCreateMouseEvent(null, $.kCGEventMouseMoved, p, button));
for (let n = 1; n <= (twice ? 2 : 1); n++) {
  const d = $.CGEventCreateMouseEvent(null, down, p, button), u = $.CGEventCreateMouseEvent(null, up, p, button);
  $.CGEventSetIntegerValueField(d, $.kCGMouseEventClickState, n);
  $.CGEventSetIntegerValueField(u, $.kCGMouseEventClickState, n);
  $.CGEventPost($.kCGHIDEventTap, d); $.CGEventPost($.kCGHIDEventTap, u);
}
return 'ok';
""",
    "scrollen": """
if (a.x !== null && a.x !== undefined) {
  $.CGEventPost($.kCGHIDEventTap, $.CGEventCreateMouseEvent(null, $.kCGEventMouseMoved, $.CGPointMake(a.x, a.y), 0));
}
for (let i = 0; i < a.menge; i++) {
  $.CGEventPost($.kCGHIDEventTap, $.CGEventCreateScrollWheelEvent2(null, 1, 2, a.dy * 3, a.dx * 3, 0));
  delay(0.012);
}
return 'ok';
""",
    "ziehen": """
const post = (type, x, y) => $.CGEventPost($.kCGHIDEventTap, $.CGEventCreateMouseEvent(null, type, $.CGPointMake(x, y), 0));
post($.kCGEventMouseMoved, a.x, a.y); post($.kCGEventLeftMouseDown, a.x, a.y); delay(0.08);
for (let i = 1; i <= 16; i++) {
  post($.kCGEventLeftMouseDragged, a.x + (a.nach_x - a.x) * i / 16, a.y + (a.nach_y - a.y) * i / 16); delay(0.012);
}
delay(0.1); post($.kCGEventLeftMouseUp, a.nach_x, a.nach_y);
return 'ok';
""",
    "zeigen": """
$.CGEventPost($.kCGHIDEventTap, $.CGEventCreateMouseEvent(null, $.kCGEventMouseMoved, $.CGPointMake(a.x, a.y), 0));
return 'ok';
""",
    "ablage_text": """
const pb = $.NSPasteboard.generalPasteboard;
const s = pb.stringForType('public.utf8-plain-text');
return JSON.stringify({text: s.isNil() ? '' : s.js, marke: Number(pb.changeCount)});
""",
    "ablage_setzen": """
const pb = $.NSPasteboard.generalPasteboard;
pb.clearContents;
pb.setStringForType($(a.text), 'public.utf8-plain-text');
pb.setStringForType($(''), 'org.nspasteboard.TransientType');
return 'ok';
""",
    "ablage_sichern": """
const items = $.NSPasteboard.generalPasteboard.pasteboardItems, out = [];
let size = 0;
for (let i = 0; !items.isNil() && i < items.count; i++) {
  const item = items.objectAtIndex(i), types = item.types, one = {};
  for (let k = 0; k < types.count; k++) {
    const data = item.dataForType(types.objectAtIndex(k));
    if (data.isNil() || (size += Number(data.length)) > 12000000) continue;
    one[types.objectAtIndex(k).js] = data.base64EncodedStringWithOptions(0).js;
  }
  out.push(one);
}
return JSON.stringify(out);
""",
    "ablage_zurueck": """
const pb = $.NSPasteboard.generalPasteboard, list = $.NSMutableArray.alloc.init;
pb.clearContents;
for (const one of a.items || []) {
  const item = $.NSPasteboardItem.alloc.init;
  for (const type of Object.keys(one)) {
    item.setDataForType($.NSData.alloc.initWithBase64EncodedStringOptions(one[type], 0), type);
  }
  list.addObject(item);
}
if (list.count > 0) pb.writeObjects(list);
return 'ok';
""",
    "elemente": """
const se = Application('System Events');
const out = {programm: '', titel: '', items: []};
const MAX = 320;
const CONTAINER = ['AXGroup', 'AXScrollArea', 'AXSplitGroup', 'AXToolbar', 'AXTabGroup', 'AXList', 'AXOutline',
  'AXTable', 'AXRow', 'AXSheet', 'AXLayoutArea', 'AXWebArea', 'AXBrowser', 'AXDrawer', 'AXPopover', 'AXCell',
  'AXRadioGroup', 'AXGrid', 'AXUnknown'];
function bulk(spec, what, n) { try { return spec.uiElements[what](); } catch (e) { return new Array(n).fill(null); } }
function walk(spec, depth) {
  if (depth > 8 || out.items.length >= MAX) return;
  let roles;
  try { roles = spec.uiElements.role(); } catch (e) { return; }
  const n = roles.length;
  if (!n) return;
  const names = bulk(spec, 'name', n), descs = bulk(spec, 'description', n), pos = bulk(spec, 'position', n),
    sizes = bulk(spec, 'size', n), subs = bulk(spec, 'subrole', n), titles = bulk(spec, 'title', n),
    enabled = bulk(spec, 'enabled', n);
  for (let i = 0; i < n && out.items.length < MAX; i++) {
    const p = pos[i] || [0, 0], s = sizes[i] || [0, 0];
    let zusatz = enabled[i] === false ? 'nicht verfügbar' : '';
    if (roles[i] === 'AXCheckBox' || roles[i] === 'AXRadioButton') {
      try { const v = spec.uiElements[i].value(); zusatz = zusatz || (v ? 'an' : 'aus'); } catch (e) {}
    }
    out.items.push({rolle: roles[i], unterrolle: subs[i] || '', name: names[i] || titles[i] || descs[i] || '',
      x: p[0], y: p[1], b: s[0], h: s[1], zusatz});
  }
  for (let i = 0; i < n && out.items.length < MAX; i++) {
    if (CONTAINER.indexOf(roles[i]) >= 0) walk(spec.uiElements[i], depth + 1);
  }
}
const procs = se.applicationProcesses.whose({frontmost: true})();
if (procs.length) {
  const p = procs[0];
  out.programm = p.name();
  try {
    const bar = p.menuBars[0].menuBarItems;
    const names = bar.name(), pos = bar.position(), sizes = bar.size();
    for (let i = 1; i < names.length; i++) {
      out.items.push({rolle: 'AXMenuBarItem', name: names[i], x: pos[i][0], y: pos[i][1], b: sizes[i][0], h: sizes[i][1]});
    }
  } catch (e) {}
  if (p.windows.length > 0) {
    const w = p.windows[0];
    try { out.titel = w.name() || ''; } catch (e) {}
    walk(w, 0);
  }
}
return JSON.stringify(out);
""",
}
# The loop of the helper: reads one base64 line, runs the named operation from OPS, writes one base64 line back.
_JXA_SCHLEIFE = """
const stdin = $.NSFileHandle.fileHandleWithStandardInput, stdout = $.NSFileHandle.fileHandleWithStandardOutput;
let buffer = '';
function enc(text) { return $(text).dataUsingEncoding($.NSUTF8StringEncoding).base64EncodedStringWithOptions(0).js; }
function dec(text) {
  const data = $.NSData.alloc.initWithBase64EncodedStringOptions(text, 0);
  return $.NSString.alloc.initWithDataEncoding(data, $.NSUTF8StringEncoding).js;
}
function send(obj) { stdout.writeData($(enc(JSON.stringify(obj)) + '\\n').dataUsingEncoding($.NSUTF8StringEncoding)); }
function nextLine() {
  while (buffer.indexOf('\\n') < 0) {
    const data = stdin.availableData;
    if (data.length === 0) return null;
    buffer += $.NSString.alloc.initWithDataEncoding(data, $.NSUTF8StringEncoding).js;
  }
  const i = buffer.indexOf('\\n');
  const line = buffer.slice(0, i);
  buffer = buffer.slice(i + 1);
  return line;
}
function schleife() {
  send({id: 0, ok: true, out: 'bereit'});
  for (;;) {
    const line = nextLine();
    if (line === null) return;
    if (!line.trim()) continue;
    let req;
    try { req = JSON.parse(dec(line.trim())); } catch (e) { continue; }
    // let AppKit take in what changed since the last request (front app, running apps) – a long-running script
    // does not spin a run loop by itself, so NSWorkspace would otherwise report stale values
    $.NSRunLoop.currentRunLoop.runUntilDate($.NSDate.dateWithTimeIntervalSinceNow(0.005));
    try {
      if (!Object.prototype.hasOwnProperty.call(OPS, req.op)) throw new Error('Unbekannte Aktion');
      send({id: req.id, ok: true, out: String(OPS[req.op](req.args || {}))});
    } catch (e) {
      send({id: req.id, ok: false, error: String((e && e.message) || e)});
    }
  }
}
schleife();
"""


def jxa_helfer_skript(ops: dict[str, str] | None = None) -> str:
    ops = _JXA_OPS if ops is None else ops
    funcs = ",\n".join(f"  {json.dumps(name)}: function (a) {{\n{body}\n  }}" for name, body in ops.items())
    return _JXA_VORSPANN + "const OPS = {\n" + funcs + "\n};\n" + _JXA_SCHLEIFE


def jxa_einzeln_skript(op: str) -> str:
    return (_JXA_VORSPANN + "const a = JSON.parse($.NSProcessInfo.processInfo.environment.objectForKey('AEGIS_ARGS')"
            ".js || '{}');\n(function (a) {\n" + _JXA_OPS[op] + "\n})(a);\n")


_MAC_RECHTE = ("Systemeinstellungen → Datenschutz & Sicherheit → Bedienungshilfen: „Ægis“ einschalten (für Tippen, "
               "Tasten und Klicks).")


class MacSteuerung(_MitHelfer):
    system = "mac"

    def _neuer_helfer(self) -> Helfer:
        return Helfer(["/usr/bin/osascript", "-l", "JavaScript", "-e", jxa_helfer_skript()], "macOS")

    def _einzeln(self, op: str, args: dict, what: str, timeout: float) -> str:
        return _call(["/usr/bin/osascript", "-l", "JavaScript", "-e", jxa_einzeln_skript(op)], what, timeout=timeout,
                     env={"AEGIS_ARGS": json.dumps(args, ensure_ascii=False)})

    def _mit_rechten(self, op: str, args: dict, what: str, timeout: float = 20.0) -> str:
        try:
            return self._op(op, args, what, timeout)
        except ZugriffError as exc:
            raise ZugriffError(f"{exc} {_MAC_RECHTE}") from None

    def rahmen(self) -> "schirm.Rect | None":
        frame = json.loads(self._op("fensterrahmen", {}, "Fensterrahmen", timeout=5.0) or "null")
        return tuple(frame) if frame else None

    def bildschirme(self) -> list[schirm.Schirm]:
        return schirm.mac_schirme()

    def aufnahme(self, bereich: str = "") -> "tuple[Image, schirm.Rect] | None":
        try:
            rect = self.flaeche(bereich)
            image = schirm.mac_bild(rect)
        except ZugriffError:
            raise
        except Exception as exc:  # noqa: BLE001 – a later macOS may drop the call: ``screencapture`` still works
            log.info("Bildschirmfoto im Prozess nicht möglich: %s", exc)
            return None
        return (image, rect) if image is not None else None

    def bildschirm(self, bereich: str = "") -> tuple[bytes, dict]:
        found = self.aufnahme(bereich)
        if found is not None:
            return schirm.als_jpeg(*found)
        with tempfile.TemporaryDirectory(prefix="aegis-bild-") as tmp:
            target = Path(tmp) / "bildschirm.png"
            place = self._rueckfall_schirm(bereich)
            _call(["/usr/sbin/screencapture", "-x", *(["-D", str(place.nr)] if place else ["-m"]), "-t", "png", str(target)],
                  "Bildschirmfoto")
            if not target.exists() or target.stat().st_size < 100:
                raise ZugriffError("macOS hat kein Bildschirmfoto geliefert. Bitte in den Systemeinstellungen → "
                                   "Datenschutz & Sicherheit → Bildschirm- & Systemaudioaufnahme „Ægis“ erlauben.")
            data = target.read_bytes()
        if place:
            from PIL import Image as pil

            return schirm.als_jpeg(pil.open(io.BytesIO(data)), place.rect)
        try:
            width = int(float(self._op("breite", {}, "Bildschirmgröße").strip() or 0))
        except (ValueError, ZugriffError):
            width = 0
        return verkleinern(data, width)

    def _rueckfall_schirm(self, bereich: str) -> "schirm.Schirm | None":
        """The whole monitor for ``screencapture`` (it counts the main one first, too); ``None`` = take the main one."""
        try:
            screens = self.bildschirme()
            rect = self.flaeche(bereich if bereich.isdigit() else "")
            return next((s for s in screens if s.rect == rect), None) if len(screens) > 1 else None
        except ZugriffError:
            raise
        except Exception:  # noqa: BLE001 – CoreGraphics itself is missing
            return None

    def fenster(self) -> list[dict]:
        try:
            return json.loads(self._op("programme", {}, "Programmliste") or "[]")
        except ValueError:
            raise ZugriffError("Die Programmliste war nicht lesbar.") from None

    def programme(self) -> list[str]:
        names: set[str] = set()
        for folder in (Path("/Applications"), Path("/System/Applications"), Path("/Applications/Utilities"),
                       Path.home() / "Applications"):
            try:
                names.update(p.stem for p in folder.glob("*.app"))
            except OSError:
                continue
        return sorted(names, key=str.lower)

    def elemente(self) -> dict:
        raw = self._mit_rechten("elemente", {}, "Bedienelemente lesen", timeout=30.0)
        try:
            return json.loads(raw or "{}")
        except ValueError:
            raise ZugriffError("Die Bedienelemente waren nicht lesbar.") from None

    def oeffnen(self, programm: str, ziel: str = "") -> None:
        _call(["/usr/bin/open", "-a", programm] + ([pfad_im_home(ziel)] if ziel else []), f"„{programm}“ öffnen")

    def datei(self, ziel: str) -> None:
        _call(["/usr/bin/open", pfad_im_home(ziel)], "Öffnen")

    def vordergrund(self, programm: str) -> None:
        _call(["/usr/bin/open", "-a", programm], f"„{programm}“ nach vorn holen")

    def beenden(self, programm: str) -> None:
        self._op("beenden", {"app": programm}, f"„{programm}“ beenden")

    def tippen(self, text: str) -> None:
        for i in range(0, len(text), 60):  # in pieces, so a stop comes through in the middle of a long text
            nicht_gestoppt()
            self._mit_rechten("tippen", {"text": text[i:i + 60]}, "Tippen")

    def tasten(self, keys: list[str]) -> None:
        with WAECHTER.eigen():
            self._mit_rechten("tasten", {"tasten": list(keys)}, "Tasten")

    def vorne(self) -> dict | None:
        try:
            data = json.loads(self._op("vorne", {}, "Vorderes Programm", timeout=5.0) or "{}")
        except (ValueError, ZugriffError):
            return None
        return {"programm": str(data.get("programm") or ""), "titel": str(data.get("titel") or "")}

    def klicken(self, x: int, y: int, doppelt: bool = False, rechts: bool = False) -> None:
        with WAECHTER.eigen():
            self._op("klick", {"x": x, "y": y, "rechts": bool(rechts), "doppelt": bool(doppelt)}, "Klicken")

    def scrollen(self, richtung: str, menge: int, x: int | None = None, y: int | None = None) -> None:
        dx, dy = _RICHTUNG[richtung]
        with WAECHTER.eigen():
            self._op("scrollen", {"dx": dx, "dy": dy, "menge": menge, "x": x, "y": y}, "Scrollen")

    def ziehen(self, x: int, y: int, nach_x: int, nach_y: int) -> None:
        with WAECHTER.eigen():
            self._op("ziehen", {"x": x, "y": y, "nach_x": nach_x, "nach_y": nach_y}, "Ziehen")

    def zeigen(self, x: int, y: int) -> None:
        with WAECHTER.eigen():
            self._op("zeigen", {"x": x, "y": y}, "Zeigen")

    def _ablage_sichern(self) -> object:
        return json.loads(self._op("ablage_sichern", {}, "Zwischenablage lesen") or "[]")

    def _ablage_zurueck(self, content: object) -> None:
        self._op("ablage_zurueck", {"items": content}, "Zwischenablage zurücksetzen")

    def _ablage_text(self) -> tuple[str, int]:
        data = json.loads(self._op("ablage_text", {}, "Zwischenablage lesen") or "{}")
        return str(data.get("text") or ""), int(data.get("marke") or 0)

    def _ablage_setzen(self, text: str) -> None:
        self._op("ablage_setzen", {"text": text}, "Zwischenablage füllen")


# --- Windows ----------------------------------------------------------------------------------------------------------
# Loaded once – in the helper at start, in the fallback for each process. Add-Type for the native type only once per
# session (a second Add-Type with the same name fails).
_PS_VORSPANN = r"""
Add-Type -AssemblyName UIAutomationClient, UIAutomationTypes
if (-not ('Aegis.Native' -as [type])) {
  Add-Type -Namespace Aegis -Name Native -MemberDefinition '[DllImport("user32.dll")] public static extern bool SetProcessDPIAware(); [DllImport("user32.dll")] public static extern System.IntPtr SetThreadDpiAwarenessContext(System.IntPtr value); [DllImport("user32.dll")] public static extern System.IntPtr GetForegroundWindow();'
}
# real pixels on every monitor (per monitor v2); before Windows 10 1607 only the scaling of the main one counts
try { $dpi = [Aegis.Native]::SetThreadDpiAwarenessContext([System.IntPtr](-4)) } catch { $dpi = [System.IntPtr]::Zero }
if ($dpi -eq [System.IntPtr]::Zero) { [Aegis.Native]::SetProcessDPIAware() | Out-Null }
"""
# Each body gets the values as ``$a`` and outputs one string. Errors with ``throw`` (never ``exit``: that would end
# the helper).
_PS_OPS = {
    "fenster": r"""
$list = @(Get-Process | Where-Object { $_.MainWindowTitle } |
  Select-Object @{n='programm';e={ if ($_.Description) { $_.Description } else { $_.ProcessName } }}, @{n='titel';e={$_.MainWindowTitle}}, @{n='prozess';e={$_.ProcessName}})
ConvertTo-Json -InputObject $list -Compress
""",
    "apps": r"""
$list = @(Get-StartApps | Select-Object Name, AppID)
ConvertTo-Json -InputObject $list -Compress
""",
    "vorn": r"""
$n = [string]$a.app
$p = Get-Process | Where-Object { $_.MainWindowTitle -and ($_.ProcessName -like "*$n*" -or $_.MainWindowTitle -like "*$n*" -or $_.Description -like "*$n*") } | Select-Object -First 1
if (-not $p) { throw 'kein offenes Fenster' }
$w = New-Object -ComObject WScript.Shell
$null = $w.AppActivate($p.Id)
'ok'
""",
    "beenden": r"""
$n = [string]$a.app
$p = Get-Process | Where-Object { $_.MainWindowTitle -and ($_.ProcessName -like "*$n*" -or $_.Description -like "*$n*") }
if (-not $p) { throw 'läuft nicht' }
$p | ForEach-Object { $null = $_.CloseMainWindow() }
'ok'
""",
    "elemente": r"""
$A = [System.Windows.Automation.AutomationElement]
$root = $A::FromHandle([Aegis.Native]::GetForegroundWindow())
$items = New-Object System.Collections.ArrayList
$all = $root.FindAll([System.Windows.Automation.TreeScope]::Descendants, [System.Windows.Automation.Condition]::TrueCondition)
foreach ($e in $all) {
  if ($items.Count -ge 320) { break }
  $c = $e.Current
  if ($c.IsOffscreen -or -not $c.Name) { continue }
  $r = $c.BoundingRectangle
  if ($r.IsEmpty -or $r.Width -lt 2) { continue }
  $z = ''
  if (-not $c.IsEnabled) { $z = 'nicht verfügbar' }
  else { try { $t = $e.GetCurrentPattern([System.Windows.Automation.TogglePattern]::Pattern); $z = if ("$($t.Current.ToggleState)" -eq 'On') { 'an' } else { 'aus' } } catch {} }
  $null = $items.Add([pscustomobject]@{rolle = ($c.ControlType.ProgrammaticName -replace '^ControlType\.', ''); name = $c.Name; x = $r.X; y = $r.Y; b = $r.Width; h = $r.Height; zusatz = $z})
}
$prog = ''
try { $p = Get-Process -Id $root.Current.ProcessId; $prog = if ($p.Description) { $p.Description } else { $p.ProcessName } } catch {}
[pscustomobject]@{programm = $prog; titel = $root.Current.Name; items = $items} | ConvertTo-Json -Compress -Depth 4
""",
}
_PS_SCHLEIFE = r"""
function Send-Antwort($obj) {
  $json = $obj | ConvertTo-Json -Compress
  [Console]::Out.WriteLine([Convert]::ToBase64String([Text.Encoding]::UTF8.GetBytes($json)))
  [Console]::Out.Flush()
}
Send-Antwort @{ id = 0; ok = $true; out = 'bereit' }
while ($true) {
  $line = [Console]::In.ReadLine()
  if ($null -eq $line) { break }
  if (-not $line.Trim()) { continue }
  $id = $null
  try {
    $req = [Text.Encoding]::UTF8.GetString([Convert]::FromBase64String($line.Trim())) | ConvertFrom-Json
    $id = $req.id
    $out = Invoke-AegisOp ([string]$req.op) $req.args
    Send-Antwort @{ id = $id; ok = $true; out = [string](@($out) -join "`n") }
  } catch {
    Send-Antwort @{ id = $id; ok = $false; error = [string]$_.Exception.Message }
  }
}
"""


def _ps_funktionen(ops: dict[str, str]) -> str:
    funcs = "\n".join(f"function AegisOp_{name}($a) {{\n{body}\n}}" for name, body in ops.items())
    cases = "\n".join(f"    '{name}' {{ return AegisOp_{name} $a }}" for name in ops)
    return (funcs + "\nfunction Invoke-AegisOp([string]$op, $a) {\n  switch -Exact ($op) {\n" + cases +
            "\n    default { throw 'Unbekannte Aktion' }\n  }\n}\n")


def ps_helfer_skript(ops: dict[str, str] | None = None, vorspann: str | None = None) -> str:
    return (_PS_VORSPANN if vorspann is None else vorspann) + _ps_funktionen(_PS_OPS if ops is None else ops) + \
        _PS_SCHLEIFE


def ps_einzeln_skript(op: str) -> str:
    return (_PS_VORSPANN + _ps_funktionen({op: _PS_OPS[op]}) +
            "$a = if ($env:AEGIS_ARGS) { $env:AEGIS_ARGS | ConvertFrom-Json } else { $null }\n"
            f"try {{ $r = Invoke-AegisOp '{op}' $a; "
            "[Console]::Out.Write([Convert]::ToBase64String([Text.Encoding]::UTF8.GetBytes([string](@($r) -join \"`n\")))) }"
            " catch { [Console]::Error.WriteLine($_.Exception.Message); exit 2 }\n")


def ps_kommando(script: str, exe: str = "powershell.exe") -> list[str]:
    """PowerShell with the script as -EncodedCommand (UTF-16LE, base64) – no temp file, stdin stays free for the
    helper's requests, and no quoting problems."""
    encoded = base64.b64encode(script.encode("utf-16-le")).decode("ascii")
    return [exe, "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-EncodedCommand", encoded]


_RICHTUNG = {"hoch": (0, 1), "runter": (0, -1), "links": (1, 0), "rechts": (-1, 0)}  # wheel turns (dx, dy)
_VK = {"ctrl": 0x11, "alt": 0x12, "shift": 0x10, "win": 0x5B, "cmd": 0x11, "enter": 0x0D, "tab": 0x09, "esc": 0x1B,
       "space": 0x20, "backspace": 0x08, "delete": 0x2E, "up": 0x26, "down": 0x28, "left": 0x25, "right": 0x27,
       "home": 0x24, "end": 0x23, "pageup": 0x21, "pagedown": 0x22}
APPS_CACHE = 120.0  # Start-menu list: read again after two minutes at the latest


class WindowsSteuerung(_MitHelfer):
    system = "windows"

    def __init__(self):
        super().__init__()
        self._apps: tuple[float, list[dict]] = (0.0, [])

    def _neuer_helfer(self) -> Helfer:
        return Helfer(ps_kommando(ps_helfer_skript()), "Windows")

    def _einzeln(self, op: str, args: dict, what: str, timeout: float) -> str:
        raw = _call(ps_kommando(ps_einzeln_skript(op)), what, timeout=timeout,
                    env={"AEGIS_ARGS": json.dumps(args, ensure_ascii=False)}).strip()
        try:  # base64, so that umlauts arrive whatever the console code page
            return base64.b64decode(raw).decode("utf-8") if raw else ""
        except ValueError:
            raise ZugriffError(f"{what}: Antwort nicht lesbar.") from None

    def rahmen(self) -> "schirm.Rect | None":  # pragma: no cover – Windows
        self._user32()  # DPI awareness first
        return schirm.windows_fenster()

    def bildschirme(self) -> list[schirm.Schirm]:
        self._user32()
        return schirm.windows_schirme()

    def aufnahme(self, bereich: str = "") -> "tuple[Image, schirm.Rect] | None":
        self._user32()  # DPI awareness first: window frame, picture and clicks then all count real pixels
        rect = self.flaeche(bereich)
        try:
            return schirm.windows_bild(rect), rect
        except OSError:
            raise ZugriffError("Windows hat kein Bildschirmfoto geliefert (ist der Bildschirm gesperrt?).") from None

    def _json(self, op: str, what: str) -> list[dict]:
        raw = self._op(op, {}, what, timeout=25.0).strip()
        if not raw:
            return []
        try:
            data = json.loads(raw)
        except ValueError:
            raise ZugriffError(f"{what}: Antwort nicht lesbar.") from None
        return data if isinstance(data, list) else [data]

    def fenster(self) -> list[dict]:
        return [{"programm": d.get("programm") or d.get("prozess"), "titel": d.get("titel") or ""}
                for d in self._json("fenster", "Fensterliste")]

    def elemente(self) -> dict:
        raw = self._op("elemente", {}, "Bedienelemente lesen", timeout=35.0).strip()
        try:
            return json.loads(raw or "{}")
        except ValueError:
            raise ZugriffError("Die Bedienelemente waren nicht lesbar.") from None

    def _start_apps(self) -> list[dict]:
        stamp, apps = self._apps
        if apps and time.monotonic() - stamp < APPS_CACHE:
            return apps
        try:
            apps = self._json("apps", "Programmliste")
        except ZugriffError:
            return apps
        self._apps = (time.monotonic(), apps)
        return apps

    def programme(self) -> list[str]:
        return sorted({a.get("Name", "") for a in self._start_apps() if a.get("Name")}, key=str.lower)

    def oeffnen(self, programm: str, ziel: str = "") -> None:
        apps = self._start_apps()
        wanted = programm.lower()
        match = next((a for a in apps if (a.get("Name") or "").lower() == wanted), None) or \
            next((a for a in apps if wanted in (a.get("Name") or "").lower()), None)
        if match and not ziel:
            _call(["explorer.exe", f"shell:AppsFolder\\{match['AppID']}"], f"„{programm}“ öffnen")
            return
        exe = programm if programm.lower().endswith(".exe") else programm + ".exe"
        args = [ziel and pfad_im_home(ziel)] if ziel else []
        try:
            subprocess.Popen([exe] + args, creationflags=0x00000008 | 0x00000200)  # DETACHED, eigene Prozessgruppe
        except OSError:
            raise ZugriffError(f"„{programm}“ gibt es auf diesem PC nicht. Mit dem Schritt „programme“ sehen Sie, "
                               "welche installiert sind.") from None

    def datei(self, ziel: str) -> None:
        os.startfile(pfad_im_home(ziel))  # type: ignore[attr-defined]  # nur Windows

    def vordergrund(self, programm: str) -> None:
        self._op("vorn", {"app": programm}, f"„{programm}“ nach vorn holen")

    def vorne(self) -> dict | None:
        """Front window straight from user32 – no PowerShell, a fraction of a millisecond."""
        try:
            import ctypes
            from ctypes import wintypes

            user32 = ctypes.windll.user32  # type: ignore[attr-defined]
            kernel32 = ctypes.windll.kernel32  # type: ignore[attr-defined]
            hwnd = user32.GetForegroundWindow()
            if not hwnd:
                return {"programm": "", "titel": ""}
            length = user32.GetWindowTextLengthW(hwnd)
            title = ctypes.create_unicode_buffer(length + 1)
            user32.GetWindowTextW(hwnd, title, length + 1)
            pid = wintypes.DWORD()
            user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
            name = ""
            handle = kernel32.OpenProcess(0x1000, False, pid.value)  # PROCESS_QUERY_LIMITED_INFORMATION
            if handle:
                size = wintypes.DWORD(1024)
                path = ctypes.create_unicode_buffer(1024)
                if kernel32.QueryFullProcessImageNameW(handle, 0, path, ctypes.byref(size)):
                    name = os.path.basename(path.value)
                kernel32.CloseHandle(handle)
            return {"programm": name, "titel": title.value}
        except Exception:  # noqa: BLE001 – not on Windows or no access: fall back to the fixed pause
            return None

    def beenden(self, programm: str) -> None:
        self._op("beenden", {"app": programm}, f"„{programm}“ beenden")

    # Eingaben über user32 (SendInput), damit Sonderzeichen und Umlaute genau so ankommen
    def _user32(self):
        import ctypes

        user32 = ctypes.windll.user32  # type: ignore[attr-defined]
        try:
            schirm.windows_dpi()
        except Exception:  # noqa: BLE001
            pass
        return ctypes, user32

    def tippen(self, text: str) -> None:
        ctypes, user32 = self._user32()
        from ctypes import wintypes

        class KEYBDINPUT(ctypes.Structure):
            _fields_ = [("wVk", wintypes.WORD), ("wScan", wintypes.WORD), ("dwFlags", wintypes.DWORD),
                        ("time", wintypes.DWORD), ("dwExtraInfo", ctypes.c_size_t)]

        class INPUT(ctypes.Structure):
            class _U(ctypes.Union):
                _fields_ = [("ki", KEYBDINPUT), ("pad", ctypes.c_byte * 32)]
            _anonymous_ = ("u",)
            _fields_ = [("type", wintypes.DWORD), ("u", _U)]

        def send(vk: int = 0, scan: int = 0, flags: int = 0) -> None:
            item = INPUT(type=1)
            item.ki = KEYBDINPUT(vk, scan, flags, 0, 0)
            user32.SendInput(1, ctypes.byref(item), ctypes.sizeof(INPUT))

        for char in text:
            nicht_gestoppt()
            if char == "\n":
                send(vk=0x0D)
                send(vk=0x0D, flags=0x0002)
                continue
            data = char.encode("utf-16-le")  # Zeichen außerhalb der BMP (Emoji) als zwei Einheiten
            for i in range(0, len(data), 2):
                code = int.from_bytes(data[i:i + 2], "little")
                send(scan=code, flags=0x0004)  # KEYEVENTF_UNICODE
                send(scan=code, flags=0x0004 | 0x0002)
            time.sleep(0.004)

    def tasten(self, keys: list[str]) -> None:
        _, user32 = self._user32()
        codes = [_VK.get(k) or (0x70 + int(k[1:]) - 1 if k.startswith("f") and len(k) > 1 else ord(k.upper()))
                 for k in keys]
        with WAECHTER.eigen():
            for code in codes:
                user32.keybd_event(code, 0, 0, 0)
            for code in reversed(codes):
                user32.keybd_event(code, 0, 0x0002, 0)

    @staticmethod
    def _maus_nach(user32, x: float, y: float) -> None:
        """Move the pointer like a mouse does: ``SetCursorPos`` alone is exact, but programs that wait for mouse input
        (dragging, hovering) do not notice it. Absolute moves count in 1/65535 of the whole desktop."""
        import ctypes
        from ctypes import wintypes

        left, top, width, height = (user32.GetSystemMetrics(i) for i in (76, 77, 78, 79))
        if width and height:
            user32.mouse_event(0x0001 | 0x4000 | 0x8000, round((x - left) * 65535 / width),
                               round((y - top) * 65535 / height), 0, 0)
        user32.SetCursorPos(round(x), round(y))
        # between monitors with different scaling Windows may convert the first jump with the old monitor's factor
        point = wintypes.POINT(round(x), round(y))
        if user32.GetCursorPos(ctypes.byref(point)) and (abs(point.x - x) > 1 or abs(point.y - y) > 1):
            user32.SetCursorPos(round(x), round(y))

    def klicken(self, x: int, y: int, doppelt: bool = False, rechts: bool = False) -> None:
        _, user32 = self._user32()
        with WAECHTER.eigen():
            self._maus_nach(user32, x, y)
            down, up = (0x0008, 0x0010) if rechts else (0x0002, 0x0004)
            for _ in range(2 if doppelt else 1):
                user32.mouse_event(down, 0, 0, 0, 0)
                user32.mouse_event(up, 0, 0, 0, 0)
                time.sleep(0.05)


    def scrollen(self, richtung: str, menge: int, x: int | None = None, y: int | None = None) -> None:
        _, user32 = self._user32()
        dx, dy = _RICHTUNG[richtung]
        with WAECHTER.eigen():
            if x is not None and y is not None:
                self._maus_nach(user32, x, y)
                time.sleep(0.02)
            for _ in range(menge):
                # wheel: positive = up; the horizontal wheel counts to the right
                user32.mouse_event(*((0x0800, 0, 0, dy * 120 & 0xFFFFFFFF, 0) if dy else
                                     (0x1000, 0, 0, -dx * 120 & 0xFFFFFFFF, 0)))
                time.sleep(0.012)

    def ziehen(self, x: int, y: int, nach_x: int, nach_y: int) -> None:
        _, user32 = self._user32()
        with WAECHTER.eigen():
            self._maus_nach(user32, x, y)
            time.sleep(0.03)
            user32.mouse_event(0x0002, 0, 0, 0, 0)
            try:
                time.sleep(0.08)
                for i in range(1, 17):  # programs start a drag only after they see the pointer travel
                    self._maus_nach(user32, x + (nach_x - x) * i / 16, y + (nach_y - y) * i / 16)
                    time.sleep(0.012)
                time.sleep(0.1)
            finally:
                user32.mouse_event(0x0004, 0, 0, 0, 0)

    def zeigen(self, x: int, y: int) -> None:
        _, user32 = self._user32()
        with WAECHTER.eigen():
            self._maus_nach(user32, x, y)

    def _ablage_sichern(self) -> object:
        return ablage.sichern()

    def _ablage_zurueck(self, content: object) -> None:
        ablage.zurueck(content)  # type: ignore[arg-type]

    def _ablage_text(self) -> tuple[str, int]:
        return ablage.text(), ablage.marke()

    def _ablage_setzen(self, text: str) -> None:
        ablage.text_setzen(text)


# --- Nachgebaut (Tests, Bildschirmfotos für die Doku) -----------------------------------------------------------------
class FakeSteuerung(Steuerung):
    """Tut so, als wäre es ein Mac oder PC – zeichnet alle Aufrufe auf und malt einen Schreibtisch."""

    def __init__(self, system: str = "mac"):
        self.system = system
        self.calls: list[tuple] = []
        self.running = ["Finder", "Safari", "Mail", "Numbers"] if system == "mac" else \
            ["Explorer", "Microsoft Edge", "Outlook", "Excel"]
        self.front = self.running[1]
        self.vollbild = False
        self.markiert = "Angebot 2026-118: 4.870,00 €"  # what is marked in the front window
        self.ablage: tuple[str, int] = ("Notiz von vorhin", 1)
        self.verzoegerung = 0.0  # tests: an opened program comes to the front only after this many seconds
        self._kommt: tuple[float, str] | None = None
        self.schirme = schirm.ordnen([((0.0, 0.0, 1440.0, 900.0), 2.0)])
        self.auf_zweitem: set[str] = set()  # programs whose window is on the second monitor
        if os.environ.get("AEGIS_ZUGRIFF_FAKE_SCHIRME") == "2":
            self.zweiter_schirm()

    def zweiter_schirm(self) -> None:
        """A second monitor to the left of the main one, so its coordinates are negative."""
        self.schirme = schirm.ordnen([((0.0, 0.0, 1440.0, 900.0), 2.0), ((-1920.0, -120.0, 1920.0, 1080.0), 1.0)])
        self.auf_zweitem = {"Mail", "Outlook", "Kalender"}

    def bildschirme(self) -> list[schirm.Schirm]:
        return self.schirme

    def _ecke(self, i: int) -> tuple[int, int]:
        """Corner of the i-th window."""
        x, y = self.schirme[1].rect[:2] if len(self.schirme) > 1 and i == 1 and self.front in self.auf_zweitem else (0, 0)
        return int(x) + 120 + i * 260, int(y) + 110 + i * 70

    def _nach_vorn(self, name: str) -> None:
        self._kommt = (time.monotonic() + self.verzoegerung, name)

    def vorne(self) -> dict | None:  # not recorded in ``calls``: it only asks, it changes nothing
        if self._kommt and time.monotonic() >= self._kommt[0]:
            self.front, self._kommt = self._kommt[1], None
        return {"programm": self.front, "titel": f"{self.front} – Fenster"}

    def rahmen(self) -> "schirm.Rect | None":
        return *(float(v) for v in self._ecke(1 if len(self.running) > 1 else 0)), 561.0, 381.0

    def aufnahme(self, bereich: str = "") -> "tuple[Image, schirm.Rect] | None":
        if threading.current_thread().name != "aegis-live-view":  # the live view looks all the time
            self.calls.append(("bildschirm", bereich) if bereich else ("bildschirm",))
        from PIL import Image

        rect = self.flaeche(bereich)
        everything = schirm.gesamt(self.schirme)
        image = Image.new("RGB", (round(everything[2]), round(everything[3])))
        for one in self.schirme:
            image.paste(self._malen(one), (round(one.rect[0] - everything[0]), round(one.rect[1] - everything[1])))
        left, top = round(rect[0] - everything[0]), round(rect[1] - everything[1])
        return image.crop((left, top, left + round(rect[2]), top + round(rect[3]))), rect

    def _malen(self, screen: schirm.Schirm) -> "Image":
        from PIL import Image, ImageDraw

        width, height = round(screen.rect[2]), round(screen.rect[3])
        image = Image.new("RGB", (width, height), (24, 32, 58))
        draw = ImageDraw.Draw(image)
        for y in range(height):  # Verlauf wie ein Schreibtischhintergrund
            draw.line([(0, y), (width, y)], fill=(28 + y // 30, 44 + y // 22, 92 + y // 14))
        draw.rectangle([0, 0, width, 28], fill=(236, 236, 240) if self.system == "mac" else (32, 32, 36))
        for i, name in enumerate(self.running[:3]):
            x0, y0 = (round(v - o) for v, o in zip(self._ecke(i), screen.rect))
            if not 0 <= x0 < width:
                continue  # on the other monitor
            draw.rounded_rectangle([x0, y0, x0 + 560, y0 + 380], 14, fill=(246, 247, 250), outline=(180, 186, 200))
            draw.rectangle([x0, y0, x0 + 560, y0 + 34], fill=(226, 229, 236))
            draw.text((x0 + 18, y0 + 11), name, fill=(40, 44, 56))
            for row in range(6):
                draw.rectangle([x0 + 24, y0 + 60 + row * 44, x0 + 520 - row * 40, y0 + 78 + row * 44],
                               fill=(214, 220, 232))
        bar = (60, height - 70, width - 60, height - 12) if self.system == "mac" else (0, height - 48, width, height)
        draw.rounded_rectangle(bar, 16 if self.system == "mac" else 0, fill=(250, 250, 252) if self.system == "mac"
                               else (24, 24, 30))
        return image

    def fenster(self) -> list[dict]:
        self.calls.append(("fenster",))
        return [{"programm": name, "vorne": i == 1} for i, name in enumerate(self.running)]

    def elemente(self) -> dict:
        """Passend zum gemalten Schreibtisch: Fenster des vorderen Programms mit Titel und den drei Knöpfen."""
        self.calls.append(("elemente",))
        return self._fenster_inhalt()

    def _fenster_inhalt(self) -> dict:
        i = 1 if len(self.running) > 1 else 0
        x0, y0 = self._ecke(i)
        name = self.running[i]
        items = [{"rolle": "AXStaticText", "name": name, "x": x0 + 12, "y": y0 + 6, "b": 160, "h": 22}]
        if self.system == "mac":
            items = [{"rolle": "AXButton", "name": label, "x": x0 + 10 + n * 20, "y": y0 + 10, "b": 14, "h": 14,
                      "zusatz": "an" if label == "Vollbild" and self.vollbild else ""}
                     for n, label in enumerate(("Schließen", "Im Dock ablegen", "Vollbild"))] + items
            items.append({"rolle": "AXMenuBarItem", "name": "Ablage", "x": 90, "y": 4, "b": 50, "h": 22})
        else:
            items += [{"rolle": "Button", "name": label, "x": x0 + 560 - 46 * (3 - n), "y": y0, "b": 46, "h": 34}
                      for n, label in enumerate(("Minimieren", "Maximieren", "Schließen"))]
        for row in range(3):
            items.append({"rolle": "AXRow" if self.system == "mac" else "ListItem", "name": f"Eintrag {row + 1}",
                          "x": x0 + 24, "y": y0 + 60 + row * 44, "b": 400, "h": 18})
        return {"programm": name, "titel": f"{name} – Fenster", "items": items}

    def programme(self) -> list[str]:
        self.calls.append(("programme",))
        return sorted(set(self.running) | {"Rechner", "Notizen", "Kalender", "TextEdit"})

    def oeffnen(self, programm: str, ziel: str = "") -> None:
        self.calls.append(("oeffnen", programm, ziel))
        if programm not in self.running:
            self.running.append(programm)
        self._nach_vorn(programm)

    def datei(self, ziel: str) -> None:
        self.calls.append(("datei", ziel))
        self._nach_vorn("Safari" if ziel.lower().startswith("http") else ("Vorschau" if self.system == "mac" else "Fotos"))

    def vordergrund(self, programm: str) -> None:
        self.calls.append(("vordergrund", programm))
        self._nach_vorn(programm)

    def beenden(self, programm: str) -> None:
        self.calls.append(("beenden", programm))
        if programm not in self.running:
            raise ZugriffError(f"„{programm}“ läuft gerade nicht.")
        self.running.remove(programm)

    def tippen(self, text: str) -> None:
        self.calls.append(("tippen", text))

    def tasten(self, keys: list[str]) -> None:
        self.calls.append(("tasten", tuple(keys)))
        if keys[-1] == "c" and len(keys) == 2 and self.markiert:
            self._ablage_setzen(self.markiert)

    def scrollen(self, richtung: str, menge: int, x: int | None = None, y: int | None = None) -> None:
        self.calls.append(("scrollen", richtung, menge, x, y))

    def ziehen(self, x: int, y: int, nach_x: int, nach_y: int) -> None:
        self.calls.append(("ziehen", x, y, nach_x, nach_y))

    def zeigen(self, x: int, y: int) -> None:
        self.calls.append(("zeigen", x, y))

    def _ablage_sichern(self) -> object:
        return self.ablage[0]

    def _ablage_zurueck(self, content: object) -> None:
        self.ablage = (str(content), self.ablage[1] + 1)

    def _ablage_text(self) -> tuple[str, int]:
        return self.ablage

    def _ablage_setzen(self, text: str) -> None:
        self.ablage = (text, self.ablage[1] + 1)
        self.calls.append(("ablage", text))

    def klicken(self, x: int, y: int, doppelt: bool = False, rechts: bool = False) -> None:
        self.calls.append(("klicken", x, y, doppelt, rechts))
        for item in self._fenster_inhalt()["items"]:  # „Vollbild“ switches, so a look afterwards sees a change (D7)
            if item["name"] == "Vollbild" and item["x"] <= x <= item["x"] + item["b"] and \
                    item["y"] <= y <= item["y"] + item["h"]:
                self.vollbild = not self.vollbild


_instance: Steuerung | None = None


def steuerung() -> Steuerung:
    """Die Steuerung dieses Rechners. ``AEGIS_ZUGRIFF_FAKE=mac|windows`` baut sie nach (Tests, Doku-Bilder)."""
    global _instance
    if _instance is None:
        if os.environ.get("AEGIS_ZUGRIFF_FAKE", "").strip().lower() in ("mac", "windows"):
            _instance = FakeSteuerung(system_name())
        elif system_name() == "mac":
            _instance = MacSteuerung()
        elif system_name() == "windows":
            _instance = WindowsSteuerung()
        else:
            _instance = Steuerung()
    return _instance


def vorwaermen() -> bool:
    """Start the helper of this computer in advance (live session begins) – the first step then runs without waiting."""
    ctl = steuerung()
    return ctl.vorwaermen() if isinstance(ctl, _MitHelfer) else False


def set_steuerung(instance: Steuerung | None) -> None:
    global _instance
    _instance = instance


def rechner_name() -> str:
    if os.environ.get("AEGIS_ZUGRIFF_FAKE", "").strip().lower() in ("mac", "windows"):  # Tests, Doku-Bilder
        return os.environ.get("AEGIS_ZUGRIFF_NAME") or ("MacBook-Pro" if system_name() == "mac" else "Windows-PC")
    return (platform.node() or "").split(".")[0][:60] or SYSTEM_LABEL.get(system_name(), "Rechner")
