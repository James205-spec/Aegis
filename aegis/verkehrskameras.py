"""Öffentliche Verkehrskameras rund um eine Adresse oder in einem ganzen Ort – mit 3D-Ansicht und Livebild.

Öffentlich erreichbare Verkehrskameras im Umkreis einer Adresse oder in einer ganzen Stadt, auch zum Aufmachen.

**Was „öffentlich erreichbar“ hier heißt:** nur Kameras, deren Betreiber die Bilder selbst für die Öffentlichkeit
bereitstellen – über eine dokumentierte Schnittstelle oder einen eingetragenen Webcam-Link. Ægis sucht nie nach
offenen, ungeschützten Kameras im Netz und ruft keine privaten Überwachungskameras ab. Die Quellen:

- **Windy Webcams** (weltweit, Kategorie „Verkehr“) – größte Sammlung, braucht einen kostenlosen Schlüssel.
- **Autobahn GmbH des Bundes** (Deutschland) – offizielle Autobahn-API. Seit März 2022 liefern die Kameras dort
  keine Bilder mehr; Ægis fragt trotzdem, damit sie sofort wieder erscheinen, sobald die Autobahn GmbH sie freigibt.
- **Transport for London – JamCams** (London) – offene Daten von TfL, Bild und kurzes Video.
- **Fintraffic Digitraffic** (Finnland) – offene Straßenwetterkameras.
- **Verkehrsleitzentrale Hamburg** – Standorte der städtischen Verkehrskameras (WFS). Bilder veröffentlicht die Stadt
  nicht; die Punkte erscheinen als „nur Standort“.
- **Trafikverket** (Schweden, kostenloser Schlüssel), **LTA Singapur**, **Transport Department Hongkong**,
  **Caltrans** (Kalifornien), **NYC DOT** (New York City) und **Transport for NSW** (Sydney, kostenloser Schlüssel) –
  offene Daten der Verkehrsbehörden mit aktuellem Bild (0.80.0).
- **OpenStreetMap** – Webcam-Links, die in der Karte eingetragen sind (``contact:webcam``/``webcam``).

Jede Quelle mit festem Gebiet steht in ``REGIONS``: Liegt die Suche außerhalb, fragt Ægis sie gar nicht erst.

Ablauf: Nominatim verortet Adresse oder Ort (beim ganzen Ort zählt dessen Fläche laut Karte), jede Quelle liefert
ihre Kameras, Ægis behält die im Gebiet, sortiert nach Entfernung und baut daraus eine 3D-Szene (dieselbe Darstellung
wie „Adresse in 3D“): Karte als Boden, jede Kamera als nummerierter Punkt, im kleinen Umkreis mit Gebäuden. Das
Livebild holt Ægis selbst (``snapshot``) – die Oberfläche lädt nichts von fremden Servern, und der Schlüssel für
Windy verlässt den Server nicht. Suchen liegen je Nutzer in ``traffic_cams`` (die letzten ``KEEP``) und gleichen sich
wie alle Tabellen auf Mac, PC und Pi ab.
"""
from __future__ import annotations

import asyncio
import base64
import io
import json
import math
import re
import secrets
import time
from typing import TYPE_CHECKING, Any
from urllib.parse import urlparse

if TYPE_CHECKING:
    from .core import Core

KEEP = 8
MAX_FAVS = 24                     # so viele Kameras passen auf die Merkliste
MAX_LEN = 160
MIN_RADIUS_M, MAX_RADIUS_M = 200, 50_000
RADII_KM = (0.5, 1, 2, 5, 10, 25, 50)
DEFAULT_RADIUS_M = 2000
MAX_CAMERAS = 2000                # seit 0.81.0: alle Kameras
WINDY_PAGE, WINDY_MAX = 50, 1500  # Windy liefert 50 je Seite; die freie Stufe erlaubt Versatz bis 10.000
BUILDINGS_UP_TO_M = 700           # bis zu diesem Umkreis stehen Gebäude in 3D in der Szene
GROUND_PX = 1024
SNAP_TTL = 15                      # Sekunden: so lange gilt ein abgeholtes Livebild als frisch
MAX_IMAGE = 8 * 1024 * 1024
MAX_VIDEO = 16 * 1024 * 1024

WINDY = "https://api.windy.com/webcams/api/v3/webcams"
AUTOBAHN = "https://verkehr.autobahn.de/o/autobahn/"
TFL = "https://api.tfl.gov.uk/Place/Type/JamCam"
DIGITRAFFIC = "https://tie.digitraffic.fi/api/weathercam/v1/stations"
DIGITRAFFIC_IMAGE = "https://weathercam.digitraffic.fi/{preset}.jpg"
NOMINATIM = "https://nominatim.openstreetmap.org/search"
HAMBURG_WFS = "https://geodienste.hamburg.de/wfs_verkehrskameras"
HAMBURG_PAGE = "https://geoportal-hamburg.de/geo-online/"
TRAFIKVERKET = "https://api.trafikinfo.trafikverket.se/v2/data.json"
LTA = "https://api.data.gov.sg/v1/transport/traffic-images"
HK_LIST = "https://static.data.gov.hk/td/traffic-snapshot-images/code/Traffic_Camera_Locations_En.xml"
HK_IMAGE = "https://tdcctv.data.one.gov.hk/{key}.JPG"
CALTRANS = "https://cwwp2.dot.ca.gov/data/d{d}/cctv/cctvStatusD{d:02d}.json"
NYC_DOT = "https://webcams.nyctmc.org/api/cameras"
TFNSW = "https://api.transport.nsw.gov.au/v1/live/cameras"

# Gebiete, in denen eine Quelle überhaupt Kameras hat: (Süd, West, Nord, Ost)
LONDON = (51.25, -0.56, 51.72, 0.36)
FINLAND = (59.4, 19.0, 70.2, 31.7)
GERMANY = (47.2, 5.8, 55.1, 15.1)
HAMBURG = (53.39, 9.73, 53.74, 10.33)
SWEDEN = (55.0, 10.5, 69.1, 24.2)
SINGAPORE = (1.15, 103.6, 1.48, 104.1)
HONGKONG = (22.15, 113.82, 22.57, 114.45)
CALIFORNIA = (32.5, -124.5, 42.0, -114.1)
NEW_YORK = (40.49, -74.27, 40.92, -73.68)
NSW = (-37.6, 140.9, -28.1, 153.7)
# Quelle → (Gebiet, Hinweis, wenn die Suche woanders liegt)
REGIONS = {"tfl": (LONDON, "Nur London."), "digitraffic": (FINLAND, "Nur Finnland."),
           "autobahn": (GERMANY, "Nur Deutschland."), "hamburg_cams": (HAMBURG, "Nur Hamburg."),
           "trafikverket": (SWEDEN, "Nur Schweden."), "lta": (SINGAPORE, "Nur Singapur."),
           "hk_td": (HONGKONG, "Nur Hongkong."), "caltrans": (CALIFORNIA, "Nur Kalifornien."),
           "nyc_dot": (NEW_YORK, "Nur New York City."), "tfnsw": (NSW, "Nur New South Wales (Sydney).")}

SOURCE_NAMES = {"windy": "Windy Webcams", "autobahn": "Autobahn GmbH", "tfl": "TfL JamCams",
                "digitraffic": "Fintraffic Digitraffic", "hamburg_cams": "Verkehrsleitzentrale Hamburg",
                "trafikverket": "Trafikverket", "lta": "LTA Singapur", "hk_td": "Transport Department Hongkong",
                "caltrans": "Caltrans", "nyc_dot": "NYC DOT", "tfnsw": "Transport for NSW", "osm": "OpenStreetMap"}
# Wo die Schlüssel stehen (Einstellungen → Schlüssel & Zugänge → …)
KEY_LABELS = {"windy": "Windy Webcams", "trafikverket": "Trafikverket (Schweden)",
              "tfnsw": "Transport for NSW (Sydney)"}
# Bilder dieser Quellen liegen auf Unterdomains der Behörde
IMAGE_DOMAINS = {"windy": ("windy.com",), "trafikverket": ("trafikverket.se",), "lta": ("data.gov.sg",),
                 "hk_td": ("gov.hk",), "caltrans": ("dot.ca.gov",), "nyc_dot": ("nyctmc.org",),
                 "tfnsw": ("nsw.gov.au", "livetraffic.com")}
# Bildadressen, die nur kurz gelten: beim Öffnen frisch holen
FRESH_IMAGES = ("windy", "lta")
TRAFFIC_WORDS = re.compile(r"verkehr|traffic|kreuzung|autobahn|bundesstra|stra(ss|ß)e|brücke|bruecke|tunnel|"
                           r"highway|motorway|junction|road|ring|knoten|ampel", re.I)

_SNAPS: dict[str, tuple[float, bytes, str]] = {}
_FRESH: dict[str, tuple[float, str]] = {}   # Windy: frisch geholte Bildadressen (gelten dort 10 Minuten)
WINDY_URL_TTL = 8 * 60
_SNAP_LIMIT = 120


class KameraError(Exception):
    pass


# --- Eingaben ------------------------------------------------------------------------------------------------------
def clean(query: str) -> str:
    text = " ".join((query or "").split())
    if len(text) < 2:
        raise KameraError("Bitte eine Adresse, eine Stadt oder ein Dorf angeben, z. B. „Hamburg“ oder "
                          "„Marienplatz 1, München“.")
    if len(text) > MAX_LEN:
        raise KameraError(f"Die Angabe ist zu lang (höchstens {MAX_LEN} Zeichen).")
    if "@" in text or "://" in text:
        raise KameraError("Bitte einen Ort oder eine Anschrift eingeben – keine E-Mail-Adresse und keinen Link.")
    return text


def radius_m(value: Any) -> int:
    """Umkreis in Metern aus Kilometern (Zahl oder Text wie „2,5“)."""
    try:
        km = float(str(value).replace(",", ".").replace("km", "").strip()) if value not in (None, "") else 0
    except ValueError as exc:
        raise KameraError("Den Umkreis bitte in Kilometern angeben, z. B. 2 oder 0,5.") from exc
    if km <= 0:
        return DEFAULT_RADIUS_M
    return int(min(MAX_RADIUS_M, max(MIN_RADIUS_M, round(km * 1000))))


def mode_of(value: str) -> str:
    text = (value or "").lower()
    return "ort" if text in ("ort", "stadt", "dorf", "gemeinde", "ganzer ort", "ganze stadt", "city") else "umkreis"


def km_text(metres: float) -> str:
    if metres < 1000:
        return f"{int(round(metres, -1))} m"
    km = metres / 1000
    return f"{km:.1f} km".replace(".0 km", " km").replace(".", ",")


# --- Geometrie -----------------------------------------------------------------------------------------------------
def haversine(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    a1, o1, a2, o2 = map(math.radians, (lat1, lon1, lat2, lon2))
    h = math.sin((a2 - a1) / 2) ** 2 + math.cos(a1) * math.cos(a2) * math.sin((o2 - o1) / 2) ** 2
    return 6_371_000 * 2 * math.asin(min(1.0, math.sqrt(h)))


def bbox_around(lat: float, lon: float, metres: float) -> tuple[float, float, float, float]:
    dlat = metres / 110_574
    dlon = metres / (111_320 * max(0.01, math.cos(math.radians(lat))))
    return lat - dlat, lon - dlon, lat + dlat, lon + dlon


def overlaps(a: tuple[float, float, float, float], b: tuple[float, float, float, float]) -> bool:
    return a[0] <= b[2] and b[0] <= a[2] and a[1] <= b[3] and b[1] <= a[3]


def in_region(source: str, area: dict) -> bool:
    """Hat die Quelle im gesuchten Gebiet überhaupt Kameras? (Quellen ohne festes Gebiet: immer.)"""
    if source not in REGIONS:
        return True
    box = tuple(area["bbox"])
    if source == "autobahn" and area.get("country") not in ("de", ""):
        return False
    return overlaps(box, REGIONS[source][0])


def utm32_to_wgs84(east: float, north: float) -> tuple[float, float]:
    """ETRS89/UTM Zone 32N (EPSG:25832, so liefert Hamburg) → Breite, Länge. Genauigkeit unter einem Meter."""
    a, f, k0 = 6_378_137.0, 1 / 298.257222101, 0.9996
    e2 = f * (2 - f)
    ep2 = e2 / (1 - e2)
    x, y = east - 500_000.0, north
    m = y / k0
    mu = m / (a * (1 - e2 / 4 - 3 * e2 ** 2 / 64 - 5 * e2 ** 3 / 256))
    e1 = (1 - math.sqrt(1 - e2)) / (1 + math.sqrt(1 - e2))
    phi = (mu + (3 * e1 / 2 - 27 * e1 ** 3 / 32) * math.sin(2 * mu)
           + (21 * e1 ** 2 / 16 - 55 * e1 ** 4 / 32) * math.sin(4 * mu)
           + (151 * e1 ** 3 / 96) * math.sin(6 * mu) + (1097 * e1 ** 4 / 512) * math.sin(8 * mu))
    sin, cos, tan = math.sin(phi), math.cos(phi), math.tan(phi)
    n1 = a / math.sqrt(1 - e2 * sin ** 2)
    t1, c1 = tan ** 2, ep2 * cos ** 2
    r1 = a * (1 - e2) / (1 - e2 * sin ** 2) ** 1.5
    d = x / (n1 * k0)
    lat = phi - (n1 * tan / r1) * (d ** 2 / 2 - (5 + 3 * t1 + 10 * c1 - 4 * c1 ** 2 - 9 * ep2) * d ** 4 / 24
                                   + (61 + 90 * t1 + 298 * c1 + 45 * t1 ** 2 - 252 * ep2 - 3 * c1 ** 2) * d ** 6 / 720)
    lon = (d - (1 + 2 * t1 + c1) * d ** 3 / 6
           + (5 - 2 * c1 + 28 * t1 - 3 * c1 ** 2 + 8 * ep2 + 24 * t1 ** 2) * d ** 5 / 120) / cos
    return math.degrees(lat), 9.0 + math.degrees(lon)


def inside(area: dict, lat: float, lon: float) -> bool:
    if area["mode"] == "ort":
        s, w, n, e = area["bbox"]
        return s <= lat <= n and w <= lon <= e
    return haversine(area["lat"], area["lon"], lat, lon) <= area["radius_m"]


# --- Gebiet --------------------------------------------------------------------------------------------------------
async def locate(http, query: str, mode: str, radius: int) -> dict:
    """Adresse oder Ort → Gebiet: Mittelpunkt, Umkreis in Metern und Rechteck (Süd, West, Nord, Ost)."""
    data = await http.json("osm", NOMINATIM, {"q": query, "format": "jsonv2", "addressdetails": 1, "limit": 1,
                                              "accept-language": "de"})
    item = data[0] if isinstance(data, list) and data and isinstance(data[0], dict) else None
    if item is None:
        http.forget(NOMINATIM, {"q": query, "format": "jsonv2", "addressdetails": 1, "limit": 1,
                                "accept-language": "de"})
        raise KameraError(f"„{query}“ ließ sich auf der Karte nicht finden. Schreibweise prüfen – ein Ortsname "
                          "genügt, z. B. „Kiel“ oder „Dörpstedt“.")
    try:
        lat, lon = float(item["lat"]), float(item["lon"])
    except (KeyError, TypeError, ValueError) as exc:
        raise KameraError("Die Karte hat keine Koordinate geliefert.") from exc
    address = item.get("address") or {}
    country = str(address.get("country_code") or "").lower()[:2]
    label = str(item.get("display_name") or query)[:240]
    name = next((str(address[k]) for k in ("city", "town", "village", "municipality", "hamlet", "suburb")
                 if address.get(k)), "") or str(item.get("name") or query.split(",")[0])
    kind = str(item.get("addresstype") or item.get("type") or "")
    note = ""
    if mode == "ort":
        try:
            s, n, w, e = (float(v) for v in (item.get("boundingbox") or [])[:4])
        except (TypeError, ValueError):
            s = n = w = e = 0.0
        if not (s < n and w < e):
            s, w, n, e = bbox_around(lat, lon, DEFAULT_RADIUS_M)
        lat, lon = (s + n) / 2, (w + e) / 2  # Mitte des Orts, nicht das Rathaus
        reach = max(haversine(lat, lon, s, w), haversine(lat, lon, n, e))
        if reach > MAX_RADIUS_M:
            note = (f"„{name}“ ist größer als {MAX_RADIUS_M // 1000} km um die Mitte – gezeigt werden die Kameras bis "
                    f"{MAX_RADIUS_M // 1000} km.")
            reach = MAX_RADIUS_M
            s, w, n, e = (max(s, bbox_around(lat, lon, reach)[0]), max(w, bbox_around(lat, lon, reach)[1]),
                          min(n, bbox_around(lat, lon, reach)[2]), min(e, bbox_around(lat, lon, reach)[3]))
        if reach < MIN_RADIUS_M * 2:  # eine Hausnummer statt eines Orts: wenigstens die Nachbarschaft
            reach = DEFAULT_RADIUS_M
            s, w, n, e = bbox_around(lat, lon, reach)
        radius = int(math.ceil(reach))
        box = (s, w, n, e)
    else:
        box = bbox_around(lat, lon, radius)
    return {"lat": round(lat, 6), "lon": round(lon, 6), "label": label, "name": name[:80], "kind": kind,
            "country": country, "mode": mode, "radius_m": int(radius), "bbox": [round(v, 6) for v in box],
            "note": note}


# --- Quellen -------------------------------------------------------------------------------------------------------
def _cam(source: str, native: Any, title: str, lat: Any, lon: Any, **extra: Any) -> dict | None:
    try:
        la, lo = float(lat), float(lon)
    except (TypeError, ValueError):
        return None
    if not (-90 <= la <= 90 and -180 <= lo <= 180) or (la == 0 and lo == 0):
        return None
    out = {"id": f"{source}:{native}"[:120], "source": source, "title": " ".join(str(title or "").split())[:120]
           or "Kamera", "lat": round(la, 6), "lon": round(lo, 6), "subtitle": "", "image": "", "video": "",
           "page": "", "kind": "verkehr", "provider": SOURCE_NAMES[source]}
    out.update({k: v for k, v in extra.items() if v not in (None, "")})
    return out


async def from_windy(http, core: "Core", area: dict, others: bool) -> list[dict]:
    key = core.get("windy_webcams_api_key") or ""
    radius_km = max(1, min(250, math.ceil(area["radius_m"] / 1000 * (1.45 if area["mode"] == "ort" else 1.0))))
    params: dict[str, Any] = {"nearby": f"{area['lat']:.5f},{area['lon']:.5f},{radius_km}",
                              "include": "categories,images,location,player,urls", "limit": WINDY_PAGE, "lang": "de"}
    if not others:
        params["categories"] = "traffic"
    headers = {"x-windy-api-key": key}

    def parse(data: Any) -> list[dict]:
        cams = (data or {}).get("webcams") if isinstance(data, dict) else None
        found = []
        for item in cams if isinstance(cams, list) else []:
            if not isinstance(item, dict) or str(item.get("status") or "active") != "active":
                continue
            loc = item.get("location") or {}
            cats = {str(c.get("id") or "") for c in item.get("categories") or [] if isinstance(c, dict)}
            images = (item.get("images") or {}).get("current") or {}
            player = item.get("player") or {}
            cam = _cam("windy", item.get("webcamId"), item.get("title"), loc.get("latitude"), loc.get("longitude"),
                       subtitle=", ".join(str(p) for p in (loc.get("city"), loc.get("region")) if p),
                       image=images.get("preview") or images.get("thumbnail") or "",
                       page=(item.get("urls") or {}).get("detail") or "",
                       player=player.get("live") or player.get("day") or "",
                       kind="verkehr" if "traffic" in cats or not others else "webcam")
            if cam:
                found.append(cam)
        return found

    first = await http.json("windy", WINDY, {**params, "offset": 0}, headers=headers)
    out = parse(first)
    total = min(int((first or {}).get("total") or 0) if isinstance(first, dict) else 0, WINDY_MAX)
    if len(out) and total > WINDY_PAGE:  # die übrigen Seiten gleichzeitig (höchstens PARALLEL["windy"] auf einmal)
        async def page(offset: int) -> list[dict]:
            try:
                return parse(await http.json("windy", WINDY, {**params, "offset": offset}, headers=headers))
            except Exception:  # noqa: BLE001 – eine fehlende Seite kostet nur ihre 50 Kameras
                return []

        for part in await asyncio.gather(*(page(o) for o in range(WINDY_PAGE, total, WINDY_PAGE))):
            out.extend(part)
    return out


async def from_tfl(http, core: "Core", area: dict, others: bool) -> list[dict]:
    if not overlaps(tuple(area["bbox"]), LONDON):
        return []
    data = await http.json("tfl", TFL)
    out = []
    for item in data if isinstance(data, list) else []:
        if not isinstance(item, dict):
            continue
        props = {str(p.get("key")): str(p.get("value") or "") for p in item.get("additionalProperties") or []
                 if isinstance(p, dict)}
        if props.get("available", "true").lower() == "false":
            continue
        cam = _cam("tfl", item.get("id"), item.get("commonName"), item.get("lat"), item.get("lon"),
                   subtitle=props.get("view", ""), image=props.get("imageUrl", ""), video=props.get("videoUrl", ""),
                   page="https://tfl.gov.uk/traffic/status/")
        if cam:
            out.append(cam)
    return out


async def from_digitraffic(http, core: "Core", area: dict, others: bool) -> list[dict]:
    if not overlaps(tuple(area["bbox"]), FINLAND):
        return []
    data = await http.json("digitraffic", DIGITRAFFIC, headers={"Digitraffic-User": "Aegis"})
    out = []
    for feature in (data or {}).get("features") or [] if isinstance(data, dict) else []:
        props = feature.get("properties") or {}
        coords = (feature.get("geometry") or {}).get("coordinates") or []
        if len(coords) < 2 or str(props.get("collectionStatus") or "GATHERING") != "GATHERING":
            continue
        name = str(props.get("name") or props.get("id") or "").replace("_", " ")
        presets = [p for p in props.get("presets") or [] if isinstance(p, dict) and p.get("inCollection", True)]
        for index, preset in enumerate(presets[:4]):
            preset_id = str(preset.get("id") or "")
            if not re.fullmatch(r"[A-Z0-9]{4,12}", preset_id):
                continue
            cam = _cam("digitraffic", preset_id, name + (f" · Blick {index + 1}" if len(presets) > 1 else ""),
                       coords[1], coords[0], subtitle="Straßenwetterkamera",
                       image=DIGITRAFFIC_IMAGE.format(preset=preset_id),
                       page="https://liikennetilanne.fintraffic.fi/")
            if cam:
                out.append(cam)
    return out


async def from_autobahn(http, core: "Core", area: dict, others: bool) -> list[dict]:
    if area["country"] not in ("de", "") or not overlaps(tuple(area["bbox"]), GERMANY):
        return []
    roads = await http.json("autobahn", AUTOBAHN)
    names = [str(r).strip() for r in (roads or {}).get("roads") or []] if isinstance(roads, dict) else []
    names = [r for r in names if re.fullmatch(r"A\s?\d{1,3}", r)][:140]

    async def road(name: str) -> list[dict]:
        try:
            data = await http.json("autobahn", f"{AUTOBAHN}{name.replace(' ', '')}/services/webcam")
        except Exception:  # noqa: BLE001 – eine Autobahn ohne Antwort hält die anderen nicht auf
            return []
        out = []
        for item in (data or {}).get("webcam") or [] if isinstance(data, dict) else []:
            coord = item.get("coordinate") or {}
            cam = _cam("autobahn", item.get("identifier") or f"{name}-{item.get('title')}",
                       f"{name} · {item.get('title') or ''}".strip(" ·"), coord.get("lat"), coord.get("long"),
                       subtitle=str(item.get("subtitle") or item.get("operator") or "")[:120],
                       image=str(item.get("imageurl") or ""), page=str(item.get("linkurl") or ""))
            if cam:
                out.append(cam)
        return out

    found = await asyncio.gather(*(road(n) for n in names))
    return [c for part in found for c in part]


_TEXTS: dict[str, tuple[float, str]] = {}


async def _text(http, source: str, url: str, params: dict | None = None) -> str:
    """Text (XML) einer Quelle – zwischengespeichert wie ``http.json``."""
    from .osint.net import CACHE_TTL

    hit = _TEXTS.get(url)
    if hit and hit[0] > time.time():
        return hit[1]
    response = await http.get(source, url, params, timeout=25)
    text = response.text
    _TEXTS[url] = (time.time() + CACHE_TTL.get(source, 600), text)
    return text


def _flag(value: Any, default: bool = True) -> bool:
    if value is None or value == "":
        return default
    return str(value).strip().lower() not in ("false", "0", "no", "nein", "n")


async def from_hamburg(http, core: "Core", area: dict, others: bool) -> list[dict]:
    data = await http.json("hamburg_cams", HAMBURG_WFS, {"service": "WFS", "version": "2.0.0", "request": "GetFeature",
                                                         "typeNames": "de.hh.up:verkehrskameras",
                                                         "outputFormat": "application/geo+json"})
    out = []
    for feature in (data or {}).get("features") or [] if isinstance(data, dict) else []:
        if not isinstance(feature, dict):
            continue
        props = feature.get("properties") or {}
        coords = (feature.get("geometry") or {}).get("coordinates") or []
        try:
            x, y = float(coords[0]), float(coords[1])
        except (IndexError, TypeError, ValueError):
            continue
        lat, lon = utm32_to_wgs84(x, y) if x > 1000 else (y, x)  # Meter (EPSG:25832) oder schon Grad
        note = " ".join(str(props.get("anmerkung") or "").split())
        cam = _cam("hamburg_cams", feature.get("id") or props.get("lage"), props.get("lage"), lat, lon,
                   subtitle=(note if len(note) < 70 else "Verkehrsleitzentrale Hamburg"), page=HAMBURG_PAGE,
                   kind="standort")
        if cam:
            out.append(cam)
    return out


def _xml_attr(text: str) -> str:
    return (text or "").replace("&", "&amp;").replace('"', "&quot;").replace("<", "&lt;").replace(">", "&gt;")


async def from_trafikverket(http, core: "Core", area: dict, others: bool) -> list[dict]:
    key = core.get("trafikverket_api_key") or ""
    query = (f'<REQUEST><LOGIN authenticationkey="{_xml_attr(key)}"/>'
             '<QUERY objecttype="Camera" schemaversion="1" limit="10000">'
             '<FILTER><EQ name="Active" value="true"/></FILTER></QUERY></REQUEST>')
    data = await http.post_json("trafikverket", TRAFIKVERKET, query, headers={"Content-Type": "text/xml"})
    results = ((data or {}).get("RESPONSE") or {}).get("RESULT") or [] if isinstance(data, dict) else []
    out = []
    for item in (results[0] or {}).get("Camera") or [] if results and isinstance(results[0], dict) else []:
        if not isinstance(item, dict) or not _flag(item.get("Active")) or item.get("Deleted") is True:
            continue
        wgs = str((item.get("Geometry") or {}).get("WGS84") or "")
        point = re.search(r"POINT\s*\(\s*(-?[\d.]+)\s+(-?[\d.]+)", wgs)
        if not point:
            continue
        photo = str(item.get("PhotoUrl") or "")
        if photo and item.get("HasFullSizePhoto"):
            photo += ("&" if "?" in photo else "?") + "type=fullsize"
        cam = _cam("trafikverket", item.get("Id"), item.get("Name"), point.group(2), point.group(1),
                   subtitle=str(item.get("Description") or item.get("Type") or "")[:120], image=photo,
                   page="https://www.trafikverket.se/trafikinformation/vag/")
        if cam:
            out.append(cam)
    return out


def _lta_cameras(data: Any) -> list[dict]:
    items = (data or {}).get("items") or [] if isinstance(data, dict) else []
    first = items[0] if items and isinstance(items[0], dict) else {}
    return [c for c in first.get("cameras") or [] if isinstance(c, dict)]


async def from_lta(http, core: "Core", area: dict, others: bool) -> list[dict]:
    out = []
    for item in _lta_cameras(await http.json("lta", LTA)):
        loc = item.get("location") or {}
        native = str(item.get("camera_id") or "")
        if not re.fullmatch(r"[\w-]{1,20}", native):
            continue
        cam = _cam("lta", native, f"Schnellstraßenkamera {native}", loc.get("latitude"), loc.get("longitude"),
                   subtitle="Land Transport Authority", image=str(item.get("image") or ""),
                   page="https://onemotoring.lta.gov.sg/content/onemotoring/home/driving/traffic_information/"
                        "traffic-cameras.html")
        if cam:
            out.append(cam)
    return out


async def from_hk(http, core: "Core", area: dict, others: bool) -> list[dict]:
    from xml.etree import ElementTree

    text = await _text(http, "hk_td", HK_LIST)
    try:
        root = ElementTree.fromstring(text.encode("utf-8"))
    except ElementTree.ParseError:
        try:  # ein nacktes „&“ (z. B. „Central & Western“) macht die ganze Liste unlesbar – reparieren
            root = ElementTree.fromstring(re.sub(r"&(?![a-zA-Z]+;|#\d+;|#x[0-9a-fA-F]+;)", "&amp;", text).encode())
        except ElementTree.ParseError as exc:
            raise KameraError("Hongkong hat keine lesbare Kameraliste geliefert.") from exc
    out = []
    for node in root.iter():
        fields = {child.tag.split("}")[-1].lower(): (child.text or "").strip() for child in node}
        key = fields.get("key", "")
        if not key or "latitude" not in fields or not re.fullmatch(r"[A-Za-z0-9]{2,16}", key):
            continue
        cam = _cam("hk_td", key, fields.get("description") or key, fields.get("latitude"), fields.get("longitude"),
                   subtitle=", ".join(v for v in (fields.get("district"), fields.get("region")) if v)[:120],
                   image=HK_IMAGE.format(key=key), page="https://www.hkemobility.gov.hk/")
        if cam:
            out.append(cam)
    return out


async def from_caltrans(http, core: "Core", area: dict, others: bool) -> list[dict]:
    async def district(d: int) -> list[dict]:
        try:
            data = await http.json("caltrans", CALTRANS.format(d=d), timeout=25)
        except Exception:  # noqa: BLE001 – ein Bezirk ohne Antwort hält die anderen nicht auf
            return []
        out = []
        for entry in (data or {}).get("data") or [] if isinstance(data, dict) else []:
            item = (entry or {}).get("cctv") if isinstance(entry, dict) else None
            if not isinstance(item, dict) or not _flag(item.get("inService")):
                continue
            loc = item.get("location") or {}
            image = item.get("imageData") or {}
            url = str((image.get("static") or {}).get("currentImageURL") or "")
            if not url:
                continue
            route = " ".join(str(loc.get(k) or "") for k in ("route", "direction")).strip()
            cam = _cam("caltrans", f"d{d}-{item.get('index')}", loc.get("locationName") or image.get("imageDescription"),
                       loc.get("latitude"), loc.get("longitude"),
                       subtitle=", ".join(v for v in (route, str(loc.get("nearbyPlace") or "")) if v)[:120],
                       image=url, page="https://quickmap.dot.ca.gov/",
                       player=str(image.get("streamingVideoURL") or ""))
            if cam:
                out.append(cam)
        return out

    found = await asyncio.gather(*(district(d) for d in range(1, 13)))
    return [c for part in found for c in part]


async def from_nyc(http, core: "Core", area: dict, others: bool) -> list[dict]:
    data = await http.json("nyc_dot", NYC_DOT)
    out = []
    for item in data if isinstance(data, list) else []:
        if not isinstance(item, dict) or not _flag(item.get("isOnline")):
            continue
        native = str(item.get("id") or "")
        if not re.fullmatch(r"[\w-]{1,64}", native):
            continue
        cam = _cam("nyc_dot", native, item.get("name"), item.get("latitude"), item.get("longitude"),
                   subtitle=str(item.get("area") or "")[:80],
                   image=str(item.get("imageUrl") or f"{NYC_DOT}/{native}/image"), page="https://webcams.nyctmc.org/")
        if cam:
            out.append(cam)
    return out


async def from_tfnsw(http, core: "Core", area: dict, others: bool) -> list[dict]:
    data = await http.json("tfnsw", TFNSW, headers={"Authorization": f"apikey {core.get('tfnsw_api_key') or ''}"})
    out = []
    for feature in (data or {}).get("features") or [] if isinstance(data, dict) else []:
        if not isinstance(feature, dict):
            continue
        props = feature.get("properties") or {}
        coords = (feature.get("geometry") or {}).get("coordinates") or []
        if len(coords) < 2:
            continue
        cam = _cam("tfnsw", feature.get("id") or props.get("id") or props.get("title"), props.get("title"),
                   coords[1], coords[0],
                   subtitle=" · ".join(str(props.get(k)) for k in ("view", "direction") if props.get(k))[:120],
                   image=str(props.get("href") or ""), page="https://www.livetraffic.com/")
        if cam:
            out.append(cam)
    return out


OSM_QUERY = ('[out:json][timeout:40];(nwr["contact:webcam"]({box});nwr["webcam"]({box});nwr["url:webcam"]({box});'
             'nwr["webcam:url"]({box});nwr["surveillance:type"="webcam"]["url"]({box});'
             'nwr["surveillance:type"="webcam"]["website"]({box});'
             'nwr["man_made"="surveillance"]["surveillance"="public"]["contact:webcam"]({box}););out center tags 1500;')


async def from_osm(http, core: "Core", area: dict, others: bool) -> list[dict]:
    from .osint import geo

    s, w, n, e = area["bbox"]
    elements = await geo.overpass_data(http, OSM_QUERY.format(box=f"{s:.5f},{w:.5f},{n:.5f},{e:.5f}"))
    out = []
    for item in elements:
        tags = item.get("tags") or {}
        url = str(tags.get("contact:webcam") or tags.get("webcam") or tags.get("url:webcam") or tags.get("webcam:url")
                  or tags.get("url") or tags.get("website") or "").split(";")[0].strip()
        if not url.startswith(("https://", "http://")):
            continue
        center = item.get("center") or item
        title = str(tags.get("name") or tags.get("description") or "Webcam")
        traffic = bool(tags.get("highway") or tags.get("surveillance:zone") == "traffic"
                       or tags.get("surveillance") == "traffic" or TRAFFIC_WORDS.search(title))
        if not traffic and not others:
            continue
        is_image = bool(re.search(r"\.(jpe?g|png|webp)(\?|$)", urlparse(url).path + "?", re.I))
        cam = _cam("osm", f"{item.get('type')}/{item.get('id')}", title, center.get("lat"), center.get("lon"),
                   subtitle=str(tags.get("operator") or "")[:80], image=url if is_image else "", page=url,
                   kind="verkehr" if traffic else "webcam")
        if cam:
            out.append(cam)
    return out


FETCHERS = {"windy": from_windy, "autobahn": from_autobahn, "hamburg_cams": from_hamburg, "tfl": from_tfl,
            "digitraffic": from_digitraffic, "trafikverket": from_trafikverket, "lta": from_lta, "hk_td": from_hk,
            "caltrans": from_caltrans, "nyc_dot": from_nyc, "tfnsw": from_tfnsw, "osm": from_osm}


# --- Suche ---------------------------------------------------------------------------------------------------------
def _allowed(core: "Core", user: dict) -> None:
    from .osint import service

    if not service.allowed(core, user):
        raise KameraError("Die Recherche-Funktionen (OpenStreetMap) sind für deine Rolle nicht freigegeben.")
    if "osm" in service.disabled_sources(core):
        raise KameraError("Die Quelle OpenStreetMap ist abgeschaltet (Einstellungen → OSINT).")


def _dedupe(cams: list[dict]) -> list[dict]:
    """Doppelte Kameras weg: gleiche ID oder gleicher Name an (fast) derselben Stelle. Über ein Raster von ~110 m,
    damit auch 1.500 Kameras schnell gehen."""
    out: list[dict] = []
    ids: set[str] = set()
    cells: dict[tuple[int, int], list[dict]] = {}
    for cam in cams:
        if cam["id"] in ids:
            continue
        cx, cy = int(cam["lat"] * 1000), int(cam["lon"] * 1000)
        near = [c for dx in (-1, 0, 1) for dy in (-1, 0, 1) for c in cells.get((cx + dx, cy + dy), [])]
        if any(c["title"].lower() == cam["title"].lower() and haversine(c["lat"], c["lon"], cam["lat"], cam["lon"]) < 25
               for c in near):
            continue
        ids.add(cam["id"])
        cells.setdefault((cx, cy), []).append(cam)
        out.append(cam)
    return out


async def collect(http, core: "Core", area: dict, others: bool) -> tuple[list[dict], list[dict]]:
    """Alle Quellen gleichzeitig fragen. Liefert (Kameras im Gebiet, Zustand je Quelle)."""
    from .osint.net import SourceDisabled, SourceError
    from .osint.sources import SOURCES_BY_ID

    async def run(source: str) -> tuple[str, list[dict], str, str]:
        spec = SOURCES_BY_ID[source]
        if not in_region(source, area):  # Quelle hat dort keine Kameras: gar nicht erst fragen
            return source, [], "kein_gebiet", ""
        if not http.enabled(source):
            state = "ohne_schluessel" if spec.key_setting and not core.get(spec.key_setting) else "aus"
            return source, [], state, ""
        try:
            return source, await FETCHERS[source](http, core, area, others), "ok", ""
        except SourceDisabled:
            return source, [], "aus", ""
        except (SourceError, KameraError) as exc:
            return source, [], "fehler", str(exc)[:200]
        except Exception as exc:  # noqa: BLE001 – unerwartete Antwort einer Quelle: die anderen zählen trotzdem
            return source, [], "fehler", f"Unerwartete Antwort ({exc.__class__.__name__})."

    results = await asyncio.gather(*(run(s) for s in FETCHERS))
    cams: list[dict] = []
    states = []
    for source, found, state, error in results:
        here = [c for c in found if inside(area, c["lat"], c["lon"])]
        for cam in here:  # Kameras der Autobahn GmbH ohne Bild (seit 2022): als Standort zeigen, nicht weglassen
            if source == "autobahn" and not cam.get("image"):
                cam["kind"] = "standort"
        states.append({"id": source, "name": SOURCE_NAMES[source], "state": state, "count": len(here),
                       "error": error, "note": _source_note(source, state, found)})
        cams.extend(here)
    seen = round(time.time())
    for cam in cams:
        cam["dist_m"] = round(haversine(area["lat"], area["lon"], cam["lat"], cam["lon"]))
        if cam["source"] == "windy":
            cam["seen"] = seen  # ab hier gilt die Bildadresse WINDY_URL_TTL Sekunden
    cams = _dedupe(sorted(cams, key=lambda c: (c["dist_m"], c["title"])))[:MAX_CAMERAS]
    for n, cam in enumerate(cams, 1):
        cam["n"] = n
    return cams, states


def _source_note(source: str, state: str, found: list[dict]) -> str:
    if state == "ohne_schluessel":
        return (f"Kostenloser Schlüssel fehlt (Einstellungen → Schlüssel & Zugänge → "
                f"{KEY_LABELS.get(source, SOURCE_NAMES[source])}).")
    if source == "autobahn" and state == "ok" and not any(c.get("image") for c in found):
        return ("Die Autobahn GmbH veröffentlicht seit März 2022 keine Webcam-Bilder mehr – ihre Kameras erscheinen als "
                "„nur Standort“.")
    if source == "hamburg_cams" and state == "ok" and found:
        return "Die Stadt Hamburg veröffentlicht nur die Standorte, keine Bilder."
    if state == "kein_gebiet":
        return REGIONS.get(source, (None, ""))[1]
    return ""


async def search(core: "Core", user: dict, query: str, mode: str = "umkreis", radius_km: Any = None,
                 others: bool = True) -> dict:
    """Gebiet verorten, Kameras sammeln, 3D-Szene mit Karte bauen, speichern. Gibt das gespeicherte Ergebnis zurück."""
    from .osint import geo, sanctions, service
    from .osint.net import OsintHttp, SourceDisabled, SourceError

    text = clean(query)
    _allowed(core, user)
    mode = mode_of(mode)
    radius = radius_m(radius_km)
    async with OsintHttp(core.http_transport, service.disabled_sources(core)) as http:
        try:
            try:
                area = await locate(http, text, mode, radius)
            except SourceError as exc:
                raise KameraError(str(exc)) from exc
            cams, states = await collect(http, core, area, others)
            scene: dict[str, Any] = {"buildings": [], "roads": [], "rails": [], "areas": []}
            if area["radius_m"] <= BUILDINGS_UP_TO_M:
                try:
                    elements = await geo.overpass(http, area["lat"], area["lon"], area["radius_m"])
                    scene = geo.build_scene(elements, area["lat"], area["lon"], area["radius_m"])
                except (SourceError, SourceDisabled):
                    pass  # ohne Gebäude – die Kameras zählen
            ground = await _ground(http, area)
        finally:
            if http.requests:
                sanctions.log_requests(core, None, user["id"], http.log())
    proj = geo.Projection(area["lat"], area["lon"])
    scene.update({"lat": area["lat"], "lon": area["lon"], "radius": area["radius_m"], "hq": None, "name": "",
                  "address": text, "attribution": geo.ATTRIBUTION,
                  "pins": [{"n": c["n"], "x": proj.xy(c["lat"], c["lon"])[0], "y": proj.xy(c["lat"], c["lon"])[1],
                            "angle": None, "provider": c["provider"], "title": c["title"]} for c in cams]})
    scene.pop("cite", None)
    result = {"query": text, "mode": mode, "radius_m": area["radius_m"], "others": bool(others), "area": area,
              "cameras": cams, "sources": states, "site": scene}
    return _save(core, user, result, ground)


async def _ground(http, area: dict) -> str:
    """Karte als Boden der 3D-Szene: OpenStreetMap-Kacheln, zu einem Quadrat von 2 × Umkreis zusammengesetzt.
    Leer, wenn der Kachelserver nicht antwortet (die Szene zeigt dann ein Raster)."""
    from PIL import Image

    from .osint import maps

    half = area["radius_m"]
    lat, lon = area["lat"], area["lon"]
    zoom = int(max(4, min(17, math.floor(math.log2(156543.03 * math.cos(math.radians(lat)) * GROUND_PX / (2 * half))))))
    mpp = 156543.03 * math.cos(math.radians(lat)) / 2 ** zoom
    side = 2 * half / mpp
    cx, cy = maps._world(lat, lon, zoom)
    left, top = cx - side / 2, cy - side / 2
    coords = [(tx, ty) for tx in range(int(left // 256), int((left + side) // 256) + 1)
              for ty in range(int(top // 256), int((top + side) // 256) + 1) if 0 <= ty < 2 ** zoom][:36]
    tiles = await asyncio.gather(*(maps._tile(http, zoom, tx, ty) for tx, ty in coords))
    if not any(tiles):
        return ""

    def stitch() -> str:
        canvas = Image.new("RGB", (int(math.ceil(side)) + 1, int(math.ceil(side)) + 1), (232, 236, 242))
        for (tx, ty), data in zip(coords, tiles):
            if not data:
                continue
            try:
                tile = Image.open(io.BytesIO(data)).convert("RGB")
            except Exception:  # noqa: BLE001 – kaputte Kachel überspringen
                continue
            canvas.paste(tile, (int(round(tx * 256 - left)), int(round(ty * 256 - top))))
        image = canvas.resize((GROUND_PX, GROUND_PX), Image.LANCZOS)
        out = io.BytesIO()
        image.save(out, "JPEG", quality=80, optimize=True)
        return base64.b64encode(out.getvalue()).decode()

    return await asyncio.to_thread(stitch)


# --- Speichern -----------------------------------------------------------------------------------------------------
def _save(core: "Core", user: dict, result: dict, ground: str) -> dict:
    now = time.time()
    old = core.db.one("SELECT id FROM traffic_cams WHERE user_id = ? AND lower(query) = lower(?) AND mode = ? "
                      "AND radius_m = ? AND others = ?", (user["id"], result["query"], result["mode"],
                                                          result["radius_m"], int(result["others"])))
    search_id = old["id"] if old else secrets.token_hex(6)
    core.db.x("INSERT INTO traffic_cams(id, user_id, query, mode, radius_m, others, result, ground, created_at) "
              "VALUES(?,?,?,?,?,?,?,?,?) ON CONFLICT(id) DO UPDATE SET result = excluded.result, "
              "ground = excluded.ground, created_at = excluded.created_at",
              (search_id, user["id"], result["query"], result["mode"], result["radius_m"], int(result["others"]),
               json.dumps(result, ensure_ascii=False), ground, now))
    for row in core.db.q("SELECT id FROM traffic_cams WHERE user_id = ? ORDER BY created_at DESC LIMIT -1 OFFSET ?",
                         (user["id"], KEEP)):
        core.db.x("DELETE FROM traffic_cams WHERE id = ?", (row["id"],))
    return get(core, user, search_id)


def _row(core: "Core", user: dict, search_id: str) -> dict:
    row = core.db.one("SELECT * FROM traffic_cams WHERE id = ? AND user_id = ?", (search_id, user["id"]))
    if row is None:
        raise KameraError("Diese Kamerasuche gibt es nicht (mehr).")
    return row


def get(core: "Core", user: dict, search_id: str) -> dict:
    row = _row(core, user, search_id)
    result = json.loads(row["result"] or "{}")
    result.update({"id": row["id"], "created_at": row["created_at"]})
    site = result.get("site") or {}
    if row["ground"]:
        site["ground"] = {"image": f"/api/verkehrskameras/{row['id']}/karte.jpg", "half": result["radius_m"],
                          "credit": "Karte © OpenStreetMap-Mitwirkende", "kind": "karte"}
    for cam in result.get("cameras") or []:  # Adressen der Bilder bleiben auf dem Server
        cam["has_image"] = bool(cam.get("image")) or cam["source"] in FRESH_IMAGES
        cam["has_video"] = bool(cam.get("video"))
        cam.pop("image", None)
        cam.pop("video", None)
    return result


def recent(core: "Core", user: dict) -> list[dict]:
    out = []
    for row in core.db.q("SELECT id, query, mode, radius_m, others, created_at, result FROM traffic_cams "
                         "WHERE user_id = ? ORDER BY created_at DESC", (user["id"],)):
        result = json.loads(row["result"] or "{}")
        out.append({"id": row["id"], "query": row["query"], "mode": row["mode"], "radius_m": row["radius_m"],
                    "others": bool(row["others"]), "count": len(result.get("cameras") or []),
                    "label": (result.get("area") or {}).get("name") or row["query"], "created_at": row["created_at"]})
    return out


def quick_picks(core: "Core") -> list[dict]:
    """Schnellwahl aus der Einstellung ``verkehrskameras_schnellwahl`` (voreingestellt große Städte).
    Zeile „Name“ = ganzer Ort, „Name | Adresse | 10 km“ = Umkreis um die Adresse."""
    out = []
    for line in str(core.get("verkehrskameras_schnellwahl") or "").splitlines():
        parts = [p.strip() for p in line.split("|")]
        if not parts[0] or len(parts[0]) > 60:
            continue
        if len(parts) == 1:
            out.append({"label": parts[0], "label_raw": parts[0], "ort": parts[0], "modus": "ort", "radius_km": None})
            continue
        ort = parts[1] or parts[0]
        try:
            km = radius_m(parts[2] if len(parts) > 2 else "") / 1000
        except KameraError:
            km = DEFAULT_RADIUS_M / 1000
        out.append({"label": parts[0], "label_raw": parts[0], "ort": ort[:MAX_LEN], "modus": "umkreis", "radius_km": km})
    return out[:16]


def pick_for(core: "Core", text: str) -> dict | None:
    """Schnellwahl-Eintrag zu einem Namen („Großraum München“) – für Chat und Telegram."""
    key = " ".join((text or "").lower().split())
    return next((p for p in quick_picks(core) if p["label"].lower() == key), None)


def overview(core: "Core", user: dict) -> dict:
    items = recent(core, user)
    return {"recent": items, "current": get(core, user, items[0]["id"]) if items else None,
            "radii_km": list(RADII_KM), "windy_key": bool(core.get("windy_webcams_api_key")),
            "favorites": favorites(core, user), "quick": quick_picks(core)}


def select(core: "Core", user: dict, search_id: str) -> dict:
    _row(core, user, search_id)
    core.db.x("UPDATE traffic_cams SET created_at = ? WHERE id = ? AND user_id = ?", (time.time(), search_id,
                                                                                       user["id"]))
    return get(core, user, search_id)


def remove(core: "Core", user: dict, search_id: str) -> None:
    _row(core, user, search_id)
    core.db.x("DELETE FROM traffic_cams WHERE id = ? AND user_id = ?", (search_id, user["id"]))


def ground_image(core: "Core", user: dict, search_id: str) -> bytes:
    row = _row(core, user, search_id)
    if not row["ground"]:
        raise KameraError("Für diese Suche gibt es keine Karte.")
    return base64.b64decode(row["ground"])


# --- Livebild ------------------------------------------------------------------------------------------------------
def _camera(core: "Core", user: dict, search_id: str, cam_id: str) -> dict:
    row = _row(core, user, search_id)
    cam = next((c for c in json.loads(row["result"] or "{}").get("cameras") or [] if c.get("id") == cam_id), None)
    if cam is None:
        raise KameraError("Diese Kamera gehört nicht zu der Suche.")
    return cam


def _host_ok(source: str, url: str) -> tuple[bool, bool]:
    """(erlaubt, beliebiger öffentlicher Host). TfL liegt in einem S3-Eimer – dort nur dieser Eimer."""
    from .osint.sources import SOURCES_BY_ID

    parsed = urlparse(url)
    if parsed.scheme not in ("http", "https") or not parsed.hostname:
        return False, False
    if source in IMAGE_DOMAINS:  # Bilder liegen auf Unterdomains der Behörde (images-webcams.windy.com …)
        host = parsed.hostname
        return (any(host == d or host.endswith("." + d) for d in IMAGE_DOMAINS[source]),
                host not in SOURCES_BY_ID[source].hosts)
    if source == "tfl":
        return (parsed.hostname == "s3-eu-west-1.amazonaws.com" and parsed.path.startswith("/jamcams.tfl.gov.uk/"),
                False)
    if source in ("autobahn", "osm"):  # Bildadressen der Betreiber: jeder öffentliche Host (SSRF-Schutz in net.py)
        return True, parsed.hostname not in SOURCES_BY_ID[source].hosts
    return parsed.hostname in SOURCES_BY_ID[source].hosts, False


async def snapshot(core: "Core", user: dict, search_id: str, cam_id: str, video: bool = False) -> tuple[bytes, str]:
    """Das aktuelle Bild (oder kurze Video) einer Kamera – von Ægis abgeholt, ``SNAP_TTL`` Sekunden zwischengehalten."""
    _allowed(core, user)
    return await _snap(core, _camera(core, user, search_id, cam_id), video)


async def _snap(core: "Core", cam: dict, video: bool = False) -> tuple[bytes, str]:
    from .osint import service
    from .osint.net import OsintHttp, SourceError

    key = f"{cam['id']}|{int(video)}"
    hit = _SNAPS.get(key)
    if hit and hit[0] > time.time():
        return hit[1], hit[2]
    source = cam["source"]
    async with OsintHttp(core.http_transport, service.disabled_sources(core)) as http:
        try:
            url = cam.get("video") if video else cam.get("image")
            fresh = _FRESH.get(cam["id"])
            if source == "windy" and not video and time.time() - float(cam.get("seen") or 0) < WINDY_URL_TTL:
                pass  # Bildadresse aus der Suche gilt noch – kein Abruf bei Windy (Kamerawand: viele Bilder auf einmal)
            elif source == "windy" and not video and fresh and fresh[0] > time.time():
                url = fresh[1]
            elif source == "windy" and not video:  # Bildadressen von Windy gelten nur 10 Minuten: frisch holen
                native = cam["id"].split(":", 1)[1]
                data = await http.json("windy", f"{WINDY}/{native}", {"include": "images"},
                                       headers={"x-windy-api-key": core.get("windy_webcams_api_key") or ""})
                current = ((data or {}).get("images") or {}).get("current") or {} if isinstance(data, dict) else {}
                url = current.get("preview") or current.get("thumbnail") or url
                http.forget(f"{WINDY}/{native}", {"include": "images"})
                if len(_FRESH) > 3000:
                    _FRESH.clear()
                _FRESH[cam["id"]] = (time.time() + WINDY_URL_TTL, url)
            elif source == "lta" and not video:  # LTA legt jede Minute ein neues Bild unter neuer Adresse ab
                native = cam["id"].split(":", 1)[1]
                url = next((str(c.get("image") or "") for c in _lta_cameras(await http.json("lta", LTA))
                            if str(c.get("camera_id")) == native), "") or url
            if not url and cam.get("kind") == "standort":
                raise KameraError(f"{cam['provider']} veröffentlicht für diese Kamera nur den Standort, kein Bild.")
            if not url:
                raise KameraError("Diese Kamera stellt kein Bild bereit – „Beim Anbieter öffnen“ zeigt sie dort.")
            ok, any_public = _host_ok(source, url)
            if not ok:
                raise KameraError("Die Bildadresse dieser Kamera liegt nicht beim Betreiber – Ægis lädt sie nicht.")
            response = await http.get(source, url, timeout=20, allow_any_public=any_public, max_redirects=2)
        except SourceError as exc:
            raise KameraError(str(exc)) from exc
    kind = response.headers.get("content-type", "").split(";")[0].strip().lower()
    body = response.content
    if video:
        if not kind.startswith("video/") and not url.lower().endswith(".mp4"):
            raise KameraError("Die Kamera hat kein Video geliefert.")
        kind = kind if kind.startswith("video/") else "video/mp4"
        if len(body) > MAX_VIDEO:
            raise KameraError("Das Video ist zu groß.")
    else:
        if not kind.startswith("image/") or len(body) < 200:
            raise KameraError("Die Kamera hat gerade kein Bild geliefert – später noch einmal versuchen.")
        if kind not in ("image/jpeg", "image/png", "image/webp", "image/gif"):
            raise KameraError("Die Kamera liefert ein unbekanntes Bildformat.")
        if len(body) > MAX_IMAGE:
            raise KameraError("Das Bild ist zu groß.")
    if len(_SNAPS) >= _SNAP_LIMIT:
        for old in sorted(_SNAPS, key=lambda k: _SNAPS[k][0])[:_SNAP_LIMIT // 3]:
            _SNAPS.pop(old, None)
    _SNAPS[key] = (time.time() + SNAP_TTL, body, kind)
    return body, kind


# --- Merkliste ------------------------------------------------------------------------------------------------------
def _public(cam: dict) -> dict:
    out = {k: v for k, v in cam.items() if k not in ("image", "video")}
    out["has_image"] = bool(cam.get("image")) or cam.get("source") in FRESH_IMAGES
    out["has_video"] = bool(cam.get("video"))
    return out


def favorites(core: "Core", user: dict) -> list[dict]:
    """Gemerkte Kameras, neueste zuerst – ohne Bildadressen (die bleiben auf dem Server)."""
    out = []
    for row in core.db.q("SELECT id, cam, label, created_at FROM traffic_cam_favs WHERE user_id = ? "
                         "ORDER BY created_at DESC", (user["id"],)):
        cam = _public(json.loads(row["cam"] or "{}"))
        out.append({**cam, "fav": row["id"], "label": row["label"], "saved_at": row["created_at"]})
    return out


def favorite(core: "Core", user: dict, search_id: str, cam_id: str) -> list[dict]:
    """Kamera aus einer Suche merken (die ganze Kamera wird kopiert, sie bleibt auch, wenn die Suche weg ist)."""
    row = _row(core, user, search_id)
    result = json.loads(row["result"] or "{}")
    cam = next((c for c in result.get("cameras") or [] if c.get("id") == cam_id), None)
    if cam is None:
        raise KameraError("Diese Kamera gehört nicht zu der Suche.")
    keep = {k: cam.get(k) for k in ("id", "source", "title", "lat", "lon", "subtitle", "image", "video", "page",
                                    "player", "kind", "provider") if cam.get(k) not in (None, "")}
    label = str((result.get("area") or {}).get("name") or result.get("query") or "")[:80]
    old = core.db.one("SELECT id FROM traffic_cam_favs WHERE user_id = ? AND cam_id = ?", (user["id"], cam["id"]))
    if old is None:
        count = core.db.one("SELECT COUNT(*) AS n FROM traffic_cam_favs WHERE user_id = ?", (user["id"],))["n"]
        if count >= MAX_FAVS:
            raise KameraError(f"Die Merkliste ist voll ({MAX_FAVS} Kameras) – erst eine entfernen.")
    core.db.x("INSERT INTO traffic_cam_favs(id, user_id, cam_id, cam, label, created_at) VALUES(?,?,?,?,?,?) "
              "ON CONFLICT(user_id, cam_id) DO UPDATE SET cam = excluded.cam, label = excluded.label",
              (old["id"] if old else secrets.token_hex(6), user["id"], cam["id"],
               json.dumps(keep, ensure_ascii=False), label, time.time()))
    return favorites(core, user)


def unfavorite(core: "Core", user: dict, fav_id: str) -> list[dict]:
    core.db.x("DELETE FROM traffic_cam_favs WHERE (id = ? OR cam_id = ?) AND user_id = ?", (fav_id, fav_id, user["id"]))
    return favorites(core, user)


def _fav(core: "Core", user: dict, fav_id: str) -> dict:
    row = core.db.one("SELECT cam FROM traffic_cam_favs WHERE id = ? AND user_id = ?", (fav_id, user["id"]))
    if row is None:
        raise KameraError("Diese Kamera steht nicht (mehr) auf der Merkliste.")
    return json.loads(row["cam"] or "{}")


async def fav_snapshot(core: "Core", user: dict, fav_id: str, video: bool = False) -> tuple[bytes, str]:
    _allowed(core, user)
    return await _snap(core, _fav(core, user, fav_id), video)


def widget_data(core: "Core", user: dict) -> dict:
    """Startseiten-Widget „Lieblingskameras“: die gemerkten Kameras (ohne Bildadressen)."""
    items = favorites(core, user)
    return {"favorites": items[:8], "count": len(items)}


def page_link(core: "Core", user: dict, search_id: str, cam_id: str) -> str:
    cam = _camera(core, user, search_id, cam_id)
    return cam.get("page") or cam.get("player") or ""


# --- Text für Chat und Telegram ------------------------------------------------------------------------------------
def as_text(result: dict, limit: int = 12) -> str:
    area = result.get("area") or {}
    cams = result.get("cameras") or []
    where = (f"im ganzen Ort {area.get('name') or result['query']}" if result.get("mode") == "ort"
             else f"im Umkreis von {km_text(result['radius_m'])} um {result['query']}")
    lines = [f"{len(cams)} öffentliche {'Kamera' if len(cams) == 1 else 'Kameras'} {where}"]
    for cam in cams[:limit]:
        lines.append(f"{cam['n']}. {cam['title']} – {km_text(cam['dist_m'])}, {cam['provider']}")
    if len(cams) > limit:
        lines.append(f"… und {len(cams) - limit} weitere")
    for state in result.get("sources") or []:
        if state["state"] == "fehler":
            lines.append(f"{state['name']}: nicht erreichbar ({state['error']})")
        elif state["note"] and state["state"] != "kein_gebiet":
            lines.append(f"{state['name']}: {state['note']}")
    if area.get("note"):
        lines.append(area["note"])
    if not cams:
        lines.append("Mehr finden: den Umkreis erweitern oder den ganzen Ort wählen.")
    return "\n".join(lines)


def favorites_text(items: list[dict]) -> str:
    if not items:
        return ("Noch keine Kamera gemerkt. In „Verkehrskameras“ eine Kamera öffnen und auf „Merken“ tippen – oder im "
                "Chat „merke Kamera 3“ nach einer Suche.")
    lines = [f"{len(items)} gemerkte {'Kamera' if len(items) == 1 else 'Kameras'}"]
    for i, cam in enumerate(items, 1):
        lines.append(f"{i}. {cam['title']} – {cam.get('label') or cam.get('subtitle') or ''}, {cam['provider']}"
                     .replace(" – , ", " – "))
    return "\n".join(lines)


def favorite_number(core: "Core", user: dict, number: int) -> tuple[dict, list[dict]]:
    """Kamera Nr. ``number`` der letzten Suche merken (Chat: „merke Kamera 3“). Gibt (Kamera, Merkliste) zurück."""
    items = recent(core, user)
    if not items:
        raise KameraError("Es gibt noch keine Kamerasuche – erst Kameras suchen, dann eine Nummer merken.")
    result = get(core, user, items[0]["id"])
    cam = next((c for c in result.get("cameras") or [] if c.get("n") == int(number or 0)), None)
    if cam is None:
        raise KameraError(f"In der letzten Suche ({result['query']}) gibt es keine Kamera Nr. {number}.")
    return cam, favorite(core, user, result["id"], cam["id"])
