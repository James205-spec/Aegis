"""Wal-Radar: starke Wallets finden, prüfen und als Kaufsignal nutzen (0.78.0).

Erfolgreiche frühe Käufer werden erst nach dem Verkauf untersucht (spart Rechenleistung). Auffällig gute Wallets können
danach selbst als Kaufsignal dienen.

So läuft es:

1. **Nach jedem Verkauf** schaut Ægis auf die frühen Käufer dieses Coins (wer hat in den ersten Minuten gekauft, wann
   wieder verkauft, mit welchem Ergebnis). Das kostet nichts extra – die Trades kennt der Sniper schon.
2. **Dicke Fische** (großes eigenes Ergebnis oder großer Einsatz) werden genauer inspiziert: ihr früherer Verlauf. Das
   ist die teure Abfrage – darum nur für wenige Wallets und nur nach einem Verkauf.
3. **Bewertet wird, was ein Kopierer bekommt, nicht was die Wallet selbst verdient.** Die Studien sind eindeutig: Viele
   Wallets mit tollem eigenen Ergebnis lassen ihre Kopierer verlieren – sie kaufen zuerst, die Kopierer treiben den Kurs,
   die Wallet verkauft in diese Käufe (Lockvögel). Kopiert wird nur, wer mit unserer Verzögerung im Schnitt gewinnt
   (t-Wert über 1,645 wie in der UCL-Studie) und selten Lockvogel-Muster zeigt. Cluster- und Entwickler-Wallets nie.
4. **Gefolgte Wallets** meldet der Strom in Echtzeit (``subscribeAccountTrade``); der Sniper kauft nach der Scam- und
   Ketten-Prüfung sofort mit – ohne Modell-Wartezeit. Verlieren unsere Kopien, wird automatisch entfolgt.
"""
from __future__ import annotations

import math
import time
from typing import Any

from ..core import Core

FRUEH_S = 600          # „frühe Käufer“: in den ersten 10 Minuten
MIN_SOL = 0.3          # kleiner zählt nicht
DICK_EIGEN = 0.5       # +50 % eigenes Ergebnis …
DICK_SOL = 1.0         # … oder mindestens 1 SOL Einsatz macht einen dicken Fisch
MAX_INSPEKTION = 6     # teure Verlaufs-Abfragen je Verkauf höchstens


def _stats(rows: list[float]) -> tuple[int, float, float, float]:
    n = len(rows)
    if not n:
        return 0, 0.0, 0.0, 0.0
    mean = sum(rows) / n
    sd = math.sqrt(sum((r - mean) ** 2 for r in rows) / (n - 1)) if n > 1 else 0.0
    if n < 2:  # ein Trade ist kein Beleg
        return n, mean, 0.0, 0.0
    t = mean / (sd / math.sqrt(n)) if sd > 0 else (3.0 if mean > 0 else 0.0)
    return n, mean, sd, t


def bewerten(eintraege: list[dict], min_trades: int, min_t: float, min_kopie_pct: float) -> dict:
    """Score aus den bisherigen Trades einer Wallet: Kopie-Ergebnis im Schnitt, t-Wert, Lockvogel-Quote."""
    copy = [e["kopie"] for e in eintraege]
    own = [e["eigen"] for e in eintraege]
    n, mean, _sd, t = _stats(copy)
    lock = sum(1 for e in eintraege if e["eigen"] > 0.05 and e["kopie"] < -0.05) / n if n else 0.0
    eigen = sum(own) / n if n else 0.0
    gut = n >= min_trades and t >= min_t and mean * 100 >= min_kopie_pct and lock < 0.3
    return {"trades": n, "kopie_pct": round(mean * 100, 2), "eigen_pct": round(eigen * 100, 2), "t": round(t, 2),
            "lockvogel_pct": round(lock * 100, 1), "gut": gut,
            "score": round(max(0.0, t) * (1 - lock) * (1 if mean > 0 else 0.3), 2)}


async def _kurs(markt, mint: str, ts: float) -> float | None:
    try:
        return await markt.preis(mint, ts)
    except Exception:  # noqa: BLE001
        return None


async def inspizieren(core: Core, lauf: str, markt, pos: dict, cfg: dict, ts: float, latenz_s: float,
                      verbunden: set | None = None) -> list[dict]:
    """Nach einem Verkauf: frühe Käufer des Coins bewerten, dicke Fische genauer ansehen. Gibt neue/aktualisierte
    Wallets zurück."""
    if not hasattr(markt, "kaeufer_verlauf"):
        return []
    trades = markt.kaeufer_verlauf(pos["mint"])
    if not trades:
        return []
    verbunden = verbunden or set()
    first_ts = min(t for rows in trades.values() for t, *_ in rows)
    wcfg = cfg["strategie"]
    fee = 0.0125
    found: list[tuple[float, str, dict]] = []
    for addr, rows in trades.items():
        buys = [r for r in rows if r[1] > 0]
        if not buys or buys[0][0] - first_ts > FRUEH_S or sum(r[2] for r in buys) < MIN_SOL:
            continue
        if addr in verbunden or addr == pos.get("ersteller"):
            continue
        spent = sum(r[2] for r in buys)
        got = sum(r[2] for r in rows if r[1] < 0)
        held = sum(r[1] * r[3] for r in rows)
        last = await _kurs(markt, pos["mint"], ts)
        sol_usd = getattr(markt, "sol_usd", 75.0)
        rest = max(held, 0.0) * (last or 0) / sol_usd
        own = (got + rest) / spent - 1 if spent else 0.0
        entry = await _kurs(markt, pos["mint"], buys[0][0] + latenz_s)
        sells = [r for r in rows if r[1] < 0]
        exit_ts = (sells[0][0] + latenz_s) if sells else ts
        exit_p = await _kurs(markt, pos["mint"], exit_ts)
        copy = (exit_p / entry) * (1 - fee) ** 2 - 1 if entry and exit_p else -1.0
        found.append((own, addr, {"eigen": round(max(own, -1.0), 4), "kopie": round(max(copy, -1.0), 4), "ts": ts,
                                  "mint": pos["mint"], "symbol": pos.get("symbol", ""), "sol": round(spent, 3)}))
    found.sort(key=lambda item: item[0], reverse=True)
    out = []
    inspected = 0
    for own, addr, entry in found[:25]:
        row = core.db.one("SELECT * FROM trading_wallets WHERE id = ?", (f"{lauf}:{addr}",))
        dick = own >= DICK_EIGEN or entry["sol"] >= DICK_SOL or entry["kopie"] >= 0.3
        if not row and not dick:
            continue
        import json

        hist = json.loads(row["verlauf"]) if row else []
        hist.append(entry)
        quelle = row["quelle"] if row else "Käufer von " + (pos.get("symbol") or "?")
        if dick and not (row and row["inspiziert"]) and inspected < MAX_INSPEKTION and hasattr(markt, "wallet_historie"):
            inspected += 1
            try:
                earlier = await markt.wallet_historie(addr)
            except Exception:  # noqa: BLE001
                earlier = []
            hist = earlier + hist
            insp = 1
        else:
            insp = row["inspiziert"] if row else 0
        hist = hist[-80:]
        score = bewerten(hist, wcfg["copy_min_trades"], wcfg["copy_min_t"], wcfg["copy_min_kopie_pct"])
        status = row["status"] if row else "beobachten"
        if status not in ("gesperrt_hand", "folgen_hand"):
            if score["lockvogel_pct"] >= 50 and score["trades"] >= 5:
                status = "gesperrt"
            elif score["gut"] and wcfg.get("wale_auto_folgen"):
                status = "folgen"
            elif status == "folgen" and not score["gut"]:
                status = "beobachten"
        core.db.x("INSERT INTO trading_wallets(id, lauf, adresse, gefunden, zuletzt, quelle, verlauf, inspiziert, trades, "
                  "kopie_pct, eigen_pct, t, lockvogel_pct, score, status) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?) "
                  "ON CONFLICT(id) DO UPDATE SET zuletzt = excluded.zuletzt, verlauf = excluded.verlauf, "
                  "inspiziert = excluded.inspiziert, trades = excluded.trades, kopie_pct = excluded.kopie_pct, "
                  "eigen_pct = excluded.eigen_pct, t = excluded.t, lockvogel_pct = excluded.lockvogel_pct, "
                  "score = excluded.score, status = excluded.status",
                  (f"{lauf}:{addr}", lauf, addr, ts, ts, quelle, json.dumps(hist), insp, score["trades"], score["kopie_pct"],
                   score["eigen_pct"], score["t"], score["lockvogel_pct"], score["score"], status))
        out.append({"adresse": addr, **score, "status": status, "neu": row is None})
    return out


def kopie_ergebnis(core: Core, lauf: str, adresse: str, pnl_pct: float, cfg: dict) -> str:
    """Unser echtes Ergebnis einer Kopie zählt mit; verlieren unsere Kopien, wird entfolgt."""
    row = core.db.one("SELECT * FROM trading_wallets WHERE id = ?", (f"{lauf}:{adresse}",))
    if not row:
        return ""
    n = row["unsere_n"] + 1
    total = row["unsere_summe"] + pnl_pct
    status = row["status"]
    if status == "folgen" and n >= 4 and total / n < -5:
        status = "beobachten"
    core.db.x("UPDATE trading_wallets SET unsere_n = ?, unsere_summe = ?, status = ? WHERE id = ?",
              (n, total, status, f"{lauf}:{adresse}"))
    return status


def folge(core: Core, lauf: str) -> set[str]:
    rows = core.db.q("SELECT adresse FROM trading_wallets WHERE lauf = ? AND status IN ('folgen', 'folgen_hand')", (lauf,))
    return {r["adresse"] for r in rows}


def liste(core: Core, lauf: str, limit: int = 100) -> list[dict]:
    rows = core.db.q("SELECT id, lauf, adresse, gefunden, zuletzt, quelle, inspiziert, trades, kopie_pct, eigen_pct, t, "
                     "lockvogel_pct, score, status, unsere_n, unsere_summe FROM trading_wallets WHERE lauf = ? "
                     "ORDER BY CASE WHEN status LIKE 'folgen%' THEN 0 WHEN status = 'beobachten' THEN 1 ELSE 2 END, "
                     "score DESC LIMIT ?", (lauf, limit))
    for r in rows:
        r["unsere_pct"] = round(r["unsere_summe"] / r["unsere_n"], 2) if r["unsere_n"] else None
    return rows


def setzen(core: Core, lauf: str, adresse: str, status: str) -> None:
    """Von Hand folgen/entfolgen/sperren. „folgen_hand“ übersteht die automatische Bewertung."""
    if status not in ("folgen_hand", "beobachten", "gesperrt_hand"):
        raise ValueError("Unbekannter Status.")
    now = time.time()
    core.db.x("INSERT INTO trading_wallets(id, lauf, adresse, gefunden, zuletzt, quelle, status) VALUES(?,?,?,?,?,?,?) "
              "ON CONFLICT(id) DO UPDATE SET status = excluded.status, zuletzt = excluded.zuletzt",
              (f"{lauf}:{adresse}", lauf, adresse, now, now, "von Hand", status))


def kurz(addr: str) -> str:
    return f"{addr[:4]}…{addr[-4:]}" if len(addr) > 10 else addr


def info(row: dict[str, Any]) -> str:
    return (f"{kurz(row['adresse'])}: Kopie Ø {row['kopie_pct']:+.1f} % über {row['trades']} Trades "
            f"(t {row['t']:.1f}, Lockvogel {row['lockvogel_pct']:.0f} %)")
