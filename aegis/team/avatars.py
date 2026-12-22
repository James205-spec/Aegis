"""Avatare der KI-Mitarbeiter: eine gezeichnete Figur aus wenigen Bausteinen – oder ein eigenes Bild.

Die Figur zeichnet die Oberfläche selbst (aegis/web/js/avatar.js); hier wird nur geprüft, dass nichts anderes als die
erlaubten Bausteine und Farben gespeichert wird. Eigene Bilder kommen als kleine data:-URL (PNG/JPEG/WebP, die
Oberfläche verkleinert sie vorher auf 256 px)."""
from __future__ import annotations

import base64
import random
import re

HAIR = ("kurz", "seite", "bob", "lang", "dutt", "locken", "zopf", "glatze")
ACCESSORIES = ("keins", "brille", "rundbrille", "headset", "kopfhoerer", "lupe", "stift", "ohrring")
EXPRESSIONS = ("freundlich", "laecheln", "fokussiert", "ernst", "zwinkern")
SKIN = ("#f6d7bf", "#efc19c", "#d9a077", "#b77b52", "#8d5a3b", "#5f3b26")
HAIR_COLORS = ("#1d1a19", "#3d2a22", "#6b4430", "#a8743f", "#d8b56c", "#e4dfd5", "#b4472c", "#4f5fa8")
BACKGROUNDS = ("ozean", "violett", "minze", "sonne", "nacht", "koralle", "wald", "eis", "matrix", "terminal", "neon",
               "glut")
# Charaktere: ausgearbeitete Figuren (aegis/web/js/avatar-chars.js) statt des Baukastens
CHARACTERS = ("hacker", "coder", "analystin", "assistenz", "scout", "redaktion", "waechter", "strategin")
# Maskottchen (seit 0.82.0): weiche, runde Figuren mit Gesicht,
# die zeigen, was sie gerade tun – gezeichnet in aegis/web/js/mascots.js. Farbe = Hintergrund.
MASCOTS = ("wolke", "tropfen", "funke", "kiesel", "qualle", "geist", "wuerfel", "mond", "planet")
# Welches Maskottchen passt zu welchem Charakter (Darstellung „Maskottchen“ für ältere Avatare)
CHARACTER_MASCOT = {"hacker": "geist", "coder": "kiesel", "analystin": "qualle", "assistenz": "tropfen",
                    "scout": "funke", "redaktion": "mond", "waechter": "wuerfel", "strategin": "planet"}
SHIRTS = ("#24324f", "#3d68f0", "#7a52ee", "#1baf7a", "#d95926", "#e4e7ef", "#2b2b33", "#c98500")
BADGES = ("", "radar", "search", "shield", "chart", "pen", "pulse", "tasks", "book", "globe", "building", "spark",
          "code", "users")

_HEX = re.compile(r"^#[0-9a-fA-F]{6}$")
_DATA_URL = re.compile(r"^data:image/(png|jpeg|webp);base64,([A-Za-z0-9+/=]+)$")
MAX_IMAGE_BYTES = 300 * 1024


class AvatarError(ValueError):
    pass


def random_avatar(seed: str | None = None) -> dict:
    rnd = random.Random(seed)
    return {"hair": rnd.choice(HAIR[:-1]), "hair_color": rnd.choice(HAIR_COLORS), "skin": rnd.choice(SKIN),
            "accessory": rnd.choice(ACCESSORIES), "expression": rnd.choice(EXPRESSIONS[:3]),
            "background": rnd.choice(BACKGROUNDS[:8]), "shirt": rnd.choice(SHIRTS), "badge": ""}


def clean(avatar: dict | None, seed: str = "") -> dict:
    """Nur bekannte Bausteine übernehmen; Unbekanntes fällt auf einen Zufallswert zurück."""
    if not isinstance(avatar, dict) or not avatar:
        return random_avatar(seed or None)
    image = avatar.get("image")
    if image:
        match = _DATA_URL.match(str(image))
        if not match:
            raise AvatarError("Das Bild muss ein PNG, JPEG oder WebP sein.")
        try:
            size = len(base64.b64decode(match.group(2), validate=True))
        except (ValueError, TypeError) as exc:
            raise AvatarError("Das Bild ist beschädigt.") from exc
        if size > MAX_IMAGE_BYTES:
            raise AvatarError("Das Bild ist zu groß (höchstens 300 KB).")
        return {"image": str(image), "background": _pick(avatar.get("background"), BACKGROUNDS, "nacht")}
    if avatar.get("mascot"):
        if avatar["mascot"] not in MASCOTS:
            raise AvatarError("Dieses Maskottchen gibt es nicht.")
        return {"mascot": avatar["mascot"], "background": _pick(avatar.get("background"), BACKGROUNDS, "ozean"),
                "badge": _pick(avatar.get("badge"), BADGES, "")}
    if avatar.get("character"):
        if avatar["character"] not in CHARACTERS:
            raise AvatarError("Diesen Charakter gibt es nicht.")
        return {"character": avatar["character"], "background": _pick(avatar.get("background"), BACKGROUNDS, "nacht"),
                "badge": _pick(avatar.get("badge"), BADGES, "")}
    base = random_avatar(seed or None)

    def color(key: str, allowed: tuple[str, ...]) -> str:
        value = str(avatar.get(key) or "")
        return value.lower() if _HEX.match(value) else base[key]

    return {"hair": _pick(avatar.get("hair"), HAIR, base["hair"]), "hair_color": color("hair_color", HAIR_COLORS),
            "skin": color("skin", SKIN), "accessory": _pick(avatar.get("accessory"), ACCESSORIES, "keins"),
            "expression": _pick(avatar.get("expression"), EXPRESSIONS, "freundlich"),
            "background": _pick(avatar.get("background"), BACKGROUNDS, base["background"]),
            "shirt": color("shirt", SHIRTS), "badge": _pick(avatar.get("badge"), BADGES, "")}


def _pick(value, allowed: tuple[str, ...], fallback: str) -> str:
    return value if value in allowed else fallback


def options() -> dict:
    return {"hair": list(HAIR), "accessory": list(ACCESSORIES), "expression": list(EXPRESSIONS), "skin": list(SKIN),
            "hair_color": list(HAIR_COLORS), "background": list(BACKGROUNDS), "shirt": list(SHIRTS),
            "badge": list(BADGES), "character": list(CHARACTERS),
            "mascot": list(MASCOTS)}


# Farben je Hintergrund – dieselben wie in avatar.js (für PDF und Telegram-Texte ohne Bild)
BACKGROUND_COLORS = {"ozean": ("#63c8ff", "#3d68f0"), "violett": ("#8f69ff", "#d55181"),
                     "minze": ("#3ccf96", "#12b8c9"), "sonne": ("#f2c14e", "#d95926"),
                     "nacht": ("#24324f", "#3987e5"), "koralle": ("#ff8a7a", "#8f69ff"),
                     "wald": ("#199e70", "#3b6e3a"), "eis": ("#cfe8ff", "#7fa8ff"),
                     "matrix": ("#03140b", "#19e36b"), "terminal": ("#0b1020", "#7c5cff"),
                     "neon": ("#12001f", "#ff2bd6"), "glut": ("#1a0505", "#ff4d2e")}


def main_color(avatar: dict) -> str:
    return BACKGROUND_COLORS.get(avatar.get("background") or "", BACKGROUND_COLORS["nacht"])[1]
