"""Textextraktion aus hochgeladenen Dateien – seitenweise, damit Quellen exakt belegbar sind."""
from __future__ import annotations

import csv
import html
import io
import re
import shutil
import subprocess
import tempfile
from dataclasses import dataclass, field
from pathlib import Path

PDF_MIME = "application/pdf"
IMAGE_EXT = {".png", ".jpg", ".jpeg", ".webp", ".tif", ".tiff", ".bmp"}
TEXT_EXT = {".txt", ".md", ".markdown", ".log", ".json", ".xml", ".yaml", ".yml", ".rst"}
# HEIC/HEIF (iPhone, Mac), AVIF, GIF: werden vor dem Lesen in JPEG/PNG umgewandelt (siehe aegis.media)
from ..media import CONVERT_EXT  # noqa: E402

SUPPORTED_EXT = {".pdf", ".docx", ".xlsx", ".csv", ".html", ".htm"} | IMAGE_EXT | TEXT_EXT | CONVERT_EXT

MIME_BY_EXT = {
    ".pdf": PDF_MIME, ".docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    ".xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", ".csv": "text/csv",
    ".html": "text/html", ".htm": "text/html", ".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg",
    ".webp": "image/webp", ".tif": "image/tiff", ".tiff": "image/tiff", ".bmp": "image/bmp",
    ".heic": "image/heic", ".heif": "image/heif", ".avif": "image/avif", ".gif": "image/gif",
    ".md": "text/markdown", ".json": "application/json",
}


class ExtractionError(Exception):
    pass


@dataclass
class Extracted:
    pages: list[str] = field(default_factory=list)  # Text je Seite bzw. Abschnitt
    paged: bool = False       # True, wenn die Einträge echten Seiten entsprechen (PDF)
    needs_ocr: bool = False   # True, wenn (fast) kein Text gefunden wurde
    kind: str = "text"        # pdf | image | text


def extension(filename: str) -> str:
    return Path(filename).suffix.lower()


def mime_for(filename: str) -> str:
    known = MIME_BY_EXT.get(extension(filename))
    if known:
        return known
    import mimetypes

    guessed = mimetypes.guess_type("x" + extension(filename))[0] or ""
    return guessed if guessed.startswith(("image/", "video/", "audio/")) else "text/plain"


def _decode(data: bytes) -> str:
    for encoding in ("utf-8-sig", "utf-8", "cp1252", "latin-1"):
        try:
            return data.decode(encoding)
        except UnicodeDecodeError:
            continue
    return data.decode("utf-8", errors="replace")


def _clean(text: str) -> str:
    text = text.replace("\x00", "").replace("\r\n", "\n").replace("\r", "\n")
    text = re.sub(r"[ \t]+\n", "\n", text)
    text = re.sub(r"-\n(?=[a-zäöüß])", "", text)  # Silbentrennung am Zeilenende auflösen
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()


_BULLET = re.compile(r"^(\s*[-*•–]\s+|\s*\d+[.)]\s+)")


def _unwrap(text: str) -> str:
    """Fügt im PDF hart umbrochene Zeilen wieder zu Absätzen zusammen.

    Eine Zeile gilt als umbrochen, wenn sie fast die volle Satzbreite der Seite füllt.
    Kurze Zeilen (Überschriften, Absatzenden) und Aufzählungen bleiben eigene Zeilen.
    """
    lines = text.split("\n")
    width = max((len(line) for line in lines), default=0)
    if width < 40:
        return text
    out: list[str] = []
    previous_full = False
    for line in lines:
        stripped = line.strip()
        if previous_full and stripped and out and not _BULLET.match(line):
            out[-1] = f"{out[-1]} {stripped}"
        else:
            out.append(stripped)
        previous_full = bool(stripped) and len(line.rstrip()) >= 0.72 * width
    return "\n".join(out)


def html_to_text(markup: str) -> str:
    markup = re.sub(r"(?is)<(script|style|noscript|svg|head)[^>]*>.*?</\1>", " ", markup)
    markup = re.sub(r"(?i)<br\s*/?>|</(p|div|li|tr|h[1-6]|section|article)>", "\n", markup)
    markup = re.sub(r"<[^>]+>", " ", markup)
    text = html.unescape(markup)
    text = re.sub(r"[ \t\xa0]+", " ", text)
    return _clean(re.sub(r"\n\s*\n+", "\n\n", text))


def _pdf(data: bytes) -> Extracted:
    from pypdf import PdfReader
    from pypdf.errors import PdfReadError

    try:
        reader = PdfReader(io.BytesIO(data))
        if reader.is_encrypted:
            try:
                reader.decrypt("")
            except Exception as exc:  # noqa: BLE001
                raise ExtractionError("Das PDF ist passwortgeschützt.") from exc
        pages = []
        for page in reader.pages:
            try:
                pages.append(_unwrap(_clean(page.extract_text() or "")))
            except Exception:  # noqa: BLE001 – einzelne defekte Seiten überspringen
                pages.append("")
    except PdfReadError as exc:
        raise ExtractionError("Die PDF-Datei ist beschädigt oder kein gültiges PDF.") from exc
    if not pages:
        raise ExtractionError("Das PDF enthält keine Seiten.")
    thin = sum(1 for p in pages if len(p) < 40)
    return Extracted(pages=pages, paged=True, needs_ocr=thin > len(pages) / 2, kind="pdf")


def _docx(data: bytes) -> Extracted:
    from docx import Document

    try:
        doc = Document(io.BytesIO(data))
    except Exception as exc:  # noqa: BLE001
        raise ExtractionError("Die Word-Datei konnte nicht gelesen werden.") from exc
    parts: list[str] = []
    for para in doc.paragraphs:
        text = para.text.strip()
        if not text:
            continue
        style = (para.style.name or "").lower() if para.style is not None else ""
        parts.append(("# " + text) if style.startswith(("heading", "überschrift", "title", "titel")) else text)
    for table in doc.tables:
        for row in table.rows:
            cells = [c.text.strip() for c in row.cells]
            if any(cells):
                parts.append(" | ".join(cells))
    return Extracted(pages=[_clean("\n\n".join(parts))])


def _xlsx(data: bytes) -> Extracted:
    from openpyxl import load_workbook

    try:
        book = load_workbook(io.BytesIO(data), read_only=True, data_only=True)
    except Exception as exc:  # noqa: BLE001
        raise ExtractionError("Die Excel-Datei konnte nicht gelesen werden.") from exc
    pages = []
    for sheet in book.worksheets:
        lines = [f"# Tabellenblatt: {sheet.title}"]
        for row in sheet.iter_rows(values_only=True):
            cells = ["" if v is None else str(v) for v in row]
            if any(cells):
                lines.append(" | ".join(cells))
        pages.append("\n".join(lines))
    return Extracted(pages=pages)


def _csv(data: bytes) -> Extracted:
    text = _decode(data)
    try:
        dialect = csv.Sniffer().sniff(text[:4000], delimiters=",;\t|")
    except csv.Error:
        dialect = csv.excel
    rows = [" | ".join(cell.strip() for cell in row) for row in csv.reader(io.StringIO(text), dialect)]
    return Extracted(pages=["\n".join(r for r in rows if r.strip(" |"))])


def extract(filename: str, data: bytes) -> Extracted:
    """Liest den Text einer Datei. Wirft ``ExtractionError`` bei nicht lesbaren Dateien."""
    ext = extension(filename)
    if ext == ".pdf" or data[:5] == b"%PDF-":
        return _pdf(data)
    if ext == ".docx":
        return _docx(data)
    if ext == ".xlsx":
        return _xlsx(data)
    if ext == ".csv":
        return _csv(data)
    if ext in {".html", ".htm"}:
        return Extracted(pages=[html_to_text(_decode(data))])
    if ext in IMAGE_EXT:
        return Extracted(pages=[""], paged=True, needs_ocr=True, kind="image")
    if ext in TEXT_EXT or ext == "":
        return Extracted(pages=[_clean(_decode(data))])
    raise ExtractionError(
        f"Der Dateityp {ext} wird nicht unterstützt. Möglich sind PDF, Word, Excel, CSV, Text, HTML und Bilder."
    )


def tesseract_available() -> bool:
    return bool(shutil.which("tesseract"))


def tesseract_ocr(data: bytes, kind: str) -> list[str]:
    """Lokale OCR als Rückfallebene (benötigt ``tesseract`` und für PDFs ``pdftoppm``)."""
    with tempfile.TemporaryDirectory() as tmp:
        tmp_path = Path(tmp)
        if kind == "pdf":
            if not shutil.which("pdftoppm"):
                raise ExtractionError("Für lokale OCR von PDFs fehlt das Programm pdftoppm.")
            (tmp_path / "in.pdf").write_bytes(data)
            subprocess.run(["pdftoppm", "-r", "200", "-png", str(tmp_path / "in.pdf"), str(tmp_path / "page")],
                           check=True, capture_output=True, timeout=600)
            images = sorted(tmp_path.glob("page*.png"))
        else:
            (tmp_path / "page.img").write_bytes(data)
            images = [tmp_path / "page.img"]
        pages = []
        for image in images:
            proc = subprocess.run(["tesseract", str(image), "stdout", "-l", "deu+eng"],
                                  capture_output=True, timeout=300)
            if proc.returncode != 0:  # Sprachpaket fehlt? Dann ohne Sprachangabe.
                proc = subprocess.run(["tesseract", str(image), "stdout"], capture_output=True, timeout=300)
            pages.append(_clean(proc.stdout.decode("utf-8", errors="replace")))
        return pages


def chunk_pages(pages: list[str], size: int = 1100, overlap: int = 180) -> list[tuple[int, int, str]]:
    """Zerlegt Seiten in überlappende Abschnitte. Liefert ``(seite, index, text)``.

    Abschnitte überschreiten nie eine Seitengrenze – so stimmt die Seitenangabe
    in jeder Quellenangabe exakt.
    """
    chunks: list[tuple[int, int, str]] = []
    for page_no, page in enumerate(pages, start=1):
        page = page.strip()
        if not page:
            continue
        units: list[str] = []
        for para in re.split(r"\n\s*\n", page):
            para = para.strip()
            if not para:
                continue
            if len(para) <= size:
                units.append(para)
                continue
            current = ""
            for sentence in re.split(r"(?<=[.!?;:])\s+|\n", para):
                while len(sentence) > size:  # sehr lange Zeilen hart teilen
                    if current:
                        units.append(current)
                        current = ""
                    units.append(sentence[:size])
                    sentence = sentence[size:]
                if len(current) + len(sentence) + 1 > size and current:
                    units.append(current)
                    current = sentence
                else:
                    current = f"{current} {sentence}".strip()
            if current:
                units.append(current)
        index = 0
        current = ""
        for unit in units:
            if current and len(current) + len(unit) + 2 > size:
                chunks.append((page_no, index, current))
                index += 1
                tail = current[-overlap:]
                cut = tail.find(" ")
                current = (tail[cut + 1:] if cut != -1 else tail) + "\n\n" + unit
            else:
                current = f"{current}\n\n{unit}" if current else unit
        if current:
            chunks.append((page_no, index, current))
    return chunks
