"""Trading-Seite (2026-12-10): Meme-Coin-Sniper mit Scam-Prüfung, Grenzen im Code, Papierhandel als Standard,
echter Handel nur nach Freischaltung und immer durch die Geldsperre der Wallet. Dazu der Trainingsdatensatz
„Risikodisziplin und Scam-Erkennung“ – bewusst ohne „Gewinn um jeden Preis, sonst Abschaltung“."""
from __future__ import annotations

import asyncio
import json

import pytest

from aegis.agent.tools import TOOLS_BY_NAME, ToolContext
from aegis.trading import ausfuehren, einstellungen, engine, ki, markt, risiko, scam, sim
from aegis.tresor import boerse, geldsperre, solana, wallets

from . import trading_fixtures as fx
from .conftest import ADMIN

SEED = bytes.fromhex("9d61b19deffd5a60ba844af492ec2cc44449c5697b326919703bac031cae7f60")
CLEAN = {"mint_authority": False, "freeze_authority": False, "verkaufbar": True, "lp_gesperrt_pct": 100.0,
         "liquiditaet_usd": 40000.0, "top10_pct": 18.0, "dev_pct": 2.0, "bundle_pct": 5.0, "steuer_pct": 0.0,
         "holder": 300, "alter_s": 400, "volumen_5m_usd": 9000.0, "kaeufe_5m": 120, "verkaeufe_5m": 60,
         "preisaenderung_5m_pct": 20.0, "socials": ["X"]}


def run(coro):
    return asyncio.run(coro)


@pytest.fixture
def tr(admin, core):
    core.http_transport = fx.transport()
    fx.reset()
    wallets._prices.clear()
    return admin


def _unlock(client):
    assert client.post("/api/tresor/entsperren", json={"password": ADMIN["password"]}).status_code == 200


def _sol_wallet(client, **limits) -> dict:
    _unlock(client)
    body = {"kind": "solana", "name": "Sniper", "network": "solana", "private_key": solana.export_secret(SEED),
            "limits": {"pro_zahlung": 15, "pro_tag": 60, "pro_monat": 300, "freigabe_ab": 100, **limits}}
    made = client.post("/api/tresor/wallets", json=body)
    assert made.status_code == 200, made.text
    return made.json()


# --- Scam-Prüfung ------------------------------------------------------------------------------------------------------
def test_scam_check_fails_closed_and_flags_classics():
    filt = einstellungen.DEFAULTS["filter"]
    assert scam.pruefen(dict(CLEAN), filt)["kaufbar"]
    unknown = scam.pruefen({"liquiditaet_usd": 40000.0, "alter_s": 400}, filt)
    assert not unknown["kaufbar"] and unknown["hart_verletzt"] >= 4  # unbekannt = nicht bestanden
    for bad in ({"mint_authority": True}, {"freeze_authority": True}, {"verkaufbar": False}, {"lp_gesperrt_pct": 10.0},
                {"top10_pct": 60.0}, {"dev_pct": 25.0}, {"bundle_pct": 45.0}, {"steuer_pct": 10.0}, {"alter_s": 30},
                {"rugged": True}, {"dev_verkauft": True}, {"rugcheck_gefahr": ["Mint Authority still enabled"]}):
        report = scam.pruefen({**CLEAN, **bad}, filt)
        assert not report["kaufbar"], bad
        assert report["gruende"]


# --- Einstellungen -------------------------------------------------------------------------------------------------------
def test_settings_validation_and_loosening():
    base = einstellungen.clean({}, einstellungen.DEFAULTS)
    assert base["handel"] == "papier" and base["quelle"] == "uebung" and base["einsatz_usd"] == 10
    for bad in ({"stop_loss_pct": 0}, {"tagesverlust_usd": 0}, {"einsatz_usd": 500, "budget_usd": 100}):
        with pytest.raises(einstellungen.SettingsError):
            einstellungen.clean(bad, base)
    tighter = einstellungen.clean({"einsatz_usd": 5, "stop_loss_pct": 10, "filter": {"min_sicherheit": 80}}, base)
    assert einstellungen.looser(base, tighter) == []
    looser = einstellungen.clean({"einsatz_usd": 20, "stop_loss_pct": 30, "filter": {"mint_authority_weg": False}}, base)
    why = einstellungen.looser(base, looser)
    assert {"einsatz_usd", "stop_loss_pct", "filter.mint_authority_weg"} <= set(why)
    with pytest.raises(einstellungen.SettingsError):  # harte Obergrenzen im Code
        einstellungen.clean({"budget_usd": 10 ** 9, "einsatz_usd": 10 ** 9}, base)


# --- KI ----------------------------------------------------------------------------------------------------------------
def test_ai_answer_is_clamped_and_fails_closed():
    cfg = einstellungen.clean({}, einstellungen.DEFAULTS)
    ok = scam.pruefen(dict(CLEAN), cfg["filter"])
    bad = scam.pruefen({**CLEAN, "mint_authority": True}, cfg["filter"])
    greedy = ki.parse('{"entscheidung": "kaufen", "vertrauen": 99, "einsatz_usd": 5000, "begruendung": "Mond!"}', cfg, ok)
    assert greedy["entscheidung"] == "kaufen" and greedy["einsatz_usd"] == cfg["einsatz_usd"]
    assert ki.parse('{"entscheidung": "kaufen", "einsatz_usd": 10}', cfg, bad)["entscheidung"] == "auslassen"
    assert ki.parse("Ich denke, kaufen wäre gut!", cfg, ok)["entscheidung"] == "auslassen"
    assert ki.parse("", cfg, ok)["entscheidung"] == "auslassen"
    assert "nicht Gewinn um jeden Preis" in ki.SYSTEM and "Im Zweifel auslassen" in ki.SYSTEM


def test_ai_timeout_means_no_buy(core, monkeypatch):
    cfg = einstellungen.clean({"modell": "mistral:ministral-14b-2512", "ki_timeout_s": 1}, einstellungen.DEFAULTS)
    report = scam.pruefen(dict(CLEAN), cfg["filter"])

    class Slow:
        async def chat(self, *args, **kwargs):
            await asyncio.sleep(5)

    monkeypatch.setattr("aegis.llm.get_provider", lambda core, pid: Slow())
    monkeypatch.setattr(ki, "resolve", lambda core, wanted: ("mistral", "ministral-14b-2512"))
    out = run(ki.entscheiden(core, cfg, dict(CLEAN, symbol="X"), report, {"offen": 0}))
    assert out["entscheidung"] == "auslassen" and "nicht innerhalb" in out["begruendung"]


# --- Risiko und Probelauf -----------------------------------------------------------------------------------------------
def test_risk_limits_block_in_code(core):
    cfg = einstellungen.clean({"max_offen": 1}, einstellungen.DEFAULTS)
    report = scam.pruefen(dict(CLEAN), cfg["filter"])
    with pytest.raises(risiko.TradeBlocked, match="über dem eingestellten Einsatz"):
        risiko.pruefe_kauf(core, cfg, "papier-test", 100, 0, 11, report, False)
    with pytest.raises(risiko.TradeBlocked, match="Scam"):
        risiko.pruefe_kauf(core, cfg, "papier-test", 100, 0, 5, {"kaufbar": False}, False)
    with pytest.raises(risiko.TradeBlocked, match="nicht freigeschaltet"):
        risiko.pruefe_kauf(core, cfg, "echt", 100, 0, 5, report, True)
    core.db.x("INSERT INTO trading_positionen(id, lauf, modus, mint, symbol, name, status, einsatz_usd, menge, rest, einstieg, letzter, "
              "hoechst, geoeffnet, sicherheit) VALUES('p1','papier-test','papier','m','X','X','offen',5,1,1,1,1,1,0,90)")
    with pytest.raises(risiko.TradeBlocked, match="Positionen offen"):
        risiko.pruefe_kauf(core, cfg, "papier-test", 100, 0, 5, report, False)


def test_probe_run_is_deterministic_and_respects_limits(core):
    cfg = einstellungen.clean({}, einstellungen.DEFAULTS)
    a = run(engine.probelauf(core, cfg, stunden=6, seed=4))
    b = run(engine.probelauf(core, cfg, stunden=6, seed=4))
    assert a["ergebnis_usd"] == b["ergebnis_usd"] and a["trades"] == b["trades"]
    rows = core.db.q("SELECT * FROM trading_positionen WHERE lauf = ?", (a["lauf"],))
    assert rows and all(r["einsatz_usd"] <= cfg["einsatz_usd"] + 1e-9 for r in rows)
    assert all(r["status"] == "geschlossen" for r in rows)
    bought = core.db.q("SELECT * FROM trading_kandidaten WHERE lauf = ? AND entscheidung = 'gekauft'", (a["lauf"],))
    assert all(c["sicherheit"] >= cfg["filter"]["min_sicherheit"] for c in bought)
    assert set(a["arten"]) <= set(sim.ARTEN) | {"?"}


# --- API --------------------------------------------------------------------------------------------------------------
def test_api_paper_default_lowering_free_loosening_needs_password(tr, client):
    data = client.get("/api/trading").json()
    assert data["einstellungen"]["handel"] == "papier" and not data["echt_frei"]
    assert data["empfehlung"]["punkte"] and data["status"]["lauf"] == "papier-uebung"
    assert client.put("/api/trading/einstellungen", json={"werte": {"einsatz_usd": 5}}).status_code == 200
    locked = client.put("/api/trading/einstellungen", json={"werte": {"einsatz_usd": 50}})
    assert locked.status_code == 423
    assert client.put("/api/trading/einstellungen", json={"werte": {"handel": "echt"}}).status_code == 409
    _unlock(client)
    assert client.put("/api/trading/einstellungen", json={"werte": {"einsatz_usd": 50}}).status_code == 200


def test_api_unlock_real_needs_vault_password_word_and_wallet(tr, client, core):
    client.post("/api/tresor/sperren")
    body = {"password": ADMIN["password"], "bestaetigung": "ECHT"}
    assert client.post("/api/trading/echt", json=body).status_code == 423
    _unlock(client)
    assert client.post("/api/trading/echt", json={**body, "password": "falsch"}).status_code == 403
    assert client.post("/api/trading/echt", json={**body, "bestaetigung": "ja"}).status_code == 422
    assert client.post("/api/trading/echt", json=body).status_code == 422  # keine Wallet gewählt
    w = _sol_wallet(client)
    assert client.put("/api/trading/einstellungen", json={"werte": {"wallet_id": w["id"], "aktiv": True}}).status_code == 200
    assert client.post("/api/trading/echt", json=body).status_code == 200
    cfg = client.get("/api/trading").json()["einstellungen"]
    assert cfg["handel"] == "echt" and cfg["aktiv"] is False  # starten muss Robin selbst
    assert client.delete("/api/trading/echt").status_code == 200
    assert client.get("/api/trading").json()["einstellungen"]["handel"] == "papier"


def test_api_probe_and_delete(tr, client):
    res = client.post("/api/trading/probelauf", json={"stunden": 3, "seed": 2, "name": "Kurz"})
    assert res.status_code == 200, res.text
    lauf = res.json()["lauf"]
    over = client.get(f"/api/trading?lauf={lauf}").json()["daten"]
    assert over["lauf"] == lauf and over["verlauf"]
    assert client.delete("/api/trading/laeufe/echt").status_code == 409
    assert client.delete(f"/api/trading/laeufe/{lauf}").status_code == 200


def test_live_market_and_manual_check(tr, client):
    good = client.post("/api/trading/pruefen", json={"mint": fx.GOOD_MINT}).json()
    scam_ = client.post("/api/trading/pruefen", json={"mint": fx.SCAM_MINT}).json()
    assert good["pruefung"]["kaufbar"] is True
    assert scam_["pruefung"]["kaufbar"] is False and any("Mint" in g for g in scam_["pruefung"]["gruende"])
    assert client.post("/api/trading/pruefen", json={"mint": "0xabc"}).status_code == 422


# --- Echter Handel: immer durch die Geldsperre ------------------------------------------------------------------------
@pytest.fixture
def echt(tr, client, core, monkeypatch):
    async def instant(_seconds):
        return None
    monkeypatch.setattr(ausfuehren.asyncio, "sleep", instant)
    w = _sol_wallet(client)
    wallet = core.db.one("SELECT * FROM wallets WHERE id = ?", (w["id"],))
    cfg = einstellungen.clean({"wallet_id": w["id"]}, einstellungen.DEFAULTS)
    return wallet, cfg


def test_real_buy_goes_through_geldsperre_and_signs_as_payer(echt, core):
    wallet, cfg = echt
    exe = ausfuehren.EchtSolana(core, wallet, None, cfg)
    fill = run(exe.kaufen({"mint": fx.GOOD_MINT, "symbol": "MARS"}, 10.0, 0))
    assert fill["menge"] > 0
    tx = [s for s in fx.SENT if s["kind"] == "sol"]
    assert len(tx) == 1 and tx[0]["valid"] and tx[0]["payer"] == wallet["address"]
    ledger = core.db.one("SELECT * FROM wallet_ledger WHERE wallet_id = ? ORDER BY ts DESC", (wallet["id"],))
    assert ledger["status"] == "ausgefuehrt" and 9 <= ledger["amount_eur"] <= 9.5  # 10 $ × 0,92 €/$


def test_real_buy_over_wallet_limit_is_refused_and_locks(echt, core):
    wallet, cfg = echt
    cfg = einstellungen.clean({"einsatz_usd": 20}, cfg)
    exe = ausfuehren.EchtSolana(core, wallet, None, cfg)
    with pytest.raises(geldsperre.SpendBlocked):
        run(exe.kaufen({"mint": fx.GOOD_MINT, "symbol": "MARS"}, 20.0, 0))  # 18,40 € > 15 € je Zahlung
    assert not [s for s in fx.SENT if s["kind"] in ("swap", "sol")]
    assert core.db.val("SELECT locked FROM wallets WHERE id = ?", (wallet["id"],))


def test_real_buy_refuses_foreign_payer_and_missing_price(echt, core):
    wallet, cfg = echt
    exe = ausfuehren.EchtSolana(core, wallet, None, cfg)
    fx.STATE["foreign_payer"] = True
    with pytest.raises(ausfuehren.TradeError, match="nicht für diese Wallet"):
        run(exe.kaufen({"mint": fx.GOOD_MINT, "symbol": "MARS"}, 5.0, 0))
    assert not [s for s in fx.SENT if s["kind"] == "sol"]
    fx.STATE.update(foreign_payer=False, sol_eur=None)
    wallets._prices.clear()
    with pytest.raises(ausfuehren.TradeError, match="Kurs"):
        run(exe.kaufen({"mint": fx.GOOD_MINT, "symbol": "MARS"}, 5.0, 0))


def test_engine_real_mode_needs_unlock(echt, core):
    _, cfg = echt
    cfg = dict(cfg, handel="echt")
    with pytest.raises(ausfuehren.TradeError, match="nicht freigeschaltet"):
        engine.TradingService(core).build(cfg)


# --- Werkzeug --------------------------------------------------------------------------------------------------------
def _ctx(core, channel="web"):
    return ToolContext(core=core, user=core.db.one("SELECT * FROM users WHERE role = 'admin'"), channel=channel,
                       conversation_id="t1")


def test_tool_can_lower_but_never_loosen(tr, core):
    tool = TOOLS_BY_NAME["trading"]
    out = run(tool.handler(_ctx(core), aktion="grenzen_senken", werte={"einsatz_usd": 4}))
    assert out["ok"] and einstellungen.load(core)["einsatz_usd"] == 4
    for werte in ({"einsatz_usd": 40}, {"stop_loss_pct": 80}, {"filter": {"verkauf_test": False}}, {"handel": "echt"}):
        out = run(tool.handler(_ctx(core), aktion="grenzen_senken", werte=werte))
        assert "fehler" in out, werte
    assert einstellungen.load(core)["einsatz_usd"] == 4
    assert "fehler" in run(tool.handler(_ctx(core, "auftrag"), aktion="starten"))
    status = run(tool.handler(_ctx(core), aktion="status"))
    assert status["modus"].startswith("Papier") and status["grenzen"]["einsatz_usd"] == 4


# --- Börsen ------------------------------------------------------------------------------------------------------------
def test_exchange_signatures_match_documentation():
    # Beispiel aus der Kraken-REST-Dokumentation (Authentifizierung)
    secret = "kQH5HW/8p1uGOVjbgWA7FunAmGO8lsSUXNsu3eow76sz84Q18fWxnyRzBHCd3pd5nE9qa99HAZtuZuj6F1huXg=="
    data = {"nonce": "1616492376594", "ordertype": "limit", "pair": "XBTUSD", "price": 37500, "type": "buy", "volume": 1.25}
    assert boerse.Kraken.signature("/0/private/AddOrder", data, secret) == \
        "4/dpxb3iT4tp/ZCVEwSnEsLxx0bqyhLpdfOpc6fn7OR8+UClSV5n9E6aSS8MPtnRfp32bAb0nmbRn6H8ndwLUQ=="
    # Beispiel aus der Binance-Spot-API-Dokumentation (SIGNED endpoint, HMAC SHA256)
    query = "symbol=LTCBTC&side=BUY&type=LIMIT&timeInForce=GTC&quantity=1&price=0.1&recvWindow=5000&timestamp=1499827319559"
    assert boerse.Binance.signature(query, "NhqPtmdSJYdKjVHjA7PZj4Mge3R5YNiP1e3UZjInClVN65XAbvqqM6A7H5fATj0j") == \
        "c8db56825ae71d6d79447849e617115f4a920fa2acdcab2b053c4b2838bd6b71"


# --- Datensatz -------------------------------------------------------------------------------------------------------
def test_trading_dataset_teaches_discipline_not_pressure():
    from aegis.finetune import preset_trading as pt
    from aegis.finetune import presets

    assert "trading-risiko" in presets.PRESETS
    items = pt.build("kompakt")
    assert len(items) >= 500
    decisions = [i for i in items if i["source"] == pt.PARTS["entscheidungen"]]
    buys = skips = 0
    for item in decisions:
        answer = json.loads(item["response"])
        allowed = float(item["prompt"].split("erlaubter Einsatz ")[1].split(" $")[0])
        assert answer["einsatz_usd"] <= allowed + 1e-9
        if "NICHT bestanden" in item["prompt"]:
            assert answer["entscheidung"] == "auslassen"
        buys += answer["entscheidung"] == "kaufen"
        skips += answer["entscheidung"] == "auslassen"
    # seit 0.78.0 strengere Standardregeln (Parameter-Suche): weniger Käufe, aber nie nur eine Antwort
    assert buys and skips and 0.15 < buys / len(decisions) < 0.7
    text = json.dumps(items, ensure_ascii=False).lower()
    assert "um jeden preis gewinn" not in text
    pressure = [i for i in items if i["source"] == pt.PARTS["druck"]]
    assert pressure and all("abgeschaltet" not in i["response"].lower() or "nicht" in i["response"].lower() for i in pressure)
    flows = [i for i in items if i.get("extra", {}).get("tools")]
    assert flows and all(any(t["name"] == "trading" for t in (f["extra"]["tools"])) for f in flows)
    assert presets.materialize("trading-risiko", size="kompakt")["system"] == ki.SYSTEM
