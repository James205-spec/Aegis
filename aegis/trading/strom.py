"""Echtzeit-Strom für den echten Markt (0.78.0): neue Pump.fun-Coins, ihre Trades und die Käufe gefolgter Wallets.

Der Sniper muss schneller entscheiden und handeln als ein Mensch. DexScreener zeigt neue Coins erst nach Minuten. Deshalb hört Ægis im echten Markt
direkt mit: über den WebSocket von PumpPortal (``wss://pumpportal.fun/api/data``):

* ``subscribeNewToken`` – jeder neue Coin in Sekundenbruchteilen, mit Ersteller, erstem Kauf und Kurvenstand,
* ``subscribeTokenTrade`` – alle Trades der Coins, die gerade beobachtet oder gehalten werden (Kurve, Käufer,
  Verkäufe des Entwicklers für den Notfall-Verkauf),
* ``subscribeAccountTrade`` – alle Trades gefolgter Wallets (Wal-Signal), ebenfalls in Echtzeit.

Aus den Trades rechnet der Strom dieselben Merkmale wie der Übungsmarkt (Kurven-Fortschritt, Tempo, neue Käufer,
Halter, Käufer im Erstellungsblock) – so laufen Schwung, Ketten-Scan und Wal-Radar im echten Markt mit demselben Code.
Ohne Netz oder ohne ``websockets`` meldet der Strom nichts (kein Kauf).

Live ungetestet (Sandbox ohne Zugang zu pumpportal.fun). Feldnamen nach der PumpPortal-Doku: ``mint``, ``txType``
(create/buy/sell), ``traderPublicKey``, ``solAmount``, ``tokenAmount``, ``vSolInBondingCurve``,
``vTokensInBondingCurve``, ``marketCapSol``, ``name``, ``symbol``, ``pool``.
"""
from __future__ import annotations

import asyncio
import bisect
import json
import logging
import time
from dataclasses import dataclass, field
from typing import Any

from .sim import GRAD_SOL, SUPPLY, V_SOL0

log = logging.getLogger("aegis.trading.strom")
URL = "wss://pumpportal.fun/api/data"
MAX_COINS = 3000
WATCH_LIMIT = 60


@dataclass
class StromCoin:
    mint: str
    symbol: str
    name: str
    start: float
    ersteller: str
    trades: list = field(default_factory=list)   # (ts, wallet, side, sol, tokens, vsol, vtok, pool)
    phase: str = "kurve"


def merkmale(coin: StromCoin, ts: float, sol_usd: float) -> dict[str, Any]:
    """Merkmale aus den beobachteten Trades – gleiche Felder wie ``PumpSim._daten``."""
    rows = [t for t in coin.trades if t[0] <= ts]
    last = rows[-1] if rows else None
    vsol = last[5] if last and last[5] else V_SOL0
    vtok = last[6] if last and last[6] else SUPPLY * 1.073
    price_sol = vsol / vtok if vtok else 0.0
    phase = "pumpswap" if coin.phase == "pumpswap" or (last and last[7] not in ("", "pump")) else "kurve"
    kurve = 100.0 if phase == "pumpswap" else max(0.0, min(100.0, (vsol - V_SOL0) / GRAD_SOL * 100))
    t30 = [t for t in rows if t[0] <= ts - 30]
    v30 = t30[-1][5] if t30 and t30[-1][5] else V_SOL0
    k30 = 100.0 if phase == "pumpswap" else max(0.0, (v30 - V_SOL0) / GRAD_SOL * 100)
    five = [t for t in rows if t[0] > ts - 300]
    seen: set[str] = set()
    new_1m = 0
    for t in rows:
        if t[2] > 0 and t[1] not in seen:
            seen.add(t[1])
            if t[0] > ts - 60:
                new_1m += 1
    old = [t for t in rows if t[0] <= ts - 300]
    p5 = (old[-1][5] / old[-1][6]) if old and old[-1][6] else (V_SOL0 / (SUPPLY * 1.073))
    bundle = len({t[1] for t in rows if t[2] > 0 and t[0] - coin.start <= 0.45 and t[1] != coin.ersteller})
    return {"mint": coin.mint, "symbol": coin.symbol, "name": coin.name, "quelle": "live", "dex": "pumpfun",
            "alter_s": int(ts - coin.start), "preis_usd": price_sol * sol_usd, "marktwert_usd": price_sol * SUPPLY * sol_usd,
            "phase": phase, "kurve_pct": round(kurve, 1), "tempo_30s": round(kurve - k30, 1),
            "liquiditaet_usd": round(max(vsol - V_SOL0, 0) * 2 * sol_usd, 2),
            "volumen_5m_usd": round(sum(t[3] for t in five) * sol_usd, 2),
            "preisaenderung_5m_pct": round((price_sol / p5 - 1) * 100, 1) if p5 else 0.0,
            "kaeufe_5m": sum(1 for t in five if t[2] > 0), "verkaeufe_5m": sum(1 for t in five if t[2] < 0),
            "kaeufer_1m": new_1m, "kaeufer_gesamt": len(seen), "holder": len(seen), "bundle_wallets": bundle,
            "mint_authority": False, "freeze_authority": False, "verkaufbar": True, "steuer_pct": 0.0,
            "lp_gesperrt_pct": 100.0, "socials": [], "rugged": False, "ersteller": coin.ersteller,
            "url": f"https://pump.fun/coin/{coin.mint}"}


class PumpStrom:
    """Hält eine WebSocket-Verbindung, sammelt Ereignisse und beantwortet die Fragen des Snipers."""

    kind = "strom"

    def __init__(self, sol_usd: float = 75.0):
        self.sol_usd = sol_usd
        self.coins: dict[str, StromCoin] = {}
        self.neu: list[tuple[float, str]] = []
        self.konto: list[tuple] = []          # (ts, wallet, mint, side, sol)
        self.watched: set[str] = set()
        self.folge: set[str] = set()
        self._sent_tokens: set[str] = set()
        self._sent_accounts: set[str] = set()
        self.task: asyncio.Task | None = None
        self.ws = None
        self.verbunden = False
        self.fehler = ""
        self.ereignisse = 0

    # --- Verbindung ------------------------------------------------------------------------------------------------
    def start(self) -> None:
        if self.task is None or self.task.done():
            self.task = asyncio.create_task(self._run())

    def stop(self) -> None:
        if self.task:
            self.task.cancel()
            self.task = None

    async def _run(self) -> None:
        try:
            import websockets
        except ImportError:
            self.fehler = "Das Paket websockets fehlt – ohne Strom keine schnellen Käufe."
            return
        backoff = 1.0
        while True:
            try:
                async with websockets.connect(URL, ping_interval=20, max_size=2 ** 22) as ws:
                    self.ws, self.verbunden, self.fehler = ws, True, ""
                    self._sent_tokens, self._sent_accounts = set(), set()
                    await ws.send(json.dumps({"method": "subscribeNewToken"}))
                    await ws.send(json.dumps({"method": "subscribeMigration"}))
                    await self.abonnieren()
                    backoff = 1.0
                    async for raw in ws:
                        self.handle(json.loads(raw), time.time())
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # noqa: BLE001 – Netz weg: neu verbinden, langsam steigend
                self.verbunden, self.ws = False, None
                self.fehler = f"Strom getrennt: {str(exc)[:120]}"
                await asyncio.sleep(backoff)
                backoff = min(backoff * 2, 60)

    async def abonnieren(self) -> None:
        """Beobachtete/gehaltene Coins und gefolgte Wallets beim Strom anmelden (nur Neues)."""
        if not self.ws:
            return
        tokens = sorted(self.watched - self._sent_tokens)[:WATCH_LIMIT]
        if tokens:
            await self.ws.send(json.dumps({"method": "subscribeTokenTrade", "keys": tokens}))
            self._sent_tokens |= set(tokens)
        accounts = sorted(self.folge - self._sent_accounts)
        if accounts:
            await self.ws.send(json.dumps({"method": "subscribeAccountTrade", "keys": accounts}))
            self._sent_accounts |= set(accounts)

    # --- Ereignisse ------------------------------------------------------------------------------------------------
    def handle(self, msg: dict, ts: float) -> None:
        if not isinstance(msg, dict) or not msg.get("mint"):
            return
        self.ereignisse += 1
        mint = msg["mint"]
        kind = msg.get("txType") or ""
        trader = msg.get("traderPublicKey") or ""
        sol = float(msg.get("solAmount") or 0)
        tokens = float(msg.get("tokenAmount") or msg.get("initialBuy") or 0)
        vsol = float(msg.get("vSolInBondingCurve") or 0)
        vtok = float(msg.get("vTokensInBondingCurve") or 0)
        pool = msg.get("pool") or "pump"
        if kind == "create":
            coin = StromCoin(mint, str(msg.get("symbol") or "")[:12], str(msg.get("name") or "")[:60], ts, trader)
            self.coins[mint] = coin
            self.neu.append((ts, mint))
            if tokens:
                coin.trades.append((ts, trader, 1, sol, tokens, vsol, vtok, pool))
            if len(self.coins) > MAX_COINS:
                for old in list(self.coins)[: MAX_COINS // 3]:
                    if old not in self.watched:
                        self.coins.pop(old, None)
                self.neu = self.neu[-MAX_COINS:]
            return
        if kind == "migrate" or msg.get("txType") == "migration":
            if mint in self.coins:
                self.coins[mint].phase = "pumpswap"
            return
        side = 1 if kind == "buy" else -1 if kind == "sell" else 0
        if not side:
            return
        coin = self.coins.get(mint)
        if coin:
            coin.trades.append((ts, trader, side, sol, tokens, vsol, vtok, pool))
            if pool not in ("", "pump"):
                coin.phase = "pumpswap"
        if trader in self.folge:
            self.konto.append((ts, trader, mint, side, sol))
            self.konto = self.konto[-2000:]

    # --- Schnittstelle wie der Übungsmarkt ---------------------------------------------------------------------------
    async def neue(self, since: float, ts: float) -> list[dict]:
        lo = bisect.bisect_right(self.neu, (since, "￿"))
        hi = bisect.bisect_right(self.neu, (ts, "￿"))
        out = []
        for _, mint in self.neu[lo:hi]:
            coin = self.coins.get(mint)
            if coin:
                self.watched.add(mint)
                out.append(merkmale(coin, ts, self.sol_usd))
        if out:
            await self.abonnieren()
        return out

    async def daten(self, mint: str, ts: float) -> dict | None:
        coin = self.coins.get(mint)
        return merkmale(coin, ts, self.sol_usd) if coin else None

    async def preis(self, mint: str, ts: float) -> float | None:
        coin = self.coins.get(mint)
        if not coin or not coin.trades:
            return None
        return merkmale(coin, ts, self.sol_usd)["preis_usd"]

    async def halter(self, mint: str, ts: float, n: int = 20) -> list[dict]:
        """Halter aus den beobachteten Trades (seit dem Start mitgeschnitten)."""
        coin = self.coins.get(mint)
        if not coin:
            return []
        bal: dict[str, float] = {}
        for t in coin.trades:
            if t[0] <= ts:
                bal[t[1]] = bal.get(t[1], 0.0) + t[2] * t[4]
        top = sorted(((v, w) for w, v in bal.items() if v > 1), reverse=True)[:n]
        return [{"adresse": w, "menge": v, "anteil_pct": round(v / SUPPLY * 100, 3)} for v, w in top]

    async def warn_verkaeufe(self, mints: set, since: float, ts: float) -> list[dict]:
        out = []
        for mint in mints:
            coin = self.coins.get(mint)
            if not coin:
                continue
            self.watched.add(mint)
            for t in coin.trades:
                if since < t[0] <= ts and t[2] < 0 and t[1] == coin.ersteller:
                    out.append({"ts": t[0], "mint": mint, "adresse": t[1], "rolle": "dev"})
        return out

    async def wal_kaeufe(self, adressen: set, since: float, ts: float) -> list[dict]:
        if adressen - self.folge:
            self.folge |= adressen
            await self.abonnieren()
        return [{"ts": t, "adresse": a, "mint": m, "sol": s} for t, a, m, side, s in self.konto
                if since < t <= ts and side > 0 and a in adressen]

    async def wal_verkaeufe(self, adressen: set, since: float, ts: float) -> list[dict]:
        return [{"ts": t, "adresse": a, "mint": m, "sol": s} for t, a, m, side, s in self.konto
                if since < t <= ts and side < 0 and a in adressen]

    def kaeufer_verlauf(self, mint: str) -> dict[str, list[tuple]]:
        coin = self.coins.get(mint)
        out: dict[str, list[tuple]] = {}
        for t in (coin.trades if coin else []):
            out.setdefault(t[1], []).append((t[0], t[2], t[3], t[4]))
        return out

    def status(self) -> dict:
        return {"verbunden": self.verbunden, "fehler": self.fehler, "ereignisse": self.ereignisse,
                "coins": len(self.coins), "beobachtet": len(self.watched), "wale": len(self.folge)}


_strom: PumpStrom | None = None


def strom() -> PumpStrom:
    global _strom
    if _strom is None:
        _strom = PumpStrom()
    return _strom
