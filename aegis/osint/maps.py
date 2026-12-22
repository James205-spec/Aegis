"""Orte finden und kleine Kartenansichten zeichnen – für die Standortangabe der Personenprüfung.

- **Ortssuche** über Nominatim (OpenStreetMap): Aus „Dörpstedt“ wird eine Koordinate mit Gemeinde, Kreis und Land.
- **Kartenansicht** aus den Standard-Kacheln von OpenStreetMap: Ægis setzt höchstens zwölf Kacheln zu einem Bild
  zusammen, zeichnet den Suchradius und die Orte der Kandidaten ein und nennt die Quelle („© OpenStreetMap-
  Mitwirkende“). Kacheln werden einen Tag im Speicher gehalten – so bleibt die Last für die OSM-Server gering
  (Tile Usage Policy). Ist der Kachelserver nicht erreichbar, entsteht eine schlichte Karte ohne Hintergrund.
"""
from __future__ import annotations

import asyncio
import io
import math
import time
from typing import Any

from .net import OsintHttp, SourceError

NOMINATIM = "https://nominatim.openstreetmap.org/search"
TILES = "https://tile.openstreetmap.org/{z}/{x}/{y}.png"
TILE = 256
ATTRIBUTION = "© OpenStreetMap-Mitwirkende"
_TILE_CACHE: dict[tuple[int, int, int], tuple[float, bytes]] = {}
_TILE_TTL = 86400
_TILE_LIMIT = 400
PLACE_KEYS = ("village", "town", "city", "municipality", "hamlet", "suburb", "city_district")


class MapError(Exception):
    pass


def _place(item: dict) -> dict | None:
    try:
        lat, lon = float(item["lat"]), float(item["lon"])
    except (KeyError, TypeError, ValueError):
        return None
    address = item.get("address") or {}
    name = next((str(address[k]) for k in PLACE_KEYS if address.get(k)), "") or str(item.get("name") or "")
    box = item.get("boundingbox") or []
    try:
        south, north, west, east = (float(v) for v in box[:4])
        extent_km = max(1.0, round(_km(south, west, north, east) / 2, 1))
    except (TypeError, ValueError):
        extent_km = 3.0
    return {"label": str(item.get("display_name") or name)[:200], "name": name[:80], "lat": round(lat, 6),
            "lon": round(lon, 6), "kind": str(item.get("addresstype") or item.get("type") or ""),
            "county": str(address.get("county") or "")[:80], "state": str(address.get("state") or "")[:80],
            "postcode": str(address.get("postcode") or "")[:10],
            "country": str(address.get("country_code") or "").upper()[:2], "extent_km": extent_km}


async def places(http: OsintHttp, query: str, limit: int = 5) -> list[dict]:
    """Ortssuche: bis zu ``limit`` Treffer mit Koordinate, Gemeinde, Kreis und Land."""
    text = " ".join((query or "").split())[:120]
    if len(text) < 2:
        return []
    data = await http.json("osm", NOMINATIM, {"q": text, "format": "jsonv2", "addressdetails": 1, "limit": limit,
                                               "accept-language": "de"})
    out = []
    for item in data if isinstance(data, list) else []:
        place = _place(item) if isinstance(item, dict) else None
        if place and not any(abs(p["lat"] - place["lat"]) < 1e-4 and abs(p["lon"] - place["lon"]) < 1e-4 for p in out):
            out.append(place)
    return out[:limit]


async def locate(http: OsintHttp, city: str, country: str = "") -> dict | None:
    """Erster Treffer zu einem Ortsnamen (z. B. Wohnort aus dem Handelsregister)."""
    found = await places(http, f"{city}, {country}" if country else city, 1)
    return found[0] if found else None


def _km(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    a1, o1, a2, o2 = map(math.radians, (lat1, lon1, lat2, lon2))
    h = math.sin((a2 - a1) / 2) ** 2 + math.cos(a1) * math.cos(a2) * math.sin((o2 - o1) / 2) ** 2
    return 6371 * 2 * math.asin(min(1.0, math.sqrt(h)))


def km(a: dict, b: dict) -> float:
    return round(_km(a["lat"], a["lon"], b["lat"], b["lon"]), 1)


# --- Kartenbild -------------------------------------------------------------------------------------------------
def _world(lat: float, lon: float, zoom: int) -> tuple[float, float]:
    """Koordinate → Pixel in der Weltkarte der Zoomstufe (Web-Mercator)."""
    scale = TILE * 2 ** zoom
    lat = max(-85.05, min(85.05, lat))
    x = (lon + 180) / 360 * scale
    s = math.sin(math.radians(lat))
    y = (0.5 - math.log((1 + s) / (1 - s)) / (4 * math.pi)) * scale
    return x, y


def zoom_for(lat: float, radius_km: float, height: int, points: list[dict] | None = None, center: dict | None = None,
             width: int = 640) -> int:
    """Zoomstufe, bei der der Radius etwa ein Drittel der Bildhöhe einnimmt und alle Punkte sichtbar sind."""
    for zoom in range(15, 3, -1):
        metres_per_px = 156543.03 * math.cos(math.radians(lat)) / 2 ** zoom
        if radius_km * 1000 / metres_per_px > height * 0.36:
            continue
        if points and center:
            cx, cy = _world(center["lat"], center["lon"], zoom)
            if any(abs(_world(p["lat"], p["lon"], zoom)[0] - cx) > width / 2 - 24
                   or abs(_world(p["lat"], p["lon"], zoom)[1] - cy) > height / 2 - 30 for p in points):
                continue
        return zoom
    return 4


async def _tile(http: OsintHttp | None, z: int, x: int, y: int) -> bytes | None:
    key = (z, x % (2 ** z), y)
    hit = _TILE_CACHE.get(key)
    if hit and hit[0] > time.time():
        return hit[1]
    if http is None:
        return None
    try:
        response = await http.get("osm", TILES.format(z=key[0], x=key[1], y=key[2]), timeout=12)
    except SourceError:
        return None
    if not response.headers.get("content-type", "image/png").startswith("image/"):
        return None
    if len(_TILE_CACHE) >= _TILE_LIMIT:
        for old in sorted(_TILE_CACHE, key=lambda k: _TILE_CACHE[k][0])[:_TILE_LIMIT // 4]:
            _TILE_CACHE.pop(old, None)
    _TILE_CACHE[key] = (time.time() + _TILE_TTL, response.content)
    return response.content


def _font(size: int, bold: bool = False):
    from PIL import ImageFont

    from ..agent.documents import FONT_DIR

    for name in (("DejaVuSans-Bold.ttf", "NotoSans-Bold.ttf") if bold else ("DejaVuSans.ttf", "NotoSans-Regular.ttf")):
        try:
            return ImageFont.truetype(str(FONT_DIR / name), size)
        except OSError:
            continue
    try:
        return ImageFont.truetype("DejaVuSans-Bold.ttf" if bold else "DejaVuSans.ttf", size)
    except OSError:
        return ImageFont.load_default()


async def render(http: OsintHttp | None, center: dict, radius_km: float = 0, markers: list[dict] | None = None,
                 width: int = 640, height: int = 360, scale: int = 2) -> bytes:
    """Kartenbild als PNG. ``markers``: [{lat, lon, label, kind: "ziel"|"kandidat"|"bild"}]."""
    from PIL import Image, ImageDraw

    markers = [m for m in markers or [] if isinstance(m.get("lat"), (int, float)) and isinstance(m.get("lon"), (int, float))]
    if not isinstance(center.get("lat"), (int, float)) or not isinstance(center.get("lon"), (int, float)):
        raise MapError("Ohne Koordinate keine Karte.")
    radius_km = max(0.0, min(float(radius_km or 0), 300.0))
    zoom = zoom_for(center["lat"], max(radius_km, 0.6), height, markers, center, width)
    cx, cy = _world(center["lat"], center["lon"], zoom)
    left, top = cx - width / 2, cy - height / 2
    first_x, first_y = int(left // TILE), int(top // TILE)
    last_x, last_y = int((left + width) // TILE), int((top + height) // TILE)
    coords = [(tx, ty) for tx in range(first_x, last_x + 1) for ty in range(first_y, last_y + 1)
              if 0 <= ty < 2 ** zoom][:12]
    tiles = await asyncio.gather(*(_tile(http, zoom, tx, ty) for tx, ty in coords))
    canvas = Image.new("RGB", (width, height), (232, 236, 242))
    draw = ImageDraw.Draw(canvas)
    loaded = 0
    for (tx, ty), data in zip(coords, tiles):
        if not data:
            continue
        try:
            tile = Image.open(io.BytesIO(data)).convert("RGB")
        except Exception:  # noqa: BLE001 – kaputte Kachel überspringen
            continue
        canvas.paste(tile, (int(tx * TILE - left), int(ty * TILE - top)))
        loaded += 1
    if not loaded:  # schlichter Hintergrund mit Raster
        for gx in range(0, width, 40):
            draw.line([(gx, 0), (gx, height)], fill=(220, 225, 233))
        for gy in range(0, height, 40):
            draw.line([(0, gy), (width, gy)], fill=(220, 225, 233))
    big = canvas.resize((width * scale, height * scale), Image.LANCZOS) if scale > 1 else canvas
    overlay = Image.new("RGBA", big.size, (0, 0, 0, 0))
    od = ImageDraw.Draw(overlay)
    s = scale

    def px(lat: float, lon: float) -> tuple[float, float]:
        x, y = _world(lat, lon, zoom)
        return (x - left) * s, (y - top) * s

    if radius_km:
        metres_per_px = 156543.03 * math.cos(math.radians(center["lat"])) / 2 ** zoom
        r = radius_km * 1000 / metres_per_px * s
        x, y = px(center["lat"], center["lon"])
        od.ellipse([x - r, y - r, x + r, y + r], fill=(36, 99, 216, 38), outline=(36, 99, 216, 210), width=3 * s // 2)
    big = Image.alpha_composite(big.convert("RGBA"), overlay)
    draw = ImageDraw.Draw(big)
    label_font, small = _font(13 * s, True), _font(10 * s)
    colors = {"ziel": (36, 99, 216), "kandidat": (111, 79, 224), "bild": (232, 130, 12), "treffer": (23, 166, 115)}
    labels: list[tuple[float, float, str]] = []
    for marker in sorted(markers, key=lambda m: m.get("kind") == "ziel"):
        x, y = px(marker["lat"], marker["lon"])
        color = colors.get(marker.get("kind", "kandidat"), colors["kandidat"])
        r = 11 * s
        draw.ellipse([x - r, y - r - 14 * s, x + r, y + r - 14 * s], fill=color, outline=(255, 255, 255), width=2 * s)
        draw.polygon([(x - 6 * s, y - 6 * s), (x + 6 * s, y - 6 * s), (x, y)], fill=color)
        text = str(marker.get("badge") or "")[:2]
        if text:
            tw = draw.textlength(text, font=label_font)
            draw.text((x - tw / 2, y - 14 * s - 8 * s), text, font=label_font, fill=(255, 255, 255))
        if marker.get("label"):  # der angegebene Standort wird zuerst beschriftet
            labels.insert(0 if marker.get("kind") == "ziel" else len(labels), (x, y, str(marker["label"])[:34]))
    # Beschriftungen zuletzt und ohne Überlappung: rechts oben, links oben, rechts unten, links unten, dann versetzt
    placed: list[tuple[float, float, float, float]] = []
    named: list[tuple[float, float, str]] = []
    for x, y, label in labels:
        if any(t == label and abs(x - nx) < 30 * s and abs(y - ny) < 30 * s for nx, ny, t in named):
            continue  # gleicher Ort, gleicher Name (Standort und Wohnort laut Register) – nur einmal beschriften
        named.append((x, y, label))
        tw = draw.textlength(label, font=small)
        w, hgt = tw + 8 * s, 16 * s
        options = [(x + 10 * s, y - 32 * s), (x - 10 * s - w, y - 32 * s), (x + 10 * s, y + 2 * s), (x - 10 * s - w, y + 2 * s)]
        options += [(x + 10 * s, y - 32 * s - k * 18 * s) for k in range(1, 4)]
        box = None
        for bx, by in options:
            bx = min(max(bx, 2 * s), big.width - w - 2 * s)
            by = min(max(by, 2 * s), big.height - hgt - 18 * s)
            candidate = (bx, by, bx + w, by + hgt)
            if not any(candidate[0] < o[2] and o[0] < candidate[2] and candidate[1] < o[3] and o[1] < candidate[3] for o in placed):
                box = candidate
                break
        box = box or candidate
        placed.append(box)
        draw.rounded_rectangle(box, 4 * s, fill=(255, 255, 255))
        draw.text((box[0] + 4 * s, box[1] + 1 * s), label, font=small, fill=(15, 26, 46))
    note = ATTRIBUTION if loaded else f"{ATTRIBUTION} · Kartenkacheln nicht erreichbar"
    tw = draw.textlength(note, font=small)
    draw.rectangle([big.width - tw - 10 * s, big.height - 16 * s, big.width, big.height], fill=(255, 255, 255))
    draw.text((big.width - tw - 5 * s, big.height - 15 * s), note, font=small, fill=(70, 80, 106))
    out = io.BytesIO()
    big.convert("RGB").save(out, "PNG", optimize=True)
    return out.getvalue()


def near_km(location: dict | None) -> float:
    """Bis zu welcher Entfernung die Karte einer Personenprüfung Orte zeigt (weiter entfernte stehen in der Legende)."""
    return max(float((location or {}).get("radius_km") or 10) * 4, 50.0)


def static_markers(location: dict | None, candidates: list[dict], image_gps: dict | None = None) -> list[dict]:
    """Marker für eine Recherche: angegebener Standort, Orte der Kandidaten, Aufnahmeort des Bildes.

    Mit Standort bleibt die Karte auf die Umgebung gerichtet – weit entfernte Wohnorte (gleichnamige Personen in
    anderen Städten) zeigt die Oberfläche als Liste unter der Karte."""
    out: list[dict[str, Any]] = []
    limit = near_km(location) if location else None

    def near(point: dict) -> bool:
        return limit is None or km(point, location) <= limit

    if location:
        out.append({"lat": location["lat"], "lon": location["lon"], "kind": "ziel", "label": location.get("name") or "",
                    "badge": ""})
    for c in candidates:
        geo = c.get("geo") or {}
        if isinstance(geo.get("lat"), (int, float)) and near(geo):
            out.append({"lat": geo["lat"], "lon": geo["lon"], "kind": "kandidat", "badge": str(c["n"]),
                        "label": c.get("city") or ""})
    if image_gps and near(image_gps):
        out.append({"lat": image_gps["lat"], "lon": image_gps["lon"], "kind": "bild", "badge": "B",
                    "label": "Aufnahmeort"})
    return out
