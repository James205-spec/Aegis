"""Nachgestellte Welt für die Querverbindungen der Firmenprüfung (tests/test_osint_trails.py).

Kranich Kühltransporte GmbH (HRB 40400, Bremen) – das Register nennt keine Website:
- Die Websuche „Kranich Kühltransporte Impressum“ liefert zuerst eine fremde Firma (Kranich Kühlmöbel, München),
  dann ein Firmenverzeichnis, dann die eigene Website. Übernommen wird nur die Seite, deren Impressum HRB 40400 nennt.
- Die eigene Website baut ihre Navigation knapp: Impressum nur über die Kontaktseite („Rechtliches“), in ISO-8859-1
  ohne Zeichensatz im Header, und ohne Anschrift. Die Anschrift steht nur in den strukturierten Daten (JSON-LD).
- Die E-Mail im Impressum gehört zu kranich-logistik-mail.example – dort steht die Kranich Holding GmbH an
  derselben Anschrift mit derselben Geschäftsführerin (verbundene Firma).
- Die Telefonnummer steht in einem Branchenportal auch bei der Möwe Express UG (gleiche Nummer, gleiche Anschrift).
- Das Lkw-Foto der Website findet die Rückwärtssuche bei der Eisvogel Transporte GmbH – Geschäftsführerin dort ist
  ebenfalls Lena Kranich.
"""
from __future__ import annotations

from urllib.parse import parse_qs, quote

import httpx

from . import osint_fixtures as fx
from . import osint_webfixtures as web

ID_KRANICH = "DE-HRB-F1103-40400"
fx.OPENREGISTER[ID_KRANICH] = {
    "company": fx._company(
        ID_KRANICH, "Kranich Kühltransporte GmbH", "Bremen", "40400",
        fx._address("Hafenkante 7", "28217", "Bremen", "2016-05-02"), "2016-05-02",
        "Temperaturgeführte Transporte von Lebensmitteln und Arzneimitteln.",
        representation=[fx._rep("Lena Kranich", "2016-05-02", city="Bremen", born="1983-04-14")]),
}
fx.PLACES.setdefault("hafenkante 7", (53.09540, 8.77010, "Hafenkante 7, 28217 Bremen, Deutschland", "warehouse"))

# Foto für die Rückwärtssuche
web.IMAGES["kranich-lkw.jpg"] = {"size": (980, 540), "sky": (170, 205, 230), "ground": (90, 100, 110), "draw": "lager"}
web.PROBE_SIZE[(980, 540)] = "kranich-lkw.jpg"
web.WEB_DETECTION["kranich-lkw.jpg"] = {
    "pagesWithMatchingImages": [{"url": "https://eisvogel-transporte.example/flotte", "pageTitle": "Unsere Flotte",
                                 "fullMatchingImages": [{"url": "https://eisvogel-transporte.example/img/lkw.jpg"}]}],
    "fullMatchingImages": [{"url": "https://eisvogel-transporte.example/img/lkw.jpg"}]}

JSONLD = ('<script type="application/ld+json">{"@context": "https://schema.org", "@graph": [{"@type": "WebSite", '
          '"name": "Kranich"}, {"@type": ["Organization", "MovingCompany"], "name": "Kranich Kühltransporte GmbH", '
          '"telephone": "+49 421 555 4040", "address": {"@type": "PostalAddress", "streetAddress": "Hafenkante 7", '
          '"postalCode": "28217", "addressLocality": "Bremen", "addressCountry": "DE"}, '
          '"geo": {"@type": "GeoCoordinates", "latitude": 53.0954, "longitude": 8.7701}}]}</script>')


def _page(title: str, body: str, head: str = "", charset: str = "utf-8") -> str:
    return (f'<!doctype html><html lang=de><head><meta charset="{charset}"><title>{title}</title>{head}</head>'
            f"<body>{body}</body></html>")


SITES: dict[str, dict[str, tuple[str, str]]] = {
    # host → Pfad → (HTML, Zeichensatz der Antwort)
    "kranich-kuehltransporte.example": {
        "/": (_page("Kranich – Kühltransporte aus Bremen", '<a href="/kontakt">Kontakt</a><h1>Frisch ans Ziel</h1>'
                    '<img src="/bilder/kranich-lkw.jpg" alt="Unsere Kühlflotte" width="980">', JSONLD), "utf-8"),
        "/kontakt": (_page("Kontakt", "<h1>Schreiben Sie uns</h1><p>Disposition rund um die Uhr.</p>"
                           '<a href="/rechtliches">Rechtliches</a>'), "utf-8"),
        "/rechtliches": (_page("Rechtliche Hinweise", "<h1>Rechtliche Hinweise</h1><p>Kranich Kühltransporte GmbH</p>"
                               "<p>Geschäftsführerin: Lena Kranich</p><p>Telefon: +49 421 555 4040</p>"
                               "<p>E-Mail: dispo@kranich-logistik-mail.example</p><p>Registergericht: Amtsgericht "
                               "Bremen, HRB 40400</p><p>Zufahrt für Lkw über die Überseestraße.</p>",
                               charset="iso-8859-1"), "latin-1"),
    },
    "kranich-kuehl.example": {
        "/": (_page("Kranich Kühlmöbel", '<h1>Kühltheken nach Maß</h1><a href="/impressum">Impressum</a>'), "utf-8"),
        "/impressum": (_page("Impressum", "<h1>Impressum</h1><p>Kranich Kühlmöbel GmbH<br>Leopoldstraße 90<br>80802 "
                             "München</p><p>Geschäftsführer: Anton Weiß</p><p>Amtsgericht München HRB 77777</p>"), "utf-8"),
    },
    "kranich-logistik-mail.example": {
        "/": (_page("Kranich Gruppe", '<h1>Kranich Gruppe</h1><a href="/impressum">Impressum</a>'), "utf-8"),
        "/impressum": (_page("Impressum", "<h1>Impressum</h1><p>Kranich Holding GmbH<br>Hafenkante 7<br>28217 Bremen"
                             "</p><p>Geschäftsführerin: Lena Kranich</p><p>Amtsgericht Bremen, HRB 40100</p>"
                             "<p>E-Mail: info@kranich-logistik-mail.example</p>"), "utf-8"),
    },
    "eisvogel-transporte.example": {
        "/": (_page("Eisvogel Transporte", '<h1>Eisvogel</h1><a href="/impressum">Impressum</a>'), "utf-8"),
        "/impressum": (_page("Impressum", "<h1>Impressum</h1><p>Eisvogel Transporte GmbH<br>Am Wall 3<br>28195 Bremen"
                             "</p><p>Geschäftsführerin: Lena Kranich</p><p>Amtsgericht Bremen, HRB 50500</p>"
                             "<p>Telefon: +49 421 777 1000</p>"), "utf-8"),
    },
    "branchen-nord.example": {
        "/": (_page("Branchen Nord", '<h1>Branchen Nord</h1><a href="/impressum">Impressum</a>'), "utf-8"),
        "/impressum": (_page("Impressum", "<h1>Impressum</h1><p>Branchen Nord Verlag GmbH<br>Domshof 1<br>28195 Bremen"
                             "</p><p>Amtsgericht Bremen, HRB 11111</p>"), "utf-8"),
        "/firma/moewe-express": (_page("Möwe Express – Branchen Nord", "<h1>Kurierdienste in Bremen</h1>"
                                       "<div><p>Möwe Express UG (haftungsbeschränkt)</p><p>Hafenkante 7</p>"
                                       "<p>28217 Bremen</p><p>Tel. +49 421 555 4040</p></div>"), "utf-8"),
    },
    "weser-bote.example": {
        "/wirtschaft/kuehlkette": (_page("Kühlkette im Hafen – Weser-Bote", "<h1>Kühlkette im Hafen</h1><p>Die Kranich "
                                         "Kühltransporte GmbH aus Bremen erweitert ihre Flotte um zwölf Fahrzeuge.</p>"),
                                   "utf-8"),
    },
}

SEARCHES: list[str] = []


def _hit(url: str, title: str, text: str) -> str:
    return (f'<div class="result"><h2><a class="result__a" href="//duckduckgo.com/l/?uddg={quote(url, safe="")}">'
            f'{title}</a></h2><a class="result__snippet" href="#">{text}</a></div>')


RESULTS = {
    '"Kranich Kühltransporte" Impressum Bremen': [
        ("https://kranich-kuehl.example/impressum", "Impressum – Kranich Kühlmöbel", "Kranich Kühlmöbel GmbH, München"),
        ("https://www.northdata.de/Kranich+K%C3%BChltransporte+GmbH,+Bremen", "Kranich Kühltransporte GmbH, Bremen – North Data",
         "Registerdaten, Bilanzen"),
        ("https://www.linkedin.com/company/kranich-kuehltransporte", "Kranich Kühltransporte | LinkedIn", "Folgen Sie uns"),
        ("https://kranich-kuehltransporte.example/rechtliches", "Rechtliche Hinweise – Kranich", "Kranich Kühltransporte GmbH"),
    ],
    '"+49 421 555 4040"': [
        ("https://www.dasoertliche.de/?tel=4215554040", "Telefonbuch", "+49 421 555 4040"),
        ("https://branchen-nord.example/firma/moewe-express", "Möwe Express – Branchen Nord", "Kurierdienste in Bremen"),
    ],
    '"Hafenkante 7" "28217"': [
        ("https://branchen-nord.example/firma/moewe-express", "Möwe Express – Branchen Nord", "Hafenkante 7, 28217 Bremen"),
    ],
    '"Kranich Kühltransporte" Bremen': [
        ("https://weser-bote.example/wirtschaft/kuehlkette", "Kühlkette im Hafen – Weser-Bote",
         "Die Kranich Kühltransporte GmbH aus Bremen erweitert ihre Flotte"),
    ],
}


def handle(request: httpx.Request) -> httpx.Response | None:
    host = request.url.host.removeprefix("www.")
    if request.url.host == "html.duckduckgo.com":
        query = (parse_qs(request.url.query.decode()).get("q") or [""])[0]
        if "kranich" not in query.lower() and "555 4040" not in query and "hafenkante" not in query.lower():
            return None
        SEARCHES.append(query)
        body = "".join(_hit(*hit) for hit in RESULTS.get(query, []))
        return httpx.Response(200, html=f"<html><body>{body}</body></html>")
    pages = SITES.get(host)
    if pages is None:
        return None
    if request.url.scheme == "http":
        return httpx.Response(301, headers={"Location": f"https://{request.url.host}/"})
    path = request.url.path.rstrip("/") or "/"
    name = path.rsplit("/", 1)[-1]
    if path.startswith("/bilder/") and name in web.IMAGES:
        data, mime = web.image(name)
        return httpx.Response(200, content=data, headers={"Content-Type": mime})
    if path not in pages:
        return httpx.Response(404, text="Not Found")
    html, charset = pages[path]
    if charset == "latin-1":  # Zeichensatz nur im <meta>, nicht im Header
        return httpx.Response(200, content=html.encode("latin-1"), headers={"Content-Type": "text/html"})
    return httpx.Response(200, html=html)
