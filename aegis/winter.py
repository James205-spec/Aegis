"""Winter look (0.161.0): snowfall and winter colours that come and go by themselves.

The maintainer's dates: in 2026 from 24 to 31 December, from 2027 on every year from 1 to 31 December. The server hands the
interface the current or next period with ``/api/auth/status``; the page switches at midnight of the device by itself, even
when it stays open (``aegis/web/js/winter.js``). Nothing has to be switched on, and the chosen colour world stays stored
underneath and is back on 1 January.

Every user can keep only the colours or turn it off (``ui_prefs.winter``: Profile → Display, chat, Telegram).
``AEGIS_WINTER=aus`` leaves it out altogether (browser tests compare pictures all year round).
"""
from __future__ import annotations

import os
from datetime import date
from typing import TYPE_CHECKING

from .db import now

if TYPE_CHECKING:
    from .core import Core

ON, CALM, OFF = "an", "ruhig", "aus"
MODES: dict[str, str] = {ON: "Winter-Design mit Schneefall", CALM: "Winter-Design nur mit Farben, ohne Schnee",
                         OFF: "Winter-Design ausgeschaltet"}
_WORDS = {"an": ON, "ein": ON, "schnee": ON, "mit schnee": ON, "mit schneefall": ON, "on": ON, "ruhig": CALM, "farben": CALM, "nur farben": CALM, "ohne schnee": CALM,
          "kein schnee": CALM, "aus": OFF, "off": OFF, "ohne": OFF}


class WinterError(ValueError):
    pass


def period(year: int) -> tuple[date, date]:
    return date(year, 12, 24 if year <= 2026 else 1), date(year, 12, 31)


def upcoming(today: date | None = None) -> tuple[date, date]:
    """The period that runs right now, otherwise the next one."""
    today = today or date.today()
    first, last = period(today.year)
    return (first, last) if today <= last else period(today.year + 1)


def active(today: date | None = None) -> bool:
    today = today or date.today()
    first, last = period(today.year)
    return first <= today <= last


def get(core: "Core", user: dict | None) -> str:
    row = core.db.one("SELECT winter FROM ui_prefs WHERE user_id = ?", (user["id"],)) if user else None
    return row["winter"] if row and row["winter"] in MODES else ON


def find(text: str) -> str | None:
    want = " ".join((text or "").lower().replace("_", " ").split())
    return _WORDS.get(want)


def set_mode(core: "Core", user: dict, text: str) -> str:
    mode = find(text)
    if mode is None:
        raise WinterError(f"„{text}“ gibt es beim Winter-Design nicht. Möglich: an, ohne Schnee oder aus.")
    core.db.x("INSERT INTO ui_prefs(user_id, winter, updated_at) VALUES(?,?,?) ON CONFLICT(user_id) DO UPDATE "
              "SET winter = excluded.winter, updated_at = excluded.updated_at", (user["id"], mode, now()))
    return mode


def status(core: "Core", user: dict | None, today: date | None = None) -> dict | None:
    """What the interface needs: the user's choice and the period as dates. ``None``: no winter look on this server."""
    if os.environ.get("AEGIS_WINTER", "").strip().lower() == "aus":
        return None
    first, last = upcoming(today)
    return {"mode": get(core, user), "from": first.isoformat(), "until": last.isoformat()}


def as_text(core: "Core", user: dict, today: date | None = None) -> str:
    first, last = upcoming(today)
    span = f"{first.day}. bis {last.day}. Dezember {last.year}"
    mode = get(core, user)
    lines = [MODES[mode]]
    if mode != OFF:
        lines.append(f"Es läuft gerade, vom {span}." if active(today) else f"Es kommt von selbst, vom {span}.")
    lines.append("Ändern: „/startseite winter an“, „/startseite winter ohne schnee“ oder „/startseite winter aus“.")
    return "\n".join(lines)
