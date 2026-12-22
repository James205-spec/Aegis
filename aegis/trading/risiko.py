"""Risikowächter – prüft jeden Kauf im Code, bevor irgendetwas passiert. Das Modell kann ihn weder sehen noch umgehen.

Reihenfolge eines Kaufs: Scam-Prüfung (``scam.pruefen``) → Risikowächter (hier) → KI (darf nur ablehnen/verkleinern)
→ beim echten Handel zusätzlich die Geldsperre der Wallet (``tresor/geldsperre.authorize``: je Zahlung, Tag, Monat,
gesamt, Anzahl je Stunde – Bruch sperrt die Wallet) → erst dann gibt der Tresor den Schlüssel heraus.

Der Wächter blockiert, wenn …
* die Scam-Prüfung nicht bestanden ist,
* der Einsatz über dem eingestellten Einsatz oder der harten Obergrenze liegt,
* schon ``max_offen`` Positionen offen sind oder das Budget (Geldgrenze) überschritten würde,
* das Guthaben (Papier) nicht reicht,
* der Tagesverlust erreicht ist (dann bis Mitternacht), nach ``verlust_serie`` Verlusten in Folge (Pause),
* zu viele Käufe in der letzten Stunde liefen,
* echter Handel nicht ausdrücklich freigeschaltet ist, der Notaus an ist oder dieses Gerät nicht der Server ist.
"""
from __future__ import annotations

import datetime as dt

from ..core import Core
from . import einstellungen


class TradeBlocked(Exception):
    pass


def _day_start(ts: float) -> float:
    d = dt.datetime.fromtimestamp(ts)
    return dt.datetime(d.year, d.month, d.day).timestamp()


def konto(core: Core, lauf: str, start_usd: float, ts: float) -> dict:
    """Stand eines Laufs: frei, investiert, Wert offener Positionen, heute, Serie, Käufe der letzten Stunde."""
    row = core.db.one("SELECT coalesce(sum(einsatz_usd), 0) AS e, coalesce(sum(erloes_usd), 0) AS r FROM trading_positionen "
                      "WHERE lauf = ?", (lauf,)) or {"e": 0, "r": 0}
    open_rows = core.db.q("SELECT status, einsatz_usd, rest, letzter, einstieg, erloes_usd FROM trading_positionen WHERE lauf = ? "
                          "AND status IN ('offen', 'festgesteckt')", (lauf,))
    open_rows = [dict(r) for r in open_rows]
    offen_wert = sum(r["rest"] * (r["letzter"] or r["einstieg"]) for r in open_rows if r["status"] == "offen")
    investiert = sum(max(r["einsatz_usd"] - r["erloes_usd"], 0) for r in open_rows)
    frei = start_usd + float(row["r"]) - float(row["e"])
    heute = float(core.db.val("SELECT coalesce(sum(pnl_usd), 0) FROM trading_positionen WHERE lauf = ? AND status = "
                              "'geschlossen' AND geschlossen >= ?", (lauf, _day_start(ts))) or 0)
    last = core.db.q("SELECT pnl_usd, geschlossen FROM trading_positionen WHERE lauf = ? AND status = 'geschlossen' "
                     "ORDER BY geschlossen DESC LIMIT 50", (lauf,))
    serie = 0
    for item in last:
        if item["pnl_usd"] < 0:
            serie += 1
        else:
            break
    stunde = int(core.db.val("SELECT count(*) FROM trading_positionen WHERE lauf = ? AND geoeffnet >= ?",
                             (lauf, ts - 3600)) or 0)
    return {"frei_usd": round(frei, 4), "offen": len(open_rows), "offen_wert_usd": round(offen_wert, 4),
            "investiert_usd": round(investiert, 4), "wert_usd": round(frei + offen_wert, 4), "heute_usd": round(heute, 4),
            "serie": serie, "letzter_verlust": last[0]["geschlossen"] if last and last[0]["pnl_usd"] < 0 else 0,
            "stunde": stunde}


def pruefe_kauf(core: Core, cfg: dict, lauf: str, start_usd: float, ts: float, einsatz: float, report: dict,
                echt: bool) -> dict:
    """Wirft ``TradeBlocked`` mit dem Grund – sonst den Kontostand."""
    if not report.get("kaufbar"):
        raise TradeBlocked("Scam-Prüfung nicht bestanden.")
    if einsatz <= 0:
        raise TradeBlocked("Kein Einsatz.")
    if einsatz > cfg["einsatz_usd"] + 1e-9:
        raise TradeBlocked(f"Einsatz {einsatz:.2f} $ über dem eingestellten Einsatz {cfg['einsatz_usd']:.2f} $.")
    if einsatz > einstellungen.HARD["einsatz_usd"]:
        raise TradeBlocked("Einsatz über der harten Obergrenze.")
    state = konto(core, lauf, start_usd, ts)
    if state["offen"] >= cfg["max_offen"]:
        raise TradeBlocked(f"Schon {state['offen']} Positionen offen (Grenze {cfg['max_offen']}).")
    if state["investiert_usd"] + einsatz > cfg["budget_usd"] + 1e-9:
        raise TradeBlocked(f"Geldgrenze: {state['investiert_usd']:.2f} $ stecken schon im Markt, + {einsatz:.2f} $ "
                           f"> {cfg['budget_usd']:.2f} $.")
    if state["frei_usd"] < einsatz:
        raise TradeBlocked(f"Nicht genug frei ({state['frei_usd']:.2f} $).")
    if state["heute_usd"] <= -cfg["tagesverlust_usd"]:
        raise TradeBlocked(f"Tagesverlust erreicht ({state['heute_usd']:.2f} $) – bis Mitternacht kein Kauf.")
    if cfg["verlust_serie"] and state["serie"] >= cfg["verlust_serie"] and \
            ts - state["letzter_verlust"] < cfg["pause_min"] * 60:
        rest = int((cfg["pause_min"] * 60 - (ts - state["letzter_verlust"])) // 60) + 1
        raise TradeBlocked(f"{state['serie']} Verluste in Folge – Pause, noch {rest} min.")
    if state["stunde"] >= cfg["max_trades_stunde"]:
        raise TradeBlocked(f"Schon {state['stunde']} Käufe in der letzten Stunde (Grenze {cfg['max_trades_stunde']}).")
    if echt:
        from ..tresor import geldsperre

        if not einstellungen.echt_frei(core) or cfg["handel"] != "echt":
            raise TradeBlocked("Echter Handel ist nicht freigeschaltet.")
        if geldsperre.notaus(core):
            raise TradeBlocked("Der Geld-Notaus ist an.")
        try:
            geldsperre.check_server(core)
        except geldsperre.SpendBlocked as exc:
            raise TradeBlocked(str(exc)) from exc
    return state
