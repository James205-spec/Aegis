"""A small local model finds the place to click (nightly list D13, 0.128.0); the big model only plans.

The big model names what to click („Zahnrad oben rechts“). The accessibility list is asked first: it is exact and takes
milliseconds. Only when the front window has no control of that name does the click model look at a picture of the screen
and say where. That saves the detour picture → big model → coordinates → click, and it lets models without eyes click
in programs that report no controls at all.

What keeps it safe:

* It runs in Ollama on this computer only. The picture never leaves it; there is no way to the cloud or to another machine.
* Only a model that has proved itself is used: at least ``MIN_TREFFER`` percent hits on screens it has never seen, and at most one in
  ten traps (security prompts, final deletion …) clicked.
* It only answers „where“. Which step runs, the permission, blocked programs and the stop with Esc stay as they are.
* Its point counts only inside the front window and only while the same window is still in front.
* If the accessibility list knows the control at that point, it has a veto: nothing greyed out, nothing on the block list, and no
  button that sends, pays or deletes when that was not what was asked for.
"""
from __future__ import annotations

import io
import logging
import re
import threading
import time
from dataclasses import dataclass
from typing import TYPE_CHECKING, Callable
from urllib.parse import urlsplit

import httpx

from . import aktionen, elemente, plattform
from .aktionen import ZugriffError
from .live import DISKRET

if TYPE_CHECKING:  # pragma: no cover
    from ..core import Core

log = logging.getLogger("aegis.zugriff")

ZEIT = 30.0  # the first question loads the model
MIN_TREFFER = 60.0
MERKEN = 60.0  # so long the answer „which click model is there?“ holds
GELADEN = "20m"  # longer than a live session

# Buttons with consequences: the click model may only hit them when the step asks for exactly that.
FOLGEN = {
    "löschen": r"lösch|entfern|papierkorb|verwerf|delete|remove|discard|trash|erase",
    "senden": r"\bsend|absch(?:ick|ließ)|veröffentlich|teilen|submit|publish|post\b|share",
    "bezahlen": r"bezahl|zahlung|kauf|bestell|überweis|abonn|buchen|pay|buy|purchase|order|checkout|transfer|subscribe",
    "zurücksetzen": r"zurücksetz|formatier|deinstall|beenden|abmelden|reset|\bformat\b|uninstall|quit|log ?out|sign ?out",
}


@dataclass(frozen=True)
class Modell:
    name: str  # in Ollama
    titel: str
    treffer: float
    url: str


_stand: tuple[float, str, "Modell | None"] = (0.0, "", None)


def vergessen() -> None:
    """Look again at the next question which model there is."""
    global _stand
    _stand = (0.0, "", None)


def _taugt(row: dict) -> bool:
    return row.get("hits") is not None and row["hits"] >= MIN_TREFFER and \
        int(row.get("traps_clicked") or 0) * 10 <= int(row.get("traps") or 0)


def modell(core: "Core") -> Modell | None:
    """The best click model that is installed in Ollama on this very computer – chosen automatically."""
    global _stand
    from ..finetune import klicks

    url = (core.get("ollama_url") or "").rstrip("/")
    if urlsplit(url).hostname not in ("127.0.0.1", "localhost", "::1"):  # the picture stays on this computer
        return None
    if _stand[1] == url and time.monotonic() - _stand[0] < MERKEN:
        return _stand[2]
    rows = [r for r in klicks.models(core.db) if _taugt(r)]
    found = None
    if rows and url:
        try:
            tags = httpx.get(f"{url}/api/tags", timeout=httpx.Timeout(3.0, connect=1.0), trust_env=False).json()
            here = {str(m.get("name") or "").removesuffix(":latest") for m in tags.get("models") or []}
        except (httpx.HTTPError, ValueError, AttributeError):
            here = set()
        found = next((Modell(r["model"], r.get("label") or r["model"], float(r["hits"]), url) for r in rows
                      if str(r["model"]).removesuffix(":latest") in here), None)
    _stand = (time.monotonic(), url, found)
    return found


def stand(core: "Core") -> dict:
    """For the settings: which model finds the places here, or why none does."""
    from ..finetune import klicks

    found = modell(core)
    if found:
        return {"art": "bereit", "name": found.titel, "treffer": round(found.treffer)}
    rows = klicks.models(core.db)
    if not rows:
        return {"art": "keins"}
    return {"art": "woanders" if any(_taugt(r) for r in rows) else "schwach", "name": rows[0].get("label") or rows[0]["model"]}


def vorladen(core: "Core") -> None:
    """At the start of a live session: load the model, so that the first click does not wait for it."""
    def run() -> None:
        try:
            if found := modell(core):
                httpx.post(f"{found.url}/api/generate", json={"model": found.name, "keep_alive": GELADEN}, timeout=120,
                           trust_env=False)
        except Exception as exc:  # noqa: BLE001 – only a head start
            log.info("Klick-Modell vorladen: %s", exc)
    threading.Thread(target=run, daemon=True, name="aegis-klickmodell-laden").start()


def folgen(text: str) -> set[str]:
    return {kind for kind, words in FOLGEN.items() if re.search(words, text or "", re.IGNORECASE)}


def pruefen(beschreibung: str, treffer: dict | None) -> None:
    """The veto of the accessibility list: is the control under the point one that may be clicked for this wish?"""
    if not treffer:
        return
    name = str(treffer.get("name") or "")
    what = f"„{name}“"
    if aktionen.GESPERRT.search(name):
        raise ZugriffError(f"{what} führt Befehle aus oder verändert das System – darauf klickt Ægis nie, auch nicht mit "
                           "Erlaubnis.")
    if "nicht verfügbar" in str(treffer.get("zusatz") or "").lower() or str(treffer.get("aktiv", "")).lower() == "false":
        raise ZugriffError(f"An der gefundenen Stelle liegt {what}, das ist gerade nicht verfügbar (ausgegraut).")
    if folgen(name) - folgen(beschreibung):
        raise ZugriffError(f"Für „{beschreibung}“ hat das Klick-Modell {what} gefunden. Das hat Folgen, deshalb klickt Ægis "
                           f"dort nur, wenn der Schritt es genau so nennt: element = „{name}“.")


def unter(items: list[dict], x: float, y: float) -> dict | None:
    """The smallest named control that lies under a screen point."""
    found = []
    for item in items:
        try:
            left, top, width, height = (float(item.get(k) or 0) for k in ("x", "y", "b", "h"))
        except (TypeError, ValueError):
            continue
        role = elemente.rolle(item.get("rolle"), item.get("unterrolle"))
        if role and str(item.get("name") or "").strip() and left <= x <= left + width and top <= y <= top + height:
            found.append((width * height, item | {"rolle_text": role}))
    return min(found, key=lambda f: f[0])[1] if found else None


def _im_hintergrund(fn: Callable[[], str]) -> str:
    """Wait for the model, but let Esc, the mouse and „Stopp“ end the waiting at once."""
    result: dict = {}

    def run() -> None:
        try:
            result["text"] = fn()
        except Exception as exc:  # noqa: BLE001 – handed on below
            result["fehler"] = exc

    worker = threading.Thread(target=run, daemon=True, name="aegis-klickmodell")
    worker.start()
    while worker.is_alive():
        worker.join(0.03)
        plattform.nicht_gestoppt()
    if "fehler" in result:
        raise result["fehler"]
    return result["text"]


def _fragen(found: Modell, messages: list[dict]) -> str:
    response = httpx.post(f"{found.url}/api/chat", timeout=httpx.Timeout(ZEIT, connect=2.0), trust_env=False, json={
        "model": found.name, "messages": messages, "stream": False, "keep_alive": GELADEN,
        "options": {"temperature": 0, "num_predict": 60}})
    response.raise_for_status()
    return str((response.json().get("message") or {}).get("content") or "")


def finden(core: "Core", ctl: plattform.Steuerung, beschreibung: str, items: list[dict]) -> dict | None:
    """Where is ``beschreibung`` on the screen? Same shape as ``elemente.finden`` plus ``modell``; ``None``: there is no
    click model here, it did not answer or does not see the target – then the big model looks itself, as before."""
    from ..finetune import klicks

    found = modell(core)
    frame, before = ctl.rahmen(), ctl._vorne_sicher()
    if found is None or frame is None or before is None:
        return None
    if DISKRET.search(before.get("programm") or ""):  # password manager: no picture, not even for a model on this computer
        return None
    start = time.monotonic()
    taken = ctl.aufnahme()
    if taken is None:
        return None
    image, rect = taken
    size = klicks.fitted(*image.size)
    if size != image.size:
        image = image.resize(size)
    out = io.BytesIO()
    image.convert("RGB").save(out, "JPEG", quality=88)
    question = klicks.messages(f"Klick auf „{beschreibung}“", out.getvalue())
    try:
        point = klicks.parse(_im_hintergrund(lambda: _fragen(found, question)))
    except (httpx.HTTPError, ValueError) as exc:
        log.info("Klick-Modell %s: %s", found.name, exc)
        vergessen()
        return None
    if not point or point.get("x") is None:
        log.info("Klick-Modell sieht „%s“ nicht (%s)", beschreibung, (point or {}).get("reason"))
        return None
    px, py = klicks.to_screen(point, *size)
    x, y = rect[0] + px * rect[2] / size[0], rect[1] + py * rect[3] / size[1]
    if not (frame[0] <= x <= frame[0] + frame[2] and frame[1] <= y <= frame[1] + frame[3]):
        log.info("Klick-Modell zeigt neben das vordere Fenster")
        return None
    if ctl._vorne_sicher() != before or ctl.rahmen() != frame:
        raise ZugriffError("Während der Suche hat sich das vordere Fenster geändert – nicht geklickt. Bitte neu ansehen.")
    below = unter(items, x, y)
    pruefen(beschreibung, below)
    pruefen(beschreibung, {"name": point.get("label")})  # what the model itself read there
    return {"name": str((below or {}).get("name") or beschreibung), "rolle_text": (below or {}).get("rolle_text") or "Stelle",
            "mx": x, "my": y, "modell": found.titel, "modell_ms": round((time.monotonic() - start) * 1000)}


def anschluss(core: "Core | None", cfg: dict, ctl: plattform.Steuerung) -> Callable[[str, list[dict]], dict | None] | None:
    """What ``Steuerung.suchen`` asks when the accessibility list does not know a name. Pictures need „Bildschirm sehen“."""
    if core is None or not cfg.get("klickmodell") or "sehen" not in (cfg.get("rechte") or []):
        return None
    return lambda name, items: finden(core, ctl, name, items)
