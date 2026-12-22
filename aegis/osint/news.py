"""Presse: weltweite Online-Nachrichten über GDELT – Berichtsvolumen und mögliche Negativmeldungen."""
from __future__ import annotations

import asyncio
import datetime as dt
from urllib.parse import quote, urlencode

from . import names
from .net import OsintHttp, SourceError
from .report import Report

API = "https://api.gdeltproject.org/api/v2/doc/doc"
ADVERSE = {
    "Insolvenz": ("insolvenz", "insolvent", "pleite", "zahlungsunfähig", "bankruptcy", "insolvency", "chapter 11"),
    "Betrug": ("betrug", "betrüger", "fraud", "scam", "veruntreu", "embezzle"),
    "Ermittlungen": ("razzia", "durchsuchung", "ermittlung", "staatsanwalt", "anklage", "festnahme", "raid",
                     "investigation", "prosecutor", "indicted", "charged", "arrest"),
    "Geldwäsche & Korruption": ("geldwäsche", "korruption", "bestechung", "schmiergeld", "money laundering",
                                "corruption", "bribery", "bribe"),
    "Sanktionen": ("sanktion", "sanction", "embargo"),
    "Klagen & Bußgelder": ("klage", "verklagt", "bußgeld", "strafe", "urteil", "lawsuit", "sued", "fine", "penalty"),
    "Datenschutz & Cyber": ("datenleck", "datenpanne", "hackerangriff", "cyberangriff", "ransomware", "data breach",
                            "cyberattack", "hacked"),
    "Rückruf": ("rückruf", "recall"),
}
# Für die Suchanfrage nur die aussagekräftigsten Begriffe – GDELT begrenzt die Länge einer Anfrage.
QUERY_TERMS = ("insolvenz", "pleite", "betrug", "razzia", "staatsanwalt", "geldwäsche", "korruption", "sanktion",
               "bankruptcy", "insolvency", "fraud", "lawsuit", "indicted", "sanctions", "\"money laundering\"",
               "\"data breach\"")


def search_phrase(name: str) -> str:
    """Rechtsform weglassen („Polarstern Logistik GmbH“ → „Polarstern Logistik“), sonst zu wenige Treffer."""
    core = " ".join(w for w in name.split() if names.tokens(w) and names.tokens(w)[0] not in names.LEGAL_FORMS)
    phrase = core if len(core) >= 5 else name
    return phrase.replace('"', "").strip()


def classify(title: str) -> list[str]:
    lower = title.lower()
    return [label for label, words in ADVERSE.items() if any(word in lower for word in words)]


def _date(seen: str) -> str:
    try:
        return dt.datetime.strptime(seen[:15], "%Y%m%dT%H%M%S").strftime("%Y-%m-%d")
    except ValueError:
        return seen[:10]


async def _query(http: OsintHttp, params: dict) -> tuple[dict, str]:
    url = f"{API}?{urlencode(params)}"
    try:
        data = await http.json("news", url, timeout=30)
    except SourceError as exc:
        if "keine gültigen Daten" in str(exc):  # GDELT antwortet bei Fehlern mit Klartext
            raise SourceError("GDELT hat die Suchanfrage abgelehnt (Begriff zu kurz oder zu allgemein).") from exc
        raise
    return (data if isinstance(data, dict) else {}), url


async def investigate(http: OsintHttp, name: str, report: Report, months: int = 3) -> None:
    phrase = search_phrase(name)
    quoted = f'"{phrase}"' if " " in phrase else phrase
    timespan = f"{months}months"
    adverse_terms = " OR ".join(QUERY_TERMS)
    (articles, list_url), (adverse, adverse_url), (volume, _) = await asyncio.gather(
        _query(http, {"query": quoted, "mode": "artlist", "maxrecords": 50, "format": "json", "timespan": timespan,
                      "sort": "datedesc"}),
        _query(http, {"query": f"{quoted} ({adverse_terms})", "mode": "artlist", "maxrecords": 25, "format": "json",
                      "timespan": timespan, "sort": "datedesc"}),
        _query(http, {"query": quoted, "mode": "timelinevolraw", "format": "json", "timespan": "12months"}),
    )
    items = []
    for article in (articles.get("articles") or []) + (adverse.get("articles") or []):
        url = article.get("url", "")
        if not url.startswith("http") or any(i["url"] == url for i in items):
            continue
        title = (article.get("title") or "").strip()
        items.append({"title": title, "url": url, "domain": article.get("domain", ""),
                      "date": _date(article.get("seendate", "")), "language": article.get("language", ""),
                      "country": article.get("sourcecountry", ""), "flags": classify(title)})
    items.sort(key=lambda a: a["date"], reverse=True)
    flagged = [a for a in items if a["flags"]]
    report.sections["news"] = {"query": phrase, "months": months, "articles": items[:40], "total": len(items),
                               "flagged": len(flagged)}
    search_cite = report.cite("news", f"GDELT-Pressesuche „{phrase}“ ({months} Monate)", list_url)
    report.fact(f"Presseartikel ({months} Monate)", len(items), search_cite)

    months_count: dict[str, int] = {}
    for series in volume.get("timeline") or []:
        for point in series.get("data") or []:
            stamp = str(point.get("date", ""))
            if len(stamp) >= 6:
                label = f"{stamp[4:6]}/{stamp[:4]}"
                months_count[label] = months_count.get(label, 0) + int(point.get("value") or 0)
    if months_count:
        ordered = sorted(months_count.items(), key=lambda kv: (kv[0][3:], kv[0][:2]))
        report.timeline = {"title": f"Presseberichte je Monat über „{phrase}“", "unit": "Artikel",
                           "points": [{"label": k, "value": v} for k, v in ordered]}

    if flagged:
        topics: dict[str, int] = {}
        for article in flagged:
            for flag in article["flags"]:
                topics[flag] = topics.get(flag, 0) + 1
        cites = [report.cite("news", f"{a['title'][:120]} ({a['domain']}, {a['date']})", a["url"]) for a in flagged[:4]]
        report.add("mittel", "Presse", f"{len(flagged)} mögliche Negativmeldungen",
                   "Themen: " + ", ".join(f"{t} ({n})" for t, n in sorted(topics.items(), key=lambda kv: -kv[1]))
                   + f". Beispiel: „{flagged[0]['title'][:140]}“.",
                   "Artikel lesen und prüfen, ob wirklich dieses Unternehmen gemeint ist (Namensgleichheit).", cites)
    elif items:
        report.add("ok", "Presse", "Keine Negativmeldungen gefunden",
                   f"{len(items)} Artikel aus den letzten {months} Monaten ohne Hinweise auf Insolvenz, Betrug, "
                   "Ermittlungen oder Sanktionen.", cite=report.cite("news", "GDELT-Suche nach Negativmeldungen",
                                                                     adverse_url))
    else:
        report.add("info", "Presse", "Keine Presseberichte gefunden",
                   f"GDELT kennt aus den letzten {months} Monaten keine Artikel zu „{phrase}“.", cite=search_cite)


def manual_links(name: str, country: str = "") -> list[dict]:
    """Register, die keine freie Schnittstelle anbieten oder automatisierte Abfragen untersagen – zum
    manuellen Nachschlagen. Ægis ruft sie bewusst nicht selbst ab."""
    q = quote(name)
    links = [
        {"label": "GLEIF-Suche", "url": f"https://search.gleif.org/#/search/simpleSearch={q}"},
        {"label": "OpenCorporates", "url": f"https://opencorporates.com/companies?q={q}"},
        {"label": "EU-Sanktionskarte", "url": "https://www.sanctionsmap.eu/"},
    ]
    if not country or country.upper() == "DE":
        links[:0] = [
            {"label": "Handelsregister (Registerportal der Länder)", "url": "https://www.handelsregister.de/"},
            {"label": "Unternehmensregister", "url": "https://www.unternehmensregister.de/"},
            {"label": "Insolvenzbekanntmachungen", "url": "https://neu.insolvenzbekanntmachungen.de/"},
        ]
    return links
