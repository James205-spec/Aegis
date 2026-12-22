"""Nachgestellte Firmen-Websites (Impressum, Profile, Bilder), TED und Google Cloud Vision für die Tests.

Firmen:
- Polarstern Logistik (polarstern-logistik.example): Impressum nennt eine ausgeschiedene Geschäftsführerin, das
  „Teamfoto“ stammt von Bildagenturen, das Lagerfoto wurde laut GPS in München aufgenommen, ISO-Siegel; in TED ein
  Zuschlag vor der Gründung und ein Auftrag weit über dem Umsatz, dazu ein gleichnamiger Bieter in Wien.
- Nordlicht (nordlicht.example): stimmig – Impressum wie im Register, Werkstattfoto aus Kiel, ein TED-Auftrag.
- Aurum (aurum.example): c/o-Impressum, Platzhalter-Links aus einer Website-Vorlage, Profil mit fremdem Namen,
  Teamfoto mit Getty-Copyright, Büro von Adobe Stock.
- Nordwind Bremen (nordwind-bremen.example): Impressum in Fließtext – die Anschrift liest erst die KI.
- polarstern-logistik-shop.example: gibt sich als Polarstern aus, nennt aber eine fremde Registernummer.
"""
from __future__ import annotations

import base64
import io
import json
from functools import lru_cache

import httpx

GOOGLE_KEY = "test-vision-key"


# --- Bilder --------------------------------------------------------------------------------------
def _gps(lat: float, lon: float) -> dict:
    def dms(value: float) -> tuple:
        value = abs(value)
        degrees = int(value)
        minutes = int((value - degrees) * 60)
        seconds = round(((value - degrees) * 60 - minutes) * 60, 2)
        return (float(degrees), float(minutes), float(seconds))
    return {1: "N" if lat >= 0 else "S", 2: dms(lat), 3: "E" if lon >= 0 else "W", 4: dms(lon)}


@lru_cache(maxsize=None)
def image(name: str) -> tuple[bytes, str]:
    """Erzeugt die Testbilder (einfache Zeichnungen, damit die Screenshots etwas zeigen)."""
    from PIL import Image, ImageDraw

    spec = IMAGES[name]
    w, h = spec["size"]
    img = Image.new("RGB", (w, h), spec["sky"])
    d = ImageDraw.Draw(img)
    for y in range(h):  # sanfter Verlauf
        t = y / h
        top, bottom = spec["sky"], spec["ground"]
        d.line([(0, y), (w, y)], fill=tuple(int(top[i] + (bottom[i] - top[i]) * t) for i in range(3)))
    kind = spec["draw"]
    if kind == "lager":
        d.rectangle([w * .08, h * .38, w * .92, h * .86], fill=(214, 220, 228), outline=(120, 130, 140), width=4)
        for i in range(7):
            x = w * (.12 + i * .115)
            d.rectangle([x, h * .58, x + w * .08, h * .86], fill=(70, 96, 128))
        d.polygon([(w * .06, h * .40), (w * .5, h * .24), (w * .94, h * .40)], fill=(160, 170, 182))
        d.text((w * .38, h * .44), "POLARSTERN", fill=(30, 60, 110))
    elif kind == "team":
        d.rectangle([0, h * .72, w, h], fill=(120, 92, 64))
        for i, color in enumerate([(220, 180, 150), (190, 140, 110), (235, 200, 170), (170, 120, 90), (210, 170, 140)]):
            x = w * (.14 + i * .17)
            d.ellipse([x - 38, h * .30, x + 38, h * .30 + 76], fill=color)
            d.rounded_rectangle([x - 60, h * .30 + 82, x + 60, h * .80], 30, fill=[(40, 60, 90), (80, 80, 80),
                                                                             (30, 90, 120), (90, 50, 60),
                                                                             (50, 70, 50)][i])
    elif kind == "zertifikat":
        d.rectangle([w * .06, h * .05, w * .94, h * .95], fill=(252, 250, 240), outline=(170, 140, 60), width=8)
        d.text((w * .22, h * .14), "ZERTIFIKAT", fill=(120, 90, 20))
        d.text((w * .22, h * .22), "ISO 9001:2015", fill=(40, 40, 40))
        d.ellipse([w * .36, h * .62, w * .64, h * .82], outline=(30, 90, 160), width=10)
        d.text((w * .44, h * .70), "TÜV", fill=(30, 90, 160))
    elif kind == "werkstatt":
        for i in range(9):
            d.rectangle([w * .05, h * (.45 + i * .055), w * .95, h * (.45 + i * .055) + h * .045],
                        fill=(196 - i * 6, 150 - i * 5, 98 - i * 4))
        d.rectangle([w * .62, h * .18, w * .82, h * .44], fill=(90, 70, 50))
    elif kind == "buero":
        for i in range(4):
            d.rectangle([w * (.06 + i * .23), h * .12, w * (.24 + i * .23), h * .58], fill=(200, 225, 245),
                        outline=(240, 240, 240), width=6)
        d.rectangle([w * .1, h * .66, w * .9, h * .74], fill=(240, 240, 236))
    buffer = io.BytesIO()
    exif = Image.Exif()
    for tag, value in (spec.get("exif") or {}).items():
        exif[tag] = value
    if spec.get("gps"):
        exif.get_ifd(0x8825).update(_gps(*spec["gps"]))
    fmt = "PNG" if name.endswith(".png") else "JPEG"
    if fmt == "JPEG":
        img.save(buffer, fmt, quality=88, exif=exif)
    else:
        img.save(buffer, fmt)
    return buffer.getvalue(), "image/png" if fmt == "PNG" else "image/jpeg"


IMAGES = {
    "hafen-lager.jpg": {"size": (1200, 700), "sky": (150, 190, 225), "ground": (110, 120, 130), "draw": "lager",
                        "gps": (48.1374, 11.5755), "exif": {0x010F: "Canon", 0x0110: "Canon EOS R6"}},
    "team.jpg": {"size": (900, 600), "sky": (236, 238, 242), "ground": (205, 210, 218), "draw": "team"},
    "zertifikat.png": {"size": (600, 840), "sky": (240, 236, 222), "ground": (230, 224, 206), "draw": "zertifikat"},
    "werkstatt.jpg": {"size": (1000, 560), "sky": (230, 214, 190), "ground": (150, 110, 80), "draw": "werkstatt",
                      "gps": (54.3236, 10.1402), "exif": {0x010F: "FUJIFILM", 0x0110: "X-T4", 0x013B: "Ida Svensson"}},
    "team-aurum.jpg": {"size": (960, 640), "sky": (240, 240, 244), "ground": (210, 212, 220), "draw": "team",
                       "exif": {0x8298: "Getty Images / iStockphoto", 0x013B: "PeopleImages"}},
    "buero.jpg": {"size": (1100, 620), "sky": (245, 247, 250), "ground": (200, 205, 214), "draw": "buero"},
}
# Größe des verkleinerten Suchbilds (höchstens 1024 px) → Bild
PROBE_SIZE = {(1024, 597): "hafen-lager.jpg", (900, 600): "team.jpg", (600, 840): "zertifikat.png",
              (1000, 560): "werkstatt.jpg", (960, 640): "team-aurum.jpg", (1024, 577): "buero.jpg"}


# --- Seiten --------------------------------------------------------------------------------------
def _page(title: str, body: str, head: str = "") -> str:
    return (f"<!doctype html><html lang=de><head><meta charset=utf-8><title>{title}</title>{head}</head><body>"
            f"{body}</body></html>")


NAV = ('<nav><a href="/">Start</a> <a href="/ueber-uns">Über uns</a> <a href="/team">Team</a> '
       '<a href="/kontakt">Kontakt</a></nav>')
FOOT = '<footer><a href="/impressum">Impressum</a> · <a href="/datenschutz">Datenschutz</a></footer>'

PAGES: dict[str, dict[str, str]] = {
    "polarstern-logistik.example": {
        "/": _page("Polarstern Logistik – Ihr Partner im Hafen",
                   NAV + '<h1>Kühllogistik seit über 25 Jahren</h1><img src="/bilder/hafen-lager.jpg" '
                   'alt="Unser Kühllager im Hamburger Hafen" width="1200"><img src="/img/icon-phone.png" width="24">'
                   '<p>Folgen Sie uns: <a href="https://www.linkedin.com/company/polarstern-logistik/">LinkedIn</a> '
                   '<a href="https://www.instagram.com/polarstern.logistik">Instagram</a> '
                   '<a href="https://www.kununu.com/de/polarstern-logistik">kununu</a> '
                   '<a href="https://www.linkedin.com/in/jonas-brandt-hh">Jonas auf LinkedIn</a></p>' + FOOT,
                   '<meta property="og:image" content="/bilder/hafen-lager.jpg">'),
        "/team": _page("Team – Polarstern", NAV + '<h1>Unser Team</h1><img src="/bilder/team.jpg" alt="Unser Team"'
                       ' width="900"><p>Über 70 Mitarbeitende sorgen für die Kühlkette.</p>' + FOOT),
        "/ueber-uns": _page("Über uns – Polarstern", NAV + '<h1>Qualität</h1><img src="/bilder/zertifikat.png" '
                            'alt="Zertifikat ISO 9001" width="600">' + FOOT),
        "/kontakt": _page("Kontakt", NAV + "<p>Hafenstraße 1<br>20457 Hamburg</p>" + FOOT),
        "/impressum": _page("Impressum", NAV + "<h1>Impressum</h1><p>Angaben gemäß § 5 DDG</p><p>Polarstern Logistik "
                            "GmbH<br>Hafenstraße 1<br>20457 Hamburg</p><p>Vertreten durch die Geschäftsführer: Jonas "
                            "Brandt, Marta Lindqvist</p><p>Telefon: +49 40 123456-0<br>E-Mail: info [at] polarstern-"
                            "logistik.example</p><p>Registergericht: Amtsgericht Hamburg<br>Registernummer: HRB 98765"
                            "</p><p>Umsatzsteuer-Identifikationsnummer gemäß § 27 a UStG: DE 813 456 789</p>" + FOOT),
    },
    "nordlicht.example": {
        "/": _page("Nordlicht GmbH – Möbel aus dem Norden",
                   '<h1>Nordlicht</h1><a href="/ueber-uns">Über uns</a><img src="/bilder/werkstatt.jpg" '
                   'alt="Unsere Werkstatt in Kiel"><a href="https://www.linkedin.com/company/nordlicht-gmbh">LinkedIn'
                   '</a> <a href="https://www.instagram.com/nordlicht.moebel/">Instagram</a>'
                   '<a href="/impressum">Impressum</a>', '<meta name="generator" content="WordPress 6.4.2">'),
        "/ueber-uns": _page("Über uns", "<h1>Seit 2010 in Kiel</h1><p>Wir bauen Möbel aus heimischem Holz.</p>"),
        "/impressum": _page("Impressum", "<h1>Impressum</h1><p>Nordlicht GmbH · Werftweg 12 · 24103 Kiel</p>"
                            "<p>Geschäftsführerin: Ida Svensson</p><p>Amtsgericht Kiel, HRB 12345</p>"
                            "<p>USt-IdNr.: DE811234567</p><p>E-Mail: hallo@nordlicht.example</p>"),
    },
    "aurum.example": {
        "/": _page("Aurum Rohstoffhandel – Gold und Rohstoffe weltweit",
                   NAV + '<h1>Ihr Partner für Edelmetalle</h1><img src="/bilder/buero.jpg" alt="Unsere Büroräume">'
                   '<p><a href="https://facebook.com/yourpage">Facebook</a> <a href="https://twitter.com/username">X</a>'
                   ' <a href="https://www.linkedin.com/company/goldline-trading-ltd">LinkedIn</a></p>' + FOOT),
        "/team": _page("Team", NAV + '<img src="/bilder/team-aurum.jpg" alt="Unser Expertenteam">' + FOOT),
        "/impressum": _page("Impressum", NAV + "<h2>Impressum</h2><p>Aurum Rohstoffhandel GmbH<br>c/o Büroservice "
                            "Kranich<br>Gartenweg 3<br>10117 Berlin</p><p>Geschäftsführer: Rafael Mertens</p><p>"
                            "Handelsregister: HRB 77120 B, Amtsgericht Berlin (Charlottenburg)</p><p>E-Mail: "
                            "kontakt@aurum.example</p>" + FOOT),
    },
    "nordwind-bremen.example": {
        "/": _page("Nordwind Handels GmbH – Baustoffe", '<h1>Baustoffe für den Norden</h1><a href="/impressum">'
                   'Impressum</a>'),
        "/impressum": _page("Impressum", "<h1>Impressum</h1><p>Nordwind Handels GmbH</p><p>Unsere Geschäftsräume "
                            "befinden sich Überseetor 20 in 28217 Bremen. Eingetragen beim Amtsgericht Bremen unter "
                            "HRB 31001. Geschäftsführer ist Carsten Ohlsen.</p><p>Mail: info@nordwind-bremen.example"
                            "</p>"),
    },
    "polarstern-logistik-shop.example": {
        "/": _page("Polarstern Logistik Shop", '<h1>Kühlboxen günstig</h1><a href="/impressum">Impressum</a>'),
        "/impressum": _page("Impressum", "<h1>Impressum</h1><p>Polarstern Logistik GmbH<br>Hafenstraße 1<br>20457 "
                            "Hamburg</p><p>Geschäftsführer: Jonas Brandt</p><p>Amtsgericht Hamburg HRB 12121</p>"
                            "<p>E-Mail: shop@polarstern-logistik-shop.example</p>"),
    },
}
HEADERS = {"nordlicht.example": {"Server": "nginx/1.18.0", "Strict-Transport-Security": "max-age=31536000",
                                 "X-Content-Type-Options": "nosniff", "Set-Cookie": "PHPSESSID=abc; path=/; HttpOnly"},
           "polarstern-logistik.example": {"Server": "Apache"}}


def website(request: httpx.Request) -> httpx.Response | None:
    """Antwortet für die Test-Websites – ``None`` heißt: nicht zuständig."""
    host = request.url.host.removeprefix("www.")
    path = request.url.path.rstrip("/") or "/"
    pages = PAGES.get(host)
    if pages is None:
        return None
    if request.url.scheme == "http":
        return httpx.Response(301, headers={"Location": f"https://{request.url.host}/"})
    name = path.rsplit("/", 1)[-1]
    if path.startswith("/bilder/") and name in IMAGES:
        data, mime = image(name)
        return httpx.Response(200, content=data, headers={"Content-Type": mime})
    if path.startswith("/img/"):
        return httpx.Response(200, content=_tiny(), headers={"Content-Type": "image/png"})
    if path in pages:
        return httpx.Response(200, html=pages[path], headers=HEADERS.get(host, {}))
    return httpx.Response(404, text="Not Found")


@lru_cache(maxsize=1)
def _tiny() -> bytes:
    from PIL import Image

    buffer = io.BytesIO()
    Image.new("RGB", (24, 24), (200, 0, 0)).save(buffer, "PNG")
    return buffer.getvalue()


# --- TED -----------------------------------------------------------------------------------------
def _notice(number: str, date: str, title: str, buyer: str, tenderer: str, city: str, postcode: str, value: int,
            identifier: str = "", country: str = "DEU") -> dict:
    return {"publication-number": number, "notice-title": {"deu": title}, "publication-date": date + "+02:00",
            "notice-type": "can-standard", "buyer-name": {"deu": [buyer]}, "buyer-country": [country],
            "buyer-city": {"deu": [city]}, "organisation-name-tenderer": {"deu": [tenderer]},
            "organisation-city-tenderer": {"deu": [city]}, "organisation-post-code-tenderer": [postcode],
            "organisation-identifier-tenderer": [identifier] if identifier else [],
            "organisation-country-tenderer": [country], "result-value-notice": str(value),
            "result-value-cur-notice": "EUR", "classification-cpv": ["63120000"]}


TED = {
    "polarstern": [
        _notice("312345-2019", "2019-05-20", "Kühllogistik für die Schulverpflegung",
                "Freie und Hansestadt Hamburg – Behörde für Schule", "Polarstern Logistik GmbH", "Hamburg", "20457",
                1_200_000, "DE813456789"),
        _notice("480210-2025", "2025-07-22", "Einlagerung der Notfallreserve Lebensmittel",
                "Bundesanstalt für Landwirtschaft und Ernährung", "Polarstern Logistik GmbH", "Hamburg", "20457",
                38_500_000, "DE813456789"),
        _notice("150300-2024", "2024-03-11", "Kühltransporte Großmarkt", "Stadt Wien – Wiener Märkte",
                "Polarstern Logistik GmbH", "Wien", "1110", 640_000, "", "AUT"),
    ],
    "nordlicht": [
        _notice("630555-2023", "2023-10-18", "Möblierung der Stadtbücherei", "Landeshauptstadt Kiel", "Nordlicht GmbH",
                "Kiel", "24103", 184_000, "DE811234567"),
    ],
}
TED_CALLS: list[dict] = []


def ted(request: httpx.Request) -> httpx.Response:
    if request.method != "POST" or not request.url.path.endswith("/v3/notices/search"):
        return httpx.Response(405, json={"message": "Method not allowed"})
    body = json.loads(request.content)
    TED_CALLS.append(body)
    if not body.get("query") or "fields" not in body:
        return httpx.Response(400, json={"message": "query and fields required"})
    query = body["query"].lower()
    notices = [n for key, items in TED.items() if key in query for n in items]
    return httpx.Response(200, json={"notices": notices, "totalNoticeCount": len(notices)})


# --- Google Cloud Vision (Web Detection) ---------------------------------------------------------
WEB_DETECTION = {
    "team.jpg": {"pagesWithMatchingImages": [
        {"url": "https://www.shutterstock.com/de/image-photo/business-team-meeting-1786543", "pageTitle": "Business team",
         "fullMatchingImages": [{"url": "https://image.shutterstock.com/z/stock-photo-1786543.jpg"}]},
        {"url": "https://www.istockphoto.com/de/foto/team-gm1186543", "pageTitle": "Team im Büro",
         "partialMatchingImages": [{"url": "https://media.istockphoto.com/id/1186543/photo.jpg"}]},
        {"url": "https://coolcargo-logistics.example/ueber-uns", "pageTitle": "CoolCargo – Über uns",
         "fullMatchingImages": [{"url": "https://coolcargo-logistics.example/team.jpg"}]},
        {"url": "https://polarstern-logistik.example/team", "pageTitle": "Team – Polarstern",
         "fullMatchingImages": [{"url": "https://polarstern-logistik.example/bilder/team.jpg"}]}],
        "visuallySimilarImages": [{"url": "https://example.org/a.jpg"}, {"url": "https://example.org/b.jpg"}],
        "webEntities": [{"description": "Max Mustermann", "score": 0.9}],
        "bestGuessLabels": [{"label": "business team"}]},
    "team-aurum.jpg": {"pagesWithMatchingImages": [
        {"url": "https://www.gettyimages.de/detail/foto/expertenteam-1234", "pageTitle": "Expertenteam",
         "fullMatchingImages": [{"url": "https://media.gettyimages.com/id/1234/photo.jpg"}]}]},
    "buero.jpg": {"pagesWithMatchingImages": [
        {"url": "https://stock.adobe.com/de/images/modern-office/998877", "pageTitle": "Modern office",
         "fullMatchingImages": [{"url": "https://as1.ftcdn.net/v2/jpg/998877.jpg"}]},
        {"url": "https://bullion-partners.example/kontakt", "pageTitle": "Bullion Partners",
         "fullMatchingImages": [{"url": "https://bullion-partners.example/office.jpg"}]}]},
}
VISION_CALLS: list[dict] = []


def google_vision(request: httpx.Request) -> httpx.Response:
    from PIL import Image

    if request.headers.get("x-goog-api-key") != GOOGLE_KEY:
        return httpx.Response(403, json={"error": {"code": 403, "message": "API key not valid."}})
    if "key=" in str(request.url):
        return httpx.Response(400, json={"error": {"message": "Schlüssel gehört in den Header"}})
    body = json.loads(request.content)
    VISION_CALLS.append(body)
    content = base64.b64decode(body["requests"][0]["image"]["content"])
    size = Image.open(io.BytesIO(content)).size
    name = PROBE_SIZE.get(size, "")
    return httpx.Response(200, json={"responses": [{"webDetection": WEB_DETECTION.get(name, {})}]})


# --- Sprachmodell: Impressum lesen und Bilder beschreiben -----------------------------------------------
VISION_ANSWERS = {
    "kühllager": {"art": "lager", "beschreibung": "Große Lagerhalle mit sieben Verladetoren und Firmenschriftzug.",
                  "text_im_bild": "POLARSTERN", "personen": 0, "wirkt_wie_stockfoto": False, "siegel": [],
                  "ortshinweise": ["Firmenschriftzug „POLARSTERN“ an der Fassade"], "auffaelligkeiten": []},
    "unser team": {"art": "team", "beschreibung": "Fünf Personen in Bürokleidung stehen nebeneinander vor einer "
                                                  "hellen Wand.", "text_im_bild": "", "personen": 5,
                   "wirkt_wie_stockfoto": True, "stock_grund": "Inszenierte Aufstellung, neutraler Hintergrund.",
                   "siegel": [], "ortshinweise": [], "auffaelligkeiten": ["Kein Bezug zu Logistik erkennbar"]},
    "zertifikat": {"art": "zertifikat", "beschreibung": "Urkunde mit Prüfsiegel.", "personen": 0,
                   "text_im_bild": "ZERTIFIKAT ISO 9001:2015 TÜV", "wirkt_wie_stockfoto": False,
                   "siegel": ["ISO 9001:2015", "TÜV"], "ortshinweise": [], "auffaelligkeiten": ["Kein Aussteller und "
                                                                                               "keine Nummer lesbar"]},
    "werkstatt": {"art": "produktion", "beschreibung": "Werkstatt mit gestapelten Holzbohlen und Hobelbank.",
                  "text_im_bild": "", "personen": 0, "wirkt_wie_stockfoto": False, "siegel": [], "ortshinweise": [],
                  "auffaelligkeiten": []},
    "expertenteam": {"art": "team", "beschreibung": "Fünf Personen in Geschäftskleidung, gestellte Gruppenaufnahme.",
                     "text_im_bild": "", "personen": 5, "wirkt_wie_stockfoto": True, "siegel": [], "ortshinweise": [],
                     "auffaelligkeiten": []},
    "büroräume": {"art": "buero", "beschreibung": "Großraumbüro mit bodentiefen Fenstern.", "text_im_bild": "",
                  "personen": 0, "wirkt_wie_stockfoto": True, "siegel": [], "ortshinweise": [], "auffaelligkeiten": []},
}


SITE_ANSWERS = {
    "Polarstern Logistik": {
        "gebaeude": "lager", "beschreibung": "Große Halle mit Flachdach und hellem Dach am Hafenbecken. Auf der "
                                             "Südseite liegen Laderampen und eine asphaltierte Hoffläche.",
        "schilder": ["POLARSTERN LOGISTIK"], "passt": "passt",
        "begruendung": "Eine Lagerhalle mit Rampen passt zu einem Logistikunternehmen dieser Größe.",
        "beobachtungen": ["Laderampen", "Lkw-Stellplätze", "Flachdach"], "grundriss": "passt",
        "grundriss_hinweis": "Die rote Kontur deckt sich mit dem Hallendach im Luftbild."},
    "Nordlicht": {
        "gebaeude": "produktion", "beschreibung": "Zweigeschossiges Werksgebäude mit großer Dachfläche, daneben "
                                                  "Lagerflächen.",
        "schilder": ["NORDLICHT MÖBELWERK"], "passt": "passt",
        "begruendung": "Ein Werksgebäude passt zur Herstellung von Möbeln.", "beobachtungen": ["Werkstor", "Hoffläche"],
        "grundriss": "passt", "grundriss_hinweis": ""},
    "Aurum": {
        "gebaeude": "wohnhaus", "beschreibung": "Kleines zweigeschossiges Wohnhaus mit Satteldach und Vorgarten in "
                                                "einer Wohnstraße.",
        "schilder": ["Büroservice Kranich"], "passt": "passt_nicht",
        "begruendung": "Für einen Rohstoffhandel mit Lager und Umschlag ist ein Einfamilienhaus ohne Gewerbefläche "
                       "ungewöhnlich; das Schild nennt nur einen Büroservice.",
        "beobachtungen": ["Briefkastenanlage mit mehreren Firmenschildern", "keine Gewerbefläche"],
        "grundriss": "groesser", "grundriss_hinweis": "Im Luftbild steht im Hof ein Anbau, der in OpenStreetMap fehlt."},
    "*": {"gebaeude": "unklar", "beschreibung": "", "schilder": [], "passt": "unklar", "begruendung": "",
          "beobachtungen": []},
}


def llm_answer(body: dict) -> str | None:
    """Antworten für Impressum und Bildanalyse – ``None`` für alles andere."""
    messages = body.get("messages") or []
    system = messages[0]["content"] if messages and isinstance(messages[0]["content"], str) else ""
    last = messages[-1]["content"] if messages else ""
    if "Du liest das Impressum" in system:
        text = last if isinstance(last, str) else ""
        if "Überseetor 20 in 28217 Bremen" in text:
            return "```json\n" + json.dumps({
                "firma": "Nordwind Handels GmbH", "strasse": "Überseetor 20", "plz": "28217", "ort": "Bremen",
                "land": "", "registergericht": "Bremen", "registerart": "HRB", "registernummer": "31001",
                "ust_id": "DE999999999",  # steht nicht im Text → muss verworfen werden
                "vertretung": ["Carsten Ohlsen", "Erika Erfunden"], "telefon": "", "email": "info@nordwind-bremen.example"},
                ensure_ascii=False) + "\n```"
        return json.dumps({"firma": "", "strasse": "", "plz": "", "ort": ""})
    if "Bilder eines Firmenstandorts" in system:
        parts = last if isinstance(last, list) else []
        prompt = " ".join(p.get("text", "") for p in parts if isinstance(p, dict))
        images = sum(1 for p in parts if isinstance(p, dict) and p.get("type") in ("image_url", "image"))
        if not images:
            return "Ich sehe kein Bild."
        answer = next((a for key, a in SITE_ANSWERS.items() if key in prompt), SITE_ANSWERS["*"])
        return "```json\n" + json.dumps(answer, ensure_ascii=False) + "\n```"
    if "Fotos von der Website eines Unternehmens" in system:
        parts = last if isinstance(last, list) else []
        prompt = " ".join(p.get("text", "") for p in parts if isinstance(p, dict)).lower()
        has_image = any(p.get("type") in ("image_url", "image") for p in parts if isinstance(p, dict))
        if not has_image:
            return "Ich sehe kein Bild."
        answer = next((a for key, a in VISION_ANSWERS.items() if key in prompt),
                      {"art": "sonstiges", "beschreibung": "Ein Foto.", "personen": 0})
        return json.dumps(answer, ensure_ascii=False)
    return None
