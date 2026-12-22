"""ZIP-Archive für die Wissensdatenbank: sicher entpacken, ohne je etwas auf die Platte zu schreiben.

Jede lesbare Datei im Archiv wird ein eigenes Dokument. Der Pfad im Archiv bleibt im
Dateinamen erhalten („Handbuch.zip/Kapitel 2/Urlaub.txt“), damit Quellen eindeutig sind.

Schutz gegen präparierte Archive:
- Es wird nur im Speicher gelesen, Pfade (``../``, absolute Pfade) können nichts überschreiben.
- Obergrenzen für Anzahl der Dateien, Größe je Datei und entpackte Gesamtgröße. Die Größe wird
  beim Lesen gezählt, nicht aus dem (fälschbaren) Kopf des Archivs übernommen.
- Verdächtig hohe Kompressionsraten (ZIP-Bomben) werden abgelehnt.
- Verschachtelte ZIPs werden bis zu einer Ebene mit entpackt.
"""
from __future__ import annotations

import io
import posixpath
import zipfile
from dataclasses import dataclass, field

ZIP_EXT = ".zip"
MAX_ENTRIES = 2000
MAX_NESTING = 1          # ZIP im ZIP: eine Ebene
MAX_RATIO = 250          # unkomprimiert / komprimiert, darüber gilt eine Datei als ZIP-Bombe
RATIO_MIN_BYTES = 2 * 1024 * 1024  # kleine, gut komprimierbare Textdateien nicht fälschlich sperren
_JUNK_PARTS = {"__MACOSX", ".git", ".svn", "node_modules", "__pycache__"}
_JUNK_NAMES = {".DS_Store", "Thumbs.db", "desktop.ini"}


class ArchiveError(Exception):
    pass


@dataclass
class ArchiveEntry:
    path: str      # Pfad innerhalb des Archivs, mit „/“ getrennt
    data: bytes


@dataclass
class ArchiveResult:
    entries: list[ArchiveEntry] = field(default_factory=list)
    skipped: list[dict] = field(default_factory=list)  # {"path": …, "reason": …}
    total_bytes: int = 0


def is_zip(filename: str, data: bytes | None = None) -> bool:
    if filename.lower().endswith(ZIP_EXT):
        return True
    return data is not None and data[:4] == b"PK\x03\x04" and not filename.lower().endswith(
        (".docx", ".xlsx", ".pptx", ".odt", ".ods", ".epub", ".jar", ".apk"))


def _name(info: zipfile.ZipInfo) -> str:
    """Dateinamen ohne UTF-8-Kennzeichen (z. B. aus dem Windows-Explorer) richtig deuten."""
    name = info.filename
    if not info.flag_bits & 0x800:
        raw = name.encode("cp437", errors="replace")
        for encoding in ("utf-8", "cp850"):
            try:
                name = raw.decode(encoding)
                break
            except UnicodeDecodeError:
                continue
    return name


def _clean_path(name: str) -> str | None:
    """Normalisiert einen Pfad aus dem Archiv. ``None`` für Ordner und Systemdateien."""
    name = name.replace("\\", "/")
    parts = [p for p in posixpath.normpath("/" + name).split("/") if p not in ("", ".", "..")]
    if not parts or name.endswith("/"):
        return None
    if any(p in _JUNK_PARTS for p in parts) or parts[-1] in _JUNK_NAMES or parts[-1].startswith("._"):
        return None
    return "/".join(parts)


def unpack(data: bytes, *, supported: set[str], max_file_bytes: int, max_total_bytes: int,
           _prefix: str = "", _depth: int = 0, _state: ArchiveResult | None = None) -> ArchiveResult:
    """Liest alle unterstützten Dateien aus einem ZIP. Wirft ``ArchiveError`` bei unbrauchbaren Archiven."""
    result = _state or ArchiveResult()
    try:
        archive = zipfile.ZipFile(io.BytesIO(data))
        infos = archive.infolist()
    except (zipfile.BadZipFile, zipfile.LargeZipFile, ValueError, OSError) as exc:
        raise ArchiveError("Das ZIP-Archiv ist beschädigt oder kein gültiges ZIP.") from exc
    if len(infos) > MAX_ENTRIES:
        raise ArchiveError(f"Das Archiv enthält mehr als {MAX_ENTRIES} Einträge.")

    with archive:
        for info in infos:
            path = _clean_path(_name(info))
            if path is None or info.is_dir():
                continue
            shown = f"{_prefix}{path}"
            ext = posixpath.splitext(path)[1].lower()
            nested = ext == ZIP_EXT
            if not nested and ext not in supported:
                result.skipped.append({"path": shown, "reason": "Dateityp wird nicht unterstützt."})
                continue
            if nested and _depth >= MAX_NESTING:
                result.skipped.append({"path": shown, "reason": "Zu tief verschachteltes ZIP-Archiv."})
                continue
            if info.flag_bits & 0x1:
                result.skipped.append({"path": shown, "reason": "Datei ist passwortgeschützt."})
                continue
            if info.file_size > max_file_bytes:
                result.skipped.append({"path": shown, "reason": "Datei ist zu groß."})
                continue
            if info.file_size > RATIO_MIN_BYTES and info.file_size > MAX_RATIO * max(info.compress_size, 1):
                result.skipped.append({"path": shown, "reason": "Verdächtig stark komprimiert (mögliche ZIP-Bombe)."})
                continue
            if len(result.entries) >= MAX_ENTRIES:
                result.skipped.append({"path": shown, "reason": f"Mehr als {MAX_ENTRIES} Dateien im Archiv."})
                continue
            try:
                with archive.open(info) as handle:
                    content = handle.read(max_file_bytes + 1)
            except (zipfile.BadZipFile, RuntimeError, NotImplementedError, OSError, EOFError):
                result.skipped.append({"path": shown, "reason": "Datei im Archiv ist beschädigt."})
                continue
            if len(content) > max_file_bytes:
                result.skipped.append({"path": shown, "reason": "Datei ist zu groß."})
                continue
            if result.total_bytes + len(content) > max_total_bytes:
                raise ArchiveError(
                    f"Das entpackte Archiv wäre größer als {max_total_bytes // (1024 * 1024)} MB.")
            if not content:
                result.skipped.append({"path": shown, "reason": "Die Datei ist leer."})
                continue
            if nested:
                try:
                    unpack(content, supported=supported, max_file_bytes=max_file_bytes,
                           max_total_bytes=max_total_bytes, _prefix=f"{shown}/", _depth=_depth + 1, _state=result)
                except ArchiveError as exc:
                    result.skipped.append({"path": shown, "reason": str(exc)})
                continue
            result.total_bytes += len(content)
            result.entries.append(ArchiveEntry(shown, content))
    return result
