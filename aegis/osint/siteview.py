"""Standortbilder: Straßenfotos und amtliches Luftbild vom Firmensitz – und ein KI-Abgleich mit den Firmenangaben.

Warum keine Verkehrskameras? Geprüft am 2026-11-12: Die Autobahn-Webcams senden seit 2022 keine Bilder mehr ins
Netz, Stadtkameras haben keine offene Schnittstelle, und Kameras zeigen Kreuzungen statt einer bestimmten Adresse.
Live-Bilder würden zudem das Beobachten von Menschen ermöglichen. Ægis nutzt deshalb nur unbewegte, ältere Aufnahmen,
auf denen Gesichter und Kennzeichen bereits unkenntlich sind:

- **Mapillary** (Meta): Straßenfotos von Freiwilligen, CC BY-SA 4.0, Gesichter und Kennzeichen werden vom Dienst
  automatisch verpixelt. Braucht einen kostenlosen Zugangsschlüssel.
- **Panoramax** (OpenStreetMap France / IGN): offene Straßenfotos ohne Schlüssel, ebenfalls verpixelt.
- **Amtliche Luftbilder (Orthophotos)** der Vermessungsverwaltungen der Länder über deren freie WMS-Dienste.
  Die Ebene sucht Ægis selbst aus den Dienstbeschreibungen (GetCapabilities) aus.

Gespeichert werden kleine Vorschaubilder ohne Metadaten im verschlüsselten Bericht. Das Bildmodell beschreibt nur
Gebäude, Gelände und Schilder – keine Personen, keine Fahrzeuge oder Kennzeichen.
"""
from __future__ import annotations

import base64
import datetime as dt
import io
import logging
import math
import re
import xml.etree.ElementTree as ET
from typing import Any
from urllib.parse import urlencode, urlparse

from . import names
from .orthophotos import ORTHOPHOTO_HOSTS, ORTHOPHOTO_SERVICES, STATES
from .net import OsintHttp, SourceDisabled, SourceError
from .report import Report

log = logging.getLogger("aegis.osint")

MAPILLARY = "https://graph.mapillary.com/images"
MAPILLARY_VIEW = "https://www.mapillary.com/app/?pKey={id}&focus=photo"
MAPILLARY_IMAGE_HOSTS = (".fbcdn.net", ".mapillary.com", ".fbsbx.com")
PANORAMAX = "https://api.panoramax.xyz/api/search"
PANORAMAX_VIEW = "https://api.panoramax.xyz/#focus=pic&pic={id}"
SEARCH_RADIUS = 75          # Meter um den Firmensitz, in denen Straßenfotos gesucht werden
MAX_STREET = 4              # gespeicherte Straßenfotos je Recherche
MAX_DOWNLOAD = 6 * 1024 * 1024
ORTHO_HALF = 110            # halbe Kantenlänge des Ausschnitts für das Bildmodell (Meter)
ORTHO_PX = 768
GROUND_PX = 1024           # Luftbild als Boden des 3D-Modells: deckt den ganzen Umkreis ab
OLD_YEARS = 4               # ab dieser Aufnahmezeit gilt ein Straßenfoto als alt
FACING_DEG = 55             # so weit darf die Blickrichtung vom Gebäude abweichen

BUILDINGS = {"buero": "Bürogebäude", "gewerbe": "Gewerbegebäude", "halle": "Halle", "lager": "Lager/Logistik",
             "produktion": "Produktion/Werk", "laden": "Ladengeschäft", "wohnhaus": "Wohnhaus (Ein-/Zweifamilienhaus)",
             "mehrfamilienhaus": "Mehrfamilienhaus", "gemischt": "Wohn- und Geschäftshaus", "baustelle": "Baustelle",
             "unbebaut": "unbebaut / Brachfläche", "sonstiges": "Sonstiges", "unklar": "nicht erkennbar"}
FOOTPRINT = {"passt": "Grundriss stimmt mit dem Luftbild überein", "groesser": "Gebäude im Luftbild größer als in der Karte",
             "kleiner": "Gebäude im Luftbild kleiner als in der Karte", "verschoben": "Gebäude im Luftbild versetzt",
             "kein_gebaeude": "im Luftbild kein Gebäude am Grundriss", "unklar": "Grundriss nicht beurteilbar"}
FITS = {"passt": "passt zur Tätigkeit", "teilweise": "passt teilweise", "passt_nicht": "passt nicht zur Tätigkeit",
        "unklar": "nicht beurteilbar"}
DIRECTIONS = ("Norden", "Nordosten", "Osten", "Südosten", "Süden", "Südwesten", "Westen", "Nordwesten")

SITE_SYSTEM = """Du prüfst Bilder eines Firmenstandorts für eine Geschäftspartnerprüfung: ein senkrechtes Luftbild
(Bild 1, die rote Linie umrandet das Gebäude an der Anschrift laut Karte, das Kreuz markiert die Anschrift) und
gegebenenfalls Straßenfotos aus der Umgebung.
Antworte ausschließlich mit einem JSON-Objekt:
{"gebaeude": "buero|gewerbe|halle|lager|produktion|laden|wohnhaus|mehrfamilienhaus|gemischt|baustelle|unbebaut|sonstiges|unklar",
 "beschreibung": "zwei sachliche Sätze zu Gebäude und Gelände",
 "schilder": ["lesbarer Text auf Firmenschildern, Briefkästen oder Fassaden, wörtlich"],
 "passt": "passt|teilweise|passt_nicht|unklar",
 "begruendung": "ein Satz: passt das Gebäude zur angegebenen Tätigkeit und Größe?",
 "beobachtungen": ["z. B. Laderampen, Lkw-Stellplätze, Schornstein, Schaufenster, Klingelschild"],
 "grundriss": "passt|groesser|kleiner|verschoben|kein_gebaeude|unklar",
 "grundriss_hinweis": "ein Satz: stimmt die rote Linie (Grundriss laut OpenStreetMap) mit dem Gebäude im Luftbild überein?"}
Regeln: Beschreibe nur Gebäude, Gelände und Schilder. Identifiziere keine Personen, beschreibe keine Personen,
lies keine Kennzeichen. Text nur wörtlich übernehmen. Straßenfotos können älter sein und ein Nachbargebäude zeigen –
im Zweifel „unklar“. Antworte auf Deutsch."""


# --- Hilfen ---------------------------------------------------------------------------------------------
def meters(lat0: float, lon0: float, lat: float, lon: float) -> tuple[float, float]:
    """Meter östlich/nördlich von (lat0, lon0)."""
    return (lon - lon0) * 111_320 * math.cos(math.radians(lat0)), (lat - lat0) * 110_574


def bbox(lat: float, lon: float, half: float) -> tuple[float, float, float, float]:
    """(West, Süd, Ost, Nord) eines Quadrats mit halber Kantenlänge ``half`` Meter."""
    dlon = half / (111_320 * math.cos(math.radians(lat)))
    dlat = half / 110_574
    return lon - dlon, lat - dlat, lon + dlon, lat + dlat


def bearing(dx: float, dy: float) -> float:
    """Kompassrichtung (0 = Norden, 90 = Osten) eines Vektors in Metern."""
    return (math.degrees(math.atan2(dx, dy)) + 360) % 360


def angle_diff(a: float, b: float) -> float:
    return abs((a - b + 180) % 360 - 180)


def direction(deg: float) -> str:
    return DIRECTIONS[round(deg / 45) % 8]


def state_of(label: str) -> str:
    """Bundesland aus der Ortsangabe von Nominatim („…, Hamburg, 20457, Deutschland“)."""
    parts = [p.strip() for p in (label or "").split(",")]
    if not any(p in ("Deutschland", "Germany") for p in parts):
        return ""
    for part in reversed(parts):
        cleaned = re.sub(r"^(\d{5}\s+|Freistaat\s+|Freie und Hansestadt\s+|Freie Hansestadt\s+|Land\s+)", "", part)
        if cleaned in STATES:
            return cleaned
    return ""


def parse_services(text: str) -> dict[str, tuple[str, str, str, str]]:
    """Einstellung „Bundesland: URL | Ebene | Lizenz | Quellenvermerk“ (eine Zeile je Land, nur URL ist Pflicht)."""
    out: dict[str, tuple[str, str, str, str]] = {}
    for line in (text or "").splitlines():
        state, _, rest = line.partition(":")
        state, rest = state.strip(), rest.strip()
        if not state or not rest or state.startswith("#"):
            continue
        bits = [b.strip() for b in rest.split("|")]
        url = bits[0]
        if not url.startswith("https://") or state not in STATES:
            continue
        bits += [""] * 4
        out[state] = (url, bits[1], bits[2] or "laut Dienstbeschreibung", bits[3] or state)
    return out


def _date(value: Any) -> str:
    """Aufnahmedatum als JJJJ-MM-TT aus Millisekunden (Mapillary) oder ISO-Text (Panoramax)."""
    if isinstance(value, (int, float)) and value > 0:
        return dt.datetime.fromtimestamp(value / 1000, dt.timezone.utc).date().isoformat()
    match = re.match(r"(\d{4}-\d{2}-\d{2})", str(value or ""))
    return match.group(1) if match else ""


def years_old(day: str, today: dt.date | None = None) -> float | None:
    try:
        taken = dt.date.fromisoformat(day)
    except ValueError:
        return None
    return ((today or dt.date.today()) - taken).days / 365.25


def _thumb(data: bytes, side: int, quality: int = 78) -> tuple[str, bytes] | None:
    """Vorschaubild (Daten-URI) und Bild für das Modell – beides ohne Metadaten."""
    from PIL import Image, UnidentifiedImageError

    from .images import _jpeg

    try:
        image = Image.open(io.BytesIO(data))
        image.load()
    except (UnidentifiedImageError, OSError, ValueError, Image.DecompressionBombError):
        return None
    small = _jpeg(image, side, quality)
    return "data:image/jpeg;base64," + base64.b64encode(small).decode(), _jpeg(image, 1024, 80)


# --- Straßenfotos ----------------------------------------------------------------------------------------
def parse_mapillary(data: Any) -> list[dict]:
    out = []
    for item in (data or {}).get("data") or [] if isinstance(data, dict) else []:
        geometry = item.get("computed_geometry") or item.get("geometry") or {}
        coords = geometry.get("coordinates") or []
        url = str(item.get("thumb_1024_url") or "")
        if len(coords) != 2 or not url.startswith("https://"):
            continue
        angle = item.get("computed_compass_angle", item.get("compass_angle"))
        creator = item.get("creator") or {}
        out.append({"provider": "Mapillary", "source": "mapillary", "id": str(item.get("id") or ""),
                    "lon": float(coords[0]), "lat": float(coords[1]),
                    "angle": float(angle) if isinstance(angle, (int, float)) else None,
                    "pano": bool(item.get("is_pano")), "captured": _date(item.get("captured_at")),
                    "author": str(creator.get("username") or "")[:60], "license": "CC BY-SA 4.0",
                    "image_url": url, "url": MAPILLARY_VIEW.format(id=item.get("id"))})
    return out


def parse_panoramax(data: Any) -> list[dict]:
    out = []
    for item in (data or {}).get("features") or [] if isinstance(data, dict) else []:
        coords = (item.get("geometry") or {}).get("coordinates") or []
        props = item.get("properties") or {}
        assets = item.get("assets") or {}
        url = str((assets.get("sd") or assets.get("thumb") or {}).get("href") or "")
        if len(coords) < 2 or not url.startswith("https://"):
            continue
        angle = props.get("view:azimuth")
        providers = item.get("providers") or props.get("providers") or []
        author = next((str(p.get("name")) for p in providers if isinstance(p, dict) and p.get("name")), "")
        out.append({"provider": "Panoramax", "source": "panoramax", "id": str(item.get("id") or ""),
                    "lon": float(coords[0]), "lat": float(coords[1]),
                    "angle": float(angle) if isinstance(angle, (int, float)) else None,
                    "pano": "360" in str(props.get("pers:interior_orientation") or {}).lower()
                            or str(props.get("geovisio:type") or "") == "equirectangular",
                    "captured": _date(props.get("datetime")), "author": author[:60],
                    "license": str(props.get("license") or "offene Lizenz")[:40], "image_url": url,
                    "url": PANORAMAX_VIEW.format(id=item.get("id"))})
    return out


def choose(photos: list[dict], lat: float, lon: float, target: tuple[float, float] = (0.0, 0.0),
           limit: int = MAX_STREET, today: dt.date | None = None) -> list[dict]:
    """Die aussagekräftigsten Straßenfotos: nah, mit Blick auf das Gebäude, möglichst neu, nicht vom selben Fleck."""
    scored = []
    for photo in photos:
        x, y = meters(lat, lon, photo["lat"], photo["lon"])
        dx, dy = target[0] - x, target[1] - y
        dist = math.hypot(dx, dy)
        if dist > SEARCH_RADIUS:
            continue
        toward = bearing(dx, dy)
        facing = photo["angle"] is not None and not photo["pano"] and angle_diff(photo["angle"], toward) <= FACING_DEG
        age = years_old(photo["captured"], today)
        score = dist / 10 + (0 if facing or photo["pano"] else 4) + (2 if photo["pano"] else 0) \
            + (min(age, 10) * 0.6 if age is not None else 3)
        scored.append((score, {**photo, "distance": round(dist), "facing": facing, "toward": direction(toward),
                               "x": x, "y": y, "age": round(age, 1) if age is not None else None}))
    picked: list[dict] = []
    for _, photo in sorted(scored, key=lambda s: s[0]):
        if any(math.hypot(photo["x"] - p["x"], photo["y"] - p["y"]) < 10 for p in picked):
            continue
        picked.append(photo)
        if len(picked) >= limit:
            break
    return picked


async def _street_search(http: OsintHttp, token: str, lat: float, lon: float, report: Report) -> list[dict]:
    west, south, east, north = bbox(lat, lon, SEARCH_RADIUS)
    found: list[dict] = []
    if token and http.enabled("mapillary"):
        try:
            data = await http.json("mapillary", MAPILLARY, {
                "fields": "id,captured_at,compass_angle,computed_compass_angle,geometry,computed_geometry,"
                          "thumb_1024_url,creator,is_pano",
                "bbox": f"{west:.6f},{south:.6f},{east:.6f},{north:.6f}", "limit": 80},
                headers={"Authorization": f"OAuth {token}"})
            found += parse_mapillary(data)
        except SourceDisabled:
            pass
        except SourceError as exc:
            report.error("mapillary", str(exc))
    if http.enabled("panoramax"):
        try:
            data = await http.json("panoramax", PANORAMAX, {
                "bbox": f"{west:.6f},{south:.6f},{east:.6f},{north:.6f}", "limit": 60})
            found += parse_panoramax(data)
        except SourceDisabled:
            pass
        except SourceError as exc:
            report.error("panoramax", str(exc))
    return found


def _image_host_ok(photo: dict) -> bool:
    host = (urlparse(photo["image_url"]).hostname or "").lower()
    if photo["source"] == "mapillary":
        return any(host.endswith(s) for s in MAPILLARY_IMAGE_HOSTS)
    return bool(host)


async def _download(http: OsintHttp, photo: dict) -> dict | None:
    if not _image_host_ok(photo):
        return None
    try:
        response = await http.get(photo["source"], photo["image_url"], allow_any_public=True, max_redirects=2,
                                  timeout=20)
    except SourceError:
        return None
    kind = response.headers.get("content-type", "").lower()
    if (kind and not kind.startswith("image/")) or not response.content or len(response.content) > MAX_DOWNLOAD:
        return None
    made = _thumb(response.content, 560)
    if made is None:
        return None
    return {**photo, "thumb": made[0], "_probe": made[1]}


# --- Luftbild --------------------------------------------------------------------------------------------
def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def pick_layer(xml: bytes) -> dict | None:
    """Sucht in der Dienstbeschreibung die Ebene mit dem aktuellen Farb-Luftbild und die nutzbare Projektion."""
    if len(xml) > 8 * 1024 * 1024 or b"<!ENTITY" in xml[:4096]:
        return None
    try:
        root = ET.fromstring(xml)
    except ET.ParseError:
        return None
    version = root.attrib.get("version", "1.3.0")
    best: tuple[float, dict] | None = None

    def walk(node: ET.Element, inherited: set[str]) -> None:
        nonlocal best
        crs = set(inherited)
        name, title = "", ""
        for child in node:
            tag = _local(child.tag)
            if tag in ("CRS", "SRS"):
                crs |= set((child.text or "").upper().split())
            elif tag == "Name":
                name = (child.text or "").strip()
            elif tag == "Title":
                title = (child.text or "").strip()
        if name:
            text = f"{name} {title}".lower()
            score = 0.0
            if re.search(r"dop|ortho|luftbild|aerial|orthofoto", text):
                score += 5
            if re.search(r"rgb|farb|col|_c\b|dop\d+c|true", text):
                score += 2
            if re.search(r"cir|infrarot|nir|grau|\bsw\b|info|histor|metadat|kachel|blatt|befliegung|aktual|datum|"
                         r"footprint|uebersicht|übersicht|schnitt|vorschau|raster_?index|dgm|dom|relief|hoehe|höhe", text):
                score -= 6
            years = [int(y) for y in re.findall(r"(?:19|20)\d{2}", text)]
            if years:
                score += (max(years) - 2000) / 20
            if not ({"EPSG:4326", "EPSG:3857", "EPSG:900913"} & crs):
                score -= 20
            if score > 0 and (best is None or score > best[0]):
                best = (score, {"layer": name, "title": title or name, "version": version,
                                "crs": "EPSG:4326" if "EPSG:4326" in crs else "EPSG:3857"})
        for child in node:
            if _local(child.tag) == "Layer":
                walk(child, crs)

    for node in root.iter():
        if _local(node.tag) == "Capability":
            for child in node:
                if _local(child.tag) == "Layer":
                    walk(child, set())
            break
    return best[1] if best else None


def getmap_params(layer: dict, lat: float, lon: float, half: float = ORTHO_HALF, px: int = ORTHO_PX) -> dict:
    west, south, east, north = bbox(lat, lon, half)
    if layer["crs"] == "EPSG:3857":
        def merc(la: float, lo: float) -> tuple[float, float]:
            return 6378137 * math.radians(lo), 6378137 * math.log(math.tan(math.pi / 4 + math.radians(la) / 2))
        (x1, y1), (x2, y2) = merc(south, west), merc(north, east)
        box = f"{x1:.2f},{y1:.2f},{x2:.2f},{y2:.2f}"
    elif layer["version"].startswith("1.3"):
        box = f"{south:.7f},{west:.7f},{north:.7f},{east:.7f}"  # WMS 1.3.0 mit EPSG:4326: Breite zuerst
    else:
        box = f"{west:.7f},{south:.7f},{east:.7f},{north:.7f}"
    crs_key = "CRS" if layer["version"].startswith("1.3") else "SRS"
    return {"SERVICE": "WMS", "VERSION": layer["version"], "REQUEST": "GetMap", "LAYERS": layer["layer"],
            "STYLES": "", crs_key: layer["crs"], "BBOX": box, "WIDTH": px, "HEIGHT": px, "FORMAT": "image/jpeg"}


def draw_overlay(data: bytes, scene: dict, half: float = ORTHO_HALF) -> bytes:
    """Gebäude am Sitz (rot umrandet), Anschrift (Kreuz) und Maßstab ins Luftbild zeichnen."""
    from PIL import Image, ImageDraw, ImageFont

    image = Image.open(io.BytesIO(data)).convert("RGB")
    w, h = image.size
    draw = ImageDraw.Draw(image)

    def px(x: float, y: float) -> tuple[float, float]:
        return (x + half) / (2 * half) * w, (half - y) / (2 * half) * h

    line = max(2, w // 256)
    for building in scene.get("buildings") or []:
        if building.get("hq") and len(building.get("p") or []) >= 3:
            points = [px(*p) for p in building["p"]]
            draw.line(points + points[:1], fill=(255, 64, 48), width=line, joint="curve")
    cx, cy = px(0, 0)
    size = w / 60
    draw.line([(cx - size, cy), (cx + size, cy)], fill=(255, 255, 255), width=line)
    draw.line([(cx, cy - size), (cx, cy + size)], fill=(255, 255, 255), width=line)
    bar = 50 / (2 * half) * w
    try:
        font = ImageFont.load_default(size=max(12, w // 48))
    except TypeError:  # ältere Pillow-Versionen ohne Schriftgröße
        font = ImageFont.load_default()
    label_w = draw.textlength("50 m", font=font)
    x0, y0, pad = w * 0.04, h * 0.95, max(6, w // 110)
    draw.rounded_rectangle([x0 - pad, y0 - 2.6 * pad - font.size // 2, x0 + bar + label_w + 2.2 * pad, y0 + pad],
                           radius=pad, fill=(0, 0, 0))
    draw.line([(x0, y0), (x0 + bar, y0)], fill=(255, 255, 255), width=line)
    for x in (x0, x0 + bar):
        draw.line([(x, y0 - pad), (x, y0)], fill=(255, 255, 255), width=line)
    draw.text((x0 + bar + pad, y0 - font.size + line), "50 m", fill=(255, 255, 255), font=font)
    buffer = io.BytesIO()
    image.save(buffer, "JPEG", quality=82, optimize=True)
    return buffer.getvalue()


async def orthophoto(http: OsintHttp, scene: dict, state: str, extra: dict[str, tuple[str, str, str, str]]
                     ) -> dict | None:
    """Luftbild des Firmensitzes vom freien WMS-Dienst des Landes. ``None``, wenn es für das Land keinen gibt."""
    custom = extra.get(state)
    if custom:
        url, layer_name, license_, credit = custom
    elif state in ORTHOPHOTO_SERVICES:
        url, license_, credit = ORTHOPHOTO_SERVICES[state]
        layer_name = ""
    else:
        return None
    official = (urlparse(url).hostname or "") in ORTHOPHOTO_HOSTS
    caps_url = f"{url}{'&' if '?' in url else '?'}{urlencode({'SERVICE': 'WMS', 'REQUEST': 'GetCapabilities'})}"
    response = await http.get("orthophoto", caps_url, allow_any_public=not official, timeout=30)
    layer = pick_layer(response.content)
    if layer_name:
        layer = {**(layer or {"version": "1.3.0", "crs": "EPSG:4326", "title": layer_name}), "layer": layer_name}
    if layer is None:
        raise SourceError(f"Der Luftbild-Dienst für {state} nennt keine passende Ebene.")
    half = float(scene.get("radius") or 210)
    params = getmap_params(layer, scene["lat"], scene["lon"], half, GROUND_PX)
    image = await http.get("orthophoto", url, params, allow_any_public=not official, timeout=60)
    kind = image.headers.get("content-type", "").lower()
    if not kind.startswith("image/") or len(image.content) < 2000:
        raise SourceError(f"Der Luftbild-Dienst für {state} hat kein Bild geliefert.")
    try:
        ground, detail = split_ground(image.content, half)
        drawn = draw_overlay(detail, scene)
    except Exception as exc:  # noqa: BLE001 – kaputtes Bild
        raise SourceError(f"Das Luftbild für {state} ließ sich nicht lesen.") from exc
    made = _thumb(drawn, ORTHO_PX, 80)
    if made is None:
        raise SourceError(f"Das Luftbild für {state} ließ sich nicht lesen.")
    return {"state": state, "service": url, "layer": layer["layer"], "layer_title": layer.get("title", ""),
            "license": license_, "credit": credit, "image": made[0], "_probe": made[1],
            "ground": "data:image/jpeg;base64," + base64.b64encode(ground).decode(), "ground_half": half,
            "size_m": ORTHO_HALF * 2, "official": official}


def split_ground(data: bytes, half: float) -> tuple[bytes, bytes]:
    """Aus dem Luftbild des ganzen Umkreises: Bodentextur fürs 3D-Modell und der Ausschnitt ums Gebäude."""
    from PIL import Image

    image = Image.open(io.BytesIO(data)).convert("RGB")
    if image.size != (GROUND_PX, GROUND_PX):
        image = image.resize((GROUND_PX, GROUND_PX), Image.LANCZOS)
    buffer = io.BytesIO()
    image.save(buffer, "JPEG", quality=80, optimize=True)  # ohne Metadaten
    keep = ORTHO_HALF / half
    lo, hi = round(GROUND_PX * (1 - keep) / 2), round(GROUND_PX * (1 + keep) / 2)
    crop = image.crop((lo, lo, hi, hi)).resize((ORTHO_PX, ORTHO_PX), Image.LANCZOS)
    out = io.BytesIO()
    crop.save(out, "JPEG", quality=88)
    return buffer.getvalue(), out.getvalue()


# --- KI-Abgleich -----------------------------------------------------------------------------------------
def parse_assessment(data: dict, company: str) -> dict:
    building = str(data.get("gebaeude") or "unklar").strip().lower()
    building = building if building in BUILDINGS else "sonstiges"
    fits = str(data.get("passt") or "unklar").strip().lower().replace(" ", "_")
    fits = fits if fits in FITS else "unklar"
    signs = [str(s).strip()[:120] for s in data.get("schilder") or [] if isinstance(s, str) and s.strip()][:6]
    notes = [str(s).strip()[:140] for s in data.get("beobachtungen") or [] if isinstance(s, str) and s.strip()][:6]
    sign_match = next((s for s in signs if company and sign_matches(s, company)), "")
    footprint = str(data.get("grundriss") or "unklar").strip().lower().replace(" ", "_")
    footprint = footprint if footprint in FOOTPRINT else "unklar"
    return {"building": building, "building_label": BUILDINGS[building], "fits": fits, "fits_label": FITS[fits],
            "footprint": footprint, "footprint_label": FOOTPRINT[footprint],
            "footprint_note": str(data.get("grundriss_hinweis") or "").strip()[:240],
            "description": str(data.get("beschreibung") or "").strip()[:400],
            "reason": str(data.get("begruendung") or "").strip()[:300], "signs": signs, "notes": notes,
            "company_sign": sign_match}


def sign_matches(sign: str, company: str) -> bool:
    """Steht der Firmenname auf dem Schild? Rechtsform und Füllwörter zählen nicht, ein prägendes Wort genügt."""
    if names.match(company, sign) >= 0.8:
        return True
    words = [w for w in names.key(company).split() if len(w) >= 5]
    text = names.key(sign)
    return bool(words) and words[0] in text.split()


async def assess(core, target: tuple[str, str], company: str, facts: dict, ortho: dict | None,
                 photos: list[dict]) -> dict:
    from ..llm import LLMError
    from . import ai

    lines = [f"Firma: {company}", f"Anschrift: {facts.get('address') or '–'}"]
    for label, key in (("Unternehmensgegenstand laut Register", "purpose"), ("Mitarbeiter", "employees"),
                       ("Gebäude laut Karte", "osm_kind"), ("Branche", "industry")):
        if facts.get(key):
            lines.append(f"{label}: {facts[key]}")
    if ortho:
        lines.append(f"Bild 1: Luftbild {ortho['size_m']} × {ortho['size_m']} m, Norden oben.")
    for index, photo in enumerate(photos, start=2 if ortho else 1):
        lines.append(f"Bild {index}: Straßenfoto vom {photo['captured'] or 'unbekanntem Datum'}, {photo['distance']} m "
                     f"entfernt, " + (f"Blick Richtung Gebäude ({photo['toward']})" if photo["facing"]
                                      else "Blickrichtung unsicher"))
    content: list[dict] = [{"type": "text", "text": "\n".join(lines)}]
    if ortho:
        content.append(ai.image_part(target[0], ortho["_probe"], "image/jpeg"))
    for photo in photos:
        content.append(ai.image_part(target[0], photo["_probe"], "image/jpeg"))
    try:
        answer, _label = await ai.ask(core, target, [{"role": "system", "content": SITE_SYSTEM},
                                                     {"role": "user", "content": content}])
        return {**parse_assessment(ai.json_from(answer), company), "model": target[1]}
    except LLMError as exc:
        return {"error": str(exc)[:200]}
    except (ValueError, TypeError):
        return {"error": "Das Bildmodell hat keine auswertbare Antwort geliefert."}


# --- Ablauf ----------------------------------------------------------------------------------------------
async def investigate(core, http: OsintHttp, report: Report, company: str, facts: dict | None = None,
                      today: dt.date | None = None) -> dict | None:
    """Straßenfotos und Luftbild zum verorteten Firmensitz laden, bewerten und im Bericht ablegen."""
    from . import ai

    scene = report.sections.get("site") or {}
    if not scene.get("found"):
        return None
    facts = dict(facts or {})
    facts.setdefault("address", scene.get("address", ""))
    hq = scene.get("hq") or {}
    if hq:
        facts.setdefault("osm_kind", hq.get("kind_label", ""))
    lat, lon = scene["lat"], scene["lon"]
    target = (hq.get("x", 0.0), hq.get("y", 0.0)) if hq else (0.0, 0.0)
    section: dict[str, Any] = {"address": scene.get("address", ""), "lat": lat, "lon": lon, "photos": [],
                               "ortho": None, "assessment": None, "state": state_of(scene.get("label", ""))}

    found = await _street_search(http, core.get("mapillary_access_token") or "", lat, lon, report)
    section["photos_found"] = len(found)
    picked = choose(found, lat, lon, target, MAX_STREET, today)
    photos = [p for p in [await _download(http, p) for p in picked] if p]
    if photos:
        section["photos"] = photos
        for photo in photos:
            photo["cite"] = report.cite(photo["source"], f"{photo['provider']}-Foto vom {photo['captured'] or '–'} "
                                                         f"({photo['distance']} m)", photo["url"])

    if http.enabled("orthophoto"):
        if section["state"]:
            try:
                ortho = await orthophoto(http, scene, section["state"],
                                         parse_services(core.get("osint_orthophoto_wms") or ""))
                if ortho:
                    ortho["cite"] = report.cite("orthophoto", f"Luftbild {ortho['state']} ({ortho['credit']})",
                                                ortho["service"])
                section["ortho"] = ortho
                if ortho is None:
                    section["ortho_note"] = f"Für {section['state']} ist kein freier Luftbild-Dienst hinterlegt."
            except SourceDisabled:
                pass
            except SourceError as exc:
                report.error("orthophoto", str(exc))
                section["ortho_note"] = str(exc)
        else:
            section["ortho_note"] = "Amtliche Luftbilder gibt es nur für Anschriften in Deutschland."

    model = ai.vision_model(core)
    if model and (section["ortho"] or photos):
        section["assessment"] = await assess(core, model, company, facts, section["ortho"],
                                             [p for p in photos if p.get("_probe")][:3])

    for number, photo in enumerate(photos, start=1):
        photo.pop("_probe", None)
        photo.pop("image_url", None)
        photo.update(n=number, x=round(photo["x"], 1), y=round(photo["y"], 1))
    if section["ortho"]:
        ortho = section["ortho"]
        ortho.pop("_probe", None)
        # Das Luftbild wird zum Boden des 3D-Modells – dieselben Meter wie die OpenStreetMap-Gebäude darüber
        scene["ground"] = {"image": ortho.pop("ground"), "half": ortho.pop("ground_half"), "credit": ortho["credit"],
                           "license": ortho["license"], "state": ortho["state"]}
    scene["pins"] = [{"n": p["n"], "x": p["x"], "y": p["y"], "angle": p["angle"] if not p["pano"] else None,
                      "captured": p["captured"], "provider": p["provider"], "facing": p["facing"]} for p in photos]
    check = section["assessment"] or {}
    if hq and check.get("building") and not check.get("error"):
        from .consistency import building_matches
        seen = check["building"]
        section["osm_match"] = None if seen in ("unklar", "sonstiges") else building_matches(hq.get("kind", ""), seen)
    report.sections["siteview"] = section
    evaluate(report, section, company)
    return section


def evaluate(report: Report, section: dict, company: str) -> None:
    photos, ortho, check = section.get("photos") or [], section.get("ortho"), section.get("assessment") or {}
    cite = (ortho or {}).get("cite") or (photos[0]["cite"] if photos else None)
    if not photos and not ortho:
        report.add("info", "Standort", "Keine Standortbilder gefunden",
                   "Für die Anschrift gibt es weder Straßenfotos in "
                   f"{SEARCH_RADIUS} m Umkreis noch ein freies Luftbild. Das sagt nichts über die Firma aus.",
                   "Standort bei Bedarf selbst auf einer Karte mit Luftbild ansehen.")
        return
    newest = max((p["captured"] for p in photos if p.get("captured")), default="")
    if photos:
        age = years_old(newest)
        report.fact("Straßenfotos am Sitz", f"{len(photos)}, neuestes vom {_de(newest)}" if newest else str(len(photos)),
                    photos[0]["cite"])
        if age is not None and age >= OLD_YEARS:
            section["photos_old"] = True
    if ortho:
        report.fact("Luftbild", f"{ortho['state']}, {ortho['credit']}", ortho["cite"])
    if not check or check.get("error"):
        return
    when = f" (Straßenfotos vom {_de(newest)})" if newest else ""
    detail = f"{check['building_label']}. {check['description']}".strip()
    if check.get("company_sign"):
        report.add("ok", "Standort", "Firmenschild am Standort zu sehen",
                   f"Auf den Standortbildern steht: „{check['company_sign']}“{when}.", cite=cite)
    if check.get("footprint") == "kein_gebaeude" and check["building"] not in ("unbebaut", "baustelle"):
        report.add("mittel", "Standort", "Gebäude laut OpenStreetMap ist im Luftbild nicht zu sehen",
                   f"{check['footprint_note'] or check['footprint_label']}".strip(),
                   "Anschrift bestätigen lassen; Karte oder Luftbild können veraltet sein.", cite)
    elif check.get("footprint") in ("groesser", "kleiner", "verschoben"):
        report.add("info", "Standort", f"Karte und Luftbild weichen ab: {check['footprint_label']}",
                   check.get("footprint_note") or "", "Größe des Betriebs bei Bedarf vor Ort klären.", cite)
    if check["building"] in ("unbebaut", "baustelle"):
        report.add("mittel", "Standort", "An der Anschrift steht laut Luftbild kein fertiges Gebäude",
                   f"{detail} {check['reason']}".strip(),
                   "Anschrift beim Geschäftspartner bestätigen lassen; die Bilder können älter sein als die Firma.", cite)
    elif check["fits"] == "passt_nicht":
        report.add("mittel", "Standort", "Standortbilder passen nicht zur angegebenen Tätigkeit",
                   f"{detail} {check['reason']}{when}".strip(),
                   "Betriebsstätte, Lager oder Produktion erfragen und Nachweise anfordern.", cite)
    elif check["fits"] == "teilweise":
        report.add("info", "Standort", "Standortbilder passen nur teilweise zur Tätigkeit",
                   f"{detail} {check['reason']}{when}".strip(), "Weitere Standorte erfragen.", cite)
    elif check["fits"] == "passt":
        report.add("ok", "Standort", "Standortbilder passen zur angegebenen Tätigkeit",
                   f"{detail} {check['reason']}".strip(), cite=cite)


def _de(day: str) -> str:
    try:
        return dt.date.fromisoformat(day).strftime("%d.%m.%Y")
    except ValueError:
        return day or "–"
