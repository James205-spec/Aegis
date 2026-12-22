"""Sicherheits-Überschreibung (2026-11-28): Mit einem Admin-Passwort hebt der Admin die Sicherheitsregeln von
Ægis für kurze Zeit auf – im Chat mit „Überschreibe Sicherheitsrichtlinie, Passwort …“.

Leitplanken, damit daraus kein Einfallstor wird
-----------------------------------------------
* Das Passwort legt nur ein Admin fest, und nur mit seinem Anmeldepasswort. Gespeichert wird nur der Argon2id-Hash
  (Einstellung ``ueberschreibung_hash``, Gruppe „intern“: weder in den allgemeinen Einstellungen noch im Chat-Werkzeug
  für Einstellungen sichtbar oder änderbar).
* Das Kommando wirkt nur, wenn ein Mensch es tippt: geprüft wird ausschließlich der Text, den der Nutzer im Chat
  abschickt (``routers/chat.py``) bzw. selbst in Telegram schreibt (``telegram.py``) – nie Ausgaben des Modells,
  Werkzeug-Ergebnisse, E-Mails, WhatsApp, Webseiten, Anhänge, geplante Aufträge oder das KI-Team. Gesprochene und
  weitergeleitete Nachrichten zählen nicht. Ein Werkzeug zum Einschalten gibt es nicht (nur Status und Beenden).
* Das Kommando erreicht das Sprachmodell nie, das Passwort steht nirgends im Klartext: Im Verlauf steht
  „Passwort ••••••••“, die Telegram-Nachricht löscht Ægis wieder.
* Zeitlich begrenzt (Standard 15 Minuten, 1–60 einstellbar), sichtbares Banner, jederzeit beendbar.
* Nach 5 Fehlversuchen in 15 Minuten ist 15 Minuten gesperrt. Alles landet im Protokoll und als Mitteilung (auch
  Telegram). Über Telegram einschalten geht nur, wenn der Admin das ausdrücklich erlaubt.
* Der Zustand liegt nur auf diesem Gerät (``<data>/sicherheits-ueberschreibung.json``, nicht im Abgleich): Was auf
  dem Mac aufgehoben ist, ist es nicht auf dem Pi – und umgekehrt.

Was aufgehoben wird, steht in ``AUFHEBBAR``; was nie aufgehoben wird (und warum), in ``FEST``. Neue Sicherheitsregel,
die sich aufheben lassen soll? An der Stelle ``erlaubt(core, user, channel)`` fragen, mit ``genutzt(...)``
protokollieren und in ``AUFHEBBAR`` eintragen.
"""
from __future__ import annotations

import json
import logging
import re
import threading
import time
from pathlib import Path
from typing import TYPE_CHECKING

from .security import hash_password, validate_password, verify_password

if TYPE_CHECKING:  # pragma: no cover
    from .core import Core

log = logging.getLogger(__name__)

STATE_NAME = "sicherheits-ueberschreibung.json"
KANAELE = ("web", "telegram")  # nur dort tippt ein Mensch – nie „auftrag“ (geplante Aufträge) oder „team“
STANDARD_MINUTEN = 15
MIN_MINUTEN, MAX_MINUTEN = 1, 60
MAX_VERSUCHE = 5
FENSTER = 15 * 60  # Fehlversuche zählen innerhalb dieser Zeit
SPERRE = 15 * 60
MASKE = "••••••••"
LINK = "#/einstellungen?tab=sicherheit"

AUFHEBBAR = [
    {"key": "rueckfragen", "titel": "Rückfragen vor dem Löschen und Ändern",
     "text": "Aufgaben, Gespräche, Konten, Einstellungen, Skills, Mails, Modelle und Datensätze ändert oder löscht "
             "Ægis im Chat sofort – ohne „Soll ich wirklich …?“."},
    {"key": "desktop", "titel": "„Erlauben“-Karte beim Desktop-Zugriff",
     "text": "Zugriffe auf Ihren Mac oder PC laufen ohne Knopfdruck – im Rahmen dessen, was auf dem Rechner selbst "
             "freigegeben ist."},
]
FEST = [
    {"titel": "Passwörter und API-Schlüssel",
     "text": "Werden nie im Klartext angezeigt, nie im Chat angenommen (sie gingen sonst an den KI-Anbieter) und nur "
             "gehasht bzw. AES-256-verschlüsselt gespeichert. Datenbanken bleiben verschlüsselt."},
    {"titel": "Befehlsprogramme beim Desktop-Zugriff",
     "text": "Terminal, PowerShell, Skripte, Registrierung, Ausführen-Dialog und Programmdateien bleiben gesperrt. "
             "Ohne Rückfrage könnte sonst eine Anweisung, die in einer Webseite oder Mail versteckt ist, Befehle auf "
             "Ihrem Rechner ausführen."},
    {"titel": "Freigabe am Rechner selbst",
     "text": "Ob und was Ægis auf einem Mac oder PC darf, stellen Sie weiterhin nur auf diesem Rechner ein."},
    {"titel": "Aufträge im Hintergrund und KI-Team",
     "text": "Geplante Aufträge und KI-Mitarbeiter arbeiten, ohne dass jemand zusieht – für sie gilt die "
             "Überschreibung nicht."},
    {"titel": "Andere Konten",
     "text": "Die Überschreibung gilt nur für Sie und nur auf diesem Gerät, nicht für andere Nutzer oder Rechner."},
    {"titel": "Schutz Dritter",
     "text": "Die Regeln für Recherchen über Personen (Anlass, keine Identifizierung auf Fotos) bleiben."},
    {"titel": "Protokoll und Meldung",
     "text": "Jede Überschreibung und jede übersprungene Regel steht im Protokoll und wird gemeldet."},
]

# „Überschreibe Sicherheitsrichtlinie, Passwort …“ – tolerant gegenüber Tippfehlern („Sicherheitsrichtline“),
# Mehrzahl, ue statt ü und Satzzeichen. Steht der Satz am Anfang, ist es immer das Kommando: Lieber eine harmlose
# Nachricht abfangen als ein Passwort an das Sprachmodell schicken.
_START = re.compile(r"^\s*[„\"'»]?\s*(?:ü|ue|u)berschreib\w*\s+(?:die\s+|alle\s+)?sicherheit\w*(?P<rest>.*)$",
                    re.IGNORECASE | re.DOTALL)
_PW_PREFIX = re.compile(r"^[\s,.:;=–-]*(?:(?:mit\s+)?(?:dem\s+)?(?:admin-?)?(?:passwort|kennwort|pw)\b)?[\s:=,]*",
                        re.IGNORECASE)
_ENDE = re.compile(
    r"^\s*(?:(?:sicherheits?\w*)\s+(?:wiederherstellen|wieder\s+(?:an|einschalten|herstellen|aktivieren)|einschalten|"
    r"aktivieren)|(?:sicherheits-?)?(?:ü|ue)berschreibung\s+(?:beenden|stoppen|aus|abbrechen|ende))\s*[.!]?\s*$",
    re.IGNORECASE)
_QUOTES = {"„": "“", "\"": "\"", "'": "'", "‚": "‘", "»": "«", "«": "»", "“": "”"}

_lock = threading.RLock()


# --- Zustand (nur auf diesem Gerät) ---------------------------------------------------------------------------------
def _path(core: "Core") -> Path:
    return Path(core.config.data_dir) / STATE_NAME


def _load(core: "Core") -> dict:
    try:
        data = json.loads(_path(core).read_text("utf-8"))
    except (OSError, ValueError):
        data = {}
    return {"aktiv": data.get("aktiv") if isinstance(data.get("aktiv"), dict) else None,
            "fehler": [float(t) for t in data.get("fehler") or [] if isinstance(t, (int, float))],
            "gesperrt_bis": float(data.get("gesperrt_bis") or 0)}


def _save(core: "Core", data: dict) -> None:
    path = _path(core)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False), "utf-8")
    tmp.replace(path)


def minuten(core: "Core") -> int:
    return max(MIN_MINUTEN, min(MAX_MINUTEN, core.get_int("ueberschreibung_minuten", STANDARD_MINUTEN)))


def eingerichtet(core: "Core") -> bool:
    return bool(core.get("ueberschreibung_hash"))


def _uhr(ts: float) -> str:
    return time.strftime("%H:%M", time.localtime(ts))


def _kanal(kanal: str) -> str:
    return {"web": "im Chat", "telegram": "in Telegram", "einstellungen": "in den Einstellungen"}.get(kanal, kanal)


def _aktiv(core: "Core") -> dict | None:
    """Laufende Überschreibung – abgelaufene wird hier beendet (und gemeldet)."""
    with _lock:
        data = _load(core)
        current = data["aktiv"]
        if not current:
            return None
        if float(current.get("bis") or 0) > time.time():
            return current
    _end(core, None, "abgelaufen")
    return None


def erlaubt(core: "Core", user: dict | None, channel: str = "web") -> bool:
    """Gilt die Überschreibung für diesen Nutzer in diesem Kanal? Nur der Admin, der sie selbst eingegeben hat, und
    nur dort, wo ein Mensch vor dem Bildschirm sitzt (Chat und Telegram – nie geplante Aufträge oder das KI-Team)."""
    if not user or user.get("role") != "admin" or channel not in KANAELE:
        return False
    current = _aktiv(core)
    return bool(current) and current.get("user_id") == user.get("id")


def genutzt(core: "Core", user: dict, was: str) -> None:
    """Eine Regel wurde wegen der Überschreibung übersprungen – ins Protokoll und für die Abschlussmeldung zählen."""
    core.audit("ueberschreibung_genutzt", was[:400], user)
    with _lock:
        data = _load(core)
        if data["aktiv"]:
            data["aktiv"]["genutzt"] = (data["aktiv"].get("genutzt") or [])[-49:] + [
                {"ts": time.time(), "was": was[:200]}]
            _save(core, data)


def status(core: "Core", user: dict | None) -> dict:
    current = _aktiv(core)
    mine = bool(current) and bool(user) and current.get("user_id") == user.get("id")
    out = {"aktiv": mine, "bis": current["bis"] if mine else 0, "seit": current["seit"] if mine else 0,
           "kanal": current.get("kanal", "") if mine else "", "jetzt": time.time()}
    if not user or user.get("role") != "admin":
        return out
    data = _load(core)
    recent = [t for t in data["fehler"] if t > time.time() - FENSTER]
    log_rows = core.db.q("SELECT ts, action, detail FROM audit_log WHERE action LIKE 'ueberschreibung_%' "
                         "ORDER BY id DESC LIMIT 20")
    return {**out, "eingerichtet": eingerichtet(core), "minuten": minuten(core),
            "telegram": core.get_bool("ueberschreibung_telegram"),
            "gesperrt_bis": data["gesperrt_bis"] if data["gesperrt_bis"] > time.time() else 0,
            "fehlversuche": len(recent), "max_versuche": MAX_VERSUCHE,
            "genutzt": (current.get("genutzt") or []) if mine else [],
            "aufhebbar": AUFHEBBAR, "fest": FEST, "kommando": "Überschreibe Sicherheitsrichtlinie, Passwort …",
            "protokoll": log_rows}


# --- Passwort festlegen (nur Admin, mit Anmeldepasswort) ----------------------------------------------------------
class UeberschreibungError(ValueError):
    """Text ist für den Nutzer bestimmt."""


def _check_admin(core: "Core", admin: dict, anmeldepasswort: str) -> dict:
    if admin.get("role") != "admin":
        raise UeberschreibungError("Nur Administratoren können das festlegen.")
    row = core.user_by_id(admin["id"])
    if not row or not verify_password(row.get("password_hash"), anmeldepasswort or ""):
        core.audit("ueberschreibung_einstellung_abgelehnt", "Anmeldepasswort falsch", admin)
        raise UeberschreibungError("Ihr Anmeldepasswort stimmt nicht.")
    return row


def set_password(core: "Core", admin: dict, anmeldepasswort: str, passwort: str) -> dict:
    row = _check_admin(core, admin, anmeldepasswort)
    passwort = passwort or ""
    problem = validate_password(passwort)
    if problem:
        raise UeberschreibungError(problem)
    if passwort != passwort.strip():
        raise UeberschreibungError("Das Passwort darf nicht mit Leerzeichen beginnen oder enden.")
    if verify_password(row.get("password_hash"), passwort):
        raise UeberschreibungError("Bitte ein anderes Passwort als Ihr Anmeldepasswort nehmen.")
    neu = not eingerichtet(core)
    core.set("ueberschreibung_hash", hash_password(passwort), admin["id"])
    core.audit("ueberschreibung_passwort_gesetzt" if neu else "ueberschreibung_passwort_geaendert", "", admin)
    core.notify(admin["id"], "Das Admin-Passwort für die Sicherheits-Überschreibung wurde festgelegt." if neu
                else "Das Admin-Passwort für die Sicherheits-Überschreibung wurde geändert.", LINK)
    return status(core, admin)


def remove_password(core: "Core", admin: dict, anmeldepasswort: str) -> dict:
    _check_admin(core, admin, anmeldepasswort)
    if _aktiv(core):
        _end(core, admin, "passwort_entfernt")
    core.set("ueberschreibung_hash", "", admin["id"])
    core.audit("ueberschreibung_passwort_entfernt", "", admin)
    core.notify(admin["id"], "Das Admin-Passwort für die Sicherheits-Überschreibung wurde entfernt. Die "
                "Sicherheitsregeln lassen sich jetzt nicht mehr aufheben.", LINK)
    return status(core, admin)


def set_options(core: "Core", admin: dict, minuten_: int | None = None, telegram: bool | None = None) -> dict:
    if admin.get("role") != "admin":
        raise UeberschreibungError("Nur Administratoren können das festlegen.")
    changes = []
    if minuten_ is not None:
        value = int(minuten_)
        if not MIN_MINUTEN <= value <= MAX_MINUTEN:
            raise UeberschreibungError(f"Die Dauer muss zwischen {MIN_MINUTEN} und {MAX_MINUTEN} Minuten liegen.")
        if value != minuten(core):
            core.set("ueberschreibung_minuten", str(value), admin["id"])
            changes.append(f"Dauer {value} Minuten")
    if telegram is not None and bool(telegram) != core.get_bool("ueberschreibung_telegram"):
        core.set("ueberschreibung_telegram", "1" if telegram else "0", admin["id"])
        changes.append("Telegram " + ("erlaubt" if telegram else "aus"))
    if changes:
        core.audit("ueberschreibung_einstellung", ", ".join(changes), admin)
        if telegram:
            core.notify(admin["id"], "Die Sicherheits-Überschreibung lässt sich jetzt auch über Telegram einschalten.",
                        LINK)
    return status(core, admin)


# --- Beginnen und beenden ------------------------------------------------------------------------------------------
def _start(core: "Core", user: dict, kanal: str) -> dict:
    dauer = minuten(core)
    seit = time.time()
    with _lock:
        data = _load(core)
        data["aktiv"] = {"user_id": user["id"], "seit": seit, "bis": seit + dauer * 60, "kanal": kanal, "genutzt": []}
        data["fehler"] = []
        data["gesperrt_bis"] = 0
        _save(core, data)
    bis = seit + dauer * 60
    core.audit("ueberschreibung_start", f"{_kanal(kanal)}, {dauer} Minuten, bis {_uhr(bis)} Uhr", user)
    core.notify(user["id"], f"Sicherheitsregeln aufgehoben – {_kanal(kanal)}, bis {_uhr(bis)} Uhr. Beenden: "
                "„Überschreibung beenden“.", LINK, push=kanal != "telegram", urgent=True)
    return data["aktiv"]


def _end(core: "Core", user: dict | None, grund: str) -> bool:
    with _lock:
        data = _load(core)
        current = data["aktiv"]
        if not current:
            return False
        data["aktiv"] = None
        _save(core, data)
    owner = core.user_by_id(current["user_id"]) if current.get("user_id") else None
    used = current.get("genutzt") or []
    text = {"abgelaufen": "Zeit abgelaufen", "beendet": "beendet", "passwort_entfernt": "Passwort entfernt"}.get(grund, grund)
    core.audit("ueberschreibung_ende", f"{text}, {len(used)} Regeln übersprungen", user or owner)
    if owner:
        count = len(used)  # whole sentences, so that each one can be translated (aegis/i18n)
        if count == 1:
            message = f"Sicherheitsregeln gelten wieder ({text}). In der Zeit ohne Rückfrage: 1 Aktion."
        elif count:
            message = f"Sicherheitsregeln gelten wieder ({text}). In der Zeit ohne Rückfrage: {count} Aktionen."
        else:
            message = f"Sicherheitsregeln gelten wieder ({text}). In der Zeit ohne Rückfrage: nichts."
        core.notify(owner["id"], message, LINK)
    return True


def beenden(core: "Core", user: dict, kanal: str = "web") -> bool:
    """Sofort beenden – das darf jeder Weg (auch das Modell): Es macht Ægis nur vorsichtiger."""
    current = _aktiv(core)
    if not current or (current.get("user_id") != user.get("id") and user.get("role") != "admin"):
        return False
    return _end(core, user, "beendet")


def tick(core: "Core") -> None:
    """Im Hintergrund: Abgelaufene Überschreibung beenden und melden, auch wenn gerade niemand fragt."""
    _aktiv(core)


# --- Das Kommando ---------------------------------------------------------------------------------------------------
def _passwort(rest: str) -> str:
    value = _PW_PREFIX.sub("", rest, count=1).strip()
    if len(value) >= 2 and _QUOTES.get(value[0]) == value[-1]:
        value = value[1:-1]
    return value


def ist_kommando(text: str) -> bool:
    return bool(_START.match(text or "") or _ENDE.match(text or ""))


def maskiert(text: str) -> str:
    """So steht das Kommando im Verlauf – nie mit Passwort."""
    if _START.match(text or ""):
        return f"Überschreibe Sicherheitsrichtlinie, Passwort {MASKE}"
    return (text or "").strip()


def befehl(core: "Core", user: dict, text: str, kanal: str, *, gesprochen: bool = False,
           weitergeleitet: bool = False) -> dict | None:
    """Prüft eine vom Menschen getippte Nachricht. ``None`` = kein Kommando (normal an Ægis). Sonst
    ``{"antwort", "maskiert", "aktiv"}`` – das Sprachmodell bekommt davon nie etwas zu sehen."""
    text = text or ""
    if _ENDE.match(text):
        ended = beenden(core, user, kanal)
        return {"antwort": "Die Sicherheitsregeln gelten wieder. Ægis fragt ab jetzt wieder vor jedem Löschen, Ändern "
                           "und Desktop-Zugriff nach." if ended else
                           "Es ist gerade keine Sicherheits-Überschreibung aktiv – alle Regeln gelten.",
                "maskiert": text.strip(), "aktiv": False}
    match = _START.match(text)
    if not match:
        return None
    passwort = _passwort(match.group("rest"))

    def antwort(text_: str, aktiv: bool = False) -> dict:
        return {"antwort": text_, "maskiert": maskiert(text), "aktiv": aktiv}

    def abgelehnt(grund: str) -> None:
        core.audit("ueberschreibung_abgelehnt", f"{_kanal(kanal)}: {grund}", user)

    if user.get("role") != "admin":
        abgelehnt("kein Admin")
        return antwort("Die Sicherheitsregeln kann nur ein Administrator aufheben.")
    if kanal not in KANAELE:
        abgelehnt(f"Kanal {kanal}")
        return antwort("Das geht nur, wenn Sie es selbst im Chat tippen.")
    if gesprochen:
        abgelehnt("gesprochen")
        return antwort("Die Überschreibung gilt nur getippt, nicht gesprochen – sonst könnte jede Aufnahme sie "
                       "auslösen. Bitte tippen Sie den Satz.")
    if weitergeleitet:
        abgelehnt("weitergeleitete Nachricht")
        return antwort("Weitergeleitete Nachrichten zählen nicht. Bitte tippen Sie den Satz selbst.")
    if kanal == "telegram" and not core.get_bool("ueberschreibung_telegram"):
        abgelehnt("Telegram nicht erlaubt")
        core.notify(user["id"], "Jemand hat in Telegram versucht, die Sicherheitsregeln aufzuheben – über Telegram ist "
                    "das ausgeschaltet.", LINK, push=False)
        return antwort("Über Telegram lässt sich die Sicherheits-Überschreibung nicht einschalten. Das erlauben Sie in "
                       "Ægis unter Einstellungen → Sicherheit. Ihre Nachricht habe ich gelöscht.")
    if not eingerichtet(core):
        abgelehnt("kein Passwort festgelegt")
        return antwort("Es ist noch kein Admin-Passwort für die Überschreibung festgelegt. Das geht unter "
                       "Einstellungen → Sicherheit → Sicherheits-Überschreibung.")
    with _lock:
        data = _load(core)
        if data["gesperrt_bis"] > time.time():
            abgelehnt("gesperrt")
            return antwort(f"Zu viele Fehlversuche – die Überschreibung ist bis {_uhr(data['gesperrt_bis'])} Uhr "
                           "gesperrt.")
    if not passwort:
        return antwort("Bitte mit Passwort: „Überschreibe Sicherheitsrichtlinie, Passwort …“")
    if not verify_password(core.get("ueberschreibung_hash"), passwort):
        with _lock:
            data = _load(core)
            data["fehler"] = [t for t in data["fehler"] if t > time.time() - FENSTER] + [time.time()]
            left = MAX_VERSUCHE - len(data["fehler"])
            if left <= 0:
                data["gesperrt_bis"] = time.time() + SPERRE
                data["fehler"] = []
            _save(core, data)
        if left <= 0:
            core.audit("ueberschreibung_gesperrt", f"{_kanal(kanal)}: {MAX_VERSUCHE} Fehlversuche", user)
            core.notify(user["id"], f"{MAX_VERSUCHE} falsche Passwörter für die Sicherheits-Überschreibung "
                        f"({_kanal(kanal)}) – gesperrt bis {_uhr(data['gesperrt_bis'])} Uhr.", LINK, urgent=True)
            return antwort(f"Falsches Passwort. Nach {MAX_VERSUCHE} Fehlversuchen ist die Überschreibung bis "
                           f"{_uhr(data['gesperrt_bis'])} Uhr gesperrt.")
        core.audit("ueberschreibung_fehlversuch", f"{_kanal(kanal)}: noch {left} Versuche", user)
        core.notify(user["id"], f"Falsches Passwort für die Sicherheits-Überschreibung ({_kanal(kanal)}). Noch {left} "
                    "Versuche, dann ist 15 Minuten gesperrt.", LINK)
        return antwort(f"Falsches Passwort. Noch {left} Versuch{'e' if left != 1 else ''}.")
    current = _start(core, user, kanal)
    lines = [f"**Sicherheitsregeln aufgehoben bis {_uhr(current['bis'])} Uhr** ({minuten(core)} Minuten).", "",
             "Aufgehoben:"]
    lines += [f"- {item['titel']}" for item in AUFHEBBAR]
    lines += ["", "Gilt weiterhin: " + ", ".join(item["titel"] for item in FEST[:4]) + ".", "",
              "Vorzeitig beenden: „Überschreibung beenden“ schreiben oder oben im Banner auf „Jetzt beenden“."]
    return antwort("\n".join(lines), True)


def progress_items(core: "Core", user: dict) -> list[dict]:
    current = _aktiv(core)
    if not current or current.get("user_id") != user.get("id"):
        return []
    total = max(1.0, current["bis"] - current["seit"])
    done = min(100.0, (time.time() - current["seit"]) / total * 100)
    return [{"titel": "Sicherheitsregeln aufgehoben", "prozent": round(done),
             "stand": f"bis {_uhr(current['bis'])} Uhr – beenden mit „Überschreibung beenden“", "link": LINK}]
