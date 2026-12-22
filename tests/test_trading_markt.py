"""Trading 0.78.0 (2026-12-10): „Trefferquote 25 %, 91 % verloren – deutlich bessere Parameter“, Ketten-Scan auf
verbundene Wallets, Recherche zum Solana-Meme-Markt, blitzschneller Sniper, realistischere Simulation, Wal-Radar.

Geprüft wird: der Übungsmarkt liegt nahe an den recherchierten Zahlen, der Ketten-Scan findet Verbünde (aber nicht über
Börsen-Wallets), das Wal-Radar fällt nicht auf Lockvögel herein, der PumpPortal-Strom liefert dieselben Felder wie die
Simulation, und Lockern (empfohlene Werte, Wallet folgen) braucht weiter den entsperrten Tresor."""
from __future__ import annotations

import asyncio
import json

import pytest

from aegis.trading import einstellungen, engine, kette, optimieren, scam, sim, strom, wale

from . import trading_fixtures as fx
from .conftest import ADMIN


def run(coro):
    return asyncio.run(coro)


@pytest.fixture
def tr(admin, core):
    core.http_transport = fx.transport()
    fx.reset()
    return admin


# --- Übungsmarkt -------------------------------------------------------------------------------------------------------
def test_sim_matches_research_numbers():
    k = sim.kalibrierung(seed=5, stunden=8)
    assert 1.5 <= k["graduiert_pct"] <= 5.0          # Recherche: 2,1–3,4 % schaffen die Kurve
    assert 25 <= k["graduierung_median_s"] <= 180     # Median 37–144 s
    assert 1_500 <= k["start_marktwert_usd"] <= 3_000      # bei ~75 $/SOL
    assert 25_000 <= k["graduierung_marktwert_usd"] <= 40_000     # 15k Marktwert ≈ halbe Kurve
    rug = k["klassen"]
    assert rug["0"]["rug_pct"] < rug["5-19"]["rug_pct"] < rug["20+"]["rug_pct"]  # Bundles → Rug


def test_sim_waiting_and_crowding_cost_money():
    m = sim.PumpSim(seed=11)
    start = 1_767_225_600
    m.advance(start + 3 * 3600)
    rising = None
    for coin in m.coins.values():
        for i in range(1, min(len(coin.t), 60)):
            if coin.x[i] - coin.x[i - 1] > 1.0 and coin.t[i] < 280 and coin.mig_i is None:
                rising = (coin, coin.start + coin.t[i - 1])
                break
        if rising:
            break
    assert rising, "kein steigender Coin gefunden"
    coin, ts = rising
    early, _ = m.fill_kauf(coin.mint, ts, 0.13)
    late, _ = m.fill_kauf(coin.mint, ts + 1.5, 0.13)
    assert late < early  # 1,5 s später gibt es weniger Token für dasselbe Geld
    x, _ = m._x_at(coin, ts - coin.start + 1.0)
    plain = sim.K_CURVE / x - sim.K_CURVE / (x + 0.13 * (1 - sim.FEE_CURVE))
    assert m.fill_kauf(coin.mint, ts + 1.0, 0.13)[0] < plain  # andere Bots kaufen im selben Slot vor uns


def test_tempo_beats_human_and_speed_costs():
    cfg = einstellungen.clean({}, einstellungen.DEFAULTS)
    fast = sim.tempo({**cfg, "prioritaet_sol": 0.002}, "stream", False)
    slow = sim.tempo({**cfg, "prioritaet_sol": 0.0001}, "stream", False)
    assert fast["kauf_s"] < 1.0 < fast["mensch_s"]
    assert fast["slots"] < slow["slots"] and fast["fehlquote"] < slow["fehlquote"]
    assert sim.tempo(cfg, "stream", True)["kauf_s"] > sim.tempo(cfg, "stream", False)["kauf_s"]  # KI kostet Zeit


# --- Ketten-Scan -------------------------------------------------------------------------------------------------------
def _h(addr, pct):
    return {"adresse": addr, "anteil_pct": pct}


def test_chain_scan_finds_shared_funder_and_wash_but_not_exchanges():
    holders = [_h("A", 9), _h("B", 8), _h("C", 7), _h("D", 3), _h("E", 3), _h("F", 2)]
    infos = [{"funder": "BOSS", "transfers": ["B"]}, {"funder": "BOSS", "transfers": ["A"]},
             {"funder": "X1", "funder_funder": "BOSS"},             # über einen Zwischenschritt
             {"funder": "BINANCE", "funder_service": True}, {"funder": "BINANCE", "funder_service": True},
             {"funder": "Y"}]
    scan = kette.auswerten(holders, infos, ersteller="", start_ts=0)
    assert scan["vollstaendig"] and scan["cluster_pct"] == 24 and scan["wash"] == 1
    assert scan["cluster"][0]["wallets"] == 3
    assert all("D" not in c["adressen"] for c in scan["cluster"])  # gleiche Börse ist keine Verbindung
    assert "Cluster 24 %" in kette.kurz(scan)


def test_scam_check_on_curve_uses_chain_scan_and_fails_closed():
    filt = einstellungen.clean({}, einstellungen.DEFAULTS)["filter"]
    token = {"phase": "kurve", "kurve_pct": 35, "mint_authority": False, "freeze_authority": False, "verkaufbar": True,
             "bundle_wallets": 0, "holder": 40, "alter_s": 50, "socials": []}
    assert not scam.pruefen(token, filt)["kaufbar"]  # kein Scan = unbekannt = kein Kauf
    ok = {"cluster_pct": 4, "verbunden_pct": 6, "wash": 0, "frisch_pct": 20, "dev_pct": 3, "top10_pct": 22,
          "dev_verbunden_pct": 3, "vollstaendig": True}
    assert scam.pruefen({**token, "kette": ok}, filt)["kaufbar"]
    bad = scam.pruefen({**token, "kette": {**ok, "cluster_pct": 30, "wash": 4}}, filt)
    assert not bad["kaufbar"] and any("Verbund" in g for g in bad["gruende"])


# --- Wal-Radar ---------------------------------------------------------------------------------------------------------
def test_whale_scoring_needs_evidence_and_skips_decoys():
    good = [{"eigen": 0.2, "kopie": 0.06 + (i % 3) * 0.01} for i in range(12)]
    decoy = [{"eigen": 0.3, "kopie": -0.2} for _ in range(12)]
    lucky = [{"eigen": 2.0, "kopie": 1.5}, {"eigen": -0.5, "kopie": -0.6}, {"eigen": 0.1, "kopie": 0.0}]
    assert wale.bewerten(good, 8, 1.645, 2)["gut"]
    assert not wale.bewerten(decoy, 8, 1.645, 2)["gut"]
    assert wale.bewerten(decoy, 8, 1.645, 2)["lockvogel_pct"] == 100
    assert not wale.bewerten(lucky, 8, 1.645, 2)["gut"]  # drei Trades sind Zufall, kein Beleg


# --- Live-Strom (PumpPortal) -------------------------------------------------------------------------------------------
def test_stream_messages_give_same_fields_as_sim():
    s = strom.PumpStrom(sol_usd=75)
    t0 = 1_000.0
    s.handle({"txType": "create", "mint": "MiNT1", "symbol": "DOGE2", "name": "Doge Zwei", "traderPublicKey": "DEV",
              "initialBuy": 3e7, "solAmount": 1.0, "vSolInBondingCurve": 31.0, "vTokensInBondingCurve": 1.04e9}, t0)
    for i in range(12):
        s.handle({"txType": "buy", "mint": "MiNT1", "traderPublicKey": f"W{i}", "solAmount": 0.5,
                  "tokenAmount": 1.4e7, "vSolInBondingCurve": 31.0 + 0.5 * (i + 1),
                  "vTokensInBondingCurve": 1.04e9 - 1.4e7 * (i + 1)}, t0 + 5 + i)
    s.handle({"txType": "sell", "mint": "MiNT1", "traderPublicKey": "W0", "solAmount": 0.4, "tokenAmount": 1.4e7,
              "vSolInBondingCurve": 36.6, "vTokensInBondingCurve": 8.8e8}, t0 + 20)
    got = strom.merkmale(s.coins["MiNT1"], t0 + 21, 75)
    m = sim.PumpSim(seed=2)
    m.advance(1_767_225_600 + 600)
    some = next(iter(m.coins))
    simulated = m._daten(m.coins[some], 1_767_225_600 + 600)
    assert set(simulated) - set(got) <= {"signal"}  # gleiche Felder wie im Übungsmarkt (Signal kommt von X)
    assert {"phase", "kurve_pct", "tempo_30s", "kaeufer_1m", "bundle_wallets", "ersteller"} <= set(got)
    assert got["phase"] == "kurve" and got["kaeufer_1m"] == 13 and got["verkaeufe_5m"] == 1
    assert 5 < got["kurve_pct"] < 10
    s.handle({"txType": "migrate", "mint": "MiNT1"}, t0 + 30)
    assert strom.merkmale(s.coins["MiNT1"], t0 + 31, 75)["phase"] == "pumpswap"


# --- Einstellungen, Suche, API -----------------------------------------------------------------------------------------
def test_defaults_are_the_recommended_values_and_old_ones_need_unlock_to_loosen():
    cfg = einstellungen.clean({}, einstellungen.DEFAULTS)
    assert einstellungen.abweichungen(cfg) == []
    assert set(optimieren.RAUM) <= set(einstellungen.TUNING)
    old = einstellungen.clean({"strategie": {"snipe": False}, "take_profit_pct": 40}, cfg)
    assert {d["schluessel"] for d in einstellungen.abweichungen(old)} == {"strategie.snipe", "take_profit_pct"}
    assert einstellungen.looser(old, einstellungen.empfohlen(old))  # Sniper einschalten lockert
    # Schutzfilter darf die Suche nur verschärfen, nie über den Standard hinaus lockern
    import random
    rng = random.Random(4)
    for _ in range(30):
        tried = optimieren.zufall(rng, cfg)
        for key in optimieren.SCHUTZ:
            assert optimieren.wert(tried, key) <= optimieren.wert(cfg, key), key


def test_optimizer_smoke(core):
    base = einstellungen.clean({}, einstellungen.DEFAULTS)
    res = run(optimieren.suchen(core, base, versuche=1, stunden=1, train=[1], test=[2], test_stunden=1, top=1))
    assert res["test"]["ergebnis_usd"] and "beste" in res
    assert not core.db.val("SELECT count(*) FROM trading_laeufe WHERE art = 'probe'")  # Suche speichert keine Läufe
    applied = optimieren.uebernehmen(base, {"aenderungen": {"take_profit_pct": {"neu": 60}, "budget_usd": {"neu": 9e9}}})
    assert applied["take_profit_pct"] == 60 and applied["budget_usd"] == base["budget_usd"]  # Grenzen nie


def test_probe_run_reports_types_strategies_and_tempo(core):
    cfg = einstellungen.clean({}, einstellungen.DEFAULTS)
    r = run(engine.probelauf(core, cfg, stunden=4, seed=203))
    assert set(r["arten"]) <= set(sim.ARTEN) | {"?"}
    assert r["tempo"]["kauf_s"] < r["tempo"]["mensch_s"]
    assert "zaehler" in r and "strategien" in r and r["abfragen"] >= 0


def _unlock(client):
    assert client.post("/api/tresor/entsperren", json={"password": ADMIN["password"]}).status_code == 200


def test_api_recommended_values_whales_and_search(tr, client, core):
    old = einstellungen.clean({"strategie": {"snipe": False}}, einstellungen.DEFAULTS)
    einstellungen.save(core, old)
    data = client.get("/api/trading").json()
    assert data["abweichungen"] and data["tempo"]["kauf_s"] < data["tempo"]["mensch_s"] and "strom" in data
    assert data["suche"]["nachher"]["summe_usd"] > data["suche"]["vorher"]["summe_usd"]
    client.post("/api/tresor/sperren")
    assert client.post("/api/trading/empfohlen").status_code == 423  # Sniper einschalten = lockern
    _unlock(client)
    assert client.post("/api/trading/empfohlen").status_code == 200
    assert client.get("/api/trading").json()["abweichungen"] == []
    addr = "9xQeWvG816bUx9EPjHmaT23yvVM2ZWbrrpZb9PusVFin"
    client.post("/api/tresor/sperren")
    assert client.put(f"/api/trading/wale/{addr}", json={"status": "folgen_hand"}).status_code == 423
    assert client.put(f"/api/trading/wale/{addr}", json={"status": "gesperrt_hand"}).status_code == 200
    _unlock(client)
    res = client.put(f"/api/trading/wale/{addr}", json={"status": "folgen_hand"})
    assert res.status_code == 200 and res.json()["wale"][0]["status"] == "folgen_hand"
    assert client.put(f"/api/trading/wale/{addr}", json={"status": "chef"}).status_code == 422
    assert client.post("/api/trading/optimieren/uebernehmen").status_code == 409  # noch kein Ergebnis
    core.set("trading_suche", json.dumps({"aenderungen": {"take_profit_pct": {"alt": 80, "neu": 60}}, "test": {}}))
    assert client.post("/api/trading/optimieren/uebernehmen").status_code == 200
    assert client.get("/api/trading").json()["einstellungen"]["take_profit_pct"] == 60
