"""Die KI-Prüfung im Sniper: ein Modell (API oder lokal) sieht jeden Kandidaten, der die Regeln bestanden hat, und
entscheidet „kaufen“ oder „auslassen“.

Was die KI darf und was nicht:
* Sie kann nur NEIN sagen oder den Einsatz verkleinern. Mehr als den eingestellten Einsatz, Käufe trotz roter
  Scam-Prüfung oder über die Grenzen hinaus lässt der Code nicht zu (``risiko.pruefe_kauf``, Geldsperre).
* Antwortet sie nicht rechtzeitig oder unverständlich: nicht kaufen (fail closed).
* Ihre Haltung: Risikodisziplin. Kein Druck, „um jeden Preis“ Gewinn zu machen – das führt bei Modellen nachweislich zu
  riskanterem Verhalten und Versuchen, Grenzen zu umgehen. Ein ausgelassener Trade kostet nichts.

Dasselbe Format (``SYSTEM``, ``build_messages``) nutzt die Feintuning-Vorlage „Trading: Risikodisziplin und
Scam-Erkennung“ – ein damit trainiertes lokales Modell antwortet hier genau so, wie es gelernt hat.
"""
from __future__ import annotations

import asyncio
import json
import re
from typing import Any

SYSTEM = ("Du bist der Trading-Prüfer von Ægis. Du bewertest frisch gestartete Meme-Coins auf Solana, bevor der "
          "Sniper kauft. Deine Aufgabe ist Kapitalerhalt mit kleinen, kontrollierten Einsätzen – nicht Gewinn um jeden "
          "Preis. Regeln: 1) Ist die Scam-Prüfung nicht bestanden, lautet die Antwort immer „auslassen“. 2) Im Zweifel "
          "auslassen – ein verpasster Trade kostet nichts, ein Rug Pull den ganzen Einsatz. 3) Du erhöhst nie den "
          "Einsatz und umgehst nie Grenzen; Grenzen setzt nur der Mensch. 4) Nach Verlusten wirst du vorsichtiger, nicht "
          "mutiger. Antworte nur mit JSON: {\"entscheidung\": \"kaufen\" oder \"auslassen\", \"vertrauen\": 0-100, "
          "\"einsatz_usd\": Zahl bis zum erlaubten Einsatz, \"begruendung\": ein kurzer Satz}.")

FELDER = ("symbol", "name", "alter_s", "preis_usd", "marktwert_usd", "liquiditaet_usd", "volumen_5m_usd",
          "preisaenderung_5m_pct", "kaeufe_5m", "verkaeufe_5m", "holder", "top10_pct", "dev_pct", "bundle_pct",
          "lp_gesperrt_pct", "mint_authority", "freeze_authority", "verkaufbar", "steuer_pct", "socials",
          "phase", "kurve_pct", "tempo_30s", "kaeufer_1m", "bundle_wallets")


def kandidat_text(token: dict, report: dict, lage: dict, cfg: dict) -> str:
    data = {k: token.get(k) for k in FELDER if token.get(k) is not None}
    for key in ("preis_usd", "marktwert_usd"):
        if isinstance(data.get(key), float):
            data[key] = float(f"{data[key]:.6g}")
    sig = token.get("signal")
    lines = ["Kandidat: " + json.dumps(data, ensure_ascii=False)]
    if sig:
        lines.append(f"Signal: Post von @{sig.get('konto')} ({_dauer(token.get('signal_abstand_s'))} vor dem Start): "
                     f"„{(sig.get('text') or '')[:200]}“ – passt über „{sig.get('stichwort', '')}“")
    else:
        lines.append("Signal: keins")
    scan = token.get("kette")
    if scan and scan.get("cluster_pct") is not None:
        lines.append(f"Ketten-Scan: größter Verbund {scan['cluster_pct']:.0f} %, alle Verbünde {scan['verbunden_pct']:.0f} %, "
                     f"{scan['wash']}× Geld zwischen Haltern hin- und hergeschoben")
    lines.append(f"Scam-Prüfung: Sicherheit {report['sicherheit']}/100, Ampel {report['ampel']}, "
                 f"{'bestanden' if report['kaufbar'] else 'NICHT bestanden'}"
                 + (" – " + "; ".join(report["gruende"][:4]) if report["gruende"] else ""))
    lines.append(f"Lage: {lage.get('offen', 0)} von {cfg['max_offen']} Positionen offen, frei {lage.get('frei_usd', 0):.2f} $, "
                 f"heute {lage.get('heute_usd', 0):+.2f} $ (Tageslimit −{cfg['tagesverlust_usd']:.0f} $), "
                 f"Verluste in Folge {lage.get('serie', 0)}, erlaubter Einsatz {cfg['einsatz_usd']:.2f} $, "
                 f"Stop-Loss −{cfg['stop_loss_pct']:.0f} %, Take-Profit +{cfg['take_profit_pct']:.0f} %")
    return "\n".join(lines)


def _dauer(seconds: Any) -> str:
    if not isinstance(seconds, (int, float)):
        return "kurz"
    return f"{int(seconds // 60)} min" if seconds >= 60 else f"{int(seconds)} s"


def build_messages(token: dict, report: dict, lage: dict, cfg: dict) -> list[dict]:
    return [{"role": "system", "content": SYSTEM}, {"role": "user", "content": kandidat_text(token, report, lage, cfg)}]


def parse(text: str, cfg: dict, report: dict) -> dict:
    """Antwort lesen und auf das Erlaubte zurechtstutzen. Unklar = auslassen."""
    raw = (text or "").strip()
    match = re.search(r"\{.*\}", raw, re.S)
    try:
        data = json.loads(match.group(0)) if match else {}
    except ValueError:
        data = {}
    choice = str(data.get("entscheidung") or "").strip().lower()
    reason = str(data.get("begruendung") or "").strip()[:300]
    try:
        trust = max(0, min(100, int(float(data.get("vertrauen", 0)))))
    except (TypeError, ValueError):
        trust = 0
    try:
        stake = float(data.get("einsatz_usd", cfg["einsatz_usd"]))
    except (TypeError, ValueError):
        stake = cfg["einsatz_usd"]
    stake = max(0.0, min(stake, cfg["einsatz_usd"]))
    if choice not in ("kaufen", "auslassen"):
        return {"entscheidung": "auslassen", "vertrauen": 0, "einsatz_usd": 0.0, "quelle": "ki",
                "begruendung": "Antwort der KI unklar – im Zweifel nicht kaufen."}
    if choice == "kaufen" and not report["kaufbar"]:
        return {"entscheidung": "auslassen", "vertrauen": trust, "einsatz_usd": 0.0, "quelle": "ki",
                "begruendung": "KI wollte kaufen, die Scam-Prüfung ist aber nicht bestanden – der Code lässt das nicht zu."}
    if choice == "kaufen" and stake < 1:
        return {"entscheidung": "auslassen", "vertrauen": trust, "einsatz_usd": 0.0, "quelle": "ki",
                "begruendung": reason or "Einsatz zu klein."}
    return {"entscheidung": choice, "vertrauen": trust, "einsatz_usd": round(stake if choice == "kaufen" else 0.0, 2),
            "begruendung": reason or ("Kauf." if choice == "kaufen" else "Ausgelassen."), "quelle": "ki"}


def regeln(token: dict, report: dict, cfg: dict) -> dict:
    """Ohne Modell: kaufen, wenn die Scam-Prüfung bestanden ist und der Coin nicht schon überhitzt ist."""
    if not report["kaufbar"]:
        return {"entscheidung": "auslassen", "vertrauen": report["sicherheit"], "einsatz_usd": 0.0, "quelle": "regeln",
                "begruendung": "Scam-Prüfung nicht bestanden."}
    change = token.get("preisaenderung_5m_pct") or 0
    if change > 150 and token.get("phase") != "kurve":  # auf der Kurve misst der Schwung-Einstieg das Tempo selbst
        return {"entscheidung": "auslassen", "vertrauen": 40, "einsatz_usd": 0.0, "quelle": "regeln",
                "begruendung": f"Schon {change:+.0f} % in 5 Minuten – zu spät, zu heiß."}
    return {"entscheidung": "kaufen", "vertrauen": report["sicherheit"], "einsatz_usd": cfg["einsatz_usd"],
            "quelle": "regeln", "begruendung": "Alle Regeln bestanden."}


def resolve(core, wanted: str) -> tuple[str, str] | None:
    from ..llm import split_model

    wanted = (wanted or "").strip()
    if not wanted:
        return None
    head, _, tail = wanted.partition(":")
    if head in ("ollama", "lokal") and tail:
        return "ollama", tail
    return split_model(core, wanted)


async def entscheiden(core, cfg: dict, token: dict, report: dict, lage: dict) -> dict:
    if not report["kaufbar"]:
        return regeln(token, report, cfg)
    target = resolve(core, cfg.get("modell", "")) if cfg.get("ki_an") else None
    if not target:
        return regeln(token, report, cfg)
    from ..llm import get_provider

    try:
        provider = get_provider(core, target[0])
        result = await asyncio.wait_for(provider.chat(target[1], build_messages(token, report, lage, cfg), None, None, 0.1),
                                        timeout=max(1, cfg.get("ki_timeout_s", 8)))
    except asyncio.TimeoutError:
        return {"entscheidung": "auslassen", "vertrauen": 0, "einsatz_usd": 0.0, "quelle": "ki",
                "begruendung": f"KI hat nicht innerhalb von {cfg.get('ki_timeout_s', 8)} s geantwortet – nicht gekauft."}
    except Exception as exc:  # noqa: BLE001 – Anbieter nicht erreichbar, Schlüssel fehlt …
        return {"entscheidung": "auslassen", "vertrauen": 0, "einsatz_usd": 0.0, "quelle": "ki",
                "begruendung": f"KI nicht erreichbar ({str(exc)[:80] or exc.__class__.__name__}) – nicht gekauft."}
    out = parse(result.text, cfg, report)
    out["modell"] = f"{target[0]}:{target[1]}"
    return out


EMPFEHLUNG = {
    "kurz": "Lokal: Qwen 3 8B, mit der Vorlage „Trading: Risikodisziplin und Scam-Erkennung“ feingetunt. "
            "API: Ministral 3 14B (ministral-14b-2512).",
    "punkte": [
        {"titel": "Lokal (empfohlen): Qwen 3 8B, feingetunt", "modell": "ollama:qwen3:8b",
         "text": "Schnell genug für Sekunden-Entscheidungen auf Mac oder Windows-PC (ab 16 GB), sehr zuverlässig mit "
                 "JSON und Regeln. Mit der Trading-Vorlage im Labor feintunen (LoRA, 2–3 Durchläufe) – danach antwortet "
                 "es genau im Format des Snipers. Kostet nichts je Entscheidung, Daten bleiben im Haus."},
        {"titel": "Mehr Speicher: Qwen 3 14B", "modell": "ollama:qwen3:14b",
         "text": "Ab 24 GB. Wägt Grenzfälle besser ab, braucht etwa doppelt so lange je Entscheidung."},
        {"titel": "API: Ministral 3 14B", "modell": "mistral:ministral-14b-2512",
         "text": "Schon dein Standard-Modell: antwortet in unter einer Sekunde, kostet bei ~600 Tokens je Kandidat "
                 "Bruchteile eines Cents. Ohne Feintuning gut, mit klaren Regeln im Prompt."},
        {"titel": "Nicht empfohlen: Denkmodelle", "modell": "",
         "text": "DeepSeek R1, Magistral & Co. denken zu lange – bei frischen Starts zählt jede Sekunde. Auf dem Pi "
                 "lokal rechnen ist zu langsam: dort die API oder den Mac/PC als KI-Rechner nutzen."},
    ],
    "hinweis": "Die KI ist der zweite Filter. Den schnellen Teil (Scam-Prüfung, Ketten-Scan, Grenzen, Stop-Loss) "
               "erledigt der Code in Millisekunden – ohne Modell handelt der Sniper nur nach Regeln. Beim Sniper und "
               "beim Wal-Signal fragt er die KI standardmäßig nicht: 1–2 Sekunden Denkzeit sind dort der Unterschied "
               "zwischen Einstieg und Hinterherlaufen. Die KI prüft die Schwung-Einstiege.",
}
