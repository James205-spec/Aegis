"""Nachgestellte Quellen für Standortbilder: Mapillary, Panoramax und die Luftbild-Dienste der Länder.

Antwortformate nach den Dokumentationen (Mapillary Graph API v4, Panoramax STAC-Suche, OGC WMS 1.3.0). Die Bilder
sind gezeichnet: Das „Luftbild“ entsteht aus demselben erfundenen Hafenviertel wie das Overpass-Fixture, die
„Straßenfotos“ sind schlichte Fassaden mit Firmenschild. Personen und Fahrzeuge kommen nicht vor.
"""
from __future__ import annotations

import io
import math
import random
import zlib
from urllib.parse import parse_qs

import httpx

MAPILLARY_TOKEN = "MLY|4242|testtoken"
MAPILLARY_IMAGE_HOST = "scontent-fra5-1.xx.fbcdn.net"
PANORAMAX_IMAGE_HOST = "panoramax.openstreetmap.fr"
WMS_HOSTS = ("geodienste.hamburg.de", "service.gdi-sh.de", "gdi.berlin.de")
CALLS: list[str] = []

# Schild an der Fassade je Standort (gerundete Koordinate des Sitzes)
SIGNS = {(53.5448, 9.9662): ("POLARSTERN LOGISTIK", (52, 86, 120)), (54.3233, 10.1394): ("NORDLICHT MÖBELWERK", (120, 72, 40)),
         (52.5163, 13.3889): ("", (150, 140, 120))}


def _center(query: dict) -> tuple[float, float]:
    west, south, east, north = (float(v) for v in query["bbox"][0].split(","))
    return (south + north) / 2, (west + east) / 2


def _offset(lat: float, lon: float, dx: float, dy: float) -> tuple[float, float]:
    return lat + dy / 110_574, lon + dx / (111_320 * math.cos(math.radians(lat)))


def mapillary(request: httpx.Request) -> httpx.Response:
    CALLS.append(str(request.url))
    if request.headers.get("authorization") != f"OAuth {MAPILLARY_TOKEN}":
        return httpx.Response(401, json={"error": {"message": "Invalid OAuth access token", "code": 190}})
    if "access_token" in request.url.query.decode():
        return httpx.Response(400, json={"error": {"message": "Schlüssel gehört in den Header"}})
    query = parse_qs(request.url.query.decode())
    lat, lon = _center(query)
    key = (round(lat, 4), round(lon, 4))
    if key == (52.5163, 13.3889):
        return httpx.Response(200, json={"data": []})  # Wohnstraße in Berlin: keine Mapillary-Fotos
    items = []
    # (Versatz Ost/Nord in Metern, Blickrichtung, Aufnahme in ms, Panorama)
    shots = [((0, -42), 2, 1_719_820_800_000, False),     # 2024-07-01, südlich, Blick nach Norden aufs Gebäude
             ((2, -44), 8, 1_719_820_805_000, False),     # derselbe Fleck – wird aussortiert
             ((-48, -30), 55, 1_656_633_600_000, False),  # 2022-07-01, Südwesten, Blick nach Nordost
             ((55, 10), 270, 1_593_561_600_000, False),   # 2020-07-01, Osten, Blick nach Westen
             ((20, 60), 90, 1_719_820_810_000, False),    # Blick vom Gebäude weg
             ((300, 300), 0, 1_719_820_820_000, False)]   # außerhalb des Umkreises
    for index, ((dx, dy), angle, taken, pano) in enumerate(shots):
        plat, plon = _offset(lat, lon, dx, dy)
        items.append({"id": f"91000000000{index}", "captured_at": taken, "compass_angle": angle,
                      "computed_compass_angle": angle, "is_pano": pano,
                      "geometry": {"type": "Point", "coordinates": [plon, plat]},
                      "computed_geometry": {"type": "Point", "coordinates": [plon, plat]},
                      "creator": {"id": "1", "username": "hafenfoto"},
                      "thumb_1024_url": f"https://{MAPILLARY_IMAGE_HOST}/m1/{key[0]}_{key[1]}_{index}.jpg?stp=x&oh=abc"})
    return httpx.Response(200, json={"data": items})


def panoramax(request: httpx.Request) -> httpx.Response:
    CALLS.append(str(request.url))
    query = parse_qs(request.url.query.decode())
    lat, lon = _center(query)
    key = (round(lat, 4), round(lon, 4))
    features = []
    if key in ((52.5163, 13.3889), (54.3233, 10.1394)):
        plat, plon = _offset(lat, lon, -6, -24)
        features.append({"type": "Feature", "id": "b7c1e2d0-5a1f-4c3e-9f0a-panoramax0001",
                         "geometry": {"type": "Point", "coordinates": [plon, plat]},
                         "properties": {"datetime": "2023-05-14T10:21:00+00:00", "view:azimuth": 12,
                                        "license": "CC-BY-SA-4.0"},
                         "providers": [{"name": "strassenbild", "roles": ["producer"]}],
                         "assets": {"sd": {"href": f"https://{PANORAMAX_IMAGE_HOST}/derivates/{key[0]}_{key[1]}/sd.jpg",
                                           "type": "image/jpeg"},
                                    "thumb": {"href": f"https://{PANORAMAX_IMAGE_HOST}/derivates/x/thumb.jpg"}}})
    return httpx.Response(200, json={"type": "FeatureCollection", "features": features, "links": []})


def facade(sign: str, color: tuple[int, int, int], seed: int) -> bytes:
    """Gezeichnetes Straßenfoto: Himmel, Fassade mit Fenstern, Schild, Gehweg."""
    from PIL import Image, ImageDraw

    rng = random.Random(seed)
    w, h = 1024, 768
    image = Image.new("RGB", (w, h), (176, 204, 228))
    draw = ImageDraw.Draw(image)
    top = 150 + rng.randint(-30, 30)
    draw.rectangle([60, top, w - 60, h - 170], fill=color)
    for row in range(3):
        for col in range(7):
            x, y = 110 + col * 125, top + 60 + row * 110
            if y + 70 < h - 230:
                draw.rectangle([x, y, x + 70, y + 70], fill=(70, 86, 100))
    if sign:
        draw.rectangle([w // 2 - 230, top + 12, w // 2 + 230, top + 52], fill=(245, 245, 240))
        draw.text((w // 2 - 200, top + 22), sign, fill=(20, 30, 40))
    draw.rectangle([0, h - 170, w, h], fill=(120, 120, 118))
    draw.rectangle([0, h - 120, w, h], fill=(70, 72, 74))
    buffer = io.BytesIO()
    image.save(buffer, "JPEG", quality=85)
    return buffer.getvalue()


def street_image(request: httpx.Request) -> httpx.Response:
    CALLS.append(str(request.url))
    path = request.url.path
    sign, color = next((v for k, v in SIGNS.items() if f"{k[0]}_{k[1]}" in path), ("", (150, 140, 120)))
    return httpx.Response(200, content=facade(sign, color, zlib.crc32(path.encode()) % 1000), headers={"Content-Type": "image/jpeg"})


CAPABILITIES = """<?xml version="1.0" encoding="UTF-8"?>
<WMS_Capabilities version="1.3.0" xmlns="http://www.opengis.net/wms">
  <Service><Name>WMS</Name><Title>Digitale Orthophotos (Test)</Title></Service>
  <Capability>
    <Request><GetMap><Format>image/jpeg</Format></GetMap></Request>
    <Layer>
      <Title>Luftbilder</Title>
      <CRS>EPSG:25832</CRS><CRS>EPSG:4326</CRS><CRS>EPSG:3857</CRS>
      <Layer queryable="0"><Name>dop20_info</Name><Title>DOP Bildflugdaten</Title></Layer>
      <Layer queryable="0"><Name>dop20_cir</Name><Title>DOP20 Farbinfrarot</Title></Layer>
      <Layer queryable="0"><Name>dop20_rgb_2019</Name><Title>DOP20 farbig 2019</Title></Layer>
      <Layer queryable="0"><Name>dop20_rgb</Name><Title>DOP20 farbig 2024</Title></Layer>
    </Layer>
  </Capability>
</WMS_Capabilities>"""


def aerial(lat: float, lon: float, half: float = 210, px: int = 1024) -> bytes:
    """Gezeichnetes Luftbild aus dem Overpass-Fixture: Asphalt, Gehwege, Dächer mit Schatten, Bäume, Wasser."""
    from PIL import Image, ImageDraw, ImageFilter

    from . import osint_fixtures as fx

    key = (round(lat, 4), round(lon, 4))
    tags, size = fx.OVERPASS_HQ.get(key, (None, (62, 34)))
    elements = fx.overpass_elements(lat, lon, tags, size)
    kx, ky = 111_320 * math.cos(math.radians(lat)), 110_574
    k = px / (2 * half)  # Bildpunkte je Meter
    rng = random.Random(11)

    def xy(point: dict, dx: float = 0, dy: float = 0) -> tuple[float, float]:
        x, y = (point["lon"] - lon) * kx + dx, (point["lat"] - lat) * ky + dy
        return (x + half) * k, (half - y) * k

    base = Image.effect_noise((px, px), 40).convert("L").filter(ImageFilter.GaussianBlur(2.2))
    image = Image.merge("RGB", [base.point(lambda v: 88 + v // 6), base.point(lambda v: 100 + v // 6),
                                base.point(lambda v: 70 + v // 7)])
    draw = ImageDraw.Draw(image, "RGBA")
    groups = {"area": [], "road": [], "rail": [], "building": []}
    for element in elements:
        t = element.get("tags") or {}
        groups["building" if "building" in t else "road" if "highway" in t else "rail" if "railway" in t else "area"
               ].append(element)
    for element in groups["area"]:
        t, points = element["tags"], [xy(p) for p in element["geometry"]]
        if t.get("natural") == "water":
            draw.polygon(points, fill=(38, 66, 78))
            for _ in range(120):
                x, y = rng.uniform(min(p[0] for p in points), max(p[0] for p in points)), \
                    rng.uniform(min(p[1] for p in points), max(p[1] for p in points))
                draw.line([(x, y), (x + rng.uniform(4, 14), y)], fill=(70, 98, 108, 60), width=1)
        else:
            draw.polygon(points, fill=(74, 106, 58))
            xs, ys = [p[0] for p in points], [p[1] for p in points]
            for _ in range(int((max(xs) - min(xs)) * (max(ys) - min(ys)) / 260)):
                x, y, r = rng.uniform(min(xs), max(xs)), rng.uniform(min(ys), max(ys)), rng.uniform(4, 9) * k / 2.4
                draw.ellipse([x - r + r * .35, y - r + r * .35, x + r + r * .35, y + r + r * .35], fill=(20, 30, 18, 120))
                draw.ellipse([x - r, y - r, x + r, y + r], fill=(46 + rng.randint(0, 20), 82 + rng.randint(0, 24), 40))
                draw.ellipse([x - r * .5, y - r * .7, x + r * .2, y], fill=(90, 128, 70, 90))
    for element in groups["road"]:
        points = [xy(p) for p in element["geometry"]]
        wide = element["tags"].get("highway") == "secondary"
        draw.line(points, fill=(168, 166, 160), width=round((16 if wide else 12) * k))  # Gehwege
        draw.line(points, fill=(66, 68, 72), width=round((11 if wide else 7.5) * k))    # Fahrbahn
        if wide:
            (x1, y1), (x2, y2) = points[0], points[-1]
            steps = int(math.hypot(x2 - x1, y2 - y1) / (6 * k))
            for i in range(0, steps, 2):
                a, b = i / steps, (i + 1) / steps
                draw.line([(x1 + (x2 - x1) * a, y1 + (y2 - y1) * a), (x1 + (x2 - x1) * b, y1 + (y2 - y1) * b)],
                          fill=(236, 236, 230), width=max(1, round(0.25 * k)))
    for element in groups["rail"]:
        points = [xy(p) for p in element["geometry"]]
        draw.line(points, fill=(120, 112, 100), width=round(5 * k))
        for off in (-0.8, 0.8):
            draw.line([(x, y + off * k) for x, y in points], fill=(70, 66, 62), width=max(1, round(0.3 * k)))
    shadows = Image.new("L", (px, px), 0)
    shade_draw = ImageDraw.Draw(shadows)
    for element in groups["building"]:  # Schatten zuerst: Sonne aus Südwesten, Schatten fällt nach Nordosten
        t = element["tags"]
        height = float(t.get("building:levels", 3)) * 3.1
        ring = element["geometry"]
        sx = sy = height * 0.45
        shade_draw.polygon([xy(p, sx, sy) for p in ring], fill=120)
        for a, b in zip(ring, ring[1:]):
            shade_draw.polygon([xy(a), xy(b), xy(b, sx, sy), xy(a, sx, sy)], fill=120)
    image.paste((12, 16, 14), (0, 0), shadows.filter(ImageFilter.GaussianBlur(1.2)))
    draw = ImageDraw.Draw(image, "RGBA")
    for element in groups["building"]:
        t = element["tags"]
        points = [xy(p) for p in element["geometry"]]
        kind = t["building"]
        xs, ys = [p[0] for p in points], [p[1] for p in points]
        if kind in ("house", "detached", "terrace"):
            draw.polygon(points, fill=(150, 78, 60))
            cy = (min(ys) + max(ys)) / 2
            draw.polygon([(min(xs), min(ys)), (max(xs), min(ys)), (max(xs), cy), (min(xs), cy)], fill=(176, 96, 74))
            draw.line([(min(xs), cy), (max(xs), cy)], fill=(110, 56, 44), width=max(1, round(0.5 * k)))
        else:
            shade = rng.randint(150, 196) if element.get("id") != 5000 else 206
            draw.polygon(points, fill=(shade, shade, shade + 4), outline=(90, 92, 96))
            inset = 1.2 * k
            draw.polygon([(min(xs) + inset, min(ys) + inset), (max(xs) - inset, min(ys) + inset),
                          (max(xs) - inset, max(ys) - inset), (min(xs) + inset, max(ys) - inset)],
                         outline=(shade - 30, shade - 30, shade - 26))
            if element.get("id") == 5000 and kind in ("warehouse", "industrial"):  # Oberlichter der Halle
                for i in range(1, 7):
                    x = min(xs) + (max(xs) - min(xs)) * i / 7
                    draw.rectangle([x - 0.8 * k, min(ys) + 3 * k, x + 0.8 * k, max(ys) - 3 * k], fill=(130, 150, 168))
                for i in range(5):  # Laderampen an der Südseite
                    x = min(xs) + (max(xs) - min(xs)) * (i + 1) / 6
                    draw.rectangle([x - 1.6 * k, max(ys), x + 1.6 * k, max(ys) + 2.2 * k], fill=(96, 98, 104))
            for _ in range(max(1, int((max(xs) - min(xs)) * (max(ys) - min(ys)) / (900 * k * k / 6)))):
                x, y = rng.uniform(min(xs) + 3 * k, max(xs) - 3 * k), rng.uniform(min(ys) + 3 * k, max(ys) - 3 * k)
                draw.rectangle([x, y, x + 2.4 * k, y + 1.6 * k], fill=(118, 120, 126))  # Lüftungsanlagen
    noise = Image.effect_noise((px, px), 22).convert("RGB")
    image = Image.blend(image, noise, 0.06).filter(ImageFilter.GaussianBlur(0.5))
    buffer = io.BytesIO()
    image.save(buffer, "JPEG", quality=88)
    return buffer.getvalue()


def wms(request: httpx.Request) -> httpx.Response:
    CALLS.append(str(request.url))
    query = {k.upper(): v[0] for k, v in parse_qs(request.url.query.decode()).items()}
    if query.get("REQUEST") == "GetCapabilities":
        return httpx.Response(200, content=CAPABILITIES.encode(), headers={"Content-Type": "text/xml"})
    if query.get("REQUEST") == "GetMap":
        if query.get("LAYERS") != "dop20_rgb" or query.get("CRS") != "EPSG:4326":
            return httpx.Response(200, content=b"<ServiceExceptionReport>LayerNotDefined</ServiceExceptionReport>",
                                  headers={"Content-Type": "application/vnd.ogc.se_xml"})
        south, west, north, east = (float(v) for v in query["BBOX"].split(","))  # 1.3.0 + EPSG:4326: Breite zuerst
        half = (north - south) * 110_574 / 2
        return httpx.Response(200, content=aerial((south + north) / 2, (west + east) / 2, half, int(query["WIDTH"])),
                              headers={"Content-Type": "image/jpeg"})
    return httpx.Response(400, text="unbekannte Anfrage")


def handle(request: httpx.Request) -> httpx.Response | None:
    host = request.url.host
    if host == "graph.mapillary.com":
        return mapillary(request)
    if host == "api.panoramax.xyz":
        return panoramax(request)
    if host in (MAPILLARY_IMAGE_HOST, PANORAMAX_IMAGE_HOST):
        return street_image(request)
    if host in WMS_HOSTS:
        return wms(request)
    return None
