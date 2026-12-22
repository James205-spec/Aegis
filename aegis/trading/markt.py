"""Marktdaten für den Sniper: Übungsmarkt (simuliert, ohne Netz) und echter Markt (DexScreener, RugCheck, Jupiter).

* ``UebungsMarkt`` – ein erfundener, aber realistischer Meme-Coin-Markt: alle paar Minuten ein Start, nach einem
  „Post“ eines beobachteten Kontos eine Welle passender Starts. Darunter Rug Pulls (Liquidität abgezogen), Honeypots
  (nicht verkaufbar), Entwickler-Abverkäufe, Mint-Fallen, flache Coins und echte Raketen. Gleicher Startwert = gleicher
  Markt: Probeläufe sind wiederholbar und vergleichbar (z. B. Grenzen A gegen Grenzen B, Modell A gegen Modell B).
* ``LiveMarkt`` – neue Solana-Token über DexScreener, Sicherheitsdaten über RugCheck, Verkaufstest über ein
  Jupiter-Angebot. Ohne Netz liefert er nichts (kein Kauf).
* ``BoersenMarkt`` – Beobachtungsliste gelisteter Meme-Coins einer Börse (Kraken/Binance), Kauf bei starkem Schwung.
"""
from __future__ import annotations

import hashlib
import math
import random
import re
import time
from dataclasses import dataclass, field
from typing import Any

import httpx

STEP = 15  # Sekunden je Kursschritt im Übungsmarkt
LIFE = 6 * 3600  # so lange hat ein Übungs-Coin einen Kursverlauf
SOL_USD = 180.0  # Übungsmarkt: fester SOL-Kurs

SILBEN = ["MOON", "PEPE", "DOGE", "CAT", "FROG", "BONK", "WIF", "GIGA", "CHAD", "MEME", "ROCKET", "TURBO", "BASED",
          "APE", "SHIB", "FLOKI", "NEKO", "PUMP", "MOG", "POPCAT", "BRETT", "WOJAK", "SIGMA", "HAMSTER", "PENGU"]
THEMEN = [  # Übungs-Posts: Stichwort → Text (erfunden, an bekannte Muster angelehnt)
    ("mars", "Mars is looking better every day"), ("doge", "Doge to the moon 🚀"), ("cat", "Cats run the internet"),
    ("america", "Make America great again – big news coming"), ("tesla", "Tesla Optimus can now fold laundry"),
    ("frog", "Who else thinks frogs are underrated?"), ("pizza", "Pizza for everyone!"),
    ("rocket", "Starship flight went perfectly"), ("eagle", "The eagle has landed"), ("gold", "Gold card is here"),
    ("ai", "AI will change everything"), ("tariff", "Tariffs are a beautiful word"),
]
KONTEN = ["elonmusk", "realDonaldTrump"]
ARTEN = {  # Art: (Anteil normal, Anteil kurz nach einem Signal) – wie im echten Markt scheitert die große Mehrheit
    "rakete": (0.03, 0.09), "normal": (0.14, 0.20), "flach": (0.30, 0.23), "rug": (0.18, 0.16),
    "honeypot": (0.08, 0.06), "dump": (0.14, 0.14), "mint": (0.13, 0.12),
}


def _rng(*parts: Any) -> random.Random:
    digest = hashlib.sha256("|".join(str(p) for p in parts).encode()).digest()
    return random.Random(int.from_bytes(digest[:8], "big"))


def _mint(rng: random.Random) -> str:
    from ..tresor.solana import ALPHABET

    return "".join(rng.choice(ALPHABET) for _ in range(43)) + "pump"


@dataclass
class UebungsCoin:
    mint: str
    symbol: str
    name: str
    art: str
    start: float
    p0: float
    preise: list[float]
    rug_at: float | None
    signal: dict | None
    attrs: dict = field(default_factory=dict)


class UebungsMarkt:
    kind = "uebung"

    def __init__(self, seed: int = 7, sol_usd: float = SOL_USD):
        self.seed = seed
        self.sol_usd = sol_usd
        self.coins: dict[str, UebungsCoin] = {}
        self._hours: set[int] = set()
        self._signals: list[dict] = []

    # --- Erzeugen ------------------------------------------------------------------------------------------------
    def _hour(self, hour: int) -> None:
        if hour in self._hours:
            return
        self._hours.add(hour)
        rng = _rng(self.seed, "h", hour)
        base = hour * 3600
        signals = []
        if rng.random() < 0.45:  # in knapp jeder zweiten Stunde ein Post
            key, text = rng.choice(THEMEN)
            sig = {"ts": base + rng.randint(0, 3000), "konto": rng.choice(KONTEN), "text": text, "stichwort": key,
                   "id": f"u{hour}"}
            signals.append(sig)
            self._signals.append(sig)
        count = rng.randint(12, 22)
        times = sorted(base + rng.randint(0, 3599) for _ in range(count))
        for sig in signals:  # Welle nach dem Post
            times += [sig["ts"] + rng.randint(20, 900) for _ in range(rng.randint(6, 12))]
        for i, ts in enumerate(sorted(times)):
            sig = next((s for s in signals if 0 <= ts - s["ts"] <= 1200), None)
            self._make(_rng(self.seed, "c", hour, i), ts, sig)

    def _make(self, rng: random.Random, ts: float, sig: dict | None) -> None:
        weights = [(a, w[1] if sig else w[0]) for a, w in ARTEN.items()]
        art = rng.choices([a for a, _ in weights], [w for _, w in weights])[0]
        if sig and rng.random() < 0.7:
            stem = sig["stichwort"].upper()
            symbol = rng.choice([stem, stem + rng.choice(SILBEN), rng.choice(SILBEN) + stem, stem + "COIN"])[:10]
            name = rng.choice([f"{sig['stichwort'].title()} Coin", f"Official {sig['stichwort'].title()}",
                               f"{sig['stichwort'].title()} {rng.choice(SILBEN).title()}", symbol.title()])
        else:
            symbol = (rng.choice(SILBEN) + rng.choice(["", "2", "AI", "X", rng.choice(SILBEN)]))[:10]
            name = rng.choice([symbol.title(), f"{symbol.title()} Token", f"Baby {symbol.title()}", f"{symbol.title()} Inu"])
        p0 = 10 ** rng.uniform(-6.3, -4.6)
        preise, rug_at = self._path(rng, art)
        coin = UebungsCoin(_mint(rng), symbol, name, art, ts, p0, preise, ts + rug_at if rug_at else None, sig)
        coin.attrs = self._attrs(rng, art)
        self.coins[coin.mint] = coin

    @staticmethod
    def _path(rng: random.Random, art: str) -> tuple[list[float], float | None]:
        steps = LIFE // STEP
        vol = {"rakete": 0.036, "normal": 0.03, "flach": 0.028, "rug": 0.03, "honeypot": 0.02, "dump": 0.034,
               "mint": 0.03}[art]
        peak_mult = {"rakete": rng.uniform(2.2, 12), "normal": rng.uniform(1.1, 2.2), "flach": rng.uniform(0.55, 0.95),
                     "rug": rng.uniform(1.2, 3.0), "honeypot": rng.uniform(2, 6), "dump": rng.uniform(1.1, 2.0),
                     "mint": rng.uniform(1.0, 1.6)}[art]
        peak_at = {"rakete": rng.randint(40, 300), "normal": rng.randint(15, 140), "flach": rng.randint(5, 60),
                   "rug": rng.randint(10, 90), "honeypot": steps // 2, "dump": rng.randint(8, 60),
                   "mint": rng.randint(10, 80)}[art]
        end_mult = {"rakete": rng.uniform(0.6, 2.0), "normal": rng.uniform(0.25, 0.8), "flach": rng.uniform(0.3, 0.8),
                    "rug": 0.0, "honeypot": peak_mult, "dump": rng.uniform(0.05, 0.3), "mint": rng.uniform(0.02, 0.2)}[art]
        rug_at = None
        event = None
        if art == "rug":
            event = peak_at + rng.randint(0, 40)
            rug_at = event * STEP
        elif art in ("dump", "mint"):
            event = peak_at + rng.randint(0, 30)
        # Die ersten Käufer (Bots im selben Block) verkaufen nach Sekunden bis Minuten – fast jeder Coin sackt erst ab.
        early_top = rng.randint(1, 6)
        early_dump = rng.uniform(0.1, 0.45) if art != "honeypot" else 0.0
        early_end = early_top + rng.randint(4, 24)
        noise = 0.0
        out = []
        for t in range(steps):
            if t <= peak_at:
                trend = math.log(peak_mult) * (t / max(peak_at, 1)) ** 0.8
            else:
                frac = min(1.0, (t - peak_at) / max(steps * 0.5 - peak_at, 1))
                target = math.log(max(end_mult, 0.01)) if end_mult else math.log(0.02)
                trend = math.log(peak_mult) + (target - math.log(peak_mult)) * frac ** 0.7
            noise = noise * 0.85 + rng.gauss(0, vol)
            if t <= early_top:
                early = 1 + 0.35 * t / max(early_top, 1)
            elif t <= early_end:
                early = 1.35 * (1 - early_dump * (t - early_top) / max(early_end - early_top, 1))
            else:
                early = 1.35 * (1 - early_dump) + (1 - 1.35 * (1 - early_dump)) * min(1.0, (t - early_end) / 80)
            value = math.exp(trend + noise) * early
            if event is not None and t >= event:
                value *= {"rug": 0.015, "dump": 0.35, "mint": 0.2}[art]
            out.append(max(value, 1e-6))
        return out, rug_at

    @staticmethod
    def _attrs(rng: random.Random, art: str) -> dict:
        """Daten, die die Scam-Prüfung sieht – Scams sind oft, aber nicht immer zu erkennen (wie im echten Markt)."""
        tarnung = rng.random() < 0.25  # ein Viertel der Scams sieht auf den ersten Blick sauber aus
        attrs = {"mint_authority": False, "freeze_authority": False, "verkaufbar": True,
                 "lp_gesperrt_pct": rng.choice([100.0, 100.0, 99.0, 95.0]), "top10_pct": rng.uniform(12, 28),
                 "dev_pct": rng.uniform(0.5, 6), "bundle_pct": rng.uniform(0, 12), "steuer_pct": 0.0,
                 "socials": rng.sample(["Webseite", "X", "Telegram"], k=rng.randint(1, 3)),
                 "liq0": rng.uniform(15_000, 80_000), "holder0": rng.randint(60, 220)}
        if art == "rug" and not tarnung:
            attrs.update(lp_gesperrt_pct=rng.uniform(0, 60))
        if art == "honeypot":
            attrs.update(verkaufbar=False, freeze_authority=rng.random() < 0.6)
        if art == "dump" and not tarnung:
            attrs.update(dev_pct=rng.uniform(10, 35), top10_pct=rng.uniform(35, 70))
        if art == "mint":
            attrs.update(mint_authority=not tarnung or rng.random() < 0.5)
        if art in ("rug", "dump") and rng.random() < 0.5:
            attrs.update(bundle_pct=rng.uniform(22, 60))
        if art in ("flach",):
            attrs.update(liq0=rng.uniform(4000, 30000), holder0=rng.randint(20, 120))
        if art in ("rakete",):
            attrs.update(liq0=rng.uniform(25_000, 150_000), holder0=rng.randint(120, 400), socials=["Webseite", "X", "Telegram"])
        if rng.random() < 0.08:
            attrs.update(steuer_pct=rng.choice([8.0, 10.0, 15.0]))
        return attrs

    # --- Abfragen ------------------------------------------------------------------------------------------------
    def advance(self, ts: float) -> None:
        for hour in range(int(ts // 3600) - 1, int(ts // 3600) + 1):
            self._hour(hour)

    async def neue(self, since: float, ts: float) -> list[dict]:
        self.advance(ts)
        found = [c for c in self.coins.values() if since < c.start + 30 <= ts]  # nach ~30 s bei DexScreener sichtbar
        return [self._daten(c, ts) for c in sorted(found, key=lambda c: c.start)]

    def _index(self, coin: UebungsCoin, ts: float) -> int:
        return max(0, min(len(coin.preise) - 1, int((ts - coin.start) // STEP)))

    def _daten(self, coin: UebungsCoin, ts: float) -> dict:
        a = coin.attrs
        i = self._index(coin, ts)
        mult = coin.preise[i]
        prev = coin.preise[max(0, i - 20)]
        rugged = coin.rug_at is not None and ts >= coin.rug_at
        age = int(ts - coin.start)
        growth = min(1.0 + age / 900, 4.0)
        liq = 0.0 if rugged else a["liq0"] * (0.5 + 0.5 * min(mult, 6))
        rng = _rng(self.seed, coin.mint, i)
        buys = int(rng.uniform(15, 80) * growth)
        sells = int(buys * rng.uniform(0.3, 1.1 if mult < 1 else 0.7))
        return {"mint": coin.mint, "symbol": coin.symbol, "name": coin.name, "quelle": "uebung",
                "alter_s": age, "preis_usd": coin.p0 * mult, "marktwert_usd": coin.p0 * mult * 1e9,
                "liquiditaet_usd": round(liq, 2), "volumen_5m_usd": round(liq * rng.uniform(0.1, 0.6), 2),
                "preisaenderung_5m_pct": round((mult / prev - 1) * 100, 1), "kaeufe_5m": buys, "verkaeufe_5m": sells,
                "holder": int(a["holder0"] * growth), "top10_pct": round(a["top10_pct"], 1),
                "dev_pct": round(a["dev_pct"], 1), "bundle_pct": round(a["bundle_pct"], 1),
                "lp_gesperrt_pct": round(a["lp_gesperrt_pct"], 1), "mint_authority": a["mint_authority"],
                "freeze_authority": a["freeze_authority"], "verkaufbar": a["verkaufbar"], "steuer_pct": a["steuer_pct"],
                "socials": a["socials"], "rugged": rugged, "dev_verkauft": coin.art == "dump" and mult < 0.5,
                "signal": coin.signal}

    async def daten(self, mint: str, ts: float) -> dict | None:
        coin = self.coins.get(mint)
        return self._daten(coin, ts) if coin else None

    async def preis(self, mint: str, ts: float) -> float | None:
        coin = self.coins.get(mint)
        if not coin:
            return None
        if coin.rug_at is not None and ts >= coin.rug_at:
            return coin.p0 * coin.preise[self._index(coin, ts)]
        return coin.p0 * coin.preise[self._index(coin, ts)]

    def verkaufbar(self, mint: str) -> bool:
        coin = self.coins.get(mint)
        return bool(coin and coin.attrs["verkaufbar"])

    def liquide(self, mint: str, ts: float) -> bool:
        coin = self.coins.get(mint)
        return bool(coin) and not (coin.rug_at is not None and ts >= coin.rug_at)

    async def signale(self, since: float, ts: float) -> list[dict]:
        self.advance(ts)
        return [s for s in self._signals if since < s["ts"] <= ts]

    def art(self, mint: str) -> str:
        coin = self.coins.get(mint)
        return coin.art if coin else ""


# --- Echter Markt ----------------------------------------------------------------------------------------------------
DEXSCREENER = "https://api.dexscreener.com"
RUGCHECK = "https://api.rugcheck.xyz/v1"
STOP = {"the", "and", "for", "you", "with", "this", "that", "are", "was", "will", "have", "just", "about", "from",
        "what", "your", "they", "been", "more", "very", "much", "into", "than", "then", "there", "their", "great",
        "good", "today", "tomorrow", "people", "thank", "thanks", "really", "should", "would", "could", "being"}


def stichwoerter(text: str) -> list[str]:
    """Stichwörter aus einem Post: $Cashtags, #Hashtags, auffällige Wörter (für die Suche nach passenden Starts)."""
    words = re.findall(r"[$#]?[A-Za-zÄÖÜäöü][A-Za-z0-9ÄÖÜäöü]{2,}", text or "")
    out: list[str] = []
    for word in words:
        clean = word.lstrip("$#").lower()
        if clean in STOP or len(clean) < 3 or clean.startswith("http"):
            continue
        if word[0] in "$#" or word[0].isupper() or len(clean) >= 5:
            out.append(clean)
    return list(dict.fromkeys(out))[:12]


class LiveMarkt:
    """Echter Markt. Mit ``strom`` (PumpPortal-WebSocket, ``strom.py``) kommen frische Pump.fun-Coins, ihre Trades und
    die Käufe gefolgter Wallets in Echtzeit; DexScreener liefert zusätzlich ältere/andere Coins. Der Ketten-Scan fragt
    die Geldflüsse der Halter per Solana-RPC ab (zwischengespeichert)."""
    kind = "live"

    def __init__(self, core, strom=None, wallet: dict | None = None):
        self.core = core
        self.strom = strom
        self.wallet = wallet
        self._seen: dict[str, float] = {}
        self._signal_cursor: dict[str, str] = {}
        self._infos: dict[str, dict] = {}
        self._services: dict[str, bool] = {}
        self.folge: set[str] = set()
        self.sol_usd = getattr(strom, "sol_usd", 75.0) if strom else 75.0

    def _client(self) -> httpx.AsyncClient:
        return httpx.AsyncClient(timeout=12, transport=self.core.http_transport,
                                 headers={"Accept": "application/json", "User-Agent": "Aegis"})

    async def neue(self, since: float, ts: float) -> list[dict]:
        fast = await self.strom.neue(since, ts) if self.strom else []
        for token in fast:
            self._seen[token["mint"]] = ts
        if self.strom and ts - getattr(self, "_last_dex", 0) < 30:
            return fast  # DexScreener höchstens alle 30 s – die schnellen Coins kommen über den Strom
        self._last_dex = ts
        return fast + await self._dexscreener(ts)

    async def _dexscreener(self, ts: float) -> list[dict]:
        mints: list[str] = []
        try:
            async with self._client() as client:
                for path in ("/token-profiles/latest/v1", "/token-boosts/latest/v1"):
                    response = await client.get(DEXSCREENER + path)
                    if response.status_code != 200:
                        continue
                    for item in response.json() or []:
                        if item.get("chainId") == "solana" and item.get("tokenAddress"):
                            mints.append(item["tokenAddress"])
        except (httpx.HTTPError, ValueError):
            return []
        fresh = [m for m in dict.fromkeys(mints) if m not in self._seen]
        for mint in fresh:
            self._seen[mint] = ts
        if len(self._seen) > 5000:
            self._seen = dict(sorted(self._seen.items(), key=lambda kv: kv[1])[-2000:])
        out = []
        for chunk in range(0, len(fresh), 30):
            out += await self._pairs(fresh[chunk:chunk + 30], ts)
        return out

    async def _pairs(self, mints: list[str], ts: float) -> list[dict]:
        if not mints:
            return []
        try:
            async with self._client() as client:
                response = await client.get(f"{DEXSCREENER}/tokens/v1/solana/{','.join(mints)}")
                rows = response.json() if response.status_code == 200 else []
        except (httpx.HTTPError, ValueError):
            return []
        best: dict[str, dict] = {}
        for pair in rows or []:
            mint = ((pair.get("baseToken") or {}).get("address")) or ""
            if mint in mints and ((pair.get("liquidity") or {}).get("usd") or 0) >= \
                    ((best.get(mint, {}).get("liquidity") or {}).get("usd") or 0):
                best[mint] = pair
        return [self._from_pair(p, ts) for p in best.values()]

    @staticmethod
    def _from_pair(pair: dict, ts: float) -> dict:
        base = pair.get("baseToken") or {}
        txns = (pair.get("txns") or {}).get("m5") or {}
        info = pair.get("info") or {}
        socials = [s.get("type", "").title() for s in info.get("socials") or []] + \
            (["Webseite"] if info.get("websites") else [])
        created = (pair.get("pairCreatedAt") or 0) / 1000
        return {"mint": base.get("address", ""), "symbol": (base.get("symbol") or "")[:12], "name": (base.get("name") or "")[:60],
                "quelle": "live", "dex": pair.get("dexId", ""), "pair": pair.get("pairAddress", ""),
                "alter_s": int(ts - created) if created else None,
                "preis_usd": float(pair.get("priceUsd") or 0) or None,
                "marktwert_usd": pair.get("marketCap") or pair.get("fdv"),
                "liquiditaet_usd": (pair.get("liquidity") or {}).get("usd"),
                "volumen_5m_usd": (pair.get("volume") or {}).get("m5"),
                "preisaenderung_5m_pct": (pair.get("priceChange") or {}).get("m5"),
                "kaeufe_5m": txns.get("buys"), "verkaeufe_5m": txns.get("sells"), "socials": socials,
                "url": pair.get("url", "")}

    async def sicherheit(self, token: dict) -> dict:
        """RugCheck-Bericht in die Felder der Scam-Prüfung übertragen. Fehlt er, bleiben die Felder leer (= Prüfung
        gilt als nicht bestanden)."""
        try:
            async with self._client() as client:
                response = await client.get(f"{RUGCHECK}/tokens/{token['mint']}/report")
                data = response.json() if response.status_code == 200 else None
        except (httpx.HTTPError, ValueError):
            data = None
        if not data:
            return token
        holders = data.get("topHolders") or []
        markets = data.get("markets") or []
        lp = max(((m.get("lp") or {}).get("lpLockedPct") or 0 for m in markets), default=None)
        creator = data.get("creator") or ""
        dev = sum(float(h.get("pct") or 0) for h in holders if h.get("owner") == creator)
        insiders = [h for h in holders if h.get("insider")]
        token.update(mint_authority=bool(data.get("mintAuthority")), freeze_authority=bool(data.get("freezeAuthority")),
                     top10_pct=round(sum(float(h.get("pct") or 0) for h in holders[:10]), 1),
                     dev_pct=round(dev, 1), lp_gesperrt_pct=lp, holder=data.get("totalHolders"),
                     steuer_pct=float(((data.get("transferFee") or {}).get("pct")) or 0),
                     rugged=bool(data.get("rugged")),
                     rugcheck_gefahr=[r.get("name", "") for r in data.get("risks") or [] if r.get("level") == "danger"],
                     bundle_pct=round(sum(float(h.get("pct") or 0) for h in insiders), 1) if insiders else None)
        return token

    async def verkaufstest(self, token: dict) -> bool | None:
        from . import ausfuehren

        try:
            quote = await ausfuehren.jupiter_quote(self.core, token["mint"], ausfuehren.SOL_MINT, 10 ** 9)
        except ausfuehren.TradeError:
            return False
        except Exception:  # noqa: BLE001 – Dienst nicht erreichbar: unbekannt
            return None
        return bool(quote and int(quote.get("outAmount") or 0) > 0)

    async def daten(self, mint: str, ts: float) -> dict | None:
        if self.strom and mint in self.strom.coins:
            return await self.strom.daten(mint, ts)
        rows = await self._pairs([mint], ts)
        return rows[0] if rows else None

    async def preis(self, mint: str, ts: float) -> float | None:
        if self.strom and mint in self.strom.coins:
            return await self.strom.preis(mint, ts)
        row = await self.daten(mint, ts)
        return row.get("preis_usd") if row else None

    def liquide(self, mint: str, ts: float) -> bool:
        return True

    # --- Strom und Kette (0.78.0) ------------------------------------------------------------------------------------
    async def halter(self, mint: str, ts: float, n: int = 20) -> list[dict]:
        if self.strom and mint in self.strom.coins:
            return await self.strom.halter(mint, ts, n)
        return await self._rpc_halter(mint, n)

    async def warn_verkaeufe(self, mints: set, since: float, ts: float) -> list[dict]:
        return await self.strom.warn_verkaeufe(mints, since, ts) if self.strom else []

    async def wal_kaeufe(self, adressen: set, since: float, ts: float) -> list[dict]:
        return await self.strom.wal_kaeufe(adressen, since, ts) if self.strom else []

    async def wal_verkaeufe(self, adressen: set, since: float, ts: float) -> list[dict]:
        return await self.strom.wal_verkaeufe(adressen, since, ts) if self.strom else []

    def kaeufer_verlauf(self, mint: str) -> dict:
        return self.strom.kaeufer_verlauf(mint) if self.strom else {}

    async def _rpc(self, method: str, params: list):
        from ..tresor import wallets

        url = wallets.ALL_NETWORKS["solana"]["rpc"]
        if self.wallet:
            try:
                url = wallets._rpc_url(self.core, self.wallet)
            except Exception:  # noqa: BLE001 – eigene RPC-Adresse nicht lesbar: öffentliche nehmen
                pass
        return await wallets._rpc(self.core, url, method, params)

    async def _rpc_halter(self, mint: str, n: int) -> list[dict]:
        """Für Coins außerhalb des Stroms: größte Token-Konten über RPC (Besitzer per getMultipleAccounts)."""
        try:
            largest = (await self._rpc("getTokenLargestAccounts", [mint, {"commitment": "confirmed"}]))["value"][:n]
            supply = float((await self._rpc("getTokenSupply", [mint]))["value"]["uiAmount"] or 0)
            accounts = (await self._rpc("getMultipleAccounts", [[a["address"] for a in largest],
                                                                {"encoding": "jsonParsed"}]))["value"]
        except Exception:  # noqa: BLE001
            return []
        out = []
        for item, acc in zip(largest, accounts):
            owner = ((((acc or {}).get("data") or {}).get("parsed") or {}).get("info") or {}).get("owner", "")
            amount = float(item.get("uiAmount") or 0)
            if owner and supply:
                out.append({"adresse": owner, "menge": amount, "anteil_pct": round(amount / supply * 100, 3)})
        return out

    async def wallet_info(self, adresse: str) -> dict:
        """Geldgeber (erste SOL-Überweisung), Alter und SOL-Überweisungen einer Wallet – per Solana-RPC.

        Kosten: höchstens fünf Abfragen je Wallet (Signaturen, älteste und drei neueste Transaktionen), Ergebnisse
        bleiben im Speicher. Wallets mit sehr langer Geschichte gelten als alt (keine frische Sybil-Wallet), ihr
        Geldgeber bleibt offen."""
        if adresse in self._infos:
            return self._infos[adresse]
        sigs = await self._rpc("getSignaturesForAddress", [adresse, {"limit": 100}])
        info: dict = {"adresse": adresse, "funder": "", "funder_service": False, "funder_funder": "",
                      "funder_funder_service": False, "service": False, "erstellt": None, "transfers": []}
        if not sigs:
            self._infos[adresse] = info
            return info
        peers: set[str] = set()
        wanted = ([sigs[-1]] if len(sigs) < 100 else []) + sigs[:3]
        for k, sig in enumerate(wanted):
            try:
                tx = await self._rpc("getTransaction", [sig["signature"], {"encoding": "jsonParsed",
                                                                          "maxSupportedTransactionVersion": 0}])
            except Exception:  # noqa: BLE001
                continue
            for ins in ((tx or {}).get("transaction") or {}).get("message", {}).get("instructions", []):
                parsed = ins.get("parsed") if isinstance(ins, dict) else None
                if not isinstance(parsed, dict) or parsed.get("type") != "transfer" or ins.get("program") != "system":
                    continue
                src, dst = parsed["info"].get("source", ""), parsed["info"].get("destination", "")
                if k == 0 and len(sigs) < 100 and dst == adresse and not info["funder"]:
                    info["funder"] = src
                    info["erstellt"] = tx.get("blockTime")
                elif src == adresse:
                    peers.add(dst)
                elif dst == adresse:
                    peers.add(src)
        info["transfers"] = sorted(peers - {info["funder"]})[:20]
        if info["funder"]:
            info["funder_service"] = await self._service(info["funder"])
        self._infos[adresse] = info
        if len(self._infos) > 20000:
            self._infos = dict(list(self._infos.items())[-10000:])
        return info

    async def _service(self, adresse: str) -> bool:
        """Sammeladresse (Börse, Dienst)? Wer 1.000 Transaktionen und mehr hat, verbindet keine Wallets."""
        if adresse not in self._services:
            try:
                rows = await self._rpc("getSignaturesForAddress", [adresse, {"limit": 1000}])
                self._services[adresse] = len(rows or []) >= 1000
            except Exception:  # noqa: BLE001
                self._services[adresse] = False
        return self._services[adresse]

    async def signale(self, since: float, ts: float) -> list[dict]:
        """Neue Posts der beobachteten X-Konten – über die offizielle X-API mit dem Schlüssel des KI-Radars."""
        from .einstellungen import load

        token = self.core.get("radar_x_bearer_token")
        if not token:
            return []
        out = []
        headers = {"Authorization": f"Bearer {token}"}
        try:
            async with self._client() as client:
                for handle in load(self.core)["signale"]["x_konten"][:5]:
                    cursor = self._signal_cursor.get(handle, "")
                    if ":" not in cursor:
                        res = (await client.get(f"https://api.x.com/2/users/by/username/{handle}", headers=headers)).json()
                        uid = str((res.get("data") or {}).get("id") or "")
                        if not uid:
                            continue
                        cursor = f"{uid}:"
                    uid, since_id = cursor.split(":", 1)
                    url = f"https://api.x.com/2/users/{uid}/tweets?max_results=5&exclude=retweets,replies&tweet.fields=created_at"
                    if since_id:
                        url += f"&since_id={since_id}"
                    res = (await client.get(url, headers=headers)).json()
                    rows = res.get("data") or []
                    for row in rows:
                        words = stichwoerter(row.get("text", ""))
                        out.append({"ts": ts, "konto": handle, "text": row.get("text", "")[:280], "id": row.get("id"),
                                    "stichwort": words[0] if words else "", "stichwoerter": words})
                    newest = (res.get("meta") or {}).get("newest_id")
                    self._signal_cursor[handle] = f"{uid}:{newest or since_id}"
        except (httpx.HTTPError, ValueError):
            return out
        return out


class BoersenMarkt:
    """Gelistete Meme-Coins einer Börse – Kandidat, wenn ein Paar in fünf Minuten stark steigt."""
    kind = "boerse"

    def __init__(self, core, wallet: dict, pairs: list[str], schwung_pct: float):
        from ..tresor import boerse

        self.core, self.wallet = core, wallet
        self.client = boerse.client(core, wallet)
        self.pairs = pairs or boerse.EXCHANGES.get(wallet.get("network") or "kraken", {}).get("pairs", [])
        self.schwung = schwung_pct
        self.history: dict[str, list[tuple[float, float]]] = {}

    async def neue(self, since: float, ts: float) -> list[dict]:
        out = []
        for pair in self.pairs:
            try:
                price = float(await self.client.price(pair))
            except Exception:  # noqa: BLE001 – Börse nicht erreichbar: kein Kandidat
                continue
            hist = [h for h in self.history.get(pair, []) if ts - h[0] <= 600] + [(ts, price)]
            self.history[pair] = hist
            old = next((p for t, p in hist if ts - t >= 240), None)
            if old and (price / old - 1) * 100 >= self.schwung:
                out.append({"mint": pair, "symbol": pair, "name": pair, "quelle": "boerse", "preis_usd": price,
                            "preisaenderung_5m_pct": round((price / old - 1) * 100, 1), "boerse": True})
        return out

    async def daten(self, mint: str, ts: float) -> dict | None:
        price = await self.preis(mint, ts)
        return {"mint": mint, "symbol": mint, "name": mint, "preis_usd": price, "boerse": True} if price else None

    async def preis(self, mint: str, ts: float) -> float | None:
        try:
            return float(await self.client.price(mint))
        except Exception:  # noqa: BLE001
            return None

    def liquide(self, mint: str, ts: float) -> bool:
        return True

    async def signale(self, since: float, ts: float) -> list[dict]:
        return []


def jetzt() -> float:
    return time.time()
