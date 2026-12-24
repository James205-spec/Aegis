"""Linke Spalte zum Selbstzusammenstellen (2026-11-21).

Ein Zahnrad in der Seitenleiste macht den Mittelteil zu einem „Shop“: Dort liegen alle Bereiche und Funktionen von
Ægis als Karten, und man zieht sie per Klick oder Drag & Drop in die linke Spalte oder wieder heraus.

Regeln
------
* Der Katalog steht hier (eine Quelle für Oberfläche, Chat-Werkzeug und Tests). Jeder Eintrag hat eine Adresse in
  der Oberfläche; ``default`` sagt, ob er ohne eigene Einstellung in der Spalte steht.
* Gespeichert wird je Nutzer in ``nav_prefs`` (gleicht sich wie alle Tabellen zwischen Mac, PC und Pi ab – die
  Spalte sieht also auf jedem Gerät gleich aus): angeheftete Einträge in Reihenfolge und welche Einträge der Nutzer
  beim Speichern schon kannte.
* Kommt ein neues Werkzeug dazu, bleibt die eigene Spalte unverändert. Das neue Werkzeug erscheint im Shop mit
  „Neu“ (und einem Punkt am Zahnrad), bis der Nutzer den Shop wieder verlässt.
* Einträge, die gerade nicht verfügbar sind (Funktion abgeschaltet, keine Berechtigung), bleiben in der
  gespeicherten Reihenfolge erhalten und tauchen wieder auf, sobald sie verfügbar sind.

Neue Funktion? Einen Eintrag in ``CATALOG`` ergänzen – fertig. Mit ``default=True`` steht er bei allen, die ihre
Spalte nie angepasst haben, sofort in der Spalte; alle anderen finden ihn im Shop.
"""
from __future__ import annotations

import json
import re
from dataclasses import asdict, dataclass
from typing import TYPE_CHECKING

from .db import now

if TYPE_CHECKING:  # pragma: no cover
    from .core import Core


def features(core: "Core", user: dict | None) -> dict:
    """Welche abschaltbaren Bereiche dieser Nutzer sieht (dieselben Schalter wie in ``/api/auth/status``)."""
    from .osint import service as osint_service
    from .plaud import store as plaud_store
    from .social import store as social_store
    from .weihnachten import in_season

    return {"osint": bool(user) and osint_service.allowed(core, user), "push": core.push.enabled(),
            "whatsapp": social_store.allowed(core, user),
            "mail": bool(user) and core.get_bool("mail_enabled"),
            "aufnahmen": plaud_store.allowed(core, user),
            "radar": core.radar is not None and core.radar.allowed(user),
            "finetune": core.finetune is not None and core.finetune.allowed(user),
            "lokal": core.get("ai_mode") == "lokal",
            "weihnachten": bool(user) and in_season(),
            "trading": bool(user) and user.get("role") == "admin"}


@dataclass(frozen=True)
class NavEntry:
    id: str
    label: str
    icon: str
    href: str
    category: str
    description: str
    default: bool = True
    feature: str = ""  # Schalter aus features(), leer = immer
    admin: bool = False  # nur für Administratoren; steht in der Spalte unter „Verwaltung“


CATEGORIES = ["Arbeiten", "KI-Team", "Recherche", "Kommunikation", "Labor", "Persönlich", "Verwaltung"]

CATALOG: list[NavEntry] = [
    NavEntry("start", "Start", "home", "#/start", "Arbeiten", "Deine Startseite: was ansteht, was das KI-Team erledigt hat."),
    NavEntry("chat", "Chat", "chat", "#/chat", "Arbeiten", "Mit Ægis sprechen – jede Funktion lässt sich auch hier auslösen."),
    NavEntry("team", "AI Team", "users", "#/team", "KI-Team", "Deine KI-Mitarbeiter: Aufträge geben, Fortschritt sehen, neue anlegen."),
    NavEntry("akten", "Akten", "folder", "#/akten", "KI-Team", "Was die KI-Mitarbeiter abgegeben haben – als Akte und PDF.",
             default=False),  # steht als Reiter unter „AI Team“ – ein Einstieg statt vieler (2026-11-23)
    NavEntry("projekte", "Projekte", "code", "#/projekte", "KI-Team",
             "Projektordner des Coding-Agents: Vorschau, Localhost zum Testen, Auto-Modus, Aufgaben.", default=False),
    NavEntry("wissen", "Wissen", "book", "#/wissen", "Arbeiten", "Wissensdatenbanken: Dokumente hochladen, durchsuchen, Quellen prüfen."),
    NavEntry("netz", "Wissensnetz", "network", "#/netz", "Arbeiten",
             "Alles, was Ægis weiß und sich merkt, als Netz zum Anklicken: Personen, Orte, Themen, Datenbanken."),
    NavEntry("weihnachten", "Weihnachten", "gift", "#/weihnachten", "Persönlich",
             "Adventskalender, Geschenkideen aus dem Wissensnetz und persönliche Grüße über Telegram.", feature="weihnachten"),
    NavEntry("recherche", "Recherche", "radar", "#/recherche", "Recherche", "Firmen, Personen, Domains und IPs prüfen (OSINT).", feature="osint"),
    NavEntry("whatsapp", "WhatsApp", "bubbles", "#/whatsapp", "Kommunikation", "WhatsApp-Agent: Kontakte, Schreibstil, Entwürfe.", feature="whatsapp"),
    NavEntry("mails", "E-Mails", "mail", "#/mails", "Kommunikation",
             "E-Mails vom Mac oder PC – aufgeteilt in Rechnungen und Aufgaben.", feature="mail"),
    NavEntry("aufnahmen", "Aufnahmen", "mic", "#/aufnahmen", "Kommunikation",
             "Gespräche vom Plaud-Rekorder: Mitschrift, Zusammenfassung und Aufgaben.", feature="aufnahmen"),
    NavEntry("verkehrskameras", "Verkehrskameras", "cctv", "#/verkehrskameras", "Recherche",
             "Öffentliche Verkehrskameras um eine Adresse oder in einer ganzen Stadt – in 3D und zum Öffnen.",
             default=False, feature="osint"),
    NavEntry("radar", "KI-Radar", "pulse", "#/radar", "Recherche", "Was es Neues in der KI-Welt gibt – gefiltert und eingeordnet.", feature="radar"),
    NavEntry("aufgaben", "Aufgaben", "tasks", "#/aufgaben", "Arbeiten", "Das Aufgaben-Board für dich und dein Team."),
    NavEntry("auftraege", "Aufträge", "clock", "#/auftraege", "Arbeiten", "Geplante Aufträge, die Ægis regelmäßig von selbst erledigt."),
    NavEntry("trading", "Trading", "trend", "#/trading", "Arbeiten",
             "Sniper für Meme-Coins: Scam-Prüfung, Grenzen, Papierhandel, Probeläufe und viele Graphen.",
             feature="trading"),
    NavEntry("skills", "Skills & Tools", "spark", "#/skills", "Arbeiten", "Eigene Skills mit Editor, Konnektoren (Gmail, Slack …), Wallets mit Geldsperre und Werkzeuge."),
    NavEntry("labor", "Labor", "flask", "#/labor", "Labor", "Lokale KI, Feintuning und KI-Rechner an einem Ort."),
    NavEntry("terminal", "Terminal", "terminal", "#/terminal", "Arbeiten",
             "Shell des Geräts, gespeicherte SSH-Server und Ægis-Werkzeuge per „run …“.", default=False),
    # Ohne eigene Einstellung nicht in der Spalte – zum Reinziehen im Shop
    NavEntry("tiefenrecherchen", "Tiefenrecherchen", "spark", "#/recherche/tief", "Recherche",
             "Stundenlange Recherchen mit lokaler KI – Funde live, Zwischenstand, vollständiger Bericht.",
             default=False, feature="osint"),
    NavEntry("recherche-akten", "Recherche-Akten", "folder", "#/recherche/akten", "Recherche",
             "Gesammelte Recherchen zu einer Person oder Firma, mit Verlauf.", default=False, feature="osint"),
    NavEntry("entwuerfe", "WhatsApp-Entwürfe", "pen", "#/whatsapp/entwuerfe", "Kommunikation",
             "Nachrichten, die Ægis in deinem Stil vorgeschlagen hat.", default=False, feature="whatsapp"),
    NavEntry("befinden", "Befinden", "sun", "#/whatsapp/befinden", "Persönlich",
             "Wie es dir geht – Stimmung, Arbeitszeit, Verlauf.", default=False, feature="whatsapp"),
    NavEntry("lokal", "Lokale KI", "cpu", "#/lokal", "Labor",
             "Modelle auf dem eigenen Rechner, Lokal-Modus und Einrichtung.", default=False),
    NavEntry("modell-passt", "Welches Modell passt?", "table", "#/lokal/passt", "Labor",
             "Welche Modelle auf deiner Hardware flüssig laufen.", default=False),
    NavEntry("hardware-check", "Hardware-Check", "cpu", "#/lokal/hardware", "Labor",
             "Scannt den Rechner: welche lokalen Modelle passen und wie schnell sie antworten.", default=False),
    NavEntry("modellordner", "Modellordner", "folder", "#/lokal/ordner", "Labor",
             "Modelle im Explorer öffnen, ein neues hineinlegen oder über Ollama laden.", default=False),
    NavEntry("feintuning", "Feintuning", "layers", "#/feintuning", "Labor",
             "Eigene lokale Modelle trainieren – mit Bewertung vorher und nachher.", default=False, feature="finetune"),
    NavEntry("profil", "Profil & Gedächtnis", "user", "#/profil", "Persönlich",
             "Was Ægis über dich weiß, Telegram verbinden, Passwort.", default=False),
    NavEntry("benutzer", "Benutzer", "users", "#/benutzer", "Verwaltung", "Konten und Rollen verwalten.", admin=True),
    NavEntry("einstellungen", "Einstellungen", "settings", "#/einstellungen", "Verwaltung",
             "KI-Anbieter, Websuche, Telegram, Sprache und mehr.", admin=True),
    NavEntry("protokoll", "Protokoll", "list", "#/protokoll", "Verwaltung", "Wer hat wann was getan.", admin=True),
    NavEntry("zustand", "Zustand", "heart", "#/zustand", "Verwaltung",
             "Läuft alles? Geräte, Dienste und Hintergrundaufgaben auf einen Blick, mit Reparieren-Knopf.", admin=True),
    NavEntry("verbrauch", "Verbrauch & Kosten", "chart", "#/verbrauch", "Verwaltung",
             "Was die KI kostet – je Anbieter, Modell und Bereich, mit Monatsbudget und Warnung per Telegram.",
             admin=True),
    NavEntry("schluessel", "Schlüssel & Zugänge", "key", "#/einstellungen?tab=schluessel", "Verwaltung",
             "Alle API-Schlüssel an einem Ort.", default=False, admin=True),
    NavEntry("kirechner", "KI-Rechner", "server", "#/einstellungen?tab=kirechner", "Verwaltung",
             "Weitere Rechner (Mac, Windows-PC) rechnen für Ægis mit.", default=False, admin=True),
    NavEntry("telegram", "Telegram", "telegram", "#/einstellungen?tab=telegram", "Verwaltung",
             "Telegram-Bot einrichten – Ægis und das KI-Team per Telegram.", default=False, admin=True),
]
BY_ID: dict[str, NavEntry] = {entry.id: entry for entry in CATALOG}
DEFAULT_PINNED = [entry.id for entry in CATALOG if entry.default]
MAX_PINNED = 60


class NavError(ValueError):
    pass


def _visible(entry: NavEntry, user: dict, feats: dict) -> bool:
    if entry.admin and user.get("role") != "admin":
        return False
    return not entry.feature or bool(feats.get(entry.feature))


def available(core: "Core", user: dict, feats: dict | None = None) -> list[NavEntry]:
    feats = feats if feats is not None else features(core, user)
    return [entry for entry in CATALOG if _visible(entry, user, feats)]


def _load(core: "Core", user: dict) -> dict | None:
    row = core.db.one("SELECT pinned, known FROM nav_prefs WHERE user_id = ?", (user["id"],))
    if not row:
        return None

    def ids(raw: str) -> list[str]:
        try:
            value = json.loads(raw or "[]")
        except ValueError:
            return []
        return [str(item) for item in value if isinstance(item, str)] if isinstance(value, list) else []

    return {"pinned": ids(row["pinned"]), "known": ids(row["known"])}


def _store(core: "Core", user: dict, pinned: list[str], known: list[str]) -> None:
    core.db.x(
        "INSERT INTO nav_prefs(user_id, pinned, known, updated_at) VALUES(?,?,?,?) ON CONFLICT(user_id) DO UPDATE "
        "SET pinned = excluded.pinned, known = excluded.known, updated_at = excluded.updated_at",
        (user["id"], json.dumps(pinned), json.dumps(sorted(set(known))), now()))


def _dedupe(ids: list[str]) -> list[str]:
    seen: set[str] = set()
    out = []
    for item in ids:
        if item in BY_ID and item not in seen:
            seen.add(item)
            out.append(item)
    return out


def layout(core: "Core", user: dict, feats: dict | None = None) -> dict:
    """Spalte und Shop für die Oberfläche: alle verfügbaren Einträge mit Angabe, ob angeheftet und ob neu."""
    feats = feats if feats is not None else features(core, user)
    items = available(core, user, feats)
    visible = {entry.id for entry in items}
    saved = _load(core, user)
    pinned_all = _dedupe(saved["pinned"]) if saved else list(DEFAULT_PINNED)
    pinned = [item for item in pinned_all if item in visible]
    known = set(saved["known"]) if saved else visible
    out = []
    for entry in items:
        data = asdict(entry)
        data.pop("feature")
        data["pinned"] = entry.id in pinned
        data["new"] = entry.id not in known and entry.id not in pinned
        out.append(data)
    return {"items": out, "pinned": pinned, "custom": saved is not None, "categories": CATEGORIES,
            "new_count": sum(1 for item in out if item["new"])}


def save(core: "Core", user: dict, pinned: list[str], feats: dict | None = None) -> dict:
    """Neue Reihenfolge der Spalte speichern. Gerade nicht verfügbare, früher angeheftete Einträge bleiben erhalten."""
    if not isinstance(pinned, list) or len(pinned) > MAX_PINNED:
        raise NavError("Ungültige Auswahl für die Seitenleiste.")
    feats = feats if feats is not None else features(core, user)
    visible = {entry.id for entry in available(core, user, feats)}
    unknown = [str(item) for item in pinned if str(item) not in BY_ID]
    if unknown:
        raise NavError(f"Unbekannter Bereich: {', '.join(unknown[:3])}")
    wanted = [item for item in _dedupe([str(item) for item in pinned]) if item in visible]
    saved = _load(core, user)
    # Selbst angeheftet, gerade nicht verfügbar (z. B. Recherche abgeschaltet): Platz bleibt. Standard-Einträge, die
    # der Nutzer nie gesehen hat, gehören nicht dazu – kommen sie später, warten sie als „Neu“ im Shop.
    hidden_kept = [item for item in _dedupe(saved["pinned"]) if item not in visible] if saved else []
    # Neu bleibt neu, bis der Shop verlassen wird (mark_seen) – nur was man gerade reinzieht, ist ab jetzt bekannt.
    # Ohne bisherige eigene Spalte gab es nichts Neues: dann gilt alles Sichtbare als bekannt.
    known = (set(saved["known"]) | set(wanted)) if saved else visible
    _store(core, user, wanted + hidden_kept, sorted(known))
    return layout(core, user, feats)


def mark_seen(core: "Core", user: dict, feats: dict | None = None) -> dict:
    """Shop verlassen: neue Einträge gelten als gesehen (nur bei eigener Spalte – sonst gibt es nichts Neues)."""
    feats = feats if feats is not None else features(core, user)
    saved = _load(core, user)
    if saved:
        visible = {entry.id for entry in available(core, user, feats)}
        _store(core, user, _dedupe(saved["pinned"]), sorted(set(saved["known"]) | visible))
    return layout(core, user, feats)


def reset(core: "Core", user: dict) -> dict:
    core.db.x("DELETE FROM nav_prefs WHERE user_id = ?", (user["id"],))
    return layout(core, user)


# --- Für das Chat-Werkzeug ------------------------------------------------------------------------------------------
def _norm(text: str) -> str:
    text = (text or "").casefold().replace("ä", "ae").replace("ö", "oe").replace("ü", "ue").replace("ß", "ss")
    return re.sub(r"[^a-z0-9]+", "", text)


def find(core: "Core", user: dict, ref: str) -> NavEntry | None:
    """Eintrag über Kennung oder (Teil des) Namens finden – „WhatsApp“, „ki radar“, „Tiefenrecherche“ …"""
    key = _norm(ref)
    if not key:
        return None
    items = available(core, user)
    for match in (lambda e: _norm(e.id) == key or _norm(e.label) == key,
                  lambda e: _norm(e.label).startswith(key) or _norm(e.id).startswith(key),
                  lambda e: key in _norm(e.label) or key in _norm(e.id)):
        hits: list[NavEntry] = [entry for entry in items if match(entry)]
        if hits:
            return min(hits, key=lambda e: len(e.label))
    return None


def move(core: "Core", user: dict, entry_id: str, position: int | None, pin: bool) -> dict:
    """Eintrag anheften (an Position, 1 = oben) oder abnehmen."""
    current = layout(core, user)["pinned"]
    rest = [item for item in current if item != entry_id]
    if pin:
        index = len(rest) if position is None else max(0, min(len(rest), position - 1))
        rest.insert(index, entry_id)
    return save(core, user, rest)


__all__ = ["CATALOG", "CATEGORIES", "DEFAULT_PINNED", "NavEntry", "NavError", "available", "features", "find",
           "layout", "mark_seen", "move", "reset", "save"]
