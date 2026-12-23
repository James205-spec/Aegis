"""Telegram: "/weihnachten" opens the next door; "geschenk <name>", "gruß <name>" and "senden" do the rest."""
from __future__ import annotations

import re
from typing import TYPE_CHECKING

from .. import usage
from . import WeihnachtenError, geschenke, gruesse, kalender

if TYPE_CHECKING:
    from ..core import Core

HELP = ("Adventskalender: /weihnachten, ein bestimmtes Türchen mit /weihnachten 5\nGeschenkideen: /weihnachten geschenk Lukas 50 €\n"
        "Gruß schreiben: /weihnachten gruß Lukas, danach /weihnachten senden")


def _door(core: "Core", user: dict, nr: int | None) -> str:
    nr = nr or kalender.next_door(core, user)
    if nr is None:
        return "Alle Türchen, die schon aufgehen, sind offen."
    door = kalender.open_door(core, user, nr)
    lines = [f"Türchen {nr}", door["title"], door["text"]]
    if door["ask"]:
        lines += ["", "Zum Ausprobieren einfach schreiben:", door["ask"]]
    elif door["link"]:
        lines += ["", f"{core.base_url()}/{door['link']}"]
    if left := kalender.status(core, user)["waiting"]:
        lines += ["", f"Noch geschlossen und schon dran: {left}. Das nächste öffnet /weihnachten."]
    return "\n".join(lines)


async def _gifts(core: "Core", user: dict, wish: str) -> str:
    price = re.search(r"(?:bis\s+|unter\s+|max\.?\s*)?(\d{1,5})\s*(?:€|euro\b|eur\b)", wish, re.IGNORECASE)
    name = (wish[:price.start()] + wish[price.end():] if price else wish).strip(" ,:")
    name = re.sub(r"^(?:für|for)\s+", "", name, flags=re.IGNORECASE)
    if not name:
        return "Für wen? Zum Beispiel: /weihnachten geschenk Lukas 50 €"
    result = await geschenke.suggest(core, user, name, budget=int(price[1]) if price else 0)
    person = result["person"]["name"]
    lines = [f"Geschenkideen für {person}:"]
    for idea in result["ideas"]:
        if idea["id"] in result["added"]:
            cost = geschenke.price_text(idea)
            lines += ["", f"• {idea['title']}" + (f" ({cost})" if cost else ""), idea["why"]]
    return "\n".join([*lines, "", "Preise sind grobe Schätzungen.", f"{core.base_url()}/#/weihnachten/geschenke"])


async def _greeting(core: "Core", user: dict, wish: str) -> list[str]:
    name, _, hint = wish.partition(":")
    name = re.sub(r"^(?:an|für|to|for)\s+", "", name.strip(), flags=re.IGNORECASE)
    if not name:
        return ["An wen? Zum Beispiel: /weihnachten gruß Lukas: wir sehen uns an Silvester"]
    made = await gruesse.draft(core, user, name, hint=hint)
    if not made["recipient"]:
        return [f"Ein Gruß für {made['name']}, zum Weiterleiten:", made["content"]]
    gruesse.keep_draft(core, user, made["recipient"], made["name"], made["content"])
    return [f"Ein Entwurf für {made['name']}. Mit /weihnachten senden überbringt Ægis ihn über Telegram:", made["content"]]


async def answer(core: "Core", user: dict, argument: str) -> list[str]:
    """The bot's messages: what Ægis says itself comes first, a greeting stands alone in the last one (sent as it is)."""
    word, _, rest = argument.strip().partition(" ")
    word = word.lower()
    try:
        with usage.area("geschenke"):
            if not word:
                return [_door(core, user, None)]
            if word in ("tür", "tuer", "türchen", "tuerchen", "door"):
                word = rest.strip()
            if word.isdigit():
                return [_door(core, user, int(word[:4]))]
            if word in ("geschenk", "geschenke", "geschenkideen", "gift", "gifts"):
                return [await _gifts(core, user, rest.strip())]
            if word in ("gruß", "gruss", "grüße", "gruesse", "greeting"):
                return await _greeting(core, user, rest.strip())
            if word in ("senden", "send"):
                draft = gruesse.latest_draft(core, user)
                if not draft:
                    return ["Es liegt kein Entwurf bereit. Einen schreibt /weihnachten gruß und der Name."]
                core.db.x("DELETE FROM greetings WHERE id = ?", (draft["id"],))
                sent = await gruesse.send(core, user, draft["recipient_id"], draft["text"], name=draft["name"])
                return [f"Der Gruß an {sent['to']} ist angekommen." if sent["status"] == gruesse.SENT else sent["error"] or "Der Gruß geht gleich raus."]
    except WeihnachtenError as exc:
        return [str(exc)]
    return [HELP]
