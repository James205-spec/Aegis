"""Regionalpresse rund um den Wohnort: Auf dem Dorf steht vieles nur in der Lokalzeitung.

Ægis kennt je Bundesland die großen Regional- und Lokalzeitungen (Administratoren ergänzen weitere unter
Einstellungen → OSINT). Gesucht wird
- über GDELT gezielt in diesen Zeitungen nach dem vollen Namen (aktuelle Artikel) und nach Nachname plus Ort
  (Vereinsleben, Gemeinderat, Familienbetrieb – als Hinweis, „Bezug unbestätigt“),
- über den eingestellten Suchdienst mit ``site:``-Filter auch im Archiv der Zeitungen.
Abgerufen werden nur frei zugängliche Artikelseiten; Bezahlschranken werden nicht umgangen.
"""
from __future__ import annotations

import time
from urllib.parse import urlparse

from . import names, news
from .net import OsintHttp, Request, SourceError

REGIONAL: dict[str, list[tuple[str, str]]] = {
    "Schleswig-Holstein": [("sh:z (Schleswig-Holsteinischer Zeitungsverlag)", "shz.de"),
                           ("Kieler Nachrichten", "kn-online.de"), ("Lübecker Nachrichten", "ln-online.de"),
                           ("Flensborg Avis", "fla.de"), ("Dithmarscher Landeszeitung", "boyens-medien.de"),
                           ("NDR Schleswig-Holstein", "ndr.de")],
    "Hamburg": [("Hamburger Abendblatt", "abendblatt.de"), ("Hamburger Morgenpost", "mopo.de"), ("NDR", "ndr.de")],
    "Niedersachsen": [("Hannoversche Allgemeine", "haz.de"), ("Neue Osnabrücker Zeitung", "noz.de"),
                      ("Nordwest-Zeitung", "nwzonline.de"), ("Kreiszeitung", "kreiszeitung.de"),
                      ("Göttinger Tageblatt", "goettinger-tageblatt.de"), ("Cellesche Zeitung", "cellesche-zeitung.de"),
                      ("Ostfriesen-Zeitung", "oz-online.de"), ("NDR Niedersachsen", "ndr.de")],
    "Bremen": [("Weser-Kurier", "weser-kurier.de"), ("buten un binnen", "butenunbinnen.de")],
    "Mecklenburg-Vorpommern": [("Schweriner Volkszeitung", "svz.de"), ("Nordkurier", "nordkurier.de"),
                               ("Ostsee-Zeitung", "ostsee-zeitung.de"), ("NDR Mecklenburg-Vorpommern", "ndr.de")],
    "Brandenburg": [("Märkische Allgemeine", "maz-online.de"), ("Märkische Oderzeitung", "moz.de"),
                    ("Lausitzer Rundschau", "lr-online.de"), ("rbb24", "rbb24.de")],
    "Berlin": [("Tagesspiegel", "tagesspiegel.de"), ("Berliner Morgenpost", "morgenpost.de"),
               ("Berliner Zeitung", "berliner-zeitung.de"), ("rbb24", "rbb24.de")],
    "Sachsen-Anhalt": [("Mitteldeutsche Zeitung", "mz.de"), ("Volksstimme", "volksstimme.de"), ("MDR", "mdr.de")],
    "Sachsen": [("Leipziger Volkszeitung", "lvz.de"), ("Freie Presse", "freiepresse.de"),
                ("Sächsische Zeitung", "saechsische.de"), ("MDR Sachsen", "mdr.de")],
    "Thüringen": [("Thüringer Allgemeine", "thueringer-allgemeine.de"), ("Ostthüringer Zeitung", "otz.de"),
                  ("Freies Wort", "insuedthueringen.de"), ("MDR Thüringen", "mdr.de")],
    "Nordrhein-Westfalen": [("WAZ", "waz.de"), ("Rheinische Post", "rp-online.de"),
                            ("Kölner Stadt-Anzeiger", "ksta.de"), ("Westfälische Nachrichten", "wn.de"),
                            ("Neue Westfälische", "nw.de"), ("Westfälischer Anzeiger", "wa.de"),
                            ("Westfalen-Blatt", "westfalen-blatt.de"), ("Aachener Zeitung", "aachener-zeitung.de"),
                            ("General-Anzeiger Bonn", "ga.de"), ("Lokalkompass", "lokalkompass.de"),
                            ("WDR", "wdr.de")],
    "Hessen": [("Frankfurter Rundschau", "fr.de"), ("HNA", "hna.de"), ("Offenbach-Post", "op-online.de"),
               ("Frankfurter Neue Presse", "fnp.de"), ("Gießener Allgemeine", "giessener-allgemeine.de"),
               ("Osthessen News", "osthessen-news.de"), ("hessenschau", "hessenschau.de")],
    "Rheinland-Pfalz": [("Die Rheinpfalz", "rheinpfalz.de"), ("Trierischer Volksfreund", "volksfreund.de"),
                        ("Rhein-Zeitung", "rhein-zeitung.de"), ("Allgemeine Zeitung", "allgemeine-zeitung.de"),
                        ("SWR Rheinland-Pfalz", "swr.de")],
    "Saarland": [("Saarbrücker Zeitung", "saarbruecker-zeitung.de"), ("SR", "sr.de")],
    "Baden-Württemberg": [("Stuttgarter Zeitung", "stuttgarter-zeitung.de"), ("Südwest Presse", "swp.de"),
                          ("Badische Zeitung", "badische-zeitung.de"), ("Schwäbische Zeitung", "schwaebische.de"),
                          ("Rhein-Neckar-Zeitung", "rnz.de"), ("Mannheimer Morgen", "mannheimer-morgen.de"),
                          ("Südkurier", "suedkurier.de"), ("Badische Neueste Nachrichten", "bnn.de"),
                          ("SWR Baden-Württemberg", "swr.de")],
    "Bayern": [("Münchner Merkur", "merkur.de"), ("Süddeutsche Zeitung", "sueddeutsche.de"),
               ("Nordbayern / Nürnberger Nachrichten", "nordbayern.de"), ("Main-Post", "mainpost.de"),
               ("Augsburger Allgemeine", "augsburger-allgemeine.de"), ("Passauer Neue Presse", "pnp.de"),
               ("Mittelbayerische", "mittelbayerische.de"), ("Donaukurier", "donaukurier.de"),
               ("idowa", "idowa.de"), ("inFranken", "infranken.de"), ("Frankenpost", "frankenpost.de"),
               ("BR24", "br.de")],
}
MAX_DOMAINS = 7  # GDELT begrenzt die Länge einer Anfrage


def custom_papers(raw: str) -> list[tuple[str, str, str]]:
    """Zeilen „Bundesland: domain.de“ oder nur „domain.de“ → (Bundesland, Name, Domain)."""
    out = []
    for line in (raw or "").replace(",", "\n").splitlines():
        line = line.strip()
        if not line:
            continue
        state, _, domain = line.rpartition(":") if ":" in line else ("", "", line)
        domain = domain.strip().lower().removeprefix("https://").removeprefix("http://").removeprefix("www.").strip("/")
        if "." in domain and " " not in domain and len(domain) <= 80:
            out.append((state.strip(), domain, domain))
    return out


def papers_for(core, state: str) -> list[dict]:
    listed = [{"name": n, "domain": d} for n, d in REGIONAL.get(state or "", [])]
    for wanted, name, domain in custom_papers(core.get("osint_regional_press") if core else ""):
        if (not wanted or names.key(wanted) == names.key(state or "")) and domain not in [p["domain"] for p in listed]:
            listed.insert(0, {"name": name, "domain": domain})
    return listed


def is_paper(url: str, papers: list[dict]) -> dict | None:
    host = (urlparse(url).hostname or "").lower().removeprefix("www.")
    return next((p for p in papers if host == p["domain"] or host.endswith("." + p["domain"])), None)


async def gdelt(http: OsintHttp, query: str, papers: list[dict], months: int = 3) -> tuple[list[dict], str]:
    domains = " OR ".join(f"domain:{p['domain']}" for p in papers[:MAX_DOMAINS])
    data, url = await news._query(http, {"query": f"{query} ({domains})" if domains else query, "mode": "artlist",
                                         "maxrecords": 25, "format": "json", "timespan": f"{months}months",
                                         "sort": "datedesc"})
    out = []
    for item in data.get("articles") or []:
        link = str(item.get("url") or "")
        paper = is_paper(link, papers)
        if not link.startswith("http") or not paper or any(a["url"] == link for a in out):
            continue
        title = str(item.get("title") or "").strip()
        out.append({"title": title[:240], "url": link, "domain": str(item.get("domain") or paper["domain"]),
                    "paper": paper["name"], "date": news._date(str(item.get("seendate") or "")),
                    "flags": news.classify(title), "snippet": ""})
    return out, url


async def archive(core, http: OsintHttp, query: str, papers: list[dict]) -> list[dict]:
    """Archivsuche über den eingestellten Suchdienst mit site:-Filter."""
    from ..agent.web import SearchError, search_ready, search_web

    if not http.enabled("websearch") or search_ready(core) or not papers:
        return []
    sites = " OR ".join(f"site:{p['domain']}" for p in papers[:MAX_DOMAINS])
    full = f"{query} ({sites})"
    started = time.monotonic()
    try:
        hits = await search_web(core, full, 10)
        http.requests.append(Request("websearch", f"{core.get('search_provider')}: {full}", 200,
                                     round((time.monotonic() - started) * 1000)))
    except SearchError as exc:
        http.requests.append(Request("websearch", f"{core.get('search_provider')}: {full}", None,
                                     round((time.monotonic() - started) * 1000), str(exc)[:80]))
        return []
    out = []
    for hit in hits:
        paper = is_paper(hit["url"], papers)
        if paper and not any(a["url"] == hit["url"] for a in out):
            out.append({"title": hit["title"][:240], "url": hit["url"], "domain": paper["domain"], "paper": paper["name"],
                        "date": "", "flags": news.classify(hit["title"]), "snippet": hit["snippet"][:400]})
    return out


async def verify(http: OsintHttp, article: dict) -> str:
    """Frei zugänglichen Artikeltext laden (für die Textstelle). Bezahlschranken bleiben, wie sie sind."""
    from . import webintel

    try:
        response = await http.get("web", article["url"], allow_any_public=True, max_redirects=3, timeout=15)
    except SourceError:
        return ""
    if "html" not in response.headers.get("content-type", "html"):
        return ""
    return webintel.parse_html(response.text[:webintel.MAX_HTML]).text()
