"""Standort eines Unternehmens: Anschrift verorten und die Umgebung als 3D-Szene aufbauen.

Datengrundlage ist ausschließlich OpenStreetMap (© OpenStreetMap-Mitwirkende, Open Database License):
- Nominatim wandelt die Registeranschrift in eine Koordinate um (eine Anfrage je Recherche, 30 Tage
  zwischengespeichert – die Nutzungsregeln erlauben höchstens eine Anfrage je Sekunde).
- Die Overpass-API liefert Gebäudegrundrisse mit Höhe bzw. Geschosszahl, Straßen, Wasser- und Grünflächen im
  Umkreis. Daraus entsteht ein Modell in Metern rund um den Firmensitz.

Dieses Modul ruft selbst keine Bilder ab. Das Modell zeigt Gebäudeformen, wie sie in jeder Karte stehen – keine
Personen, Fahrzeuge oder Innenräume. Straßenfotos und das amtliche Luftbild lädt ``siteview`` (nie Live- oder
Verkehrskameras).
"""
from __future__ import annotations

import math
import re
from typing import Any

from .net import OsintHttp, SourceDisabled, SourceError
from .report import Report

NOMINATIM = "https://nominatim.openstreetmap.org/search"
OVERPASS = "https://overpass-api.de/api/interpreter"
# Öffentliche Spiegel derselben Daten – die Hauptinstanz ist oft überlastet (429, 504 oder leere Antwort mit „remark“)
OVERPASS_MIRRORS = ("https://overpass.kumi.systems/api/interpreter", "https://overpass.private.coffee/api/interpreter")
ATTRIBUTION = "© OpenStreetMap-Mitwirkende (ODbL)"
COPYRIGHT_URL = "https://www.openstreetmap.org/copyright"
RADIUS = 210
LEVEL_HEIGHT = 3.1
MAX_BUILDINGS, MAX_ROADS, MAX_AREAS = 420, 220, 60

# Geschätzte Höhe in Metern, wenn weder Höhe noch Geschosse eingetragen sind
DEFAULT_HEIGHT = {"house": 7, "detached": 7, "semidetached_house": 7, "bungalow": 4, "terrace": 8, "residential": 10,
                  "apartments": 15, "dormitory": 13, "garage": 3, "garages": 3, "shed": 3, "hut": 3, "carport": 3,
                  "roof": 4, "kiosk": 3, "industrial": 9, "warehouse": 9, "hangar": 10, "retail": 8, "supermarket": 7,
                  "commercial": 13, "office": 16, "hotel": 18, "hospital": 16, "school": 11, "university": 14,
                  "church": 20, "cathedral": 32, "train_station": 12, "parking": 9, "silo": 18, "barn": 7,
                  "farm_auxiliary": 6, "greenhouse": 4, "civic": 12, "public": 12, "government": 14}
KIND_LABEL = {"house": "Wohnhaus", "detached": "Einfamilienhaus", "semidetached_house": "Doppelhaushälfte",
              "bungalow": "Bungalow", "terrace": "Reihenhaus", "residential": "Wohngebäude",
              "apartments": "Mehrfamilienhaus", "dormitory": "Wohnheim", "garage": "Garage", "garages": "Garagen",
              "shed": "Schuppen", "hut": "Hütte", "carport": "Carport", "industrial": "Industriegebäude",
              "warehouse": "Lagerhalle", "retail": "Ladengebäude", "supermarket": "Supermarkt",
              "commercial": "Gewerbegebäude", "office": "Bürogebäude", "hotel": "Hotel", "hangar": "Halle",
              "school": "Schule", "university": "Hochschulgebäude", "church": "Kirche", "civic": "öffentliches Gebäude",
              "public": "öffentliches Gebäude", "government": "Behördengebäude", "farm_auxiliary": "Wirtschaftsgebäude",
              "barn": "Scheune", "greenhouse": "Gewächshaus", "parking": "Parkhaus", "yes": "Gebäude"}
RESIDENTIAL = {"house", "detached", "semidetached_house", "bungalow", "terrace", "residential", "apartments",
               "dormitory"}
ANCILLARY = {"garage", "garages", "shed", "hut", "carport", "roof", "kiosk", "greenhouse", "farm_auxiliary", "barn"}
ROAD_WIDTH = {"motorway": 16, "trunk": 14, "primary": 12, "secondary": 10, "tertiary": 8.5, "residential": 6.5,
              "unclassified": 6.5, "living_street": 5.5, "service": 4, "pedestrian": 5, "footway": 1.8,
              "cycleway": 2, "path": 1.5, "track": 2.5}
ROADS = "|".join(k for k in ROAD_WIDTH)


def _number(value: Any) -> float | None:
    match = re.match(r"\s*(-?\d+(?:[.,]\d+)?)", str(value or ""))
    return float(match.group(1).replace(",", ".")) if match else None


def area(points: list[list[float]]) -> float:
    total = 0.0
    for (x1, y1), (x2, y2) in zip(points, points[1:] + points[:1]):
        total += x1 * y2 - x2 * y1
    return abs(total) / 2


def centroid(points: list[list[float]]) -> tuple[float, float]:
    return sum(p[0] for p in points) / len(points), sum(p[1] for p in points) / len(points)


def contains(points: list[list[float]], x: float, y: float) -> bool:
    inside = False
    for (x1, y1), (x2, y2) in zip(points, points[1:] + points[:1]):
        if (y1 > y) != (y2 > y) and x < (x2 - x1) * (y - y1) / (y2 - y1) + x1:
            inside = not inside
    return inside


def distance(points: list[list[float]], x: float, y: float) -> float:
    """Abstand eines Punkts zum Rand eines Vielecks (0, wenn er darin liegt)."""
    if contains(points, x, y):
        return 0.0
    best = math.inf
    for (x1, y1), (x2, y2) in zip(points, points[1:] + points[:1]):
        dx, dy = x2 - x1, y2 - y1
        length = dx * dx + dy * dy
        t = 0.0 if not length else max(0.0, min(1.0, ((x - x1) * dx + (y - y1) * dy) / length))
        best = min(best, math.hypot(x - (x1 + t * dx), y - (y1 + t * dy)))
    return best


class Projection:
    """Breite/Länge → Meter östlich/nördlich des Mittelpunkts (für wenige hundert Meter genau genug)."""

    def __init__(self, lat: float, lon: float):
        self.lat, self.lon = lat, lon
        self.kx = 111_320 * math.cos(math.radians(lat))
        self.ky = 110_574

    def xy(self, lat: float, lon: float) -> list[float]:
        return [round((lon - self.lon) * self.kx, 1), round((lat - self.lat) * self.ky, 1)]

    def ring(self, geometry: list[dict]) -> list[list[float]]:
        points = [self.xy(p["lat"], p["lon"]) for p in geometry or [] if isinstance(p, dict) and "lat" in p]
        if len(points) > 1 and points[0] == points[-1]:
            points.pop()
        return points


def building_height(tags: dict) -> tuple[float, float, int | None, bool]:
    """(Höhe, Unterkante, Geschosse, geschätzt)."""
    kind = tags.get("building") or tags.get("building:part") or "yes"
    levels = _number(tags.get("building:levels"))
    height = _number(tags.get("height") or tags.get("building:height"))
    base = _number(tags.get("min_height")) or (_number(tags.get("building:min_level")) or 0) * LEVEL_HEIGHT
    estimated = False
    if height is None and levels is not None:
        height = levels * LEVEL_HEIGHT + (_number(tags.get("roof:levels")) or 0) * LEVEL_HEIGHT * 0.6 + base
    if height is None:
        height = DEFAULT_HEIGHT.get(kind, 9) + base
        estimated = True
    height = max(2.5, min(float(height), 400.0))
    return round(height, 1), round(min(base, height - 1), 1), int(levels) if levels else None, estimated


def overpass_query(lat: float, lon: float, radius: int = RADIUS) -> str:
    around = f"(around:{radius},{lat:.6f},{lon:.6f})"
    return ("[out:json][timeout:25];("
            f'way["building"]{around};relation["building"]{around};way["building:part"]{around};'
            f'way["highway"~"^({ROADS})$"]{around};'
            f'way["natural"~"^(water|wood)$"]{around};way["waterway"~"^(river|canal|dock|riverbank)$"]{around};'
            f'way["leisure"~"^(park|garden|pitch)$"]{around};way["landuse"~"^(grass|forest|meadow|cemetery|basin)$"]{around};'
            f'way["railway"~"^(rail|tram|light_rail)$"]{around};'
            ");out tags geom;")


def _slim(building: dict) -> dict:
    out = {"p": building["p"], "h": building["h"], "k": building["k"]}
    if building.get("b"):
        out["b"] = building["b"]
    if building.get("n"):
        out["n"] = building["n"]
    if building.get("hq"):
        out["hq"] = True
    return out


def build_scene(elements: list[dict], lat: float, lon: float, radius: int = RADIUS, anchor: tuple[str, int] | None = None
                ) -> dict:
    """Macht aus den OSM-Elementen eine kompakte Szene in Metern. ``anchor``: (Typ, OSM-ID) des verorteten Objekts."""
    proj = Projection(lat, lon)
    buildings, parts, roads, areas, rails = [], [], [], [], []
    for element in elements or []:
        tags = element.get("tags") or {}
        rings = []
        if element.get("type") == "relation":
            rings = [proj.ring(m.get("geometry")) for m in element.get("members") or []
                     if m.get("role") in ("outer", "") and m.get("type") == "way"]
        else:
            rings = [proj.ring(element.get("geometry"))]
        rings = [r for r in rings if len(r) >= 2]
        if not rings:
            continue
        if "building" in tags or "building:part" in tags:
            for ring in rings:
                if len(ring) < 3 or area(ring) < 4:
                    continue
                height, base, levels, estimated = building_height(tags)
                item = {"p": ring, "h": height, "b": base, "k": str(tags.get("building") or tags.get("building:part")),
                        "n": str(tags.get("name") or "")[:60], "l": levels, "e": estimated,
                        "id": f"{element.get('type')}/{element.get('id')}",
                        "addr": " ".join(str(tags.get(k) or "") for k in ("addr:street", "addr:housenumber")).strip()}
                (parts if "building:part" in tags and "building" not in tags else buildings).append(item)
        elif tags.get("highway") in ROAD_WIDTH:
            roads.append({"p": rings[0], "w": ROAD_WIDTH[tags["highway"]], "n": str(tags.get("name") or "")[:50]})
        elif tags.get("railway"):
            rails.append({"p": rings[0]})
        elif tags.get("waterway") in ("river", "canal") and len(rings[0]) >= 2 and rings[0][0] != rings[0][-1] \
                and tags.get("natural") != "water":
            roads.append({"p": rings[0], "w": 9, "n": "", "water": True})
        else:
            kind = "water" if tags.get("natural") == "water" or tags.get("waterway") or tags.get("landuse") == "basin" \
                else "green"
            if len(rings[0]) >= 3:
                areas.append({"p": rings[0], "k": kind})

    def near(item: dict) -> float:
        cx, cy = centroid(item["p"])
        return math.hypot(cx, cy)

    buildings = sorted([b for b in buildings if near(b) <= radius * 1.15], key=near)[:MAX_BUILDINGS]
    hq = None
    if anchor:
        hq = next((b for b in buildings if b["id"] == f"{anchor[0]}/{anchor[1]}"), None)
    if hq is None:
        inside = [b for b in buildings if contains(b["p"], 0, 0)]
        hq = max(inside, key=lambda b: area(b["p"])) if inside else None
    if hq is None and buildings:
        nearest = min(buildings, key=lambda b: distance(b["p"], 0, 0))
        if distance(nearest["p"], 0, 0) <= 35:
            hq = nearest
    drawn = []
    for building in buildings:
        own = [p for p in parts if contains(building["p"], *centroid(p["p"]))]
        if building is hq:
            building["hq"] = True
        if own:  # Gebäudeteile ersetzen den Umriss – sonst stünde ein Klotz über dem gegliederten Modell
            for part in own:
                drawn.append({**part, "hq": True} if building is hq else part)
            if building is hq:
                building["h"] = max(p["h"] for p in own)
                building["l"] = max((p["l"] or 0 for p in own), default=0) or building["l"]
                building["e"] = all(p["e"] for p in own)
        else:
            drawn.append(building)
    scene: dict[str, Any] = {
        "lat": round(lat, 6), "lon": round(lon, 6), "radius": radius, "attribution": ATTRIBUTION,
        "buildings": [_slim(b) for b in drawn],
        "roads": sorted(roads, key=lambda r: -r["w"])[:MAX_ROADS], "rails": rails[:40],
        "areas": sorted(areas, key=lambda a: -area(a["p"]))[:MAX_AREAS],
        "counts": {"buildings": len(buildings), "roads": len(roads)},
        "hq": None,
    }
    if hq is not None:
        footprint = area(hq["p"])
        levels = hq["l"] or max(1, round((hq["h"] - hq["b"]) / LEVEL_HEIGHT))
        cx, cy = centroid(hq["p"])
        scene["hq"] = {"kind": hq["k"], "kind_label": KIND_LABEL.get(hq["k"], "Gebäude"), "name": hq["n"],
                       "height": hq["h"], "levels": int(levels), "levels_known": bool(hq["l"]),
                       "height_estimated": bool(hq["e"]), "footprint": round(footprint), "x": round(cx, 1),
                       "y": round(cy, 1), "floor_area": round(footprint * levels), "address": hq.get("addr", ""),
                       "osm": hq["id"], "residential": hq["k"] in RESIDENTIAL, "ancillary": hq["k"] in ANCILLARY,
                       "offset": round(distance(hq["p"], 0, 0))}
    return scene


def street_variants(street: str) -> list[str]:
    """Schreibweisen einer Straße, die Nominatim eher findet: ohne c/o, Etage, Gebäudeteil; „12-14“ → „12“."""
    text = " ".join((street or "").split())
    out = [text]
    plain = re.sub(r"(?i)\b(?:c/o|z\.\s?hd\.?|zu händen)\s+[^,]+,?\s*", "", text)
    plain = re.sub(r"(?i)[,/]\s*(?:\d+\.?\s*(?:og|etage|stock)|eg|haus\s*\w+|geb(?:äude)?\.?\s*\w+|aufgang\s*\w+|"
                   r"hinterhaus|vorderhaus|büro\s*\w+|raum\s*\w+).*$", "", plain).strip(" ,")
    out.append(plain)
    number = re.match(r"^(.*?\D)\s*(\d+)\s*[a-zA-Z]?\s*(?:[-–/+]|bis)\s*\d+\s*[a-zA-Z]?$", plain)
    if number:
        out.append(f"{number.group(1).strip()} {number.group(2)}")
    lettered = re.match(r"^(.*?\D)\s*(\d+)\s*[a-zA-Z]$", plain)
    if lettered:
        out.append(f"{lettered.group(1).strip()} {lettered.group(2)}")
    out.append(re.sub(r"(?i)str\.(?=\s|$)", "straße", re.sub(r"(?i)(?<=\w)str\.(?=\s|$)", "straße", plain)))
    seen: list[str] = []
    for item in out:
        if item and item not in seen:
            seen.append(item)
    return seen


def _place(item: Any) -> dict | None:
    if not isinstance(item, dict):
        return None
    try:
        lat, lon = float(item["lat"]), float(item["lon"])
    except (KeyError, TypeError, ValueError):
        return None
    return {"lat": lat, "lon": lon, "label": str(item.get("display_name") or "")[:240],
            "category": str(item.get("category") or item.get("class") or ""), "type": str(item.get("type") or ""),
            "osm_type": str(item.get("osm_type") or ""), "osm_id": item.get("osm_id"),
            "precise": str(item.get("addresstype") or item.get("type") or "") in (
                "building", "house", "office", "commercial", "industrial", "retail", "place", "amenity", "shop",
                "apartments", "residential", "yes", "company", "warehouse")}


async def geocode(http: OsintHttp, street: str, postal_code: str, city: str, country: str = "", free: str = ""
                  ) -> dict | None:
    """Anschrift → Koordinate. Erst strukturiert (genauer), dann als freier Text, dann in vereinfachter Schreibweise
    (ohne c/o, Etage, Hausnummernbereich) – und zuletzt nur Postleitzahl und Ort. Dann ist ``coarse`` gesetzt:
    Das Modell zeigt die Ortsmitte, kein bestimmtes Gebäude."""
    params: dict[str, Any] = {"format": "jsonv2", "limit": 1, "addressdetails": 0, "accept-language": "de"}
    attempts: list[tuple[dict, bool]] = []
    if street and city:
        for variant in street_variants(street):
            query = {**params, "street": variant, "city": city}
            if postal_code:
                query["postalcode"] = postal_code
            if country:
                query["country" if len(country) > 2 else "countrycodes"] = country if len(country) > 2 else country.lower()
            attempts.append((query, False))
        if free:
            attempts.insert(1, ({**params, "q": free}, False))
        for variant in street_variants(street)[1:]:
            attempts.append(({**params, "q": ", ".join(p for p in (variant, f"{postal_code} {city}".strip()) if p)}, False))
    else:
        attempts.append(({**params, "q": free or ", ".join(p for p in (street, postal_code, city, country) if p)}, False))
    if city or postal_code:
        attempts.append(({**params, "q": f"{postal_code} {city}".strip() + (f", {country}" if len(country) > 2 else "")},
                         True))
    seen: list[str] = []
    for query, coarse in attempts[:7]:
        fingerprint = repr(sorted(query.items()))
        if fingerprint in seen or not (query.get("q") or query.get("street")):
            continue
        seen.append(fingerprint)
        data = await http.json("osm", NOMINATIM, query, ok=(200,))
        place = _place(data[0] if isinstance(data, list) and data else None)
        if place is None:
            http.forget(NOMINATIM, query)  # „nicht gefunden“ nicht 30 Tage festschreiben
            continue
        if coarse:
            place.update(precise=False, coarse=True)
        return place
    return None


async def overpass(http: OsintHttp, lat: float, lon: float, radius: int = RADIUS) -> list[dict]:
    """Umgebung laden. Die Overpass-API antwortet bei Überlast mit 429/504 – oder mit Status 200, leerer Liste und
    einem „remark“ (Zeitüberschreitung). Beides zählt als Fehlschlag: nächster Spiegel, nichts zwischenspeichern."""
    return await overpass_data(http, overpass_query(lat, lon, radius))


async def overpass_data(http: OsintHttp, query: str) -> list[dict]:
    """Beliebige Overpass-Abfrage mit Ausweich-Spiegeln (siehe ``overpass``). Eine leere Liste ohne „remark“ ist ein
    gültiges Ergebnis (z. B. keine Behörde im Umkreis)."""
    params = {"data": query}
    problem = ""
    for url in (OVERPASS, *OVERPASS_MIRRORS):
        try:
            data = await http.json("osm", url, params, timeout=40)
        except SourceError as exc:
            if isinstance(exc, SourceDisabled):
                raise
            problem = str(exc)
            continue
        elements = data.get("elements") if isinstance(data, dict) else None
        if not isinstance(elements, list) or (not elements and data.get("remark")):
            http.forget(url, params)
            problem = f"Overpass-API: {str((data or {}).get('remark') or 'unvollständige Antwort')[:120]}" \
                if isinstance(data, dict) else "Overpass-API: unvollständige Antwort"
            continue
        return elements
    raise SourceError(problem or "Die Overpass-API ist nicht erreichbar.")


async def investigate(http: OsintHttp, report: Report, name: str, street: str, postal_code: str, city: str,
                      country: str = "", free: str = "") -> dict | None:
    """Verortet die Anschrift, lädt die Umgebung und legt die Szene im Bericht ab."""
    place = await geocode(http, street, postal_code, city, country, free)
    address = free or ", ".join(p for p in (street, " ".join(q for q in (postal_code, city) if q)) if p)
    if place is None:
        report.sections["site"] = {"found": False, "address": address, "reason": "anschrift"}
        report.add("info", "Standort", "Anschrift in OpenStreetMap nicht gefunden",
                   f"„{address}“ ließ sich nicht verorten. Das kann an der Schreibweise liegen – oder daran, dass es "
                   "die Anschrift so nicht gibt.", "Anschrift auf einer Karte nachsehen.")
        return None
    degraded = ""
    try:
        elements = await overpass(http, place["lat"], place["lon"])
    except SourceDisabled:
        raise
    except SourceError as exc:  # Standort bleibt – nur die Gebäude fehlen; Luftbild und Fotos laufen trotzdem
        elements, degraded = [], str(exc)
        report.error("osm", f"Gebäudedaten nicht geladen ({exc}). Das Modell zeigt den Standort ohne Gebäude – "
                            "„Erneut prüfen“ lädt sie nach.")
    anchor = (place["osm_type"], place["osm_id"]) if place["osm_type"] in ("way", "relation") and place["osm_id"] \
        and not place.get("coarse") else None
    scene = build_scene(elements, place["lat"], place["lon"], RADIUS, anchor)
    if place.get("coarse"):
        scene["hq"] = None  # Ortsmitte: kein Gebäude der Firma zuordnen
    cite = report.cite("osm", f"OpenStreetMap: {address}",
                       f"https://www.openstreetmap.org/?mlat={place['lat']:.5f}&mlon={place['lon']:.5f}"
                       f"#map=18/{place['lat']:.5f}/{place['lon']:.5f}")
    scene.update({"found": True, "address": address, "label": place["label"], "name": name, "cite": cite,
                  "precise": place["precise"], "coarse": bool(place.get("coarse")), "degraded": degraded,
                  "map_url": f"https://www.openstreetmap.org/?mlat={place['lat']:.5f}"
                             f"&mlon={place['lon']:.5f}#map=18/{place['lat']:.5f}/"
                             f"{place['lon']:.5f}"})
    report.sections["site"] = scene
    if place.get("coarse"):
        report.add("info", "Standort", "Anschrift nur bis zum Ort verortet",
                   f"Straße und Hausnummer von „{address}“ kennt OpenStreetMap nicht. Das 3D-Modell zeigt deshalb die "
                   f"Umgebung von {postal_code} {city} – ohne ein bestimmtes Gebäude zuzuordnen.".replace("  ", " "),
                   "Schreibweise der Anschrift prüfen; bei Neubaugebieten fehlt die Hausnummer oft noch in der Karte.",
                   cite)
    hq = scene["hq"]
    if hq:
        area = f"{hq['footprint']:,}".replace(",", ".")
        report.fact("Gebäude am Sitz", f"{hq['kind_label']}, {hq['levels']} Geschosse, rund {area} m² Grundfläche"
                    if hq["levels_known"] else
                    f"{hq['kind_label']}, etwa {hq['levels']} Geschosse, rund {area} m² Grundfläche", cite)
    return scene
