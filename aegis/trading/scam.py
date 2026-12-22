"""Scam- und Rug-Pull-Prüfung für frisch gestartete Meme-Coins – im Code, nicht im Sprachmodell.

Aufgabe von KI und Sniper ist zuerst, Coins auszusortieren, die ein Scam sind.

Geprüft wird, was bekannte Sniper-Bots (Trojan, BullX, GMGN, Photon, Banana Gun) und Prüfdienste wie RugCheck als
Warnzeichen führen:

* **Mint-Authority aktiv** – der Ersteller kann beliebig neue Token drucken → Pflicht: abgegeben.
* **Freeze-Authority aktiv** – der Ersteller kann Konten einfrieren, man kann nicht mehr verkaufen → Pflicht: weg.
* **Liquidität nicht gesperrt/verbrannt** – der Ersteller kann den Topf abziehen (klassischer Rug Pull).
* **Honeypot** – Kaufen geht, Verkaufen nicht. Prüfung: Verkauf wird vorab simuliert (Jupiter-Angebot zurück in SOL).
* **Konzentration** – Top-10-Halter, Anteil des Entwicklers, gebündelte Käufe beim Start (Bundles).
* **Transfergebühr** (Token-2022) über der Grenze.
* **Alter, Liquidität, Volumen, Halterzahl** unter den Grenzen; Entwickler hat schon verkauft; RugCheck meldet Gefahr.
* **Verbundene Wallets** (0.78.0, ``kette.py``): gleicher Geldgeber, Geld untereinander hin- und hergeschoben,
  Entwickler samt Helfern, Käufer im Erstellungsblock.

Auf der Bonding Curve von Pump.fun gibt es kein LP (die Kurve ist die Liquidität, bei der Migration wird das LP
verbrannt) und das Programm sperrt Mint und Freeze. Dort zählen Alter, Liquidität und Halter nicht als Scam-Merkmal –
wann ein Kauf sinnvoll ist, entscheidet die Einstiegsart (``strategie``).

Unbekannte Werte bei den sicherheitskritischen Punkten zählen als NICHT bestanden (fail closed): im Zweifel nicht
kaufen. Das Modell sieht das Ergebnis, kann es aber nicht überstimmen – ``kaufbar=False`` blockiert jeden Kauf.
"""
from __future__ import annotations

from typing import Any


def _fmt_usd(value: float) -> str:
    if value >= 1_000_000:
        return f"{value / 1_000_000:.1f} Mio. $".replace(".", ",")
    if value >= 1000:
        return f"{value / 1000:.1f} Tsd. $".replace(".", ",")
    return f"{value:.0f} $"


def pruefen(token: dict[str, Any], filt: dict[str, Any]) -> dict[str, Any]:
    """Liefert Sicherheitswert (0–100), Ampel, ``kaufbar`` und die Gründe."""
    checks: list[dict[str, Any]] = []
    score = 100.0

    def check(name: str, ok: bool | None, wert: str, grenze: str, hart: bool, abzug: float) -> None:
        nonlocal score
        passed = bool(ok)
        checks.append({"name": name, "ok": passed, "unbekannt": ok is None, "wert": wert, "grenze": grenze, "hart": hart})
        if not passed:
            score -= abzug

    mint = token.get("mint_authority")
    if filt.get("mint_authority_weg", True):
        check("Mint-Authority abgegeben", None if mint is None else not mint,
              "unbekannt" if mint is None else ("aktiv" if mint else "abgegeben"), "abgegeben", True, 35)
    freeze = token.get("freeze_authority")
    if filt.get("freeze_authority_weg", True):
        check("Freeze-Authority abgegeben", None if freeze is None else not freeze,
              "unbekannt" if freeze is None else ("aktiv" if freeze else "abgegeben"), "abgegeben", True, 35)
    sellable = token.get("verkaufbar")
    if filt.get("verkauf_test", True):
        check("Verkauf möglich (kein Honeypot)", sellable, "unbekannt" if sellable is None else
              ("ja" if sellable else "NEIN"), "ja", True, 60)
    kurve = token.get("phase") == "kurve"  # Pump.fun-Bonding-Curve: kein LP, Liquidität ist die Kurve selbst
    if not kurve:
        lp = token.get("lp_gesperrt_pct")
        check("Liquidität gesperrt/verbrannt", None if lp is None else lp >= filt["min_lp_gesperrt_pct"],
              "unbekannt" if lp is None else f"{lp:.0f} %", f"≥ {filt['min_lp_gesperrt_pct']:.0f} %", True, 30)
        liq = token.get("liquiditaet_usd")
        check("Liquidität", None if liq is None else liq >= filt["min_liquiditaet_usd"],
              "unbekannt" if liq is None else _fmt_usd(liq), f"≥ {_fmt_usd(filt['min_liquiditaet_usd'])}", True, 20)
    scan = token.get("kette") or {}
    for key in ("top10_pct", "dev_pct"):
        if token.get(key) is None and scan.get(key) is not None:
            token = {**token, key: scan[key]}
    top10 = token.get("top10_pct")
    check("Top-10-Halter", None if top10 is None else top10 <= filt["max_top10_pct"],
          "unbekannt" if top10 is None else f"{top10:.0f} %", f"≤ {filt['max_top10_pct']:.0f} %", True, 20)
    dev = token.get("dev_pct")
    check("Anteil Entwickler", None if dev is None else dev <= filt["max_dev_pct"],
          "unbekannt" if dev is None else f"{dev:.1f} %", f"≤ {filt['max_dev_pct']:.0f} %", True, 15)
    bundle = token.get("bundle_pct")
    if bundle is not None:
        check("Gebündelte Käufe beim Start", bundle <= filt["max_bundle_pct"], f"{bundle:.0f} %",
              f"≤ {filt['max_bundle_pct']:.0f} %", True, 15)
    tax = token.get("steuer_pct") or 0.0
    check("Transfergebühr", tax <= filt["max_steuer_pct"], f"{tax:.1f} %", f"≤ {filt['max_steuer_pct']:.0f} %", True, 25)
    bw = token.get("bundle_wallets")
    if bw is not None:
        check("Käufer im Erstellungsblock", bw <= filt.get("max_bundle_wallets", 4), str(bw),
              f"≤ {filt.get('max_bundle_wallets', 4)}", True, 20)
    if filt.get("kette_scan") and token.get("phase"):
        if scan.get("cluster_pct") is None:
            check("Ketten-Scan", None, "keine Daten", "vollständig", True, 30)
        else:
            check("Verbundene Wallets (größter Verbund)", scan["cluster_pct"] <= filt["max_cluster_pct"],
                  f"{scan['cluster_pct']:.0f} %", f"≤ {filt['max_cluster_pct']:.0f} %", True, 30)
            check("Verbundene Wallets (alle)", scan["verbunden_pct"] <= filt["max_verbunden_pct"],
                  f"{scan['verbunden_pct']:.0f} %", f"≤ {filt['max_verbunden_pct']:.0f} %", True, 20)
            check("Geld untereinander hin- und hergeschoben", scan["wash"] <= filt["max_wash"],
                  f"{scan['wash']}×", f"≤ {filt['max_wash']}×", True, 25)
            if scan.get("frisch_pct") is not None and filt.get("max_frisch_pct", 100) < 100:
                check("Frische Wallets", scan["frisch_pct"] <= filt["max_frisch_pct"], f"{scan['frisch_pct']:.0f} %",
                      f"≤ {filt['max_frisch_pct']:.0f} %", True, 15)
            if scan.get("dev_verbunden_pct"):
                check("Entwickler samt verbundenen Wallets", scan["dev_verbunden_pct"] <= filt["max_cluster_pct"],
                      f"{scan['dev_verbunden_pct']:.0f} %", f"≤ {filt['max_cluster_pct']:.0f} %", True, 20)
    holders = token.get("holder")
    if not kurve:
        check("Halter", None if holders is None else holders >= filt["min_holder"],
              "unbekannt" if holders is None else str(holders), f"≥ {filt['min_holder']}", True, 10)
    age = token.get("alter_s")
    if age is not None and not token.get("phase"):
        check("Alter", filt["min_alter_s"] <= age <= filt["max_alter_min"] * 60,
              f"{age // 60} min {age % 60} s" if age < 3600 else f"{age / 3600:.1f} h",
              f"{filt['min_alter_s']} s bis {filt['max_alter_min']} min", True, 10)
    if token.get("dev_verkauft"):
        check("Entwickler hält noch", False, "hat verkauft", "hält", True, 30)
    if token.get("rugcheck_gefahr"):
        check("RugCheck ohne Gefahr", False, ", ".join(token["rugcheck_gefahr"])[:120], "keine Gefahr", True, 30)
    if token.get("rugged"):
        check("Nicht schon abgezogen", False, "Rug Pull", "—", True, 100)
    # weiche Punkte: kosten Sicherheit, blockieren aber nicht allein
    vol = token.get("volumen_5m_usd")
    if vol is not None and not kurve:
        check("Volumen (5 min)", vol >= filt["min_volumen_5m_usd"], _fmt_usd(vol),
              f"≥ {_fmt_usd(filt['min_volumen_5m_usd'])}", False, 8)
    buys, sells = token.get("kaeufe_5m"), token.get("verkaeufe_5m")
    if buys is not None and sells is not None and buys + sells >= 10:
        ratio = sells / max(buys + sells, 1)
        check("Verkaufsdruck", ratio <= 0.6, f"{ratio * 100:.0f} % Verkäufe", "≤ 60 %", False, 10)
    socials = token.get("socials")
    if socials is not None:
        check("Webseite/Socials", bool(socials), ", ".join(socials) or "keine", "vorhanden",
              bool(filt.get("socials_noetig")), 5)
    change = token.get("preisaenderung_5m_pct")
    if change is not None and not kurve:
        check("Nicht schon überhitzt", change <= 300, f"{change:+.0f} % in 5 min", "≤ +300 %", False, 10)

    score = max(0, min(100, round(score)))
    hard_fail = [c for c in checks if c["hart"] and not c["ok"]]
    soft_fail = [c for c in checks if not c["hart"] and not c["ok"]]
    kaufbar = not hard_fail and score >= filt["min_sicherheit"]
    ampel = "rot" if hard_fail or score < 50 else ("gruen" if kaufbar and not soft_fail else "gelb")
    gruende = [f"{c['name']}: {c['wert']} (Grenze {c['grenze']})" for c in hard_fail + soft_fail]
    if not hard_fail and score < filt["min_sicherheit"]:
        gruende.append(f"Sicherheitswert {score} unter {filt['min_sicherheit']}")
    plus = [f"{c['name']}: {c['wert']}" for c in checks if c["ok"]]
    return {"sicherheit": score, "ampel": ampel, "kaufbar": kaufbar, "gruende": gruende, "pluspunkte": plus,
            "checks": checks, "hart_verletzt": len(hard_fail)}


def kurz(report: dict) -> str:
    """Einzeiler für Ereignisse, Telegram und das Modell."""
    head = f"Sicherheit {report['sicherheit']}/100 ({report['ampel']})"
    if report["gruende"]:
        return head + " – " + "; ".join(report["gruende"][:3])
    return head + " – alle Prüfungen bestanden"
