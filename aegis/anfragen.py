"""Laufende Anfragen von unterwegs – damit die Oberfläche unter „Läuft gerade“ zeigt, was Ægis gerade für eine
Telegram-Nachricht tut (2026-11-30).

Gehalten wird nur im Arbeitsspeicher und nur, solange die Anfrage läuft. Der Telegram-Bot läuft auf dem Pi; Mac und PC
rechnen selbst und fragen den Pi für ihren Leitstand über den Gerätezugang (``GET /api/sync/anfragen``).

Nie angezeigt wird der Wortlaut eines Sicherheitsbefehls (Admin-Passwort) – dort steht nur „Sicherheitsbefehl“.
"""
from __future__ import annotations

import contextvars
import itertools
import logging
import threading
import time
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from .core import Core

log = logging.getLogger("aegis.anfragen")

CHANNEL_LABELS = {"telegram": "Telegram"}
_CURRENT: contextvars.ContextVar[dict | None] = contextvars.ContextVar("aegis_anfrage", default=None)
_ids = itertools.count(1)
_REMOTE_TTL = 3.0  # so oft fragt ein Gerät höchstens beim Pi nach
_REMOTE_FAIL_TTL = 30.0  # Pi nicht erreichbar: eine Weile nicht erneut warten
_remote_lock = threading.Lock()


def _registry(core: "Core") -> dict[int, dict]:
    reg = getattr(core, "_anfragen", None)
    if reg is None:
        reg = {}
        core._anfragen = reg  # noqa: SLF001 – gehört zum Prozess, nicht in die Datenbank
    return reg


def summary(text: str, kind: str = "") -> str:
    """Kurzfassung für die Anzeige. Sicherheitsbefehle (mit Passwort) erscheinen nie im Wortlaut."""
    from . import ueberschreibung

    clean = " ".join((text or "").split())
    if clean and ueberschreibung.ist_kommando(clean):
        return "Sicherheitsbefehl"
    if not clean:
        return {"voice": "Sprachnachricht", "video_note": "Videonachricht"}.get(kind, "Datei" if kind else "Nachricht")
    return clean if len(clean) <= 90 else clean[:89].rstrip() + "…"


def start(core: "Core", user: dict, channel: str, text: str, waiting: bool = False) -> dict:
    entry = {"id": next(_ids), "user_id": user["id"], "email": user.get("email") or "", "channel": channel,
             "text": text, "started": time.time(), "phase": "wartet auf die vorige Nachricht" if waiting
             else "nimmt die Nachricht an", "conversation_id": "", "steps": 0, "who": "Ægis", "model": ""}
    _registry(core)[entry["id"]] = entry
    entry["_token"] = _CURRENT.set(entry)
    return entry


def end(core: "Core", entry: dict | None) -> None:
    if entry is None:
        return
    _registry(core).pop(entry["id"], None)
    token = entry.pop("_token", None)
    if token is not None:
        try:
            _CURRENT.reset(token)
        except ValueError:  # in einer anderen Aufgabe gesetzt – dann genügt es, die Anfrage auszutragen
            pass


def current() -> dict | None:
    return _CURRENT.get()


def update(**fields: Any) -> None:
    entry = _CURRENT.get()
    if entry is not None:
        entry.update(fields)


def on_event(entry: dict | None, event: dict) -> None:
    """Ereignisse des Agenten (wie im Chat) in einen lesbaren Stand übersetzen."""
    if entry is None:
        return
    kind = event.get("type")
    if kind == "start":
        entry["model"] = str(event.get("model") or "")
        entry["phase"] = "denkt nach" + (f" auf {event['remote']}" if event.get("remote") else "")
    elif kind == "step":
        if event.get("kind") == "tool":
            entry["steps"] += 1
            entry["phase"] = f"nutzt {event.get('label') or event.get('name') or 'ein Werkzeug'}"
        elif event.get("kind") == "thinking":
            entry["phase"] = "denkt nach"
    elif kind == "step_done":
        entry["phase"] = "wertet aus"
    elif kind in ("delta", "reset"):
        entry["phase"] = "schreibt die Antwort"
    elif kind in ("done", "error", "stopped"):
        entry["phase"] = "schickt die Antwort"


def _duration(seconds: float) -> str:
    seconds = max(0, int(seconds))
    if seconds < 60:
        return f"{seconds} s"
    minutes, rest = divmod(seconds, 60)
    return f"{minutes} Min. {rest} s" if minutes < 10 and rest else f"{minutes} Min."


def items_for(core: "Core", user_id: int | None = None, email: str = "") -> list[dict]:
    """Einträge für den Leitstand – nur die eigenen Anfragen (der Wortlaut ist privat)."""
    out = []
    for entry in sorted(list(_registry(core).values()), key=lambda e: e["started"]):
        if entry.get("hidden"):  # z. B. „/status“ per Telegram – zählt sich nicht selbst mit
            continue
        if user_id is not None and entry["user_id"] != user_id:
            continue
        if email and entry["email"].lower() != email.lower():
            continue
        bits = [f"{entry['who']} {entry['phase']}"]
        if entry["steps"]:
            bits.append(f"{entry['steps']} Schritt{'e' if entry['steps'] != 1 else ''}")
        if entry["model"]:
            bits.append(entry["model"])
        bits.append(f"seit {_duration(time.time() - entry['started'])}")
        label = CHANNEL_LABELS.get(entry["channel"], entry["channel"].capitalize())
        out.append({"titel": f"{label}: „{entry['text']}“", "prozent": None, "stand": " · ".join(bits),
                    "link": f"#/chat/{entry['conversation_id']}" if entry["conversation_id"] else "#/chat",
                    "art": entry["channel"], "seit": entry["started"]})
    return out


def _remote_items(core: "Core", user: dict) -> list[dict]:
    """Gekoppeltes Gerät (Mac/PC): Telegram läuft auf dem Pi – dessen laufende Anfragen holen (kurz zwischengespeichert)."""
    sync = getattr(core, "sync", None)
    if sync is None or not user.get("email"):
        return []
    try:
        if not sync.is_client():
            return []
    except Exception:  # noqa: BLE001
        return []
    cache = getattr(core, "_anfragen_remote", None) or {}
    key = user["email"].lower()
    hit = cache.get(key)
    if hit and time.monotonic() < hit[0]:
        return hit[1]
    with _remote_lock:
        hit = cache.get(key)
        if hit and time.monotonic() < hit[0]:
            return hit[1]
        from urllib.parse import quote

        try:
            data = sync.remote("GET", f"/api/sync/anfragen?email={quote(user['email'])}", timeout=2.5)
            items = [{**item, "stand": f"{item.get('stand', '')} · auf dem Pi".strip(" ·")}
                     for item in (data.get("items") or []) if isinstance(item, dict) and item.get("titel")]
            cache[key] = (time.monotonic() + _REMOTE_TTL, items)
        except Exception as exc:  # noqa: BLE001 – Pi weg oder ältere Version: der Leitstand zeigt dann nur Eigenes
            log.debug("Anfragen vom Pi: %s", exc)
            items = []
            cache[key] = (time.monotonic() + _REMOTE_FAIL_TTL, items)
        core._anfragen_remote = cache  # noqa: SLF001
    return items


def progress_items(core: "Core", user: dict) -> list[dict]:
    return items_for(core, user_id=user["id"]) + _remote_items(core, user)
