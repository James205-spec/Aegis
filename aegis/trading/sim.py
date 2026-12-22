"""Übungsmarkt 2 – Pump.fun nachgebaut, mit Wallets, Bundles, Walen und Lockvögeln (0.78.0).

Die Simulation soll möglichst realistische Werte liefern. Deshalb rechnet dieser Markt mit
der echten Bonding Curve von Pump.fun statt mit erfundenen Kursen, und jeder Kauf und Verkauf gehört einer Wallet.

Zahlen aus der Recherche (Ende November/Anfang Dezember 2026, Quellen in ``docs/trading.md``):

* ~41.000 Starts am Tag, 2–3 % „graduieren“ (85 SOL echt in der Kurve, ~411 SOL Marktwert). Start bei ~28 SOL
  Marktwert. Bei 75 $/SOL: Start ≈ 2.100 $, Graduierung ≈ 31.000 $ – ein Marktwert von 15.000 $ ist also eine ganz
  normale Zwischenstation auf der Kurve (etwa 55 % Fortschritt), nur die allermeisten Coins kommen nie so weit.
* Median bis zur Graduierung 37–144 s; knapp die Hälfte der Graduierten schafft es in unter einer Minute.
* Fremde Käufer im Erstellungsblock (Bundles) → Rug / graduiert: 0 → 0,9 / 0,3 %; 1–4 → 4,6 / 2,6 %;
  5–19 → 29,7 / 11,8 %; 20+ → 74,6 / 69,6 %.
* Nach der Migration zu PumpSwap: rund 70 % in 24 h „gerugged“ (−90 % oder Liquidität unter 2.000 $).
* Copy-Trading: profitable Wallets im Median +18 %, ihre Kopie mit 2 s Verzögerung +4,7 % vor Gebühren, nach
  2 Minuten im Schnitt −41 %. Lockvögel gewinnen selbst, ihre Kopierer verlieren.
* Gebühren: Kurve 1,25 %, PumpSwap 1,25 % (kleine Coins) bis 0,30 %; Netz 5.000 Lamports + Priorität (+ Jito).

Wie im echten Markt sieht der Sniper nur, was öffentlich ist (Kurs, Kurve, Käufe, Halter, Geldflüsse zwischen
Wallets). Was hinter einem Coin steckt (``schicksal``), erfährt er nicht – das zeigt nur die Auswertung des Probelaufs.
Gleicher Startwert = gleicher Markt.
"""
from __future__ import annotations

import bisect
import hashlib
import math
import random
from dataclasses import dataclass, field
from typing import Any

SOL_USD = 75.0                     # Anfang Dezember 2026 (Ende November 70 $)
V_SOL0, V_TOK0 = 30.0, 1_073_000_000.0
K_CURVE = V_SOL0 * V_TOK0
GRAD_SOL = 85.0                    # echte SOL in der Kurve bei der Graduierung
X_GRAD = V_SOL0 + GRAD_SOL
POOL_SOL, POOL_TOK = GRAD_SOL - 0.015, 206_900_000.0
K_POOL = POOL_SOL * POOL_TOK
SUPPLY = 1e9
FEE_CURVE = 0.0125
SLOT_S = 0.4
STARTS_PRO_STUNDE = 90             # Stichprobe: etwa jeder 19. echte Start (≈ 1.700 je Stunde)
FINE, FINE_BIS, MID, MID_BIS, COARSE = 2, 300, 10, 1800, 30
LIFE_GRAD = 6 * 3600

# Anteil, Bundle-Käufer von/bis, Rug-Quote, Graduierungs-Quote (Okt./Nov. 2026, 493.627 Coins)
KLASSEN = [(0.553, 0, 0, 0.009, 0.003), (0.324, 1, 4, 0.046, 0.026), (0.118, 5, 19, 0.297, 0.118),
           (0.005, 20, 40, 0.746, 0.696)]
N_SMART, N_LOCK, N_BOT_OPS = 60, 25, 40

SILBEN = ["MOON", "PEPE", "DOGE", "CAT", "FROG", "BONK", "WIF", "GIGA", "CHAD", "MEME", "ROCKET", "TURBO", "BASED",
          "APE", "SHIB", "FLOKI", "NEKO", "PUMP", "MOG", "POPCAT", "BRETT", "WOJAK", "SIGMA", "HAMSTER", "PENGU"]
THEMEN = [("mars", "Mars is looking better every day"), ("doge", "Doge to the moon"), ("cat", "Cats run the internet"),
          ("america", "Make America great again – big news coming"), ("tesla", "Tesla Optimus can now fold laundry"),
          ("frog", "Who else thinks frogs are underrated?"), ("pizza", "Pizza for everyone!"),
          ("rocket", "Starship flight went perfectly"), ("eagle", "The eagle has landed"), ("gold", "Gold card is here"),
          ("ai", "AI will change everything"), ("tariff", "Tariffs are a beautiful word")]
KONTEN = ["elonmusk", "realDonaldTrump"]
ALPHABET = "123456789ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz"


def _rng(*parts: Any) -> random.Random:
    digest = hashlib.sha256("|".join(str(p) for p in parts).encode()).digest()
    return random.Random(int.from_bytes(digest[:8], "big"))


def _b58(seed: Any, *parts: Any, suffix: str = "") -> str:
    digest = hashlib.sha256("|".join(str(p) for p in (seed,) + parts).encode()).digest()
    num = int.from_bytes(digest, "big")
    out = ""
    while len(out) < 44 - len(suffix):
        num, rem = divmod(num, 58)
        out += ALPHABET[rem]
        if num == 0:
            num = int.from_bytes(hashlib.sha256(digest + out.encode()).digest(), "big")
    return out + suffix


def preis_sol(x: float, phase: int) -> float:
    return x * x / (K_CURVE if phase == 0 else K_POOL)


def pool_fee(mcap_usd: float) -> float:
    """Gestaffelte PumpSwap-Gebühr: kleine Coins 1,25 %, große bis 0,30 %."""
    if mcap_usd < 100_000:
        return 0.0125
    if mcap_usd < 1_000_000:
        return 0.0095
    if mcap_usd < 10_000_000:
        return 0.006
    return 0.003


def tempo(cfg: dict, quelle: str = "stream", mit_ki: bool = False) -> dict:
    """Wie schnell der Sniper ist – Erkennen, Prüfen, Ketten-Scan, KI, Senden und Landen der Transaktion.

    Die Prioritätsgebühr (und ein Jito-Trinkgeld) entscheidet, im wievielten Block die Transaktion landet und wie oft
    sie gar nicht landet. Schnell kostet Geld: 0,002 SOL sind bei 10 $ Einsatz schon 1,5 % je Transaktion."""
    prio = float(cfg.get("prioritaet_sol", 0.0005)) + float(cfg.get("jito_tip_sol", 0.0))
    slots = 1 if prio >= 0.002 else 2 if prio >= 0.0008 else 3 if prio >= 0.0003 else 6
    fehl = {1: 0.03, 2: 0.06, 3: 0.10, 6: 0.25}[slots]
    erkennen = 0.35 if quelle == "stream" else 45.0
    ki = float(cfg.get("ki_latenz_s", 1.5)) if mit_ki else 0.0
    senden = 0.15 + slots * SLOT_S
    return {"erkennen_s": erkennen, "pruefen_s": 0.02, "kette_s": 0.8, "ki_s": ki, "senden_s": round(senden, 2),
            "slots": slots, "fehlquote": fehl, "kauf_s": round(erkennen + 0.02 + ki + senden, 2),
            "verkauf_s": round(0.02 + senden, 2), "mensch_s": 12.0}


ARTEN = ("tot", "rug", "grad_rug", "graduiert", "rakete")  # stirbt auf der Kurve, Rug, nach der Migration
# abgezogen, graduiert und läuft, Rakete (5× nach der Migration)


@dataclass
class Wallet:
    key: str
    typ: str            # retail | smart | lock | bot | cluster | dev | funder | cex | burner
    adresse: str
    funder: str = ""
    erstellt: float = 0.0
    service: bool = False
    transfers: set = field(default_factory=set)
    skill: float = 0.0


@dataclass
class SimCoin:
    idx: int
    mint: str
    symbol: str
    name: str
    start: float
    schicksal: str            # tot | rug | grad
    nach: str                 # nach der Migration: "" | rug | laeuft
    bundle_n: int
    signal: dict | None
    t: list = field(default_factory=list)
    x: list = field(default_factory=list)
    mig_i: int | None = None
    tr_t: list = field(default_factory=list)
    tr_w: list = field(default_factory=list)
    tr_s: list = field(default_factory=list)
    tr_sol: list = field(default_factory=list)
    tr_tok: list = field(default_factory=list)
    c_buys: list = field(default_factory=list)
    c_sells: list = field(default_factory=list)
    c_bsol: list = field(default_factory=list)
    c_ssol: list = field(default_factory=list)
    c_new: list = field(default_factory=list)
    xmax: list = field(default_factory=list)
    dev: str = ""
    cluster: list = field(default_factory=list)
    rollen: dict = field(default_factory=dict)
    socials: list = field(default_factory=list)
    rug_t: float | None = None
    ende: float = 0.0
    strohfeuer: bool = False
    _holders: dict = field(default_factory=dict)

    @property
    def art(self) -> str:
        """Eine von ``ARTEN``: was am Ende wirklich hinter dem Coin steckte."""
        if self.schicksal == "grad":
            if self.nach == "laeuft":
                return "rakete" if max(self.x[self.mig_i:] or [0]) >= POOL_SOL * math.sqrt(5) else "graduiert"
            return "grad_rug"
        return self.schicksal


class PumpSim:
    """Der Übungsmarkt. Schnittstelle wie ``LiveMarkt`` (neue, daten, preis, signale …) plus Ketten-Daten
    (``halter``, ``wallet_info``), Käufer-Verlauf für die Wal-Inspektion und Fills auf der echten Kurve."""

    kind = "uebung"
    sim = True

    def __init__(self, seed: int = 7, sol_usd: float = SOL_USD, starts_pro_stunde: int = STARTS_PRO_STUNDE):
        self.seed = seed
        self.sol_usd = sol_usd
        self.rate = starts_pro_stunde
        self.coins: dict[str, SimCoin] = {}
        self.wallets: dict[str, Wallet] = {}
        self.by_addr: dict[str, Wallet] = {}
        self._hours: set[int] = set()
        self._signals: list[dict] = []
        self._sichtbar: list[tuple[float, str]] = []     # (Zeit, Mint): ab wann der Strom den Coin meldet
        self._akteure: list[tuple] = []                   # (Zeit, Adresse, Mint, Seite, SOL) von Walen, Lockvögeln, Bots
        self._akt_ts: list[float] = []
        self._warn: list[tuple] = []                      # (Zeit, Mint, Adresse, Rolle) Verkäufe von Dev/Cluster
        self._warn_ts: list[float] = []
        self._n = 0
        self.folge: set[str] = set()                      # Adressen, deren Käufe der Sniper sehen will
        self.abfragen = 0                                 # „Rechenleistung“: Wallet-Abfragen der Inspektion
        self._population()

    # --- Wallets ---------------------------------------------------------------------------------------------------
    def _wallet(self, key: str, typ: str, **kw) -> Wallet:
        w = self.wallets.get(key)
        if w is None:
            w = Wallet(key, typ, _b58(self.seed, "w", key), **kw)
            self.wallets[key] = w
            self.by_addr[w.adresse] = w
        return w

    def _population(self) -> None:
        rng = _rng(self.seed, "pop")
        self.cex = [self._wallet(f"cex{i}", "cex", service=True, erstellt=-9e8) for i in range(6)]
        for i in range(N_SMART):
            self._wallet(f"s{i}", "smart", funder=rng.choice(self.cex).adresse, erstellt=-rng.uniform(3e6, 6e7),
                         skill=rng.uniform(0.3, 1.0))
        for i in range(N_LOCK):
            self._wallet(f"l{i}", "lock", funder=rng.choice(self.cex).adresse, erstellt=-rng.uniform(1e6, 3e7))
        for op in range(N_BOT_OPS):
            boss = self._wallet(f"bo{op}", "funder", funder=rng.choice(self.cex).adresse, erstellt=-rng.uniform(1e6, 2e7))
            for j in range(rng.randint(6, 18)):
                self._wallet(f"b{op}.{j}", "bot", funder=boss.adresse, erstellt=-rng.uniform(5e5, 1e7))

    def retail(self, n: int) -> str:
        key = f"r{n}"
        w = self.wallets.get(key)
        if w is None:
            rng = _rng(self.seed, "r", n)
            funder = rng.choice(self.cex).adresse if rng.random() < 0.75 else _b58(self.seed, "rf", n)
            w = self._wallet(key, "retail", funder=funder, erstellt=-rng.uniform(2e5, 9e7))
        return w.adresse

    def adresse(self, key: Any) -> str:
        if isinstance(key, int):
            return self.retail(key)
        return self.wallets[key].adresse

    # --- Erzeugen --------------------------------------------------------------------------------------------------
    def advance(self, ts: float) -> None:
        for hour in range(int(ts // 3600) - 1, int(ts // 3600) + 2):
            self._hour(hour)

    def _hour(self, hour: int) -> None:
        if hour in self._hours:
            return
        self._hours.add(hour)
        rng = _rng(self.seed, "h", hour)
        base = hour * 3600
        signals = []
        if rng.random() < 0.35:
            key, text = rng.choice(THEMEN)
            sig = {"ts": base + rng.randint(0, 3000), "konto": rng.choice(KONTEN), "text": text, "stichwort": key,
                   "stichwoerter": [key], "id": f"u{hour}"}
            signals.append(sig)
            self._signals.append(sig)
            self._signals.sort(key=lambda s: s["ts"])
        times = sorted(base + rng.uniform(0, 3600) for _ in range(max(1, int(rng.gauss(self.rate, self.rate ** 0.5)))))
        for sig in signals:
            times += [sig["ts"] + rng.uniform(15, 900) for _ in range(rng.randint(8, 16))]
        for i, ts in enumerate(sorted(times)):
            sig = next((s for s in signals if 0 <= ts - s["ts"] <= 1200), None)
            self._make(_rng(self.seed, "c", hour, i), ts, sig)

    def _make(self, rng: random.Random, ts: float, sig: dict | None) -> None:
        self._n += 1
        idx = self._n
        weights = [k[0] for k in KLASSEN]
        cls = KLASSEN[rng.choices(range(len(KLASSEN)), weights)[0]]
        bundle_n = rng.randint(cls[1], cls[2])
        p_grad, p_rug = cls[4], max(cls[3] - cls[4] * 0.7, 0.005)
        if sig:
            p_grad, p_rug = min(p_grad * 2.0, 0.8), min(p_rug * 1.4, 0.9)
        u = rng.random()
        schicksal = "grad" if u < p_grad else ("rug" if u < p_grad + p_rug else "tot")
        nach = ("rug" if rng.random() < 0.68 else "laeuft") if schicksal == "grad" else ""
        if sig and rng.random() < 0.75:
            stem = sig["stichwort"].upper()
            symbol = rng.choice([stem, stem + rng.choice(SILBEN), rng.choice(SILBEN) + stem, stem + "COIN"])[:10]
            name = rng.choice([f"{sig['stichwort'].title()} Coin", f"Official {sig['stichwort'].title()}",
                               f"{sig['stichwort'].title()} {rng.choice(SILBEN).title()}", symbol.title()])
        else:
            symbol = (rng.choice(SILBEN) + rng.choice(["", "2", "AI", "X", rng.choice(SILBEN)]))[:10]
            name = rng.choice([symbol.title(), f"{symbol.title()} Token", f"Baby {symbol.title()}", f"{symbol.title()} Inu"])
        coin = SimCoin(idx, _b58(self.seed, "m", idx, suffix="pump"), symbol, name, ts, schicksal, nach, bundle_n, sig)
        coin.socials = rng.sample(["Webseite", "X", "Telegram"], k=rng.randint(0, 3))
        self._bauen(rng, coin)
        self.coins[coin.mint] = coin
        bisect.insort(self._sichtbar, (ts + 0.35, coin.mint))

    def _bauen(self, rng: random.Random, coin: SimCoin) -> None:
        """Kurve, Akteure und Trades eines Coins."""
        steps = list(range(0, FINE_BIS, FINE))
        dev_sol = rng.uniform(0.1, 2.5) if rng.random() < 0.829 else 0.0
        if coin.schicksal == "rug":
            dev_sol = rng.uniform(0.8, 4.0)
        coin.dev = self._wallet(f"dev{coin.idx}", "dev", funder=rng.choice(self.cex).adresse if rng.random() < 0.5
                                else _b58(self.seed, "df", coin.idx), erstellt=coin.start - rng.uniform(600, 3e6)).adresse
        plan: list[tuple] = []   # (Zeit, Schlüssel, Seite, SOL, Rolle) – Seite +1 Kauf, −1 Verkauf (SOL = Anteil 0–1)
        plan.append((0.0, f"dev{coin.idx}", 1, dev_sol, "dev")) if dev_sol else None
        # Cluster (Cabal): bei Rugs immer, bei vielen Bundle-Käufern, manchmal ein Mini-Cluster
        n_cluster = 0
        if coin.schicksal == "rug" or coin.bundle_n >= 5:
            n_cluster = max(coin.bundle_n, rng.randint(5, 15))
        elif rng.random() < 0.25:
            n_cluster = rng.randint(2, 4)
        sichtbar = rng.random() < 0.65
        cfunder = self._wallet(f"cf{coin.idx}", "funder", funder=rng.choice(self.cex).adresse, erstellt=coin.start - 9e5)
        for j in range(n_cluster):
            key = f"c{coin.idx}.{j}"
            if sichtbar:
                if rng.random() < 0.5:
                    funder = cfunder.adresse
                else:
                    burner = self._wallet(f"cb{coin.idx}.{j}", "burner", funder=cfunder.adresse,
                                          erstellt=coin.start - rng.uniform(3600, 4e5))
                    funder = burner.adresse
            else:
                funder = rng.choice(self.cex).adresse
            w = self._wallet(key, "cluster", funder=funder, erstellt=coin.start - rng.uniform(1800, 5e5))
            coin.cluster.append(w.adresse)
            coin.rollen[w.adresse] = "cluster"
        wash = rng.random() < (0.55 if sichtbar else 0.15)
        if wash and n_cluster >= 2:
            for _ in range(rng.randint(2, 2 + n_cluster)):
                a, b = rng.sample(coin.cluster, 2)
                self.by_addr[a].transfers.add(b)
                self.by_addr[b].transfers.add(a)
        coin.rollen[coin.dev] = "dev"
        # Bundle-Käufer im Erstellungsblock
        bundle_keys = []
        if coin.bundle_n:
            if n_cluster >= coin.bundle_n and coin.bundle_n >= 5:
                bundle_keys = [f"c{coin.idx}.{j}" for j in range(coin.bundle_n)]
            else:
                op = rng.randrange(N_BOT_OPS)
                bundle_keys = [f"b{op}.{j % 6}" for j in range(coin.bundle_n)]
        for key in bundle_keys:
            plan.append((0.0, key, 1, rng.uniform(0.3, 2.5) if key.startswith("c") else rng.uniform(0.2, 1.2), "bundle"))
        # unbündelte Cluster-Käufe in den ersten Minuten
        for j in range(n_cluster):
            key = f"c{coin.idx}.{j}"
            if key not in bundle_keys:
                plan.append((rng.uniform(2, 120), key, 1, rng.uniform(0.4, 2.5), "cluster"))
        # Sniper-Bots: kaufen im ersten Block danach, verkaufen nach Sekunden
        for _ in range(rng.choices([0, rng.randint(1, 3), rng.randint(4, 8)], [0.35, 0.45, 0.2])[0]):
            op = rng.randrange(N_BOT_OPS)
            key = f"b{op}.{rng.randint(0, 5)}"
            t0 = rng.uniform(0.4, 2.0)
            plan.append((t0, key, 1, rng.uniform(0.1, 1.0), "bot"))
            plan.append((t0 + rng.uniform(6, 90), key, -1, 1.0, "bot"))

        # --- Grundkurve in echten SOL (r) bzw. Pool-SOL nach der Migration ---------------------------------------
        r0 = dev_sol + sum(p[3] for p in plan if p[0] == 0.0 and p[2] == 1 and p[4] == "bundle")
        r0 = min(r0, GRAD_SOL * 0.98) if coin.schicksal != "grad" else r0
        a = rng.uniform(0.5, 1.6)
        t_peak = 0.0
        if coin.schicksal == "tot":
            # Wie im echten Markt: Der stärkste Schwung kommt kurz vor dem Gipfel (die letzten Käufer sind der
            # Ausstieg der frühen), danach verkaufen die Halter schnell.
            a = rng.uniform(1.6, 3.5)
            p_peak = min(0.93, math.exp(rng.gauss(math.log(0.05), 1.0)))
            t_peak = min(1800.0, max(4.0, math.exp(rng.gauss(math.log(30 * (1 + 3 * p_peak)), 0.8))))
            if rng.random() < 0.10:
                # Strohfeuer: steigt in der ersten Minute so steil wie ein späterer Graduierter (Volumen-Bots,
                # Hype im Chat), bricht dann zusammen – die häufigste Falle für Schwung-Käufer.
                coin.strohfeuer = True
                a = rng.uniform(0.6, 1.4)
                p_peak = rng.uniform(0.12, 0.6)
                t_peak = min(180.0, max(6.0, math.exp(rng.gauss(math.log(30), 0.6))))
            r_peak = max(GRAD_SOL * p_peak, r0 * rng.uniform(0.9, 1.3))
            r_mid = r_peak * rng.uniform(0.35, 0.7)
            jump = r_peak - (r_peak - r_mid) * (rng.uniform(0.5, 0.9) if coin.strohfeuer else rng.uniform(0.3, 0.7))
            fall = rng.uniform(10, 60)
            r_end = r_mid * rng.uniform(0.05, 0.5)
            decay = rng.uniform(120, 1500)
            coin.ende = t_peak + fall + decay + rng.uniform(300, 1500)

            def base(t: float) -> float:
                if t <= t_peak:
                    return r0 + (r_peak - r0) * (t / t_peak) ** a
                if t <= t_peak + FINE:
                    return r_peak + (jump - r_peak) * (t - t_peak) / FINE
                if t <= t_peak + fall:
                    return jump + (r_mid - jump) * (t - t_peak - FINE) / max(fall - FINE, 1)
                return r_mid + (r_end - r_mid) * min(1.0, (t - t_peak - fall) / decay) ** 0.6
            if rng.random() < 0.6 and dev_sol:
                plan.append((t_peak + rng.uniform(-20, 120), f"dev{coin.idx}", -1, 1.0, "dev"))
        elif coin.schicksal == "rug":
            a = rng.uniform(0.8, 2.0)
            r_peak = GRAD_SOL * rng.uniform(0.35, 0.9)
            t_peak = min(1500.0, max(10.0, math.exp(rng.gauss(math.log(90), 0.9))))
            rug_t = t_peak + rng.uniform(3, 240)
            dauer = 2.0 if rng.random() < 0.55 else rng.uniform(20, 90)
            r_rest = r_peak * rng.uniform(0.02, 0.1)
            coin.rug_t = rug_t
            coin.ende = rug_t + rng.uniform(300, 1200)

            def base(t: float) -> float:
                if t <= t_peak:
                    return r0 + (r_peak - r0) * (t / t_peak) ** a
                if t <= rug_t:
                    return r_peak * (1 - 0.08 * (t - t_peak) / max(rug_t - t_peak, 1))
                top = r_peak * 0.92
                if t <= rug_t + dauer:
                    return top + (r_rest - top) * (t - rug_t) / dauer
                return r_rest * max(0.2, 1 - (t - rug_t - dauer) / 1800)
            for key in [f"dev{coin.idx}"] + [f"c{coin.idx}.{j}" for j in range(n_cluster)]:
                plan.append((rug_t + rng.uniform(0, dauer), key, -1, 1.0, "rug"))
        else:
            tg = min(3 * 3600.0, max(1.0, math.exp(rng.gauss(math.log(60), 1.5))))
            if coin.bundle_n >= 20 and rng.random() < 0.6:
                tg = rng.uniform(0.4, 1.2)
            t_peak = tg
            dip = rng.uniform(0.55, 0.85)
            dip_t = rng.uniform(30, 180)
            coin.ende = tg + LIFE_GRAD
            if coin.nach == "rug":
                bounce = rng.uniform(1.0, 1.4)
                bounce_t = rng.uniform(120, 1800)
                rug_after = rng.uniform(300, 36000)
                rug_dauer = rng.uniform(4, 60)
                rest = rng.uniform(0.1, 0.28)
                coin.rug_t = tg + rug_after
            else:
                m = min(60.0, max(0.6, math.exp(rng.gauss(math.log(2.2), 0.9))))
                peak_t = rng.uniform(600, 4 * 3600)
                end_mult = rng.uniform(0.3, 0.75)

            dips = [(rng.uniform(0.1, 0.9) * tg, rng.uniform(4, 20), rng.uniform(0.1, 0.3))
                    for _ in range(rng.randint(0, 3) if tg > 20 else 0)]

            def base(t: float) -> float:
                if t < tg:
                    val = r0 + (GRAD_SOL - r0) * (t / tg) ** a
                    for d_at, d_len, d_depth in dips:   # Rücksetzer unterwegs (Gewinnmitnahmen)
                        if d_at <= t <= d_at + d_len:
                            val *= 1 - d_depth * math.sin(math.pi * (t - d_at) / d_len)
                    return val
                s = t - tg
                low = POOL_SOL * dip
                if s <= dip_t:
                    return POOL_SOL + (low - POOL_SOL) * s / dip_t
                if coin.nach == "rug":
                    top = low * bounce
                    if s <= dip_t + bounce_t:
                        val = low + (top - low) * (s - dip_t) / bounce_t
                    else:
                        val = top * (1 - 0.15 * min(1.0, (s - dip_t - bounce_t) / 20000))
                    if s >= rug_after:
                        frac = min(1.0, (s - rug_after) / rug_dauer)
                        val = val + (POOL_SOL * rest - val) * frac
                    return val
                peak = POOL_SOL * math.sqrt(m)
                if s <= peak_t:
                    return low + (peak - low) * ((s - dip_t) / max(peak_t - dip_t, 1)) ** 0.8
                return peak + (peak * end_mult - peak) * min(1.0, (s - peak_t) / max(LIFE_GRAD - peak_t, 1))
            if coin.nach == "rug" and coin.rug_t:
                for key in [f"dev{coin.idx}"] + [f"c{coin.idx}.{j}" for j in range(n_cluster)]:
                    plan.append((coin.rug_t + rng.uniform(0, 30), key, -1, 1.0, "rug"))
            elif dev_sol and rng.random() < 0.5:
                plan.append((tg + rng.uniform(-10, 60), f"dev{coin.idx}", -1, 1.0, "dev"))
        coin.ende = min(coin.ende, LIFE_GRAD + 3 * 3600)
        steps += list(range(FINE_BIS, min(MID_BIS, int(coin.ende) + MID), MID))
        if coin.ende > MID_BIS:
            steps += list(range(MID_BIS, int(coin.ende) + COARSE, COARSE))

        # --- Wale (smart) und Lockvögel ---------------------------------------------------------------------------
        bumps: list[tuple] = []   # (Start, Anstieg-Dauer, Höhe, Halten bis, Abbau-Dauer, Rest)
        for i in range(N_SMART):
            w = self.wallets[f"s{i}"]
            if coin.schicksal == "grad":
                p = 0.06 * w.skill
            elif coin.schicksal == "rug":
                p = 0.012 * (1.2 - w.skill)
            else:
                p = 0.01 if t_peak and coin.ende and base(t_peak) > GRAD_SOL * 0.15 else 0.002
            if rng.random() >= p:
                continue
            level = GRAD_SOL * rng.uniform(0.08, 0.35)
            te = next((t for t in steps if base(t) >= level), None)
            if te is None or (coin.schicksal == "grad" and te >= t_peak):
                te = rng.uniform(3, 60)
            te += rng.uniform(0.5, 6)
            sol = rng.uniform(0.5, 4)
            plan.append((te, w.key, 1, sol, "smart"))
            if coin.schicksal == "grad":
                if coin.nach == "laeuft" and rng.random() < 0.3:
                    plan.append((t_peak + rng.uniform(600, 7200), w.key, -1, 1.0, "smart"))
                else:
                    plan.append((max(te + 5, t_peak + rng.uniform(-20, 60)), w.key, -1, 1.0, "smart"))
            elif coin.schicksal == "rug":
                exit_t = coin.rug_t - rng.uniform(1, 20) if w.skill > 0.7 else coin.rug_t + rng.uniform(0, 30)
                plan.append((max(te + 3, exit_t), w.key, -1, 1.0, "smart"))
            else:
                plan.append((max(te + 10, t_peak + rng.uniform(5, 120)), w.key, -1, 1.0, "smart"))
            hoch = rng.uniform(0.02, 0.05)
            dauer = rng.uniform(2, 6)
            halten = 1e9 if coin.schicksal == "grad" else te + dauer + rng.uniform(20, 90)
            bumps.append((te, dauer, hoch, halten, 60.0, 0.0))
        for i in range(N_LOCK):
            if rng.random() >= 0.02:
                continue
            te = rng.uniform(3, 40)
            dauer = rng.uniform(4, 15)
            hoch = rng.uniform(0.04, 0.10)
            plan.append((te, f"l{i}", 1, rng.uniform(1, 3), "lock"))
            plan.append((te + dauer + rng.uniform(0, 2), f"l{i}", -1, 1.0, "lock"))
            bumps.append((te, dauer, hoch, te + dauer, rng.uniform(20, 60), -hoch / 2))

        # --- Kurve mit Rauschen und Schüben ----------------------------------------------------------------------
        # Zufälliger Weg statt glatter Kurve (Brownsche Brücke): Bis zum Gipfel bzw. zur Graduierung wandert der
        # Kurs mit großen Ausschlägen – ob ein Anstieg weitergeht, lässt sich aus den letzten Sekunden kaum ablesen.
        rise = max(base(t_peak) - base(0.0), 1.0) if t_peak else 1.0
        amp = rng.uniform(0.15, 0.4) * rise
        bridge: list[float] = []
        walk = 0.0
        prev_t = 0.0
        for t in steps:
            if t > t_peak:
                break
            walk += rng.gauss(0, math.sqrt(max(t - prev_t, 1e-9)))
            bridge.append(walk)
            prev_t = t
        if bridge and t_peak > 0:
            end = bridge[-1]
            scale = amp / math.sqrt(t_peak / 4)
            bridge = [(w - (steps[k] / t_peak) * end) * scale for k, w in enumerate(bridge)]
        noise = 0.0
        xs: list[float] = []
        mig_i = None
        for i, t in enumerate(steps):
            phase = 1 if coin.schicksal == "grad" and t >= t_peak else 0
            if phase and mig_i is None:
                mig_i = i
            val = base(t)
            if i < len(bridge):
                val += bridge[i]
            if phase == 0:
                val = min(max(val, 0.0), GRAD_SOL * (0.999 if coin.schicksal == "grad" else 0.985))
                x = V_SOL0 + val
            else:
                x = max(val, 1.0)
            vol = 0.022 if t < FINE_BIS else (0.02 if t < MID_BIS else 0.022)
            noise = noise * 0.75 + rng.gauss(0, vol)
            factor = math.exp(noise)
            for start, rise, hoch, halten, abbau, rest in bumps:
                if t < start:
                    continue
                if t <= start + rise:
                    factor *= 1 + hoch * (t - start) / rise
                elif t <= halten:
                    factor *= 1 + hoch
                else:
                    frac = min(1.0, (t - halten) / abbau)
                    factor *= 1 + hoch + (rest - hoch) * frac
            x *= factor
            if phase == 0:
                x = min(max(x, V_SOL0), V_SOL0 + GRAD_SOL * (0.999 if coin.schicksal == "grad" else 0.985))
            xs.append(x)
        coin.t, coin.x, coin.mig_i = steps, xs, mig_i
        top = 0.0
        coin.xmax = []
        for x in xs:
            top = max(top, x)
            coin.xmax.append(top)
        self._trades(rng, coin, plan)

    def _x_index(self, coin: SimCoin, off: float) -> int:
        return max(0, min(len(coin.t) - 1, bisect.bisect_right(coin.t, off) - 1))

    def _phase(self, coin: SimCoin, i: int) -> int:
        return 1 if coin.mig_i is not None and i >= coin.mig_i else 0

    def _x_at(self, coin: SimCoin, off: float) -> tuple[float, int]:
        """Kurvenstand zwischen zwei Rasterpunkten linear: auch 0,5 s Verzögerung kosten auf einem steigenden Coin."""
        i = self._x_index(coin, off)
        j = i + 1
        if j >= len(coin.t) or off <= coin.t[i] or self._phase(coin, i) != self._phase(coin, j):
            return coin.x[i], i
        w = (off - coin.t[i]) / (coin.t[j] - coin.t[i])
        return coin.x[i] + (coin.x[j] - coin.x[i]) * min(max(w, 0.0), 1.0), i

    def _gedraenge(self, coin: SimCoin, off: float, x: float, kauf: bool) -> float:
        """Andere Bots handeln im selben Slot vor uns: wer auf Schwung kauft, kauft in die Menge hinein,
        wer im Fall verkauft, steht hinter den schnelleren Verkäufern. Liefert SOL, die vor uns durchgehen."""
        rng = _rng(self.seed, coin.mint, "gedraenge", round(off, 1), kauf)
        start = 0.0
        if kauf and off < 4.0:
            # Die ersten Blöcke: Dutzende Sniper mit höheren Tips; nach einem Musk/Trump-Post stürzen sich alle
            # auf jeden passenden Ticker. Wer hier mitbietet, kauft fast nie zum Startpreis.
            start = rng.uniform(0.3, 1.5) * (3.0 if coin.signal else 1.0)
        x10, _ = self._x_at(coin, max(off - 10, 0.0))
        bewegung = x - x10 if kauf else x10 - x
        return start + max(bewegung, 0.0) * rng.uniform(0.1, 0.5)

    def _trades(self, rng: random.Random, coin: SimCoin, plan: list[tuple]) -> None:
        """Trades erzeugen, die zur Kurve passen: geplante Akteure zuerst, der Rest sind Kleinanleger."""
        plan.sort(key=lambda p: p[0])
        held: dict[Any, float] = {}
        retail_holders: list[int] = []
        seen: set = set()
        pi = 0
        n_retail_base = rng.randrange(10 ** 8)
        n_retail = 0
        cb = cs = 0
        cbs = css = 0.0
        cnew = 0
        prev_x = coin.x[0]
        for i, t in enumerate(coin.t):
            phase = self._phase(coin, i)
            x = coin.x[i]
            price = preis_sol(x, phase)
            price_prev = preis_sol(prev_x, self._phase(coin, max(i - 1, 0)))
            nxt = coin.t[i + 1] if i + 1 < len(coin.t) else t + COARSE
            flow_actor = 0.0
            while pi < len(plan) and plan[pi][0] < nxt:
                when, key, side, amount, role = plan[pi]
                pi += 1
                addr = self.wallets[key].adresse if key in self.wallets else self.adresse(key)
                coin.rollen.setdefault(addr, role if role != "bundle" else "bundle")
                if side > 0:
                    tok = amount / max(price, 1e-12)
                    held[key] = held.get(key, 0.0) + tok
                    self._trade(coin, when, key, 1, amount, tok)
                    flow_actor += amount
                    cb += 1
                    cbs += amount
                    if key not in seen:
                        seen.add(key)
                        cnew += 1
                    if role in ("smart", "lock", "bot"):
                        self._akteur(coin.start + when, addr, coin.mint, 1, amount)
                else:
                    tok = held.get(key, 0.0) * amount
                    if tok <= 0:
                        continue
                    held[key] -= tok
                    sol = tok * price
                    self._trade(coin, when, key, -1, sol, tok)
                    flow_actor -= sol
                    cs += 1
                    css += sol
                    if role in ("smart", "lock", "bot"):
                        self._akteur(coin.start + when, addr, coin.mint, -1, sol)
                    if role in ("dev", "rug", "cluster") or key.startswith("c") or key.startswith("dev"):
                        self._warnung(coin.start + when, coin.mint, addr, "dev" if key.startswith("dev") else "cluster")
            # Kleinanleger erklären den Rest der Bewegung
            if i > 0 and t < coin.ende:
                dx = (x - prev_x) if self._phase(coin, i) == self._phase(coin, i - 1) else 0.0
                rest = dx - flow_actor
                hype = abs(dx) / max(prev_x, 1e-9)
                churn = abs(rest) * rng.uniform(0.2, 0.8) + (0.05 if t < MID_BIS else 0.02) * (1 + 20 * hype)
                buy_sol = max(rest, 0.0) + churn
                sell_sol = max(-rest, 0.0) + churn
                size = rng.uniform(0.15, 0.6) * (1 + x / 120)
                nb = min(8, int(buy_sol / size))
                for _ in range(nb):
                    if n_retail > 400 and retail_holders and rng.random() < 0.5:
                        rid = retail_holders[int(rng.random() * len(retail_holders))]
                    else:
                        rid = n_retail_base + n_retail
                        n_retail += 1
                    sol = buy_sol / nb
                    tok = sol / max(price, 1e-12)
                    if held.get(rid, 0.0) <= 0:
                        retail_holders.append(rid)
                    held[rid] = held.get(rid, 0.0) + tok
                    self._trade(coin, t + rng.random() * (nxt - t), rid, 1, sol, tok)
                    cb += 1
                    cbs += sol
                    if rid not in seen:
                        seen.add(rid)
                        cnew += 1
                remaining = sell_sol
                ns = 0
                while remaining > size * 0.3 and retail_holders and ns < 8:
                    k = int(rng.random() * len(retail_holders))
                    rid = retail_holders[k]
                    have = held.get(rid, 0.0)
                    want = min(have, remaining / max(price, 1e-12) * (0.4 + 0.6 * rng.random()))
                    if have - want <= have * 0.02:
                        want = have
                        retail_holders[k] = retail_holders[-1]
                        retail_holders.pop()
                    if want <= 0:
                        continue
                    ns += 1
                    held[rid] = have - want
                    sol = want * price
                    remaining -= sol
                    self._trade(coin, t + rng.random() * (nxt - t), rid, -1, sol, want)
                    cs += 1
                    css += sol
            coin.c_buys.append(cb)
            coin.c_sells.append(cs)
            coin.c_bsol.append(cbs)
            coin.c_ssol.append(css)
            coin.c_new.append(cnew)
            prev_x = x
            del price_prev
        order = sorted(range(len(coin.tr_t)), key=coin.tr_t.__getitem__)
        for name in ("tr_t", "tr_w", "tr_s", "tr_sol", "tr_tok"):
            values = getattr(coin, name)
            setattr(coin, name, [values[j] for j in order])

    @staticmethod
    def _trade(coin: SimCoin, off: float, key: Any, side: int, sol: float, tok: float) -> None:
        coin.tr_t.append(off)
        coin.tr_w.append(key)
        coin.tr_s.append(side)
        coin.tr_sol.append(sol)
        coin.tr_tok.append(tok)

    def _akteur(self, ts: float, addr: str, mint: str, side: int, sol: float) -> None:
        pos = bisect.bisect_right(self._akt_ts, ts)
        self._akt_ts.insert(pos, ts)
        self._akteure.insert(pos, (ts, addr, mint, side, sol))

    def _warnung(self, ts: float, mint: str, addr: str, rolle: str) -> None:
        pos = bisect.bisect_right(self._warn_ts, ts)
        self._warn_ts.insert(pos, ts)
        self._warn.insert(pos, (ts, mint, addr, rolle))

    # --- Abfragen wie im echten Markt -----------------------------------------------------------------------------
    async def neue(self, since: float, ts: float) -> list[dict]:
        self.advance(ts)
        lo = bisect.bisect_right(self._sichtbar, (since, "￿"))
        hi = bisect.bisect_right(self._sichtbar, (ts, "￿"))
        return [self._daten(self.coins[m], ts) for _, m in self._sichtbar[lo:hi]]

    def naechstes(self, ts: float) -> float:
        """Nächster Zeitpunkt nach ``ts``, an dem etwas Neues sichtbar wird (Start, Post, Kauf eines gefolgten Wals)."""
        self.advance(ts)
        cands = []
        i = bisect.bisect_right(self._sichtbar, (ts, "￿"))
        if i < len(self._sichtbar):
            cands.append(self._sichtbar[i][0])
        for s in self._signals:
            if s["ts"] > ts:
                cands.append(s["ts"])
                break
        if self.folge:
            j = bisect.bisect_right(self._akt_ts, ts)
            while j < len(self._akteure) and len(cands) < 4:
                if self._akteure[j][1] in self.folge and self._akteure[j][3] > 0:
                    cands.append(self._akteure[j][0] + 0.35)
                    break
                j += 1
        return min(cands) if cands else ts + 60

    def _window(self, coin: SimCoin, i: int, seconds: float) -> int:
        return self._x_index(coin, coin.t[i] - seconds) if coin.t[i] - seconds >= 0 else -1

    def _daten(self, coin: SimCoin, ts: float) -> dict:
        off = max(0.0, ts - coin.start)
        i = self._x_index(coin, off)
        phase = self._phase(coin, i)
        x = coin.x[i]
        price = preis_sol(x, phase) * self.sol_usd
        mcap = price * SUPPLY
        j5, j1, j30 = self._window(coin, i, 300), self._window(coin, i, 60), self._window(coin, i, 30)

        def since(arr: list, j: int) -> float:
            return arr[i] - (arr[j] if j >= 0 else 0)
        x5 = coin.x[max(j5, 0)]
        p5 = preis_sol(x5, self._phase(coin, max(j5, 0))) * self.sol_usd
        kurve = 100.0 if phase else (x - V_SOL0) / GRAD_SOL * 100
        x30 = coin.x[max(j30, 0)]
        k30 = 100.0 if self._phase(coin, max(j30, 0)) else (x30 - V_SOL0) / GRAD_SOL * 100
        peak = coin.xmax[i]
        rugged = phase == 1 and x < POOL_SOL * 0.32 or (phase == 0 and (peak - V_SOL0) > 20 and (x - V_SOL0) < (peak - V_SOL0) * 0.12)
        return {"mint": coin.mint, "symbol": coin.symbol, "name": coin.name, "quelle": "uebung",
                "alter_s": int(off), "preis_usd": price, "marktwert_usd": round(mcap, 2),
                "phase": "pumpswap" if phase else "kurve", "kurve_pct": round(kurve, 1),
                "tempo_30s": round(kurve - k30, 1),
                "liquiditaet_usd": round(((x - V_SOL0) if phase == 0 else x) * 2 * self.sol_usd, 2),
                "volumen_5m_usd": round((since(coin.c_bsol, j5) + since(coin.c_ssol, j5)) * self.sol_usd, 2),
                "preisaenderung_5m_pct": round((price / p5 - 1) * 100, 1) if p5 else 0.0,
                "kaeufe_5m": int(since(coin.c_buys, j5)), "verkaeufe_5m": int(since(coin.c_sells, j5)),
                "kaeufer_1m": int(since(coin.c_new, j1)), "kaeufer_gesamt": coin.c_new[i],
                "holder": int(coin.c_new[i] * 0.8) + 1, "bundle_wallets": coin.bundle_n,
                "mint_authority": False, "freeze_authority": False, "verkaufbar": True, "steuer_pct": 0.0,
                "lp_gesperrt_pct": 100.0, "socials": coin.socials, "rugged": bool(rugged),
                "signal": coin.signal, "ersteller": coin.dev}

    async def daten(self, mint: str, ts: float) -> dict | None:
        coin = self.coins.get(mint)
        return self._daten(coin, ts) if coin else None

    async def preis(self, mint: str, ts: float) -> float | None:
        coin = self.coins.get(mint)
        if not coin:
            return None
        x, i = self._x_at(coin, ts - coin.start)
        return preis_sol(x, self._phase(coin, i)) * self.sol_usd

    def verkaufbar(self, mint: str) -> bool:
        return mint in self.coins

    def liquide(self, mint: str, ts: float) -> bool:
        return True  # Pump.fun: die Kurve nimmt immer zurück, LP wird bei der Migration verbrannt

    async def signale(self, since: float, ts: float) -> list[dict]:
        self.advance(ts)
        return [s for s in self._signals if since < s["ts"] <= ts]

    def art(self, mint: str) -> str:
        coin = self.coins.get(mint)
        return coin.art if coin else ""

    # --- Ketten-Daten -----------------------------------------------------------------------------------------------
    async def halter(self, mint: str, ts: float, n: int = 20) -> list[dict]:
        return self.halter_sync(mint, ts, n)

    def halter_sync(self, mint: str, ts: float, n: int = 20) -> list[dict]:
        """Die größten Halter zum Zeitpunkt ``ts`` (ohne Kurve/Pool) – wie ``getTokenLargestAccounts``."""
        coin = self.coins.get(mint)
        if not coin:
            return []
        off = ts - coin.start
        bucket = int(off // 5)
        cached = coin._holders.get(bucket)
        if cached is None:
            hi = bisect.bisect_right(coin.tr_t, off)
            bal: dict[Any, float] = {}
            for k in range(hi):
                bal[coin.tr_w[k]] = bal.get(coin.tr_w[k], 0.0) + coin.tr_s[k] * coin.tr_tok[k]
            top = sorted(((v, w) for w, v in bal.items() if v > 1), key=lambda item: item[0], reverse=True)[:40]
            cached = [(self.adresse(w), v) for v, w in top]
            coin._holders = {bucket: cached}
        return [{"adresse": a, "menge": v, "anteil_pct": round(v / SUPPLY * 100, 3)} for a, v in cached[:n]]

    async def wallet_info(self, adresse: str) -> dict:
        return self.wallet_info_sync(adresse)

    def wallet_info_sync(self, adresse: str) -> dict:
        """Was eine Ketten-Abfrage über eine Wallet verrät: wer sie mit SOL befüllt hat, wann, an wen sie SOL schickte,
        und ob der Geldgeber eine Sammeladresse (Börse, Dienst) ist."""
        self.abfragen += 1
        w = self.by_addr.get(adresse)
        if not w:
            return {"adresse": adresse, "funder": "", "service": False, "erstellt": None, "transfers": []}
        f = self.by_addr.get(w.funder)
        ff = self.by_addr.get(f.funder) if f else None
        return {"adresse": adresse, "funder": w.funder, "funder_service": bool(f and f.service),
                "funder_funder": f.funder if f else "", "funder_funder_service": bool(ff and ff.service),
                "service": w.service, "erstellt": w.erstellt,
                "transfers": sorted(w.transfers)}

    async def warn_verkaeufe(self, mints: set, since: float, ts: float) -> list[dict]:
        """Verkäufe von Entwickler- und Cluster-Wallets in gehaltenen Coins (Strom der Token-Trades)."""
        lo = bisect.bisect_right(self._warn_ts, since)
        hi = bisect.bisect_right(self._warn_ts, ts)
        return [{"ts": t, "mint": m, "adresse": a, "rolle": r} for t, m, a, r in self._warn[lo:hi] if m in mints]

    async def wal_kaeufe(self, adressen: set, since: float, ts: float) -> list[dict]:
        """Käufe gefolgter Wallets (Strom ``subscribeAccountTrade``), sichtbar 0,35 s nach dem Kauf."""
        lo = bisect.bisect_right(self._akt_ts, since - 0.35)
        hi = bisect.bisect_right(self._akt_ts, ts - 0.35)
        return [{"ts": t, "adresse": a, "mint": m, "sol": s} for t, a, m, side, s in self._akteure[lo:hi]
                if side > 0 and a in adressen]

    async def wal_verkaeufe(self, adressen: set, since: float, ts: float) -> list[dict]:
        lo = bisect.bisect_right(self._akt_ts, since - 0.35)
        hi = bisect.bisect_right(self._akt_ts, ts - 0.35)
        return [{"ts": t, "adresse": a, "mint": m, "sol": s} for t, a, m, side, s in self._akteure[lo:hi]
                if side < 0 and a in adressen]

    def kaeufer_verlauf(self, mint: str) -> dict[str, list[tuple]]:
        """Alle Trades eines Coins je Wallet: {Adresse: [(Zeit, Seite, SOL, Token, Preis), …]} – für die Inspektion."""
        coin = self.coins.get(mint)
        if not coin:
            return {}
        out: dict[str, list[tuple]] = {}
        for k in range(len(coin.tr_t)):
            key = coin.tr_w[k]
            addr = self.adresse(key)
            out.setdefault(addr, []).append((coin.start + coin.tr_t[k], coin.tr_s[k], coin.tr_sol[k], coin.tr_tok[k]))
        return out

    async def wallet_historie(self, adresse: str, n: int = 80) -> list[dict]:
        """Frühere Trades einer Wallet (vor dem Probelauf), wie ein Blick in ihren Verlauf: eigenes Ergebnis und was
        ein Kopierer mit 2 s Verzögerung bekommen hätte. Kostet Abfragen – darum erst nach einem Verkauf."""
        self.abfragen += 3
        w = self.by_addr.get(adresse)
        if not w:
            return []
        rng = _rng(self.seed, "hist", adresse)
        count = {"smart": rng.randint(30, 80), "lock": rng.randint(20, 60), "bot": rng.randint(30, 60),
                 "cluster": rng.randint(0, 4), "dev": rng.randint(0, 6), "retail": rng.randint(2, 25)}.get(w.typ, 0)
        out = []
        for k in range(min(count, n)):
            if w.typ == "smart":
                own = rng.gauss(0.05 + 0.22 * w.skill, 0.45)
                copy = own - abs(rng.gauss(0.10, 0.06))
            elif w.typ == "lock":
                own = rng.gauss(0.22, 0.35)
                copy = rng.gauss(-0.18, 0.3)
            elif w.typ == "bot":
                own = rng.gauss(0.04, 0.4)
                copy = rng.gauss(-0.25, 0.3)
            elif w.typ in ("cluster", "dev"):
                own = rng.gauss(0.8, 0.9)
                copy = rng.gauss(-0.5, 0.3)
            else:
                own = rng.gauss(-0.1, 0.6)
                copy = own - abs(rng.gauss(0.08, 0.06))
            out.append({"eigen": round(max(own, -1.0), 4), "kopie": round(max(copy, -1.0), 4),
                        "ts": -rng.uniform(3600, 30 * 86400)})
        return out

    # --- Ausführen auf der Kurve ----------------------------------------------------------------------------------
    def _state(self, mint: str, ts: float, kauf: bool | None = None) -> tuple[float, float, float]:
        coin = self.coins[mint]
        off = ts - coin.start
        x, i = self._x_at(coin, off)
        phase = self._phase(coin, i)
        if kauf is not None:
            g = self._gedraenge(coin, off, x, kauf)
            x = x + g if kauf else max(x - g, 0.5 if phase else V_SOL0)
        k = K_CURVE if phase == 0 else K_POOL
        fee = FEE_CURVE if phase == 0 else pool_fee(preis_sol(x, phase) * SUPPLY * self.sol_usd)
        return x, k, fee

    def fill_kauf(self, mint: str, ts: float, sol: float) -> tuple[float, float]:
        """Token für ``sol`` SOL zum Kurvenstand bei ``ts`` (mit eigenem Preiseinfluss, Gedränge und Gebühr)."""
        x, k, fee = self._state(mint, ts, kauf=True)
        y = k / x
        x2 = x + sol * (1 - fee)
        return y - k / x2, fee

    def fill_verkauf(self, mint: str, ts: float, tokens: float) -> tuple[float, float]:
        x, k, fee = self._state(mint, ts, kauf=False)
        y = k / x
        x2 = k / (y + tokens)
        return (x - x2) * (1 - fee), fee


def kalibrierung(seed: int = 3, stunden: int = 24) -> dict:
    """Wie nah der Übungsmarkt an den Zahlen der Recherche liegt (für Tests und docs/trading.md)."""
    m = PumpSim(seed=seed)
    start = 1_767_225_600 + seed * 86400
    m.advance(start)
    for h in range(stunden):
        m.advance(start + h * 3600)
    coins = [c for c in m.coins.values() if start <= c.start < start + stunden * 3600]
    grad = [c for c in coins if c.schicksal == "grad"]
    by_cls: dict[str, list] = {}
    for c in coins:
        key = "0" if c.bundle_n == 0 else "1-4" if c.bundle_n <= 4 else "5-19" if c.bundle_n <= 19 else "20+"
        by_cls.setdefault(key, []).append(c)
    tg = sorted(c.t[c.mig_i] for c in grad if c.mig_i is not None)
    after = [c for c in grad if c.nach == "rug" and c.rug_t is not None and c.rug_t - c.t[c.mig_i] <= 24 * 3600]
    start_mcap = preis_sol(V_SOL0, 0) * SUPPLY * m.sol_usd
    grad_mcap = preis_sol(X_GRAD, 0) * SUPPLY * m.sol_usd
    return {"coins": len(coins), "graduiert_pct": round(len(grad) / max(len(coins), 1) * 100, 2),
            "graduierung_median_s": tg[len(tg) // 2] if tg else None,
            "graduiert_unter_60s_pct": round(sum(1 for t in tg if t < 60) / max(len(tg), 1) * 100, 1),
            "rug_nach_migration_pct": round(len(after) / max(len(grad), 1) * 100, 1),
            "start_marktwert_usd": round(start_mcap), "graduierung_marktwert_usd": round(grad_mcap),
            "klassen": {k: {"anteil_pct": round(len(v) / len(coins) * 100, 1),
                            "rug_pct": round(sum(1 for c in v if c.schicksal == "rug" or c.nach == "rug") / len(v) * 100, 1),
                            "graduiert_pct": round(sum(1 for c in v if c.schicksal == "grad") / len(v) * 100, 1)}
                        for k, v in sorted(by_cls.items())}}
