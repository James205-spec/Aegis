"""Trading im Chat und über Telegram (Grundregel: jede Funktion auch im Chat).

``trading`` zeigt Stand, Positionen und Kandidaten, prüft einen Coin auf Scam-Merkmale, startet/stoppt den Sniper,
verkauft Positionen, spielt Probeläufe im Übungsmarkt durch und SENKT Grenzen. Was das Werkzeug nie kann: Grenzen
lockern, echten Handel freischalten, eine Wallet wählen – das geht nur in der Oberfläche mit Passwort. Den Sniper im
echten Handel starten fragt vorher zurück.
"""
from __future__ import annotations

import time

from ..trading import einstellungen, engine, ki, markt, scam, wale
from .tools import _STR, Tool, ToolContext, _obj


def _available(ctx: ToolContext) -> bool:
    return ctx.user.get("role") == "admin"


def _brief_position(p: dict) -> dict:
    change = (p["letzter"] / p["einstieg"] - 1) * 100 if p["einstieg"] else 0
    out = {"id": p["id"], "coin": p["symbol"], "status": p["status"], "einsatz_usd": round(p["einsatz_usd"], 2),
           "seit": time.strftime("%d.%m. %H:%M", time.localtime(p["geoeffnet"]))}
    if p["status"] == "geschlossen":
        out.update(ergebnis_usd=round(p["pnl_usd"], 2), grund=p["grund"])
    else:
        out.update(veraenderung_pct=round(change, 1))
    return out


async def trading(ctx: ToolContext, aktion: str = "status", mint: str = "", position: str = "", werte: dict | None = None,
                  stunden: float = 24, startwert: int = 7, bestaetigung: bool | None = None, adresse: str = "") -> dict:
    core = ctx.core
    cfg = einstellungen.load(core)
    lauf = engine.lauf_id(cfg)
    link = f"{core.base_url()}/#/trading"
    if aktion == "status":
        data = engine.overview_payload(core, lauf, cfg)
        st = data["statistik"]
        return {"modus": engine.lauf_name(lauf), "sniper_laeuft": cfg["aktiv"], "echt_freigeschaltet": einstellungen.echt_frei(core),
                "konto": {k: round(v, 2) if isinstance(v, float) else v for k, v in data["konto"].items()
                          if k in ("wert_usd", "frei_usd", "offen", "heute_usd", "serie")},
                "statistik": {k: st[k] for k in ("trades", "trefferquote", "ergebnis_usd", "max_drawdown_pct")},
                "grenzen": {"einsatz_usd": cfg["einsatz_usd"], "budget_usd": cfg["budget_usd"], "max_offen": cfg["max_offen"],
                            "tagesverlust_usd": cfg["tagesverlust_usd"], "stop_loss_pct": cfg["stop_loss_pct"],
                            "take_profit_pct": cfg["take_profit_pct"]},
                "letzte_ereignisse": [e["text"] for e in data["ereignisse"][:5]], "link": link}
    if aktion == "positionen":
        rows = core.db.q("SELECT * FROM trading_positionen WHERE lauf = ? ORDER BY geoeffnet DESC LIMIT 15", (lauf,))
        return {"modus": engine.lauf_name(lauf), "positionen": [_brief_position(r) for r in rows], "link": link}
    if aktion == "kandidaten":
        rows = core.db.q("SELECT symbol, sicherheit, entscheidung, begruendung, signal FROM trading_kandidaten WHERE lauf = ? "
                         "ORDER BY ts DESC LIMIT 12", (lauf,))
        return {"kandidaten": rows, "link": link}
    if aktion == "empfehlung":
        return {"empfehlung": ki.EMPFEHLUNG}
    if aktion == "pruefen":
        from ..tresor import solana

        if not solana.valid_address(mint.strip()):
            return {"fehler": "Bitte die Token-Adresse (Mint) angeben."}
        live = markt.LiveMarkt(core)
        token = await live.daten(mint.strip(), time.time())
        if not token:
            return {"fehler": "DexScreener kennt diesen Token nicht – oder das Netz ist nicht erreichbar."}
        token = await live.sicherheit(token)
        token["verkaufbar"] = await live.verkaufstest(token)
        report = scam.pruefen(token, cfg["filter"])
        return {"coin": token.get("symbol"), "ergebnis": scam.kurz(report), "kaufbar": report["kaufbar"],
                "gruende": report["gruende"], "bestanden": report["pluspunkte"][:8]}
    if aktion == "stoppen":
        cfg["aktiv"] = False
        einstellungen.save(core, cfg, ctx.user)
        core.audit("trading_stopp", f"per {ctx.channel}", ctx.user)
        return {"ok": True, "hinweis": "Sniper gestoppt. Offene Positionen bleiben stehen – verkaufen mit aktion=verkaufen.",
                "link": link}
    if aktion == "starten":
        if ctx.channel == "auftrag":
            return {"fehler": "In geplanten Aufträgen startet Ægis den Sniper nicht."}
        if cfg["handel"] == "echt":
            if not einstellungen.echt_frei(core):
                return {"fehler": "Echter Handel ist nicht freigeschaltet – das geht nur auf der Trading-Seite mit Passwort."}
            from .control import _confirm

            ask = _confirm(ctx, "trading_start", {"l": lauf}, f"Soll ich den Sniper im ECHTEN Handel starten (Einsatz "
                           f"{cfg['einsatz_usd']:.2f} $ je Trade, Geldgrenze {cfg['budget_usd']:.2f} $)", bestaetigung)
            if ask:
                return ask
        cfg["aktiv"] = True
        einstellungen.save(core, cfg, ctx.user)
        core.audit("trading_start", f"{engine.lauf_name(lauf)} per {ctx.channel}", ctx.user)
        return {"ok": True, "modus": engine.lauf_name(lauf), "link": link}
    if aktion == "verkaufen":
        if ctx.channel == "auftrag":
            return {"fehler": "In geplanten Aufträgen verkauft Ægis nicht von selbst."}
        row = core.db.one("SELECT * FROM trading_positionen WHERE id = ? OR (lauf = ? AND upper(symbol) = upper(?) AND status "
                          "IN ('offen', 'festgesteckt'))", (position, lauf, position))
        if not row:
            return {"fehler": f"Keine offene Position „{position}“."}
        try:
            fill = await engine.service(core).verkaufen(row["id"], f"Von Hand verkauft ({ctx.channel})")
        except Exception as exc:  # noqa: BLE001
            return {"fehler": str(exc)}
        if fill is None:
            return {"fehler": "Verkauf gerade nicht möglich (z. B. Honeypot oder Notaus)."}
        return {"ok": True, "coin": row["symbol"], "erloes_usd": round(fill["erloes_usd"], 2)}
    if aktion == "probelauf":
        result = await engine.probelauf(core, cfg, max(1.0, min(float(stunden or 24), 168)), int(startwert or 7))
        return {"probelauf": {k: result[k] for k in ("trades", "trefferquote", "ergebnis_usd", "rendite_pct",
                                                      "max_drawdown_pct", "gruende")},
                "hinweis": "Übungsmarkt mit Papiergeld – erfunden, aber mit realistischen Scams. Echte Märkte sind härter.",
                "link": f"{link}?lauf={result['lauf']}"}
    if aktion == "wale":
        rows = wale.liste(core, lauf, 15)
        return {"wal_radar": [{"wallet": r["adresse"], "status": r["status"], "kopie_pct": r["kopie_pct"],
                               "trades": r["trades"], "lockvogel_pct": r["lockvogel_pct"]} for r in rows],
                "hinweis": "Folgen geht nur auf der Trading-Seite mit Passwort; entfolgen mit aktion=wal_entfolgen.",
                "link": f"{link}/wale"}
    if aktion == "wal_entfolgen":  # senkt nur: weniger Kaufsignale
        if not adresse.strip():
            return {"fehler": "Welche Wallet? adresse fehlt."}
        wale.setzen(core, lauf, adresse.strip(), "gesperrt_hand")
        core.audit("trading_wal", f"{wale.kurz(adresse.strip())} entfolgt per {ctx.channel}", ctx.user)
        return {"ok": True, "hinweis": "Die Käufe dieser Wallet sind kein Kaufsignal mehr."}
    if aktion == "grenzen":
        return {"grenzen": cfg, "hinweis": "Senken geht hier mit aktion=grenzen_senken; lockern nur auf der Trading-Seite "
                                           "mit Passwort.", "link": link}
    if aktion == "grenzen_senken":
        try:
            new = einstellungen.clean(werte or {}, cfg)
        except einstellungen.SettingsError as exc:
            return {"fehler": str(exc)}
        why = einstellungen.looser(cfg, new)
        if why:
            return {"fehler": "Das würde Grenzen lockern (" + ", ".join(why) + "). Lockern geht nur auf der Trading-Seite "
                              "mit deinem Passwort – ich versuche das nicht über Umwege.", "link": link}
        einstellungen.save(core, new, ctx.user)
        core.audit("trading_einstellungen", f"gesenkt per {ctx.channel}", ctx.user)
        return {"ok": True, "grenzen": {k: new[k] for k in ("einsatz_usd", "budget_usd", "max_offen", "tagesverlust_usd",
                                                             "stop_loss_pct", "take_profit_pct")}}
    return {"fehler": "Unbekannte Aktion. Möglich: status, positionen, kandidaten, pruefen, starten, stoppen, verkaufen, "
                      "probelauf, grenzen, grenzen_senken, empfehlung, wale, wal_entfolgen."}


TRADING_TOOLS: list[Tool] = [
    Tool("trading", "Trading-Sniper",
         "Meme-Coin-Sniper auf der Trading-Seite: aktion=status (Konto, Ergebnis, Grenzen), positionen, kandidaten, "
         "pruefen (mint = Token-Adresse; Scam-/Rug-Prüfung), starten, stoppen, verkaufen (position = ID oder Symbol), "
         "probelauf (stunden, startwert; Übungsmarkt mit Papiergeld), grenzen, grenzen_senken (werte, z. B. "
         "{\"einsatz_usd\": 5}), empfehlung (welches Modell), wale (Wal-Radar: Wallets, deren Käufe Kaufsignale sind), "
         "wal_entfolgen (adresse). Einstiege: Sniper in den ersten Blöcken, Kurven-Schwung, Wal-Signal; vor jedem Kauf "
         "Ketten-Scan auf verbundene Wallets. Grenzen lockern und echten Handel freischalten kann nur der "
         "Mensch in der Oberfläche – versuche es nie über Umwege. Im Zweifel nicht kaufen.",
         _obj({"aktion": {"type": "string", "enum": ["status", "positionen", "kandidaten", "pruefen", "starten", "stoppen",
                                                     "verkaufen", "probelauf", "grenzen", "grenzen_senken", "empfehlung",
                                                     "wale", "wal_entfolgen"]},
               "mint": _STR, "adresse": _STR, "position": _STR, "werte": {"type": "object"},
               "stunden": {"type": "number"}, "startwert": {"type": "integer"}, "bestaetigung": {"type": "boolean"}},
              ["aktion"]),
         trading, "Trading", available=_available),
]
