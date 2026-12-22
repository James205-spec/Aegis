"""Was verrät eine eigene Datei, bevor sie veröffentlicht wird? Metadaten lesen und entfernen.

Unterstützt PDF, Word/Excel/PowerPoint (OOXML), alle gängigen Bildformate inkl. HEIC/AVIF und RAW, SVG sowie Videos
und Audiodateien (MP4, MOV, MKV, WebM, AVI, WMV, MP3, M4A, WAV, FLAC …). Die Datei wird nur im Arbeitsspeicher bzw.
als Datenstrom verarbeitet; gespeichert werden ausschließlich die Befunde.
"""
from __future__ import annotations

import io
import re
import zipfile
import xml.etree.ElementTree as ET
from typing import BinaryIO

from . import mediameta
from .mediameta import ALL_IMAGES, AUDIO_EXT, STREAM_EXT, VIDEO_EXT
from .report import Report

OOXML = {".docx": "Word", ".xlsx": "Excel", ".pptx": "PowerPoint", ".docm": "Word", ".xlsm": "Excel"}
IMAGES = ALL_IMAGES
MEDIA = ALL_IMAGES | VIDEO_EXT | AUDIO_EXT
# Bereinigte Kopie: Pillow kann diese Formate ohne Metadaten neu schreiben (HEIC/AVIF werden dabei zu JPEG).
CLEANABLE_IMAGES = {".jpg", ".jpeg", ".jpe", ".jfif", ".png", ".tif", ".tiff", ".webp", ".gif", ".bmp", ".heic",
                    ".heif", ".hif", ".avif"}
SUPPORTED_TEXT = ("PDF, Word, Excel, PowerPoint, Bilder (auch HEIC, AVIF, RAW, SVG), Videos und Audiodateien")
_USER_PATH = re.compile(r"(?i)(?:[a-z]:\\users\\|/users/|/home/)([^\\/\s\"<>]+)")
_INTERNAL = re.compile(r"(?i)\b(?:file://|\\\\[\w.-]+\\|https?://[\w.-]*(?:intranet|intern|local|corp|lan)\b[\w./-]*)")
NS = {"cp": "http://schemas.openxmlformats.org/package/2006/metadata/core-properties",
      "dc": "http://purl.org/dc/elements/1.1/", "dcterms": "http://purl.org/dc/terms/",
      "ep": "http://schemas.openxmlformats.org/officeDocument/2006/extended-properties",
      "w": "http://schemas.openxmlformats.org/wordprocessingml/2006/main"}


class MetadataError(ValueError):
    pass


def _ext(name: str) -> str:
    return "." + name.rsplit(".", 1)[-1].lower() if "." in name else ""


ext_of = _ext


def supported(name: str) -> bool:
    ext = _ext(name)
    return ext == ".pdf" or ext in OOXML or ext in MEDIA


def streamable(name: str) -> bool:
    """Videos und Audio werden als Datenstrom gelesen und dürfen größer sein als andere Uploads."""
    return _ext(name) in STREAM_EXT


def cleanable(name: str) -> bool:
    ext = _ext(name)
    return ext == ".pdf" or ext in OOXML or ext in CLEANABLE_IMAGES


# --- PDF -------------------------------------------------------------------------
def _pdf(data: bytes) -> dict:
    from pypdf import PdfReader

    try:
        reader = PdfReader(io.BytesIO(data))
    except Exception as exc:  # noqa: BLE001 – kaputte PDFs sind kein Programmfehler
        raise MetadataError("Die PDF-Datei lässt sich nicht lesen.") from exc
    if reader.is_encrypted:
        try:
            reader.decrypt("")
        except Exception:  # noqa: BLE001
            return {"type": "PDF", "encrypted": True, "fields": {}}
    info = reader.metadata or {}
    fields = {}
    for key, label in (("/Title", "Titel"), ("/Author", "Autor"), ("/Subject", "Thema"), ("/Keywords", "Stichwörter"),
                       ("/Creator", "Erstellt mit"), ("/Producer", "PDF erzeugt mit"), ("/CreationDate", "Erstellt am"),
                       ("/ModDate", "Geändert am")):
        value = info.get(key)
        if value:
            fields[label] = _pdf_date(str(value)) if "Date" in key else str(value)[:200]
    links, javascript = set(), False
    root = reader.trailer.get("/Root", {})
    try:
        names_tree = root.get("/Names", {})
        javascript = "/JavaScript" in names_tree or "/OpenAction" in root and "/JS" in str(root.get("/OpenAction"))
    except Exception:  # noqa: BLE001
        pass
    for page in reader.pages[:200]:
        for annot in page.get("/Annots") or []:
            try:
                obj = annot.get_object()
                action = obj.get("/A") or {}
                if action.get("/S") == "/JavaScript":
                    javascript = True
                uri = action.get("/URI")
                if uri:
                    links.add(str(uri)[:300])
            except Exception:  # noqa: BLE001
                continue
    embedded = 0
    try:
        embedded = len(reader.attachments)
    except Exception:  # noqa: BLE001
        pass
    xmp = bool(root.get("/Metadata")) if hasattr(root, "get") else False
    return {"type": "PDF", "pages": len(reader.pages), "fields": fields, "links": sorted(links)[:50],
            "javascript": bool(javascript), "embedded_files": embedded, "xmp": xmp}


def _pdf_date(value: str) -> str:
    match = re.match(r"D?:?(\d{4})(\d{2})?(\d{2})?(\d{2})?(\d{2})?", value)
    if not match:
        return value
    y, m, d, hh, mm = match.groups()
    return f"{d or '01'}.{m or '01'}.{y}" + (f" {hh}:{mm or '00'}" if hh else "")


# --- Office ------------------------------------------------------------------------
def _xml(archive: zipfile.ZipFile, name: str) -> ET.Element | None:
    try:
        return ET.fromstring(archive.read(name))
    except (KeyError, ET.ParseError):
        return None


def _office(data: bytes, ext: str) -> dict:
    try:
        archive = zipfile.ZipFile(io.BytesIO(data))
    except zipfile.BadZipFile as exc:
        raise MetadataError("Die Office-Datei ist beschädigt.") from exc
    fields = {}
    core = _xml(archive, "docProps/core.xml")
    if core is not None:
        for path, label in (("dc:creator", "Autor"), ("cp:lastModifiedBy", "Zuletzt geändert von"),
                            ("dc:title", "Titel"), ("dc:subject", "Thema"), ("cp:keywords", "Stichwörter"),
                            ("dc:description", "Kommentar"), ("cp:revision", "Version"),
                            ("dcterms:created", "Erstellt am"), ("dcterms:modified", "Geändert am"),
                            ("cp:lastPrinted", "Zuletzt gedruckt")):
            node = core.find(path, NS)
            if node is not None and (node.text or "").strip():
                fields[label] = node.text.strip()[:200]
    app = _xml(archive, "docProps/app.xml")
    if app is not None:
        for tag, label in (("Application", "Programm"), ("AppVersion", "Programmversion"), ("Company", "Firma"),
                           ("Manager", "Vorgesetzte(r)"), ("Template", "Vorlage"), ("TotalTime", "Bearbeitungszeit (Min.)")):
            node = app.find(f"ep:{tag}", NS)
            if node is not None and (node.text or "").strip():
                fields[label] = node.text.strip()[:200]
    custom = _xml(archive, "docProps/custom.xml")
    custom_props = []
    if custom is not None:
        for prop in custom:
            name = prop.get("name")
            value = "".join(prop.itertext()).strip()
            if name:
                custom_props.append(f"{name}: {value[:80]}")
    comments, comment_authors, revisions, revision_authors, hidden_sheets, notes = 0, set(), 0, set(), [], 0
    paths = set()
    for item in archive.namelist():
        if item.endswith(".rels") or item.endswith(".xml"):
            try:
                text = archive.read(item)[:3_000_000].decode("utf-8", "ignore")
            except KeyError:
                continue
            paths.update(m.group(0)[:160] for m in _USER_PATH.finditer(text))
            paths.update(m.group(0)[:160] for m in _INTERNAL.finditer(text))
    if ext.startswith(".doc"):
        doc = _xml(archive, "word/comments.xml")
        if doc is not None:
            for comment in doc.findall("w:comment", NS):
                comments += 1
                comment_authors.add(comment.get(f"{{{NS['w']}}}author", ""))
        body = _xml(archive, "word/document.xml")
        if body is not None:
            for tag in ("ins", "del"):
                for change in body.iter(f"{{{NS['w']}}}{tag}"):
                    revisions += 1
                    revision_authors.add(change.get(f"{{{NS['w']}}}author", ""))
    elif ext.startswith(".xls"):
        book = _xml(archive, "xl/workbook.xml")
        if book is not None:
            for sheet in book.iter():
                if sheet.tag.endswith("}sheet") and sheet.get("state") in ("hidden", "veryHidden"):
                    hidden_sheets.append(sheet.get("name", ""))
        comments = sum(1 for n in archive.namelist() if re.match(r"xl/comments\d*\.xml", n))
    elif ext == ".pptx":
        notes = sum(1 for n in archive.namelist() if re.match(r"ppt/notesSlides/notesSlide\d+\.xml", n))
        comments = sum(1 for n in archive.namelist() if n.startswith("ppt/comments/"))
    return {"type": OOXML[ext], "fields": fields, "custom": custom_props[:20], "comments": comments,
            "comment_authors": sorted(a for a in comment_authors if a), "revisions": revisions,
            "revision_authors": sorted(a for a in revision_authors if a), "hidden_sheets": hidden_sheets,
            "speaker_notes": notes, "paths": sorted(paths)[:20]}


def inspect(name: str, data: bytes | BinaryIO) -> dict:
    """Liest die Metadaten. Videos/Audio dürfen als Dateiobjekt kommen und werden dann nur stückweise gelesen."""
    ext = _ext(name)
    if ext in MEDIA:
        try:
            meta = mediameta.inspect(name, mediameta.as_stream(data), ext)
        except mediameta.MediaMetaError as exc:
            raise MetadataError(str(exc)) from exc
        meta["cleanable"] = cleanable(name)
        return meta
    if not isinstance(data, (bytes, bytearray)):
        data.seek(0)
        data = data.read()
    if ext == ".pdf":
        return {**_pdf(data), "cleanable": True}
    if ext in OOXML:
        return {**_office(data, ext), "cleanable": True}
    raise MetadataError(f"Metadaten lassen sich für {SUPPORTED_TEXT} prüfen.")


def safe_inspect(name: str, data: bytes | BinaryIO) -> dict | None:
    """Für Chat-Anhänge: Metadaten festhalten, ohne dass ein Lesefehler den Upload verhindert."""
    if not supported(name):
        return None
    try:
        return inspect(name, data)
    except Exception:  # noqa: BLE001
        return None


def summary(name: str, meta: dict) -> str:
    """Kurzer Text für Ægis, wenn eine Datei (Video, Audio, RAW-Foto) keinen lesbaren Text enthält."""
    lines = [f"[{meta.get('type', 'Datei')} „{name}“ – kein Textinhalt, nur Metadaten]"]
    lines += [f"{key}: {value}" for key, value in (meta.get("fields") or {}).items()]
    if meta.get("gps"):
        lines.append(f"GPS-Position: {meta['gps']['lat']}, {meta['gps']['lon']}")
    return "\n".join(lines)


def evaluate(name: str, meta: dict, report: Report) -> None:
    """Übersetzt die Metadaten in Befunde: Was verrät die Datei über Personen, Orte und Systeme?"""
    fields = meta.get("fields", {})
    report.sections["file"] = {"name": name, **meta}
    report.node("file", name, "file", meta.get("type", ""))
    people = [fields[k] for k in ("Autor", "Zuletzt geändert von", "Urheber", "Vorgesetzte(r)", "Kamera-Besitzer")
              if fields.get(k)]
    people += meta.get("comment_authors", []) + meta.get("revision_authors", [])
    people = list(dict.fromkeys(p for p in people if p))
    for person in people[:6]:
        report.edge("file", report.node(f"person:{person.lower()}", person, "person"), "nennt")
    media = meta.get("media")
    what = {"video": "Das Video", "audio": "Die Audiodatei"}.get(media, "Das Bild")
    fix = ("Metadaten vor der Veröffentlichung entfernen (Schaltfläche „Bereinigte Kopie“)." if meta.get("cleanable")
           else "Vor der Veröffentlichung ohne Metadaten exportieren, z. B. in der Fotos-App „Ort entfernen“ "
                "oder beim Videoschnitt „Metadaten nicht übernehmen“.")
    if meta.get("gps"):
        gps = meta["gps"]
        report.add("hoch", "Ort", f"{what} enthält GPS-Koordinaten",
                   f"Aufnahmeort {gps['lat']}, {gps['lon']} – bei Aufnahmen aus Büro oder Wohnung lässt sich der Ort "
                   "genau bestimmen.", fix)
        report.node("place", f"{gps['lat']}, {gps['lon']}", "place", "Aufnahmeort")
        report.edge("file", "place", "aufgenommen bei")
    elif fields.get("Ort") or fields.get("Ortsbezeichnung"):
        place = ", ".join(v for v in (fields.get("Ortsbezeichnung"), fields.get("Ort"), fields.get("Land")) if v)
        report.add("mittel", "Ort", "Ortsangabe in den Metadaten", place, fix)
    if meta.get("javascript"):
        label = "Die SVG-Grafik" if meta.get("type") == "Vektorgrafik" else "Die PDF-Datei"
        report.add("hoch", "Inhalt", f"{label} enthält JavaScript",
                   "Aktive Inhalte sind in Geschäftsdokumenten und Grafiken unüblich und ein häufiger Angriffsweg.",
                   "Herkunft prüfen; nicht ungeprüft öffnen oder weitergeben.")
    serial = fields.get("Seriennummer") or fields.get("Objektiv-Seriennummer")
    if serial:
        report.add("mittel", "Gerät", "Seriennummer der Kamera gespeichert",
                   f"{serial} – damit lassen sich alle Fotos derselben Kamera einer Person zuordnen, auch über "
                   "verschiedene Plattformen hinweg.", fix)
    device = " ".join(dict.fromkeys(v for v in (fields.get("Kamera-Hersteller") or fields.get("Gerät: Hersteller"),
                                                 fields.get("Kamera-Modell") or fields.get("Gerät: Modell"),
                                                 fields.get("Gerät")) if v))
    if device:
        report.add("niedrig", "Gerät", "Aufnahmegerät erkennbar",
                   f"{device} – verrät, welches Telefon oder welche Kamera genutzt wird.")
    taken = fields.get("Aufgenommen am") or (fields.get("Erstellt am") if media in ("video", "audio") else None)
    if taken:
        report.add("info", "Zeit", "Aufnahmezeitpunkt gespeichert",
                   f"{taken} – zusammen mit anderen Aufnahmen lassen sich Tagesabläufe rekonstruieren.")
    if people:
        report.add("mittel", "Personen", f"{len(people)} Personennamen in den Metadaten",
                   ", ".join(people[:6]) + ". Namen in Dokumenteigenschaften verraten Zuständigkeiten und eignen sich "
                   "für gezielte Phishing-Mails.", "Dokumenteigenschaften vor dem Versand leeren.")
    if meta.get("revisions"):
        report.add("mittel", "Inhalt", f"{meta['revisions']} nachverfolgte Änderungen",
                   "Gelöschter oder geänderter Text ist für Empfänger weiterhin lesbar.",
                   "Alle Änderungen annehmen oder ablehnen, bevor das Dokument das Haus verlässt.")
    if meta.get("comments"):
        report.add("mittel", "Inhalt", f"{meta['comments']} Kommentare im Dokument",
                   "Interne Anmerkungen werden mit dem Dokument weitergegeben.", "Kommentare löschen.")
    if meta.get("hidden_sheets"):
        report.add("mittel", "Inhalt", "Ausgeblendete Tabellenblätter",
                   ", ".join(meta["hidden_sheets"][:5]) + " – für Empfänger mit zwei Klicks sichtbar.",
                   "Ausgeblendete Blätter löschen statt verstecken.")
    if meta.get("speaker_notes"):
        report.add("niedrig", "Inhalt", f"{meta['speaker_notes']} Folien mit Sprechernotizen",
                   "Notizen werden mit der Präsentation weitergegeben.", "Vor dem Versand prüfen oder als PDF teilen.")
    if meta.get("paths"):
        report.add("mittel", "Systeme", "Interne Pfade oder Adressen in der Datei",
                   ", ".join(meta["paths"][:4]) + " – verraten Benutzernamen, Server oder Laufwerke.",
                   "Vorlagen und Verknüpfungen prüfen, Datei neu speichern.")
    internal_links = [l for l in meta.get("links", []) if _INTERNAL.search(l)]
    if internal_links:
        report.add("mittel", "Systeme", "Links auf interne Systeme", ", ".join(internal_links[:4]))
    software = [fields[k] for k in ("Programm", "Programmversion", "Erstellt mit", "PDF erzeugt mit", "Software",
                                    "Bearbeitet mit", "Kodiert mit")
                if fields.get(k)]
    if software:
        report.add("info", "Systeme", "Eingesetzte Software erkennbar", ", ".join(dict.fromkeys(software)))
    if fields.get("Firma"):
        report.add("info", "Organisation", "Firmenname in den Eigenschaften", fields["Firma"])
    if meta.get("custom"):
        report.add("niedrig", "Inhalt", "Benutzerdefinierte Eigenschaften", "; ".join(meta["custom"][:4]),
                   "Oft enthalten sie Projektnamen, Klassifizierungen oder Kundennummern.")
    if meta.get("embedded_files"):
        report.add("niedrig", "Inhalt", f"{meta['embedded_files']} eingebettete Dateien",
                   "Anhänge im PDF werden leicht übersehen.")
    if not any(f["severity"] in ("hoch", "mittel", "niedrig") for f in report.findings):
        report.add("ok", "Datei", "Keine heiklen Metadaten gefunden",
                   "Weder Personennamen noch Orte, Gerätedaten, Kommentare oder interne Pfade.")


# --- Bereinigen ----------------------------------------------------------------------
def clean(name: str, data: bytes) -> bytes:
    """Kopie ohne Dokumenteigenschaften, EXIF/GPS und XMP. Inhalt (Text, Bilder, Seiten) bleibt gleich."""
    ext = _ext(name)
    if ext in CLEANABLE_IMAGES:
        return clean_image(name, data)[1]
    if ext == ".pdf":
        from pypdf import PdfReader, PdfWriter

        reader = PdfReader(io.BytesIO(data))
        writer = PdfWriter()
        for page in reader.pages:
            writer.add_page(page)
        writer.add_metadata({"/Producer": "", "/Creator": "", "/Author": "", "/Title": "", "/Subject": "",
                             "/Keywords": ""})
        if "/Metadata" in writer._root_object:  # XMP-Block entfernen
            del writer._root_object["/Metadata"]
        output = io.BytesIO()
        writer.write(output)
        return output.getvalue()
    if ext in OOXML:
        source = zipfile.ZipFile(io.BytesIO(data))
        output = io.BytesIO()
        with zipfile.ZipFile(output, "w", zipfile.ZIP_DEFLATED) as target:
            for item in source.infolist():
                content = source.read(item.filename)
                if item.filename == "docProps/core.xml":
                    content = _blank(content, ("creator", "lastModifiedBy", "title", "subject", "keywords",
                                               "description", "lastPrinted", "category"))
                elif item.filename == "docProps/app.xml":
                    content = _blank(content, ("Company", "Manager", "Template", "HyperlinkBase"))
                elif item.filename == "docProps/custom.xml":
                    content = (b'<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
                               b'<Properties xmlns="http://schemas.openxmlformats.org/officeDocument/2006/custom-properties"/>')
                target.writestr(item, content)
        return output.getvalue()
    raise MetadataError("Für diesen Dateityp gibt es keine Bereinigung.")


def clean_image(name: str, data: bytes) -> tuple[str, bytes]:
    """Bild ohne EXIF/GPS/XMP neu schreiben. HEIC/AVIF werden dabei zu JPEG, damit jede Plattform sie anzeigt."""
    from PIL import Image, ImageOps

    from ..media import open_image

    ext = _ext(name)
    if ext not in CLEANABLE_IMAGES:
        raise MetadataError("Für dieses Bildformat gibt es keine Bereinigung.")
    try:
        source = open_image(data)
    except ValueError as exc:
        raise MetadataError(str(exc)) from exc
    frames = getattr(source, "n_frames", 1)
    stem = name.rsplit(".", 1)[0]
    output = io.BytesIO()
    if ext == ".gif" and frames > 1:  # Animation erhalten, Kommentare/XMP verwerfen
        source.info = {k: v for k, v in source.info.items() if k in ("duration", "loop", "transparency")}
        source.save(output, "GIF", save_all=True)
        return f"{stem}.gif", output.getvalue()
    image = (ImageOps.exif_transpose(source) or source).copy()
    image.info = {}  # EXIF, XMP, ICC-Kommentare und PNG-Textblöcke verwerfen
    fmt = {".jpg": "JPEG", ".jpeg": "JPEG", ".jpe": "JPEG", ".jfif": "JPEG", ".tif": "TIFF", ".tiff": "TIFF",
           ".png": "PNG", ".webp": "WEBP", ".gif": "GIF", ".bmp": "BMP"}.get(ext, "JPEG")
    out_ext = {"JPEG": ext if ext in (".jpg", ".jpeg") else ".jpg"}.get(fmt, ext)
    if fmt == "JPEG" and image.mode not in ("RGB", "L"):
        if image.mode in ("RGBA", "LA") or "transparency" in source.info:
            fmt, out_ext = "PNG", ".png"
        else:
            image = image.convert("RGB")
    params = {"quality": 95, "exif": b""} if fmt in ("JPEG", "WEBP") else {}
    image.save(output, fmt, **params)
    return f"{stem}{out_ext}", output.getvalue()


def _blank(content: bytes, tags: tuple[str, ...]) -> bytes:
    text = content.decode("utf-8", "ignore")
    for tag in tags:
        text = re.sub(rf"(<(?:\w+:)?{tag}\b[^>]*>)(.*?)(</(?:\w+:)?{tag}>)", r"\1\3", text, flags=re.S)
    return text.encode("utf-8")
