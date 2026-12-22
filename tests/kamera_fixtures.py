"""Nachgestellte Quellen für das Werkzeug „Verkehrskameras“ (aegis/verkehrskameras.py) – nichts verlässt den Rechner.

Windy Webcams (mit Schlüssel ``WINDY_KEY``), Autobahn GmbH (Kameras ohne Bild wie seit 2022), TfL JamCams (London),
Fintraffic Digitraffic (Helsinki), Webcam-Links aus OpenStreetMap und Nominatim für Hamburg, eine Hamburger Adresse,
London und Helsinki. Seit 0.80.0 dazu: Verkehrsleitzentrale Hamburg (WFS, nur Standorte, Meter in EPSG:25832),
Trafikverket (Stockholm, Schlüssel ``TRAFIKVERKET_KEY``), LTA Singapur (Bildadresse wechselt jede Minute), Transport
Department Hongkong (XML), Caltrans (Los Angeles, Bezirk 7; Bezirk 4 antwortet nicht), NYC DOT (New York) und
Transport for NSW (Sydney, Schlüssel ``TFNSW_KEY``). Die Kamerabilder zeichnet Pillow: Straße in Fluchtperspektive,
Autos, Zeitstempel."""
from __future__ import annotations

import io
import math
import re
from functools import lru_cache
from urllib.parse import parse_qs

import httpx

WINDY_KEY = "windy-test-key"
TRAFIKVERKET_KEY = "tv-test-key"
TFNSW_KEY = "nsw-test-key"
HAMBURG = (53.5511, 9.9937)
MUNICH = (48.1374, 11.5755)   # Marienplatz

PLACES = {
    "hafenstraße 1": {"lat": "53.5448", "lon": "9.9662", "addresstype": "building", "name": "Hafenstraße 1",
                      "display_name": "Hafenstraße 1, St. Pauli, Hamburg-Mitte, Hamburg, 20457, Deutschland",
                      "boundingbox": ["53.5446", "53.5450", "9.9659", "9.9665"],
                      "address": {"road": "Hafenstraße", "city": "Hamburg", "country_code": "de"}},
    "jungfernstieg": {"lat": "53.5526", "lon": "9.9925", "addresstype": "building", "name": "Jungfernstieg 1",
                      "display_name": "Jungfernstieg 1, Neustadt, Hamburg-Mitte, Hamburg, 20354, Deutschland",
                      "boundingbox": ["53.5524", "53.5528", "9.9922", "9.9928"],
                      "address": {"road": "Jungfernstieg", "city": "Hamburg", "country_code": "de"}},
    "hamburg": {"lat": "53.5503", "lon": "10.0007", "addresstype": "city", "name": "Hamburg",
                "display_name": "Hamburg, Deutschland", "boundingbox": ["53.3951", "53.7394", "9.7302", "10.3254"],
                "address": {"city": "Hamburg", "country_code": "de"}},
    "london": {"lat": "51.5074", "lon": "-0.1278", "addresstype": "city", "name": "London",
               "display_name": "London, Greater London, England, Vereinigtes Königreich",
               "boundingbox": ["51.2868", "51.6919", "-0.5104", "0.3340"],
               "address": {"city": "London", "country_code": "gb"}},
    "stockholm": {"lat": "59.3293", "lon": "18.0686", "addresstype": "city", "name": "Stockholm",
                  "display_name": "Stockholm, Schweden", "boundingbox": ["59.2300", "59.4300", "17.9000", "18.2000"],
                  "address": {"city": "Stockholm", "country_code": "se"}},
    "singapur": {"lat": "1.3521", "lon": "103.8198", "addresstype": "country", "name": "Singapur",
                 "display_name": "Singapur", "boundingbox": ["1.2500", "1.4500", "103.7000", "103.9800"],
                 "address": {"country": "Singapur", "country_code": "sg"}},
    "hongkong": {"lat": "22.3193", "lon": "114.1694", "addresstype": "city", "name": "Hongkong",
                 "display_name": "Hongkong, China", "boundingbox": ["22.2500", "22.4000", "114.1000", "114.2500"],
                 "address": {"city": "Hongkong", "country_code": "hk"}},
    "los angeles": {"lat": "34.0522", "lon": "-118.2437", "addresstype": "city", "name": "Los Angeles",
                    "display_name": "Los Angeles, Kalifornien, Vereinigte Staaten",
                    "boundingbox": ["33.9500", "34.1500", "-118.3500", "-118.1500"],
                    "address": {"city": "Los Angeles", "country_code": "us"}},
    "new york": {"lat": "40.7128", "lon": "-74.0060", "addresstype": "city", "name": "New York",
                 "display_name": "New York, Vereinigte Staaten", "boundingbox": ["40.6800", "40.7800", "-74.0300",
                                                                                "-73.9400"],
                 "address": {"city": "New York", "country_code": "us"}},
    "sydney": {"lat": "-33.8688", "lon": "151.2093", "addresstype": "city", "name": "Sydney",
               "display_name": "Sydney, New South Wales, Australien", "boundingbox": ["-33.9500", "-33.8000",
                                                                                      "151.1300", "151.2800"],
               "address": {"city": "Sydney", "country_code": "au"}},
    "marienplatz": {"lat": "48.1374", "lon": "11.5755", "addresstype": "square", "name": "Marienplatz",
                    "display_name": "Marienplatz, Altstadt-Lehel, München, Bayern, 80331, Deutschland",
                    "boundingbox": ["48.1370", "48.1378", "11.5749", "11.5761"],
                    "address": {"square": "Marienplatz", "city": "München", "country_code": "de"}},
    "petuelring": {"lat": "48.1771", "lon": "11.5795", "addresstype": "road", "name": "Petuelring",
                   "display_name": "Petuelring, Milbertshofen-Am Hart, München, Bayern, Deutschland",
                   "boundingbox": ["48.1765", "48.1778", "11.5640", "11.5950"],
                   "address": {"road": "Petuelring", "city": "München", "country_code": "de"}},
    "flughafen münchen": {"lat": "48.3538", "lon": "11.7861", "addresstype": "aeroway", "name": "Flughafen München",
                          "display_name": "Flughafen München, Freising, Bayern, Deutschland",
                          "boundingbox": ["48.3300", "48.3800", "11.7300", "11.8400"],
                          "address": {"town": "Freising", "country_code": "de"}},
    "münchen": {"lat": "48.1371", "lon": "11.5754", "addresstype": "city", "name": "München",
                "display_name": "München, Bayern, Deutschland", "boundingbox": ["48.0616", "48.2482", "11.3608",
                                                                                "11.7229"],
                "address": {"city": "München", "country_code": "de"}},
    "freising": {"lat": "48.4029", "lon": "11.7488", "addresstype": "town", "name": "Freising",
                 "display_name": "Freising, Bayern, Deutschland", "boundingbox": ["48.3600", "48.4400", "11.6600",
                                                                                 "11.8100"],
                 "address": {"town": "Freising", "country_code": "de"}},
    "helsinki": {"lat": "60.1699", "lon": "24.9384", "addresstype": "city", "name": "Helsinki",
                 "display_name": "Helsinki, Uusimaa, Finnland", "boundingbox": ["60.1100", "60.2600", "24.8200",
                                                                                "25.1000"],
                 "address": {"city": "Helsinki", "country_code": "fi"}},
}

# Windy: (ID, Titel, Ost-Meter, Nord-Meter ab Hamburg-Mitte, Kategorie)
WINDY_CAMS = [
    (1700000101, "Hamburg: Jungfernstieg / Ballindamm", 60, 180, "traffic"),
    (1700000102, "Hamburg: Lombardsbrücke", 250, 620, "traffic"),
    (1700000103, "Hamburg: Kreuzung Glockengießerwall", 690, 230, "traffic"),
    (1700000104, "Hamburg: Willy-Brandt-Straße", -380, -320, "traffic"),
    (1700000105, "Hamburg: Elbbrücken", 2950, -2300, "traffic"),
    (1700000106, "Hamburg: Köhlbrandbrücke", -4300, -3100, "traffic"),
    (1700000107, "A7 Elbtunnel Nord (Othmarschen)", -7800, -900, "traffic"),
    (1700000108, "Hamburg: Ring 2 Wandsbek", 5200, 2600, "traffic"),
    (1700000109, "Hamburg: B5 Bergedorfer Straße", 9800, -4200, "traffic"),
    (1700000110, "A1 Norderelbbrücke", 4100, -3400, "traffic"),
    (1700000111, "Hamburg: Stresemannstraße / Max-Brauer-Allee", -3300, 400, "traffic"),
    (1700000112, "A24 Horner Kreisel", 4900, 400, "traffic"),
    (1700000116, "Hamburg: Hafenstraße / St. Pauli", -1900, -620, "traffic"),
    (1700000117, "Hamburg: Reeperbahn / Millerntor", -1450, -80, "traffic"),
    (1700000118, "Hamburg: Ludwig-Erhard-Straße", -1100, -380, "traffic"),
    (1700000113, "Hamburg: Landungsbrücken", -1600, -620, "city"),
    (1700000114, "Hamburg: Binnenalster", 120, 420, "city"),
    (1700000115, "Hamburg: Flughafen Vorfeld", 600, 9800, "airport"),
]
# Windy in München und Umland (2026-12-12) – Meter ab Marienplatz
MUNICH_CAMS = [
    (1710000201, "München: Mittlerer Ring / Petueltunnel", 300, 4300, "traffic"),
    (1710000202, "München: A9 Studentenstadt Freimann", 2600, 5600, "traffic"),
    (1710000203, "München: Donnersberger Brücke", -2900, 0, "traffic"),
    (1710000204, "München: Leopoldstraße / Münchner Freiheit", 700, 2600, "traffic"),
    (1710000205, "München: Candidplatz / Mittlerer Ring Süd", 300, -3600, "traffic"),
    (1710000216, "München: Landshuter Allee / Dachauer Straße", -1900, 1800, "traffic"),
    (1710000217, "München: Isarring / Effnerplatz", 2900, 2300, "traffic"),
    (1710000206, "A99 Kreuz München-Nord", 1500, 12000, "traffic"),
    (1710000215, "A9 Allianz Arena / Fröttmaning", 3500, 10000, "traffic"),
    (1710000207, "A8 Kreuz München-Süd (Brunnthal)", 6800, -12500, "traffic"),
    (1710000208, "A96 Lindauer Autobahn bei Germering", -12500, -2000, "traffic"),
    (1710000209, "A94 Messestadt Riem", 9000, -500, "traffic"),
    (1710000210, "Flughafen München: Vorfeld Terminal 2", 15600, 24000, "airport"),
    (1710000218, "Flughafen München: Zufahrt A92", 14800, 23300, "traffic"),
    (1710000211, "München: Marienplatz", 40, 60, "city"),
    (1710000212, "München: Olympiaturm – Blick auf die Alpen", -1900, 3900, "city"),
    (1710000213, "Starnberger See: Seepromenade", -18000, -22000, "city"),
    (1710000214, "Freising: Domberg", 12400, 29400, "city"),
]
# OSM-Webcam-Links: (ID, Name, Ost, Nord, URL, Tags)
OSM_CAMS = [
    (900101, "Verkehrskamera Steintorplatz", 640, -40, "https://verkehr-hamburg.example/steintor.jpg", {}),
    (900102, "Hafen-Webcam Speicherstadt", 300, -900, "https://hafencam.example/live", {"tourism": "viewpoint"}),
]
OSM_CAMS_MUNICH = [
    (900201, "Verkehrskamera Stachus (Karlsplatz)", -650, 50, "https://verkehr-muenchen.example/stachus.jpg", {}),
]
TFL_CAMS = [
    ("JamCams_00001.01251", "Romford Rd / Tennyson Rd", 51.5420, 0.0378, "East Ham"),
    ("JamCams_00001.01445", "Trafalgar Sq / Strand", 51.5079, -0.1270, "Charing Cross"),
    ("JamCams_00001.04536", "Tower Br App / Tower Hill", 51.5096, -0.0760, "Tower Hill"),
    ("JamCams_00001.06514", "A40 Westway / Wood Lane", 51.5170, -0.2240, "White City"),
]
FI_STATIONS = [
    ("C01502", "vt1_Espoo_Nupuri", 60.2103, 24.6556, ["C0150201", "C0150202"]),
    ("C01503", "kt51_Helsinki_Lauttasaari", 60.1590, 24.8790, ["C0150301"]),
    ("C01604", "vt4_Helsinki_Kaivoksela", 60.2690, 24.8690, ["C0160401"]),
]

# Verkehrsleitzentrale Hamburg: (ID, Lage, Breite, Länge, Anmerkung) – Meter rechnet ``_utm32`` aus
HH_CAMS = [
    (8, "A7 AS Stellingen", 53.595483, 9.924669, "Blickrichtung Süden (Elbtunnel)"),
    (19, "Altenwerder Damm / Köhlbrandbrücke", 53.520902, 9.926541,
     "Jede Kamera kann mehrere Blickrichtungen einnehmen. Die Kameras werden von der Verkehrsleitzentrale der Polizei "
     "Hamburg gesteuert."),
    (31, "Große Elbstraße / Fischmarkt", 53.5455, 9.9455, ""),
]
# Trafikverket: (ID, Name, Breite, Länge, Typ)
SE_CAMS = [
    ("SE_STA_CAMERA_Orion_1001", "Essingeleden Fredhäll", 59.3300, 17.9950, "Trafikflödeskamera"),
    ("SE_STA_CAMERA_Orion_1002", "Centralbron norrut", 59.3260, 18.0640, "Trafikflödeskamera"),
    ("SE_STA_CAMERA_Orion_1003", "Värtan E20", 59.3500, 18.1000, "Väglagskamera"),
    ("SE_STA_CAMERA_Orion_9999", "Göteborg Tingstadstunneln", 57.7230, 11.9800, "Trafikflödeskamera"),
]
SG_CAMS = [("1701", 1.323604, 103.873766), ("2701", 1.447023, 103.773930), ("4702", 1.334600, 103.801700)]
HK_CAMS = [("H210F", "Hong Kong Island", "Central & Western", "Connaught Road Central near Exchange Square",
            22.2840, 114.1580), ("K109F", "Kowloon", "Yau Tsim Mong", "Nathan Road near Jordan Road", 22.3050, 114.1710),
           ("TR116F", "New Territories", "Tuen Mun", "Tuen Mun Road near Sam Shing", 22.3900, 113.9800)]
CA_CAMS = [(1, "I-110 : Southbound at 4th St", 34.0520, -118.2620, "I-110", "Downtown Los Angeles"),
           (2, "US-101 : Northbound at Alameda St", 34.0560, -118.2370, "US-101", "Los Angeles"),
           (3, "I-10 : Eastbound at La Brea Ave", 34.0380, -118.3440, "I-10", "Mid-City")]
NYC_CAMS = [("0bcfbc92-d455-4f62-846a-32afbefa3b4b", "Broadway @ 42 St", 40.7570, -73.9860, "Manhattan", True),
            ("5f1b9b6e-a0f1-4a1e-9e57-3d0c7fd0b001", "FDR Dr @ E 23 St", 40.7350, -73.9750, "Manhattan", True),
            ("9c3d0c1a-1b2c-4d5e-8f90-123456789abc", "BQE @ Atlantic Ave", 40.6900, -73.9980, "Brooklyn", False)]
NSW_CAMS = [("sydney_harbour_bridge", "Sydney Harbour Bridge", -33.8523, 151.2108, "Bradfield Hwy looking south"),
            ("parramatta_rd_annandale", "Parramatta Road - Annandale", -33.8840, 151.1700, "Parramatta Rd looking east")]


def _utm32(lat: float, lon: float) -> tuple[float, float]:
    """Grad → EPSG:25832 (Newton über die Rückrechnung aus aegis.verkehrskameras), für die Hamburger Fixtures."""
    from aegis.verkehrskameras import utm32_to_wgs84

    east, north = 500_000.0 + (lon - 9) * 66_000, lat * 111_000
    for _ in range(8):
        la, lo = utm32_to_wgs84(east, north)
        east += (lon - lo) * 111_320 * math.cos(math.radians(lat))
        north += (lat - la) * 110_574
    return round(east, 3), round(north, 3)


def _shift(origin: tuple[float, float], east: float, north: float) -> tuple[float, float]:
    lat, lon = origin
    return round(lat + north / 110_574, 6), round(lon + east / (111_320 * math.cos(math.radians(lat))), 6)


def _distance(a: tuple[float, float], b: tuple[float, float]) -> float:
    a1, o1, a2, o2 = map(math.radians, (*a, *b))
    h = math.sin((a2 - a1) / 2) ** 2 + math.cos(a1) * math.cos(a2) * math.sin((o2 - o1) / 2) ** 2
    return 6_371_000 * 2 * math.asin(min(1.0, math.sqrt(h)))


@lru_cache(maxsize=64)
def camera_jpeg(seed: int, night: bool = False) -> bytes:
    """Ein erfundenes Bild einer Verkehrskamera: mehrspurige Straße in Fluchtperspektive, Autos, Einblendung."""
    from PIL import Image, ImageDraw

    w, hgt = 640, 360
    img = Image.new("RGB", (w, hgt), (152, 182, 214) if not night else (18, 24, 40))
    d = ImageDraw.Draw(img)
    horizon = 132 + seed % 20
    for i in range(horizon):  # Himmel mit Verlauf
        t = i / horizon
        d.line([(0, i), (w, i)], fill=(int(120 + 70 * t), int(160 + 50 * t), int(205 + 30 * t)))
    d.rectangle([0, horizon, w, hgt], fill=(96, 122, 82))
    for k in range(9):  # Häuser am Horizont
        x = (k * 83 + seed * 17) % (w - 60)
        top = horizon - 20 - (seed * (k + 3)) % 60
        d.rectangle([x, top, x + 52, horizon], fill=(150 - k * 6, 140 - k * 5, 134 - k * 4))
        for wy in range(top + 6, horizon - 4, 10):
            d.rectangle([x + 6, wy, x + 12, wy + 4], fill=(222, 226, 200))
            d.rectangle([x + 30, wy, x + 36, wy + 4], fill=(222, 226, 200))
    vx = w // 2 + (seed % 60) - 30
    d.polygon([(vx - 16, horizon), (vx + 16, horizon), (w + 140, hgt), (-140, hgt)], fill=(74, 76, 82))
    for lane in (-1, 0, 1):
        for step in range(8):
            t0, t1 = step / 8, (step + 0.45) / 8
            def pt(t: float) -> tuple[float, float]:
                return vx + lane * 6 + (lane * 220 - lane * 6) * t ** 1.6, horizon + (hgt - horizon) * t ** 1.6
            d.line([pt(t0), pt(t1)], fill=(236, 236, 236), width=max(1, int(1 + 4 * t1)))
    palette = [(196, 40, 36), (230, 230, 232), (40, 70, 140), (30, 30, 34), (210, 170, 40), (120, 124, 130)]
    for car in range(7):
        t = ((seed * 7 + car * 37) % 100) / 100 * 0.85 + 0.1
        lane = (car + seed) % 4 - 1.5
        cx = vx + lane * 150 * t ** 1.6
        cy = horizon + (hgt - horizon) * t ** 1.6
        cw, ch = 16 + 110 * t ** 1.6, 10 + 60 * t ** 1.6
        color = palette[(car + seed) % len(palette)]
        d.rounded_rectangle([cx - cw / 2, cy - ch, cx + cw / 2, cy], radius=max(2, int(cw / 8)), fill=color)
        d.rectangle([cx - cw / 3, cy - ch * 0.95, cx + cw / 3, cy - ch * 0.55], fill=(150, 180, 200))
    d.rectangle([0, 0, w, 22], fill=(0, 0, 0))
    d.text((8, 5), f"CAM {seed % 1000:03d}   12.12.2026  13:{seed % 60:02d}:{(seed * 7) % 60:02d}", fill=(255, 255, 255))
    out = io.BytesIO()
    img.save(out, "JPEG", quality=82)
    return out.getvalue()


def _jpeg(seed: int) -> httpx.Response:
    return httpx.Response(200, content=camera_jpeg(seed), headers={"Content-Type": "image/jpeg"})


def nominatim(request: httpx.Request) -> httpx.Response | None:
    query = parse_qs(request.url.query.decode())
    if (query.get("addressdetails") or ["0"])[0] != "1":
        return None
    text = (query.get("q") or [""])[0].lower()
    for key, item in PLACES.items():  # die Adresse vor der Stadt prüfen
        if key in text:
            return httpx.Response(200, json=[{**item, "type": item["addresstype"]}])
    if "atlantis" in text:
        return httpx.Response(200, json=[])
    return None


def windy(request: httpx.Request) -> httpx.Response:
    if request.headers.get("x-windy-api-key") != WINDY_KEY:
        return httpx.Response(401, json={"message": "Unauthorized"})
    query = parse_qs(request.url.query.decode())
    path = request.url.path
    single = re.match(r"^/webcams/api/v3/webcams/(\d+)$", path)
    cams = {c[0]: c for c in _windy_all()}
    if single:
        cam = cams.get(int(single.group(1)))
        if cam is None:
            return httpx.Response(404, json={"message": "Not found"})
        return httpx.Response(200, json=_windy_item(cam))
    if path != "/webcams/api/v3/webcams":
        return httpx.Response(404)
    found = list(_windy_all())
    if "nearby" in query:
        lat, lon, radius = (float(v) for v in query["nearby"][0].split(","))
        found = [c for c in found if _distance((lat, lon), _windy_pos(c)) <= radius * 1000]
    if "categories" in query:
        wanted = set(query["categories"][0].split(","))
        found = [c for c in found if c[4] in wanted]
    offset, limit = int((query.get("offset") or ["0"])[0]), int((query.get("limit") or ["10"])[0])
    return httpx.Response(200, json={"total": len(found), "webcams": [_windy_item(c) for c in found[offset:offset + limit]]})


def _windy_all() -> list[tuple]:
    return [*WINDY_CAMS, *MUNICH_CAMS]


def _windy_pos(cam: tuple) -> tuple[float, float]:
    return _shift(MUNICH if cam[0] >= 1710000000 else HAMBURG, cam[2], cam[3])


def _windy_item(cam: tuple) -> dict:
    cid, title, east, north, category = cam
    lat, lon = _windy_pos(cam)
    city, region = ("München", "Bayern") if cid >= 1710000000 else ("Hamburg", "Hamburg")
    image = f"https://images-webcams.windy.com/{cid % 100:02d}/{cid}/current/preview/{cid}.jpg?token=t{cid}"
    return {"webcamId": cid, "title": title, "status": "active", "viewCount": 1000 + cid % 997,
            "categories": [{"id": category, "name": category.title()}],
            "location": {"city": city, "region": region, "country": "Deutschland", "latitude": lat,
                         "longitude": lon},
            "images": {"current": {"preview": image, "thumbnail": image.replace("preview", "thumbnail")}},
            "player": {"day": f"https://webcams.windy.com/webcams/public/embed/player/{cid}/day"},
            "urls": {"detail": f"https://www.windy.com/webcams/{cid}"}}


def overpass_webcams(request: httpx.Request) -> httpx.Response | None:
    data = (parse_qs(request.url.query.decode()).get("data") or [""])[0]
    if "contact:webcam" not in data:
        return None
    box = re.search(r"\((-?[\d.]+),(-?[\d.]+),(-?[\d.]+),(-?[\d.]+)\)", data)
    s, w, n, e = (float(v) for v in box.groups())
    elements = []
    for origin, oid, name, east, north, url, tags in [(HAMBURG, *c) for c in OSM_CAMS] + [(MUNICH, *c) for c in OSM_CAMS_MUNICH]:
        lat, lon = _shift(origin, east, north)
        if s <= lat <= n and w <= lon <= e:
            elements.append({"type": "node", "id": oid, "lat": lat, "lon": lon,
                             "tags": {"name": name, "contact:webcam": url, **tags}})
    return httpx.Response(200, json={"version": 0.6, "elements": elements})


def autobahn(request: httpx.Request) -> httpx.Response:
    path = request.url.path.rstrip("/")
    if path == "/o/autobahn":
        return httpx.Response(200, json={"roads": ["A1", "A7", "A24", "A 255"]})
    match = re.match(r"^/o/autobahn/(A\d+)/services/webcam$", path)
    if not match:
        return httpx.Response(404)
    road = match.group(1)
    # wie seit März 2022: Kameras stehen in der Liste, aber ohne Bildadresse
    lat, lon = _shift(HAMBURG, -7700 if road == "A7" else 4000, -800 if road == "A7" else -3300)
    return httpx.Response(200, json={"webcam": [{"identifier": f"{road}-cam-1", "title": f"AS Hamburg ({road})",
                                                 "subtitle": "Richtung Süden", "coordinate": {"lat": str(lat),
                                                                                              "long": str(lon)},
                                                 "imageurl": "", "linkurl": "", "operator": "Autobahn GmbH"}]})


def tfl(request: httpx.Request) -> httpx.Response:
    if request.url.host == "s3-eu-west-1.amazonaws.com":
        if not request.url.path.startswith("/jamcams.tfl.gov.uk/"):
            return httpx.Response(403)
        if request.url.path.endswith(".mp4"):
            return httpx.Response(200, content=b"\x00\x00\x00\x18ftypmp42" + b"\x00" * 600,
                                  headers={"Content-Type": "video/mp4"})
        return _jpeg(sum(map(ord, request.url.path)))
    return httpx.Response(200, json=[{
        "id": cid, "commonName": name, "placeType": "JamCam", "lat": lat, "lon": lon,
        "additionalProperties": [
            {"category": "payload", "key": "available", "value": "true"},
            {"category": "payload", "key": "imageUrl",
             "value": f"https://s3-eu-west-1.amazonaws.com/jamcams.tfl.gov.uk/{cid.split('_')[1]}.jpg"},
            {"category": "payload", "key": "videoUrl",
             "value": f"https://s3-eu-west-1.amazonaws.com/jamcams.tfl.gov.uk/{cid.split('_')[1]}.mp4"},
            {"category": "cameraView", "key": "view", "value": view}]}
        for cid, name, lat, lon, view in TFL_CAMS])


def digitraffic(request: httpx.Request) -> httpx.Response:
    if request.url.host == "weathercam.digitraffic.fi":
        return _jpeg(sum(map(ord, request.url.path)) + 3)
    return httpx.Response(200, json={"type": "FeatureCollection", "features": [
        {"type": "Feature", "geometry": {"type": "Point", "coordinates": [lon, lat, 0]},
         "properties": {"id": sid, "name": name, "collectionStatus": "GATHERING",
                        "presets": [{"id": p, "inCollection": True} for p in presets]}}
        for sid, name, lat, lon, presets in FI_STATIONS]})


def hamburg_wfs(request: httpx.Request) -> httpx.Response:
    query = parse_qs(request.url.query.decode())
    if (query.get("request") or [""])[0] != "GetFeature" or "geo+json" not in (query.get("outputFormat") or [""])[0]:
        return httpx.Response(400)
    return httpx.Response(200, json={"type": "FeatureCollection", "features": [
        {"type": "Feature", "id": f"DE.HH.UP_VERKEHRSKAMERAS_{fid}",
         "geometry": {"type": "Point", "coordinates": list(_utm32(lat, lon))},
         "properties": {"lage": lage, **({"anmerkung": note} if note else {})}}
        for fid, lage, lat, lon, note in HH_CAMS]})


def trafikverket(request: httpx.Request) -> httpx.Response:
    if request.url.path.startswith("/v1/Images/"):
        return _jpeg(sum(map(ord, request.url.path)) + 11)
    body = request.content.decode()
    if f'authenticationkey="{TRAFIKVERKET_KEY}"' not in body:
        return httpx.Response(401, json={"RESPONSE": {"RESULT": [{"ERROR": {"MESSAGE": "Invalid authentication"}}]}})
    assert 'objecttype="Camera"' in body and request.headers.get("content-type") == "text/xml"
    return httpx.Response(200, json={"RESPONSE": {"RESULT": [{"Camera": [
        {"Id": cid, "Name": name, "Type": kind, "Active": True, "HasFullSizePhoto": True,
         "Geometry": {"WGS84": f"POINT ({lon} {lat})"},
         "PhotoUrl": f"https://api.trafikinfo.trafikverket.se/v1/Images/{cid}.Jpeg"} for cid, name, lat, lon, kind in SE_CAMS]}]}})


def lta(request: httpx.Request) -> httpx.Response:
    import time as _time

    minute = int(_time.time() // 60)
    if request.url.host == "images.data.gov.sg":
        return _jpeg(sum(map(ord, request.url.path)) + 21)
    return httpx.Response(200, json={"items": [{"timestamp": "2026-12-12T13:00:00+08:00", "cameras": [
        {"timestamp": "2026-12-12T13:00:00+08:00", "camera_id": cid,
         "image": f"https://images.data.gov.sg/api/traffic-images/2026/12/{cid}-{minute}.jpg",
         "location": {"latitude": lat, "longitude": lon}, "image_metadata": {"height": 240, "width": 320}}
        for cid, lat, lon in SG_CAMS]}], "api_info": {"status": "healthy"}})


def hongkong(request: httpx.Request) -> httpx.Response:
    if request.url.host == "tdcctv.data.one.gov.hk":
        return _jpeg(sum(map(ord, request.url.path)) + 31)
    items = "".join(f"<image><key>{key}</key><region>{region}</region><district>{district}</district>"
                    f"<description>{desc}</description><latitude>{lat}</latitude><longitude>{lon}</longitude>"
                    f"<url>https://tdcctv.data.one.gov.hk/{key}.JPG</url></image>"
                    for key, region, district, desc, lat, lon in HK_CAMS)
    return httpx.Response(200, text=f'<?xml version="1.0" encoding="UTF-8"?><image-list>{items}</image-list>',
                          headers={"Content-Type": "application/xml"})


def caltrans(request: httpx.Request) -> httpx.Response:
    path = request.url.path
    if "/cctv/image/" in path:
        return _jpeg(sum(map(ord, path)) + 41)
    match = re.match(r"^/data/d(\d+)/cctv/cctvStatusD(\d+)\.json$", path)
    if not match:
        return httpx.Response(404)
    district = int(match.group(1))
    if district == 4:
        return httpx.Response(503)  # ein Bezirk ohne Antwort hält die anderen nicht auf
    if district != 7:
        return httpx.Response(200, json={"data": []})
    return httpx.Response(200, json={"data": [{"cctv": {
        "index": str(idx), "inService": "true",
        "location": {"district": "7", "locationName": name, "nearbyPlace": place, "latitude": str(lat),
                     "longitude": str(lon), "route": route, "direction": "South"},
        "imageData": {"imageDescription": "", "streamingVideoURL": f"https://wzmedia.dot.ca.gov/D7/cam{idx}.stream/playlist.m3u8",
                      "static": {"currentImageUpdateFrequency": "1",
                                 "currentImageURL": f"https://cwwp2.dot.ca.gov/data/d7/cctv/image/cam{idx}/cam{idx}.jpg"}}}}
        for idx, name, lat, lon, route, place in CA_CAMS]})


def nyc(request: httpx.Request) -> httpx.Response:
    if request.url.path.endswith("/image"):
        return _jpeg(sum(map(ord, request.url.path)) + 51)
    return httpx.Response(200, json=[{"id": cid, "name": name, "latitude": lat, "longitude": lon, "area": area,
                                      "isOnline": "true" if online else "false",
                                      "imageUrl": f"https://webcams.nyctmc.org/api/cameras/{cid}/image"}
                                     for cid, name, lat, lon, area, online in NYC_CAMS])


def tfnsw(request: httpx.Request) -> httpx.Response:
    if request.url.host == "webcams.transport.nsw.gov.au":
        return _jpeg(sum(map(ord, request.url.path)) + 61)
    if request.headers.get("authorization") != f"apikey {TFNSW_KEY}":
        return httpx.Response(401, json={"ErrorDetails": {"Message": "Invalid API key"}})
    return httpx.Response(200, json={"type": "FeatureCollection", "features": [
        {"type": "Feature", "id": cid, "geometry": {"type": "Point", "coordinates": [lon, lat]},
         "properties": {"region": "SYD_MET", "title": title, "view": view, "direction": "S",
                        "href": f"https://webcams.transport.nsw.gov.au/livetraffic-webcams/cameras/{cid}.jpeg"}}
        for cid, title, lat, lon, view in NSW_CAMS]})


def handle(request: httpx.Request) -> httpx.Response | None:
    host = request.url.host
    if host == "geodienste.hamburg.de" and request.url.path.startswith("/wfs_verkehrskameras"):
        return hamburg_wfs(request)  # die anderen Dienste der Stadt (Luftbild) bleiben bei osint_fixtures
    if host == "api.trafikinfo.trafikverket.se":
        return trafikverket(request)
    if host in ("api.data.gov.sg", "images.data.gov.sg"):
        return lta(request)
    if host in ("static.data.gov.hk", "tdcctv.data.one.gov.hk"):
        return hongkong(request)
    if host == "cwwp2.dot.ca.gov":
        return caltrans(request)
    if host == "webcams.nyctmc.org":
        return nyc(request)
    if host in ("api.transport.nsw.gov.au", "webcams.transport.nsw.gov.au"):
        return tfnsw(request)
    if host == "nominatim.openstreetmap.org":
        return nominatim(request)
    if host == "overpass-api.de":
        return overpass_webcams(request)
    if host == "api.windy.com":
        return windy(request)
    if host == "images-webcams.windy.com":
        cid = int(re.findall(r"(\d+)\.jpg", request.url.path)[0])
        if "token" not in request.url.query.decode():
            return httpx.Response(401)
        return _jpeg(cid)
    if host == "verkehr.autobahn.de":
        return autobahn(request)
    if host in ("api.tfl.gov.uk", "s3-eu-west-1.amazonaws.com"):
        return tfl(request)
    if host in ("tie.digitraffic.fi", "weathercam.digitraffic.fi"):
        return digitraffic(request)
    if host == "verkehr-hamburg.example":
        return _jpeg(77)
    if host == "verkehr-muenchen.example":
        return _jpeg(89)
    return None
