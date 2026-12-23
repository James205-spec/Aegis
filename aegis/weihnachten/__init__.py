"""Christmas (0.163.0): advent calendar, gift ideas from the knowledge net, and personal greetings over Telegram.

Page ``#/weihnachten``, chat tool ``weihnachten``, Telegram ``/weihnachten``. In December it shows up by itself in the
sidebar and on the start page; the page, the tool and the command work all year, because birthdays do too.
"""
from __future__ import annotations

import os
import re
from datetime import date


class WeihnachtenError(Exception):
    def __init__(self, message: str, status: int = 400):
        super().__init__(message)
        self.status = status


def today() -> date:
    """The server's date. ``AEGIS_HEUTE=2026-12-06`` pins it for browser tests."""
    fixed = os.environ.get("AEGIS_HEUTE", "").strip()
    return date.fromisoformat(fixed) if fixed else date.today()


def in_season() -> bool:
    """December. ``AEGIS_WINTER=aus`` keeps the sidebar and the start page free of it, like the winter look."""
    return today().month == 12 and os.environ.get("AEGIS_WINTER", "").strip().lower() != "aus"


OCCASIONS = {"weihnachten": "Weihnachten", "neujahr": "Neujahr", "geburtstag": "Geburtstag", "einfach_so": "Einfach so"}


# What nobody wants to be reminded of in a gift or a greeting. A prompt alone does not keep small models from mentioning it
# ("as she was ill"), so it is not shown to them in the first place.
_PAINFUL = re.compile(
    r"\b(?:krank(?!en(?:schwester|pfleg|haus|kass|versicher|wagen))|erkrank|diagnos|krebs(?!tier)|tumor|chemo|therapie\b|depress|burn-?out|"
    r"operiert|operation\b|schwanger|fehlgeburt|unfall\b|verstorben|gestorben|beerdig|trauert|verwitwet|geschieden|scheidung|getrennt von|"
    r"trennung|schulden\b|verschuldet|insolven|pleite|arbeitslos|gekündigt|geldsorgen|geld verloren|abnehmen\b|übergewicht|streit|"
    r"ill\b|illness|sick\b|cancer\b|pregnan|miscarriage|passed away|died\b|divorc|in debt|bankrupt|unemployed|laid off|lost (?:a lot of )?money)",
    re.IGNORECASE)


def painful(text: str) -> bool:
    return bool(_PAINFUL.search(text or ""))


def occasion_of(text: str) -> str:
    want = (text or "").strip().lower().replace(" ", "_")
    return want if want in OCCASIONS else "weihnachten"


def writing_model(core, private: bool) -> tuple[tuple[str, str], bool]:
    """The model that writes, and whether it may see what is marked "local AI only"."""
    from ..agent.runner import resolve_model
    from ..rag.privacy import cloud, local_chat_model

    provider, model = resolve_model(core, None, None)
    if not cloud(core, provider):
        return (provider, model), True
    local = local_chat_model(core) if private else ""
    return (("ollama", local), True) if local else ((provider, model), False)
