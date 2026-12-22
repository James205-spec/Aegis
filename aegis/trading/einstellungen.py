"""Einstellungen der Trading-Seite – die Grenzen, die der Nutzer der KI setzt.

Gespeichert als JSON in der internen Einstellung ``trading_config`` (gleicht sich mit Mac/PC ab, gehandelt wird nur
auf dem Server). ``trading_echt`` sagt, ob echter Handel freigeschaltet ist – das setzt ausschließlich
``routers/trading.py`` nach Passwort und Bestätigung; weder Chat noch Telegram noch das Modell kommen daran.

Regeln:
* Werte werden geprüft und auf harte Obergrenzen gekappt (``HARD``) – kein Tippfehler macht aus 10 $ je Trade 10.000 $.
* Lockern (mehr Einsatz, mehr Budget, weniger Filter) braucht den entsperrten Tresor; senken geht immer sofort und auch
  im Chat (``looser()`` entscheidet).
* Die Standardwerte der Einstiegs- und Ausstiegsregeln stammen aus der Parameter-Suche 0.78.0 (``optimieren.py``):
  40 Kombinationen auf 3 Trainings-Märkten, die besten auf 4 frischen Test-Märkten geprüft (``SUCHE``).
"""
from __future__ import annotations

import json
from copy import deepcopy

from ..core import Core

DEFAULTS: dict = {
    "aktiv": False,             # Sniper läuft
    "handel": "papier",         # papier | echt
    "quelle": "uebung",         # uebung (simulierter Markt) | live (DexScreener/Pump.fun über DexScreener)
    "wallet_id": "",            # Solana-Wallet oder Börsenkonto (nur für echten Handel)
    "modell": "",               # „anbieter:modell“ (API) oder „ollama:name“ (lokal); leer = nur Regeln
    "ki_an": True,              # KI prüft jeden Kandidaten, der die Regeln besteht
    "ki_beim_sniper": False,    # Sniper/Wal-Signal: KI kostet 1–2 s, dort entscheiden Regeln + Ketten-Scan allein
    "ki_timeout_s": 8,          # antwortet die KI nicht rechtzeitig: nicht kaufen
    "budget_usd": 100.0,        # Geldgrenze: so viel darf insgesamt im Trading stecken
    "papier_start_usd": 100.0,  # Startguthaben im Papierhandel
    "einsatz_usd": 10.0,        # Einsatz je Trade
    "max_offen": 3,             # gleichzeitig offene Positionen
    "tagesverlust_usd": 20.0,   # erreicht → bis Mitternacht kein Kauf mehr
    "verlust_serie": 3,         # so viele Verluste hintereinander …
    "pause_min": 60,            # … → so lange Pause
    "max_trades_stunde": 6,
    "take_profit_pct": 80.0,    # Gewinnmitnahme ab +80 % (Parameter-Suche 0.78.0)
    "tp_anteil_pct": 70.0,      # so viel wird beim Take-Profit verkauft, der Rest läuft mit Nachlauf-Stopp
    "stop_loss_pct": 15.0,      # Verlustbegrenzung ab −15 %
    "trailing_pct": 8.0,        # Nachlauf-Stopp: so weit unter dem Höchststand …
    "trailing_ab_pct": 50.0,    # … sobald die Position so weit im Plus war
    "max_haltezeit_min": 60,
    "slippage_pct": 5.0,         # Kurve bewegt sich zwischen Sehen und Landen; mehr lädt Sandwich-Bots ein
    "prioritaet_sol": 0.0008,   # Prioritätsgebühr je Transaktion (landet meist im 2. Slot)
    "jito_tip_sol": 0.0,        # Trinkgeld an Jito-Validatoren (schnelleres Landen, kostet extra)
    "ki_latenz_s": 1.5,         # so lange braucht das Modell je Entscheidung (Probelauf mit KI rechnet damit)
    "zeit_stopp_s": 120,        # Schwung verpufft: nach so vielen Sekunden …
    "zeit_stopp_min_pct": 5.0,  # … nicht mindestens so weit im Plus → raus
    "migration_verkauf_pct": 100.0,  # bei der Graduierung (Wechsel zu PumpSwap) so viel verkaufen
    "filter": {
        "min_sicherheit": 70,       # Sicherheitswert der Scam-Prüfung (0–100)
        "min_liquiditaet_usd": 15000.0,
        "min_volumen_5m_usd": 3000.0,
        "min_holder": 80,
        "max_top10_pct": 30.0,
        "max_dev_pct": 8.0,
        "max_bundle_pct": 20.0,
        "min_lp_gesperrt_pct": 90.0,
        "mint_authority_weg": True,
        "freeze_authority_weg": True,
        "verkauf_test": True,       # Honeypot: Verkauf muss sich simulieren lassen
        "min_alter_s": 180,         # die ersten Bots verkaufen nach Sekunden bis Minuten – das abwarten
        "max_alter_min": 180,
        "max_steuer_pct": 5.0,      # Token-2022 Transfergebühr
        "socials_noetig": False,
        # Ketten-Scan (0.78.0): verbundene Wallets, Hin- und Herschieben, Bundles
        "kette_scan": True,         # vor jedem Kauf die größten Halter auf Verbindungen prüfen
        "max_cluster_pct": 8.0,     # größter Verbund (gleicher Geldgeber/Überweisungen untereinander)
        "max_verbunden_pct": 20.0,  # alle Verbünde zusammen
        "max_wash": 1,              # SOL-Überweisungen zwischen Haltern höchstens
        "max_bundle_wallets": 4,    # fremde Käufer im Erstellungsblock höchstens
        "max_frisch_pct": 100.0,    # Anteil frischer Wallets (unter 24 h alt) höchstens
        "notfall_verkauf": True,    # verkauft Entwickler oder Verbund, sofort raus
    },
    # Einstiegsarten (0.78.0)
    "strategie": {
        "momentum": True,           # Kurven-Schwung: frühe, echte Nachfrage auf der Bonding Curve
        "min_kurve_pct": 30.0,      # Fortschritt der Kurve von … (30 % ≈ 9.000 $ Marktwert)
        "max_kurve_pct": 50.0,      # … bis (50 % ≈ 14.000 $)
        "min_tempo_30s": 12.0,       # Kurve in den letzten 30 s um so viele Prozentpunkte gestiegen
        "min_kaeufer_1m": 20,       # neue Käufer in der letzten Minute
        "max_verkauf_pct": 30.0,    # Anteil Verkäufe an allen Trades (5 min) höchstens
        "max_alter_s": 120,         # Coins älter als das schaut der Schwung-Einstieg nicht mehr an
        "snipe": True,              # Sofortkauf in den ersten Blöcken nach dem Start
        "snipe_nur_signal": True,   # … nur bei einem passenden Post
        "snipe_max_bundle": 0,
        "snipe_max_dev_pct": 6.0,
        "copy": False,              # Wal-Signal: gefolgte Wallets kaufen → mitkaufen
        "copy_max_verzoegerung_s": 3.0,
        "copy_max_anstieg_pct": 10.0,   # seit dem Kauf des Wals schon so stark gestiegen → nicht hinterher
        "copy_max_alter_s": 3600,
        "copy_min_trades": 8,
        "copy_min_t": 1.645,
        "copy_min_kopie_pct": 2.0,
        "wale_auto_folgen": True,   # gute Wallets nach der Inspektion selbst auf die Folgeliste
        "wale_inspizieren": True,   # nach jedem Verkauf die frühen Käufer ansehen
    },
    "signale": {
        "x_konten": ["elonmusk", "realDonaldTrump"],
        "fenster_min": 30,          # Starts bis so lange nach einem Post zählen als „passend zum Signal“
        "nur_mit_signal": False,
        "stichwoerter": [],
    },
    "mitteilungen": "wichtig",      # alle | wichtig (echte Trades, Grenzen, Tagesbilanz) | aus
    "boerse_paare": [],             # leer = Standardliste der Börse
    "boerse_schwung_pct": 4.0,      # Kauf, wenn ein Paar in 5 Minuten so stark steigt (Börsen-Modus)
}

# Harte Obergrenzen – darüber geht nichts, egal was eingestellt wird.
HARD = {"einsatz_usd": 1000.0, "budget_usd": 50_000.0, "papier_start_usd": 1_000_000.0, "max_offen": 20,
        "tagesverlust_usd": 50_000.0, "max_trades_stunde": 60, "slippage_pct": 25.0, "prioritaet_sol": 0.01,
        "max_haltezeit_min": 7 * 24 * 60, "ki_timeout_s": 60, "pause_min": 24 * 60, "verlust_serie": 50,
        "jito_tip_sol": 0.01, "ki_latenz_s": 60.0, "zeit_stopp_s": 24 * 3600}
NUMBERS = ("budget_usd", "papier_start_usd", "einsatz_usd", "tagesverlust_usd", "take_profit_pct", "tp_anteil_pct",
           "stop_loss_pct", "trailing_pct", "trailing_ab_pct", "slippage_pct", "prioritaet_sol", "boerse_schwung_pct",
           "jito_tip_sol", "ki_latenz_s", "zeit_stopp_min_pct", "migration_verkauf_pct")
INTS = ("max_offen", "verlust_serie", "pause_min", "max_trades_stunde", "max_haltezeit_min", "ki_timeout_s", "zeit_stopp_s")

# Für looser(): größer = lockerer bzw. kleiner = lockerer
MORE_IS_LOOSER = ("budget_usd", "einsatz_usd", "max_offen", "tagesverlust_usd", "verlust_serie", "max_trades_stunde",
                  "stop_loss_pct", "max_haltezeit_min", "slippage_pct", "prioritaet_sol", "jito_tip_sol")
LESS_IS_LOOSER = ("pause_min",)
FILTER_MORE_IS_LOOSER = ("max_top10_pct", "max_dev_pct", "max_bundle_pct", "max_alter_min", "max_steuer_pct",
                         "max_cluster_pct", "max_verbunden_pct", "max_wash", "max_bundle_wallets", "max_frisch_pct")
FILTER_LESS_IS_LOOSER = ("min_sicherheit", "min_liquiditaet_usd", "min_volumen_5m_usd", "min_holder",
                         "min_lp_gesperrt_pct", "min_alter_s")
FILTER_BOOLS = ("mint_authority_weg", "freeze_authority_weg", "verkauf_test", "socials_noetig", "kette_scan",
                "notfall_verkauf")
# Einstiegsarten: an = lockerer; Grenzen wie beim Filter
STRAT_SWITCHES = ("momentum", "snipe", "copy", "wale_auto_folgen")
STRAT_GUARDS = ("snipe_nur_signal", "wale_inspizieren")      # aus = lockerer bzw. weniger Prüfung
STRAT_MORE_IS_LOOSER = ("max_kurve_pct", "max_verkauf_pct", "max_alter_s", "snipe_max_bundle", "snipe_max_dev_pct",
                        "copy_max_verzoegerung_s", "copy_max_anstieg_pct", "copy_max_alter_s")
STRAT_LESS_IS_LOOSER = ("min_kurve_pct", "min_tempo_30s", "min_kaeufer_1m", "copy_min_trades", "copy_min_t",
                        "copy_min_kopie_pct")
STRAT_LIMITS = {"min_kurve_pct": 100, "max_kurve_pct": 100, "min_tempo_30s": 100, "min_kaeufer_1m": 10_000,
                "max_verkauf_pct": 100, "max_alter_s": 7 * 86400, "snipe_max_bundle": 100, "snipe_max_dev_pct": 100,
                "copy_max_verzoegerung_s": 600, "copy_max_anstieg_pct": 1000, "copy_max_alter_s": 7 * 86400,
                "copy_min_trades": 1000, "copy_min_t": 10, "copy_min_kopie_pct": 100}
STRAT_INTS = ("min_kaeufer_1m", "max_alter_s", "snipe_max_bundle", "copy_max_alter_s", "copy_min_trades")


class SettingsError(ValueError):
    pass


def _num(value, key: str, low: float = 0.0, high: float | None = None) -> float:
    try:
        number = float(str(value).replace(",", "."))
    except (TypeError, ValueError) as exc:
        raise SettingsError(f"„{key}“ ist keine Zahl.") from exc
    if number < low:
        raise SettingsError(f"„{key}“ darf nicht kleiner als {low:g} sein.")
    if high is not None and number > high:
        raise SettingsError(f"„{key}“ darf höchstens {high:g} sein.")
    return number


def clean(raw: dict | None, base: dict | None = None) -> dict:
    """Neue Einstellungen über die bisherigen legen und prüfen."""
    out = deepcopy(base or DEFAULTS)
    raw = raw or {}
    for key in NUMBERS:
        if key in raw and raw[key] not in (None, ""):
            out[key] = round(_num(raw[key], key, 0.0, HARD.get(key, 10_000.0)), 6)
    for key in INTS:
        if key in raw and raw[key] not in (None, ""):
            out[key] = int(_num(raw[key], key, 0, HARD.get(key, 100_000)))
    for key in ("aktiv", "ki_an", "ki_beim_sniper"):
        if key in raw:
            out[key] = bool(raw[key])
    if raw.get("handel") in ("papier", "echt"):
        out["handel"] = raw["handel"]
    if raw.get("mitteilungen") in ("alle", "wichtig", "aus"):
        out["mitteilungen"] = raw["mitteilungen"]
    if raw.get("quelle") in ("uebung", "live"):
        out["quelle"] = raw["quelle"]
    for key in ("wallet_id", "modell"):
        if key in raw:
            out[key] = str(raw[key] or "").strip()[:200]
    if isinstance(raw.get("boerse_paare"), list):
        out["boerse_paare"] = [str(p).strip().upper()[:20] for p in raw["boerse_paare"] if str(p).strip()][:30]
    flt = raw.get("filter") or {}
    for key in ("min_sicherheit",):
        if key in flt and flt[key] not in (None, ""):
            out["filter"][key] = int(_num(flt[key], key, 0, 100))
    for key in ("min_liquiditaet_usd", "min_volumen_5m_usd", "max_top10_pct", "max_dev_pct", "max_bundle_pct",
                "min_lp_gesperrt_pct", "max_steuer_pct", "max_cluster_pct", "max_verbunden_pct", "max_frisch_pct"):
        if key in flt and flt[key] not in (None, ""):
            out["filter"][key] = round(_num(flt[key], key, 0, 100 if key.endswith("_pct") else 1e9), 2)
    for key in ("min_holder", "min_alter_s", "max_alter_min", "max_wash", "max_bundle_wallets"):
        if key in flt and flt[key] not in (None, ""):
            out["filter"][key] = int(_num(flt[key], key, 0, 1e7))
    strat = raw.get("strategie") or {}
    for key, high in STRAT_LIMITS.items():
        if key in strat and strat[key] not in (None, ""):
            value = _num(strat[key], key, 0, high)
            out["strategie"][key] = int(value) if key in STRAT_INTS else round(value, 3)
    for key in STRAT_SWITCHES + STRAT_GUARDS:
        if key in strat:
            out["strategie"][key] = bool(strat[key])
    for key in FILTER_BOOLS:
        if key in flt:
            out["filter"][key] = bool(flt[key])
    sig = raw.get("signale") or {}
    if "x_konten" in sig:
        names = sig["x_konten"] if isinstance(sig["x_konten"], list) else str(sig["x_konten"]).replace(",", "\n").split()
        out["signale"]["x_konten"] = [n.strip().lstrip("@")[:30] for n in names if n.strip()][:20]
    if "stichwoerter" in sig:
        words = sig["stichwoerter"] if isinstance(sig["stichwoerter"], list) else str(sig["stichwoerter"]).split(",")
        out["signale"]["stichwoerter"] = [w.strip().lower()[:40] for w in words if w.strip()][:50]
    if "fenster_min" in sig and sig["fenster_min"] not in (None, ""):
        out["signale"]["fenster_min"] = int(_num(sig["fenster_min"], "fenster_min", 1, 24 * 60))
    if "nur_mit_signal" in sig:
        out["signale"]["nur_mit_signal"] = bool(sig["nur_mit_signal"])
    # Zusammenhänge
    if out["einsatz_usd"] <= 0:
        raise SettingsError("Der Einsatz je Trade muss größer als 0 $ sein.")
    if out["einsatz_usd"] > out["budget_usd"]:
        raise SettingsError("Der Einsatz je Trade kann nicht größer als die Geldgrenze (Budget) sein.")
    if not 1 <= out["stop_loss_pct"] <= 90:
        raise SettingsError("Der Stop-Loss muss zwischen 1 und 90 % liegen – ohne Stop-Loss handelt Ægis nicht.")
    if out["take_profit_pct"] < 1:
        raise SettingsError("Take-Profit muss mindestens 1 % sein.")
    if out["max_offen"] < 1:
        raise SettingsError("Mindestens eine offene Position muss erlaubt sein (ganz aus: Sniper stoppen).")
    out["tp_anteil_pct"] = min(max(out["tp_anteil_pct"], 10.0), 100.0)
    out["migration_verkauf_pct"] = min(max(out["migration_verkauf_pct"], 0.0), 100.0)
    st = out["strategie"]
    if st["min_kurve_pct"] > st["max_kurve_pct"]:
        raise SettingsError("Der Kurven-Fortschritt „von“ muss kleiner sein als „bis“.")
    if out["tagesverlust_usd"] <= 0:
        raise SettingsError("Ein Tagesverlust-Limit ist Pflicht (größer als 0 $).")
    return out


def load(core: Core) -> dict:
    try:
        stored = json.loads(core.get("trading_config") or "{}")
    except (TypeError, ValueError):
        stored = {}
    try:
        return clean(stored if isinstance(stored, dict) else {})
    except SettingsError:
        return deepcopy(DEFAULTS)


def save(core: Core, cfg: dict, user: dict | None = None) -> dict:
    core.set("trading_config", json.dumps(cfg, ensure_ascii=False), (user or {}).get("id"))
    return cfg


def echt_frei(core: Core) -> bool:
    return core.get("trading_echt") == "an"


def set_echt(core: Core, on: bool, user: dict | None = None) -> None:
    core.set("trading_echt", "an" if on else "aus", (user or {}).get("id"))
    core.audit("trading_echt", "echter Handel freigeschaltet" if on else "echter Handel ausgeschaltet", user)


def looser(old: dict, new: dict) -> list[str]:
    """Was an ``new`` lockerer ist als an ``old`` – leer = nur gleich oder strenger."""
    why: list[str] = []
    for key in MORE_IS_LOOSER:
        if new[key] > old[key]:
            why.append(key)
    for key in LESS_IS_LOOSER:
        if new[key] < old[key]:
            why.append(key)
    of, nf = old["filter"], new["filter"]
    for key in FILTER_MORE_IS_LOOSER:
        if nf[key] > of[key]:
            why.append(f"filter.{key}")
    for key in FILTER_LESS_IS_LOOSER:
        if nf[key] < of[key]:
            why.append(f"filter.{key}")
    for key in FILTER_BOOLS:
        if of[key] and not nf[key]:
            why.append(f"filter.{key}")
    os_, ns = old["strategie"], new["strategie"]
    for key in STRAT_SWITCHES:
        if ns[key] and not os_[key]:
            why.append(f"strategie.{key}")
    for key in STRAT_GUARDS:
        if os_[key] and not ns[key]:
            why.append(f"strategie.{key}")
    for key in STRAT_MORE_IS_LOOSER:
        if ns[key] > os_[key]:
            why.append(f"strategie.{key}")
    for key in STRAT_LESS_IS_LOOSER:
        if ns[key] < os_[key]:
            why.append(f"strategie.{key}")
    if old["signale"]["nur_mit_signal"] and not new["signale"]["nur_mit_signal"]:
        why.append("signale.nur_mit_signal")
    if new["handel"] == "echt" and old["handel"] != "echt":
        why.append("handel")
    if new["wallet_id"] != old["wallet_id"]:
        why.append("wallet_id")
    if new["ki_an"] is False and old["ki_an"]:
        why.append("ki_an")
    if new["ki_beim_sniper"] is False and old["ki_beim_sniper"]:
        why.append("ki_beim_sniper")
    return why


# --- Empfohlene Werte (Parameter-Suche 0.78.0) ------------------------------------------------------------------------
TUNING = ["strategie.min_kurve_pct", "strategie.max_kurve_pct", "strategie.min_tempo_30s", "strategie.min_kaeufer_1m",
          "strategie.max_verkauf_pct", "strategie.max_alter_s", "strategie.snipe", "strategie.copy",
          "strategie.copy_min_t", "strategie.copy_max_anstieg_pct", "stop_loss_pct", "take_profit_pct", "tp_anteil_pct",
          "trailing_pct", "trailing_ab_pct", "zeit_stopp_s", "zeit_stopp_min_pct", "migration_verkauf_pct",
          "prioritaet_sol", "slippage_pct", "filter.max_cluster_pct", "filter.max_verbunden_pct", "filter.max_wash",
          "filter.max_bundle_wallets", "signale.nur_mit_signal"]
# Ehrliche Zahlen der Suche (Übungsmarkt, je 24 h, 10 $ je Trade, 100 $ Start) – stehen so in docs/trading.md.
SUCHE = {"datum": "2026-12-10", "versuche": 40, "train": [101, 102, 103], "maerkte": [201, 202, 203, 204, 301, 302, 303],
         "vorher": {"summe_usd": -95.22, "trades": 136, "trefferquote": 20.6, "max_drawdown_pct": 35.2},
         "nachher": {"summe_usd": 72.52, "trades": 54, "trefferquote": 38.9, "max_drawdown_pct": 10.9,
                     "je_markt_usd": [0.59, 1.93, 69.24, -8.93, 2.35, 7.05, 0.29]},
         "hinweis": "Wenige, strenge Einstiege. Der Gewinn kommt vor allem aus einem Markt mit Ausreißern; "
                    "Tage im Minus sind normal. Echter Handel ist wegen Konkurrenz und Netz meist schlechter."}


def _get(cfg: dict, key: str):
    head, _, tail = key.partition(".")
    return cfg[head][tail] if tail else cfg[head]


def abweichungen(cfg: dict) -> list[dict]:
    """Welche Einstiegs-/Ausstiegsregeln von den empfohlenen Werten abweichen."""
    return [{"schluessel": k, "aktuell": _get(cfg, k), "empfohlen": _get(DEFAULTS, k)}
            for k in TUNING if _get(cfg, k) != _get(DEFAULTS, k)]


def empfohlen(cfg: dict) -> dict:
    """Die empfohlenen Regeln übernehmen – Grenzen (Budget, Einsatz, Tagesverlust …), Wallet und Modus bleiben."""
    out = deepcopy(cfg)
    for key in TUNING:
        head, _, tail = key.partition(".")
        if tail:
            out[head][tail] = deepcopy(DEFAULTS[head][tail])
        else:
            out[head] = deepcopy(DEFAULTS[head])
    return clean(out, cfg)
