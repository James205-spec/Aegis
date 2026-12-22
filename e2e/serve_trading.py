"""Startet Ægis für den Oberflächentest „Trading“ (2026-12-10): Solana-RPC, Jupiter, Kurse, DexScreener und RugCheck
sind nachgestellt (tests/trading_fixtures.py). ``POST /e2e/trading`` legt eine Solana-Wallet an, lässt den Sniper
im Papierhandel zehn Stunden Übungsmarkt nachholen (bis jetzt) und spielt zwei Probeläufe durch."""
from __future__ import annotations

import asyncio
import logging
import sys
import time
from pathlib import Path

import uvicorn

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from aegis.app import create_app  # noqa: E402
from aegis.config import Config  # noqa: E402
from aegis.trading import einstellungen, engine, optimieren, wale  # noqa: E402
from aegis.tresor import wallets  # noqa: E402
from tests import trading_fixtures as fx  # noqa: E402

SEED = "9d61b19deffd5a60ba844af492ec2cc44449c5697b326919703bac031cae7f60"


async def _seed(core) -> dict:
    admin = core.db.one("SELECT * FROM users WHERE role = 'admin'")
    fx.STATE["tokens"] = [(fx.GOOD_MINT, "23810.5")]
    wallet = wallets.create(core, admin, {"kind": "solana", "name": "Sniper-Wallet", "network": "solana", "private_key": SEED,
                                          "limits": {"pro_zahlung": 15, "pro_tag": 60, "pro_monat": 300, "freigabe_ab": 100}})
    cfg = einstellungen.load(core)
    cfg.update(aktiv=True, wallet_id=wallet["id"])
    einstellungen.save(core, cfg)
    cfg = einstellungen.load(core)
    sniper = engine.service(core).build(cfg)
    now = time.time()
    ts = now - 10 * 3600
    while ts <= now:  # wie im Probelauf: alle 2 s, wenn etwas beobachtet wird, sonst bis zum nächsten Ereignis
        await sniper.schritt(ts)
        busy = bool(sniper.watch) or bool(core.db.val("SELECT 1 FROM trading_positionen WHERE lauf = ? AND status = 'offen'",
                                                     (sniper.lauf,)))
        ts = max(ts + 0.05, min(sniper.markt.naechstes(ts), ts + (2.0 if busy else 30.0)))
    a = await engine.probelauf(core, cfg, stunden=24, seed=203, name="Empfohlene Werte · 24 h")
    alt = einstellungen.clean({"take_profit_pct": 40, "trailing_pct": 12, "trailing_ab_pct": 15, "slippage_pct": 3,
                               "filter": {"max_cluster_pct": 15, "max_verbunden_pct": 25},
                               "strategie": {"min_kurve_pct": 15, "max_kurve_pct": 60, "min_tempo_30s": 5,
                                             "min_kaeufer_1m": 10, "max_verkauf_pct": 50, "max_alter_s": 900,
                                             "snipe": False}}, cfg)
    b = await engine.probelauf(core, alt, stunden=24, seed=203, name="Alte Werte (0.77) · 24 h")
    # kleine Parameter-Suche, damit die Seite ein Ergebnis zeigt (die echte dauert ~5 min)
    res = await optimieren.suchen(core, cfg, versuche=3, stunden=2, train=[101], test=[201, 202], test_stunden=3, top=2)
    res["fertig_ts"] = time.time()
    core.set("trading_suche", optimieren.as_json(res))
    # ein Wal von Hand und ein gesperrter Lockvogel (Status wie nach der Inspektion)
    wale.setzen(core, sniper.lauf, "9xQeWvG816bUx9EPjHmaT23yvVM2ZWbrrpZb9PusVFin", "folgen_hand")
    return {"wallet": wallet["id"], "probe": a["lauf"], "probe_alle": b["lauf"]}


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    config = Config.from_env()
    app = create_app(config)
    app.state.core.http_transport = fx.transport()

    @app.post("/e2e/trading")
    async def seed():
        return await _seed(app.state.core)

    uvicorn.run(app, host=config.host, port=config.port, log_level="warning")


if __name__ == "__main__":
    main()
