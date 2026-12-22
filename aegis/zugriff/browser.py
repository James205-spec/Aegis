"""Web pages through the DevTools protocol (nightly list D11, 0.106.0).

For web pages the way through the screen is a detour: take a picture, read the accessibility tree, move the mouse. Chrome
and Edge can be asked directly instead. The step ``browser`` starts one of them with a profile of its own and from then on
``elemente``, ``klicken``, ``tippen`` … go to that page: names and positions come from the page itself, clicks land on
the element even when it was scrolled out of view, and the next step starts as soon as the page has loaded.

``BrowserSteuerung`` speaks the same language as the Mac and the Windows control (``plattform.Steuerung``), so the rest
of the desktop access does not need to know which of them it talks to.

Safety
* Only http and https pages. Input goes to the page, never to the address bar or another program.
* The browser has its own profile (``<data>/browser``): the user's tabs, passwords and sign-ins are not in it. What the
  user signs in to there stays there.
* The contents of password fields are never read.
* The DevTools port listens on 127.0.0.1 only and gets a new random number at every start.
"""
from __future__ import annotations

import base64
import http.client
import io
import json
import logging
import os
import shutil
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import TYPE_CHECKING

from . import plattform, schirm
from .aktionen import ZugriffError

if TYPE_CHECKING:  # pragma: no cover
    from PIL.Image import Image

log = logging.getLogger("aegis.zugriff")

START_ZEIT = 20.0  # the first start creates the profile and can take a while on a slow disk
LADE_ZEIT = 10.0  # longest wait for a page – what is there by then counts
NACH_KLICK = 3.0  # … and after a click that loads something
MAX_SEITE = 6000
FEHLT = ("Auf diesem Rechner habe ich weder Chrome noch Edge gefunden. Webseiten öffnet auch der Schritt „datei“ im "
         "Standardbrowser.")

MAC_BROWSER = ("Google Chrome", "Microsoft Edge", "Chromium", "Brave Browser")
WINDOWS_BROWSER = ("chrome.exe", "msedge.exe", "brave.exe")


def programm_pfad() -> str:
    """Path of Chrome or Edge on this computer, ``""`` if there is none. ``AEGIS_ZUGRIFF_BROWSER`` names another one."""
    if own := os.environ.get("AEGIS_ZUGRIFF_BROWSER", "").strip():
        return own if Path(own).exists() else ""
    if sys.platform == "darwin":
        for name in MAC_BROWSER:
            for root in (Path("/Applications"), Path.home() / "Applications"):
                path = root / f"{name}.app" / "Contents" / "MacOS" / name
                if path.exists():
                    return str(path)
        return ""
    if sys.platform == "win32":  # pragma: no cover – registry
        import winreg

        for exe in WINDOWS_BROWSER:
            for root in (winreg.HKEY_CURRENT_USER, winreg.HKEY_LOCAL_MACHINE):
                try:
                    with winreg.OpenKey(root, rf"SOFTWARE\Microsoft\Windows\CurrentVersion\App Paths\{exe}") as key:
                        path = str(winreg.QueryValueEx(key, "")[0]).strip('"')
                except OSError:
                    continue
                if Path(path).exists():
                    return path
        return ""
    if os.environ.get("AEGIS_ZUGRIFF_FAKE"):  # rebuilt computer (tests, pictures): only a browser named above
        return ""
    return next((p for p in map(shutil.which, ("google-chrome", "chromium", "microsoft-edge")) if p), "")


class Verbindung:
    """One DevTools connection to one tab: send a command, wait for its answer, note events on the way."""

    def __init__(self, url: str):
        from websockets.sync.client import connect

        self.url = url
        opening = connect(url, proxy=None, compression=None, max_size=None, open_timeout=5, ping_interval=None)
        self.ws = opening.__enter__()  # entered by hand (newer versions of websockets want that), closed in ``zu``
        self.nummer = 0
        self.dialog: dict | None = None  # alert/confirm/prompt that is open right now
        self.laedt: set[str] = set()  # frames that are loading something
        self.gezogen: dict | None = None  # data of a drag the page has started
        self.ruf("Page.enable")

    def _ereignis(self, message: dict) -> None:
        method, params = message.get("method"), message.get("params") or {}
        if method == "Page.javascriptDialogOpening":
            self.dialog = {"art": params.get("type"), "text": str(params.get("message") or "")[:300]}
        elif method == "Page.javascriptDialogClosed":
            self.dialog = None
        elif method in ("Page.frameRequestedNavigation", "Page.frameStartedLoading"):
            self.laedt.add(str(params.get("frameId")))
        elif method in ("Page.frameStoppedLoading", "Page.frameDetached"):
            self.laedt.discard(str(params.get("frameId")))
        elif method == "Input.dragIntercepted":
            self.gezogen = params.get("data")

    def ruf(self, method: str, params: dict | None = None, timeout: float = 15.0, dialog_ok: bool = False) -> dict:
        """``dialog_ok``: the command may open a dialog (a click); the page then answers only after it was closed."""
        self.nummer += 1
        number = self.nummer
        self.ws.send(json.dumps({"id": number, "method": method, "params": params or {}}))
        end = time.monotonic() + timeout
        while True:
            try:
                message = json.loads(self.ws.recv(timeout=max(0.01, end - time.monotonic())))
            except TimeoutError:
                raise ZugriffError("Die Webseite antwortet nicht.") from None
            if message.get("id") == number:
                if "error" in message:
                    raise ZugriffError(f"Der Browser meldet: {message['error'].get('message', 'Fehler')}")
                return message.get("result") or {}
            self._ereignis(message)
            if self.dialog and dialog_ok:
                return {}

    def lesen(self, seconds: float) -> None:
        """Collect events for a moment."""
        end = time.monotonic() + seconds
        while (left := end - time.monotonic()) > 0:
            try:
                self._ereignis(json.loads(self.ws.recv(timeout=left)))
            except TimeoutError:
                return

    def zu(self) -> None:
        try:
            self.ws.close()
        except Exception:  # noqa: BLE001 – it is gone either way
            pass


# Everything a person could use on the page, with its name the way a screen reader says it. Open shadow roots and frames
# of the same site are included. ``alle`` = also what is scrolled out of view.
SAMMELN = r"""
(alle) => {
  const ROLE = {button: 'button', link: 'hyperlink', checkbox: 'checkbox', switch: 'axswitch', radio: 'radiobutton',
    tab: 'tabitem', menuitem: 'menuitem', menuitemcheckbox: 'menuitem', menuitemradio: 'menuitem', option: 'listitem',
    combobox: 'combobox', listbox: 'combobox', textbox: 'edit', searchbox: 'axsearchfield', slider: 'slider',
    spinbutton: 'spinner', treeitem: 'treeitem', gridcell: 'axcell', row: 'dataitem'};
  const INPUT = {checkbox: 'checkbox', radio: 'radiobutton', range: 'slider', number: 'spinner', search: 'axsearchfield',
    password: 'axsecuretextfield', button: 'button', submit: 'button', reset: 'button', image: 'button', file: 'button'};
  const clean = (t) => (t || '').replace(/\s+/g, ' ').trim();
  const out = []; window.__aegis = [];
  const role = (el) => {
    const r = (el.getAttribute('role') || '').split(' ')[0];
    const tag = el.tagName;
    if (tag === 'INPUT') return r === 'switch' ? 'axswitch' : el.type === 'hidden' ? '' : INPUT[el.type] || 'edit';
    if (tag === 'SELECT') return 'combobox';
    if (tag === 'TEXTAREA') return 'axtextarea';
    if (ROLE[r]) return ROLE[r];
    if (tag === 'BUTTON' || tag === 'SUMMARY') return 'button';
    if (tag === 'A' && el.hasAttribute('href')) return 'hyperlink';
    if (el.isContentEditable && !(el.parentElement && el.parentElement.isContentEditable)) return 'axtextarea';
    if (/^H[1-3]$/.test(tag)) return 'axheading';
    return '';
  };
  const name = (el) => {
    const doc = el.ownerDocument, by = el.getAttribute('aria-labelledby');
    const linked = by ? by.split(/\s+/).map((i) => { const n = doc.getElementById(i); return n ? n.innerText : ''; }).join(' ') : '';
    const label = el.labels && el.labels.length ? [...el.labels].map((l) => {
      const c = l.cloneNode(true); c.querySelectorAll('select,textarea,input').forEach((n) => n.remove()); return c.textContent; }).join(' ') : '';
    const button = el.tagName === 'INPUT' && ['button', 'submit', 'reset'].includes(el.type) ? el.value || (el.type === 'submit' ? 'Senden' : '') : '';
    const img = el.querySelector && el.querySelector('img[alt],svg[aria-label]');
    const field = ['INPUT', 'SELECT', 'TEXTAREA'].includes(el.tagName) || el.isContentEditable;
    return clean(linked) || clean(el.getAttribute('aria-label')) || clean(label) || clean(button) ||
      (field ? '' : clean(el.innerText)) || clean(el.getAttribute('placeholder')) || clean(el.title) || clean(el.alt) ||
      (img ? clean(img.getAttribute('alt') || img.getAttribute('aria-label')) : '') || clean(el.name) ||
      (field ? 'Feld' : '');
  };
  const state = (el, r) => {
    if (el.disabled || el.getAttribute('aria-disabled') === 'true') return 'nicht verfügbar';
    if (['checkbox', 'radiobutton', 'axswitch'].includes(r)) {
      const on = el.checked !== undefined ? el.checked : el.getAttribute('aria-checked') === 'true'; return on ? 'an' : 'aus'; }
    if (r === 'axsecuretextfield') return el.value ? 'ausgefüllt' : '';
    if (el.tagName === 'SELECT') return el.selectedOptions.length ? clean(el.selectedOptions[0].text) : '';
    if (el.tagName === 'INPUT' && r === 'button') return '';
    if (typeof el.value === 'string' && ['INPUT', 'TEXTAREA'].includes(el.tagName)) return clean(el.value) ? '„' + clean(el.value).slice(0, 50) + '“' : '';
    if (el.getAttribute('aria-expanded') === 'true') return 'aufgeklappt';
    if (el.getAttribute('aria-selected') === 'true') return 'gewählt';
    return '';
  };
  const walk = (root, dx, dy, w, h) => {
    const tree = root.createTreeWalker ? root.createTreeWalker(root, 1) : root.ownerDocument.createTreeWalker(root, 1);
    for (let el = tree.nextNode(); el; el = tree.nextNode()) {
      if (el.shadowRoot) walk(el.shadowRoot, dx, dy, w, h);
      if (el.tagName === 'IFRAME') {
        let d = null; try { d = el.contentDocument; } catch (e) {}
        if (d && d.body) { const f = el.getBoundingClientRect(); walk(d, dx + f.left, dy + f.top, w, h); }
        continue;
      }
      const r = role(el);
      if (!r) continue;
      let box = el.getBoundingClientRect();
      if ((box.width < 2 || box.height < 2 || getComputedStyle(el).opacity === '0') && el.labels && el.labels.length) box = el.labels[0].getBoundingClientRect();
      if (box.width < 2 || box.height < 2) continue;
      if (el.checkVisibility && !el.checkVisibility({visibilityProperty: true}) && !(el.labels && el.labels.length)) continue;
      const x = box.left + dx, y = box.top + dy;
      const visible = x + box.width / 2 >= 0 && y + box.height / 2 >= 0 && x + box.width / 2 <= w && y + box.height / 2 <= h;
      if (!alle && !visible) continue;
      const n = name(el);
      if (!n) continue;
      window.__aegis.push(el);
      out.push({rolle: r, name: n.slice(0, 120), x, y, b: box.width, h: box.height, zusatz: state(el, r),
        index: window.__aegis.length - 1, sichtbar: visible});
      if (out.length >= 600) return;
    }
  };
  walk(document, 0, 0, innerWidth, innerHeight);
  return {titel: document.title, url: location.href, items: out, oben: Math.round(scrollY), hoehe: innerHeight,
          gesamt: Math.round(document.documentElement.scrollHeight)};
}
"""

# Scroll element number i into view and say where it is now (also inside frames)
HOLEN = r"""
(i) => { const el = (window.__aegis || [])[i]; if (!el || !el.isConnected) return null;
  el.scrollIntoView({block: 'center', inline: 'center', behavior: 'instant'});
  let box = el.getBoundingClientRect();
  if ((box.width < 2 || box.height < 2 || getComputedStyle(el).opacity === '0') && el.labels && el.labels.length) box = el.labels[0].getBoundingClientRect();
  let x = box.left, y = box.top, w = el.ownerDocument.defaultView;
  while (w !== window && w.frameElement) { const f = w.frameElement.getBoundingClientRect(); x += f.left; y += f.top; w = w.parent; }
  return {x, y, b: box.width, h: box.height}; }
"""

WAEHLEN = r"""
(i, want) => { const el = (window.__aegis || [])[i]; if (!el || el.tagName !== 'SELECT') return null;
  const norm = (t) => (t || '').replace(/\s+/g, ' ').trim().toLowerCase(), all = [...el.options], w = norm(want);
  const hit = all.find((o) => norm(o.text) === w) || all.find((o) => norm(o.text).startsWith(w)) || all.find((o) => norm(o.text).includes(w));
  if (!hit || hit.disabled) return {fehlt: all.slice(0, 20).map((o) => o.text.trim())};
  el.focus(); Object.getOwnPropertyDescriptor(HTMLSelectElement.prototype, 'value').set.call(el, hit.value);
  hit.selected = true;
  el.dispatchEvent(new Event('input', {bubbles: true})); el.dispatchEvent(new Event('change', {bubbles: true}));
  return {gewaehlt: hit.text.trim()}; }
"""

# The marked text – from a field or from the page; never from a password field
MARKIERT = r"""
() => { let d = document, a = d.activeElement;
  while (a && a.tagName === 'IFRAME') { try { d = a.contentDocument; a = d.activeElement; } catch (e) { return ''; } if (!d) return ''; }
  if (a && a.type === 'password') return '';
  if (a && typeof a.value === 'string' && a.selectionStart !== null && a.selectionStart !== undefined && a.selectionEnd > a.selectionStart) return a.value.slice(a.selectionStart, a.selectionEnd);
  return String(d.getSelection() || ''); }
"""

SEITE = r"""
() => ({titel: document.title, url: location.href, text: (document.body ? document.body.innerText : '').replace(/[ \t]+/g, ' ').replace(/\n\s*\n+/g, '\n').trim()})
"""

# name: (key, code, Windows key code, text)
TASTEN = {"enter": ("Enter", "Enter", 13, "\r"), "tab": ("Tab", "Tab", 9, ""), "esc": ("Escape", "Escape", 27, ""),
          "space": (" ", "Space", 32, " "), "backspace": ("Backspace", "Backspace", 8, ""),
          "delete": ("Delete", "Delete", 46, ""), "up": ("ArrowUp", "ArrowUp", 38, ""),
          "down": ("ArrowDown", "ArrowDown", 40, ""), "left": ("ArrowLeft", "ArrowLeft", 37, ""),
          "right": ("ArrowRight", "ArrowRight", 39, ""), "home": ("Home", "Home", 36, ""), "end": ("End", "End", 35, ""),
          "pageup": ("PageUp", "PageUp", 33, ""), "pagedown": ("PageDown", "PageDown", 34, "")}
UMSCHALTER = {"alt": 1, "ctrl": 2, "cmd": 4, "win": 4, "shift": 8}
BEFEHLE = {"a": "selectAll", "c": "copy", "v": "paste", "x": "cut", "z": "undo"}  # macOS: the page does not know them


class BrowserSteuerung(plattform.Steuerung):
    """The page in the browser Ægis started. Points are CSS pixels of the visible part of the page."""

    def __init__(self, ordner: Path, system: str = ""):
        self.ordner = Path(ordner)
        self.system = system or plattform.system_name()
        self.aktiv = False  # steps go to the page until a step turns to another program
        self.benutzt = 0.0
        self.name = "Browser"
        self._verbindung: Verbindung | None = None
        self._port = 0
        self._maus: tuple[float, float] = (0.0, 0.0)
        self._lock = threading.RLock()

    # --- Start and connection -----------------------------------------------------------------------------------------
    def _http(self, path: str, method: str = "GET") -> object:
        link = http.client.HTTPConnection("127.0.0.1", self._port, timeout=5)  # never through a proxy
        try:
            link.request(method, path)
            reply = link.getresponse()
            data = reply.read()
            if reply.status != 200:
                raise OSError(f"DevTools {path}: {reply.status}")
            return json.loads(data)
        finally:
            link.close()

    def laeuft(self) -> bool:
        """Is the browser with this profile running (also one from before a restart of Ægis)?"""
        try:
            self._port = int((self.ordner / "DevToolsActivePort").read_text("utf-8").split()[0])
            self.name = str(self._http("/json/version").get("Browser") or "Browser").split("/")[0].replace("Headless", "")
            return True
        except (OSError, ValueError, IndexError, http.client.HTTPException):
            return False

    def _starten(self) -> None:
        exe = programm_pfad()
        if not exe:
            raise ZugriffError(FEHLT)
        self.ordner.mkdir(parents=True, exist_ok=True)
        (self.ordner / "DevToolsActivePort").unlink(missing_ok=True)
        cmd = [exe, "--remote-debugging-port=0", f"--user-data-dir={self.ordner}", "--no-first-run",
               "--no-default-browser-check", "--disable-session-crashed-bubble", "--hide-crash-restore-bubble"]
        if os.environ.get("AEGIS_ZUGRIFF_FAKE"):  # rebuilt computer: no screen, container without a sandbox
            cmd += ["--headless=new", "--no-sandbox", "--window-size=1280,860"]
        flags = {"creationflags": 0x00000008 | 0x00000200} if sys.platform == "win32" else {"start_new_session": True}
        self.prozess = subprocess.Popen([*cmd, "about:blank"], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                        stderr=subprocess.DEVNULL, **flags)
        end = time.monotonic() + START_ZEIT
        while not self.laeuft():
            if time.monotonic() > end:
                raise ZugriffError("Der Browser ist nicht gestartet. Läuft er schon ohne Ægis mit demselben Profil, bitte "
                                   "dieses Fenster schließen.")
            plattform.nicht_gestoppt()
            time.sleep(0.05)

    def _tabs(self) -> list[dict]:
        try:
            found = self._http("/json/list")
        except (OSError, ValueError, http.client.HTTPException):  # closed, or closing right now
            return []
        return [t for t in found if t.get("type") == "page" and
                not str(t.get("url")).startswith(("devtools:", "chrome-extension:"))]

    def _link(self) -> Verbindung:
        """The connection to the tab that is in front – a click may have opened a new one."""
        tabs = self._tabs()
        if not tabs:
            self.aktiv = False
            self._trennen()
            raise ZugriffError("Der Browser von Ægis ist zu. Mit dem Schritt „browser“ eine Webseite öffnen.")
        url = tabs[0]["webSocketDebuggerUrl"]
        if self._verbindung is None or self._verbindung.url != url:
            self._trennen()
            self._verbindung = Verbindung(url)
        return self._verbindung

    def _trennen(self) -> None:
        if self._verbindung is not None:
            self._verbindung.zu()
            self._verbindung = None

    def _ruf(self, method: str, params: dict | None = None, **options) -> dict:
        from websockets.exceptions import WebSocketException

        with self._lock:
            for attempt in (1, 2):
                try:
                    return self._link().ruf(method, params, **options)
                except (WebSocketException, OSError):  # tab closed or replaced in between
                    self._trennen()
                    if attempt == 2:
                        raise ZugriffError("Die Verbindung zum Browser ist abgerissen.") from None
        raise AssertionError  # pragma: no cover

    def _js(self, function: str, *args: object, timeout: float = 15.0) -> object:
        if self._link().dialog:
            raise ZugriffError(self._dialog_text())
        expression = f"({function})({', '.join(json.dumps(a, ensure_ascii=False) for a in args)})"
        result = self._ruf("Runtime.evaluate", {"expression": expression, "returnByValue": True}, timeout=timeout)
        if "exceptionDetails" in result:
            raise ZugriffError("Die Webseite ließ sich nicht lesen.")
        return (result.get("result") or {}).get("value")

    def _warten(self, seconds: float, quiet: float = 0.0) -> None:
        """Until the page is loaded. ``quiet`` gives a click the time to start loading something."""
        if quiet:
            self._link().lesen(quiet)
        end, slow = time.monotonic() + seconds, seconds >= LADE_ZEIT
        while time.monotonic() < end:
            plattform.nicht_gestoppt()
            link = self._link()
            if link.dialog:
                return
            if link.laedt:  # a click asked for another page: until it answers, the old one still looks „complete“
                if not slow:
                    slow, end = True, end + LADE_ZEIT - NACH_KLICK
                link.lesen(0.03)
                continue
            try:
                if self._js("() => document.readyState", timeout=2.0) == "complete" and not self._link().laedt:
                    return
            except ZugriffError:  # between two pages there is nothing to ask
                pass
            time.sleep(0.03)

    # --- Steps --------------------------------------------------------------------------------------------------------
    def oeffne_seite(self, url: str) -> dict:
        """The step ``browser``: start the browser if needed, go to the page, wait until it is there. Without ``url``:
        go on with the page that is open."""
        with self._lock:
            running = self.laeuft()
            if not url:
                if not running or not self._tabs():
                    raise ZugriffError("Es ist noch keine Webseite offen – „ziel“ mit der Adresse angeben.")
            else:
                if not running:
                    self._trennen()
                    self._starten()
                if not self._tabs():
                    self._http("/json/new", "PUT")
                answer = self._ruf("Page.navigate", {"url": url}, timeout=LADE_ZEIT + 5)
                if answer.get("errorText"):
                    self._warten(NACH_KLICK, 0.05)  # let the browser finish its error page, or the next step meets it half built
                    raise ZugriffError(f"Die Seite ließ sich nicht öffnen ({answer['errorText']}).")
            self.aktiv = True
            self._ruf("Page.bringToFront")
            self._warten(LADE_ZEIT)
            page = self._js("() => ({titel: document.title, url: location.href})") if not self._link().dialog else {}
        if str((page or {}).get("url") or "").startswith("chrome-error:"):
            raise ZugriffError("Die Seite ließ sich nicht öffnen – Adresse und Internetverbindung prüfen.")
        return page or {}

    def ganz(self) -> schirm.Abbild:
        """How the points of a picture of the whole visible page map to the page."""
        width, height = self._js("() => [innerWidth, innerHeight]")
        return schirm.Abbild(max(1.0, max(width, height) / schirm.KANTE))

    def seite(self) -> dict:
        """Title, address and the visible text of the page."""
        return self._js(SEITE) or {}

    def _dialog_text(self) -> str:
        dialog = self._link().dialog or {}
        return f"Die Webseite zeigt eine Meldung: „{dialog.get('text')}“. Erst mit „klicken“ auf „OK“" + \
            ("" if dialog.get("art") == "alert" else " oder „Abbrechen“") + " antworten."

    def _roh(self, alle: bool) -> dict:
        self._link().lesen(0.01)
        if dialog := self._link().dialog:
            names = ["OK"] if dialog["art"] == "alert" else ["OK", "Abbrechen"]
            items = [{"rolle": "text", "name": dialog["text"] or "Meldung", "x": 400, "y": 200, "b": 400, "h": 20}] + [
                {"rolle": "button", "name": n, "x": 400 + 100 * i, "y": 240, "b": 90, "h": 30, "dialog": n == "OK"}
                for i, n in enumerate(names)]
            return {"titel": "Meldung der Webseite", "url": "", "items": items, "oben": 0, "hoehe": 0, "gesamt": 0}
        return self._js(SAMMELN, alle) or {"titel": "", "url": "", "items": []}

    def elemente(self) -> dict:
        raw = self._roh(False)
        title = raw["titel"] or raw["url"]
        if raw.get("gesamt", 0) > raw.get("hoehe", 0) + 40:
            title += f" (sichtbar: {raw['oben']}–{raw['oben'] + raw['hoehe']} von {raw['gesamt']} Punkten Höhe)"
        return {"programm": self.name, "titel": title, "items": raw["items"]}

    def vorne(self) -> dict | None:
        tabs = self._tabs()
        return {"programm": self.name, "titel": str(tabs[0].get("title") or "")} if tabs else None

    def suchen(self, name: str, rolle: str = "", nummer: int = 0) -> dict:
        """By name on the whole page, not only in the visible part; the hit is scrolled into view."""
        from . import elemente as _elemente

        hit = None
        for alle in (False, True):
            raw = self._roh(alle)
            try:
                hit = _elemente.finden(raw["items"], name, rolle, nummer)
                break
            except ValueError as exc:
                if alle or "kein Element" not in str(exc):
                    raise ZugriffError(str(exc).replace("Im vorderen Fenster", "Auf der Webseite")) from None
        if "index" in hit and (box := self._js(HOLEN, hit["index"])):
            hit |= {"mx": box["x"] + box["b"] / 2, "my": box["y"] + box["h"] / 2}
        return hit | {"programm": self.name}

    def klicken_element(self, name: str, rolle: str = "", nummer: int = 0, doppelt: bool = False,
                        rechts: bool = False) -> dict:
        hit = self.suchen(name, rolle, nummer)
        if "dialog" in hit:
            self._ruf("Page.handleJavaScriptDialog", {"accept": bool(hit["dialog"])})
            self._link().dialog = None
            self._warten(NACH_KLICK, 0.05)
        else:
            self.klicken(hit["mx"], hit["my"], doppelt, rechts)
        return {key: hit[key] for key in ("name", "rolle_text", "mx", "my", "programm")}

    def _maus_ereignis(self, kind: str, x: float, y: float, **more) -> None:
        plattform.nicht_gestoppt()
        self._maus = (x, y)
        self._ruf("Input.dispatchMouseEvent", {"type": kind, "x": x, "y": y, **more}, dialog_ok=True)

    def klicken(self, x: float, y: float, doppelt: bool = False, rechts: bool = False) -> None:
        button = {"button": "right" if rechts else "left"}
        self._maus_ereignis("mouseMoved", x, y)
        for count in (1, 2) if doppelt else (1,):
            self._maus_ereignis("mousePressed", x, y, clickCount=count, **button)
            if not self._link().dialog:
                self._maus_ereignis("mouseReleased", x, y, clickCount=count, **button)
        self._warten(NACH_KLICK, 0.05)

    def zeigen(self, x: float, y: float) -> None:
        self._maus_ereignis("mouseMoved", x, y)

    def scrollen(self, richtung: str, menge: int, x: float | None = None, y: float | None = None) -> None:
        if x is None:
            x, y = self._js("() => [innerWidth / 2, innerHeight / 2]")
        way = {"runter": (0, 100), "hoch": (0, -100), "rechts": (100, 0), "links": (-100, 0)}[richtung]
        self._maus_ereignis("mouseWheel", x, y, deltaX=way[0] * menge, deltaY=way[1] * menge)
        self._link().lesen(0.15)  # the page scrolls smoothly

    def ziehen(self, x: float, y: float, nach_x: float, nach_y: float) -> None:
        link = self._link()
        link.gezogen = None
        self._ruf("Input.setInterceptDrags", {"enabled": True})
        try:
            self._maus_ereignis("mouseMoved", x, y)
            self._maus_ereignis("mousePressed", x, y, button="left", clickCount=1)
            for n in range(1, 9):
                self._maus_ereignis("mouseMoved", x + (nach_x - x) * n / 8, y + (nach_y - y) * n / 8, button="left",
                                    buttons=1)
                time.sleep(0.01)
            link.lesen(0.05)
            if link.gezogen:  # the page uses drag and drop of the browser: deliver the data itself
                for kind in ("dragEnter", "dragOver", "drop"):
                    self._ruf("Input.dispatchDragEvent", {"type": kind, "x": nach_x, "y": nach_y, "data": link.gezogen})
            self._maus_ereignis("mouseReleased", nach_x, nach_y, button="left", clickCount=1)
        finally:
            self._ruf("Input.setInterceptDrags", {"enabled": False})
        self._warten(NACH_KLICK, 0.05)

    def tippen(self, text: str) -> None:
        for n, line in enumerate(text.split("\n")):
            if n:
                self.tasten(["enter"])
            if line:
                plattform.nicht_gestoppt()
                self._ruf("Input.insertText", {"text": line})

    def einfuegen(self, text: str) -> None:
        plattform.nicht_gestoppt()
        self._ruf("Input.insertText", {"text": text})  # line breaks included, the clipboard is not needed

    def kopieren(self) -> str:
        text = str(self._js(MARKIERT) or "")
        if not text:
            raise ZugriffError("Auf der Webseite ist nichts markiert. Den ganzen Text liefert der Schritt „seite“.")
        return text

    def auswaehlen(self, name: str, option: str, rolle: str = "", nummer: int = 0) -> str:
        hit = self.suchen(name, rolle, nummer)
        chosen = self._js(WAEHLEN, hit["index"], option) if "index" in hit else None
        if chosen is None:  # a menu the page has built itself: open it and click the entry
            self.klicken(hit["mx"], hit["my"])
            return self.klicken_element(option)["name"]
        if "fehlt" in chosen:
            raise ZugriffError(f"„{hit['name']}“ hat keinen Eintrag „{option}“. Es gibt: {', '.join(chosen['fehlt'])}.")
        self._warten(NACH_KLICK, 0.05)
        return chosen["gewaehlt"]

    def _verlauf(self, step: int) -> None:
        past = self._ruf("Page.getNavigationHistory")
        target = past["currentIndex"] + step
        if not 0 <= target < len(past["entries"]):
            raise ZugriffError("Weiter zurück geht es nicht." if step < 0 else "Weiter vor geht es nicht.")
        self._ruf("Page.navigateToHistoryEntry", {"entryId": past["entries"][target]["id"]})

    def tasten(self, keys: list[str]) -> None:
        plattform.nicht_gestoppt()
        mods, rest = [k for k in keys if k in UMSCHALTER], [k for k in keys if k not in UMSCHALTER]
        main = rest[0] if rest else ""
        if main in ("left", "right") and mods == ["alt"]:  # these belong to the browser, not to the page
            self._verlauf(-1 if main == "left" else 1)
        elif main == "r" and mods in (["ctrl"], ["cmd"]) or main == "f5":
            self._ruf("Page.reload")
        elif main:
            self._taste(main, mods)
        else:
            raise ZugriffError("Auf einer Webseite braucht es zu Strg, Alt oder Cmd noch eine Taste.")
        self._warten(NACH_KLICK, 0.05)

    def _taste(self, main: str, mods: list[str]) -> None:
        bits = sum(UMSCHALTER[m] for m in mods)
        if main in TASTEN:
            key, code, number, text = TASTEN[main]
        elif len(main) == 1:
            key = main.upper() if "shift" in mods else main
            code, number, text = (f"Key{main.upper()}" if main.isalpha() else f"Digit{main}"), ord(main.upper()), key
        else:
            key, code, number, text = main.upper(), main.upper(), 111 + int(main[1:]), ""
        command = main in BEFEHLE and mods in (["ctrl"], ["cmd"])
        if bits & ~8:  # with Ctrl, Alt or Cmd no letter arrives
            text = ""
        base = {"modifiers": bits, "key": key, "code": code, "windowsVirtualKeyCode": number}
        self._ruf("Input.dispatchKeyEvent", {"type": "keyDown" if text else "rawKeyDown", **base, "text": text,
                                             **({"commands": [BEFEHLE[main]]} if command else {})}, dialog_ok=True)
        if not self._link().dialog:
            self._ruf("Input.dispatchKeyEvent", {"type": "keyUp", **base}, dialog_ok=True)

    def rahmen(self) -> "schirm.Rect | None":
        width, height = self._js("() => [innerWidth, innerHeight]")
        return 0.0, 0.0, float(width), float(height)

    def aufnahme(self, bereich: str = "") -> "tuple[Image, schirm.Rect] | None":
        from PIL import Image as pil

        if self._link().dialog:
            raise ZugriffError(self._dialog_text())
        width, height = self._js("() => [innerWidth, innerHeight]")
        shot = self._ruf("Page.captureScreenshot", {"format": "jpeg", "quality": 85, "optimizeForSpeed": True})
        image = pil.open(io.BytesIO(base64.b64decode(shot["data"])))
        return image, (0.0, 0.0, float(width), float(height))

    def warte_bereit(self, programm: str, vorher: dict | None, timeout: float) -> dict:
        start = time.monotonic()
        self._warten(timeout)
        return {"bereit": True, "ms": round((time.monotonic() - start) * 1000)}

    def schliessen(self) -> None:
        """Close the browser Ægis started (the step ``beenden`` with „Browser“, tests)."""
        self.aktiv = False
        if self.laeuft():
            try:
                self._ruf("Browser.close")
            except ZugriffError:
                pass
            end = time.monotonic() + 3
            while self.laeuft() and time.monotonic() < end:
                time.sleep(0.05)
        self._trennen()


class Mitleser(BrowserSteuerung):
    """A second pair of eyes on the same page (live view, nightly list D14): its own DevTools connection, so a look never
    gets between a step and its answer."""

    def __init__(self, original: BrowserSteuerung):
        self.original = original
        super().__init__(original.ordner, original.system)

    @property
    def aktiv(self) -> bool:
        return self.original.aktiv

    @aktiv.setter
    def aktiv(self, _value: bool) -> None:  # only the steps decide where they go
        pass


_instance: BrowserSteuerung | None = None


def fuer(data_dir: str | Path) -> BrowserSteuerung:
    global _instance
    folder = Path(data_dir) / "browser"
    if _instance is None or _instance.ordner != folder:
        _instance = BrowserSteuerung(folder)
    return _instance
