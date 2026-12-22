"""Links, mit denen Menschen etwas anfangen können.

Viele Fundstellen sind Schnittstellen-Adressen (JSON von GLEIF, DNS über HTTPS, Jobbörse-API …). Im Bericht nützen
sie niemandem: Ein Klick zeigt Rohdaten oder eine Fehlermeldung. ``human(source)`` liefert stattdessen die Seite, auf
der man dieselbe Angabe selbst nachsehen kann – oder "" wenn es keine gibt (dann springt die Belegmarke ins
Quellenverzeichnis). ``follow_up(case)`` stellt die Links zum Weiterrecherchieren zusammen.
"""
from __future__ import annotations

import re
from urllib.parse import parse_qs, quote, quote_plus, urlparse

# Schnittstellen ohne Seite für Menschen (die Funde daraus sind im Bericht selbst verlinkt)
_NO_PAGE = ("api.gdeltproject.org", "overpass", "nominatim.openstreetmap.org", "tile.openstreetmap.org")


def _host(url: str) -> str:
    return (urlparse(url).hostname or "").lower().removeprefix("www.")


def _name_from_title(title: str) -> str:
    match = re.search(r"[„\"]([^“\"]+)[“\"]", title or "")
    if match:
        return match.group(1)
    match = re.match(r"^(?:Registerauszug|LEI-Datensatz|Wikidata:)\s+(.+?)(?:\s+\(|$)", title or "")
    return match.group(1) if match else ""


def human(source: dict) -> str:
    """Die für Menschen lesbare Seite zu einer Fundstelle (oder "")."""
    url = str(source.get("url") or "")
    kind = source.get("source") or ""
    title = str(source.get("title") or "")
    if not url:
        return ""
    if url.startswith("websearch://"):
        query = parse_qs(urlparse(url).query).get("q", [""])[0]
        return f"https://duckduckgo.com/?q={quote_plus(query)}" if query else ""
    if not url.startswith(("http://", "https://")):
        return ""
    host = _host(url)
    if any(part in host for part in _NO_PAGE) or "/wms" in url.lower() or "service=wms" in url.lower():
        return ""
    query = parse_qs(urlparse(url).query)
    if host == "dns.google" and "/resolve" in url:
        name, rr = query.get("name", [""])[0], query.get("type", ["A"])[0]
        return f"https://dns.google/query?name={quote(name)}&rr_type={quote(rr)}" if name else ""
    if host == "api.gleif.org":
        name = _name_from_title(title) or query.get("filter[fulltext]", [""])[0]
        return f"https://search.gleif.org/#/search/simpleSearch={quote(name)}" if name else "https://search.gleif.org/"
    if host == "rest.arbeitsagentur.de":
        who = query.get("arbeitgeber", [""])[0] or query.get("was", [""])[0]
        return f"https://www.arbeitsagentur.de/jobsuche/suche?angebotsart=1&was={quote(who)}" if who else \
            "https://www.arbeitsagentur.de/jobsuche/"
    if kind == "rdap" or host.startswith("rdap.") or "/rdap/" in url:
        target = url.rstrip("/").rsplit("/", 1)[-1]
        return f"https://lookup.icann.org/de/lookup?name={quote(target)}" if "." in target else ""
    if host == "api.openregister.de":
        name = _name_from_title(title)
        if "/person/" in url or not name:
            return ""  # Personen nie über Firmendatenbanken verlinken
        return f"https://www.northdata.de/{quote_plus(name)}"
    if host.startswith("api.") and kind not in ("web", "websearch", "news", "openalex", "panoramax", "mapillary"):
        return ""
    return url


def with_links(sources: list[dict]) -> list[dict]:
    return [{**s, "link": human(s)} for s in sources or []]


def maps_link(address: str = "", lat: float | None = None, lon: float | None = None) -> str:
    if lat is not None and lon is not None:
        return f"https://www.openstreetmap.org/?mlat={lat:.5f}&mlon={lon:.5f}#map=18/{lat:.5f}/{lon:.5f}"
    return f"https://www.openstreetmap.org/search?query={quote_plus(address)}" if address else ""


def follow_up(case: dict) -> list[dict]:
    """Links zum Weiterrecherchieren: zuerst, was die Recherche selbst gefunden hat, dann geprüfte Nachschlagewerke.

    Jeder Eintrag: label, url, why. Bei Personen keine Personensuchmaschinen und keine sozialen Netzwerke."""
    result = case.get("result") or {}
    sections = result.get("sections") or {}
    person = case.get("kind") == "personcheck"
    target = case.get("target") or ""
    out: list[dict] = []
    seen: set[str] = set()

    def add(label: str, url: str, why: str) -> None:
        if url and url not in seen and url.startswith(("http://", "https://")):
            seen.add(url)
            out.append({"label": label, "url": url, "why": why})

    imp = sections.get("imprint") or {}
    web = sections.get("web") or {}
    home = web.get("final_url") or web.get("url") or ""
    domain = (sections.get("dns") or {}).get("domain") or (case.get("kind") == "domain" and target) or ""
    if not domain and home:
        domain = _host(home)
    if home or domain:
        add("Website", home or f"https://{domain}/", "Startseite der Firma")
    if imp.get("url"):
        add("Impressum", imp["url"], "Pflichtangaben: Firma, Vertretung, Register, Anschrift")
    reg = sections.get("register") or {}
    name = reg.get("name") or (sections.get("company") or {}).get("name") or ("" if person else target)
    site = sections.get("site") or {}
    hq = site.get("hq") or {}
    lat, lon = hq.get("lat", site.get("lat")), hq.get("lon", site.get("lon"))
    if site.get("found") and lat is not None and lon is not None:
        add("Firmensitz auf der Karte", maps_link(lat=float(lat), lon=float(lon)),
            " ".join(str(site.get("address") or "").split()))
    elif reg.get("address"):
        add("Anschrift auf der Karte", maps_link(reg["address"]), reg["address"])
    if not person and name:
        add("Unternehmensdaten bei North Data", f"https://www.northdata.de/{quote_plus(name)}",
            "Registerbekanntmachungen, Netzwerk, Kennzahlen")
        add("Bekanntmachungen im Unternehmensregister",
            "https://www.unternehmensregister.de/ureg/", f"Suche nach „{name}“: Jahresabschlüsse und Bekanntmachungen")
        add("LEI-Register (GLEIF)", f"https://search.gleif.org/#/search/simpleSearch={quote(name)}",
            "Rechtsträger, Mutter- und Tochtergesellschaften")
        add("EU-Ausschreibungen (TED)", f"https://ted.europa.eu/de/search/result?search-scope=ALL&FT={quote_plus(name)}",
            "Öffentliche Aufträge und Zuschläge")
        add("Stellenanzeigen (Bundesagentur für Arbeit)",
            f"https://www.arbeitsagentur.de/jobsuche/suche?angebotsart=1&was={quote(name)}", "Wachstum und Standorte")
    if domain and not person:
        add("Frühere Fassungen der Website (Wayback Machine)", f"https://web.archive.org/web/*/{domain}",
            "Was früher auf der Website stand")
        add("Zertifikate und Subdomains (crt.sh)", f"https://crt.sh/?q=%25.{quote(domain)}", "Dienste und Systeme der Firma")
        add("Domain-Registrierung (ICANN)", f"https://lookup.icann.org/de/lookup?name={quote(domain)}",
            "Registrar, Anlagedatum, Laufzeit")
    # Gefundene Seiten der Recherche (KI-Ermittler und Querverbindungen)
    for fact in ((sections.get("scout") or {}).get("facts") or [])[:12]:
        add(fact.get("title") or fact.get("host") or "Fundstelle", fact.get("url") or "",
            " · ".join(x for x in (fact.get("kind_label") or "Fund", fact.get("relation_label") or "") if x))
    for mention in ((sections.get("trails") or {}).get("mentions") or [])[:8]:
        add(mention.get("title") or mention.get("host") or "Fundstelle", mention.get("url") or "",
            f"nennt {mention.get('anchor') or target}")
    if person:
        area = ((sections.get("scout") or {}).get("area") or {})
        for authority in [a for a in area.get("authorities") or [] if a.get("named") and a.get("host")][:6]:
            add(authority["name"], f"https://{authority['host']}/", f"{authority.get('kind', 'Behörde')} im Umkreis "
                                                                     f"({authority.get('km', 0):g} km) – nennt den Namen")
        add("Websuche nach dem genauen Namen", f"https://duckduckgo.com/?q={quote_plus(chr(34) + target + chr(34))}",
            "Selbst nachsehen, was die Suche heute findet")
    return out
