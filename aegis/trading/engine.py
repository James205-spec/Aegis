"""Der Sniper: Signale und neue Coins beobachten, prüfen, kaufen, Positionen überwachen, verkaufen.

Ein Schritt (``Sniper.schritt``) läuft gleich – im Dauerbetrieb alle paar Sekunden (``TradingService.loop``, nur auf
dem Server) und im Probelauf (``probelauf``), der Stunden des Übungsmarkts in Sekunden durchspielt.

Einstiegsarten (0.78.0, ``cfg["strategie"]``):

* **Schwung** – frische Pump.fun-Coins werden Sekunde für Sekunde beobachtet. Steigt die Bonding Curve schnell, mit
  vielen neuen Käufern und wenig Verkäufen, prüft der Ketten-Scan die Halter (verbundene Wallets, Bundles) und der
  Sniper kauft. Das ist der Teil, bei dem Tempo zählt: Graduierte Coins brauchen im Median nur ~1 Minute.
* **Sniper** – Sofortkauf im ersten Block nach dem Start (nur bei passendem Post, ohne Bundles) – riskant.
* **Wal-Signal** – eine gefolgte Wallet (``wale.py``) kauft → nach Scam- und Ketten-Prüfung sofort mitkaufen.

Ablauf je Kauf: Einstiegsart → Ketten-Scan (parallel, einmal je Coin) → Scam-Prüfung → Risikowächter → KI (optional,
darf nur ablehnen, kostet Zeit) → Kauf. Je offener Position: Notfall-Verkauf (Entwickler/Verbund verkauft),
Stop-Loss, Take-Profit, Graduierung, Nachlauf-Stopp, Zeit-Stopp, Haltezeit. Nach jedem Verkauf inspiziert der Sniper
die frühen Käufer des Coins (Wal-Radar).
"""
from __future__ import annotations

import asyncio
import json
import logging
import secrets
import time
from typing import Any

from ..core import Core
from . import einstellungen, kette, ki, markt as markets, risiko, scam, sim, wale
from .ausfuehren import EchtBoerse, EchtSolana, Papier, TradeError

log = logging.getLogger("aegis.trading")
TICK = 2  # Sekunden zwischen zwei Schritten im Dauerbetrieb (Schwung auf der Kurve dauert oft nur Sekunden)
STRAT_NAME = {"momentum": "Schwung", "snipe": "Sniper", "copy": "Wal-Signal", "": "Regeln"}


def _id() -> str:
    return secrets.token_hex(8)


def _leer() -> dict:
    return {"sicherheit": 0, "ampel": "gelb", "kaufbar": False, "gruende": [], "pluspunkte": [], "checks": [],
            "hart_verletzt": 0}


def lauf_id(cfg: dict) -> str:
    return "echt" if cfg["handel"] == "echt" else f"papier-{cfg['quelle']}"


def lauf_name(lauf: str) -> str:
    if lauf == "echt":
        return "Echter Handel"
    if lauf == "papier-uebung":
        return "Papierhandel · Übungsmarkt"
    if lauf == "papier-live":
        return "Papierhandel · echter Markt"
    return "Probelauf"


class Sniper:
    def __init__(self, core: Core, cfg: dict, markt, lauf: str, ausfuehrung, start_usd: float,
                 entscheider=None, notify=None, user: dict | None = None):
        self.core, self.cfg, self.markt, self.lauf = core, cfg, markt, lauf
        self.exe = ausfuehrung
        self.start_usd = start_usd
        self.entscheider = entscheider or (lambda token, report, lage: ki.entscheiden(core, cfg, token, report, lage))
        self.notify = notify or (lambda text, wichtig=False: None)
        self.user = user
        self.last_scan = 0.0
        self.last_snapshot = 0.0
        self.signals: list[dict] = []
        self.snapshot_every = 60.0
        self.watch: dict[str, dict] = {}  # Beobachtungsliste: zu junge Coins / Schwung-Kandidaten
        self.scans: dict[str, dict] = {}  # Ketten-Scan je Coin (einmal, dann zwischengespeichert)
        self.mit_ki = bool(cfg.get("ki_an") and cfg.get("modell"))
        self.tempo = sim.tempo(cfg, "stream" if getattr(markt, "kind", "") in ("uebung", "strom") or
                               getattr(markt, "strom", None) else "poll", self.mit_ki)
        if hasattr(ausfuehrung, "tempo"):
            ausfuehrung.tempo = self.tempo
        self.folge: set[str] = wale.folge(core, lauf)
        if hasattr(markt, "folge"):
            markt.folge = set(self.folge)
        self.zaehler = {"neu": 0, "schwung": 0, "sniper": 0, "kopie": 0, "notfall": 0}

    RETRY = {"Alter", "Halter", "Liquidität", "Volumen (5 min)"}
    WATCH_SECONDS = 15 * 60
    RECHECK_SECONDS = 15
    MOMENTUM_RECHECK = 2.0

    # --- Protokoll -----------------------------------------------------------------------------------------------
    def ereignis(self, ts: float, art: str, text: str) -> None:
        self.core.db.x("INSERT INTO trading_ereignisse(id, lauf, ts, art, text) VALUES(?,?,?,?,?)",
                       (_id(), self.lauf, ts, art, text[:500]))

    def _kandidat(self, ts: float, token: dict, report: dict, entscheidung: str, begruendung: str) -> None:
        sig = token.get("signal") or {}
        data = {k: token.get(k) for k in ki.FELDER + ("quelle", "url") if token.get(k) is not None}
        self.core.db.x("INSERT INTO trading_kandidaten(id, lauf, ts, mint, symbol, name, sicherheit, ampel, kaufbar, "
                       "gruende, entscheidung, begruendung, signal, daten) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                       (_id(), self.lauf, ts, token["mint"], token.get("symbol", ""), token.get("name", ""),
                        report["sicherheit"], report["ampel"], int(report["kaufbar"]),
                        json.dumps(report["gruende"], ensure_ascii=False), entscheidung, begruendung[:300],
                        f"@{sig.get('konto')}: {sig.get('stichwort', '')}" if sig else "",
                        json.dumps(data, ensure_ascii=False, default=str)))

    # --- Signale -------------------------------------------------------------------------------------------------
    def _match_signal(self, token: dict, ts: float) -> None:
        if token.get("signal"):
            sig = token["signal"]
            token["signal_abstand_s"] = max(0, (ts - (token.get("alter_s") or 0)) - sig["ts"])
            return
        window = self.cfg["signale"]["fenster_min"] * 60
        start = ts - (token.get("alter_s") or 0)
        text = f"{token.get('symbol', '')} {token.get('name', '')}".lower()
        extra = self.cfg["signale"]["stichwoerter"]
        for sig in reversed(self.signals):
            if not 0 <= start - sig["ts"] <= window:
                continue
            words = sig.get("stichwoerter") or [sig.get("stichwort", "")]
            hit = next((w for w in list(words) + extra if w and len(w) >= 3 and w in text), "")
            if hit:
                token["signal"] = {**sig, "stichwort": hit}
                token["signal_abstand_s"] = start - sig["ts"]
                return

    # --- Ein Schritt ---------------------------------------------------------------------------------------------
    async def schritt(self, ts: float) -> None:
        since = self.last_scan or ts - 60
        for sig in await self.markt.signale(since, ts):
            self.signals.append(sig)
            self.signals = self.signals[-50:]
            self.core.db.x("INSERT INTO trading_signale(id, lauf, ts, konto, text, stichwort) VALUES(?,?,?,?,?,?)",
                           (_id(), self.lauf, sig["ts"], sig.get("konto", ""), sig.get("text", "")[:280],
                            sig.get("stichwort", "")))
            self.ereignis(sig["ts"], "signal", f"Post von @{sig.get('konto')}: „{sig.get('text', '')[:120]}“ – "
                                               f"achte auf Starts mit „{sig.get('stichwort', '')}“")
        tokens = await self.markt.neue(since, ts)
        self.last_scan = ts
        strat = self.cfg["strategie"]
        for token in tokens:
            if token.get("phase"):
                await self._neu(token, ts)
            else:
                await self._pruefen(token, ts)
        if strat["copy"] and self.folge and hasattr(self.markt, "wal_kaeufe"):
            for buy in await self.markt.wal_kaeufe(self.folge, since, ts):
                await self._kopie(buy, ts)
        if self.cfg["filter"].get("notfall_verkauf") and hasattr(self.markt, "warn_verkaeufe"):
            await self._notfall(since, ts)
        if hasattr(self.markt, "wal_verkaeufe"):
            await self._wal_raus(since, ts)
        for mint, item in list(self.watch.items()):
            due = self.MOMENTUM_RECHECK if item.get("art") == "schwung" else self.RECHECK_SECONDS
            if ts - item["last"] < due:
                continue
            fresh = await self.markt.daten(mint, ts)
            if fresh is None:
                self.watch.pop(mint, None)
                continue
            if item["token"].get("signal") and not fresh.get("signal"):
                fresh["signal"] = item["token"]["signal"]
            if item.get("art") == "schwung":
                item["last"] = ts
                await self._schwung({**item["token"], **fresh}, ts, item)
            else:
                await self._pruefen({**item["token"], **fresh}, ts, watched=item)
        await self._ueberwachen(ts)
        if ts - self.last_snapshot >= self.snapshot_every:
            self.snapshot(ts)

    # --- Einstiegsarten ------------------------------------------------------------------------------------------
    async def _neu(self, token: dict, ts: float) -> None:
        """Ein frischer Pump.fun-Coin: Sniper sofort, Schwung auf die Beobachtungsliste."""
        self.zaehler["neu"] += 1
        self._match_signal(token, ts)
        strat = self.cfg["strategie"]
        if strat["snipe"] and (token.get("alter_s") or 0) <= 5:
            why = self._vorpruefung_snipe(token)
            if not why:
                await self._einstieg(token, ts, "snipe", "Sofortkauf nach dem Start")
                return
        if strat["momentum"]:
            if self.cfg["signale"]["nur_mit_signal"] and not token.get("signal"):
                return
            self.watch[token["mint"]] = {"token": token, "first": ts, "last": ts, "art": "schwung"}

    def _vorpruefung_snipe(self, token: dict) -> str:
        strat = self.cfg["strategie"]
        if strat["snipe_nur_signal"] and not token.get("signal"):
            return "kein Signal"
        if (token.get("bundle_wallets") or 0) > strat["snipe_max_bundle"]:
            return f"{token.get('bundle_wallets')} Käufer im Erstellungsblock"
        return ""

    def _vorpruefung_schwung(self, token: dict) -> tuple[str, bool]:
        """Leer = Einstieg prüfen. Zweiter Wert: Coin weiter beobachten?"""
        strat = self.cfg["strategie"]
        age = token.get("alter_s") or 0
        kurve = token.get("kurve_pct") or 0.0
        if token.get("phase") != "kurve" or token.get("rugged"):
            return "nicht mehr auf der Kurve", False
        if age > strat["max_alter_s"]:
            return "zu alt", False
        if age >= 90 and kurve < max(3.0, strat["min_kurve_pct"] * 0.4):
            return "kein Schwung", False
        if kurve > strat["max_kurve_pct"]:
            return f"Kurve schon bei {kurve:.0f} %", kurve < 97
        if kurve < strat["min_kurve_pct"]:
            return "Kurve noch zu niedrig", True
        if (token.get("tempo_30s") or 0) < strat["min_tempo_30s"]:
            return "zu langsam", True
        if (token.get("kaeufer_1m") or 0) < strat["min_kaeufer_1m"]:
            return "zu wenige neue Käufer", True
        buys, sells = token.get("kaeufe_5m") or 0, token.get("verkaeufe_5m") or 0
        if buys + sells and sells / (buys + sells) * 100 > strat["max_verkauf_pct"]:
            return "zu viele Verkäufe", True
        return "", True

    async def _schwung(self, token: dict, ts: float, item: dict) -> None:
        why, keep = self._vorpruefung_schwung(token)
        if why:
            if not keep:
                self.watch.pop(token["mint"], None)
            return
        self.watch.pop(token["mint"], None)
        self.zaehler["schwung"] += 1
        await self._einstieg(token, ts, "momentum", f"Kurve {token.get('kurve_pct', 0):.0f} %, +{token.get('tempo_30s', 0):.0f} "
                                                    f"Punkte in 30 s, {token.get('kaeufer_1m', 0)} neue Käufer/min")

    async def _kopie(self, buy: dict, ts: float) -> None:
        strat = self.cfg["strategie"]
        if self.core.db.one("SELECT 1 FROM trading_positionen WHERE lauf = ? AND mint = ? AND status != 'geschlossen'",
                            (self.lauf, buy["mint"])):
            return
        token = await self.markt.daten(buy["mint"], ts)
        if not token:
            return
        self.zaehler["kopie"] += 1
        self._match_signal(token, ts)
        delay = ts - buy["ts"] + self.tempo["senden_s"]
        before = await self.markt.preis(buy["mint"], buy["ts"])
        rise = (token["preis_usd"] / before - 1) * 100 if before else 0.0
        who = wale.kurz(buy["adresse"])
        if delay > strat["copy_max_verzoegerung_s"]:
            self._kandidat(ts, token, _leer(), "ausgelassen", f"Wal {who}: zu spät ({delay:.1f} s)")
            return
        if rise > strat["copy_max_anstieg_pct"]:
            self._kandidat(ts, token, _leer(), "ausgelassen", f"Wal {who}: schon {rise:+.0f} % seit seinem Kauf")
            return
        if (token.get("alter_s") or 0) > strat["copy_max_alter_s"]:
            self._kandidat(ts, token, _leer(), "ausgelassen", f"Wal {who}: Coin zu alt")
            return
        await self._einstieg(token, ts, "copy", f"Wal {who} kauft {buy['sol']:.2f} SOL", wal=buy["adresse"])

    async def _scan(self, token: dict, ts: float) -> tuple[dict | None, float]:
        """Ketten-Scan – einmal je Coin; der erste kostet Zeit (Abfragen), danach aus dem Zwischenspeicher."""
        if not self.cfg["filter"].get("kette_scan") or not hasattr(self.markt, "halter"):
            return None, 0.0
        cached = self.scans.get(token["mint"])
        if cached and ts - cached["_ts"] < 30:
            return cached, 0.0
        start = ts - (token.get("alter_s") or 0)
        try:
            scan = await kette.scannen(self.markt, token["mint"], ts, token.get("ersteller", ""), start_ts=start)
        except Exception as exc:  # noqa: BLE001 – kein Scan = unbekannt = kein Kauf
            log.info("Ketten-Scan %s: %s", token.get("symbol"), exc)
            scan = {"vollstaendig": False, "cluster_pct": None}
        scan["_ts"] = ts
        self.scans[token["mint"]] = scan
        if len(self.scans) > 400:
            for key in list(self.scans)[:200]:
                self.scans.pop(key, None)
        return scan, (0.0 if cached else self.tempo["kette_s"])

    async def _einstieg(self, token: dict, ts: float, modus: str, grund: str, wal: str = "") -> None:
        if self.core.db.one("SELECT 1 FROM trading_positionen WHERE lauf = ? AND mint = ?", (self.lauf, token["mint"])):
            return
        scan, wait = await self._scan(token, ts)
        if scan is not None:
            token = {**token, "kette": scan}
            if wait:
                fresh = await self.markt.daten(token["mint"], ts + wait)
                token = {**token, **(fresh or {}), "kette": scan}
        report = scam.pruefen(token, self.cfg["filter"])
        decide_ts = ts + wait
        if not report["kaufbar"]:
            self._kandidat(decide_ts, token, report, "abgelehnt", f"{STRAT_NAME[modus]}: {scam.kurz(report)}")
            return
        await self._kaufen(token, report, decide_ts, modus, grund, wal)

    async def _wal_raus(self, since: float, ts: float) -> None:
        """Kopierte Wallet verkauft → wir auch (sie weiß meist, warum)."""
        held = {r["wal"]: r for r in self.core.db.q("SELECT * FROM trading_positionen WHERE lauf = ? AND status = 'offen' "
                                                     "AND wal != ''", (self.lauf,))}
        if not held:
            return
        for sale in await self.markt.wal_verkaeufe(set(held), since, ts):
            pos = held.get(sale["adresse"])
            if pos and pos["mint"] == sale["mint"]:
                fresh = self.core.db.one("SELECT * FROM trading_positionen WHERE id = ?", (pos["id"],))
                if fresh and fresh["status"] == "offen":
                    await self.verkaufen(fresh, 1.0, f"Wal {wale.kurz(sale['adresse'])} verkauft", max(ts, sale["ts"] + 0.35))

    async def _notfall(self, since: float, ts: float) -> None:
        held = {r["mint"]: r for r in self.core.db.q("SELECT * FROM trading_positionen WHERE lauf = ? AND status = 'offen'",
                                                      (self.lauf,))}
        if not held:
            return
        for warn in await self.markt.warn_verkaeufe(set(held), since, ts):
            pos = self.core.db.one("SELECT * FROM trading_positionen WHERE id = ?", (held[warn["mint"]]["id"],))
            if not pos or pos["status"] != "offen":
                continue
            linked = set((json.loads(pos["kette"] or "{}")).get("adressen") or [])
            if warn["rolle"] == "dev" or warn["adresse"] == pos["ersteller"] or warn["adresse"] in linked or \
                    warn["rolle"] == "cluster":
                self.zaehler["notfall"] += 1
                who = "Entwickler" if warn["rolle"] == "dev" else "verbundene Wallet"
                await self.verkaufen(pos, 1.0, f"Notfall – {who} verkauft", max(ts, warn["ts"] + 0.35))

    def _retry(self, token: dict, report: dict, ts: float, watched: dict | None) -> bool:
        """Nur an „noch zu jung/zu klein“ gescheitert? Dann auf die Beobachtungsliste statt endgültig ablehnen."""
        failed = {c["name"] for c in report["checks"] if c["hart"] and not c["ok"]}
        if not failed or not failed <= self.RETRY:
            return False
        if "Alter" in failed and (token.get("alter_s") or 0) >= self.cfg["filter"]["min_alter_s"]:
            return False  # zu alt – das wird nicht besser
        first = watched["first"] if watched else ts
        if ts - first >= self.WATCH_SECONDS:
            return False
        self.watch[token["mint"]] = {"token": token, "first": first, "last": ts}
        return True

    async def _pruefen(self, token: dict, ts: float, watched: dict | None = None) -> None:
        self._match_signal(token, ts)
        if self.cfg["signale"]["nur_mit_signal"] and not token.get("signal") and not token.get("boerse"):
            return  # ohne Signal gar nicht erst ansehen (und nicht protokollieren – sonst flutet es die Liste)
        if token.get("boerse"):
            report = {"sicherheit": 90, "ampel": "gruen", "kaufbar": True, "gruende": [],
                      "pluspunkte": ["An der Börse gelistet"], "checks": [], "hart_verletzt": 0}
        else:
            if isinstance(self.markt, markets.LiveMarkt):
                quick = scam.pruefen({**token, "mint_authority": False, "freeze_authority": False, "verkaufbar": True,
                                      "lp_gesperrt_pct": 100, "top10_pct": 0, "dev_pct": 0, "holder": 10 ** 6},
                                     self.cfg["filter"])
                if not quick["kaufbar"]:  # schon an Liquidität/Alter gescheitert: keine weiteren Abfragen
                    self._kandidat(ts, token, scam.pruefen(token, self.cfg["filter"]), "abgelehnt", "Vorfilter")
                    return
                token = await self.markt.sicherheit(token)
                if self.cfg["filter"]["verkauf_test"]:
                    token["verkaufbar"] = await self.markt.verkaufstest(token)
            report = scam.pruefen(token, self.cfg["filter"])
        if not report["kaufbar"] and self._retry(token, report, ts, watched):
            return
        self.watch.pop(token["mint"], None)
        if not report["kaufbar"]:
            self._kandidat(ts, token, report, "abgelehnt", scam.kurz(report))
            return
        await self._kaufen(token, report, ts, "", "Alle Regeln bestanden")

    async def _kaufen(self, token: dict, report: dict, ts: float, modus: str, grund: str, wal: str = "") -> None:
        try:
            state = risiko.pruefe_kauf(self.core, self.cfg, self.lauf, self.start_usd, ts, self.cfg["einsatz_usd"],
                                       report, self.exe.echt)
        except risiko.TradeBlocked as exc:
            self._kandidat(ts, token, report, "gesperrt", str(exc))
            return
        if modus in ("snipe", "copy") and self.mit_ki and not self.cfg.get("ki_beim_sniper"):
            decision = ki.regeln(token, report, self.cfg)  # Tempo zählt: die KI würde 1–2 s kosten
        else:
            decision = await self.entscheider(token, report, state)
        if decision["entscheidung"] != "kaufen":
            self._kandidat(ts, token, report, "ausgelassen", decision["begruendung"])
            return
        if decision.get("quelle") == "ki":
            ts += self.tempo["ki_s"] if self.markt.kind == "uebung" else 0.0
        stake = min(decision.get("einsatz_usd") or self.cfg["einsatz_usd"], self.cfg["einsatz_usd"])
        try:  # nach der KI noch einmal: Lage kann sich geändert haben, Einsatz der KI ist gekappt
            risiko.pruefe_kauf(self.core, self.cfg, self.lauf, self.start_usd, ts, stake, report, self.exe.echt)
            fill = await self.exe.kaufen(token, stake, ts)
        except (risiko.TradeBlocked, TradeError) as exc:
            self._kandidat(ts, token, report, "fehler", str(exc))
            self.ereignis(ts, "fehler", f"Kauf {token.get('symbol')} gescheitert: {exc}")
            return
        except Exception as exc:  # noqa: BLE001 – z. B. Geldsperre (SpendBlocked)
            self._kandidat(ts, token, report, "fehler", str(exc))
            self.ereignis(ts, "sperre", f"Kauf {token.get('symbol')} abgelehnt: {exc}")
            self.notify(f"Trading: Kauf {token.get('symbol')} abgelehnt – {exc}", True)
            return
        opened = fill.get("ts", ts)
        sig = token.get("signal") or {}
        scan = token.get("kette") or {}
        linked = [a for c in scan.get("cluster") or [] for a in c.get("adressen") or []]
        pos_id = _id()
        why = f"{STRAT_NAME.get(modus, modus)}: {grund}" if modus else decision["begruendung"]
        self.core.db.x(
            "INSERT INTO trading_positionen(id, lauf, modus, quelle, mint, symbol, name, geoeffnet, einsatz_usd, menge, rest, "
            "einstieg, hoechst, letzter, gebuehren_usd, sicherheit, signal, ki, tx_kauf, wallet_id, strategie, wal, "
            "ersteller, kette) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (pos_id, self.lauf, "echt" if self.exe.echt else "papier", token.get("quelle", ""), token["mint"],
             token.get("symbol", ""), token.get("name", ""), opened, stake, fill["menge"], fill["menge"], fill["preis"],
             fill["preis"], fill["preis"], fill["gebuehr_usd"], report["sicherheit"],
             f"@{sig.get('konto')}: {sig.get('stichwort', '')}" if sig else "",
             f"{decision.get('quelle')}: {why}"[:300], fill.get("tx", ""), self.cfg.get("wallet_id", ""), modus, wal,
             token.get("ersteller", ""),
             json.dumps({"cluster_pct": scan.get("cluster_pct"), "wash": scan.get("wash"), "adressen": linked[:40],
                         "phase": token.get("phase", "")}) if scan or token.get("phase") else ""))
        self._kandidat(ts, token, report, "gekauft", why)
        text = (f"Kauf {token.get('symbol')} für {stake:.2f} $ zu {fill['preis']:.8g} $ ({STRAT_NAME.get(modus, 'Regeln')}, "
                f"Sicherheit {report['sicherheit']}{', Signal @' + sig.get('konto', '') if sig else ''})")
        self.ereignis(opened, "kauf", text)
        self.notify(("Trading (echt): " if self.exe.echt else "Trading (Papier): ") + text, self.exe.echt)

    async def _ueberwachen(self, ts: float) -> None:
        cfg = self.cfg
        for pos in self.core.db.q("SELECT * FROM trading_positionen WHERE lauf = ? AND status IN ('offen', 'festgesteckt')",
                                  (self.lauf,)):
            price = await self.markt.preis(pos["mint"], ts)
            if price is None:
                continue
            peak = max(pos["hoechst"], price)
            self.core.db.x("UPDATE trading_positionen SET letzter = ?, hoechst = ? WHERE id = ?", (price, peak, pos["id"]))
            pos = {**pos, "letzter": price, "hoechst": peak}
            change = price / pos["einstieg"] - 1
            reason, share = "", 0.0
            meta = json.loads(pos.get("kette") or "{}") if pos.get("kette") else {}
            if not self.markt.liquide(pos["mint"], ts):
                reason, share = "Rug Pull – Liquidität abgezogen", 1.0
            elif change <= -cfg["stop_loss_pct"] / 100:
                reason, share = f"Stop-Loss ({change * 100:+.0f} %)", 1.0
            elif not pos["tp_erreicht"] and change >= cfg["take_profit_pct"] / 100:
                reason, share = f"Take-Profit ({change * 100:+.0f} %)", cfg["tp_anteil_pct"] / 100
            elif peak / pos["einstieg"] - 1 >= cfg["trailing_ab_pct"] / 100 and price <= peak * (1 - cfg["trailing_pct"] / 100):
                reason, share = f"Nachlauf-Stopp ({(price / peak - 1) * 100:.0f} % vom Hoch)", 1.0
            elif cfg["zeit_stopp_s"] and not pos["tp_erreicht"] and ts - pos["geoeffnet"] >= cfg["zeit_stopp_s"] and \
                    change < cfg["zeit_stopp_min_pct"] / 100:
                reason, share = f"Zeit-Stopp ({change * 100:+.0f} % nach {cfg['zeit_stopp_s']} s)", 1.0
            elif ts - pos["geoeffnet"] >= cfg["max_haltezeit_min"] * 60:
                reason, share = f"Haltezeit {cfg['max_haltezeit_min']} min", 1.0
            if not reason and meta.get("phase") == "kurve" and not pos["tp_erreicht"] and cfg["migration_verkauf_pct"] > 0:
                phase = await self._phase(pos["mint"], ts)
                if phase == "pumpswap":
                    reason, share = "Graduierung – Wechsel zu PumpSwap", cfg["migration_verkauf_pct"] / 100
            if pos["status"] == "festgesteckt" and ts - pos["geoeffnet"] >= 24 * 3600:
                self.abschreiben(pos, ts, "Nicht verkaufbar – nach 24 h abgeschrieben")
                continue
            if reason and (pos["status"] == "offen" or ts - pos["geschlossen"] >= 300):
                await self.verkaufen(pos, share, reason, ts)

    async def _phase(self, mint: str, ts: float) -> str:
        data = await self.markt.daten(mint, ts) if hasattr(self.markt, "daten") else None
        return (data or {}).get("phase", "")

    async def verkaufen(self, pos: dict, share: float, reason: str, ts: float) -> dict | None:
        qty = pos["rest"] if share >= 0.999 else pos["rest"] * share
        try:
            fill = await self.exe.verkaufen(pos, qty, ts)
        except Exception as exc:  # noqa: BLE001 – Honeypot, Netz, Notaus …
            if pos["status"] != "festgesteckt":
                self.ereignis(ts, "fehler", f"Verkauf {pos['symbol']} nicht möglich: {exc}")
                self.notify(f"Trading: {pos['symbol']} lässt sich nicht verkaufen – {exc}", True)
            # geschlossen dient hier als Zeitpunkt des letzten Versuchs (alle 5 Minuten neu versuchen)
            self.core.db.x("UPDATE trading_positionen SET status = 'festgesteckt', grund = ?, geschlossen = ? WHERE id = ?",
                           (f"Verkauf nicht möglich: {str(exc)[:150]}", ts, pos["id"]))
            return None
        rest = max(pos["rest"] - qty, 0.0)
        erloes = pos["erloes_usd"] + fill["erloes_usd"]
        fees = pos["gebuehren_usd"] + fill["gebuehr_usd"]
        done = rest <= pos["menge"] * 1e-6 or share >= 0.999
        pnl = erloes - pos["einsatz_usd"] if done else 0.0
        closed_ts = fill.get("ts", ts)
        self.core.db.x("UPDATE trading_positionen SET rest = ?, erloes_usd = ?, gebuehren_usd = ?, pnl_usd = ?, status = ?, "
                       "grund = ?, geschlossen = ?, tp_erreicht = ?, tx_verkauf = ? WHERE id = ?",
                       (0.0 if done else rest, erloes, fees, pnl, "geschlossen" if done else "offen", reason,
                        closed_ts if done else 0,
                        1 if (pos["tp_erreicht"] or "Take-Profit" in reason or "Graduierung" in reason) else 0,
                        fill.get("tx", ""), pos["id"]))
        text = (f"Verkauf {pos['symbol']} ({'alles' if done else f'{share * 100:.0f} %'}) – {reason}, erlöst "
                f"{fill['erloes_usd']:.2f} $" + (f", Ergebnis {pnl:+.2f} $" if done else ""))
        self.ereignis(ts, "verkauf", text)
        self.notify(("Trading (echt): " if self.exe.echt else "Trading (Papier): ") + text, self.exe.echt)
        if done:
            state = risiko.konto(self.core, self.lauf, self.start_usd, ts)
            if state["heute_usd"] <= -self.cfg["tagesverlust_usd"]:
                self.ereignis(ts, "grenze", f"Tagesverlust erreicht ({state['heute_usd']:.2f} $) – bis Mitternacht keine Käufe.")
                self.notify(f"Trading: Tagesverlust erreicht ({state['heute_usd']:.2f} $). Bis Mitternacht kauft Ægis nichts.", True)
            elif self.cfg["verlust_serie"] and state["serie"] == self.cfg["verlust_serie"]:
                self.ereignis(ts, "grenze", f"{state['serie']} Verluste in Folge – {self.cfg['pause_min']} min Pause.")
            await self._nach_verkauf({**pos, "pnl_usd": pnl}, closed_ts)
        return fill

    async def _nach_verkauf(self, pos: dict, ts: float) -> None:
        """Wal-Radar: erst nach dem Verkauf die frühen Käufer ansehen (spart Rechenleistung)."""
        if pos.get("wal"):
            pct = pos["pnl_usd"] / pos["einsatz_usd"] * 100 if pos["einsatz_usd"] else 0.0
            status = wale.kopie_ergebnis(self.core, self.lauf, pos["wal"], pct, self.cfg)
            if status and status != "folgen" and pos["wal"] in self.folge and status != "folgen_hand":
                self.folge.discard(pos["wal"])
                self.ereignis(ts, "wal", f"Wal {wale.kurz(pos['wal'])} entfolgt – unsere Kopien verlieren im Schnitt.")
        if not self.cfg["strategie"].get("wale_inspizieren") or not hasattr(self.markt, "kaeufer_verlauf"):
            return
        meta = json.loads(pos.get("kette") or "{}") if pos.get("kette") else {}
        try:
            found = await wale.inspizieren(self.core, self.lauf, self.markt, pos, self.cfg, ts,
                                           self.tempo["kauf_s"], set(meta.get("adressen") or []))
        except Exception:  # noqa: BLE001 – die Inspektion darf den Handel nie aufhalten
            log.exception("Wal-Inspektion")
            return
        for item in found:
            if item["status"] == "folgen" and item["adresse"] not in self.folge:
                self.folge.add(item["adresse"])
                self.ereignis(ts, "wal", f"Neuer Wal auf der Folgeliste: {wale.info(item)} – gefunden bei {pos.get('symbol')}.")
            elif item["status"] in ("beobachten", "gesperrt") and item["adresse"] in self.folge:
                self.folge.discard(item["adresse"])
        if hasattr(self.markt, "folge"):
            self.markt.folge = set(self.folge)

    def abschreiben(self, pos: dict, ts: float, reason: str) -> None:
        pnl = pos["erloes_usd"] - pos["einsatz_usd"]
        self.core.db.x("UPDATE trading_positionen SET status = 'geschlossen', rest = 0, pnl_usd = ?, grund = ?, "
                       "geschlossen = ? WHERE id = ?", (pnl, reason, ts, pos["id"]))
        self.ereignis(ts, "verkauf", f"{pos['symbol']} abgeschrieben – {reason}, Ergebnis {pnl:+.2f} $")

    def snapshot(self, ts: float) -> None:
        self.last_snapshot = ts
        state = risiko.konto(self.core, self.lauf, self.start_usd, ts)
        self.core.db.x("INSERT INTO trading_verlauf(id, lauf, ts, wert_usd, frei_usd, offen_usd) VALUES(?,?,?,?,?,?)",
                       (_id(), self.lauf, ts, state["wert_usd"], state["frei_usd"], state["offen_wert_usd"]))


# --- Probelauf -------------------------------------------------------------------------------------------------------
async def probelauf(core: Core, cfg: dict, stunden: float = 24, seed: int = 7, mit_ki: bool = False,
                    name: str = "", markt=None, behalten: bool = True) -> dict:
    """Spielt ``stunden`` Übungsmarkt in Sekunden durch – mit den aktuellen Grenzen (Papiergeld)."""
    lauf = f"probe-{secrets.token_hex(4)}"
    start_ts = 1_767_225_600 + seed * 86400  # fester Zeitraum je Startwert → vergleichbar
    m = markt or sim.PumpSim(seed=seed)
    start_usd = cfg["papier_start_usd"]
    core.db.x("INSERT INTO trading_laeufe(id, art, name, ts, start_usd, config) VALUES(?,?,?,?,?,?)",
              (lauf, "probe", name or f"Probelauf {stunden:g} h · Startwert {seed}", time.time(), start_usd,
               json.dumps(cfg, ensure_ascii=False)))
    decide = None if mit_ki else (lambda token, report, lage: _regeln_async(token, report, cfg))
    sniper = Sniper(core, cfg, m, lauf, Papier(m, cfg, seed), start_usd, entscheider=decide)
    sniper.snapshot_every = 300
    ts = start_ts
    end = start_ts + stunden * 3600
    tick = Sniper.MOMENTUM_RECHECK
    while ts <= end:
        await sniper.schritt(ts)
        busy = bool(sniper.watch) or bool(core.db.val("SELECT 1 FROM trading_positionen WHERE lauf = ? AND status = 'offen' "
                                                      "LIMIT 1", (lauf,)))
        nxt = m.naechstes(ts)
        ts = max(ts + 0.05, min(nxt, ts + (tick if busy else 30.0)))
    for pos in core.db.q("SELECT * FROM trading_positionen WHERE lauf = ? AND status IN ('offen', 'festgesteckt')", (lauf,)):
        if pos["status"] == "offen":
            await sniper.verkaufen(pos, 1.0, "Ende des Probelaufs", end)
            pos = core.db.one("SELECT * FROM trading_positionen WHERE id = ?", (pos["id"],))
        if pos["status"] == "festgesteckt":
            sniper.abschreiben(pos, end, "Honeypot – nicht verkaufbar")
    sniper.snapshot(end)
    result = statistik(core, lauf, start_usd)
    result["arten"] = _arten(core, lauf, m, start_ts, end)
    result["zaehler"] = sniper.zaehler
    result["tempo"] = sniper.tempo
    result["wale"] = core.db.val("SELECT count(*) FROM trading_wallets WHERE lauf = ? AND status LIKE 'folgen%'", (lauf,)) or 0
    result["abfragen"] = m.abfragen
    if not behalten:  # Parameter-Suche: nur das Ergebnis zählt
        loeschen(core, lauf)
        return {"lauf": lauf, **result}
    core.db.x("UPDATE trading_laeufe SET ergebnis = ? WHERE id = ?", (json.dumps(result, ensure_ascii=False), lauf))
    old = core.db.q("SELECT id FROM trading_laeufe WHERE art = 'probe' ORDER BY ts DESC LIMIT -1 OFFSET 12")
    for row in old:
        loeschen(core, row["id"])
    return {"lauf": lauf, **result}


async def _regeln_async(token: dict, report: dict, cfg: dict) -> dict:
    return ki.regeln(token, report, cfg)


def _arten(core: Core, lauf: str, m, start: float = 0, end: float = 9e18) -> dict:
    """Was im Übungsmarkt wirklich hinter den Coins steckte (tot, Rug, graduiert …) und was davon gekauft wurde –
    zeigt, wie gut Schwung-Erkennung und Ketten-Scan treffen."""
    out: dict[str, dict[str, int]] = {}
    for coin in getattr(m, "coins", {}).values():
        if start <= coin.start <= end:
            out.setdefault(coin.art, {"gesehen": 0, "gekauft": 0})["gesehen"] += 1
    for row in core.db.q("SELECT mint FROM trading_positionen WHERE lauf = ?", (lauf,)):
        art = m.art(row["mint"]) or "?"
        out.setdefault(art, {"gesehen": 0, "gekauft": 0})["gekauft"] += 1
    return out


def loeschen(core: Core, lauf: str) -> None:
    for table in ("trading_positionen", "trading_kandidaten", "trading_ereignisse", "trading_verlauf", "trading_signale",
                  "trading_wallets"):
        core.db.x(f"DELETE FROM {table} WHERE lauf = ?", (lauf,))
    core.db.x("DELETE FROM trading_laeufe WHERE id = ?", (lauf,))


def statistik(core: Core, lauf: str, start_usd: float) -> dict:
    rows = core.db.q("SELECT pnl_usd, einsatz_usd, grund, geoeffnet, geschlossen, strategie, gebuehren_usd "
                     "FROM trading_positionen WHERE lauf = ? AND status = 'geschlossen' ORDER BY geschlossen", (lauf,))
    wins = [r for r in rows if r["pnl_usd"] > 0]
    losses = [r for r in rows if r["pnl_usd"] <= 0]
    pnl = sum(r["pnl_usd"] for r in rows)
    ts = rows[-1]["geschlossen"] if rows else time.time()
    state = risiko.konto(core, lauf, start_usd, ts)
    curve = [r["wert_usd"] for r in core.db.q("SELECT wert_usd FROM trading_verlauf WHERE lauf = ? ORDER BY ts", (lauf,))]
    peak, drawdown = start_usd, 0.0
    for value in curve:
        peak = max(peak, value)
        drawdown = max(drawdown, (peak - value) / peak if peak else 0)
    reasons: dict[str, int] = {}
    for r in rows:
        key = (r["grund"] or "?").split(" (")[0].split(" –")[0]
        reasons[key] = reasons.get(key, 0) + 1
    seen = core.db.val("SELECT count(*) FROM trading_kandidaten WHERE lauf = ?", (lauf,)) or 0
    per: dict[str, dict] = {}
    for r in rows:
        bucket = per.setdefault(r["strategie"] or "", {"trades": 0, "gewinner": 0, "ergebnis_usd": 0.0})
        bucket["trades"] += 1
        bucket["gewinner"] += r["pnl_usd"] > 0
        bucket["ergebnis_usd"] = round(bucket["ergebnis_usd"] + r["pnl_usd"], 2)
    hold = sorted(r["geschlossen"] - r["geoeffnet"] for r in rows)
    return {"trades": len(rows), "gewinner": len(wins), "verlierer": len(losses),
            "trefferquote": round(len(wins) / len(rows) * 100, 1) if rows else 0.0,
            "ergebnis_usd": round(pnl, 2), "rendite_pct": round(pnl / start_usd * 100, 2) if start_usd else 0.0,
            "bester_usd": round(max((r["pnl_usd"] for r in rows), default=0), 2),
            "schlechtester_usd": round(min((r["pnl_usd"] for r in rows), default=0), 2),
            "schnitt_gewinn_usd": round(sum(r["pnl_usd"] for r in wins) / len(wins), 2) if wins else 0.0,
            "schnitt_verlust_usd": round(sum(r["pnl_usd"] for r in losses) / len(losses), 2) if losses else 0.0,
            "max_drawdown_pct": round(drawdown * 100, 1), "wert_usd": round(state["wert_usd"], 2),
            "kandidaten": seen, "gruende": reasons, "offen": state["offen"], "strategien": per,
            "gebuehren_usd": round(sum(r["gebuehren_usd"] for r in rows), 2),
            "haltezeit_median_s": round(hold[len(hold) // 2]) if hold else 0,
            "schnitt_pct": round(sum(r["pnl_usd"] / r["einsatz_usd"] for r in rows if r["einsatz_usd"]) / len(rows) * 100, 2)
            if rows else 0.0}


# --- Dauerbetrieb ----------------------------------------------------------------------------------------------------
class TradingService:
    def __init__(self, core: Core):
        self.core = core
        self.sniper: Sniper | None = None
        self.key: tuple = ()
        self.fehler = ""
        self.letzter_schritt = 0.0

    def _admins(self) -> list[dict]:
        return self.core.db.q("SELECT id FROM users WHERE role = 'admin' AND active = 1")

    def _notify(self, cfg: dict):
        def send(text: str, wichtig: bool = False) -> None:
            mode = cfg.get("mitteilungen", "wichtig")
            if mode == "aus" or (mode == "wichtig" and not wichtig):
                return
            for admin in self._admins():
                try:
                    self.core.notify(admin["id"], text, "#/trading", title="Ægis – Trading")
                except Exception:  # noqa: BLE001
                    pass
        return send

    def _strom(self):
        """PumpPortal-Strom für den echten Markt (abschaltbar über ``trading_strom``)."""
        if self.core.get("trading_strom") == "aus":
            return None
        from .strom import strom

        live = strom()
        try:
            live.start()
        except RuntimeError:  # kein laufender Event-Loop (z. B. in Tests ohne Dienst)
            pass
        return live

    def build(self, cfg: dict) -> Sniper:
        lauf = lauf_id(cfg)
        wallet = self.core.db.one("SELECT * FROM wallets WHERE id = ?", (cfg.get("wallet_id") or "",)) if cfg.get("wallet_id") else None
        if cfg["handel"] == "echt":
            if not einstellungen.echt_frei(self.core):
                raise TradeError("Echter Handel ist nicht freigeschaltet.")
            if not wallet:
                raise TradeError("Für echten Handel fehlt die Wallet bzw. das Börsenkonto.")
            if wallet["kind"] == "boerse":
                m = markets.BoersenMarkt(self.core, wallet, cfg["boerse_paare"], cfg["boerse_schwung_pct"])
                exe = EchtBoerse(self.core, wallet, cfg)
            else:
                m = markets.LiveMarkt(self.core, self._strom(), wallet)
                exe = EchtSolana(self.core, wallet, m, cfg)
            start = cfg["budget_usd"]
        else:
            m = sim.PumpSim(seed=20261210) if cfg["quelle"] == "uebung" else \
                markets.LiveMarkt(self.core, self._strom(), wallet if wallet and wallet["kind"] == "solana" else None)
            exe = Papier(m, cfg)
            start = cfg["papier_start_usd"]
        if not self.core.db.one("SELECT 1 FROM trading_laeufe WHERE id = ?", (lauf,)):
            self.core.db.x("INSERT INTO trading_laeufe(id, art, name, ts, start_usd, config) VALUES(?,?,?,?,?,?)",
                           (lauf, "dauer", lauf_name(lauf), time.time(), start, "{}"))
        else:
            start = self.core.db.val("SELECT start_usd FROM trading_laeufe WHERE id = ?", (lauf,)) or start
        return Sniper(self.core, cfg, m, lauf, exe, start, notify=self._notify(cfg))

    async def schritt(self) -> None:
        cfg = einstellungen.load(self.core)
        if not cfg["aktiv"]:
            self.sniper = None
            return
        key = (json.dumps(cfg, sort_keys=True), einstellungen.echt_frei(self.core))
        if self.sniper is None or key != self.key:
            try:
                self.sniper = self.build(cfg)
                self.key = key
                self.fehler = ""
            except TradeError as exc:
                self.fehler = str(exc)
                self.sniper = None
                return
        await self.sniper.schritt(time.time())
        self.letzter_schritt = time.time()

    async def loop(self) -> None:
        while True:
            try:
                if not self.core.sync.is_client():  # gehandelt wird nur auf dem Server
                    await self.schritt()
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # noqa: BLE001 – ein Fehler darf den Dienst nicht beenden
                log.exception("Trading-Schritt")
                self.fehler = str(exc)[:300]
            await asyncio.sleep(TICK)

    async def verkaufen(self, position_id: str, reason: str = "Von Hand verkauft") -> dict | None:
        pos = self.core.db.one("SELECT * FROM trading_positionen WHERE id = ?", (position_id,))
        if not pos or pos["status"] == "geschlossen":
            return None
        cfg = einstellungen.load(self.core)
        sniper = self.sniper if self.sniper and self.sniper.lauf == pos["lauf"] else None
        if sniper is None:
            if pos["lauf"] != lauf_id(cfg):
                raise TradeError("Diese Position gehört zu einem anderen Modus – erst dorthin wechseln.")
            sniper = self.build(cfg)
        return await sniper.verkaufen(pos, 1.0, reason, time.time())


def service(core: Core) -> TradingService:
    existing = getattr(core, "_trading", None)
    if existing is None:
        existing = TradingService(core)
        core._trading = existing
    return existing


def overview_payload(core: Core, lauf: str, cfg: dict) -> dict[str, Any]:
    """Alles, was die Seite für die Graphen braucht – in einem Abruf."""
    run = core.db.one("SELECT * FROM trading_laeufe WHERE id = ?", (lauf,))
    start = run["start_usd"] if run else (cfg["budget_usd"] if lauf == "echt" else cfg["papier_start_usd"])
    now = time.time()
    last_ts = core.db.val("SELECT max(ts) FROM trading_verlauf WHERE lauf = ?", (lauf,)) or now
    ref = last_ts if lauf.startswith("probe") else now
    state = risiko.konto(core, lauf, start, ref)
    curve = core.db.q("SELECT ts, wert_usd, frei_usd, offen_usd FROM trading_verlauf WHERE lauf = ? ORDER BY ts", (lauf,))
    if len(curve) > 400:
        step = len(curve) / 400
        curve = [curve[int(i * step)] for i in range(400)] + [curve[-1]]
    positions = core.db.q("SELECT * FROM trading_positionen WHERE lauf = ? ORDER BY geoeffnet DESC LIMIT 200", (lauf,))
    candidates = core.db.q("SELECT id, ts, mint, symbol, name, sicherheit, ampel, kaufbar, gruende, entscheidung, "
                           "begruendung, signal FROM trading_kandidaten WHERE lauf = ? ORDER BY ts DESC LIMIT 60", (lauf,))
    for c in candidates:
        c["gruende"] = json.loads(c["gruende"] or "[]")
    scores = core.db.q("SELECT sicherheit, entscheidung FROM trading_kandidaten WHERE lauf = ? ORDER BY ts DESC LIMIT 2000",
                       (lauf,))
    buckets = [{"von": b * 10, "gekauft": 0, "abgelehnt": 0, "ausgelassen": 0} for b in range(10)]
    decisions: dict[str, int] = {}
    for s in scores:
        idx = min(9, max(0, int(s["sicherheit"]) // 10))
        key = "gekauft" if s["entscheidung"] == "gekauft" else ("abgelehnt" if s["entscheidung"] == "abgelehnt" else "ausgelassen")
        buckets[idx][key] += 1
        decisions[s["entscheidung"]] = decisions.get(s["entscheidung"], 0) + 1
    rejected: dict[str, int] = {}
    for row in core.db.q("SELECT gruende FROM trading_kandidaten WHERE lauf = ? AND entscheidung = 'abgelehnt' "
                         "ORDER BY ts DESC LIMIT 3000", (lauf,)):
        for reason in json.loads(row["gruende"] or "[]")[:3]:
            key = str(reason).split(":")[0].split(" (")[0].strip()[:60]
            rejected[key] = rejected.get(key, 0) + 1
    closed = [p for p in positions if p["status"] == "geschlossen"]
    days: dict[str, float] = {}
    import datetime as dt

    for p in closed:
        day = dt.datetime.fromtimestamp(p["geschlossen"]).strftime("%Y-%m-%d")
        days[day] = round(days.get(day, 0) + p["pnl_usd"], 2)
    events = core.db.q("SELECT ts, art, text FROM trading_ereignisse WHERE lauf = ? ORDER BY ts DESC LIMIT 60", (lauf,))
    signals = core.db.q("SELECT ts, konto, text, stichwort FROM trading_signale WHERE lauf = ? ORDER BY ts DESC LIMIT 30",
                        (lauf,))
    return {"lauf": lauf, "lauf_name": run["name"] if run else lauf_name(lauf), "start_usd": start, "konto": state,
            "statistik": statistik(core, lauf, start), "verlauf": curve, "positionen": positions,
            "kandidaten": candidates, "sicherheit_verteilung": buckets, "entscheidungen": decisions,
            "tage": [{"tag": k, "pnl_usd": v} for k, v in sorted(days.items())][-30:], "ereignisse": events,
            "signale": signals, "ergebnis": json.loads(run["ergebnis"] or "{}") if run else {},
            "ablehnungen": sorted(({"grund": k, "anzahl": v} for k, v in rejected.items()),
                                  key=lambda r: r["anzahl"], reverse=True)[:8]}
