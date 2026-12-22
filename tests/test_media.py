"""Fotos, Videos und Audio: Metadaten-Check für alle Formate, HEIC vom Mac, Dateien in Recherche-Akten."""
from __future__ import annotations

import io
import json
import struct
from pathlib import Path

import pytest
from PIL import Image

from aegis.media import normalize_image, register_heif
from aegis.osint import metadata, mediameta

from .conftest import ask, login_as, make_user

MEDIA = Path(__file__).parent / "fixtures" / "media"
MANAGER = {"email": "manager@firma.de", "name": "Mia Manager", "password": "Manager-Passwort-1"}


def _exif() -> Image.Exif:
    exif = Image.Exif()
    exif[0x010F] = "Apple"
    exif[0x0110] = "iPhone 15 Pro"
    exif[0x0131] = "17.4"
    exif.get_ifd(0x8769)[0x9003] = "2025:05:01 10:00:00"
    exif.get_ifd(0x8769)[0xA431] = "F2LXK0QHN71"
    gps = exif.get_ifd(0x8825)
    gps[1], gps[2], gps[3], gps[4] = "N", (52.0, 31.0, 12.0), "E", (13.0, 24.0, 18.0)
    return exif


def photo(fmt: str = "HEIF", size=(64, 48), exif: bool = True) -> bytes:
    register_heif()
    buffer = io.BytesIO()
    image = Image.new("RGB", size, (200, 40, 40))
    image.save(buffer, fmt, **({"exif": _exif()} if exif else {}))
    return buffer.getvalue()


@pytest.mark.parametrize("fmt,ext", [("HEIF", ".heic"), ("AVIF", ".avif"), ("JPEG", ".jpg"), ("PNG", ".png"),
                                     ("WEBP", ".webp")])
def test_photo_formats_reveal_gps_device_and_serial(fmt, ext):
    meta = metadata.inspect(f"IMG_0001{ext}", photo(fmt))
    assert meta["media"] == "image" and meta["cleanable"]
    assert meta["gps"] == {"lat": 52.52, "lon": 13.405}
    assert meta["fields"]["Kamera-Modell"] == "iPhone 15 Pro"
    assert meta["fields"]["Seriennummer"] == "F2LXK0QHN71"


def test_more_image_formats_and_raw_and_svg():
    for fmt, ext in (("GIF", ".gif"), ("BMP", ".bmp"), ("TIFF", ".tif")):
        assert metadata.inspect(f"bild{ext}", photo(fmt, exif=False))["fields"]["Größe"] == "64 × 48 px"
    # DNG ist TIFF-basiert: exifread/Pillow lesen Kameradaten auch aus RAW-Dateien
    raw = metadata.inspect("RAW_0001.dng", photo("TIFF"))
    assert raw["fields"]["Format"] == "RAW (DNG)" and raw["fields"]["Kamera-Hersteller"] == "Apple"
    assert not raw["cleanable"]
    svg = (b'<svg xmlns="http://www.w3.org/2000/svg" xmlns:sodipodi="s" xmlns:inkscape="i" sodipodi:docname="logo.svg" '
           b'inkscape:export-filename="/Users/robin/Desktop/logo.png"><title>Logo</title><script>alert(1)</script></svg>')
    meta = metadata.inspect("logo.svg", svg)
    assert meta["javascript"] and meta["paths"] == ["/Users/robin"]
    # XMP (z. B. aus Lightroom) mit Ort und Software
    xmp = (b'<x:xmpmeta xmlns:x="adobe:ns:meta/"><rdf:RDF><rdf:Description xmp:CreatorTool="Lightroom 13" '
           b'photoshop:City="Hamburg" exif:GPSLatitude="53,33.06N" exif:GPSLongitude="9,59.52E"/></rdf:RDF></x:xmpmeta>')
    found = mediameta.xmp(xmp)
    assert found["fields"]["Ort"] == "Hamburg" and found["fields"]["Software"] == "Lightroom 13"
    assert found["gps"] == {"lat": 53.551, "lon": 9.992}


def test_videos_and_audio_in_all_containers():
    mov = metadata.inspect("IMG_0002.MOV", (MEDIA / "clip.mov").read_bytes())
    assert mov["media"] == "video" and mov["gps"] == {"lat": 52.52, "lon": 13.405}
    assert mov["fields"]["Gerät: Modell"] == "iPhone 15" and mov["fields"]["Auflösung"] == "64 × 48 px"
    assert mov["fields"]["Format"] == "QuickTime (MOV)" and not mov["cleanable"]
    mp4 = metadata.inspect("clip.mp4", (MEDIA / "clip.mp4").read_bytes())  # 3GPP-Ortsangabe (loci)
    assert mp4["gps"] == {"lat": 52.52, "lon": 13.405} and mp4["fields"]["Dauer"] == "0:01 Min."
    mkv = metadata.inspect("clip.mkv", (MEDIA / "clip.mkv").read_bytes())
    assert mkv["fields"]["Titel"] == "Testclip" and mkv["gps"] == {"lat": 52.52, "lon": 13.405}
    avi = metadata.inspect("clip.avi", (MEDIA / "clip.avi").read_bytes())
    assert avi["fields"]["Urheber"] == "Max Muster" and avi["media"] == "video"
    assert metadata.inspect("clip.webm", (MEDIA / "clip.webm").read_bytes())["fields"]["Format"] == "video/webm"
    mp3 = metadata.inspect("memo.mp3", (MEDIA / "memo.mp3").read_bytes())
    assert mp3["media"] == "audio" and mp3["fields"]["Urheber"] == "Max Muster"
    # Videos werden als Datenstrom gelesen – ein Dateiobjekt reicht
    with open(MEDIA / "clip.mov", "rb") as stream:
        assert metadata.inspect("clip.mov", stream)["gps"]


def _box(kind: bytes, payload: bytes) -> bytes:
    return struct.pack(">I", len(payload) + 8) + kind + payload


def test_isobmff_reader_handles_apple_keys_and_rejects_garbage():
    keys = [b"com.apple.quicktime.location.ISO6709", b"com.apple.quicktime.model"]
    keys_box = _box(b"keys", b"\0\0\0\0" + struct.pack(">I", len(keys)) +
                    b"".join(struct.pack(">I", len(k) + 8) + b"mdta" + k for k in keys))
    data = lambda text: _box(b"data", struct.pack(">II", 1, 0) + text)  # noqa: E731
    ilst = _box(b"ilst", _box(struct.pack(">I", 1), data(b"+48.1374+011.5755+519.000/"))
                + _box(struct.pack(">I", 2), data(b"iPhone 16 Pro")))
    meta = _box(b"meta", _box(b"hdlr", b"\0" * 8 + b"mdta" + b"\0" * 12) + keys_box + ilst)
    mvhd = _box(b"mvhd", b"\0\0\0\0" + struct.pack(">IIII", 3_800_000_000, 3_800_000_000, 600, 6000) + b"\0" * 80)
    video = _box(b"ftyp", b"qt  \0\0\0\0qt  ") + _box(b"moov", mvhd + meta)
    out = metadata.inspect("IMG_7.mov", video)
    assert out["gps"] == {"lat": 48.1374, "lon": 11.5755}
    assert out["fields"]["Gerät: Modell"] == "iPhone 16 Pro" and out["fields"]["Dauer"] == "0:10 Min."
    with pytest.raises(metadata.MetadataError):
        metadata.inspect("kaputt.mov", b"\x00\x00\x00\x08junk" * 3)


def test_findings_for_photo_and_video(admin):
    response = admin.post("/api/osint/file", files={"file": ("IMG_4711.HEIC", photo())})
    assert response.status_code == 200, response.text
    case = response.json()
    titles = [f["title"] for f in case["result"]["findings"]]
    assert "Das Bild enthält GPS-Koordinaten" in titles
    assert "Seriennummer der Kamera gespeichert" in titles and "Aufnahmegerät erkennbar" in titles
    assert case["result"]["sections"]["file"]["cleanable"] is True

    video = admin.post("/api/osint/file", files={"file": ("IMG_0002.MOV", (MEDIA / "clip.mov").read_bytes())})
    assert video.status_code == 200, video.text
    findings = video.json()["result"]["findings"]
    gps = next(f for f in findings if f["title"] == "Das Video enthält GPS-Koordinaten")
    assert gps["severity"] == "hoch" and "Fotos-App" in gps["advice"]
    assert video.json()["result"]["sections"]["file"]["cleanable"] is False
    assert admin.post("/api/osint/file/clean", files={"file": ("a.mov", b"x")}).status_code == 422


def test_heic_clean_copy_becomes_jpeg_without_location(admin):
    cleaned = admin.post("/api/osint/file/clean", files={"file": ("IMG_4711.HEIC", photo())})
    assert cleaned.status_code == 200, cleaned.text
    info = cleaned.json()
    assert info["name"] == "IMG_4711 (bereinigt).jpg" and info["mime"] == "image/jpeg"
    after = metadata.inspect("x.jpg", admin.get(info["url"]).content)
    assert after["gps"] is None and "Seriennummer" not in after["fields"]


def test_mac_uploads_heic_in_chat_and_knowledge(admin, core):
    name, jpeg = normalize_image("IMG_0001.HEIC", photo())
    assert name == "IMG_0001.jpg" and jpeg[:2] == b"\xff\xd8"
    upload = admin.post("/api/attachments", files={"file": ("IMG_0001.HEIC", photo(size=(320, 200)))})
    assert upload.status_code == 200, upload.text  # früher 415
    stored = admin.app.state.attachments[upload.json()["id"]]
    assert stored["meta"]["gps"] == {"lat": 52.52, "lon": 13.405}  # Metadaten aus dem Original, nicht der Kopie
    assert "Kamera-Modell: iPhone 15 Pro" in stored["text"]  # ohne lesbaren Text bekommt Ægis die Metadaten

    video = admin.post("/api/attachments", files={"file": ("IMG_0002.MOV", (MEDIA / "clip.mov").read_bytes())})
    assert video.status_code == 200, video.text
    assert "GPS-Position: 52.52, 13.405" in admin.app.state.attachments[video.json()["id"]]["text"]
    assert admin.post("/api/attachments", files={"file": ("x.exe", b"MZ")}).status_code == 415


def test_dossier_stores_photos_videos_and_documents(admin, core):
    item = admin.post("/api/osint/dossiers", json={"title": "Standort Hafen"}).json()
    files = [("files", ("IMG_4711.HEIC", photo(size=(800, 600)), "image/heic")),
             ("files", ("Rundgang.mov", (MEDIA / "clip.mov").read_bytes(), "video/quicktime")),
             ("files", ("Notiz.txt", "Torzufahrt Nord ist nachts unbeleuchtet.".encode(), "text/plain")),
             ("files", ("leer.bin", b"", "application/octet-stream"))]
    response = admin.post(f"/api/osint/dossiers/{item['id']}/files", files=files, data={"note": "Begehung 11.11."})
    assert response.status_code == 200, response.text
    body = response.json()
    assert len(body["items"]) == 3 and body["errors"][0]["name"] == "leer.bin"
    heic, video, text = body["items"]
    assert heic["kind"] == "datei" and heic["kind_label"] == "Bild" and heic["content"] == "Begehung 11.11."
    assert heic["data"]["meta"]["gps"] == {"lat": 52.52, "lon": 13.405} and heic["data"]["preview"]
    assert video["kind_label"] == "Video" and video["data"]["meta"]["fields"]["Gerät: Modell"] == "iPhone 15"
    assert text["data"]["text"].startswith("Torzufahrt Nord")

    # Vorschau als JPEG ohne EXIF, Original unverändert, Video mit Range-Anfragen (Safari)
    preview = admin.get(heic["preview_url"])
    assert preview.headers["content-type"] == "image/jpeg" and metadata.inspect("p.jpg", preview.content)["gps"] is None
    original = admin.get(heic["file_url"])
    assert original.content[4:12] == b"ftypheic" and "attachment" in original.headers["content-disposition"]
    assert original.headers["x-content-type-options"] == "nosniff"
    ranged = admin.get(video["file_url"], headers={"Range": "bytes=0-99"})
    assert ranged.status_code == 206 and len(ranged.content) == 100
    assert ranged.headers["content-range"].startswith("bytes 0-99/")
    assert "inline" in ranged.headers["content-disposition"]

    # Die KI kennt Dateien samt Metadaten und Text, ohne sie erneut zu verarbeiten
    markdown = __import__("aegis.osint.dossier", fromlist=["x"]).as_markdown(
        admin.get(f"/api/osint/dossiers/{item['id']}").json())
    assert "GPS-Position: 52.52, 13.405" in markdown and "Torzufahrt Nord ist nachts unbeleuchtet." in markdown

    # Fremde sehen weder Akte noch Dateien; JSON-Einträge können keine Dateien vortäuschen
    assert admin.post(f"/api/osint/dossiers/{item['id']}/items", json={"kind": "datei"}).status_code == 422
    make_user(admin, MANAGER, role="manager")
    manager = login_as(admin.app, MANAGER)
    assert manager.get(heic["file_url"]).status_code == 404

    # Löschen entfernt auch die Datei
    admin.delete(f"/api/osint/dossiers/{item['id']}/items/{heic['id']}")
    assert admin.get(heic["file_url"]).status_code == 404
    assert core.db.val("SELECT count(*) FROM osint_dossier_files WHERE dossier_id = ?", (item["id"],)) == 2
    admin.delete(f"/api/osint/dossiers/{item['id']}")
    assert core.db.val("SELECT count(*) FROM osint_dossier_files") == 0


def test_attachments_in_dossier_chat_are_filed_automatically(admin):
    item = admin.post("/api/osint/dossiers", json={"title": "Fuhrpark"}).json()
    conv = admin.post(f"/api/osint/dossiers/{item['id']}/chat").json()
    upload = admin.post("/api/attachments", files={"file": ("Kennzeichen.jpg", photo("JPEG"))}).json()
    message, _ = ask(admin, "Was zeigt das Foto?", conversation=conv["id"], attachment_ids=[upload["id"]])
    items = admin.get(f"/api/osint/dossiers/{item['id']}").json()["items"]
    assert [i["title"] for i in items] == ["Kennzeichen.jpg"]
    assert items[0]["data"]["meta"]["gps"] == {"lat": 52.52, "lon": 13.405}
    assert json.dumps(message, ensure_ascii=False)
