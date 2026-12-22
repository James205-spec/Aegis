"""Ablage auf dem Rechner: Ægis legt erzeugte Dateien in einem festen Ordner auf dem Gerät des Nutzers ab.

Zwei Wege, je nachdem, wo das Backend läuft:

* **Lokal** (Mac-App oder ``AEGIS_DROP_DIR``): Das Backend läuft auf demselben Rechner und schreibt die Datei
  selbst in den Ægis-Ordner (Standard ``~/Documents/Ægis``). Die Mac-App teilt den Ordner über eine kleine
  JSON-Datei mit (``AEGIS_DROP_CONFIG``), damit ein Ordnerwechsel ohne Neustart wirkt.
* **Entfernt** (Raspberry Pi, Server): Die Datei wartet in der Ablage-Warteschlange. Das nächste Gerät des
  Nutzers, das Ægis öffnet, holt sie ab – die Mac-App still in ihren Ægis-Ordner, Browser und Handy mit einem
  Knopf zum Speichern.

Sicher begrenzt: nur in den Ægis-Ordner (keine Pfadangaben, kein ``..``, keine versteckten Dateien), nur
bekannte Dokument- und Bildformate, nie überschreiben (``Bericht 2.pdf``), höchstens drei Unterordner tief.
"""
from __future__ import annotations

import json
import os
import re
import secrets
import unicodedata
from pathlib import Path

from .db import now

# Nur Dokumente, Tabellen, Bilder und Termine – keine Programme, Skripte oder Installationspakete
ALLOWED_EXTENSIONS = {
    "pdf", "docx", "xlsx", "pptx", "odt", "ods", "odp", "csv", "tsv", "md", "txt", "json", "xml", "html",
    "ics", "vcf", "png", "jpg", "jpeg", "gif", "webp", "svg", "zip",
}
TEXT_FORMATS = {"txt": "text/plain", "md": "text/markdown", "csv": "text/csv", "json": "application/json"}
MAX_BYTES = 50 * 1024 * 1024
MAX_DEPTH = 3
MAX_NAME = 120
DEFAULT_FOLDER_NAME = "Ægis"
_WINDOWS_RESERVED = {"con", "prn", "aux", "nul", *(f"com{i}" for i in range(1, 10)), *(f"lpt{i}" for i in range(1, 10))}


class DropError(ValueError):
    pass


def _clean_part(value: str) -> str:
    """Ein Datei- oder Ordnername ohne Pfadtrenner, Steuerzeichen und führende Punkte."""
    value = unicodedata.normalize("NFC", str(value or ""))
    value = "".join(ch for ch in value if unicodedata.category(ch)[0] != "C")
    value = re.sub(r'[/\\:*?"<>|]+', "-", value)
    value = re.sub(r"\s+", " ", value).strip().strip(".").strip()
    value = value.lstrip("-~ ").strip()
    if value.lower().split(".")[0] in _WINDOWS_RESERVED:
        value = f"_{value}"
    return value


def safe_filename(name: str) -> str:
    """Prüft und bereinigt einen Dateinamen. Wirft DropError bei unerlaubtem Format."""
    cleaned = _clean_part(Path(str(name or "").replace("\\", "/")).name)
    if "." not in cleaned:
        raise DropError("Der Dateiname braucht eine Endung, z. B. „Bericht.pdf“.")
    stem, ext = cleaned.rsplit(".", 1)
    ext = ext.lower()
    if ext not in ALLOWED_EXTENSIONS:
        raise DropError(f"Dateien vom Typ .{ext} legt Ægis nicht auf dem Rechner ab. Erlaubt: "
                        + ", ".join(sorted(ALLOWED_EXTENSIONS)) + ".")
    stem = stem.strip(" .-") or "Datei"
    return f"{stem[:MAX_NAME]}.{ext}"


def safe_subfolder(value: str | None) -> str:
    """Unterordner im Ægis-Ordner, z. B. „Berichte/2026“. Absolute Pfade und „..“ werden verworfen."""
    if not value:
        return ""
    parts = []
    for raw in str(value).replace("\\", "/").split("/"):
        part = _clean_part(raw)
        if not part or part in {".", ".."}:
            continue
        parts.append(part[:60])
    if len(parts) > MAX_DEPTH:
        raise DropError(f"Höchstens {MAX_DEPTH} Unterordner tief.")
    return "/".join(parts)


def unique_path(folder: Path, name: str) -> Path:
    """Freier Dateiname im Ordner: „Bericht.pdf“, sonst „Bericht 2.pdf“, „Bericht 3.pdf“ …"""
    candidate = folder / name
    if not candidate.exists():
        return candidate
    stem, ext = name.rsplit(".", 1)
    for number in range(2, 1000):
        candidate = folder / f"{stem} {number}.{ext}"
        if not candidate.exists():
            return candidate
    return folder / f"{stem} {secrets.token_hex(3)}.{ext}"


def default_folder() -> Path:
    return Path.home() / "Documents" / DEFAULT_FOLDER_NAME


def local_folder(core) -> Path | None:
    """Der Ægis-Ordner auf diesem Rechner – nur, wenn das Backend auf dem Gerät des Nutzers läuft."""
    config = core.config
    if config.drop_dir:
        return Path(config.drop_dir).expanduser()
    if config.drop_config:
        try:
            data = json.loads(Path(config.drop_config).read_text("utf-8"))
            folder = str(data.get("folder") or "").strip()
            if folder:
                return Path(folder).expanduser()
        except (OSError, ValueError):
            pass
    if config.desktop_token:
        return default_folder()
    return None


def write_local(folder: Path, subfolder: str, name: str, data: bytes) -> Path:
    """Schreibt die Datei in den Ægis-Ordner, ohne etwas zu überschreiben."""
    root = folder.resolve() if folder.exists() else folder.absolute()
    target_dir = root.joinpath(*subfolder.split("/")) if subfolder else root
    target_dir.mkdir(parents=True, exist_ok=True)
    resolved_dir = target_dir.resolve()
    real_root = root.resolve()
    if resolved_dir != real_root and real_root not in resolved_dir.parents:
        raise DropError("Der Zielordner liegt außerhalb des Ægis-Ordners.")
    for _ in range(5):
        path = unique_path(resolved_dir, name)
        try:
            # O_EXCL: legt nur neu an, folgt keinem Link und überschreibt nie
            fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0), 0o644)
        except FileExistsError:
            continue
        with os.fdopen(fd, "wb") as handle:
            handle.write(data)
        return path
    raise DropError("Es wurde kein freier Dateiname gefunden.")


def display_path(path: Path | str) -> str:
    """Pfad mit ~ statt Benutzerordner – für Anzeigen."""
    text = str(path)
    home = str(Path.home())
    return "~" + text[len(home):] if text == home or text.startswith(home + os.sep) else text


def drop_out(row: dict) -> dict:
    return {
        "id": row["id"], "file_id": row["file_id"], "name": row["name"], "subfolder": row["subfolder"],
        "size": row.get("size") or 0, "url": f"/api/files/{row['file_id']}",
        "status": "abgelegt" if row["delivered_at"] else "verworfen" if row["dismissed_at"] else "wartet",
        "path": display_path(row["path"]) if row["path"] else "", "device": row["device"], "created_at": row["created_at"],
        "delivered_at": row["delivered_at"],
    }


def create(core, user_id: int, file_id: str, name: str, subfolder: str = "") -> dict:
    """Legt eine Datei auf dem Rechner ab – sofort (lokal) oder über die Warteschlange (entfernt)."""
    file_row = core.db.one("SELECT id, user_id, name, length(content) AS size FROM files WHERE id = ?", (file_id,))
    if not file_row or file_row["user_id"] != user_id:
        raise DropError("Datei nicht gefunden.")
    if (file_row["size"] or 0) > MAX_BYTES:
        raise DropError("Die Datei ist größer als 50 MB.")
    name = safe_filename(name or file_row["name"])
    subfolder = safe_subfolder(subfolder)
    drop_id = secrets.token_urlsafe(10)
    core.db.x("INSERT INTO file_drops(id, user_id, file_id, name, subfolder, created_at) VALUES(?,?,?,?,?,?)",
              (drop_id, user_id, file_id, name, subfolder, now()))
    folder = local_folder(core)
    if folder is not None:
        content = core.db.val("SELECT content FROM files WHERE id = ?", (file_id,))
        try:
            path = write_local(folder, subfolder, name, bytes(content))
        except (OSError, DropError) as exc:
            core.db.x("DELETE FROM file_drops WHERE id = ?", (drop_id,))
            reason = exc.strerror if isinstance(exc, OSError) and exc.strerror else str(exc)
            raise DropError(f"Die Datei konnte nicht im Ægis-Ordner gespeichert werden: {reason}") from exc
        core.db.x("UPDATE file_drops SET delivered_at = ?, path = ?, device = ? WHERE id = ?",
                  (now(), str(path), "Dieser Rechner", drop_id))
    out = drop_out(get(core, user_id, drop_id))
    out["local"] = folder is not None
    return out


def get(core, user_id: int, drop_id: str) -> dict:
    row = core.db.one("SELECT d.*, length(f.content) AS size FROM file_drops d LEFT JOIN files f ON f.id = d.file_id "
                      "WHERE d.id = ? AND d.user_id = ?", (drop_id, user_id))
    if not row:
        raise DropError("Ablage nicht gefunden.")
    return row


def listing(core, user_id: int, pending_only: bool = False, limit: int = 30) -> list[dict]:
    where = " AND d.delivered_at IS NULL AND d.dismissed_at IS NULL" if pending_only else ""
    rows = core.db.q("SELECT d.*, length(f.content) AS size FROM file_drops d JOIN files f ON f.id = d.file_id "
                     f"WHERE d.user_id = ?{where} ORDER BY d.created_at DESC LIMIT ?", (user_id, limit))
    return [drop_out(row) for row in rows]


def mark_delivered(core, user_id: int, drop_id: str, path: str = "", device: str = "") -> dict:
    row = get(core, user_id, drop_id)
    if not row["delivered_at"]:
        core.db.x("UPDATE file_drops SET delivered_at = ?, path = ?, device = ?, dismissed_at = NULL WHERE id = ?",
                  (now(), str(path)[:500], _clean_part(device)[:60] or "Gerät", drop_id))
    return drop_out(get(core, user_id, drop_id))


def dismiss(core, user_id: int, drop_id: str) -> dict:
    get(core, user_id, drop_id)
    core.db.x("UPDATE file_drops SET dismissed_at = ? WHERE id = ? AND delivered_at IS NULL", (now(), drop_id))
    return drop_out(get(core, user_id, drop_id))
