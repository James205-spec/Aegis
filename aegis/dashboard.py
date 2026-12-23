"""Startseite zum Selbstgestalten: Widgets (3D-Ansichten, Diagramme, Listen) frei anordnen, Größe wählen, Vorlagen.

Gespeichert wird je Nutzer in ``start_layouts`` – gleicht sich wie alle Tabellen zwischen Mac, PC und Pi ab, die
Startseite sieht also auf jedem Gerät gleich aus. Wer nie etwas geändert hat, bekommt ``DEFAULT``; neue Widgets
erscheinen im Katalog als „Neu“, nie ungefragt auf der Startseite.

Die Daten der Widgets liefert ``data(core, user, kinds)`` – je Widget-Art eine kleine Funktion. Die Oberfläche
(aegis/web/js/views/start.js, js/widgets.js, js/widgets3d.js) zeichnet daraus Diagramme und 3D-Szenen auf einem Canvas,
ohne etwas nachzuladen.
"""
from __future__ import annotations

import json
import logging
import re
import secrets
import time
from dataclasses import asdict, dataclass
from datetime import date, datetime, timedelta
from typing import TYPE_CHECKING, Callable

from .db import now

if TYPE_CHECKING:
    from .core import Core

log = logging.getLogger("aegis.dashboard")

# Größen im Raster (4 Spalten, Zeilen à ~150 px): Spalten × Zeilen
SIZES = {"s": (1, 2), "m": (2, 2), "l": (2, 3), "w": (4, 2), "xl": (4, 3)}
SIZE_LABELS = {"s": "Klein", "m": "Mittel", "l": "Groß", "w": "Breit", "xl": "Riesig"}
MAX_WIDGETS = 30
CATEGORIES = ["3D-Ansichten", "Diagramme", "Arbeiten"]


@dataclass(frozen=True)
class Widget:
    id: str
    title: str
    category: str
    icon: str
    description: str
    sizes: tuple[str, ...]
    default_size: str
    feature: str = ""
    admin: bool = False
    since: int = 1  # Katalogstand, in dem das Widget dazukam (für „Neu“)
    variants: tuple[tuple[str, str], ...] = ()  # Diagrammarten (Kennung, Name), die erste ist der Standard


# Diagrammarten (2026-12-08). Jedes
# Diagramm-Widget lässt sich in mehreren Formen zeigen; gespeichert wird die Wahl am Widget (``variant``).
V_TIME = (("saeulen", "Säulen"), ("flaeche", "Fläche"), ("linie", "Linie"), ("punkte", "Punkte"), ("radial", "Radial"))
V_MONEY = (("flaeche", "Fläche"), ("linie", "Linie"), ("saeulen", "Säulen"), ("punkte", "Punkte"),
           ("kumuliert", "Aufsummiert"))
V_PARTS = (("ring", "Ring"), ("halbring", "Halbring"), ("kuchen", "Kuchen"), ("balken", "Balken"),
           ("kacheln", "Kacheln"))
V_CALENDAR = (("kalender", "Kalender"), ("punkte", "Punkte"), ("wochen", "Wochen-Säulen"))
V_HBARS = (("balken", "Balken"), ("ring", "Ring"), ("kacheln", "Kacheln"))
V_KPI = (("kacheln", "Kacheln"), ("linien", "Linien"), ("saeulen", "Säulen"))

# Farben je Diagramm-Widget (``color``); „auto“ = Farben der Farbwelt. Die Werte selbst stehen in js/farben.js.
WIDGET_COLORS: dict[str, str] = {
    "auto": "Automatisch", "ozean": "Ozean", "smaragd": "Smaragd", "glut": "Glut", "amethyst": "Amethyst",
    "rose": "Rosé", "gold": "Gold", "polar": "Polarlicht", "graphit": "Graphit", "regenbogen": "Regenbogen",
}
# Symbole, die man einem Widget geben kann (``icon``) – Pfade in js/ui.js (ICONS)
WIDGET_ICONS: tuple[str, ...] = (
    "pulse", "chart", "trend", "gauge", "pie", "target", "rocket", "bolt", "flame", "star", "heart", "trophy",
    "crown", "gem", "leaf", "globe", "compass", "planet", "atom", "cube", "infinity", "bulb", "coffee", "shield",
    "cpu", "radar", "users", "book", "folder", "tasks", "calendar", "eye", "code", "spark", "sunrise", "wave",
)


CATALOG: list[Widget] = [
    # 3D-Ansichten
    Widget("ki_gehirn", "KI-Gehirn (3D)", "3D-Ansichten", "cpu",
           "Das neuronale Netz deiner lokalen KI als lebendige 3D-Ansicht. Es wächst mit jedem Training; die Farben "
           "zeigen, was es gelernt hat: Code, Sprache & Charakter, Wissen, Werkzeuge, Regeln. Beim Training feuert es.",
           ("m", "l", "w", "xl"), "l"),
    Widget("wissensnetz", "Wissensnetz", "3D-Ansichten", "network",
           "Personen, Orte, Themen und Datenbanken, die Ægis kennt, als Netz: antippen zeigt, was womit verbunden ist.",
           ("m", "l", "w", "xl"), "l", since=5),
    Widget("team_orbit", "Team-Orbit (3D)", "3D-Ansichten", "users",
           "Deine KI-Mitarbeiter kreisen um Ægis. Wer gerade arbeitet, leuchtet und zieht schneller seine Bahn.",
           ("m", "l", "w", "xl"), "m"),
    Widget("kosten_3d", "Kosten-Landschaft (3D)", "3D-Ansichten", "chart",
           "Kosten der letzten 14 Tage als drehbare 3D-Säulen, je Anbieter eine Reihe.", ("m", "l", "w", "xl"), "m",
           admin=True),
    Widget("wissen_galaxie", "Wissens-Galaxie (3D)", "3D-Ansichten", "book",
           "Jede Wissensdatenbank ein Spiralarm, jedes Dokument ein Stern.", ("m", "l", "w", "xl"), "m"),
    Widget("netz_3d", "Ægis-Netz (3D)", "3D-Ansichten", "network",
           "Pi, Mac, PC und KI-Rechner als 3D-Netz – mit Datenpaketen, die zwischen den Geräten fließen.",
           ("m", "l", "w", "xl"), "m", admin=True),
    Widget("firmensitz_3d", "Adresse in 3D", "3D-Ansichten", "building",
           "Beliebige Adresse eingeben – Ægis baut daraus ein drehbares 3D-Modell der Gebäude, in Deutschland auf dem "
           "amtlichen Luftbild.",
           ("m", "l", "w", "xl"), "l", feature="osint"),
    Widget("lieblingskameras", "Lieblingskameras", "3D-Ansichten", "cctv",
           "Gemerkte Verkehrskameras mit Livebild – im Werkzeug „Verkehrskameras“ mit dem Stern merken.",
           ("m", "l", "w"), "m", feature="osint", since=3),
    # Diagramme
    Widget("kosten_verlauf", "Kosten je Tag", "Diagramme", "chart",
           "Was die KI an jedem der letzten 30 Tage gekostet hat, mit Monatsbudget.", ("m", "l", "w"), "m", admin=True,
           variants=V_MONEY),
    Widget("kosten_anbieter", "Kosten nach Anbieter", "Diagramme", "chart",
           "Wie sich die Kosten dieses Monats auf die Anbieter verteilen.", ("s", "m"), "s", admin=True,
           variants=V_PARTS),
    Widget("aufgaben_status", "Aufgaben-Stand", "Diagramme", "tasks",
           "Offene, laufende und erledigte Aufgaben, dazu was bald fällig ist.", ("s", "m"), "s",
           variants=V_PARTS),
    Widget("aktivitaet", "Deine Aktivität", "Diagramme", "calendar",
           "Kalender der letzten 16 Wochen: an welchen Tagen du wie viel mit Ægis gearbeitet hast.", ("m", "w"), "m",
           variants=V_CALENDAR),
    Widget("akten_verlauf", "Akten pro Woche", "Diagramme", "folder",
           "Wie viele Akten dein KI-Team in den letzten 12 Wochen abgegeben hat.", ("s", "m", "w"), "m",
           variants=V_TIME),
    Widget("wissen_umfang", "Wissen nach Datenbank", "Diagramme", "book",
           "Dokumente je Wissensdatenbank.", ("s", "m", "l"), "s", variants=V_HBARS),
    Widget("radar_trend", "KI-Radar: neue Meldungen", "Diagramme", "pulse",
           "Neue Meldungen des KI-Radars je Tag, wichtige hervorgehoben.", ("s", "m", "w"), "m", feature="radar",
           variants=V_TIME),
    Widget("kennzahlen", "Kennzahlen mit Verlauf", "Diagramme", "trend",
           "Die wichtigsten Zahlen auf einen Blick – Nachrichten, Akten, Radar-Meldungen, Kosten – jeweils mit "
           "Mini-Verlauf und Vergleich zum Zeitraum davor.", ("s", "m", "w"), "m", since=2, variants=V_KPI),
    # Arbeiten
    Widget("begruessung", "Begrüßung & Frage", "Arbeiten", "sunrise",
           "Begrüßung, Eingabefeld für Fragen und Aufträge, Status des Rechners.", ("m", "w"), "w"),
    Widget("team", "Dein KI-Team", "Arbeiten", "users", "Deine KI-Mitarbeiter mit dem, woran sie gerade arbeiten.",
           ("m", "w", "xl"), "w"),
    Widget("akten", "Neueste Akten", "Arbeiten", "folder", "Was dein Team zuletzt abgegeben hat.", ("m", "l"), "m"),
    Widget("im_blick", "Im Blick", "Arbeiten", "eye", "Personen und Firmen, die dein Team beobachtet.", ("s", "m", "l"),
           "m"),
    Widget("projekte", "Angeheftete Projekte", "Arbeiten", "code", "Projekte von Kai mit Vorschau.", ("m", "w"), "w"),
    Widget("leitstand", "Läuft gerade", "Arbeiten", "pulse",
           "Alles, was im Hintergrund arbeitet, mit Fortschritt – live.", ("s", "m", "l"), "m"),
    Widget("meine_aufgaben", "Meine Aufgaben", "Arbeiten", "tasks", "Deine offenen Aufgaben, Fälliges zuerst.",
           ("s", "m", "l"), "s"),
    Widget("adventskalender", "Adventskalender", "Arbeiten", "gift", "Das Türchen von heute und wie viele schon offen sind.", ("s", "m"), "m",
           feature="weihnachten", since=6),
    Widget("module", "Alles in Ægis", "Arbeiten", "spark", "Alle Bereiche als Kacheln.", ("w", "xl"), "w"),
]
BY_ID: dict[str, Widget] = {w.id: w for w in CATALOG}
CATALOG_VERSION = 6
# Widgets that come (back) onto existing start pages once: widget, size, up to which saved catalog version. Whoever takes
# one off again saves the page with the newer version – it then stays away. The radar widget got lost when the page was
# saved while the radar was off. The knowledge net is new.
BROUGHT_BACK = (("radar_trend", "m", 3), ("wissensnetz", "l", 4), ("adventskalender", "m", 5))

# Vorlagen: (Widget, Größe)
PRESETS: dict[str, dict] = {
    "klassisch": {"label": "Klassisch", "description": "Wie bisher: Begrüßung, Team, Akten, Im Blick, alle Bereiche.",
                  "items": [("begruessung", "w"), ("team", "w"), ("projekte", "w"), ("akten", "m"), ("im_blick", "m"),
                            ("module", "w")]},
    "kommandozentrale": {"label": "Kommandozentrale",
                         "description": "3D vorn: KI-Gehirn, Team-Orbit, Ægis-Netz, Kosten und was gerade läuft.",
                         "items": [("begruessung", "w"), ("ki_gehirn", "l"), ("team_orbit", "m"), ("leitstand", "m"),
                                   ("kosten_3d", "m"), ("netz_3d", "m"), ("wissen_galaxie", "m"),
                                   ("akten", "m"), ("module", "w")]},
    "zahlen": {"label": "Zahlen & Diagramme", "description": "Kosten, Aufgaben, Aktivität, Akten und Wissen im Blick.",
               "items": [("begruessung", "w"), ("kennzahlen", "w"), ("kosten_verlauf", "m"), ("kosten_anbieter", "s"),
                         ("aufgaben_status", "s"), ("aktivitaet", "m"), ("akten_verlauf", "m"), ("wissen_umfang", "s"),
                         ("meine_aufgaben", "s"), ("radar_trend", "w")]},
}
DEFAULT = [("begruessung", "w"), ("adventskalender", "m"), ("wissensnetz", "l"), ("ki_gehirn", "l"), ("team_orbit", "m"), ("leitstand", "m"), ("radar_trend", "m"),
           ("team", "w"),
           ("projekte", "w"), ("akten", "m"), ("im_blick", "m"), ("module", "w")]


class DashboardError(ValueError):
    pass


# --- Katalog & Layout ---------------------------------------------------------------------------------------------
def _features(core: "Core", user: dict) -> dict:
    from .navigation import features

    return features(core, user)


def allowed(core: "Core", user: dict, widget: Widget, feats: dict | None = None) -> bool:
    if widget.admin and user.get("role") != "admin":
        return False
    if widget.feature and not (feats if feats is not None else _features(core, user)).get(widget.feature):
        return False
    return True


def catalog(core: "Core", user: dict) -> list[dict]:
    feats = _features(core, user)
    return [{**asdict(w), "sizes": list(w.sizes), "variants": [{"key": k, "label": v} for k, v in w.variants]}
            for w in CATALOG if allowed(core, user, w, feats)]


def _item(widget: str, size: str) -> dict:
    return {"id": secrets.token_hex(4), "widget": widget, "size": size}


def _from_pairs(core: "Core", user: dict, pairs: list[tuple[str, str]]) -> list[dict]:
    feats = _features(core, user)
    return [_item(w, s) for w, s in pairs if w in BY_ID and allowed(core, user, BY_ID[w], feats)]


def _clean(core: "Core", user: dict, items: list, limit: bool = True) -> list[dict]:
    if not isinstance(items, list):
        raise DashboardError("Das Layout ist eine Liste von Widgets.")
    if limit and len(items) > MAX_WIDGETS:
        raise DashboardError(f"Höchstens {MAX_WIDGETS} Widgets auf der Startseite.")
    feats = _features(core, user)
    out, seen = [], set()
    for raw in items:
        if not isinstance(raw, dict):
            continue
        widget = BY_ID.get(str(raw.get("widget") or ""))
        if widget is None or not allowed(core, user, widget, feats):
            continue
        size = str(raw.get("size") or widget.default_size)
        if size not in widget.sizes:
            size = widget.default_size
        item_id = str(raw.get("id") or "")
        if not re.fullmatch(r"[a-z0-9]{4,16}", item_id) or item_id in seen:
            item_id = secrets.token_hex(4)
        seen.add(item_id)
        entry = {"id": item_id, "widget": widget.id, "size": size}
        entry.update(_look(widget, raw))
        out.append(entry)
    return out


def _saved(core: "Core", user: dict) -> tuple[list, int] | None:
    """The stored page (as is, including widgets that are switched off right now) and its catalog version."""
    row = core.db.one("SELECT layout, known FROM start_layouts WHERE user_id = ?", (user["id"],))
    if row is None:
        return None
    try:
        items = json.loads(row["layout"] or "[]")
    except ValueError:
        return None
    if not isinstance(items, list):
        return None
    known = int(row["known"] or 0)
    present = {i.get("widget") for i in items if isinstance(i, dict)}
    for widget, size, until in BROUGHT_BACK:
        if items and known <= until and widget not in present:  # a page emptied on purpose stays empty
            # a fixed id: the same widget on every request until the page is saved
            items.append({"id": f"neu{until}{widget.replace('_', '')}"[:16], "widget": widget, "size": size})
    return items, known


def _hidden(core: "Core", user: dict) -> list[dict]:
    """Widgets of the stored page whose area is off right now (e.g. the AI radar): they keep their place."""
    feats = _features(core, user)
    saved = _saved(core, user)
    return [i for i in (saved[0] if saved else []) if isinstance(i, dict) and i.get("widget") in BY_ID
            and not allowed(core, user, BY_ID[i["widget"]], feats)]


def _look(widget: Widget, raw: dict) -> dict:
    """Darstellung eines Widgets: Diagrammart, Farbe, Symbol – nur gültige Werte, Standardwerte entfallen."""
    look = {}
    variant = str(raw.get("variant") or "")
    if widget.variants and variant in {k for k, _ in widget.variants} and variant != widget.variants[0][0]:
        look["variant"] = variant
    color = str(raw.get("color") or "")
    if widget.variants and color in WIDGET_COLORS and color != "auto":
        look["color"] = color
    ico = str(raw.get("icon") or "")
    if ico in WIDGET_ICONS and ico != widget.icon:
        look["icon"] = ico
    return look


def layout(core: "Core", user: dict) -> dict:
    saved = _saved(core, user)
    custom = saved is not None
    if saved is not None:
        items, known = _clean(core, user, saved[0], limit=False), saved[1]
    else:
        items, known = _from_pairs(core, user, DEFAULT), CATALOG_VERSION
    cat = catalog(core, user)
    for entry in cat:
        entry["new"] = entry["since"] > known
    return {"items": items, "custom": custom, "catalog": cat, "categories": CATEGORIES,
            "sizes": {k: {"cols": c, "rows": r, "label": SIZE_LABELS[k]} for k, (c, r) in SIZES.items()},
            "presets": [{"key": k, "label": p["label"], "description": p["description"]} for k, p in PRESETS.items()],
            "colors": [{"key": k, "label": v} for k, v in WIDGET_COLORS.items()], "icons": list(WIDGET_ICONS),
            "new_count": sum(1 for e in cat if e["new"])}


def save(core: "Core", user: dict, items: list) -> dict:
    clean = _clean(core, user, items)
    clean += _hidden(core, user)[:MAX_WIDGETS]  # switched off for now, not taken off the page
    core.db.x("INSERT INTO start_layouts(user_id, layout, known, updated_at) VALUES(?,?,?,?) ON CONFLICT(user_id) DO "
              "UPDATE SET layout = excluded.layout, known = excluded.known, updated_at = excluded.updated_at",
              (user["id"], json.dumps(clean), CATALOG_VERSION, now()))
    return layout(core, user)


def apply_preset(core: "Core", user: dict, key: str) -> dict:
    preset = PRESETS.get(key)
    if not preset:
        raise DashboardError(f"Vorlage „{key}“ gibt es nicht. Vorlagen: {', '.join(PRESETS)}.")
    return save(core, user, _from_pairs(core, user, preset["items"]))


def add(core: "Core", user: dict, widget_id: str, size: str = "", position: int | None = None) -> dict:
    widget = BY_ID.get(widget_id)
    if widget is None or not allowed(core, user, widget):
        raise DashboardError(f"Widget „{widget_id}“ gibt es nicht (oder nicht für dich).")
    items = layout(core, user)["items"]
    entry = _item(widget.id, size if size in widget.sizes else widget.default_size)
    items.insert(len(items) if position is None else max(0, min(position, len(items))), entry)
    return save(core, user, items)


def remove(core: "Core", user: dict, widget_or_id: str) -> dict:
    items = layout(core, user)["items"]
    keep = [i for i in items if i["id"] != widget_or_id and i["widget"] != widget_or_id]
    if len(keep) == len(items):
        raise DashboardError("Dieses Widget steht nicht auf der Startseite.")
    return save(core, user, keep)


def set_look(core: "Core", user: dict, widget_or_id: str, variant: str | None = None, color: str | None = None,
             icon: str | None = None) -> dict:
    """Diagrammart, Farbe oder Symbol eines Widgets auf der Startseite ändern (Chat, Telegram, Oberfläche)."""
    items = layout(core, user)["items"]
    hit = next((i for i in items if i["id"] == widget_or_id or i["widget"] == widget_or_id), None)
    if hit is None:
        raise DashboardError("Dieses Widget steht nicht auf der Startseite.")
    widget = BY_ID[hit["widget"]]
    if variant is not None:
        key = _pick(variant, dict(widget.variants))
        if key is None:
            raise DashboardError(f"„{widget.title}“ hat keine Diagrammart „{variant}“." + (
                f" Möglich: {', '.join(v for _, v in widget.variants)}." if widget.variants else ""))
        hit["variant"] = key
    if color is not None:
        if not widget.variants:
            raise DashboardError(f"„{widget.title}“ ist kein Diagramm – die Farbe kommt von der Farbwelt.")
        key = _pick(color, WIDGET_COLORS)
        if key is None:
            raise DashboardError(f"Farbe „{color}“ gibt es nicht. Farben: {', '.join(WIDGET_COLORS.values())}.")
        hit["color"] = key
    if icon is not None:
        if icon not in WIDGET_ICONS:
            raise DashboardError(f"Symbol „{icon}“ gibt es nicht. Symbole: {', '.join(WIDGET_ICONS)}.")
        hit["icon"] = icon
    return save(core, user, items)


def _pick(text: str, options: dict[str, str]) -> str | None:
    """„Halbring“, „halbring“, „Polarlicht“ → Kennung."""
    want = (text or "").strip().lower()
    for key, label in options.items():
        if want in (key, label.lower()):
            return key
    return next((k for k, v in options.items() if want and (want in v.lower() or want in k)), None)


def reset(core: "Core", user: dict) -> dict:
    core.db.x("DELETE FROM start_layouts WHERE user_id = ?", (user["id"],))
    return layout(core, user)


def find_widget(text: str) -> Widget | None:
    """„KI-Gehirn“, „gehirn“, „kosten 3d“ → Widget (für Chat und Telegram)."""
    want = re.sub(r"[^a-z0-9äöü]+", " ", (text or "").lower()).strip()
    if not want:
        return None
    if want.replace(" ", "_") in BY_ID:
        return BY_ID[want.replace(" ", "_")]
    words = want.split()
    scored = []
    for w in CATALOG:
        hay = f"{w.id.replace('_', ' ')} {w.title.lower()}"
        score = sum(1 for word in words if word in hay)
        if score:
            scored.append((score, -len(w.title), w))
    return max(scored, key=lambda s: (s[0], s[1]))[2] if scored else None


def as_text(data: dict) -> str:
    titles = {w.id: w.title for w in CATALOG}
    lines = ["Deine Startseite:" if data["custom"] else "Deine Startseite (Standard):"]
    lines += [f"{n}. {titles.get(i['widget'], i['widget'])} – {SIZE_LABELS[i['size']]}"
              for n, i in enumerate(data["items"], 1)]
    lines.append("\nVorlagen: " + ", ".join(f"{p['label']} ({p['key']})" for p in data["presets"]))
    lines.append("Ändern: im Chat („Setz das KI-Gehirn auf meine Startseite“) oder in Ægis über „Startseite gestalten“.")
    return "\n".join(lines)


# --- Daten der Widgets -----------------------------------------------------------------------------------------------
def _days(n: int) -> list[str]:
    today = date.today()
    return [(today - timedelta(days=n - 1 - i)).isoformat() for i in range(n)]


_BRAIN_CACHE: dict[int, tuple[tuple, tuple[dict, dict, list]]] = {}
_CODE_HINT = re.compile(r"```|\bdef \w+\(|\bfunction\b|=>|\bclass \w+|<\w+[^>]*>|\bimport \w+|;\s*$", re.M)


AREA_LABELS = {"code": "Code", "werkzeuge": "Werkzeuge", "osint": "OSINT & Recherche", "sprache": "Sprache & Charakter",
               "wissen": "Wissen", "regeln": "Regeln & Sicherheit", "allgemein": "Allgemein"}
_OSINT_HINT = re.compile(r"osint|recherche|personen(?:suche|prüfung)|spuren", re.I)
BRAIN_SAMPLE = 4000  # so viele Beispiele je Datensatz werden gelesen; der Rest wird hochgerechnet


def dataset_area(row: dict) -> str:
    """Thema eines ganzen Datensatzes – OSINT-Datensätze (Vorlage „OSINT“, Hugging-Face-Gruppe OSINT/Recherche oder
    so benannt) bilden einen eigenen Bereich im KI-Gehirn. Vorher landeten ihre Werkzeug-Abläufe unter „Werkzeuge“ und
    der Rest unter „Allgemein“ – OSINT tauchte nirgends auf (2026-12-08)."""
    try:
        sources = json.loads(row.get("sources") or "{}")
    except (ValueError, TypeError):
        sources = {}
    sources = sources if isinstance(sources, dict) else {}
    vorlage = sources.get("vorlage") if isinstance(sources.get("vorlage"), dict) else {}
    if str(vorlage.get("key") or "").startswith("osint"):
        return "osint"
    hf = sources.get("huggingface") if isinstance(sources.get("huggingface"), dict) else {}
    try:
        from .finetune import hub

        group = next((e.get("gruppe") for e in hub.EMPFEHLUNGEN if e.get("id") == hf.get("dataset")), "") if hf else ""
    except Exception:  # noqa: BLE001
        group = ""
    if group in ("osint", "recherche"):
        return "osint"
    if _OSINT_HINT.search(f"{row.get('name') or ''} {row.get('description') or ''}"):
        return "osint"
    return ""


def _advent(core: "Core", user: dict) -> dict:
    from .weihnachten import kalender

    state = kalender.status(core, user)
    return {**state, "next": kalender.next_door(core, user)}


def _brain_areas(core: "Core") -> tuple[dict, dict, list[dict]]:
    """Beispiele je Bereich (und davon trainiert) plus je Datensatz. Teuer bei großen Datensätzen (jeder Text wird nach
    Code durchsucht) – deshalb nur neu gezählt, wenn sich Datensätze, Beispiele oder fertige Trainings geändert haben.
    Vorher las die Startseite alle 15 Sekunden jedes Beispiel (2026-11-28).

    Seit 0.68.0 zählt jeder Datensatz ganz: Bis 0.64 las Ægis höchstens 4.000 Beispiele je Datensatz, ein OSINT-
    Datensatz mit 9.000 Beispielen erschien darum nicht einmal halb."""
    done_sets = {r["dataset_id"] for r in core.db.q("SELECT DISTINCT dataset_id FROM ft_jobs WHERE status = 'fertig'")}
    datasets = core.db.q("SELECT id, name, kind, description, sources, updated_at FROM ft_datasets ORDER BY id")
    counts = {c["dataset_id"]: c for c in core.db.q("SELECT dataset_id, count(*) AS n, max(id) AS last FROM ft_examples "
                                                     "GROUP BY dataset_id ORDER BY dataset_id")}
    key = (tuple((d["id"], d["kind"], d["updated_at"]) for d in datasets),
           tuple((k, c["n"], c["last"]) for k, c in sorted(counts.items())), tuple(sorted(done_sets)),
           int(time.time() // 600))  # bearbeitete Beispiele spätestens nach zehn Minuten
    cached = _BRAIN_CACHE.get(id(core))
    if cached and cached[0] == key:
        return dict(cached[1][0]), dict(cached[1][1]), [dict(d) for d in cached[1][2]]
    areas = dict.fromkeys(AREA_LABELS, 0)
    trained = dict.fromkeys(areas, 0)
    kind_area = {"charakter": "sprache", "schreibstil": "sprache", "wissen": "wissen", "richtlinien": "regeln",
                 "frei": "allgemein"}
    per_set = []
    for ds in datasets:
        total = int((counts.get(ds["id"]) or {}).get("n") or 0)
        theme = dataset_area(ds)
        mine = dict.fromkeys(areas, 0)
        if theme and total:
            mine[theme] = total  # ganzer Datensatz in seinen Bereich – ohne jeden Text zu lesen
        elif total:
            base = kind_area.get(ds["kind"], "allgemein")
            seen = dict.fromkeys(areas, 0)
            rows = core.db.q("SELECT prompt, response, extra FROM ft_examples WHERE dataset_id = ? LIMIT ?",
                             (ds["id"], BRAIN_SAMPLE))
            for ex in rows:
                if ex["extra"] and ex["extra"] not in ("{}", "[]"):
                    area = "werkzeuge"
                elif _CODE_HINT.search(ex["response"] or "") or _CODE_HINT.search(ex["prompt"] or ""):
                    area = "code"
                else:
                    area = base
                seen[area] += 1
            factor = total / max(1, len(rows))
            for area, n in seen.items():
                mine[area] = round(n * factor)
            drift = total - sum(mine.values())  # Rundung: die Summe stimmt immer mit der Zahl der Beispiele überein
            if drift:
                mine[max(mine, key=mine.get)] += drift
        for area, n in mine.items():
            areas[area] += n
            if ds["id"] in done_sets:
                trained[area] += n
        main_area = max(mine, key=mine.get) if total else (theme or kind_area.get(ds["kind"], "allgemein"))
        per_set.append({"id": ds["id"], "name": ds["name"], "examples": total, "area": main_area,
                        "trained": ds["id"] in done_sets})
    per_set.sort(key=lambda d: -d["examples"])
    _BRAIN_CACHE[id(core)] = (key, (dict(areas), dict(trained), [dict(d) for d in per_set]))
    return areas, trained, per_set


def _brain_devices(core: "Core") -> dict | None:
    """Steckt das neueste Training jedes Modells auch auf diesem Rechner? Für die Zeile unter dem KI-Gehirn – damit man
    sieht, ob ein Modell auf dem anderen Rechner noch auf dem alten Stand ist."""
    finetune = getattr(core, "finetune", None)
    if finetune is None:
        return None
    try:
        status = finetune.training_status()
    except Exception:  # noqa: BLE001
        return None
    if not status:
        return None
    missing = [t for t in status if not t["here"]]
    return {"total": len(status), "here": len(status) - len(missing), "on_pi": sum(1 for t in status if t.get("on_pi")),
            "missing": [{"model": t["model"], "name": t["name"], "status": t["status"], "progress": t.get("progress"),
                         "trained_on": t.get("trained_on") or ""} for t in missing][:6],
            "device": finetune.node_label()}


def _brain(core: "Core", user: dict) -> dict:
    """KI-Gehirn: Was die lokalen Modelle gelernt haben – je Bereich, aus den Feintuning-Datensätzen und -Trainings.

    Bereiche: Code (Beispiele mit Code), Werkzeuge (Werkzeug-Abläufe), OSINT & Recherche (ganze OSINT-Datensätze),
    Sprache & Charakter (Charakter, Schreibstil), Wissen, Regeln & Sicherheit, Allgemein. Die Zahl der Neuronen wächst
    mit dem Basismodell und den trainierten Beispielen; läuft ein Training, feuert das Netz und die neuen Neuronen
    wachsen sichtbar nach."""
    areas, trained, per_set = _brain_areas(core)
    jobs = core.db.q("SELECT id, name, base_key, status, progress, params, model_name, finished_at FROM ft_jobs "
                     "ORDER BY created_at DESC LIMIT 40")
    running = next((j for j in jobs if j["status"] == "laeuft"), None)
    progress = None
    if running:
        try:
            prog = json.loads(running["progress"] or "{}")
            iters = prog.get("iters") or json.loads(running["params"] or "{}").get("iters") or 0
            progress = round(100 * (prog.get("iteration") or 0) / iters, 1) if iters else 0.0
        except (ValueError, TypeError):
            progress = 0.0
    model = core.get("local_model") or ""
    source = model or (jobs[0]["base_key"] if jobs else "")
    match = re.search(r"(\d+(?:\.\d+)?)\s*b\b", source.lower().replace(":", " ").replace("-", " "))
    params_b = float(match.group(1)) if match else 0.0
    finished = [j for j in jobs if j["status"] == "fertig"]
    total_trained = sum(trained.values())
    import math

    neurons = int(min(900, 90 + 90 * math.log2(1 + params_b) + 60 * math.log2(1 + total_trained / 20)))
    return {
        "model": model, "model_label": _local_label(core, model), "params_b": params_b, "neurons": neurons,
        "trainings": len(finished),
        "last_training": finished[0]["finished_at"] if finished else None,
        "training": {"name": running["name"], "progress": progress} if running else None,
        "areas": [{"key": k, "label": AREA_LABELS[k], "examples": areas[k], "trained": trained[k]} for k in areas],
        "datasets": per_set[:12],
        "devices": _brain_devices(core),
        "mode": core.get("ai_mode"),
    }


def _team_orbit(core: "Core", user: dict) -> dict:
    from .team.avatars import main_color
    from .team.service import team

    svc = team(core)
    out = []
    for agent in svc.list_agents():
        current = None
        row = core.db.one("SELECT status, kind, target FROM team_tasks WHERE agent_id = ? AND status IN "
                          "('laeuft','wartet') ORDER BY created_at DESC LIMIT 1", (agent["id"],))
        if row:
            current = {"status": row["status"], "target": row["target"]}
        status = "pausiert" if not agent.get("enabled") else ("arbeitet" if current and current["status"] == "laeuft"
                                                              else "wartet" if current else "bereit")
        out.append({"id": agent["id"], "name": agent["name"], "role": agent.get("role") or "",
                    "color": main_color(agent.get("avatar") or {}),
                    "status": status, "doing": current["target"] if current else ""})
    return {"agents": out}


def _usage(core: "Core", user: dict) -> dict:
    from . import usage

    data = usage.shared_summary(core, days=30)  # auf Mac und PC vom Pi gerechnet – überall dieselben Beträge
    grid: dict[str, dict[str, float]] = data.get("provider_days") or {}
    from .llm import PROVIDER_LABELS

    providers = sorted((p for p in grid if p not in usage.FREE), key=lambda p: -sum(grid[p].values()))
    return {"series": data["series"], "total_eur": data["total_eur"], "budget_eur": data["budget_eur"],
            "budget_percent": data["budget_percent"], "forecast_eur": data["forecast_eur"],
            "providers": [{"key": p["key"], "label": p["label"], "eur": p["eur"]} for p in data["providers"]
                          if not p["local"]],
            "landscape": {"days": _days(14), "rows": [{"key": p, "label": PROVIDER_LABELS.get(p, p),
                                                        "values": [round(grid[p].get(d, 0.0), 4) for d in _days(14)]}
                                                       for p in providers[:5]]}}


def _galaxy(core: "Core", user: dict) -> dict:
    if core.kb is None:
        return {"bases": []}
    bases = []
    for kb in core.kb.list_for(user):
        bases.append({"id": kb["id"], "name": kb["name"], "documents": kb.get("documents") or 0,
                      "chunks": kb.get("chunks") or 0, "pending": kb.get("pending") or 0})
    return {"bases": bases}


def _network(core: "Core", user: dict) -> dict:
    devices = []
    for d in core.db.q("SELECT name, last_seen, revoked FROM sync_devices WHERE revoked = 0 ORDER BY created_at") \
            if core.sync.enabled() else []:
        devices.append({"name": d["name"], "kind": "geraet",
                        "online": bool(d["last_seen"] and now() - d["last_seen"] < 180)})
    for host in core.db.q("SELECT name, kind FROM local_hosts ORDER BY created_at"):
        devices.append({"name": host["name"], "kind": "rechner", "online": None})
    from .llm import PROVIDER_LABELS

    clouds = [PROVIDER_LABELS[p] for p in ("mistral", "openai", "anthropic") if core.get(f"{p}_api_key")]
    linked = core.db.val("SELECT count(*) FROM users WHERE telegram_chat_id IS NOT NULL") or 0
    return {"hub": core.get("company_name") or "Ægis", "devices": devices, "clouds": clouds,
            "telegram": bool(core.get("telegram_bot_token")) and linked > 0, "mode": core.get("ai_mode")}


def _site(core: "Core", user: dict) -> dict:
    """„Adresse in 3D“: das zuletzt gebaute Modell einer frei eingegebenen Adresse (aegis/adresse3d.py) – nicht mehr
    der Firmensitz aus der letzten Firmenprüfung (2026-12-09)."""
    from . import adresse3d

    return adresse3d.widget_data(core, user)


def _cams(core: "Core", user: dict) -> dict:
    """„Lieblingskameras“: gemerkte Verkehrskameras (aegis/verkehrskameras.py), Bilder holt das Widget selbst."""
    from . import verkehrskameras

    return verkehrskameras.widget_data(core, user)


def _tasks(core: "Core", user: dict) -> dict:
    from . import todos as todo_service

    rows = todo_service.list_todos(core, user, "meine")
    counts = {"offen": 0, "in_arbeit": 0, "erledigt": 0}
    for t in rows:
        counts[t["status"]] = counts.get(t["status"], 0) + 1
    soon = sorted((t for t in rows if t["status"] != "erledigt"),
                  key=lambda t: (t["due_date"] is None, t["due_date"] or "", t["priority"] != "hoch"))
    return {"counts": counts, "open": [{"id": t["id"], "title": t["title"], "due": t["due_date"],
                                        "priority": t["priority"]} for t in soon[:8]]}


def _activity(core: "Core", user: dict) -> dict:
    days = _days(16 * 7)
    start = datetime.fromisoformat(days[0]).timestamp()
    counts = dict.fromkeys(days, 0)
    for r in core.db.q("SELECT m.created_at FROM messages m JOIN conversations c ON c.id = m.conversation_id "
                       "WHERE c.user_id = ? AND m.role = 'user' AND m.created_at >= ?", (user["id"], start)):
        day = date.fromtimestamp(r["created_at"]).isoformat()
        if day in counts:
            counts[day] += 1
    return {"days": [{"day": d, "count": c} for d, c in counts.items()]}


def _akten(core: "Core", user: dict) -> dict:
    start = date.today() - timedelta(days=date.today().weekday() + 7 * 11)
    weeks = [(start + timedelta(days=7 * i)) for i in range(12)]
    counts = [0] * 12
    admin = user.get("role") == "admin"
    for r in core.db.q("SELECT created_at FROM team_akten WHERE created_at >= ?" + ("" if admin else " AND user_id = ?"),
                       (datetime.combine(start, datetime.min.time()).timestamp(),) + (() if admin else (user["id"],))):
        index = (date.fromtimestamp(r["created_at"]) - start).days // 7
        if 0 <= index < 12:
            counts[index] += 1
    return {"weeks": [{"week": w.isoformat(), "count": c} for w, c in zip(weeks, counts)]}


def _radar(core: "Core", user: dict) -> dict:
    days = _days(14)
    start = datetime.fromisoformat(days[0]).timestamp()
    out = {d: {"all": 0, "important": 0} for d in days}
    for r in core.db.q("SELECT found_at, priority FROM radar_items WHERE found_at >= ?", (start,)):
        day = date.fromtimestamp(r["found_at"]).isoformat()
        if day in out:
            out[day]["all"] += 1
            if r["priority"] in ("hoch", "kritisch"):
                out[day]["important"] += 1
    return {"days": [{"day": d, **v} for d, v in out.items()]}


def _kpis(core: "Core", user: dict) -> dict:
    """Kennzahlen mit Verlauf: je Kennzahl die letzten 14 Tage (Akten: 12 Wochen) und der Vergleich zum Zeitraum davor."""
    feats = _features(core, user)

    def metric(key, label, unit, series, money=False, span=7, sub="letzte 7 Tage", compare="zu den 7 Tagen davor"):
        values = [float(v) for v in series]
        last, before = sum(values[-span:]), sum(values[-2 * span:-span])
        change = None if not before else round((last - before) / before * 100)
        return {"key": key, "label": label, "unit": unit, "values": values, "total": round(last, 2),
                "change": change, "money": money, "sub": sub, "compare": compare}

    out = [metric("nachrichten", "Nachrichten", "", [d["count"] for d in _activity(core, user)["days"][-14:]])]
    out.append(metric("akten", "Akten", "", [w["count"] for w in _akten(core, user)["weeks"]], span=4,
                      sub="letzte 4 Wochen", compare="zu den 4 Wochen davor"))
    if feats.get("radar"):
        out.append(metric("radar", "Radar-Meldungen", "", [d["all"] for d in _radar(core, user)["days"]]))
    if user.get("role") == "admin":
        try:
            series = _usage(core, user).get("series") or []
            out.append(metric("kosten", "KI-Kosten", "€", [d.get("eur") or 0 for d in series[-14:]], money=True))
        except Exception:  # Verbrauch nicht verfügbar – die anderen Kennzahlen bleiben
            log.debug("Kennzahl Kosten nicht verfügbar", exc_info=True)
    return {"metrics": out}


def _running(core: "Core", user: dict) -> dict:
    from . import progress

    groups = [g for g in progress.collect(core, user) if g["items"]]
    return {"groups": groups, "count": sum(len(g["items"]) for g in groups)}


def _knowledge_net(core: "Core", user: dict) -> dict:
    from .netz import graph

    return graph.widget(core, user)


PROVIDERS: dict[str, Callable[["Core", dict], dict]] = {
    "ki_gehirn": _brain, "team_orbit": _team_orbit, "kosten_3d": _usage, "kosten_verlauf": _usage,
    "kosten_anbieter": _usage, "wissen_galaxie": _galaxy, "wissen_umfang": _galaxy, "netz_3d": _network,
    "firmensitz_3d": _site, "aufgaben_status": _tasks, "meine_aufgaben": _tasks, "aktivitaet": _activity,
    "akten_verlauf": _akten, "radar_trend": _radar, "leitstand": _running, "kennzahlen": _kpis,
    "lieblingskameras": _cams, "wissensnetz": _knowledge_net, "adventskalender": _advent,
}


def data(core: "Core", user: dict, kinds: list[str]) -> dict:
    """Daten für die gewünschten Widget-Arten. Gleiche Quellen werden nur einmal berechnet."""
    feats = _features(core, user)
    cache: dict[Callable, dict] = {}
    out = {}
    for kind in dict.fromkeys(kinds):
        widget = BY_ID.get(kind)
        fn = PROVIDERS.get(kind)
        if widget is None or fn is None or not allowed(core, user, widget, feats):
            continue
        if fn not in cache:
            try:
                cache[fn] = fn(core, user)
            except Exception:  # noqa: BLE001 – ein Widget darf die Startseite nicht verhindern
                log.exception("Startseiten-Widget %s", kind)
                cache[fn] = {"error": "Die Daten ließen sich gerade nicht laden."}
        out[kind] = cache[fn]
    return out


def _local_label(core, model: str) -> str:
    """Anzeigename des lokalen Modells (eigene Exemplare heißen, wie der Nutzer sie genannt hat)."""
    if not model:
        return ""
    from .localai.models import display

    return display(core, model)
