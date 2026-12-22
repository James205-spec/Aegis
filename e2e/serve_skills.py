"""Startet Ægis für den Oberflächentest „Skills-Seite“ (2026-12-10): Konnektoren und Wallets sprechen mit
nachgestellten Diensten (tests/tresor_fixtures.py: Kursdienst, EVM-Knoten, Slack, GitHub, Notion, Discord, Home
Assistant, Kalender). ``POST /e2e/skills`` legt eigene Skills, Konnektoren und Wallets samt Zahlungsverlauf an."""
from __future__ import annotations

import asyncio
import logging
import os
import sys
from pathlib import Path

import uvicorn

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from aegis.agent.tools import TOOLS_BY_NAME, ToolContext  # noqa: E402
from aegis.app import create_app  # noqa: E402
from aegis.config import Config  # noqa: E402
from aegis.tresor import connectors, wallets  # noqa: E402
from tests import tresor_fixtures as fx  # noqa: E402

ENGLISH = os.environ.get("AEGIS_E2E_ENGLISH") == "1"  # names for the English tour video (e2e/tour-englisch.mjs)
KEY = "4c0883a69102937d6231471b5dbb6204fe5129617082792ae468d01a3f362318"
FRIEND = "0x2c7536E3605D9C16a7a3D7b1898e529396a65c23"

SKILLS = [
    {"name": "Angebot prüfen", "icon": "scale", "description": "Eingehende Angebote gegen unsere Preisliste prüfen und "
     "Abweichungen markieren.", "extra": {"color": "#22c55e", "category": "Einkauf",
                                          "inputs": [{"name": "lieferant", "label": "Lieferant", "type": "text", "required": True},
                                                     {"name": "frist", "label": "Antwortfrist", "type": "datum"}],
                                          "steps": [{"title": "Angebot lesen"}, {"title": "Preise vergleichen"}, {"title": "Antwort entwerfen"}],
                                          "tools": ["search_knowledge", "calculate", "create_file"],
                                          "resources": [{"name": "Preisliste 2026", "content": "Palette Kühlware: 41,50 €\n" * 400},
                                                        {"name": "Musterantwort", "content": "Sehr geehrte Damen und Herren …"}]},
     "instructions": "## Ziel\nJedes Angebot gegen die **Preisliste 2026** prüfen.\n\n## Vorgehen\n1. Angebot mit read_document lesen.\n"
                     "2. Jede Position mit der Ressource „Preisliste 2026“ vergleichen.\n3. Abweichungen über 3 % markieren.\n\n"
                     "| Position | Angebot | Liste | Abweichung |\n| --- | --- | --- | --- |\n| … | … | … | … |\n"},
    {"name": "Morgen-Briefing aus Gmail", "icon": "sunrise", "description": "Jeden Morgen: neue E-Mails, Termine und "
     "Slack-Erwähnungen in fünf Zeilen.", "extra": {"color": "#f59e0b", "category": "Büro", "slack": True, "cal": True},
     "instructions": "Lies mit konnektor die neuesten Mails, die Termine von heute und schreib fünf Zeilen."},
    {"name": "Domain verlängern", "icon": "globe", "description": "Läuft eine Domain ab, die Rechnung prüfen und aus der "
     "Ægis-Wallet bezahlen – innerhalb der Geldsperre.", "extra": {"color": "#8f69ff", "category": "Finanzen", "wallet": True,
                                                                   "access": {"everyone": False, "telegram": False, "confirm": True}},
     "instructions": "Prüfe Betrag und Empfänger gegen die Rechnung. Zahle nur mit wallet (aktion=zahlen)."},
]


def seed(core) -> dict:
    admin = core.db.one("SELECT * FROM users WHERE role = 'admin'")
    made = {}
    for spec, values, name in (("slack", {"token": "xoxb-test-1234567890", "channel": "#allgemein"}, "Slack Northwind" if ENGLISH else "Slack Nordlicht"),
                               ("github", {"token": "github_pat_nordlicht_0123456789"}, "GitHub"),
                               ("kalender", {"ical": "https://calendar.google.com/calendar/ical/x/private-abc/basic.ics"}, "Kalender"),
                               ("homeassistant", {"url": "http://homeassistant.local:8123", "token": "ha-token-0123456789abcdef"}, "Zuhause"),
                               ("notion", {"token": "ntn_0123456789abcdefghij"}, "Notion")):
        row = connectors.create(core, admin, {"type": spec, "name": name, "values": values})
        made[spec] = row["id"]
        asyncio.run(connectors.check(core, admin, row))
    connectors.create(core, admin, {"type": "gmail", "name": "Gmail Office" if ENGLISH else "Gmail Büro", "values": {"email": "buero@nordlicht.example",
                                                                                      "app_password": "abcd efgh ijkl mnop"}})
    wallet = wallets.create(core, admin, {"kind": "evm", "name": "Ægis-Wallet", "network": "base", "private_key": KEY,
                                          "limits": {"pro_zahlung": 25, "pro_tag": 40, "pro_monat": 200, "freigabe_ab": 10}})
    test = wallets.create(core, admin, {"kind": "evm", "name": "Testwallet", "network": "base-sepolia",
                                        "limits": {"pro_zahlung": 5, "pro_tag": 6, "pro_monat": 20, "freigabe_ab": 100}})
    ctx = ToolContext(core=core, user=admin, channel="web")
    tool = TOOLS_BY_NAME["wallet"]
    asyncio.run(tool.handler(ctx, aktion="zahlen", wallet="Ægis-Wallet", betrag="8", waehrung="USDC", empfaenger=FRIEND,
                             empfaenger_name="Domainhoster", zweck="Domain nordlicht.example"))
    asyncio.run(tool.handler(ctx, aktion="zahlen", wallet="Testwallet", betrag="4", waehrung="USDC", empfaenger=FRIEND, zweck="Test"))
    asyncio.run(tool.handler(ctx, aktion="zahlen", wallet="Testwallet", betrag="4", waehrung="USDC", empfaenger=FRIEND, zweck="Test 2"))
    for skill in SKILLS:
        extra = dict(skill["extra"])
        conns = [made["slack"]] if extra.pop("slack", False) else []
        if extra.pop("cal", False):
            conns.append(made["kalender"])
        extra["connectors"] = conns
        extra["wallets"] = [wallet["id"]] if extra.pop("wallet", False) else []
        made[skill["name"]] = skill
        from aegis.agent.skill_editor import clean_extra
        import json
        from aegis.db import now

        core.db.x("INSERT INTO skills(slug, name, description, instructions, icon, enabled, builtin, created_at, kind, config, "
                  "extra, updated_at) VALUES(?,?,?,?,?,1,0,?,'','',?,?)",
                  (connectors_slug(skill["name"]), skill["name"], skill["description"], skill["instructions"], skill["icon"],
                   now(), json.dumps(clean_extra(core, extra), ensure_ascii=False), now()))
    return {"wallet": wallet["id"], "test": test["id"], **{k: v for k, v in made.items() if isinstance(v, str)}}


def connectors_slug(name: str) -> str:
    import re

    table = str.maketrans({"ä": "ae", "ö": "oe", "ü": "ue", "ß": "ss"})
    return re.sub(r"[^a-z0-9]+", "-", name.lower().translate(table)).strip("-")[:40]


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    config = Config.from_env()
    app = create_app(config)
    app.state.core.http_transport = fx.transport()

    @app.post("/e2e/skills")
    def skills():
        return seed(app.state.core)

    uvicorn.run(app, host=config.host, port=config.port, log_level="warning")


if __name__ == "__main__":
    main()
