"""Farbwelten: Akzentfarbe, Verlauf, Hintergrundlichter und Diagrammfarben der ganzen Oberfläche (2026-12-08).

Jeder Nutzer wählt eine Farbwelt (Profil →
Anzeige oder „Startseite gestalten“ → Farben); gespeichert in ``ui_prefs`` – gleicht sich wie alle Tabellen zwischen
Mac, PC und Pi ab, Ægis sieht also auf jedem Gerät gleich aus. Die Farbwerte (hell und dunkel, jeweils auf
Lesbarkeit geprüft) stehen in ``aegis/web/js/farben.js``; hier nur Kennung, Name und Kurzbeschreibung.
"""
from __future__ import annotations

from typing import TYPE_CHECKING

from .db import now

if TYPE_CHECKING:
    from .core import Core

DEFAULT = "aegis"
# Kennung → (Name, Beschreibung)
WORLDS: dict[str, tuple[str, str]] = {
    "aegis": ("Ægis", "Blau bis Violett – die Standardfarben"),
    "ozean": ("Ozean", "Türkis und tiefes Blau"),
    "smaragd": ("Smaragd", "Frisches Grün mit Petrol"),
    "glut": ("Glut", "Orange und Rot wie ein Sonnenuntergang"),
    "amethyst": ("Amethyst", "Violett und Indigo"),
    "rose": ("Rosé", "Pink und Beere"),
    "gold": ("Gold", "Warmes Gold und Bernstein"),
    "polar": ("Polarlicht", "Mint, Himmelblau und Lila"),
    "graphit": ("Graphit", "Zurückhaltend in Grautönen"),
}


class FarbweltError(ValueError):
    pass


def get(core: "Core", user: dict) -> str:
    row = core.db.one("SELECT farbwelt FROM ui_prefs WHERE user_id = ?", (user["id"],))
    key = row["farbwelt"] if row else DEFAULT
    return key if key in WORLDS else DEFAULT


def find(text: str) -> str | None:
    want = (text or "").strip().lower()
    for key, (label, _) in WORLDS.items():
        if want in (key, label.lower()):
            return key
    return next((k for k, (label, _) in WORLDS.items() if want and (want in label.lower() or want in k)), None)


def set_world(core: "Core", user: dict, key: str) -> str:
    found = find(key)
    if found is None:
        raise FarbweltError(f"Farbwelt „{key}“ gibt es nicht. Farbwelten: {', '.join(n for n, _ in WORLDS.values())}.")
    core.db.x("INSERT INTO ui_prefs(user_id, farbwelt, updated_at) VALUES(?,?,?) ON CONFLICT(user_id) DO UPDATE "
              "SET farbwelt = excluded.farbwelt, updated_at = excluded.updated_at", (user["id"], found, now()))
    return found


def listing(core: "Core", user: dict) -> dict:
    current = get(core, user)
    return {"current": current, "worlds": [{"key": k, "label": n, "description": d, "current": k == current}
                                           for k, (n, d) in WORLDS.items()]}


def as_text(data: dict) -> str:
    lines = ["Farbwelten (die aktuelle mit ●):"]
    lines += [f"{'●' if w['current'] else '○'} {w['label']} – {w['description']}" for w in data["worlds"]]
    lines.append("Ändern: „Stell die Farbwelt auf Smaragd“ oder in Ægis unter Profil → Anzeige.")
    return "\n".join(lines)
