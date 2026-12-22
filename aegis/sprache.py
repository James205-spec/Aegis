"""Interface language per user (nightly list L1, 0.91.0).

The web app translates its texts with ``t('key')`` from the catalogs in ``aegis/web/i18n/<code>.json``. Every user
picks a language in Profile → Sprache (or in the chat / Telegram); empty means "follow the browser". The choice is
stored in ``ui_prefs.sprache`` and syncs between Mac, PC and Pi like the colour world, so Ægis speaks the same language
on every device. German is the source language: every key exists in ``de.json``, other catalogs must have the same keys.
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import TYPE_CHECKING

from .db import now

if TYPE_CHECKING:
    from .core import Core

CATALOG_DIR = Path(__file__).parent / "web" / "i18n"
# code → (own name, German name, locale for dates and numbers)
LANGUAGES: dict[str, tuple[str, str, str]] = {
    "de": ("Deutsch", "Deutsch", "de-DE"),
    "en": ("English", "Englisch", "en-US"),
}
AUTO = ""
SOURCE = "de"


class SpracheError(ValueError):
    pass


def get(core: "Core", user: dict) -> str:
    """The stored choice: a language code, or ``""`` = follow the browser."""
    row = core.db.one("SELECT sprache FROM ui_prefs WHERE user_id = ?", (user["id"],))
    code = (row["sprache"] if row else "") or ""
    return code if code in LANGUAGES else AUTO


def find(text: str) -> str | None:
    want = str(text or "").strip().lower()
    if want in ("", "auto", "automatisch", "browser", "system"):
        return AUTO
    for code, (own, german, locale) in LANGUAGES.items():
        if want in (code, own.lower(), german.lower(), locale.lower()):
            return code
    return None


def set_language(core: "Core", user: dict, text: str) -> str:
    code = find(text)
    if code is None:
        raise SpracheError(f"Sprache „{text}“ gibt es nicht. Möglich: "
                           + ", ".join(own for own, _, _ in LANGUAGES.values()) + " oder „automatisch“.")
    core.db.x("INSERT INTO ui_prefs(user_id, sprache, updated_at) VALUES(?,?,?) ON CONFLICT(user_id) DO UPDATE "
              "SET sprache = excluded.sprache, updated_at = excluded.updated_at", (user["id"], code, now()))
    return code


def listing(core: "Core", user: dict) -> dict:
    current = get(core, user)
    return {"current": current, "languages": [
        {"code": code, "label": own, "german": german, "locale": locale, "current": code == current}
        for code, (own, german, locale) in LANGUAGES.items()]}


def as_text(data: dict) -> str:
    lines = ["Sprachen der Oberfläche (die aktuelle mit ●):"]
    lines.append(f"{'●' if not data['current'] else '○'} Automatisch – wie der Browser bzw. das Gerät")
    lines += [f"{'●' if lang['current'] else '○'} {lang['label']}" for lang in data["languages"]]
    lines.append("Ändern: „Stell die Sprache auf Englisch“ oder in Ægis unter Profil → Sprache. Noch sind nicht alle "
                 "Seiten übersetzt; der Rest bleibt Deutsch.")
    return "\n".join(lines)


def catalog(code: str) -> dict[str, str]:
    """One catalog as a dict (tests and the server side)."""
    return json.loads((CATALOG_DIR / f"{code}.json").read_text(encoding="utf-8"))
