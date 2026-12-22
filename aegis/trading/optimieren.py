"""Parameter-Suche für den Sniper (0.78.0): viele Probeläufe, getrennt in Training und Test.

Wie man das ehrlich macht: Zufällige Kombinationen der Einstiegs- und Ausstiegsregeln werden auf **Trainings-Märkten**
(Startwerte A) durchgespielt; die besten werden auf **frischen Test-Märkten** (Startwerte B, nie gesehen) geprüft.
Übernommen wird nur, was auch dort trägt – sonst passt man die Regeln bloß an den Zufall eines Marktes an
(Überanpassung). Die Grenzen (Budget, Einsatz, Tagesverlust, Positionen) fasst die Suche nie an: Die setzt der Nutzer.
Die Schutzfilter (Cluster, Verbundenheit, Wash, Schlupf, Stop-Loss) darf sie nur verschärfen, nie über den
Standard hinaus lockern.

Bewertung je Kombination: Median-Ergebnis über die Märkte, abzüglich eines Abschlags für große Rückgänge und
Streuung, mindestens ein paar Trades (sonst ist „nichts tun“ der Sieger).
"""
from __future__ import annotations

import asyncio
import json
import random
import statistics
import time
from copy import deepcopy
from typing import Any, Callable

from ..core import Core
from . import einstellungen, engine, sim

RAUM: dict[str, list] = {
    "strategie.min_kurve_pct": [8, 12, 15, 20, 25, 30, 40],
    "strategie.max_kurve_pct": [40, 50, 60, 70, 80, 90],
    "strategie.min_tempo_30s": [3, 5, 8, 12, 16, 20],
    "strategie.min_kaeufer_1m": [5, 10, 20, 30, 45, 60],
    "strategie.max_verkauf_pct": [30, 40, 50, 60],
    "strategie.max_alter_s": [120, 300, 600, 900],
    "strategie.snipe": [False, True],
    "strategie.copy": [False, True],
    "strategie.copy_min_t": [1.0, 1.3, 1.645, 2.0],
    "strategie.copy_max_anstieg_pct": [5, 10, 15, 30],
    "stop_loss_pct": [8, 10, 12, 15, 20],
    "take_profit_pct": [25, 40, 60, 80, 100, 150],
    "tp_anteil_pct": [50, 70, 100],
    "trailing_pct": [8, 12, 15, 20, 25],
    "trailing_ab_pct": [10, 15, 20, 30, 50],
    "zeit_stopp_s": [0, 30, 60, 120, 300],
    "zeit_stopp_min_pct": [0, 5, 10, 20],
    "migration_verkauf_pct": [0, 50, 100],
    "prioritaet_sol": [0.0003, 0.0008, 0.002],
    "slippage_pct": [3, 5, 8],
    "filter.max_cluster_pct": [8, 12, 15],
    "filter.max_verbunden_pct": [15, 20, 25],
    "filter.max_wash": [0, 1],
    "filter.max_bundle_wallets": [0, 2, 4, 8],
    "signale.nur_mit_signal": [False, True],
}
# Höchstwerte, die Schutz bedeuten (Verbünde, Wash, Schlupf, Verlust je Trade, Bundles): die Suche wählt höchstens
# den aktuellen Wert.
SCHUTZ = ("filter.max_cluster_pct", "filter.max_verbunden_pct", "filter.max_wash", "filter.max_bundle_wallets",
          "slippage_pct", "stop_loss_pct")
TRAIN = [101, 102, 103]
TEST = [201, 202, 203, 204]

_markets: dict[int, sim.PumpSim] = {}


def markt(seed: int) -> sim.PumpSim:
    """Märkte je Startwert zwischenspeichern – das Erzeugen kostet mehr als das Durchspielen."""
    m = _markets.get(seed)
    if m is None:
        if len(_markets) > 8:
            _markets.pop(next(iter(_markets)))
        m = sim.PumpSim(seed=seed)
        _markets[seed] = m
    m.folge = set()
    m.abfragen = 0
    return m


def setzen(cfg: dict, key: str, value: Any) -> None:
    head, _, tail = key.partition(".")
    if tail:
        cfg[head][tail] = value
    else:
        cfg[head] = value


def wert(cfg: dict, key: str) -> Any:
    head, _, tail = key.partition(".")
    return cfg[head][tail] if tail else cfg[head]


def zufall(rng: random.Random, base: dict) -> dict:
    cfg = deepcopy(base)
    for key, values in RAUM.items():
        value = rng.choice(values)
        if key in SCHUTZ:  # Schutzfilter nur verschärfen: nie lockerer als die aktuellen Einstellungen
            value = min(value, wert(base, key))
        setzen(cfg, key, value)
    st = cfg["strategie"]
    if st["min_kurve_pct"] >= st["max_kurve_pct"]:
        st["max_kurve_pct"] = min(95, st["min_kurve_pct"] + 20)
    cfg["strategie"]["momentum"] = True
    return cfg


def bewertung(results: list[dict], start_usd: float) -> float:
    pnl = [r["ergebnis_usd"] for r in results]
    trades = sum(r["trades"] for r in results)
    if trades < 3 * len(results):
        return -1e6 + trades
    dd = statistics.mean(r["max_drawdown_pct"] for r in results)
    spread = statistics.pstdev(pnl) if len(pnl) > 1 else 0.0
    return statistics.median(pnl) - 0.15 * dd * start_usd / 100 - 0.25 * spread


async def lauf(core: Core, cfg: dict, seed: int, stunden: float) -> dict:
    result = await engine.probelauf(core, cfg, stunden, seed, markt=markt(seed), behalten=False)
    return result


async def suchen(core: Core, base: dict, versuche: int = 40, stunden: float = 12, train: list[int] | None = None,
                 test: list[int] | None = None, test_stunden: float = 24, top: int = 5, seed: int = 1,
                 fortschritt: Callable[[dict], None] | None = None) -> dict:
    """Zufallssuche auf Trainings-Märkten, Prüfung der Besten auf Test-Märkten. Gibt die beste Kombination, ihre
    Ergebnisse und den Vergleich mit den aktuellen Einstellungen zurück."""
    train, test = train or TRAIN, test or TEST
    rng = random.Random(seed)
    base = einstellungen.clean(base, base)
    start_usd = base["papier_start_usd"]
    started = time.time()
    tried: list[tuple[float, dict, list[dict]]] = []
    candidates = [deepcopy(base)] + [zufall(rng, base) for _ in range(versuche)]
    for i, cfg in enumerate(candidates):
        try:
            cfg = einstellungen.clean(cfg, cfg)
        except einstellungen.SettingsError:
            continue
        results = [await lauf(core, cfg, s, stunden) for s in train]
        score = bewertung(results, start_usd)
        tried.append((score, cfg, results))
        if fortschritt:
            fortschritt({"phase": "training", "fertig": i + 1, "gesamt": len(candidates) + top + 1,
                         "bester": round(max(t[0] for t in tried), 2), "sekunden": round(time.time() - started)})
        await asyncio.sleep(0)
    tried.sort(key=lambda item: item[0], reverse=True)
    finalists = [tried[0][1]] if tried[0][1] is candidates[0] else []
    finalists = [t[1] for t in tried[:top]]
    if not any(f is candidates[0] or f == candidates[0] for f in finalists):
        finalists.append(einstellungen.clean(candidates[0], candidates[0]))
    checked = []
    for j, cfg in enumerate(finalists):
        results = [await lauf(core, cfg, s, test_stunden) for s in test]
        checked.append((bewertung(results, start_usd), cfg, results))
        if fortschritt:
            fortschritt({"phase": "test", "fertig": len(candidates) + j + 1, "gesamt": len(candidates) + len(finalists),
                         "bester": round(max(c[0] for c in checked), 2), "sekunden": round(time.time() - started)})
        await asyncio.sleep(0)
    checked.sort(key=lambda item: item[0], reverse=True)
    best_score, best, best_results = checked[0]
    current = next((c for c in checked if c[1] == einstellungen.clean(base, base)), None)

    def summary(results: list[dict]) -> dict:
        return {"ergebnis_usd": [r["ergebnis_usd"] for r in results],
                "median_usd": round(statistics.median(r["ergebnis_usd"] for r in results), 2),
                "trades": sum(r["trades"] for r in results),
                "trefferquote": round(statistics.mean(r["trefferquote"] for r in results), 1),
                "schnitt_pct": round(statistics.mean(r["schnitt_pct"] for r in results), 2),
                "max_drawdown_pct": round(max(r["max_drawdown_pct"] for r in results), 1)}
    changes = {key: {"alt": wert(base, key), "neu": wert(best, key)} for key in RAUM if wert(base, key) != wert(best, key)}
    return {"beste": best, "test": summary(best_results), "aktuell": summary(current[2]) if current else None,
            "aenderungen": changes, "versuche": len(candidates), "train": train, "test_maerkte": test,
            "stunden": stunden, "test_stunden": test_stunden, "dauer_s": round(time.time() - started, 1),
            "score": round(best_score, 2)}


def kurzbericht(res: dict) -> str:
    t = res["test"]
    line = (f"Beste Einstellung auf {len(res['test_maerkte'])} frischen Märkten: Median {t['median_usd']:+.2f} $ je "
            f"{res['test_stunden']:g} h, {t['trades']} Trades, Treffer {t['trefferquote']:.0f} %, Ø {t['schnitt_pct']:+.1f} % je Trade")
    if res.get("aktuell"):
        line += f" (bisher: Median {res['aktuell']['median_usd']:+.2f} $)"
    return line


def as_json(res: dict) -> str:
    return json.dumps(res, ensure_ascii=False, default=str)


# --- Hintergrund-Suche für die Seite -----------------------------------------------------------------------------------
_job: dict[str, Any] = {"laeuft": False}


def stand(core: Core) -> dict:
    """Fortschritt der laufenden Suche oder das letzte Ergebnis (bleibt über Neustarts erhalten)."""
    if _job.get("laeuft"):
        return {k: v for k, v in _job.items() if k != "task"}
    try:
        last = json.loads(core.get("trading_suche") or "null")
    except (TypeError, ValueError):
        last = None
    return {"laeuft": False, "ergebnis": last, "fehler": _job.get("fehler", "")}


def starten(core: Core, base: dict, versuche: int = 40) -> dict:
    """Startet die Suche im Hintergrund (eine zur Zeit). Probeläufe der Suche werden nicht gespeichert."""
    if _job.get("laeuft"):
        raise RuntimeError("Die Parameter-Suche läuft schon.")
    versuche = max(5, min(int(versuche), 200))

    def fortschritt(p: dict) -> None:
        _job.update(p)

    async def run() -> None:
        try:
            res = await suchen(core, base, versuche=versuche, fortschritt=fortschritt)
            res["fertig_ts"] = time.time()
            core.set("trading_suche", as_json(res))
            _job["fehler"] = ""
        except Exception as exc:  # noqa: BLE001 – auf der Seite zeigen statt still sterben
            _job["fehler"] = str(exc)[:300]
        finally:
            _job["laeuft"] = False
            _job.pop("task", None)

    _job.clear()
    _job.update({"laeuft": True, "phase": "training", "fertig": 0, "gesamt": versuche + 7, "bester": None,
                 "sekunden": 0, "versuche": versuche})
    _job["task"] = asyncio.get_running_loop().create_task(run())
    return stand(core)


def uebernehmen(cfg: dict, res: dict) -> dict:
    """Die Änderungen der besten Kombination auf die aktuellen Einstellungen legen (nur Schlüssel aus ``RAUM``)."""
    out = deepcopy(cfg)
    for key, change in (res.get("aenderungen") or {}).items():
        if key in RAUM:
            setzen(out, key, change["neu"])
    return einstellungen.clean(out, cfg)
