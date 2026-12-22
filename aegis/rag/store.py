"""Wissensdatenbanken: je Datenbank eine eigene AES-256-verschlüsselte SQLCipher-Datei.

Enthält Originaldateien, Textabschnitte, Embeddings (Vektoren) und einen
Volltextindex. Gesucht wird hybrid: Vektorähnlichkeit + Stichwortsuche mit deutschen Wortformen (wortsuche.py),
über alle Datenbanken gemeinsam bewertet, auf Wunsch von einem lokalen Modell nachsortiert (nachsortieren.py).
Wie gut das trifft, misst messen.py (docs/knowledge-search.md).
"""
from __future__ import annotations

import asyncio
import contextvars
import hashlib
import json
import logging
import posixpath
import re
import secrets
from collections.abc import Callable, Iterable
from urllib.parse import quote

import numpy as np

from .. import usage
from ..core import Core
from ..db import KB_SCHEMA, Database, now
from ..llm import LLMError, get_provider
from ..llm.local import tokenize
from ..media import CONVERT_EXT, MediaError, normalize_image
from . import archive, nachsortieren, routing
from .extract import (
    SUPPORTED_EXT,
    ExtractionError,
    chunk_pages,
    extension,
    extract,
    mime_for,
    tesseract_available,
    tesseract_ocr,
)
from .suchanpassung import Tuning
from .wortsuche import Question, Vocabulary

log = logging.getLogger("aegis.rag")

STATUS_WAITING = "wartet"
STATUS_PROCESSING = "verarbeitet"
STATUS_INDEXED = "indexiert"
STATUS_ERROR = "fehler"

_DOC_COLS = ("id, filename, mime, size, status, error, pages, chunk_count, ocr, paged, "
             "uploaded_by, created_at, indexed_at, origin, source")
ORIGIN_AEGIS = "aegis"  # von Ægis im Chat erstellt und abgelegt
AEGIS_FOLDER = "Von Ægis"

# Lokal oder per API indexieren (2026-11-28): „lokal“ = Vektoren rechnet ein Embedding-Modell auf dem eigenen
# Rechner (Qwen3-Embedding über Ollama), Texte gehen an keine API – auch nicht die OCR. Antworten über eine Cloud-API
# sehen solche Datenbanken nicht (``CLOUD_GUARD``); der Chat lässt dann das lokale Modell antworten (aegis/rag/privacy.py).
INDEXING = ("api", "lokal")
INDEXING_LABELS = {"api": "Über die API", "lokal": "Nur lokal"}
MAX_ASKED = 2000        # so viele Vektoren von Suchanfragen bleiben im Arbeitsspeicher
HASH_MODEL = "hash-384"  # einfache Vektoren ohne Modell (Offline-/Demo-Betrieb)
# Läuft gerade eine Antwort über eine Cloud-API? Dann liefern Suche und Lesen nichts aus „nur lokal“-Datenbanken.
CLOUD_GUARD: contextvars.ContextVar[bool] = contextvars.ContextVar("aegis_kb_cloud_guard", default=False)
LOCAL_ONLY_NOTE = ("„{name}“ wird nur lokal indexiert und geht nicht an eine API – für Antworten daraus das lokale "
                   "Modell nutzen.")


def query_text(model: str, query: str) -> str:
    """Qwen3-Embedding is trained to read a short instruction before the question (not before the passages); the right
    passage then stands out more clearly. Other models get the bare question."""
    if "qwen3-embedding" in model.lower():
        return ("Instruct: Given a question, retrieve passages from the company's documents that answer it\n"
                f"Query:{query}")
    return query


def _scale(sims: np.ndarray) -> tuple[float, float]:
    """Middle and width of the similarities of one embedding model. Every model has its own range (unrelated texts are
    at 0.2 with one and at 0.6 with another) – scaled, the best passage is at about 1 and an average one at 0. If
    nothing stands out from the crowd, even the best one stays below 1."""
    middle = float(np.median(sims))
    width = float(sims.max()) - middle
    if len(sims) >= 10:
        width = max(width, 3 * float(sims.std()))
    return middle, max(width, MIN_SPREAD)


def is_local(kb: dict | None) -> bool:
    return bool(kb) and kb.get("indexing") == "lokal"


def blocked(kb: dict | None) -> bool:
    """Darf der Inhalt dieser Datenbank gerade nicht hinaus (Antwort über eine Cloud-API)?"""
    return CLOUD_GUARD.get() and is_local(kb)


def local_engine(core: Core, model: str | None = None) -> tuple[str, str]:
    """(Anbieter, Modell) für eine lokal indexierte Datenbank."""
    chosen = (model or core.get("local_embed_model") or "").strip()
    if not chosen or chosen == HASH_MODEL:
        return "lokal", HASH_MODEL
    return "ollama", chosen


MAX_FILENAME = 200
POOL = 40            # candidates per database and kind of search
MIN_SPREAD = 0.1       # small databases: near-identical similarities must not be stretched into a big difference
MIN_SIMILARITY = 0.12  # below this and without a word in common a passage is dropped
KEYWORD_WEIGHT = 2.0   # share of the keyword score next to the vector score (0…1), measured with messen.py
HASH_KEYWORD_WEIGHT = 4.0  # simple vectors without a model know no meaning: words count more
SEARCH_MODES = ("hybrid", "stichwort", "exakt")

# Dateiarten für Suchfilter und Anzeige
FILE_TYPES: dict[str, tuple[str, set[str]]] = {
    "pdf": ("PDF", {".pdf"}),
    "word": ("Word", {".docx"}),
    "excel": ("Excel und CSV", {".xlsx", ".csv"}),
    "text": ("Text", {".txt", ".md", ".markdown", ".log", ".json", ".xml", ".yaml", ".yml", ".rst"}),
    "web": ("Webseiten", {".html", ".htm"}),
    "bild": ("Bilder", {".png", ".jpg", ".jpeg", ".webp", ".tif", ".tiff", ".bmp", ".gif", ".heic", ".heif",
                        ".avif"}),
}


def file_type(filename: str) -> str:
    ext = extension(filename)
    for key, (_label, exts) in FILE_TYPES.items():
        if ext in exts:
            return key
    return "text"


def archive_of(filename: str) -> str | None:
    """Name des ZIP-Archivs, aus dem ein Dokument stammt („Handbuch.zip/a.txt“ → „Handbuch.zip“)."""
    head = filename.split("/", 1)[0]
    return head if "/" in filename and head.lower().endswith(archive.ZIP_EXT) else None


def _short_name(name: str) -> str:
    return name if len(name) <= MAX_FILENAME else "…" + name[-(MAX_FILENAME - 1):]


def _words(query: str) -> list[str]:
    return [w for w in re.findall(r"\w+", query.lower()) if w]


def _source(raw: str | None) -> dict:
    try:
        value = json.loads(raw or "{}")
    except (TypeError, ValueError):
        return {}
    return value if isinstance(value, dict) else {}


class KnowledgeError(Exception):
    pass


class KnowledgeStore:
    def __init__(self, core: Core):
        self.core = core
        self.dir = core.config.data_dir / "kb"
        self.dir.mkdir(parents=True, exist_ok=True)
        self._dbs: dict[str, Database] = {}
        self._matrix: dict[str, tuple[np.ndarray, np.ndarray]] = {}
        self._words: dict[str, Vocabulary] = {}
        self._asked: dict[tuple[str, str, str], np.ndarray] = {}
        self._tuned: dict[str, tuple[float, Tuning]] = {}
        self._tasks: set[asyncio.Task] = set()
        self._sem: asyncio.Semaphore | None = None

    # --- Verwaltung -------------------------------------------------------
    def _db(self, kb_id: str) -> Database:
        db = self._dbs.get(kb_id)
        if db is None:
            db = Database(self.dir / f"{kb_id}.db", self.core.keys.derive(f"db:kb:{kb_id}"), KB_SCHEMA)
            columns = {row["name"] for row in db.q("PRAGMA table_info(documents)")}
            for name in ("origin", "source"):  # 0.23.0: von Ægis abgelegte Dokumente
                if name not in columns:
                    db.x(f"ALTER TABLE documents ADD COLUMN {name} TEXT NOT NULL DEFAULT ''")
            self._dbs[kb_id] = db
            sync = getattr(self.core, "sync", None)
            if sync is not None:
                sync.prepare_kb(db)  # Abgleich mit dem Pi: auch neue Wissensdatenbanken erfassen
        return db

    # --- Abgleich (aegis/sync.py) -------------------------------------------
    def database(self, kb_id: str) -> Database:
        return self._db(kb_id)

    def invalidate(self, kb_id: str) -> None:
        """Geänderte Dokumente: Vektoren und Wortschatz beim nächsten Suchen neu laden."""
        self._matrix.pop(kb_id, None)
        self._words.pop(kb_id, None)

    def drop_files(self, kb_id: str) -> None:
        """Auf der Gegenseite gelöschte Wissensdatenbank: Datei entfernen (der Eintrag ist schon weg)."""
        db = self._dbs.pop(kb_id, None)
        if db:
            db.close()
        self.invalidate(kb_id)
        for suffix in ("", "-wal", "-shm"):
            (self.dir / f"{kb_id}.db{suffix}").unlink(missing_ok=True)

    @staticmethod
    def _out(row: dict) -> dict:
        row["roles"] = json.loads(row["roles"])
        row["persons"] = routing.load_terms(row.get("persons"))
        row["keywords"] = routing.load_terms(row.get("keywords"))
        row["scope"] = row.get("scope") if row.get("scope") in routing.SCOPES else "auto"
        row["auto_file"] = bool(row.get("auto_file", 1))
        row["indexing"] = row.get("indexing") if row.get("indexing") in INDEXING else "api"
        return row

    def get(self, kb_id: str) -> dict | None:
        row = self.core.db.one("SELECT * FROM knowledge_bases WHERE id = ?", (kb_id,))
        return self._out(row) if row else None

    @staticmethod
    def can_access(user: dict, kb: dict) -> bool:
        return user["role"] == "admin" or user["role"] in kb["roles"]

    def require(self, kb_id: str, user: dict | None = None) -> dict:
        kb = self.get(kb_id)
        if not kb or (user is not None and not self.can_access(user, kb)):
            raise KnowledgeError("Wissensdatenbank nicht gefunden.")
        return kb

    def list_for(self, user: dict) -> list[dict]:
        out = []
        for row in self.core.db.q("SELECT * FROM knowledge_bases ORDER BY name COLLATE NOCASE"):
            row = self._out(row)
            if not self.can_access(user, row):
                continue
            db = self._db(row["id"])
            stats = db.one(
                "SELECT count(*) AS documents, coalesce(sum(chunk_count), 0) AS chunks, "
                "coalesce(sum(size), 0) AS bytes, "
                "coalesce(sum(status IN ('wartet', 'verarbeitet')), 0) AS pending, "
                f"coalesce(sum(origin = '{ORIGIN_AEGIS}'), 0) AS created FROM documents"
            )
            out.append({**row, **stats})
        return out

    def create(self, name: str, description: str, roles: list[str], user_id: int, icon: str = "book",
               indexing: str | None = None, embed_model: str | None = None) -> dict:
        """``indexing``: „api“ oder „lokal“ (leer = Einstellung „Neue Datenbanken indexieren“).
        ``embed_model``: lokales Embedding-Modell (``hash-384`` = einfache Vektoren ohne Modell)."""
        name = name.strip()
        if not name:
            raise KnowledgeError("Bitte einen Namen angeben.")
        if self.core.db.one("SELECT id FROM knowledge_bases WHERE lower(name) = lower(?)", (name,)):
            raise KnowledgeError("Eine Wissensdatenbank mit diesem Namen gibt es bereits.")
        indexing = indexing or self.core.get("kb_default_indexing")
        if indexing not in INDEXING:
            raise KnowledgeError("Indexierung ist „api“ oder „lokal“.")
        provider, model = self._engine(indexing, embed_model)
        kb_id = secrets.token_hex(6)
        self.core.db.x(
            "INSERT INTO knowledge_bases(id, name, description, icon, roles, embed_provider, embed_model, "
            "created_by, created_at, indexing) VALUES(?,?,?,?,?,?,?,?,?,?)",
            (kb_id, name, description.strip(), icon, json.dumps(roles), provider, model, user_id, now(), indexing),
        )
        self._db(kb_id)  # legt die verschlüsselte Datei sofort an
        return self.get(kb_id)

    def update(self, kb_id: str, **fields) -> dict:
        allowed = {k: v for k, v in fields.items()
                   if k in {"name", "description", "roles", "icon", "persons", "keywords", "scope", "auto_file"}
                   and v is not None}
        for key in ("persons", "keywords"):
            if key in allowed:
                allowed[key] = json.dumps(routing.clean_terms(allowed[key]), ensure_ascii=False)
        if "scope" in allowed and allowed["scope"] not in routing.SCOPES:
            raise KnowledgeError("Unbekannte Einstellung für die Auswahl im Chat.")
        if "auto_file" in allowed:
            allowed["auto_file"] = int(bool(allowed["auto_file"]))
        if "name" in allowed:
            allowed["name"] = allowed["name"].strip()
            if not allowed["name"]:
                raise KnowledgeError("Bitte einen Namen angeben.")
        if "roles" in allowed:
            allowed["roles"] = json.dumps(allowed["roles"])
        if allowed:
            cols = ", ".join(f"{k} = ?" for k in allowed)
            self.core.db.x(f"UPDATE knowledge_bases SET {cols} WHERE id = ?", (*allowed.values(), kb_id))
        return self.get(kb_id)

    def _engine(self, indexing: str, embed_model: str | None = None, current: dict | None = None) -> tuple[str, str]:
        """Womit eine Datenbank ihre Vektoren rechnet. API: der Embedding-Anbieter aus den Einstellungen. Lokal: das
        gewählte lokale Embedding-Modell (bleibt beim Neuindexieren, solange keins gewählt wird)."""
        if indexing != "lokal":
            return self.core.get("embed_provider"), self.core.get("embed_model")
        if embed_model:
            return local_engine(self.core, embed_model)
        if current and is_local(current) and current.get("embed_provider") in ("ollama", "lokal"):
            return current["embed_provider"], current["embed_model"]
        return local_engine(self.core)

    def set_indexing(self, kb_id: str, indexing: str, embed_model: str | None = None,
                     user: dict | None = None) -> dict:
        """Stellt um zwischen „über die API“ und „nur lokal“ (oder auf ein anderes lokales Embedding-Modell) und
        indexiert dann alles neu – Vektoren verschiedener Modelle passen nicht zusammen."""
        kb = self.require(kb_id)
        if indexing not in INDEXING:
            raise KnowledgeError("Indexierung ist „api“ oder „lokal“.")
        embed_model = (embed_model or "").strip() or None
        if embed_model and (len(embed_model) > 120 or any(c.isspace() for c in embed_model)):
            raise KnowledgeError("Bitte eine Modellkennung wie qwen3-embedding:0.6b angeben.")
        provider, model = self._engine(indexing, embed_model, kb)
        changed = (indexing, provider, model) != (kb["indexing"], kb["embed_provider"], kb["embed_model"])
        self.core.db.x("UPDATE knowledge_bases SET indexing = ?, embed_provider = ?, embed_model = ? WHERE id = ?",
                       (indexing, provider, model, kb_id))
        count = self._schedule_all(kb_id) if changed else 0
        if changed:
            self.core.audit("kb_indexierung", f"{kb['name']}: {INDEXING_LABELS[indexing]} ({model})", user)
        return {"kb": self.get(kb_id), "changed": changed, "reindexing": count}

    def delete(self, kb_id: str) -> None:
        self.drop_files(kb_id)
        self.core.db.x("DELETE FROM knowledge_bases WHERE id = ?", (kb_id,))

    # --- Dokumente --------------------------------------------------------
    def documents(self, kb_id: str) -> list[dict]:
        rows = self._db(kb_id).q(f"SELECT {_DOC_COLS} FROM documents ORDER BY created_at DESC, id DESC")
        for row in rows:
            row["source"] = _source(row.get("source"))
        return rows

    def document(self, kb_id: str, doc_id: int) -> dict | None:
        return self._db(kb_id).one(f"SELECT {_DOC_COLS} FROM documents WHERE id = ?", (doc_id,))

    def file(self, kb_id: str, doc_id: int) -> tuple[dict, bytes] | None:
        if CLOUD_GUARD.get() and blocked(self.get(kb_id)):
            return None
        row = self._db(kb_id).one("SELECT filename, mime, content FROM documents WHERE id = ?", (doc_id,))
        if not row:
            return None
        return {"filename": row["filename"], "mime": row["mime"]}, bytes(row["content"])

    def chunks(self, kb_id: str, doc_id: int, page: int | None = None) -> list[dict]:
        if CLOUD_GUARD.get() and blocked(self.get(kb_id)):
            return []
        sql = "SELECT id, page, idx, text FROM chunks WHERE doc_id = ?"
        params: list = [doc_id]
        if page is not None:
            sql += " AND page = ?"
            params.append(page)
        return self._db(kb_id).q(sql + " ORDER BY page, idx", params)

    def add_document(self, kb_id: str, filename: str, mime: str, data: bytes, user_id: int | None,
                     origin: str = "", source: dict | None = None) -> int:
        digest = hashlib.sha256(data).hexdigest()
        db = self._db(kb_id)
        existing = db.one("SELECT id FROM documents WHERE sha256 = ?", (digest,))
        if existing:
            raise KnowledgeError(f"„{filename}“ ist in dieser Wissensdatenbank bereits vorhanden.")
        return db.x(
            "INSERT INTO documents(filename, mime, size, sha256, content, uploaded_by, created_at, origin, source) "
            "VALUES(?,?,?,?,?,?,?,?,?)",
            (filename, mime, len(data), digest, data, user_id, now(), origin,
             json.dumps(source, ensure_ascii=False) if source else ""),
        )

    def file_created(self, kb_id: str, name: str, mime: str, data: bytes, user_id: int | None,
                     source: dict | None = None) -> dict:
        """Legt ein von Ægis erstelltes Dokument im Ordner „Von Ægis“ ab und startet das Einlesen.

        Liefert ``{"kb_id", "kb_name", "doc_id", "filename"}``. Fehler (Dateityp, schon vorhanden) als KnowledgeError."""
        kb = self.require(kb_id)
        base = name.replace("\\", "/").rsplit("/", 1)[-1][:150] or "Dokument"
        if extension(base) not in SUPPORTED_EXT:
            raise KnowledgeError(f"„{base}“ lässt sich nicht in einer Wissensdatenbank durchsuchen (Dateityp).")
        filename = f"{AEGIS_FOLDER}/{base}"
        doc_id = self.add_document(kb_id, filename, mime_for(base), data, user_id, ORIGIN_AEGIS, source)
        try:
            self.schedule(kb_id, doc_id)
        except RuntimeError:  # ohne laufende Ereignisschleife (Tests, Skripte): beim nächsten Neuindexieren
            pass
        return {"kb_id": kb_id, "kb_name": kb["name"], "doc_id": doc_id, "filename": filename}

    def add_upload(self, kb_id: str, filename: str, data: bytes, user_id: int | None) -> list[dict]:
        """Nimmt eine hochgeladene Datei an: einzelne Datei oder ZIP-Archiv (wird entpackt).

        Liefert je Datei ``{"filename", "ok", "id" | "error"}``; Einträge aus einem Archiv tragen
        zusätzlich ``"archive"``. Die Indexierung startet der Aufrufer mit :meth:`schedule`.
        Blockiert (Entpacken, Bildumwandlung) – aus async-Code per ``asyncio.to_thread`` aufrufen.
        """
        name = (filename or "datei").replace("\\", "/").rsplit("/", 1)[-1][:MAX_FILENAME] or "datei"
        if not data:
            return [{"filename": name, "ok": False, "error": "Die Datei ist leer."}]
        if archive.is_zip(name, data):
            limit = self.core.config.max_upload_mb * 1024 * 1024
            try:
                unpacked = archive.unpack(data, supported=SUPPORTED_EXT, max_file_bytes=limit,
                                          max_total_bytes=self.core.config.max_unzip_mb * 1024 * 1024)
            except archive.ArchiveError as exc:
                return [{"filename": name, "ok": False, "error": str(exc)}]
            results = [{"filename": _short_name(f"{name}/{s['path']}"), "ok": False, "error": s["reason"],
                        "archive": name, "skipped": True} for s in unpacked.skipped]
            if not unpacked.entries:
                results.insert(0, {"filename": name, "ok": False, "archive": name,
                                   "error": "Im Archiv wurde keine unterstützte Datei gefunden."})
                return results
            added = [self._add_one(kb_id, f"{name}/{entry.path}", entry.data, user_id)
                     for entry in unpacked.entries]
            for item in added:
                item["archive"] = name
            return added + results
        if extension(name) not in SUPPORTED_EXT:
            return [{"filename": name, "ok": False, "error": "Dateityp wird nicht unterstützt."}]
        return [self._add_one(kb_id, name, data, user_id)]

    def _add_one(self, kb_id: str, path: str, data: bytes, user_id: int | None) -> dict:
        folder, base = posixpath.split(path)
        try:
            base, data = normalize_image(base, data)  # HEIC & Co. → JPEG
        except MediaError as exc:
            return {"filename": _short_name(path), "ok": False, "error": str(exc)}
        shown = _short_name(f"{folder}/{base}" if folder else base)
        try:
            doc_id = self.add_document(kb_id, shown, mime_for(base), data, user_id)
        except KnowledgeError as exc:
            return {"filename": shown, "ok": False, "error": str(exc)}
        return {"filename": shown, "ok": True, "id": doc_id}

    def delete_document(self, kb_id: str, doc_id: int) -> None:
        db = self._db(kb_id)
        with db.tx():
            db.x("DELETE FROM chunks_fts WHERE rowid IN (SELECT id FROM chunks WHERE doc_id = ?)", (doc_id,))
            db.x("DELETE FROM chunks WHERE doc_id = ?", (doc_id,))
            db.x("DELETE FROM documents WHERE id = ?", (doc_id,))
        self.invalidate(kb_id)

    # --- Indexierung ------------------------------------------------------
    def schedule(self, kb_id: str, doc_id: int) -> asyncio.Task:
        """Startet die Indexierung im Hintergrund."""
        task = asyncio.get_running_loop().create_task(self.ingest(kb_id, doc_id))
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)
        return task

    async def _ocr(self, kind: str, mime: str, data: bytes, local_only: bool = False) -> list[str] | None:
        """OCR über Mistral; lokal mit Tesseract als Rückfallebene. ``None``: nicht verfügbar.
        ``local_only``: Datenbank „nur lokal“ – der Scan geht nie an Mistral."""
        mistral = None if local_only else get_provider(self.core, "mistral")
        if mistral and mistral.configured and mistral.id == "mistral":  # im Lokal-Modus nie Mistral, sondern Tesseract
            return await mistral.ocr(self.core.get("ocr_model"), data, mime)
        if tesseract_available():
            return await asyncio.to_thread(tesseract_ocr, data, kind)
        return None

    @usage.in_area("wissen")
    async def ingest(self, kb_id: str, doc_id: int) -> None:
        if self._sem is None:
            self._sem = asyncio.Semaphore(2)
        async with self._sem:
            db = self._db(kb_id)
            try:
                await self._ingest(kb_id, doc_id, db)
            except (ExtractionError, LLMError, KnowledgeError) as exc:
                db.x("UPDATE documents SET status = ?, error = ? WHERE id = ?", (STATUS_ERROR, str(exc), doc_id))
            except Exception as exc:  # noqa: BLE001
                log.exception("Indexierung fehlgeschlagen (kb=%s, doc=%s)", kb_id, doc_id)
                db.x("UPDATE documents SET status = ?, error = ? WHERE id = ?",
                     (STATUS_ERROR, f"Unerwarteter Fehler: {exc.__class__.__name__}", doc_id))

    async def _ingest(self, kb_id: str, doc_id: int, db: Database) -> None:
        kb = self.get(kb_id)
        row = db.one("SELECT filename, mime, content FROM documents WHERE id = ?", (doc_id,))
        if not kb or not row:
            return
        db.x("UPDATE documents SET status = ?, error = '' WHERE id = ?", (STATUS_PROCESSING, doc_id))
        data = bytes(row["content"])
        extracted = await asyncio.to_thread(extract, row["filename"], data)

        used_ocr = False
        mode = self.core.get("ocr_mode")
        ocr_capable = extracted.kind in ("pdf", "image")
        if ocr_capable and mode != "aus" and (extracted.needs_ocr or mode == "immer"):
            pages = await self._ocr(extracted.kind, row["mime"], data, local_only=is_local(kb))
            if pages is not None and any(p.strip() for p in pages):
                extracted.pages, used_ocr = pages, True
            elif extracted.needs_ocr:
                raise ExtractionError(
                    "Das Dokument enthält keinen lesbaren Text (Scan). Die Datenbank wird nur lokal indexiert – für die "
                    "Texterkennung bitte Tesseract installieren." if is_local(kb) else
                    "Das Dokument enthält keinen lesbaren Text (Scan). Für die Texterkennung bitte einen "
                    "Mistral-API-Key hinterlegen oder Tesseract installieren."
                )
        elif extracted.needs_ocr:
            raise ExtractionError("Das Dokument enthält keinen lesbaren Text und OCR ist deaktiviert.")

        chunks = chunk_pages(extracted.pages)
        if not chunks:
            raise ExtractionError("In der Datei wurde kein Text gefunden.")
        provider = get_provider(self.core, kb["embed_provider"])
        if getattr(provider, "redirected", False):  # Lokal-Modus: Texte gehen nicht an den Cloud-Anbieter der Datenbank
            db.x("UPDATE documents SET status = ?, error = ? WHERE id = ?",
                 ("wartet", "Wartet auf den Standard-Modus: Die Datenbank rechnet ihre Suche über einen Cloud-Anbieter, "
                            "und im Lokal-Modus verlässt kein Text das Haus. Oder die Datenbank auf „nur lokal“ "
                            "umstellen.", doc_id))
            return
        try:
            vectors = await provider.embed(kb["embed_model"], [c[2] for c in chunks])
        except LLMError as exc:
            if kb["embed_provider"] != "ollama":
                raise
            # Lokales Embedding-Modell (noch) nicht da oder Rechner aus: warten statt Fehler – geht weiter, sobald
            # das Modell geladen ist (Lokale KI) oder über „Neu indexieren“
            db.x("UPDATE documents SET status = ?, error = ? WHERE id = ?",
                 (STATUS_WAITING, f"Wartet auf das lokale Embedding-Modell: {exc}", doc_id))
            return
        with db.tx():
            db.x("DELETE FROM chunks_fts WHERE rowid IN (SELECT id FROM chunks WHERE doc_id = ?)", (doc_id,))
            db.x("DELETE FROM chunks WHERE doc_id = ?", (doc_id,))
            for (page, idx, text), vector in zip(chunks, vectors):
                blob = np.asarray(vector, dtype=np.float32).tobytes()
                chunk_id = db.x("INSERT INTO chunks(doc_id, page, idx, text, embedding) VALUES(?,?,?,?,?)",
                                (doc_id, page, idx, text, blob))
                db.x("INSERT INTO chunks_fts(rowid, text) VALUES(?,?)", (chunk_id, text))
            db.x(
                "UPDATE documents SET status = ?, error = '', pages = ?, chunk_count = ?, ocr = ?, paged = ?, "
                "indexed_at = ? WHERE id = ?",
                (STATUS_INDEXED, len(extracted.pages), len(chunks), int(used_ocr), int(extracted.paged), now(),
                 doc_id),
            )
        self.invalidate(kb_id)

    async def extract_text(self, filename: str, mime: str, data: bytes) -> str:
        """Liest eine einzelne Datei (z. B. einen Chat-Anhang) als Text, bei Bedarf mit OCR."""
        if extension(filename) in CONVERT_EXT:  # HEIC vom iPhone/Mac & Co. erst in JPEG umwandeln
            try:
                filename, data = await asyncio.to_thread(normalize_image, filename, data)
            except MediaError as exc:
                raise ExtractionError(str(exc)) from exc
            mime = mime_for(filename)
        extracted = await asyncio.to_thread(extract, filename, data)
        if extracted.needs_ocr and self.core.get("ocr_mode") != "aus":
            pages = await self._ocr(extracted.kind, mime, data)
            if pages is None:
                raise ExtractionError("Die Datei enthält keinen lesbaren Text und es ist keine OCR eingerichtet.")
            extracted.pages = pages
        if extracted.paged and len(extracted.pages) > 1:
            text = "\n\n".join(f"[Seite {i}]\n{p}" for i, p in enumerate(extracted.pages, 1) if p.strip())
        else:
            text = "\n\n".join(p for p in extracted.pages if p.strip())
        if not text.strip():
            raise ExtractionError("In der Datei wurde kein Text gefunden.")
        return text

    def reindex(self, kb_id: str) -> int:
        """Stellt die Datenbank auf das aktuelle Embedding-Modell um und indexiert alles neu. API-Datenbanken nehmen
        den Embedding-Anbieter aus den Einstellungen, lokale behalten ihr lokales Embedding-Modell."""
        kb = self.require(kb_id)
        provider, model = self._engine(kb["indexing"], None, kb)
        self.core.db.x("UPDATE knowledge_bases SET embed_provider = ?, embed_model = ? WHERE id = ?",
                       (provider, model, kb_id))
        return self._schedule_all(kb_id)

    def _schedule_all(self, kb_id: str) -> int:
        db = self._db(kb_id)
        ids = [r["id"] for r in db.q("SELECT id FROM documents")]
        db.x("UPDATE documents SET status = ?, error = ''", (STATUS_WAITING,))
        self.invalidate(kb_id)
        for doc_id in ids:
            try:
                self.schedule(kb_id, doc_id)
            except RuntimeError:  # ohne laufende Ereignisschleife (Skripte): beim nächsten Neuindexieren
                break
        return len(ids)

    async def wait_idle(self) -> None:
        while self._tasks:
            await asyncio.gather(*list(self._tasks), return_exceptions=True)

    # --- Suche ------------------------------------------------------------
    def _vectors(self, kb_id: str) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
        """Normierte Embedding-Matrix mit Abschnitts- und Dokument-IDs (zwischengespeichert)."""
        cached = self._matrix.get(kb_id)
        if cached is None:
            rows = self._db(kb_id).q("SELECT id, doc_id, embedding FROM chunks WHERE embedding IS NOT NULL")
            if rows:
                dims = {len(r["embedding"]) for r in rows}
                if len(dims) > 1:  # gemischte Modelle – nur nach Neuindexierung sauber
                    keep = max(dims, key=lambda d: sum(1 for r in rows if len(r["embedding"]) == d))
                    rows = [r for r in rows if len(r["embedding"]) == keep]
                mat = np.vstack([np.frombuffer(r["embedding"], dtype=np.float32) for r in rows])
                norms = np.linalg.norm(mat, axis=1, keepdims=True)
                mat = mat / np.where(norms == 0, 1, norms)
            else:
                mat = np.zeros((0, 1), dtype=np.float32)
            ids = np.array([r["id"] for r in rows], dtype=np.int64)
            docs = np.array([r["doc_id"] for r in rows], dtype=np.int64)
            cached = (ids, docs, mat)
            self._matrix[kb_id] = cached
        return cached

    def tuning(self, kb: dict) -> Tuning | None:
        """Was die Datenbank aus ihren Testfragen gelernt hat – nur, solange sie dasselbe Embedding-Modell nutzt."""
        engine = (kb["embed_provider"], kb["embed_model"])
        row = self._db(kb["id"]).one("SELECT provider, model, created_at FROM search_tuning WHERE id = 'aktuell' AND active = 1")
        if not row or (row["provider"], row["model"]) != engine:
            self._tuned.pop(kb["id"], None)
            return None
        cached = self._tuned.get(kb["id"])
        if cached is None or cached[0] != row["created_at"]:
            data = self._db(kb["id"]).val("SELECT weights FROM search_tuning WHERE id = 'aktuell'")
            cached = self._tuned[kb["id"]] = (row["created_at"], Tuning.load(engine, bytes(data)))
        return cached[1]

    def vectors(self, kb_id: str) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
        """Abschnitts-Kennungen, Dokument-Kennungen und Vektoren einer Datenbank (für das Training der Suche)."""
        return self._vectors(kb_id)

    def _vocabulary(self, kb_id: str) -> Vocabulary:
        """All words of a database with the number of passages they occur in (kept until its documents change)."""
        cached = self._words.get(kb_id)
        if cached is None:
            db = self._db(kb_id)
            # temporary table: lives in memory only, never reaches the file or the sync
            db.x("CREATE VIRTUAL TABLE IF NOT EXISTS temp.chunk_words USING fts5vocab(main, chunks_fts, row)")
            cached = self._words[kb_id] = Vocabulary({r["term"]: r["doc"] for r in db.q(
                "SELECT term, doc FROM temp.chunk_words")})
        return cached

    def _keyword_ids(self, kb_id: str, match: str, allowed: set[int] | None, limit: int) -> list[int]:
        if not match:
            return []
        sql, params = ("SELECT f.rowid AS id FROM chunks_fts f JOIN chunks c ON c.id = f.rowid "
                       "WHERE chunks_fts MATCH ?"), [match]
        if allowed is not None:
            sql += f" AND c.doc_id IN ({','.join('?' * len(allowed))})"
            params.extend(sorted(allowed))
        return [r["id"] for r in self._db(kb_id).q(sql + " ORDER BY bm25(chunks_fts) LIMIT ?", (*params, limit))]

    @staticmethod
    def highlight_terms(query: str, mode: str = "hybrid") -> list[str]:
        """Begriffe, die die Oberfläche in Treffern hervorhebt."""
        if mode == "exakt":
            phrase = " ".join(query.split()).strip(' "')
            return [phrase] if phrase else []
        return list(dict.fromkeys(tokenize(query)))[:24]

    def _allowed_docs(self, kb_id: str, types: set[str] | None, doc_id: int | None,
                      archive_name: str | None, origin: str | None = None) -> set[int] | None:
        """Dokumente, die zu den Filtern passen. ``None``: kein Filter aktiv."""
        if not types and doc_id is None and not archive_name and not origin:
            return None
        allowed = set()
        for row in self._db(kb_id).q("SELECT id, filename, origin FROM documents"):
            if origin and row["origin"] != origin:
                continue
            if doc_id is not None and row["id"] != doc_id:
                continue
            if types and file_type(row["filename"]) not in types:
                continue
            if archive_name and archive_of(row["filename"]) != archive_name:
                continue
            allowed.add(row["id"])
        return allowed

    async def _query_vector(self, provider: str, model: str, query: str) -> np.ndarray:
        return (await self.question_vectors(provider, model, [query]))[0]

    async def question_vectors(self, provider: str, model: str, questions: list[str]) -> np.ndarray:
        """Vektoren von Suchanfragen, die letzten bleiben im Arbeitsspeicher (dieselbe Frage kostet nur einmal)."""
        missing = [q for q in dict.fromkeys(questions) if (provider, model, q) not in self._asked]
        for start in range(0, len(missing), 32):
            part = missing[start:start + 32]
            vectors = await get_provider(self.core, provider).embed(model, [query_text(model, q) for q in part])
            for question, vector in zip(part, vectors):
                arr = np.asarray(vector, dtype=np.float32)
                self._asked[(provider, model, question)] = arr / (np.linalg.norm(arr) or 1.0)
        out = np.array([self._asked[(provider, model, q)] for q in questions], dtype=np.float32)
        while len(self._asked) > MAX_ASKED:
            self._asked.pop(next(iter(self._asked)))
        return out

    async def search(self, user: dict, query: str, kb_ids: list[str] | None = None, top_k: int = 6, *,
                     mode: str = "hybrid", types: list[str] | None = None, doc_id: int | None = None,
                     archive_name: str | None = None, origin: str | None = None, rerank: bool | str = True,
                     tuning: "bool | dict[str, Tuning]" = True, probe: Callable | None = None) -> dict:
        """Suche über alle für den Nutzer freigegebenen Wissensdatenbanken.

        ``mode``: ``hybrid`` (Bedeutung + Stichwörter), ``stichwort`` (nur Volltext, ohne KI-Anbieter)
        oder ``exakt`` (genau diese Wortfolge). ``types`` filtert nach Dateiart (siehe ``FILE_TYPES``),
        ``doc_id``/``archive_name`` grenzen auf ein Dokument bzw. ein hochgeladenes ZIP ein.
        ``rerank``: die besten Treffer mit dem lokalen Modell aus den Einstellungen nachsortieren (falls eins
        gewählt ist); ``False`` = nie, ein Text = dieses Modell.
        ``tuning``: was eine Datenbank aus ihren Testfragen gelernt hat (suchtraining.py); ``False`` = ohne, ein
        Wörterbuch = diese Anpassungen. ``probe`` bekommt die Merkmale der Kandidaten (für das Training).
        """
        mode = mode if mode in SEARCH_MODES else "hybrid"
        type_filter = {t for t in (types or []) if t in FILE_TYPES} or None
        kbs = [kb for kb in self.list_for(user) if not kb_ids or kb["id"] in kb_ids]
        notes: list[str] = []
        if CLOUD_GUARD.get():  # Antwort läuft über eine Cloud-API: „nur lokal“-Datenbanken bleiben draußen
            notes += [LOCAL_ONLY_NOTE.format(name=kb["name"]) for kb in kbs if is_local(kb)]
            kbs = [kb for kb in kbs if not is_local(kb)]
        query_vectors: dict[tuple[str, str], np.ndarray | None] = {}
        if mode == "hybrid":
            for key in dict.fromkeys((kb["embed_provider"], kb["embed_model"]) for kb in kbs):
                try:
                    query_vectors[key] = await self._query_vector(*key, query)
                except LLMError as exc:
                    query_vectors[key] = None
                    notes.append(f"Vektorsuche nicht verfügbar ({exc}); es wurde nur nach Stichwörtern gesucht.")

        learned = {kb["id"]: tuning.get(kb["id"]) if isinstance(tuning, dict) else self.tuning(kb) for kb in kbs} \
            if tuning and mode == "hybrid" else {}

        # 1. Kandidaten je Datenbank: ähnlichste Vektoren und passende Wörter
        question = Question(query)
        pool = max(POOL, top_k * 3)
        found: dict[tuple[str, int], dict] = {}
        spread: dict[tuple[str, str], list[np.ndarray]] = {}
        for kb in kbs:
            allowed = self._allowed_docs(kb["id"], type_filter, doc_id, archive_name, origin)
            if allowed is not None and not allowed:
                continue
            engine = (kb["embed_provider"], kb["embed_model"])
            qvec = query_vectors.get(engine)
            if qvec is not None and learned.get(kb["id"]):
                qvec = learned[kb["id"]].question(qvec)
            similar: dict[int, float] = {}
            ids, docs, mat = self._vectors(kb["id"]) if mode == "hybrid" else (np.zeros(0, np.int64),) * 3
            if qvec is not None and len(ids) and mat.shape[1] == qvec.shape[0]:
                sims = mat @ qvec
                spread.setdefault(engine, []).append(sims)
                similar = dict(zip(ids.tolist(), sims.tolist()))
                if allowed is not None:
                    keep = np.isin(docs, list(allowed))
                    ids, sims = ids[keep], sims[keep]
                for pos in np.argsort(-sims)[:pool]:
                    found[(kb["id"], int(ids[pos]))] = {"score": float(sims[pos]), "engine": engine}
            if mode == "exakt":
                words = [w.replace('"', "") for w in _words(query)][:32]
                match = f'"{" ".join(words)}"' if words else ""
            else:
                lookup = question.add_source(self._vocabulary(kb["id"]), max(1, self._db(kb["id"]).val(
                    "SELECT count(*) FROM chunks") or 0))
                match = " OR ".join(f'"{w}"' for w in sorted(lookup, key=lambda w: -lookup[w])[:120])
            for rank, chunk_id in enumerate(self._keyword_ids(kb["id"], match, allowed, pool)):
                entry = found.setdefault((kb["id"], chunk_id), {"score": similar.get(chunk_id), "engine": engine})
                entry["rank"] = rank

        # 2. Gemeinsam bewerten – ein guter Treffer zählt gleich viel, egal aus welcher Datenbank er kommt
        rows = self._chunk_rows(found)
        scales = {engine: _scale(np.concatenate(parts)) for engine, parts in spread.items()}
        lexical = question.score(f"{posixpath.splitext(rows[key]['filename'])[0]}\n{rows[key]['text']}" for key in rows)
        ranked = []
        for (key, row), (words_score, real) in zip(rows.items(), lexical):
            entry = found[key]
            if mode == "exakt":
                total, real = -float(entry["rank"]), True
            else:
                similar_by = 0.0
                total = words_score * (HASH_KEYWORD_WEIGHT if entry["engine"][1] == HASH_MODEL else KEYWORD_WEIGHT)
                if entry["score"] is not None:
                    middle, width = scales[entry["engine"]]
                    similar_by = (entry["score"] - middle) / width
                    total += similar_by
                    # Vektortreffer ohne erkennbare Ähnlichkeit und ohne gemeinsames Wort verwerfen
                    if not real and entry["score"] < MIN_SIMILARITY:
                        continue
                elif words_score <= 0:
                    continue
                if probe or (learned.get(key[0]) and learned[key[0]].weights is not None):
                    entry["features"] = (similar_by, words_score, *question.details(row["filename"], row["text"]))
            ranked.append({"key": key, "row": row, "total": total, "score": entry["score"], "keyword": real,
                           "features": entry.get("features")})
        for kb_id, own in learned.items():  # gelernte Reihenfolge innerhalb einer Datenbank
            mine = [item for item in ranked if item["key"][0] == kb_id]
            if own and own.weights is not None and len(mine) > 1:
                totals = own.resort(np.array([m["features"] for m in mine], np.float32),
                                    np.array([m["total"] for m in mine], np.float32))
                for item, value in zip(mine, totals.tolist()):
                    item["total"] = value
        ranked.sort(key=lambda item: -item["total"])
        if probe:
            probe(ranked)

        # 3. Auf Wunsch: das lokale Modell liest die besten Stellen und sortiert sie nach
        reranked = ""
        if mode == "hybrid" and rerank and len(ranked) > 1:
            model = rerank if isinstance(rerank, str) else nachsortieren.chosen_model(self.core)
            if model:
                reranked, note = await nachsortieren.apply(self.core, model, query, ranked)
                if note:
                    notes.append(note)

        kb_by_id = {kb["id"]: kb for kb in kbs}
        hits = []
        for item in ranked[:top_k]:
            kb_id, row = item["key"][0], item["row"]
            hits.append({
                "kb_id": kb_id, "kb_name": kb_by_id[kb_id]["name"], "doc_id": row["doc_id"],
                "title": row["filename"], "page": row["page"], "paged": bool(row["paged"]),
                "chunk_id": row["id"], "text": row["text"],
                "score": None if item["score"] is None else round(max(0.0, min(1.0, item["score"])), 3),
                "keyword": item["keyword"], "type": file_type(row["filename"]),
                "archive": archive_of(row["filename"]), "origin": row["origin"],
                "url": self.source_url(kb_id, row["doc_id"], row["page"], row["id"]),
            })
        terms = self.highlight_terms(query, mode)
        if mode != "exakt":  # auch hervorheben, was über Wortform, Wortteil oder Tippfehler gefunden wurde
            terms = list(dict.fromkeys(terms + question.spelled(h["text"] for h in hits)))[:40]
        return {"hits": hits, "notes": list(dict.fromkeys(notes)), "searched": [kb["name"] for kb in kbs],
                "mode": mode, "terms": terms, "reranked": reranked}

    def _chunk_rows(self, keys: Iterable[tuple[str, int]]) -> dict[tuple[str, int], dict]:
        """Text and document of the candidates, one query per database, in the order of ``keys``."""
        keys = list(keys)
        by_kb: dict[str, list[int]] = {}
        for kb_id, chunk_id in keys:
            by_kb.setdefault(kb_id, []).append(chunk_id)
        rows = {}
        for kb_id, ids in by_kb.items():
            for row in self._db(kb_id).q(
                    "SELECT c.id, c.page, c.text, c.doc_id, d.filename, d.paged, d.origin FROM chunks c "
                    f"JOIN documents d ON d.id = c.doc_id WHERE c.id IN ({','.join('?' * len(ids))})", ids):
                rows[(kb_id, row["id"])] = row
        return {key: rows[key] for key in keys if key in rows}

    def find_documents(self, user: dict, query: str, kb_ids: list[str] | None = None,
                       types: list[str] | None = None, limit: int = 20, origin: str | None = None) -> list[dict]:
        """Dokumente, deren Dateiname (inkl. Pfad im ZIP) alle Suchwörter enthält.

        ``origin="aegis"``: nur von Ægis erstellte Dokumente – dann auch ohne Suchwörter (neueste zuerst)."""
        words = _words(query)
        if not words and origin != ORIGIN_AEGIS:
            return []
        type_filter = {t for t in (types or []) if t in FILE_TYPES} or None
        out = []
        for kb in self.list_for(user):
            if kb_ids and kb["id"] not in kb_ids or blocked(kb):
                continue
            for doc in self.documents(kb["id"]):
                name = doc["filename"].lower()
                if origin and doc.get("origin") != origin:
                    continue
                if all(w in name for w in words) and (not type_filter or file_type(doc["filename"]) in type_filter):
                    out.append({"kb_id": kb["id"], "kb_name": kb["name"], "doc_id": doc["id"],
                                "filename": doc["filename"], "status": doc["status"], "pages": doc["pages"],
                                "paged": bool(doc["paged"]), "size": doc["size"], "type": file_type(doc["filename"]),
                                "archive": archive_of(doc["filename"]), "origin": doc.get("origin", ""),
                                "created_at": doc["created_at"], "source": _source(doc.get("source"))})
                    if len(out) >= limit:
                        return out
        return out

    def find_in_document(self, kb_id: str, doc_id: int, query: str, limit: int = 200) -> list[dict]:
        """Alle Abschnitte eines Dokuments, die die Suchwörter enthalten – nach Seiten sortiert."""
        if CLOUD_GUARD.get() and blocked(self.get(kb_id)):
            return []
        db = self._db(kb_id)
        words = [w.replace('"', "") for w in _words(query)][:16]
        if not words:
            return []
        terms = [f'"{w}"*' if len(w) >= 3 else f'"{w}"' for w in words]
        for joiner in (" AND ", " OR "):  # erst alle Wörter, sonst wenigstens eines
            rows = db.q(
                "SELECT c.id, c.page, c.idx, c.text FROM chunks_fts f JOIN chunks c ON c.id = f.rowid "
                "WHERE chunks_fts MATCH ? AND c.doc_id = ? ORDER BY c.page, c.idx LIMIT ?",
                (joiner.join(terms), doc_id, limit))
            if rows or len(terms) == 1:
                return rows
        return []

    def delete_archive(self, kb_id: str, archive_name: str) -> int:
        """Entfernt alle Dokumente, die aus einem bestimmten ZIP-Archiv stammen."""
        ids = [d["id"] for d in self.documents(kb_id) if archive_of(d["filename"]) == archive_name]
        for doc_id in ids:
            self.delete_document(kb_id, doc_id)
        return len(ids)

    def source_url(self, kb_id: str, doc_id: int, page: int, chunk_id: int | None = None) -> str:
        """Link zur Quellenansicht; mit öffentlicher Adresse auch außerhalb der Oberfläche nutzbar."""
        url = f"{self.core.base_url()}/#/quelle/{quote(kb_id)}/{doc_id}?seite={page}"
        if chunk_id is not None:
            url += f"&abschnitt={chunk_id}"
        return url

    def close(self) -> None:
        for task in list(self._tasks):
            task.cancel()
        for db in self._dbs.values():
            db.close()
        self._dbs.clear()
