"""Bilanzkennzahlen auswerten: Zahlen lesbar machen, Auffälligkeiten erkennen, Diagramme vorbereiten.

Die Zeilen kommen aus dem Handelsregister/Bundesanzeiger (über ``register.py``) und haben je Geschäftsjahr die
Felder ``year``, ``date``, ``revenue``, ``earnings``, ``equity``, ``total_assets``, ``liabilities``, ``cash``,
``employees`` – in Euro, fehlende Werte als ``None``.
"""
from __future__ import annotations

import datetime as dt

from .report import Report

LABELS = {"revenue": "Umsatz", "earnings": "Jahresergebnis", "employees": "Mitarbeiter", "equity": "Eigenkapital",
          "total_assets": "Bilanzsumme"}
SYMBOLS = {"EUR": "€", "USD": "$", "GBP": "£", "CHF": "CHF", "JPY": "¥", "DEM": "DM"}


def de(number: float, digits: int = 0) -> str:
    return f"{number:,.{digits}f}".replace(",", "X").replace(".", ",").replace("X", ".")


def money(value: float | None, currency: str = "EUR") -> str:
    if value is None:
        return "–"
    sign = "−" if value < 0 else ""
    size = abs(value)
    symbol = SYMBOLS.get(currency, currency or "€")
    if size >= 1_000_000_000:
        return f"{sign}{de(size / 1_000_000_000, 1)} Mrd. {symbol}"
    if size >= 1_000_000:
        return f"{sign}{de(size / 1_000_000, 1)} Mio. {symbol}"
    if size >= 1000:
        return f"{sign}{de(size / 1000)} Tsd. {symbol}"
    return f"{sign}{de(size)} {symbol}"


def _scale(values: list[float], currency: str) -> tuple[int, str]:
    top = max((abs(v) for v in values), default=0)
    symbol = SYMBOLS.get(currency, currency or "€")
    if top >= 1_000_000_000:
        return 1_000_000_000, f"Mrd. {symbol}"
    return (1_000_000, f"Mio. {symbol}") if top >= 1_000_000 else (1000, f"Tsd. {symbol}")


def chart_specs(name: str, rows: list[dict], currency: str = "EUR") -> list[dict]:
    """Diagramme zur Finanzentwicklung – als Eingabe für ``agent.charts`` (ein Layout für Web, PDF und Telegram).
    Umsatz, Ergebnis und Mitarbeiter bekommen je eine eigene Skala, sonst verschwindet das Ergebnis neben dem Umsatz."""
    specs = []

    def add(key: str, title: str, fields: tuple[str, ...], is_money: bool) -> None:
        picked = [r for r in rows if any(r.get(f) is not None for f in fields)]
        if not picked:
            return
        div, unit = _scale([r[f] for r in picked for f in fields if r.get(f) is not None], currency) if is_money \
            else (1, "")
        series = [{"name": LABELS[f], "values": [round((r.get(f) or 0) / div, 2) for r in picked]}
                  for f in fields if any(r.get(f) is not None for r in picked)]
        specs.append({"key": key, "title": f"{name or 'Unternehmen'}: {title}",
                      "type": "linie" if len(picked) >= 7 and len(series) == 1 else "saeulen",
                      "labels": [str(r["year"]) for r in picked], "series": series, "unit": unit})

    add("umsatz", "Umsatz", ("revenue",), True)
    add("ergebnis", "Jahresergebnis und Eigenkapital", ("earnings", "equity"), True)
    add("mitarbeiter", "Mitarbeiter", ("employees",), False)
    return specs


def evaluate(rows: list[dict], report: Report, cite: int, currency: str = "EUR", source: str = "Register",
             today: dt.date | None = None) -> None:
    """Befunde aus der Bilanzentwicklung. Jede Regel nennt die Zahlen, auf denen sie beruht."""
    if not rows:
        return
    today = today or dt.date.today()
    latest = rows[-1]

    def m(value):
        return money(value, currency)

    if latest.get("revenue") is not None:
        report.fact(f"Umsatz {latest['year']}", m(latest["revenue"]), cite)
    if latest.get("employees") is not None:
        report.fact(f"Mitarbeiter {latest['year']}", de(latest["employees"]), cite)
    if latest.get("total_assets") is not None:
        report.fact(f"Bilanzsumme {latest['year']}", m(latest["total_assets"]), cite)

    with_revenue = [r for r in rows if r.get("revenue") is not None]
    if len(with_revenue) >= 2:
        before, after = with_revenue[-2], with_revenue[-1]
        if before["revenue"] > 0:
            change = (after["revenue"] - before["revenue"]) / before["revenue"]
            if change <= -0.25:
                report.add("mittel", "Bilanz", f"Umsatz {after['year']} um {round(abs(change) * 100)} % gesunken",
                           f"{m(before['revenue'])} ({before['year']}) → {m(after['revenue'])} ({after['year']}).",
                           "Gründe erfragen; bei wichtigen Lieferanten Ausweichquelle vorbereiten.", cite)
            elif change >= 2.0 and before["revenue"] >= 100_000:
                report.add("niedrig", "Bilanz", f"Umsatz {after['year']} mehr als verdreifacht",
                           f"{m(before['revenue'])} ({before['year']}) → {m(after['revenue'])} ({after['year']}). "
                           "Sprunghaftes Wachstum ist selten organisch (Zukauf, Verschmelzung, Umgliederung – oder "
                           "Scheinumsätze).", "Nach dem Grund fragen und mit der Mitarbeiterzahl abgleichen.", cite)
    if latest.get("equity") is not None and latest["equity"] < 0:
        report.add("hoch", "Bilanz", "Negatives Eigenkapital (bilanzielle Überschuldung)",
                   f"Eigenkapital {latest['year']}: {m(latest['equity'])}.",
                   "Nur gegen Vorkasse oder Sicherheiten liefern; Sicherheiten oder eine Garantie erfragen.", cite)
    elif latest.get("equity") is not None and latest.get("total_assets"):
        ratio = latest["equity"] / latest["total_assets"]
        if ratio < 0.1:
            report.add("mittel", "Bilanz", f"Sehr dünne Eigenkapitaldecke ({de(ratio * 100, 1)} %)",
                       f"Eigenkapital {m(latest['equity'])} bei einer Bilanzsumme von {m(latest['total_assets'])} "
                       f"({latest['year']}). Schon ein schwaches Jahr kann zur Überschuldung führen.",
                       "Zahlungsziele kurz halten, Kreditlimit festlegen.", cite)
    equities = [r for r in rows if r.get("equity") is not None]
    if len(equities) >= 2 and equities[-2]["equity"] > 0 and equities[-1]["equity"] >= 0:
        drop = (equities[-2]["equity"] - equities[-1]["equity"]) / equities[-2]["equity"]
        if drop >= 0.5:
            report.add("mittel", "Bilanz", f"Eigenkapital in einem Jahr um {round(drop * 100)} % geschrumpft",
                       f"{m(equities[-2]['equity'])} ({equities[-2]['year']}) → {m(equities[-1]['equity'])} "
                       f"({equities[-1]['year']}).", "Klären, ob Verluste oder Entnahmen/Ausschüttungen der Grund sind.",
                       cite)
    losses = [r for r in rows[-3:] if r.get("earnings") is not None and r["earnings"] < 0]
    if len(losses) >= 2:
        report.add("mittel", "Bilanz", f"Verluste in {len(losses)} der letzten {min(3, len(rows))} Geschäftsjahre",
                   ", ".join(f"{r['year']}: {m(r['earnings'])}" for r in losses), cite=cite)
    elif losses:
        report.add("niedrig", "Bilanz", f"Jahresfehlbetrag {losses[-1]['year']}", m(losses[-1]["earnings"]), cite=cite)
    if not losses and latest.get("earnings") is not None:
        report.add("ok", "Bilanz", "Zuletzt mit Gewinn", f"Jahresergebnis {latest['year']}: {m(latest['earnings'])}.",
                   cite=cite)
    if latest.get("liabilities") is not None and latest.get("total_assets") and latest.get("cash") is not None \
            and latest["liabilities"] > 0 and latest["cash"] / latest["liabilities"] < 0.02 \
            and latest["liabilities"] / latest["total_assets"] > 0.6:
        report.add("niedrig", "Bilanz", "Kaum flüssige Mittel bei hohen Verbindlichkeiten",
                   f"Kasse/Bank {m(latest['cash'])} gegenüber Verbindlichkeiten von {m(latest['liabilities'])} "
                   f"({latest['year']}).", "Auf pünktliche Zahlung achten; bei Verzug früh mahnen.", cite)
    if latest.get("revenue") and latest.get("employees"):
        per_head = latest["revenue"] / latest["employees"]
        if per_head > 3_000_000:
            report.add("niedrig", "Plausibilität", "Sehr hoher Umsatz je Mitarbeiter",
                       f"{m(per_head)} je Kopf ({m(latest['revenue'])} bei {de(latest['employees'])} Mitarbeitern, "
                       f"{latest['year']}). Typisch für Handel und Holdings – sonst ungewöhnlich.",
                       "Geschäftsmodell erklären lassen (Handelsware, Subunternehmer, Durchleitung).", cite)
        elif per_head < 15_000:
            report.add("niedrig", "Plausibilität", "Sehr niedriger Umsatz je Mitarbeiter",
                       f"{m(per_head)} je Kopf ({latest['year']}). Löhne lassen sich damit kaum decken.",
                       "Zahlen beim Unternehmen bestätigen lassen.", cite)
    if latest["year"] < today.year - 2:
        report.add("mittel" if latest["year"] < today.year - 3 else "niedrig", "Bilanz",
                   f"Letzter veröffentlichter Abschluss ist von {latest['year']}",
                   "Kapitalgesellschaften müssen ihren Abschluss binnen zwölf Monaten offenlegen (§ 325 HGB). "
                   f"Laut {source} fehlen neuere Zahlen.",
                   "Aktuellen Jahresabschluss direkt beim Unternehmen anfordern.", cite)
