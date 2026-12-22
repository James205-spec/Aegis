"""Automatische Updates des Servers (Raspberry Pi): Stand anzeigen, sofort prüfen lassen, pausieren.

Das Update selbst macht `deploy/selbst_update.py` als root (systemd: aegis-update.timer alle 15 Minuten,
aegis-update.path auf Wunsch). Ægis selbst bekommt dafür keine Rechte: Es liest nur den Status, den das Update in
``$DATA/selbst-update/status.json`` schreibt, und legt dort höchstens eine Datei an („bitte jetzt prüfen“,
„pausiert“). Was installiert wird, bestimmt allein der Zweig im Repo.

Eine mit dem Pi gekoppelte Mac-App zeigt den Stand des Pi und kann dort eine Prüfung anfordern (über den Abgleich).
"""
from __future__ import annotations

import json
import logging
import os
import time
from pathlib import Path
from typing import TYPE_CHECKING, Any

from . import __version__

if TYPE_CHECKING:
    from .core import Core

log = logging.getLogger(__name__)

FOLDER = "selbst-update"
STATUS_FILE = "status.json"
REQUEST_FILE = "anfordern"
PAUSE_FILE = "pausiert"
ANNOUNCED_FILE = "gemeldet"
LONG_REQUEST = 3.0  # Anfragen, die länger laufen (Uploads, Antworten), halten ein Update kurz auf

# Was der Mac vom Pi sieht (ohne Protokollzeilen)
_SUMMARY_KEYS = ("eingerichtet", "aktiv", "pausiert", "angefordert", "zustand", "meldung", "geprueft_am", "zweig",
                 "quelle", "installiert", "verfuegbar", "letztes_update", "wartet_seit", "naechste_pruefung", "intervall_min",
                 "verlauf", "version_laufend")


class SelfUpdateError(Exception):
    def __init__(self, message: str, status: int = 400):
        super().__init__(message)
        self.status = status


def folder(core: "Core") -> Path:
    return core.config.data_dir / FOLDER


def available(core: "Core") -> bool:
    """Eingerichtet? Den Ordner legt deploy/install.sh an – in der Mac-App und ohne Git-Klon gibt es ihn nicht."""
    return not core.config.desktop_token and folder(core).is_dir()


def _read_status(core: "Core") -> dict[str, Any]:
    try:
        data = json.loads((folder(core) / STATUS_FILE).read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def status(core: "Core") -> dict[str, Any]:
    """Stand auf diesem Gerät."""
    if not available(core):
        return {"eingerichtet": False, "version_laufend": __version__,
                "meldung": "Automatische Updates gibt es auf dem Server (Raspberry Pi), wenn Ægis mit deploy/install.sh "
                           "aus einem Git-Klon installiert wurde."}
    base = folder(core)
    data = _read_status(core)
    if not data:
        data = {"zustand": "neu", "meldung": "Die erste Prüfung läuft in den nächsten Minuten."}
    data.update({
        "eingerichtet": True,
        "pausiert": (base / PAUSE_FILE).exists(),
        "angefordert": (base / REQUEST_FILE).exists(),
        "version_laufend": __version__,
    })
    return data


def summary(core: "Core") -> dict[str, Any]:
    data = status(core)
    return {k: data[k] for k in _SUMMARY_KEYS if k in data}


def request_check(core: "Core") -> dict[str, Any]:
    if not available(core):
        raise SelfUpdateError("Automatische Updates sind auf diesem Gerät nicht eingerichtet.", 409)
    path = folder(core) / REQUEST_FILE
    path.write_text(str(time.time()), encoding="utf-8")
    return status(core)


def set_paused(core: "Core", paused: bool) -> dict[str, Any]:
    if not available(core):
        raise SelfUpdateError("Automatische Updates sind auf diesem Gerät nicht eingerichtet.", 409)
    path = folder(core) / PAUSE_FILE
    if paused:
        path.write_text(str(time.time()), encoding="utf-8")
    else:
        path.unlink(missing_ok=True)
    return status(core)


# --- Mac-App: Stand des Pi über den Abgleich -----------------------------------------------------------------------
def _remote(core: "Core", method: str, path: str, payload: dict | None = None) -> dict[str, Any]:
    from .sync import SyncError

    try:
        return core.sync.remote(method, f"/api/sync/server-update{path}", payload)
    except SyncError as exc:
        raise SelfUpdateError(str(exc), 502 if exc.status >= 500 else exc.status) from exc


def overview(core: "Core") -> dict[str, Any]:
    """Für Oberfläche und Chat: auf dem Pi der eigene Stand, in einer gekoppelten Mac-App der des Pi."""
    if core.sync.is_client():
        client = core.sync.client() or {}
        where = client.get("server_name") or "dem Pi"
        try:
            return {"ort": "server", "server": where, **_remote(core, "GET", "")}
        except SelfUpdateError as exc:
            return {"ort": "server", "server": where, "eingerichtet": False, "erreichbar": False, "meldung": str(exc)}
    return {"ort": "hier", **status(core)}


def check_now(core: "Core") -> dict[str, Any]:
    if core.sync.is_client():
        return {"ort": "server", **_remote(core, "POST", "/pruefen")}
    return {"ort": "hier", **request_check(core)}


def pause(core: "Core", paused: bool) -> dict[str, Any]:
    if core.sync.is_client():
        return {"ort": "server", **_remote(core, "POST", "/pause", {"pausiert": paused})}
    return {"ort": "hier", **set_paused(core, paused)}


# --- Beschäftigt? (fragt das Update vor dem Neustart) ---------------------------------------------------------------
def busy_reasons(app_state: Any) -> list[str]:
    """Warum ein Neustart gerade ungünstig wäre. Das Update wartet dann (höchstens einige Stunden)."""
    reasons: list[str] = []
    core = app_state.core
    if getattr(app_state, "busy_conversations", None):
        reasons.append("eine Antwort wird geschrieben")
    if getattr(app_state, "running_schedules", None):
        reasons.append("ein geplanter Auftrag läuft")
    started = getattr(app_state, "requests_in_flight", {}) or {}
    cutoff = time.monotonic() - LONG_REQUEST
    if any(begin < cutoff for begin in list(started.values())):
        reasons.append("eine Übertragung läuft")
    try:
        if core.db.val("SELECT count(*) FROM osint_cases WHERE status = 'laeuft' AND created_at > ?",
                       (time.time() - 1800,)):
            reasons.append("eine OSINT-Recherche läuft")
        if core.db.val("SELECT count(*) FROM ft_jobs WHERE status = 'laeuft' AND device = ?",
                       (core.finetune.node(),)):
            reasons.append("ein Training läuft auf diesem Gerät")
    except Exception:  # noqa: BLE001 – Tabellen fehlen in Tests oder sehr alten Datenbanken
        log.debug("Beschäftigt-Prüfung", exc_info=True)
    backup = getattr(core, "_backups", None)
    if backup is not None and backup.running:
        reasons.append("eine Sicherung läuft")
    pusher = getattr(app_state, "umzug_pusher", None)
    if pusher is not None and (pusher.status() or {}).get("state") == "laeuft":
        reasons.append("ein Umzug läuft")
    return reasons


def background_work(app_state: Any) -> list[str]:
    """Was gerade im Hintergrund arbeitet. Die Windows-App bleibt dafür nach dem Schließen des Fensters an, bis alles
    fertig ist (die Mac-App bleibt ohnehin im Dock). Anders als ``busy_reasons`` zählen hier auch lange Aufträge, die
    ein Update nicht aufhalten sollen, weil sie nach einem Neustart weitermachen (KI-Mitarbeiter, Tiefenrecherche)."""
    reasons = busy_reasons(app_state)
    core = app_state.core
    try:
        if not core.sync.is_client() and core.db.val("SELECT count(*) FROM team_tasks WHERE status = 'laeuft'"):
            reasons.append("ein KI-Mitarbeiter arbeitet an einem Auftrag")
        if core.db.val("SELECT count(*) FROM local_research WHERE status = 'laeuft'"):
            reasons.append("eine Tiefenrecherche läuft")
    except Exception:  # noqa: BLE001 – Tabellen fehlen in sehr alten Datenbanken
        log.debug("Hintergrund-Prüfung", exc_info=True)
    return reasons


# --- Nach dem Neustart: Administratoren Bescheid geben ----------------------------------------------------------------
STILL_AFTER = 3 * 3600      # meldet sich das Selbst-Update so lange nicht (Takt 15 Minuten), läuft es nicht mehr
ERROR_AFTER = 6 * 3600      # ein Fehler, der so lange bleibt, heilt nicht von selbst – Bescheid geben


def _announced(core: "Core") -> list[str]:
    try:
        text = (folder(core) / ANNOUNCED_FILE).read_text(encoding="utf-8")
    except OSError:
        return []
    return [line.strip() for line in text.splitlines() if line.strip()]


def watchdog_event(data: dict[str, Any], now: float | None = None) -> tuple[str, str, bool] | None:
    """Wache über das Selbst-Update des Pi: Was Administratoren erfahren müssen – (Schlüssel, Text, dringend).

    Neben „aktualisiert“ und „zurückgerollt“ auch, wenn das Selbst-Update still steht (Timer aus, Dienst kaputt,
    von Hand ohne Git neu installiert) oder ein Fehler stundenlang nicht von selbst verschwindet – bis 0.64 fiel so
    etwas niemandem auf, und der Pi blieb unbemerkt auf einem alten Stand."""
    now = time.time() if now is None else now
    state = data.get("zustand")
    if state == "aktualisiert":
        event = data.get("letztes_update") or {}
        return (f"aktualisiert:{event.get('am')}",
                f"Ægis wurde automatisch auf Version {event.get('auf') or __version__} aktualisiert.", False)
    if state == "zurueckgerollt" and data.get("fehlgeschlagen"):
        event = data["fehlgeschlagen"]
        return (f"zurueckgerollt:{event.get('am')}",
                f"Das automatische Update auf Version {event.get('version') or event.get('commit')} ist gescheitert "
                f"({event.get('fehler') or 'unbekannter Fehler'}). Ægis läuft weiter mit {__version__}"
                f"{' und versucht es später noch einmal' if data.get('naechster_versuch') else ''}.", True)
    checked = data.get("geprueft_am")
    if data.get("aktiv", True) and state not in ("pausiert", "aus", "laeuft") and isinstance(checked, (int, float)) \
            and now - checked > STILL_AFTER:
        when = time.strftime("%d.%m. %H:%M", time.localtime(checked))
        return (f"still:{checked}",
                f"Das Selbst-Update des Pi hat seit {when} nicht mehr nach Updates gesehen – der Pi bleibt so auf "
                "einem alten Stand, und Mac und PC bekommen nichts Neues. Abhilfe am Pi:  sudo systemctl enable --now "
                "aegis-update.timer  (Protokoll: journalctl -u aegis-update -n 50).", True)
    since = data.get("fehler_seit")
    if state == "fehler" and isinstance(since, (int, float)) and now - since > ERROR_AFTER:
        return (f"fehler:{since}", f"Das Selbst-Update des Pi hängt seit Stunden: {data.get('meldung') or 'Fehler'}",
                True)
    return None


def announce(core: "Core") -> str | None:
    """Einmal je Ereignis: „aktualisiert auf …“, „Update gescheitert, alte Version läuft weiter“ – und die Wache:
    Selbst-Update steht still oder hängt seit Stunden im selben Fehler."""
    if not available(core) or core.sync.is_client():
        return None
    event = watchdog_event(_read_status(core))
    if not event:
        return None
    key, text, urgent = event
    seen = _announced(core)
    if key in seen:
        return None
    try:
        marker = folder(core) / ANNOUNCED_FILE
        marker.write_text("\n".join([key, *seen][:30]) + "\n", encoding="utf-8")
        os.chmod(marker, 0o600)
    except OSError:
        log.warning("Selbst-Update: Meldung lässt sich nicht vermerken", exc_info=True)
        return None
    for row in core.db.q("SELECT id FROM users WHERE role = 'admin' AND active = 1"):
        core.notify(row["id"], text, "/#/einstellungen?tab=updates", push=urgent, title="Ægis-Update", urgent=urgent)
    return text
