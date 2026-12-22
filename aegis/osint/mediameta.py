"""Metadaten aus Fotos, Videos und Audiodateien – ohne externe Programme wie exiftool oder ffprobe.

* Bilder: alles, was Pillow (inkl. HEIC/HEIF/AVIF über pillow-heif) öffnet, dazu RAW-Formate (DNG, CR2, NEF, ARW …)
  über exifread, XMP-Blöcke und SVG-Dateien.
* Videos: MP4/MOV/M4V/3GP werden mit einem eigenen ISO-BMFF-Leser ausgewertet (Aufnahmeort aus ©xyz bzw. den
  Apple-/Android-Schlüsseln, Gerät, Software, Datum). Alle anderen Container (MKV, WebM, AVI, WMV, FLV, MPEG …)
  liest hachoir.
* Audio (MP3, M4A, WAV, FLAC, OGG …) über hachoir bzw. den ISO-BMFF-Leser.

Große Dateien werden als Datenstrom gelesen: Es werden nur die Metadaten-Blöcke geladen, nie das ganze Video.
"""
from __future__ import annotations

import datetime as dt
import io
import logging
import re
import struct
from typing import BinaryIO

IMAGE_EXT = {".jpg", ".jpeg", ".jpe", ".jfif", ".png", ".tif", ".tiff", ".webp", ".heic", ".heif", ".hif", ".avif",
             ".gif", ".bmp", ".dib", ".ico", ".psd", ".jp2", ".j2k", ".tga", ".pcx", ".ppm", ".pgm", ".pbm"}
RAW_EXT = {".dng", ".cr2", ".cr3", ".crw", ".nef", ".nrw", ".arw", ".srf", ".sr2", ".orf", ".rw2", ".raf", ".pef",
           ".srw", ".x3f", ".3fr", ".erf", ".kdc", ".mrw", ".rwl", ".iiq"}
VECTOR_EXT = {".svg"}
ISOBMFF_EXT = {".mp4", ".m4v", ".mov", ".qt", ".3gp", ".3g2", ".m4a", ".m4b", ".mj2"}
VIDEO_EXT = {".mp4", ".m4v", ".mov", ".qt", ".3gp", ".3g2", ".mkv", ".webm", ".avi", ".wmv", ".asf", ".flv", ".mpg",
             ".mpeg", ".m2v", ".mpe", ".vob", ".ts", ".mts", ".m2ts", ".ogv", ".mj2", ".divx", ".dv"}
AUDIO_EXT = {".mp3", ".m4a", ".m4b", ".aac", ".wav", ".flac", ".ogg", ".oga", ".opus", ".wma", ".aif", ".aiff",
             ".amr", ".mka", ".au", ".mid", ".midi"}
ALL_IMAGES = IMAGE_EXT | RAW_EXT | VECTOR_EXT
STREAM_EXT = VIDEO_EXT | AUDIO_EXT  # diese Dateien werden nicht komplett in den Speicher geladen

_MAC_EPOCH = dt.datetime(1904, 1, 1, tzinfo=dt.timezone.utc)
_ISO6709 = re.compile(r"([+-]\d{1,2}(?:\.\d+)?)([+-]\d{1,3}(?:\.\d+)?)(?:[+-]\d+(?:\.\d+)?)?(?:CRS[\w:]+)?/")
_USER_PATH = re.compile(r"(?i)(?:[a-z]:\\users\\|/users/|/home/)([^\\/\s\"<>]+)")


class MediaMetaError(ValueError):
    pass


def kind(ext: str) -> str | None:
    if ext in RAW_EXT or ext in IMAGE_EXT or ext in VECTOR_EXT:
        return "image"
    if ext in VIDEO_EXT:
        return "video"
    if ext in AUDIO_EXT:
        return "audio"
    return None


def _clip(value, size: int = 120) -> str:
    if isinstance(value, bytes):
        value = value.decode("utf-8", "ignore")
    return str(value).replace("\x00", "").strip()[:size]


def _read_head(stream: BinaryIO, size: int) -> bytes:
    stream.seek(0)
    return stream.read(size)


def _read_tail(stream: BinaryIO, size: int) -> bytes:
    stream.seek(0, 2)
    end = stream.tell()
    stream.seek(max(0, end - size))
    return stream.read(size)


def _size(stream: BinaryIO) -> int:
    stream.seek(0, 2)
    return stream.tell()


def human_size(size: int) -> str:
    for unit, factor in (("GB", 1 << 30), ("MB", 1 << 20), ("KB", 1 << 10)):
        if size >= factor:
            return f"{size / factor:.1f} {unit}".replace(".", ",")
    return f"{size} Byte"


def _duration(seconds: float) -> str:
    seconds = int(round(seconds))
    hours, rest = divmod(seconds, 3600)
    minutes, secs = divmod(rest, 60)
    return f"{hours}:{minutes:02d}:{secs:02d}" if hours else f"{minutes}:{secs:02d} Min."


_DATE = re.compile(r"^(\d{4})[:-](\d{2})[:-](\d{2})(?:[ T](\d{2}):(\d{2})(?::\d{2}(?:\.\d+)?)?)?\s*(Z|[+-]\d{2}:?\d{2})?")
_DATE_FIELDS = {"Aufgenommen am", "Geändert am", "Erstellt am"}


def nice_date(value: str) -> str:
    """„2026:11:04 07:42:13“ bzw. „2026-11-04T07:45:00Z“ → „04.11.2026 07:42“."""
    match = _DATE.match(value or "")
    if not match:
        return value
    year, month, day, hour, minute, zone = match.groups()
    text = f"{day}.{month}.{year}" + (f" {hour}:{minute}" if hour else "")
    return text + (" UTC" if zone == "Z" else f" (UTC{zone})" if zone else "")


def _tidy(fields: dict) -> dict:
    return {k: nice_date(v) if k in _DATE_FIELDS and isinstance(v, str) else v for k, v in fields.items()}


def iso6709(text: str) -> dict | None:
    match = _ISO6709.search(text or "")
    if not match:
        return None
    lat, lon = float(match.group(1)), float(match.group(2))
    if not (-90 <= lat <= 90 and -180 <= lon <= 180) or (lat == 0 and lon == 0):
        return None
    return {"lat": round(lat, 6), "lon": round(lon, 6)}


# --- XMP (Adobe, Apple Fotos, Lightroom, Kameras) -------------------------------------------------------------
_XMP_FIELDS = (("CreatorTool", "Software"), ("creator", "Urheber"), ("rights", "Copyright"), ("City", "Ort"),
               ("State", "Region"), ("Country", "Land"), ("Location", "Ortsbezeichnung"), ("Make", "Kamera-Hersteller"),
               ("Model", "Kamera-Modell"), ("SerialNumber", "Seriennummer"), ("Lens", "Objektiv"),
               ("DateCreated", "Aufgenommen am"), ("CreateDate", "Erstellt am"), ("title", "Titel"),
               ("description", "Beschreibung"), ("Credit", "Quelle"), ("OriginalDocumentID", "Original-Dokument-ID"))


def _xmp_value(xmp: str, tag: str) -> str | None:
    attr = re.search(rf'[\w]+:{tag}="([^"]+)"', xmp)
    if attr:
        return attr.group(1)
    elem = re.search(rf"<[\w]+:{tag}\b[^>]*>(.*?)</[\w]+:{tag}>", xmp, re.S)
    if not elem:
        return None
    text = re.sub(r"<[^>]+>", " ", elem.group(1))
    text = re.sub(r"\s+", " ", text).strip()
    return text or None


def _xmp_coord(value: str) -> float | None:
    match = re.match(r"\s*(\d+),(\d+(?:\.\d+)?)(?:,(\d+(?:\.\d+)?))?([NSEW])", value or "")
    if not match:
        try:
            return float(value)
        except (TypeError, ValueError):
            return None
    deg, minutes, seconds, ref = match.groups()
    result = float(deg) + float(minutes) / 60 + float(seconds or 0) / 3600
    return -result if ref in "SW" else result


def xmp(raw: bytes) -> dict:
    """Sucht einen XMP-Block in den Rohdaten und liest die verräterischen Felder."""
    start = raw.find(b"<x:xmpmeta")
    if start < 0:
        start = raw.find(b"<rdf:RDF")
    if start < 0:
        return {}
    end = raw.find(b"</x:xmpmeta>", start)
    end = raw.find(b"</rdf:RDF>", start) if end < 0 else end
    text = raw[start:end + 20 if end > 0 else start + 200_000].decode("utf-8", "ignore")
    fields = {}
    for tag, label in _XMP_FIELDS:
        value = _xmp_value(text, tag)
        if value:
            fields[label] = _clip(value)
    history = sorted(set(re.findall(r'stEvt:softwareAgent="([^"]+)"', text)))
    if history:
        fields["Bearbeitet mit"] = ", ".join(history[:4])[:160]
    gps = None
    lat, lon = _xmp_value(text, "GPSLatitude"), _xmp_value(text, "GPSLongitude")
    if lat and lon:
        lat_f, lon_f = _xmp_coord(lat), _xmp_coord(lon)
        if lat_f is not None and lon_f is not None and (lat_f, lon_f) != (0, 0):
            gps = {"lat": round(lat_f, 6), "lon": round(lon_f, 6)}
    return {"fields": fields, "gps": gps}


# --- Bilder ----------------------------------------------------------------------------------------------------
_EXIF_FIELDS = (("Make", "Kamera-Hersteller"), ("Model", "Kamera-Modell"), ("Software", "Software"),
                ("DateTimeOriginal", "Aufgenommen am"), ("DateTime", "Geändert am"), ("Artist", "Urheber"),
                ("Copyright", "Copyright"), ("BodySerialNumber", "Seriennummer"), ("LensModel", "Objektiv"),
                ("LensSerialNumber", "Objektiv-Seriennummer"), ("ImageDescription", "Beschreibung"),
                ("XPAuthor", "Autor"), ("XPComment", "Kommentar"), ("UserComment", "Kommentar"),
                ("CameraOwnerName", "Kamera-Besitzer"), ("HostComputer", "Gerät"), ("ImageUniqueID", "Bild-ID"))
_EXIFREAD_NAMES = {"Image Make": "Make", "Image Model": "Model", "Image Software": "Software",
                   "EXIF DateTimeOriginal": "DateTimeOriginal", "Image DateTime": "DateTime", "Image Artist": "Artist",
                   "Image Copyright": "Copyright", "EXIF BodySerialNumber": "BodySerialNumber",
                   "MakerNote SerialNumber": "BodySerialNumber", "EXIF LensModel": "LensModel",
                   "EXIF LensSerialNumber": "LensSerialNumber", "Image ImageDescription": "ImageDescription",
                   "EXIF CameraOwnerName": "CameraOwnerName", "Image HostComputer": "HostComputer",
                   "EXIF ImageUniqueID": "ImageUniqueID", "EXIF UserComment": "UserComment"}


def _dms(values) -> float | None:
    try:
        parts = [float(v.num) / float(v.den) if hasattr(v, "num") else float(v) for v in values]
        d, m, s = (parts + [0, 0, 0])[:3]
        return d + m / 60 + s / 3600
    except (TypeError, ValueError, ZeroDivisionError):
        return None


def _gps_from(lat, lat_ref, lon, lon_ref) -> dict | None:
    lat_f, lon_f = _dms(lat), _dms(lon)
    if lat_f is None or lon_f is None or (lat_f == 0 and lon_f == 0):
        return None
    lat_f = -lat_f if str(lat_ref).strip("\x00 ").upper().startswith("S") else lat_f
    lon_f = -lon_f if str(lon_ref).strip("\x00 ").upper().startswith("W") else lon_f
    return {"lat": round(lat_f, 6), "lon": round(lon_f, 6)}


def _exif_text(tag: str, value) -> str:
    if isinstance(value, bytes):
        if tag.startswith("XP"):
            return value.decode("utf-16-le", "ignore").strip("\x00")
        if tag == "UserComment":
            value = value[8:] if value[:8] in (b"ASCII\x00\x00\x00", b"UNICODE\x00", b"\x00" * 8) else value
        return value.decode("utf-8", "ignore")
    if isinstance(value, (list, tuple)) and value and all(isinstance(v, int) for v in value):
        return bytes(value).decode("utf-16-le" if tag.startswith("XP") else "utf-8", "ignore")
    return str(value)


def _pillow(stream: BinaryIO) -> dict:
    from PIL import ExifTags, Image

    from ..media import register_heif

    register_heif()
    stream.seek(0)
    image = Image.open(stream)
    out = {"format": image.format or "", "width": image.width, "height": image.height, "tags": {}, "gps": None,
           "info": {}, "frames": getattr(image, "n_frames", 1)}
    exif = image.getexif()
    tags = {ExifTags.TAGS.get(k, str(k)): v for k, v in exif.items()}
    for ifd in (0x8769, 0xA005):
        try:
            tags.update({ExifTags.TAGS.get(k, str(k)): v for k, v in exif.get_ifd(ifd).items()})
        except (KeyError, AttributeError, TypeError):
            pass
    out["tags"] = tags
    try:
        gps = exif.get_ifd(0x8825)
    except (KeyError, AttributeError, TypeError):
        gps = {}
    if gps and 2 in gps and 4 in gps:
        out["gps"] = _gps_from(gps[2], gps.get(1, "N"), gps[4], gps.get(3, "E"))
    out["info"] = {k: v for k, v in (image.info or {}).items() if isinstance(v, str)}
    return out


_EXIFREAD_EXT = {".jpg", ".jpeg", ".jpe", ".jfif", ".tif", ".tiff", ".png", ".webp", ".heic", ".heif", ".hif",
                 ".avif"} | RAW_EXT


def _exifread(stream: BinaryIO, ext: str) -> dict:
    if ext not in _EXIFREAD_EXT:
        return {}
    try:
        import exifread
    except ImportError:
        return {}
    logging.getLogger("exifread").setLevel(logging.CRITICAL)
    stream.seek(0)
    try:
        raw = exifread.process_file(stream, details=False, extract_thumbnail=False)
    except Exception:  # noqa: BLE001 – exifread wirft bei exotischen Dateien gern
        return {}
    tags = {}
    for name, key in _EXIFREAD_NAMES.items():
        if name in raw and key not in tags:
            tags[key] = raw[name].printable
    gps = None
    if "GPS GPSLatitude" in raw and "GPS GPSLongitude" in raw:
        gps = _gps_from(raw["GPS GPSLatitude"].values, raw.get("GPS GPSLatitudeRef", "N"),
                        raw["GPS GPSLongitude"].values, raw.get("GPS GPSLongitudeRef", "E"))
    width = raw.get("EXIF ExifImageWidth") or raw.get("Image ImageWidth")
    height = raw.get("EXIF ExifImageLength") or raw.get("Image ImageLength")
    return {"tags": tags, "gps": gps, "count": len(raw),
            "size": (str(width), str(height)) if width and height else None}


def image(name: str, stream: BinaryIO, ext: str) -> dict:
    if ext in VECTOR_EXT:
        return svg(stream)
    pil, error = None, None
    try:
        pil = _pillow(stream)
    except Exception as exc:  # noqa: BLE001
        error = exc
    extra = _exifread(stream, ext)
    if pil is None and not extra.get("count"):
        raise MediaMetaError("Das Bild lässt sich nicht lesen.") from error
    tags = dict(extra.get("tags", {}))
    if pil:
        tags.update({k: v for k, v in pil["tags"].items() if v not in (None, "", b"")})
    fields = {"Format": (pil or {}).get("format") or ext[1:].upper()}
    if pil:
        fields["Größe"] = f"{pil['width']} × {pil['height']} px"
        if pil.get("frames", 1) > 1:
            fields["Einzelbilder"] = str(pil["frames"])
    elif extra.get("size"):
        fields["Größe"] = f"{extra['size'][0]} × {extra['size'][1]} px"
    if ext in RAW_EXT:
        fields["Format"] = f"RAW ({ext[1:].upper()})"
    for tag, label in _EXIF_FIELDS:
        value = tags.get(tag)
        if value not in (None, "", b"") and label not in fields:
            text = _clip(_exif_text(tag, value))
            if text and text.strip("\x00 "):
                fields[label] = text
    gps = (pil or {}).get("gps") or extra.get("gps")
    head = _read_head(stream, 4_000_000)
    found = xmp(head)
    for label, value in found.get("fields", {}).items():
        fields.setdefault(label, value)
    gps = gps or found.get("gps")
    for key, value in ((pil or {}).get("info") or {}).items():
        if key.lower() in ("author", "comment", "description", "software", "title", "copyright", "source",
                           "creation time", "disclaimer", "warning"):
            fields[f"Textblock: {key}"] = _clip(value)
    if ext in (".heic", ".heif", ".hif") and fields["Format"] == "HEIF":
        fields["Format"] = "HEIC (iPhone/Mac)"
    return {"type": "Bild", "media": "image", "fields": _tidy(fields), "gps": gps,
            "exif_tags": max(len(tags), extra.get("count", 0)), "xmp": bool(found)}


def svg(stream: BinaryIO) -> dict:
    raw = _read_head(stream, 5_000_000)
    text = raw.decode("utf-8", "ignore")
    if "<svg" not in text:
        raise MediaMetaError("Die SVG-Datei lässt sich nicht lesen.")
    fields = {"Format": "SVG (Vektorgrafik)"}
    for pattern, label in ((r"<title[^>]*>(.*?)</title>", "Titel"), (r"<desc[^>]*>(.*?)</desc>", "Beschreibung"),
                           (r'sodipodi:docname="([^"]+)"', "Dateiname beim Erstellen"),
                           (r'inkscape:export-filename="([^"]+)"', "Exportpfad"),
                           (r'inkscape:version="([^"]+)"', "Software"), (r"<!-- Generator: ([^>]+?)-->", "Software")):
        match = re.search(pattern, text, re.S)
        if match and match.group(1).strip():
            fields.setdefault(label, _clip(re.sub(r"\s+", " ", match.group(1))))
    found = xmp(raw)
    for label, value in found.get("fields", {}).items():
        fields.setdefault(label, value)
    paths = sorted({m.group(0)[:160] for m in _USER_PATH.finditer(text)})
    links = sorted(set(re.findall(r'(?:xlink:)?href="(https?://[^"]+)"', text)))[:20]
    scripts = bool(re.search(r"<script\b|\bon(?:load|click|mouseover)\s*=", text, re.I))
    return {"type": "Vektorgrafik", "media": "image", "fields": fields, "gps": found.get("gps"),
            "paths": paths[:20], "links": links, "javascript": scripts}


# --- ISO-BMFF (MP4, MOV, M4V, 3GP, M4A) -------------------------------------------------------------------------
_CONTAINERS = {b"moov", b"trak", b"mdia", b"udta", b"meta", b"ilst", b"minf", b"stbl"}
_DESCEND = {b"moov", b"trak", b"mdia", b"udta", b"meta", b"ilst"}  # minf/stbl (Sample-Tabellen) werden übersprungen
_BRANDS = {"qt  ": "QuickTime (MOV)", "isom": "MP4", "iso2": "MP4", "mp41": "MP4", "mp42": "MP4", "avc1": "MP4",
           "M4V ": "MPEG-4-Video (M4V)", "M4A ": "MPEG-4-Audio (M4A)", "M4B ": "Hörbuch (M4B)", "3gp4": "3GP",
           "3gp5": "3GP", "3gp6": "3GP", "3g2a": "3G2", "mj2 ": "Motion JPEG 2000", "dash": "MP4 (DASH)",
           "XAVC": "Sony XAVC (MP4)", "MSNV": "Sony (MP4)", "heic": "HEIC", "crx ": "Canon CR3"}
_UDTA = {b"\xa9xyz": "location", b"\xa9mak": "make", b"\xa9mod": "model", b"\xa9swr": "software",
         b"\xa9day": "date", b"\xa9nam": "title", b"\xa9ART": "artist", b"\xa9aut": "artist", b"\xa9too": "encoder",
         b"\xa9cmt": "comment", b"\xa9des": "description", b"\xa9alb": "album", b"\xa9wrt": "composer",
         b"\xa9inf": "info", b"\xa9fmt": "format", b"\xa9req": "requirements", b"cprt": "copyright"}
_KEYS = {"com.apple.quicktime.location.iso6709": "location", "com.apple.quicktime.make": "make",
         "com.apple.quicktime.model": "model", "com.apple.quicktime.software": "software",
         "com.apple.quicktime.creationdate": "date", "com.apple.quicktime.author": "artist",
         "com.apple.quicktime.title": "title", "com.apple.quicktime.description": "description",
         "com.apple.quicktime.comment": "comment", "com.apple.quicktime.location.name": "place",
         "com.apple.quicktime.content.identifier": "content_id", "com.apple.quicktime.camera.lens_model": "lens",
         "com.apple.quicktime.camera.identifier": "camera", "com.android.version": "android",
         "com.android.manufacturer": "make", "com.android.model": "model", "com.android.capture.fps": "fps",
         "location": "location", "make": "make", "model": "model", "software": "software", "date": "date",
         "creation_time": "date", "title": "title", "artist": "artist", "encoder": "encoder"}
_MAX_LEAF = 1 << 20


def _boxes(stream: BinaryIO, start: int, end: int):
    pos = start
    while pos + 8 <= end:
        stream.seek(pos)
        header = stream.read(8)
        if len(header) < 8:
            return
        size, box = struct.unpack(">I4s", header)
        offset = 8
        if size == 1:
            large = stream.read(8)
            if len(large) < 8:
                return
            size = struct.unpack(">Q", large)[0]
            offset = 16
        elif size == 0:
            size = end - pos
        if size < offset or pos + size > end + 8:  # kaputte Box: abbrechen statt raten
            return
        yield box, pos + offset, min(pos + size, end)
        pos += size


def _str(data: bytes) -> str:
    for encoding in ("utf-8", "utf-16"):
        try:
            return data.decode(encoding).replace("\x00", "").strip()
        except UnicodeDecodeError:
            continue
    return data.decode("latin-1", "ignore").strip()


def _ilst_value(stream: BinaryIO, start: int, end: int) -> str | None:
    for box, body, stop in _boxes(stream, start, end):
        if box == b"data" and stop - body <= _MAX_LEAF:
            stream.seek(body)
            payload = stream.read(stop - body)
            kind_flag = int.from_bytes(payload[1:4], "big") if len(payload) >= 8 else 0
            value = payload[8:]
            if kind_flag in (1, 2, 4, 5):  # UTF-8 / UTF-16
                return _str(value)
            if kind_flag in (21, 22, 23) and value:  # Ganzzahl / Fließkomma
                if kind_flag == 23 and len(value) == 4:
                    return f"{struct.unpack('>f', value)[0]:g}"
                return str(int.from_bytes(value, "big", signed=kind_flag == 21))
            return None
    return None


def _walk(stream: BinaryIO, start: int, end: int, out: dict, depth: int = 0) -> None:
    if depth > 8:
        return
    keys: list[str] = out.setdefault("_keys", [])
    for box, body, stop in _boxes(stream, start, end):
        if box == b"mvhd":
            stream.seek(body)
            data = stream.read(min(stop - body, 120))
            if len(data) >= 20:
                if data[0] == 1 and len(data) >= 32:
                    created, modified, scale, duration = struct.unpack(">QQIQ", data[4:32])
                else:
                    created, modified, scale, duration = struct.unpack(">IIII", data[4:20])
                out["created"], out["modified"] = created, modified
                if scale:
                    out["duration"] = duration / scale
        elif box == b"tkhd":
            stream.seek(body)
            data = stream.read(min(stop - body, 120))
            if len(data) >= 84:
                width, height = struct.unpack(">II", data[-8:])
                if width and height:
                    out.setdefault("tracks", []).append((width >> 16, height >> 16))
        elif box == b"hdlr":
            stream.seek(body)
            data = stream.read(min(stop - body, 64))
            if len(data) >= 12:
                out.setdefault("handlers", set()).add(data[8:12].decode("latin-1"))
        elif box == b"loci" and stop - body <= 4096:  # 3GPP-Ortsangabe (u. a. Android, ffmpeg)
            stream.seek(body)
            data = stream.read(stop - body)
            end_name = data.find(b"\x00", 6)
            if end_name > 0 and len(data) >= end_name + 13:
                lon, lat = struct.unpack(">ii", data[end_name + 2:end_name + 10])
                if lat or lon:
                    out.setdefault("tags", {}).setdefault("location", f"{lat / 65536:+.4f}{lon / 65536:+.4f}/")
                place = _str(data[6:end_name])
                if place:
                    out.setdefault("tags", {}).setdefault("place", place)
        elif box == b"keys":
            stream.seek(body)
            data = stream.read(min(stop - body, _MAX_LEAF))
            count = struct.unpack(">I", data[4:8])[0] if len(data) >= 8 else 0
            pos = 8
            keys.clear()
            for _ in range(min(count, 500)):
                if pos + 8 > len(data):
                    break
                size = struct.unpack(">I", data[pos:pos + 4])[0]
                keys.append(data[pos + 8:pos + size].decode("utf-8", "ignore").lower())
                pos += max(size, 8)
        elif box in _UDTA and stop - body <= _MAX_LEAF and depth and out.get("_parent") != b"ilst":
            stream.seek(body)
            data = stream.read(stop - body)
            if data[4:8] == b"data":  # in udta mancher Kameras liegt ein data-Atom statt eines Kurz-Strings
                value = _ilst_value(stream, body, stop)
            elif len(data) >= 4 and int.from_bytes(data[:2], "big") <= len(data) - 4:
                value = _str(data[4:4 + int.from_bytes(data[:2], "big")])
            else:
                value = _str(data)
            if value:
                out.setdefault("tags", {}).setdefault(_UDTA[box], value)
        elif box in _DESCEND:
            inner = body
            if box == b"meta":  # MP4: FullBox (4 Byte Version/Flags), QuickTime: normale Box
                stream.seek(body)
                peek = stream.read(12)
                if peek[:4] == b"\x00\x00\x00\x00" and peek[8:12] in (b"hdlr", b"keys", b"ilst"):
                    inner = body + 4
            parent = out.get("_parent")
            out["_parent"] = box
            if box == b"ilst":
                _ilst(stream, inner, stop, out)
            else:
                _walk(stream, inner, stop, out, depth + 1)
            out["_parent"] = parent


def _ilst(stream: BinaryIO, start: int, end: int, out: dict) -> None:
    keys = out.get("_keys", [])
    for box, body, stop in _boxes(stream, start, end):
        index = int.from_bytes(box, "big")
        name = None
        if keys and 1 <= index <= len(keys):
            name = _KEYS.get(keys[index - 1]) or keys[index - 1]
        elif box in _UDTA:
            name = _UDTA[box]
        if not name:
            continue
        value = _ilst_value(stream, body, stop)
        if value:
            out.setdefault("tags", {}).setdefault(name, value)


def _mac_time(seconds: int | None) -> str | None:
    if not seconds:
        return None
    try:
        return (_MAC_EPOCH + dt.timedelta(seconds=seconds)).strftime("%d.%m.%Y %H:%M UTC")
    except OverflowError:
        return None


def isobmff(stream: BinaryIO, ext: str) -> dict:
    total = _size(stream)
    brand, out = "", {}
    found_moov = False
    for box, body, stop in _boxes(stream, 0, total):
        if box == b"ftyp":
            stream.seek(body)
            brand = stream.read(4).decode("latin-1")
        elif box == b"moov":
            found_moov = True
            _walk(stream, body, stop, out)
        elif box == b"meta":  # HEIF/CR3 und manche Kameras: Metadaten auf oberster Ebene
            _walk(stream, body + 4, stop, out, 1)
    if not brand and not found_moov:
        raise MediaMetaError("Die Datei ist kein gültiges MP4/MOV-Video.")
    tags = out.get("tags", {})
    handlers = out.get("handlers", set())
    is_video = bool(out.get("tracks")) or "vide" in handlers
    label = _BRANDS.get(brand, f"MPEG-4 ({brand.strip()})" if brand.strip() else "MPEG-4")
    fields = {"Format": label, "Dateigröße": human_size(total)}
    if out.get("duration"):
        fields["Dauer"] = _duration(out["duration"])
    if out.get("tracks"):
        width, height = max(out["tracks"])
        fields["Auflösung"] = f"{width} × {height} px"
    created = _mac_time(out.get("created"))
    if created:
        fields["Erstellt am"] = created
    for key, field in (("date", "Aufgenommen am"), ("make", "Gerät: Hersteller"), ("model", "Gerät: Modell"),
                       ("software", "Software"), ("encoder", "Kodiert mit"), ("artist", "Urheber"),
                       ("title", "Titel"), ("description", "Beschreibung"), ("comment", "Kommentar"),
                       ("place", "Ortsbezeichnung"), ("lens", "Objektiv"), ("camera", "Kamera"),
                       ("android", "Android-Version"), ("fps", "Aufnahme-Bildrate"), ("copyright", "Copyright"),
                       ("album", "Album"), ("content_id", "Inhalts-ID (Apple)")):
        if tags.get(key):
            fields[field] = _clip(tags[key])
    gps = iso6709(tags.get("location", ""))
    if gps:
        fields["Ortsangabe"] = _clip(tags["location"], 60)
    if not found_moov:
        fields["Hinweis"] = "Kein Inhaltsverzeichnis (moov) gefunden – Datei unvollständig?"
    return {"type": "Video" if is_video else "Audio", "media": "video" if is_video else "audio",
            "fields": _tidy(fields), "gps": gps}


# --- hachoir (MKV, WebM, AVI, WMV, FLV, MPEG, MP3, WAV, FLAC, OGG …) -------------------------------------------
_HACHOIR_FIELDS = (("title", "Titel"), ("author", "Urheber"), ("artist", "Urheber"), ("producer", "Erstellt mit"),
                   ("creation_date", "Erstellt am"), ("last_modification", "Geändert am"), ("copyright", "Copyright"),
                   ("album", "Album"), ("comment", "Kommentar"), ("location", "Ortsbezeichnung"),
                   ("camera_manufacturer", "Gerät: Hersteller"), ("camera_model", "Gerät: Modell"),
                   ("organization", "Organisation"), ("url", "Adresse"), ("language", "Sprache"),
                   ("compression", "Kompression"), ("frame_rate", "Bildrate"), ("sample_rate", "Abtastrate"),
                   ("nb_channel", "Kanäle"), ("bit_rate", "Bitrate"))


def _hachoir_value(key: str, value) -> str:
    if isinstance(value, dt.timedelta):
        return _duration(value.total_seconds())
    if isinstance(value, dt.datetime):
        return value.strftime("%d.%m.%Y %H:%M")
    if key == "bit_rate" and isinstance(value, (int, float)):
        return f"{value / 1000:.0f} kbit/s"
    if key == "sample_rate" and isinstance(value, (int, float)):
        return f"{value / 1000:g} kHz"
    if key == "frame_rate" and isinstance(value, (int, float)):
        return f"{value:g} fps"
    return _clip(value)


def hachoir(name: str, stream: BinaryIO, ext: str) -> dict:
    try:
        from hachoir.core import config as hachoir_config
        from hachoir.metadata import extractMetadata
        from hachoir.parser import guessParser
        from hachoir.stream import InputIOStream
    except ImportError as exc:
        raise MediaMetaError("Für dieses Format fehlt das Paket „hachoir“.") from exc
    hachoir_config.quiet = True
    total = _size(stream)
    stream.seek(0)
    try:
        parser = guessParser(InputIOStream(stream, source=f"file:{name}", tags=[("filename", name)]))
        meta = extractMetadata(parser) if parser else None
    except Exception as exc:  # noqa: BLE001 – hachoir meldet kaputte Dateien als beliebige Ausnahmen
        raise MediaMetaError("Die Datei lässt sich nicht lesen.") from exc
    if not meta:
        raise MediaMetaError("Das Format wurde nicht erkannt.")
    values: dict[str, list] = {}
    groups = [meta] + [group for _, group in getattr(meta, "_MultipleMetadata__groups", {}).items()] \
        if hasattr(meta, "_MultipleMetadata__groups") else [meta]
    for group in groups:
        for item in group:
            if item.values:
                values.setdefault(item.key, []).extend(v.value for v in item.values)
    mime = str((values.get("mime_type") or [""])[0])
    media = "video" if mime.startswith("video") or ext in VIDEO_EXT else "audio"
    fields = {"Format": mime or ext[1:].upper(), "Dateigröße": human_size(total)}
    if values.get("duration"):
        fields["Dauer"] = _hachoir_value("duration", values["duration"][0])
    if values.get("width") and values.get("height"):
        fields["Auflösung"] = f"{max(values['width'])} × {max(values['height'])} px"
    for key, label in _HACHOIR_FIELDS:
        if values.get(key) and label not in fields:
            text = _hachoir_value(key, values[key][0])
            if text and text not in ("Undetermined", "und") and not text.startswith(
                    ("Has audio/video index", "Play speed", "User volume")):
                fields[label] = text
    # Ortsangaben nach ISO 6709 (z. B. MKV-Tag LOCATION oder Android-Videos) stehen oft am Anfang oder Ende.
    raw = _read_head(stream, 2_000_000) + _read_tail(stream, 2_000_000)
    gps = iso6709(raw.decode("latin-1", "ignore"))
    found = xmp(raw)
    for label, value in found.get("fields", {}).items():
        fields.setdefault(label, value)
    gps = gps or found.get("gps")
    return {"type": "Video" if media == "video" else "Audio", "media": media, "fields": fields, "gps": gps}


def inspect(name: str, stream: BinaryIO, ext: str) -> dict:
    if ext in ALL_IMAGES:
        return image(name, stream, ext)
    if ext in ISOBMFF_EXT:
        try:
            return isobmff(stream, ext)
        except MediaMetaError:
            pass  # manche ».mp4« sind in Wahrheit andere Container – dann hachoir versuchen
    if ext in STREAM_EXT:
        return hachoir(name, stream, ext)
    raise MediaMetaError("Dieses Format wird nicht unterstützt.")


def as_stream(data: bytes | BinaryIO) -> BinaryIO:
    return io.BytesIO(data) if isinstance(data, (bytes, bytearray)) else data
