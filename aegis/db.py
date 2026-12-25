"""SQLCipher-Datenbankzugriff. Jede Datenbankdatei ist mit AES-256 verschlüsselt."""
from __future__ import annotations

import threading
import time
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Iterable, Iterator

import sqlcipher3


class DatabaseError(Exception):
    pass


def now() -> float:
    return time.time()


class Database:
    """Dünne, threadsichere Hülle um eine SQLCipher-Verbindung.

    Der Schlüssel wird als roher 256-Bit-Schlüssel übergeben (kein Passwort-KDF
    nötig, weil er bereits per HKDF aus dem Hauptschlüssel abgeleitet wurde).
    SQLCipher 4 verschlüsselt jede Seite mit AES-256-CBC und sichert sie per
    HMAC-SHA512 gegen Manipulation.
    """

    def __init__(self, path: Path, key: bytes, schema: str | None = None):
        if len(key) != 32:
            raise DatabaseError("Datenbankschlüssel muss 256 Bit lang sein.")
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._depth = 0
        self._conn = sqlcipher3.connect(str(self.path), check_same_thread=False, isolation_level=None)
        self._conn.row_factory = sqlcipher3.Row
        self._conn.execute(f"PRAGMA key = \"x'{key.hex()}'\"")
        try:
            self._conn.execute("SELECT count(*) FROM sqlite_master").fetchone()
        except sqlcipher3.DatabaseError as exc:
            self._conn.close()
            raise DatabaseError(
                f"Datenbank {self.path.name} lässt sich nicht entschlüsseln – falscher Hauptschlüssel?"
            ) from exc
        self._conn.execute("PRAGMA foreign_keys = ON")
        self._conn.execute("PRAGMA journal_mode = WAL")
        self._conn.execute("PRAGMA synchronous = NORMAL")
        if schema:
            with self._lock:
                self._conn.executescript(schema)

    # --- Abfragen ---------------------------------------------------------
    def q(self, sql: str, params: Iterable[Any] = ()) -> list[dict]:
        with self._lock:
            return [dict(r) for r in self._conn.execute(sql, tuple(params)).fetchall()]

    def one(self, sql: str, params: Iterable[Any] = ()) -> dict | None:
        with self._lock:
            row = self._conn.execute(sql, tuple(params)).fetchone()
            return dict(row) if row else None

    def val(self, sql: str, params: Iterable[Any] = ()) -> Any:
        with self._lock:
            row = self._conn.execute(sql, tuple(params)).fetchone()
            return row[0] if row else None

    def x(self, sql: str, params: Iterable[Any] = ()) -> int:
        """Führt eine Schreiboperation aus und liefert ``lastrowid``."""
        with self._lock:
            cur = self._conn.execute(sql, tuple(params))
            return cur.lastrowid

    def many(self, sql: str, rows: Iterable[Iterable[Any]]) -> None:
        with self._lock:
            self._conn.executemany(sql, rows)

    @contextmanager
    def tx(self) -> Iterator["Database"]:
        """Transaktion; verschachtelte Aufrufe laufen in der äußeren mit."""
        with self._lock:
            outer = self._depth == 0
            if outer:
                self._conn.execute("BEGIN IMMEDIATE")
            self._depth += 1
            try:
                yield self
            except BaseException:
                self._depth -= 1
                if outer:
                    self._conn.execute("ROLLBACK")
                raise
            else:
                self._depth -= 1
                if outer:
                    self._conn.execute("COMMIT")

    def cipher_info(self) -> dict:
        with self._lock:
            version = self._conn.execute("PRAGMA cipher_version").fetchone()[0]
            settings = [r[0] for r in self._conn.execute("PRAGMA cipher_settings").fetchall()]
        return {"cipher": "AES-256-CBC + HMAC-SHA512", "sqlcipher": version, "settings": settings}

    def export_to(self, path: Path, key: bytes) -> None:
        """Schreibt eine vollständige Kopie in eine neue Datei mit einem anderen 256-Bit-Schlüssel
        (``sqlcipher_export``). Die Kopie ist von Anfang an verschlüsselt, nichts liegt im Klartext auf der Platte."""
        if len(key) != 32:
            raise DatabaseError("Datenbankschlüssel muss 256 Bit lang sein.")
        path = Path(path)
        if path.exists():
            raise DatabaseError(f"{path.name} gibt es schon.")
        with self._lock:
            self._conn.execute(f"ATTACH DATABASE ? AS export KEY \"x'{key.hex()}'\"", (str(path),))
            try:
                # one read transaction around the whole copy: other connections may write meanwhile, the copy stays consistent
                self._conn.execute("BEGIN")
                try:
                    self._conn.execute("SELECT count(*) FROM main.sqlite_master").fetchone()
                    self._conn.execute("SELECT sqlcipher_export('export')")
                    self._conn.execute("COMMIT")
                except BaseException:
                    if self._conn.in_transaction:
                        self._conn.execute("ROLLBACK")
                    raise
            finally:
                self._conn.execute("DETACH DATABASE export")

    def close(self) -> None:
        with self._lock:
            try:
                self._conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
            except sqlcipher3.Error:
                pass
            self._conn.close()


MAIN_SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
    id INTEGER PRIMARY KEY,
    email TEXT NOT NULL UNIQUE COLLATE NOCASE,
    name TEXT NOT NULL,
    password_hash TEXT NOT NULL,
    role TEXT NOT NULL DEFAULT 'mitarbeiter',
    department TEXT NOT NULL DEFAULT '',
    active INTEGER NOT NULL DEFAULT 1,
    telegram_chat_id TEXT,
    telegram_username TEXT,
    created_at REAL NOT NULL,
    last_login_at REAL
);
CREATE TABLE IF NOT EXISTS sessions (
    token_hash TEXT PRIMARY KEY,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    created_at REAL NOT NULL,
    expires_at REAL NOT NULL,
    ip TEXT,
    user_agent TEXT
);
CREATE TABLE IF NOT EXISTS login_attempts (
    key TEXT NOT NULL,
    ts REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_login_attempts ON login_attempts(key, ts);
CREATE TABLE IF NOT EXISTS settings (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL,
    updated_at REAL NOT NULL,
    updated_by INTEGER
);
CREATE TABLE IF NOT EXISTS knowledge_bases (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    description TEXT NOT NULL DEFAULT '',
    icon TEXT NOT NULL DEFAULT 'book',
    roles TEXT NOT NULL DEFAULT '["admin","manager","mitarbeiter"]',
    embed_provider TEXT NOT NULL,
    embed_model TEXT NOT NULL,
    created_by INTEGER,
    created_at REAL NOT NULL,
    persons TEXT NOT NULL DEFAULT '[]',
    keywords TEXT NOT NULL DEFAULT '[]',
    scope TEXT NOT NULL DEFAULT 'auto',
    auto_file INTEGER NOT NULL DEFAULT 1,
    indexing TEXT NOT NULL DEFAULT 'api'
);
CREATE TABLE IF NOT EXISTS conversations (
    id TEXT PRIMARY KEY,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    title TEXT NOT NULL DEFAULT 'Neuer Chat',
    channel TEXT NOT NULL DEFAULT 'web',
    created_at REAL NOT NULL,
    updated_at REAL NOT NULL,
    kb_focus TEXT NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS idx_conv_user ON conversations(user_id, updated_at);
CREATE TABLE IF NOT EXISTS messages (
    id INTEGER PRIMARY KEY,
    conversation_id TEXT NOT NULL REFERENCES conversations(id) ON DELETE CASCADE,
    role TEXT NOT NULL,
    content TEXT NOT NULL,
    meta TEXT NOT NULL DEFAULT '{}',
    created_at REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_msg_conv ON messages(conversation_id, id);
CREATE TABLE IF NOT EXISTS todos (
    id INTEGER PRIMARY KEY,
    title TEXT NOT NULL,
    description TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL DEFAULT 'offen',
    priority TEXT NOT NULL DEFAULT 'normal',
    due_date TEXT,
    creator_id INTEGER NOT NULL REFERENCES users(id),
    assignee_id INTEGER REFERENCES users(id),
    created_at REAL NOT NULL,
    updated_at REAL NOT NULL,
    completed_at REAL
);
CREATE TABLE IF NOT EXISTS todo_comments (
    id INTEGER PRIMARY KEY,
    todo_id INTEGER NOT NULL REFERENCES todos(id) ON DELETE CASCADE,
    user_id INTEGER NOT NULL REFERENCES users(id),
    text TEXT NOT NULL,
    created_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS skills (
    id INTEGER PRIMARY KEY,
    slug TEXT NOT NULL UNIQUE,
    name TEXT NOT NULL,
    description TEXT NOT NULL,
    instructions TEXT NOT NULL,
    icon TEXT NOT NULL DEFAULT 'spark',
    enabled INTEGER NOT NULL DEFAULT 1,
    builtin INTEGER NOT NULL DEFAULT 0,
    created_at REAL NOT NULL,
    kind TEXT NOT NULL DEFAULT '',
    config TEXT NOT NULL DEFAULT '',
    extra TEXT NOT NULL DEFAULT '',
    updated_at REAL NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS notes (
    id INTEGER PRIMARY KEY,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    title TEXT NOT NULL,
    content TEXT NOT NULL,
    created_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS files (
    id TEXT PRIMARY KEY,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    name TEXT NOT NULL,
    mime TEXT NOT NULL,
    content BLOB NOT NULL,
    created_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS file_drops (
    id TEXT PRIMARY KEY,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    file_id TEXT NOT NULL REFERENCES files(id) ON DELETE CASCADE,
    name TEXT NOT NULL,
    subfolder TEXT NOT NULL DEFAULT '',
    created_at REAL NOT NULL,
    delivered_at REAL,
    dismissed_at REAL,
    path TEXT NOT NULL DEFAULT '',
    device TEXT NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS idx_file_drops_user ON file_drops(user_id, delivered_at);
CREATE TABLE IF NOT EXISTS reminders (
    id INTEGER PRIMARY KEY,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    text TEXT NOT NULL,
    due_at REAL NOT NULL,
    sent INTEGER NOT NULL DEFAULT 0,
    created_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS memories (
    id INTEGER PRIMARY KEY,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    text TEXT NOT NULL,
    created_at REAL NOT NULL
);
-- Knowledge graph (aegis/netz): people, places, topics and companies from the conversations, with facts and links. Text ids
-- built from user and name, so two coupled devices that learn the same thing end up with the same row.
CREATE TABLE IF NOT EXISTS netz_knoten (
    id TEXT PRIMARY KEY,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    kind TEXT NOT NULL,
    name TEXT NOT NULL,
    aliases TEXT NOT NULL DEFAULT '[]',
    summary TEXT NOT NULL DEFAULT '',
    privat INTEGER NOT NULL DEFAULT 0,
    status TEXT NOT NULL DEFAULT 'aktiv',
    origin TEXT NOT NULL DEFAULT 'ki',
    mentions INTEGER NOT NULL DEFAULT 0,
    created_at REAL NOT NULL,
    updated_at REAL NOT NULL,
    last_seen REAL
);
CREATE INDEX IF NOT EXISTS idx_netz_knoten ON netz_knoten(user_id, status);
CREATE TABLE IF NOT EXISTS netz_fakten (
    id TEXT PRIMARY KEY,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    node_id TEXT NOT NULL REFERENCES netz_knoten(id) ON DELETE CASCADE,
    text TEXT NOT NULL,
    privat INTEGER NOT NULL DEFAULT 0,
    origin TEXT NOT NULL DEFAULT 'ki',
    conversation_id TEXT NOT NULL DEFAULT '',
    created_at REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_netz_fakten ON netz_fakten(user_id, node_id);
CREATE TABLE IF NOT EXISTS netz_kanten (
    id TEXT PRIMARY KEY,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    a TEXT NOT NULL REFERENCES netz_knoten(id) ON DELETE CASCADE,
    b TEXT NOT NULL REFERENCES netz_knoten(id) ON DELETE CASCADE,
    label TEXT NOT NULL DEFAULT '',
    privat INTEGER NOT NULL DEFAULT 0,
    origin TEXT NOT NULL DEFAULT 'ki',
    created_at REAL NOT NULL,
    quelle TEXT NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS idx_netz_kanten ON netz_kanten(user_id);
CREATE TABLE IF NOT EXISTS netz_quellen (
    id TEXT PRIMARY KEY,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    node_id TEXT NOT NULL REFERENCES netz_knoten(id) ON DELETE CASCADE,
    conversation_id TEXT NOT NULL REFERENCES conversations(id) ON DELETE CASCADE,
    created_at REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_netz_quellen ON netz_quellen(user_id, conversation_id);
-- How far each conversation has been read (time of the last message, because message numbers differ between devices)
CREATE TABLE IF NOT EXISTS netz_stand (
    conversation_id TEXT PRIMARY KEY REFERENCES conversations(id) ON DELETE CASCADE,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    bis REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS netz_prefs (
    user_id INTEGER PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE,
    auto INTEGER NOT NULL DEFAULT 1,
    seit REAL NOT NULL,
    nachholen INTEGER NOT NULL DEFAULT 0,
    updated_at REAL NOT NULL,
    whatsapp INTEGER NOT NULL DEFAULT 0,
    wa_lauf INTEGER NOT NULL DEFAULT 0,
    wa_offen INTEGER NOT NULL DEFAULT 0,
    aufnahmen INTEGER NOT NULL DEFAULT 1,  -- read recordings (aegis/netz/aufnahmen.py, 0.167.0)
    rec_alle INTEGER NOT NULL DEFAULT 0    -- also those older than 30 days
);
-- Which WhatsApp chat an entry comes from, and how far each chat has been read (aegis/netz/whatsapp.py). The reading
-- position holds message numbers of this database and is not synced.
CREATE TABLE IF NOT EXISTS netz_wa_quellen (
    id TEXT PRIMARY KEY,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    node_id TEXT NOT NULL REFERENCES netz_knoten(id) ON DELETE CASCADE,
    chat_id TEXT NOT NULL REFERENCES social_chats(id) ON DELETE CASCADE,
    created_at REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_netz_wa_quellen ON netz_wa_quellen(user_id, chat_id);
CREATE TABLE IF NOT EXISTS netz_wa_stand (
    chat_id TEXT PRIMARY KEY REFERENCES social_chats(id) ON DELETE CASCADE,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    fertig INTEGER NOT NULL DEFAULT 0,
    grenze INTEGER NOT NULL DEFAULT 0,
    ts REAL NOT NULL DEFAULT 0,
    msg INTEGER NOT NULL DEFAULT 0
);
-- Which recording an entry comes from, and up to which line of its transcript each recording has been read
CREATE TABLE IF NOT EXISTS netz_rec_quellen (
    id TEXT PRIMARY KEY,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    node_id TEXT NOT NULL REFERENCES netz_knoten(id) ON DELETE CASCADE,
    recording_id TEXT NOT NULL REFERENCES recordings(id) ON DELETE CASCADE,
    created_at REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_netz_rec_quellen ON netz_rec_quellen(user_id, recording_id);
CREATE TABLE IF NOT EXISTS netz_rec_stand (
    recording_id TEXT PRIMARY KEY REFERENCES recordings(id) ON DELETE CASCADE,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    bis INTEGER NOT NULL DEFAULT 0,
    fertig INTEGER NOT NULL DEFAULT 0
);
-- Christmas (aegis/weihnachten): opened doors of the advent calendar, gift ideas for people in the knowledge net, and
-- greetings the Telegram bot delivers (now or at a chosen time).
CREATE TABLE IF NOT EXISTS advent_doors (
    id TEXT PRIMARY KEY,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    year INTEGER NOT NULL,
    door INTEGER NOT NULL,
    opened_at REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_advent_doors ON advent_doors(user_id, year);
CREATE TABLE IF NOT EXISTS gift_ideas (
    id TEXT PRIMARY KEY,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    node_id TEXT NOT NULL REFERENCES netz_knoten(id) ON DELETE CASCADE,
    title TEXT NOT NULL,
    why TEXT NOT NULL DEFAULT '',
    occasion TEXT NOT NULL DEFAULT 'weihnachten',
    price_from INTEGER NOT NULL DEFAULT 0,
    price_to INTEGER NOT NULL DEFAULT 0,
    facts TEXT NOT NULL DEFAULT '[]',
    privat INTEGER NOT NULL DEFAULT 0,
    status TEXT NOT NULL DEFAULT 'idee',
    created_at REAL NOT NULL,
    updated_at REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_gift_ideas ON gift_ideas(user_id, node_id);
CREATE TABLE IF NOT EXISTS greetings (
    id TEXT PRIMARY KEY,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    recipient_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    name TEXT NOT NULL DEFAULT '',
    text TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'geplant',
    send_at REAL NOT NULL,
    sent_at REAL,
    error TEXT NOT NULL DEFAULT '',
    created_at REAL NOT NULL,
    updated_at REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_greetings ON greetings(status, send_at);
-- Plaud recordings (aegis/plaud): the connection (its sign-in stays on the device in vault_local), transcripts and tasks.
CREATE TABLE IF NOT EXISTS plaud_accounts (
    id TEXT PRIMARY KEY,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    host TEXT NOT NULL DEFAULT '',
    label TEXT NOT NULL DEFAULT '',
    last_run REAL,
    state TEXT NOT NULL DEFAULT '{}',
    created_at REAL NOT NULL,
    updated_at REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_plaud_accounts ON plaud_accounts(user_id);
CREATE TABLE IF NOT EXISTS recordings (
    id TEXT PRIMARY KEY,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    plaud_id TEXT NOT NULL,
    title TEXT NOT NULL DEFAULT '',
    started_at REAL,
    seconds INTEGER NOT NULL DEFAULT 0,
    version TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL DEFAULT 'wartet',
    segments TEXT NOT NULL DEFAULT '[]',
    body TEXT NOT NULL DEFAULT '',
    summary TEXT NOT NULL DEFAULT '',
    summary_by TEXT NOT NULL DEFAULT '',
    short TEXT NOT NULL DEFAULT '',
    marks TEXT NOT NULL DEFAULT '[]',
    analysed INTEGER NOT NULL DEFAULT 0,
    analysed_by TEXT NOT NULL DEFAULT '',
    kind TEXT NOT NULL DEFAULT '',        -- todo, anruf, besprechung, notiz; '' = not looked at yet (0.165.0)
    kind_by TEXT NOT NULL DEFAULT '',     -- 'nutzer' once the user has decided
    kind_why TEXT NOT NULL DEFAULT '',
    report TEXT NOT NULL DEFAULT '{}',    -- call note, minutes or note: {"worum", "mit", "teile"}
    topic_id TEXT NOT NULL DEFAULT '',    -- the folder it is in (recording_topics, 0.166.0)
    topic_by TEXT NOT NULL DEFAULT '',    -- 'nutzer' once the user has decided, also for "no topic"
    sorted INTEGER NOT NULL DEFAULT 0,    -- already looked at when topics were formed
    seen INTEGER NOT NULL DEFAULT 0,
    again INTEGER NOT NULL DEFAULT 0,
    tries INTEGER NOT NULL DEFAULT 0,
    next_try REAL NOT NULL DEFAULT 0,
    created_at REAL NOT NULL,
    updated_at REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_recordings ON recordings(user_id, started_at);
CREATE TABLE IF NOT EXISTS recording_tasks (
    id TEXT PRIMARY KEY,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    recording_id TEXT NOT NULL REFERENCES recordings(id) ON DELETE CASCADE,
    title TEXT NOT NULL,
    person TEXT NOT NULL DEFAULT '',
    due_date TEXT,
    at_ms INTEGER NOT NULL DEFAULT 0,
    quote TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL DEFAULT 'offen',
    todo_id INTEGER REFERENCES todos(id) ON DELETE SET NULL,
    mine INTEGER NOT NULL DEFAULT 0,      -- the user's own task, not somebody else's
    auto INTEGER NOT NULL DEFAULT 0,      -- Ægis put it on the board by itself
    created_at REAL NOT NULL,
    updated_at REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_recording_tasks ON recording_tasks(user_id, status);
CREATE TABLE IF NOT EXISTS recording_topics (
    id TEXT PRIMARY KEY,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    name TEXT NOT NULL,
    about TEXT NOT NULL DEFAULT '',
    made_by TEXT NOT NULL DEFAULT '',     -- 'aegis' or 'nutzer'
    overview TEXT NOT NULL DEFAULT '{}',  -- {"stand", "aeste", "offen", "schritte"}
    fresh INTEGER NOT NULL DEFAULT 0,     -- 0 = recordings came or went since the thoughts were put in order
    created_at REAL NOT NULL,
    updated_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS attachments (
    id TEXT PRIMARY KEY,
    conversation_id TEXT NOT NULL REFERENCES conversations(id) ON DELETE CASCADE,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    name TEXT NOT NULL,
    text TEXT NOT NULL,
    created_at REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_attachments_conv ON attachments(conversation_id);
CREATE TABLE IF NOT EXISTS schedules (
    id INTEGER PRIMARY KEY,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    title TEXT NOT NULL,
    prompt TEXT NOT NULL,
    rhythm TEXT NOT NULL,
    time TEXT NOT NULL DEFAULT '08:00',
    weekday INTEGER,
    day INTEGER,
    run_date TEXT,
    next_run REAL,
    last_run REAL,
    last_status TEXT NOT NULL DEFAULT '',
    conversation_id TEXT,
    enabled INTEGER NOT NULL DEFAULT 1,
    created_at REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_schedules_due ON schedules(enabled, next_run);
CREATE TABLE IF NOT EXISTS notifications (
    id INTEGER PRIMARY KEY,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    text TEXT NOT NULL,
    link TEXT NOT NULL DEFAULT '',
    read INTEGER NOT NULL DEFAULT 0,
    created_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS push_subscriptions (
    id INTEGER PRIMARY KEY,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    endpoint TEXT NOT NULL UNIQUE,
    p256dh TEXT NOT NULL,
    auth TEXT NOT NULL,
    label TEXT NOT NULL DEFAULT '',
    failures INTEGER NOT NULL DEFAULT 0,
    created_at REAL NOT NULL,
    last_ok_at REAL
);
CREATE INDEX IF NOT EXISTS idx_push_user ON push_subscriptions(user_id);
CREATE TABLE IF NOT EXISTS telegram_links (
    code TEXT PRIMARY KEY,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    expires_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS osint_cases (
    id TEXT PRIMARY KEY,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    kind TEXT NOT NULL,
    target TEXT NOT NULL,
    purpose TEXT NOT NULL,
    purpose_note TEXT NOT NULL DEFAULT '',
    options TEXT NOT NULL DEFAULT '{}',
    status TEXT NOT NULL DEFAULT 'laeuft',
    score INTEGER,
    risk TEXT NOT NULL DEFAULT '',
    summary TEXT NOT NULL DEFAULT '',
    result TEXT NOT NULL DEFAULT '{}',
    channel TEXT NOT NULL DEFAULT 'web',
    created_at REAL NOT NULL,
    finished_at REAL,
    expires_at REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_osint_cases_user ON osint_cases(user_id, created_at);
CREATE TABLE IF NOT EXISTS osint_requests (
    id INTEGER PRIMARY KEY,
    case_id TEXT,
    user_id INTEGER,
    ts REAL NOT NULL,
    source TEXT NOT NULL,
    url TEXT NOT NULL,
    status INTEGER,
    ms INTEGER,
    error TEXT NOT NULL DEFAULT '',
    cached INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS idx_osint_requests_case ON osint_requests(case_id);
CREATE TABLE IF NOT EXISTS osint_dossiers (
    id TEXT PRIMARY KEY,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    title TEXT NOT NULL,
    description TEXT NOT NULL DEFAULT '',
    created_at REAL NOT NULL,
    updated_at REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_osint_dossiers_user ON osint_dossiers(user_id, updated_at);
CREATE TABLE IF NOT EXISTS osint_dossier_items (
    id INTEGER PRIMARY KEY,
    dossier_id TEXT NOT NULL REFERENCES osint_dossiers(id) ON DELETE CASCADE,
    kind TEXT NOT NULL,
    author TEXT NOT NULL DEFAULT 'nutzer',
    user_id INTEGER,
    case_id TEXT,
    title TEXT NOT NULL DEFAULT '',
    content TEXT NOT NULL DEFAULT '',
    url TEXT NOT NULL DEFAULT '',
    data TEXT NOT NULL DEFAULT '{}',
    created_at REAL NOT NULL,
    updated_at REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_osint_dossier_items ON osint_dossier_items(dossier_id, created_at);
CREATE TABLE IF NOT EXISTS osint_dossier_files (
    id TEXT PRIMARY KEY,
    dossier_id TEXT NOT NULL REFERENCES osint_dossiers(id) ON DELETE CASCADE,
    item_id INTEGER REFERENCES osint_dossier_items(id) ON DELETE CASCADE,
    name TEXT NOT NULL,
    mime TEXT NOT NULL,
    size INTEGER NOT NULL,
    content BLOB NOT NULL,
    preview BLOB,
    created_at REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_osint_dossier_files ON osint_dossier_files(dossier_id);
CREATE TABLE IF NOT EXISTS sanction_entries (
    id INTEGER PRIMARY KEY,
    list TEXT NOT NULL,
    ref TEXT NOT NULL,
    kind TEXT NOT NULL,
    name TEXT NOT NULL,
    aliases TEXT NOT NULL DEFAULT '[]',
    programme TEXT NOT NULL DEFAULT '',
    countries TEXT NOT NULL DEFAULT '',
    birth TEXT NOT NULL DEFAULT '',
    listed_on TEXT NOT NULL DEFAULT '',
    url TEXT NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS idx_sanction_entries_list ON sanction_entries(list);
CREATE TABLE IF NOT EXISTS sanction_lists (
    list TEXT PRIMARY KEY,
    entries INTEGER NOT NULL DEFAULT 0,
    fetched_at REAL,
    source_date TEXT NOT NULL DEFAULT '',
    error TEXT NOT NULL DEFAULT ''
);
CREATE TABLE IF NOT EXISTS social_contacts (
    id TEXT PRIMARY KEY,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    name TEXT NOT NULL,
    aliases TEXT NOT NULL DEFAULT '[]',
    relation TEXT NOT NULL DEFAULT 'sonstige',
    relation_note TEXT NOT NULL DEFAULT '',
    phone TEXT NOT NULL DEFAULT '',
    target_days INTEGER,
    notes TEXT NOT NULL DEFAULT '',
    analysis TEXT NOT NULL DEFAULT '{}',
    analysis_at REAL,
    created_at REAL NOT NULL,
    updated_at REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_social_contacts_user ON social_contacts(user_id);
CREATE TABLE IF NOT EXISTS kb_contacts (
    id TEXT PRIMARY KEY,
    kb_id TEXT NOT NULL REFERENCES knowledge_bases(id) ON DELETE CASCADE,
    contact_id TEXT NOT NULL REFERENCES social_contacts(id) ON DELETE CASCADE,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    created_at REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_kb_contacts_user ON kb_contacts(user_id);
CREATE TABLE IF NOT EXISTS social_chats (
    id TEXT PRIMARY KEY,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    contact_id TEXT REFERENCES social_contacts(id) ON DELETE CASCADE,
    title TEXT NOT NULL,
    kind TEXT NOT NULL DEFAULT 'einzel',
    platform TEXT NOT NULL DEFAULT '',
    me_name TEXT NOT NULL DEFAULT '',
    source_name TEXT NOT NULL DEFAULT '',
    message_count INTEGER NOT NULL DEFAULT 0,
    first_ts REAL,
    last_ts REAL,
    media TEXT NOT NULL DEFAULT '{}',
    imported_at REAL NOT NULL,
    updated_at REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_social_chats_user ON social_chats(user_id);
CREATE TABLE IF NOT EXISTS social_messages (
    id INTEGER PRIMARY KEY,
    chat_id TEXT NOT NULL REFERENCES social_chats(id) ON DELETE CASCADE,
    ts REAL NOT NULL,
    sender TEXT NOT NULL,
    is_me INTEGER NOT NULL DEFAULT 0,
    kind TEXT NOT NULL DEFAULT 'text',
    text TEXT NOT NULL DEFAULT '',
    media_name TEXT NOT NULL DEFAULT '',
    transcript TEXT NOT NULL DEFAULT '',
    vision TEXT NOT NULL DEFAULT '',
    edited INTEGER NOT NULL DEFAULT 0,
    digest TEXT NOT NULL
);
CREATE UNIQUE INDEX IF NOT EXISTS idx_social_messages_digest ON social_messages(chat_id, digest);
CREATE INDEX IF NOT EXISTS idx_social_messages_chat ON social_messages(chat_id, ts);
CREATE TABLE IF NOT EXISTS social_media (
    message_id INTEGER PRIMARY KEY REFERENCES social_messages(id) ON DELETE CASCADE,
    chat_id TEXT NOT NULL REFERENCES social_chats(id) ON DELETE CASCADE,
    mime TEXT NOT NULL,
    preview BLOB NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_social_media_chat ON social_media(chat_id);
CREATE TABLE IF NOT EXISTS social_profiles (
    user_id INTEGER PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE,
    me_names TEXT NOT NULL DEFAULT '[]',
    analysis TEXT NOT NULL DEFAULT '{}',
    analysis_at REAL,
    updated_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS social_drafts (
    id INTEGER PRIMARY KEY,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    contact_id TEXT NOT NULL REFERENCES social_contacts(id) ON DELETE CASCADE,
    instruction TEXT NOT NULL DEFAULT '',
    incoming TEXT NOT NULL DEFAULT '',
    variants TEXT NOT NULL DEFAULT '[]',
    status TEXT NOT NULL DEFAULT 'entwurf',
    final_text TEXT NOT NULL DEFAULT '',
    author TEXT NOT NULL DEFAULT 'nutzer',
    created_at REAL NOT NULL,
    decided_at REAL
);
CREATE INDEX IF NOT EXISTS idx_social_drafts_contact ON social_drafts(contact_id, created_at);
-- E-Mails lokal abrufen (aegis/mail): Quellen je Rechner, Mails, erkannte Rechnungen und Aufgaben. Privat je Nutzer.
CREATE TABLE IF NOT EXISTS mail_sources (
    id TEXT PRIMARY KEY,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    kind TEXT NOT NULL,
    path TEXT NOT NULL DEFAULT '',
    label TEXT NOT NULL DEFAULT '',
    host TEXT NOT NULL DEFAULT '',
    enabled INTEGER NOT NULL DEFAULT 1,
    interval_min INTEGER NOT NULL DEFAULT 10,
    options TEXT NOT NULL DEFAULT '{}',
    state TEXT NOT NULL DEFAULT '{}',
    last_run REAL,
    created_at REAL NOT NULL,
    updated_at REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_mail_sources_user ON mail_sources(user_id);
CREATE TABLE IF NOT EXISTS mail_messages (
    id TEXT PRIMARY KEY,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    source_id TEXT NOT NULL DEFAULT '',
    msg_key TEXT NOT NULL,
    message_id TEXT NOT NULL DEFAULT '',
    folder TEXT NOT NULL DEFAULT '',
    account TEXT NOT NULL DEFAULT '',
    from_name TEXT NOT NULL DEFAULT '',
    from_addr TEXT NOT NULL DEFAULT '',
    to_addrs TEXT NOT NULL DEFAULT '[]',
    cc_addrs TEXT NOT NULL DEFAULT '[]',
    subject TEXT NOT NULL DEFAULT '',
    ts REAL,
    body TEXT NOT NULL DEFAULT '',
    attachments TEXT NOT NULL DEFAULT '[]',
    attachment_text TEXT NOT NULL DEFAULT '',
    bulk INTEGER NOT NULL DEFAULT 0,
    origin TEXT NOT NULL DEFAULT '{}',
    host TEXT NOT NULL DEFAULT '',
    category TEXT NOT NULL DEFAULT 'neu',
    summary TEXT NOT NULL DEFAULT '',
    processed_by TEXT NOT NULL DEFAULT '',
    processed_at REAL,
    manual INTEGER NOT NULL DEFAULT 0,
    seen INTEGER NOT NULL DEFAULT 0,
    reply_to TEXT NOT NULL DEFAULT '',
    refs TEXT NOT NULL DEFAULT '',
    created_at REAL NOT NULL
);
CREATE UNIQUE INDEX IF NOT EXISTS idx_mail_messages_key ON mail_messages(user_id, msg_key);
CREATE INDEX IF NOT EXISTS idx_mail_messages_ts ON mail_messages(user_id, ts);
CREATE INDEX IF NOT EXISTS idx_mail_messages_cat ON mail_messages(user_id, category);
CREATE TABLE IF NOT EXISTS mail_invoices (
    id TEXT PRIMARY KEY,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    mail_id TEXT NOT NULL REFERENCES mail_messages(id) ON DELETE CASCADE,
    issuer TEXT NOT NULL DEFAULT '',
    number TEXT NOT NULL DEFAULT '',
    amount REAL,
    currency TEXT NOT NULL DEFAULT 'EUR',
    invoice_date TEXT,
    due_date TEXT,
    iban TEXT NOT NULL DEFAULT '',
    kind TEXT NOT NULL DEFAULT 'rechnung',
    status TEXT NOT NULL DEFAULT 'offen',
    paid_at REAL,
    note TEXT NOT NULL DEFAULT '',
    created_at REAL NOT NULL,
    updated_at REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_mail_invoices_user ON mail_invoices(user_id, status);
CREATE TABLE IF NOT EXISTS mail_tasks (
    id TEXT PRIMARY KEY,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    mail_id TEXT NOT NULL REFERENCES mail_messages(id) ON DELETE CASCADE,
    title TEXT NOT NULL,
    detail TEXT NOT NULL DEFAULT '',
    due_date TEXT,
    priority TEXT NOT NULL DEFAULT 'normal',
    status TEXT NOT NULL DEFAULT 'offen',
    todo_id INTEGER REFERENCES todos(id) ON DELETE SET NULL,
    created_at REAL NOT NULL,
    updated_at REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_mail_tasks_user ON mail_tasks(user_id, status);
-- Entwürfe (aegis/mail/entwurf.py): Antworten und neue Mails, von der KI vorformuliert. Ægis sendet nie von selbst –
-- erst nach Freigabe öffnet der Nutzer sie im Mailprogramm (oder sendet sie über das Firmenpostfach).
CREATE TABLE IF NOT EXISTS mail_drafts (
    id TEXT PRIMARY KEY,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    mail_id TEXT REFERENCES mail_messages(id) ON DELETE SET NULL,
    kind TEXT NOT NULL DEFAULT 'antwort',
    from_addr TEXT NOT NULL DEFAULT '',
    to_addrs TEXT NOT NULL DEFAULT '[]',
    cc_addrs TEXT NOT NULL DEFAULT '[]',
    subject TEXT NOT NULL DEFAULT '',
    body TEXT NOT NULL DEFAULT '',
    variants TEXT NOT NULL DEFAULT '[]',
    instruction TEXT NOT NULL DEFAULT '',
    tone TEXT NOT NULL DEFAULT '',
    mode TEXT NOT NULL DEFAULT '',
    provider TEXT NOT NULL DEFAULT '',
    model TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL DEFAULT 'entwurf',
    author TEXT NOT NULL DEFAULT 'nutzer',
    approved_at REAL,
    sent_at REAL,
    sent_via TEXT NOT NULL DEFAULT '',
    created_at REAL NOT NULL,
    updated_at REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_mail_drafts_user ON mail_drafts(user_id, status, updated_at);
CREATE INDEX IF NOT EXISTS idx_mail_drafts_mail ON mail_drafts(mail_id);
CREATE TABLE IF NOT EXISTS mail_prefs (
    user_id INTEGER PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE,
    signature TEXT NOT NULL DEFAULT '',
    tone TEXT NOT NULL DEFAULT '',
    addresses TEXT NOT NULL DEFAULT '[]',
    updated_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS social_sources (
    id TEXT PRIMARY KEY,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    kind TEXT NOT NULL,
    path TEXT NOT NULL DEFAULT '',
    label TEXT NOT NULL DEFAULT '',
    host TEXT NOT NULL DEFAULT '',
    enabled INTEGER NOT NULL DEFAULT 1,
    interval_min INTEGER NOT NULL DEFAULT 5,
    options TEXT NOT NULL DEFAULT '{}',
    state TEXT NOT NULL DEFAULT '{}',
    last_run REAL,
    created_at REAL NOT NULL,
    updated_at REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_social_sources_user ON social_sources(user_id);
CREATE TABLE IF NOT EXISTS social_source_chats (
    id INTEGER PRIMARY KEY,
    source_id TEXT NOT NULL REFERENCES social_sources(id) ON DELETE CASCADE,
    key TEXT NOT NULL,
    title TEXT NOT NULL DEFAULT '',
    kind TEXT NOT NULL DEFAULT 'einzel',
    phone TEXT NOT NULL DEFAULT '',
    selected INTEGER NOT NULL DEFAULT 0,
    relation TEXT NOT NULL DEFAULT 'sonstige',
    chat_id TEXT,
    last_pk INTEGER NOT NULL DEFAULT 0,
    fingerprint TEXT NOT NULL DEFAULT '',
    messages INTEGER NOT NULL DEFAULT 0,
    last_ts REAL,
    error TEXT NOT NULL DEFAULT '',
    updated_at REAL NOT NULL
);
CREATE UNIQUE INDEX IF NOT EXISTS idx_social_source_chats_key ON social_source_chats(source_id, key);
CREATE TABLE IF NOT EXISTS wellbeing_profiles (
    user_id INTEGER PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE,
    consent_at REAL,
    tracking INTEGER NOT NULL DEFAULT 0,
    token_hash TEXT NOT NULL DEFAULT '',
    token_at REAL,
    notify INTEGER NOT NULL DEFAULT 0,
    notified_at REAL,
    updated_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS wellbeing_work (
    id INTEGER PRIMARY KEY,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    start_ts REAL NOT NULL,
    end_ts REAL,
    source TEXT NOT NULL DEFAULT 'iphone',
    created_at REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_wellbeing_work_user ON wellbeing_work(user_id, start_ts);
CREATE TABLE IF NOT EXISTS wellbeing_checkins (
    id INTEGER PRIMARY KEY,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    day TEXT NOT NULL,
    mood INTEGER NOT NULL,
    note TEXT NOT NULL DEFAULT '',
    created_at REAL NOT NULL
);
CREATE UNIQUE INDEX IF NOT EXISTS idx_wellbeing_checkins_day ON wellbeing_checkins(user_id, day);
CREATE TABLE IF NOT EXISTS radar_sources (
    id INTEGER PRIMARY KEY,
    slug TEXT NOT NULL UNIQUE,
    kind TEXT NOT NULL,
    name TEXT NOT NULL,
    provider TEXT NOT NULL DEFAULT '',
    target TEXT NOT NULL,
    config TEXT NOT NULL DEFAULT '{}',
    priority TEXT NOT NULL DEFAULT 'normal',
    interval INTEGER NOT NULL DEFAULT 300,
    enabled INTEGER NOT NULL DEFAULT 1,
    builtin INTEGER NOT NULL DEFAULT 0,
    seeded INTEGER NOT NULL DEFAULT 0,
    cursor TEXT NOT NULL DEFAULT '{}',
    last_ok REAL,
    last_error TEXT NOT NULL DEFAULT '',
    fails INTEGER NOT NULL DEFAULT 0,
    last_item_at REAL,
    created_by INTEGER REFERENCES users(id) ON DELETE SET NULL,
    created_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS radar_items (
    id INTEGER PRIMARY KEY,
    source_id INTEGER NOT NULL REFERENCES radar_sources(id) ON DELETE CASCADE,
    ext_id TEXT NOT NULL,
    kind TEXT NOT NULL,
    priority TEXT NOT NULL DEFAULT 'normal',
    title TEXT NOT NULL,
    summary TEXT NOT NULL DEFAULT '',
    url TEXT NOT NULL DEFAULT '',
    provider TEXT NOT NULL DEFAULT '',
    topic TEXT NOT NULL DEFAULT '',
    first INTEGER NOT NULL DEFAULT 1,
    baseline INTEGER NOT NULL DEFAULT 0,
    meta TEXT NOT NULL DEFAULT '{}',
    published_at REAL,
    found_at REAL NOT NULL,
    UNIQUE(source_id, ext_id)
);
CREATE INDEX IF NOT EXISTS idx_radar_items_found ON radar_items(found_at);
CREATE INDEX IF NOT EXISTS idx_radar_items_topic ON radar_items(topic);
CREATE TABLE IF NOT EXISTS radar_prefs (
    user_id INTEGER PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE,
    notify TEXT NOT NULL DEFAULT 'wichtig',
    seen_at REAL NOT NULL DEFAULT 0,
    updated_at REAL NOT NULL,
    delivery TEXT NOT NULL DEFAULT '',
    digest_time TEXT NOT NULL DEFAULT '',
    compare TEXT NOT NULL DEFAULT '',
    digest_day TEXT NOT NULL DEFAULT ''
);
-- Linke Spalte je Nutzer (aegis/navigation.py): angeheftete Bereiche in Reihenfolge und welche Bereiche der Nutzer
-- beim letzten Speichern schon kannte – neue Werkzeuge erscheinen dann im Shop statt ungefragt in der Spalte.
CREATE TABLE IF NOT EXISTS nav_prefs (
    user_id INTEGER PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE,
    pinned TEXT NOT NULL DEFAULT '[]',
    known TEXT NOT NULL DEFAULT '[]',
    updated_at REAL NOT NULL
);
-- Verbrauch & Kosten (aegis/usage.py): je Tag, Gerät, Anbieter, Modell und Bereich eine Zeile. Die Kennung enthält das
-- Gerät, darum überschreiben sich Mac, PC und Pi beim Abgleich nie gegenseitig.
CREATE TABLE IF NOT EXISTS usage_daily (
    id TEXT PRIMARY KEY,
    day TEXT NOT NULL,
    node TEXT NOT NULL DEFAULT '',
    provider TEXT NOT NULL,
    model TEXT NOT NULL,
    area TEXT NOT NULL DEFAULT 'chat',
    calls INTEGER NOT NULL DEFAULT 0,
    tokens_in INTEGER NOT NULL DEFAULT 0,
    tokens_out INTEGER NOT NULL DEFAULT 0,
    estimated INTEGER NOT NULL DEFAULT 0,
    updated_at REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_usage_daily_day ON usage_daily(day);
-- Startseite zum Selbstgestalten (aegis/dashboard.py): Widgets mit Größe in Reihenfolge, je Nutzer; ``known`` =
-- Katalogstand beim letzten Speichern (neue Widgets erscheinen im Katalog als „Neu“).
CREATE TABLE IF NOT EXISTS start_layouts (
    user_id INTEGER PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE,
    layout TEXT NOT NULL DEFAULT '[]',
    known INTEGER NOT NULL DEFAULT 0,
    updated_at REAL NOT NULL
);
-- Darstellung je Nutzer (aegis/farbwelt.py): gewählte Farbwelt der Oberfläche, gleicht sich auf alle Geräte ab.
CREATE TABLE IF NOT EXISTS ui_prefs (
    user_id INTEGER PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE,
    farbwelt TEXT NOT NULL DEFAULT 'aegis',
    sprache TEXT NOT NULL DEFAULT '',
    winter TEXT NOT NULL DEFAULT 'an',
    updated_at REAL NOT NULL
);
-- 3D-Modelle beliebiger Adressen für die Startseite (aegis/adresse3d.py): je Nutzer die zuletzt gebauten, das
-- jüngste zeigt das Widget „Adresse in 3D“. ``scene`` = Szene aus osint.geo samt Luftbild als Boden.
CREATE TABLE IF NOT EXISTS start_sites (
    id TEXT PRIMARY KEY,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    address TEXT NOT NULL,
    label TEXT NOT NULL DEFAULT '',
    scene TEXT NOT NULL DEFAULT '{}',
    created_at REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_start_sites_user ON start_sites(user_id, created_at);
-- Verkehrskameras (aegis/verkehrskameras.py): je Nutzer die letzten Suchen mit den gefundenen öffentlichen Kameras,
-- der 3D-Szene und der Karte als Boden (``ground`` = JPEG in Base64). Bildadressen bleiben auf dem Server.
CREATE TABLE IF NOT EXISTS traffic_cams (
    id TEXT PRIMARY KEY,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    query TEXT NOT NULL,
    mode TEXT NOT NULL DEFAULT 'umkreis',
    radius_m INTEGER NOT NULL DEFAULT 0,
    others INTEGER NOT NULL DEFAULT 0,
    result TEXT NOT NULL DEFAULT '{}',
    ground TEXT NOT NULL DEFAULT '',
    created_at REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_traffic_cams_user ON traffic_cams(user_id, created_at);
-- Verkehrskameras: gemerkte Kameras (Merkliste, Startseiten-Widget) – mit Bildadresse, unabhängig von der Suche
CREATE TABLE IF NOT EXISTS traffic_cam_favs (
    id TEXT PRIMARY KEY,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    cam_id TEXT NOT NULL,
    cam TEXT NOT NULL DEFAULT '{}',
    label TEXT NOT NULL DEFAULT '',
    created_at REAL NOT NULL
);
CREATE UNIQUE INDEX IF NOT EXISTS idx_traffic_cam_favs_user ON traffic_cam_favs(user_id, cam_id);
-- Terminal: benannte Server für SSH (aegis/terminal/hosts.py) – ohne Passwörter
CREATE TABLE IF NOT EXISTS terminal_hosts (
    id TEXT PRIMARY KEY,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    name TEXT NOT NULL,
    alias TEXT NOT NULL,
    host TEXT NOT NULL,
    port INTEGER NOT NULL DEFAULT 22,
    username TEXT NOT NULL DEFAULT '',
    note TEXT NOT NULL DEFAULT '',
    created_at REAL NOT NULL,
    last_used REAL NOT NULL DEFAULT 0,
    password TEXT NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS idx_terminal_hosts_user ON terminal_hosts(user_id, alias);
CREATE TABLE IF NOT EXISTS radar_marks (
    id INTEGER PRIMARY KEY,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    item_id INTEGER NOT NULL REFERENCES radar_items(id) ON DELETE CASCADE,
    created_at REAL NOT NULL,
    UNIQUE(user_id, item_id)
);
-- KI-Radar-Abendbericht (0.84.0): ein PDF je Person und Tag; das PDF selbst liegt in files
CREATE TABLE IF NOT EXISTS radar_digests (
    id INTEGER PRIMARY KEY,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    file_id TEXT REFERENCES files(id) ON DELETE SET NULL,
    day TEXT NOT NULL,
    origin TEXT NOT NULL DEFAULT 'abend',
    since REAL NOT NULL,
    until REAL NOT NULL,
    items INTEGER NOT NULL DEFAULT 0,
    models INTEGER NOT NULL DEFAULT 0,
    important INTEGER NOT NULL DEFAULT 0,
    images INTEGER NOT NULL DEFAULT 0,
    compare TEXT NOT NULL DEFAULT '',
    headline TEXT NOT NULL DEFAULT '',
    created_at REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_radar_digests_user ON radar_digests(user_id, created_at);
-- Benchmark-Werte, die das Radar in Beiträgen gefunden hat (Vergleichsmodell und neue Modelle), je mit Fundstelle
CREATE TABLE IF NOT EXISTS radar_benchmarks (
    id INTEGER PRIMARY KEY,
    model TEXT NOT NULL,
    bench TEXT NOT NULL,
    label TEXT NOT NULL,
    value REAL NOT NULL,
    unit TEXT NOT NULL DEFAULT '',
    note TEXT NOT NULL DEFAULT '',
    source TEXT NOT NULL DEFAULT '',
    found_at REAL NOT NULL,
    UNIQUE(model, bench)
);
CREATE TABLE IF NOT EXISTS local_models (
    name TEXT PRIMARY KEY,
    source TEXT NOT NULL DEFAULT 'katalog',
    label TEXT NOT NULL DEFAULT '',
    base TEXT NOT NULL DEFAULT '',
    meta TEXT NOT NULL DEFAULT '{}',
    created_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS local_hosts (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    url TEXT NOT NULL DEFAULT '',
    hardware TEXT NOT NULL DEFAULT '{}',
    scan_code TEXT NOT NULL DEFAULT '',
    scan_until REAL NOT NULL DEFAULT 0,
    created_at REAL NOT NULL,
    kind TEXT NOT NULL DEFAULT 'ollama',
    token TEXT NOT NULL DEFAULT ''
);
CREATE TABLE IF NOT EXISTS local_research (
    id TEXT PRIMARY KEY,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    question TEXT NOT NULL,
    scope TEXT NOT NULL DEFAULT 'frei',
    case_id TEXT NOT NULL DEFAULT '',
    model TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL DEFAULT 'wartet',
    budget_seconds INTEGER NOT NULL DEFAULT 3600,
    used_seconds REAL NOT NULL DEFAULT 0,
    phase TEXT NOT NULL DEFAULT '',
    state TEXT NOT NULL DEFAULT '{}',
    report TEXT NOT NULL DEFAULT '',
    error TEXT NOT NULL DEFAULT '',
    channel TEXT NOT NULL DEFAULT 'web',
    created_at REAL NOT NULL,
    started_at REAL,
    finished_at REAL
);
CREATE INDEX IF NOT EXISTS idx_local_research_user ON local_research(user_id, created_at);
CREATE TABLE IF NOT EXISTS key_checks (
    key TEXT PRIMARY KEY,
    ok INTEGER,
    message TEXT NOT NULL DEFAULT '',
    fingerprint TEXT NOT NULL DEFAULT '',
    checked_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS ft_datasets (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    kind TEXT NOT NULL DEFAULT 'richtlinien',
    description TEXT NOT NULL DEFAULT '',
    system_prompt TEXT NOT NULL DEFAULT '',
    traits TEXT NOT NULL DEFAULT '{}',
    sources TEXT NOT NULL DEFAULT '{}',
    teacher TEXT NOT NULL DEFAULT '',
    per_passage INTEGER NOT NULL DEFAULT 4,
    style TEXT NOT NULL DEFAULT '',
    sensitive INTEGER NOT NULL DEFAULT 1,
    status TEXT NOT NULL DEFAULT 'entwurf',
    progress TEXT NOT NULL DEFAULT '{}',
    error TEXT NOT NULL DEFAULT '',
    created_by INTEGER REFERENCES users(id) ON DELETE SET NULL,
    created_at REAL NOT NULL,
    updated_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS ft_examples (
    id INTEGER PRIMARY KEY,
    dataset_id TEXT NOT NULL REFERENCES ft_datasets(id) ON DELETE CASCADE,
    prompt TEXT NOT NULL,
    response TEXT NOT NULL,
    source TEXT NOT NULL DEFAULT '',
    origin TEXT NOT NULL DEFAULT 'manuell',
    approved INTEGER NOT NULL DEFAULT 1,
    split TEXT NOT NULL DEFAULT '',
    extra TEXT NOT NULL DEFAULT '',
    created_at REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_ft_examples ON ft_examples(dataset_id, id);
-- Chat feedback → training data (aegis/feedback.py, nightly list T1): one vote per user and answer
CREATE TABLE IF NOT EXISTS chat_feedback (
    id TEXT PRIMARY KEY,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    message_id INTEGER NOT NULL REFERENCES messages(id) ON DELETE CASCADE,
    conversation_id TEXT NOT NULL,
    rating TEXT NOT NULL,
    better TEXT NOT NULL DEFAULT '',
    model TEXT NOT NULL DEFAULT '',
    dataset_id TEXT REFERENCES ft_datasets(id) ON DELETE SET NULL,
    example_id INTEGER REFERENCES ft_examples(id) ON DELETE SET NULL,
    channel TEXT NOT NULL DEFAULT 'web',
    created_at REAL NOT NULL,
    updated_at REAL NOT NULL
);
CREATE UNIQUE INDEX IF NOT EXISTS idx_chat_feedback ON chat_feedback(user_id, message_id);
CREATE TABLE IF NOT EXISTS ft_jobs (
    id TEXT PRIMARY KEY,
    dataset_id TEXT REFERENCES ft_datasets(id) ON DELETE SET NULL,
    name TEXT NOT NULL,
    base_key TEXT NOT NULL,
    params TEXT NOT NULL DEFAULT '{}',
    status TEXT NOT NULL DEFAULT 'wartet',
    phase TEXT NOT NULL DEFAULT '',
    device TEXT NOT NULL DEFAULT '',
    progress TEXT NOT NULL DEFAULT '{}',
    result TEXT NOT NULL DEFAULT '{}',
    model_name TEXT NOT NULL DEFAULT '',
    error TEXT NOT NULL DEFAULT '',
    created_by INTEGER REFERENCES users(id) ON DELETE SET NULL,
    created_at REAL NOT NULL,
    started_at REAL,
    finished_at REAL
);
-- Abbruch eines Trainings als eigene Zeile: Fortschritts-Updates des trainierenden Geräts (ganze ft_jobs-Zeile,
-- neueste gewinnt beim Abgleich) können ihn so nicht mehr überschreiben (seit 0.48.0)
CREATE TABLE IF NOT EXISTS ft_stops (
    job_id TEXT PRIMARY KEY,
    at REAL NOT NULL,
    node TEXT NOT NULL DEFAULT ''
);
-- „Jetzt beenden und verschmelzen“ (mode 'beenden') bzw. „ab Zwischenstand neu ansetzen“ (mode 'weiter') für ein
-- laufendes Training – eigene Zeile wie ft_stops, damit das trainierende Gerät sie auch vom iPhone über den Pi bekommt
-- und Fortschritts-Updates sie nicht überschreiben (seit 0.64.0)
CREATE TABLE IF NOT EXISTS ft_finish (
    job_id TEXT PRIMARY KEY,
    mode TEXT NOT NULL DEFAULT 'beenden',
    at REAL NOT NULL,
    node TEXT NOT NULL DEFAULT ''
);
-- Morning report of the overnight training queue (roadmap T17), one row per night
CREATE TABLE IF NOT EXISTS ft_nights (
    id TEXT PRIMARY KEY,
    started REAL NOT NULL,
    ended REAL NOT NULL,
    data TEXT NOT NULL DEFAULT '{}',
    created_at REAL NOT NULL
);
-- Autopilot des Feintunings (seit 0.55): ein Lauf von den Daten bis zum besten Modell. Genau ein Gerät treibt ihn voran
-- (driver, beat); state hält Stufe, Trainings und Entscheidungen, log das Protokoll mit Begründungen
CREATE TABLE IF NOT EXISTS ft_autopilot (
    id TEXT PRIMARY KEY,
    dataset_id TEXT REFERENCES ft_datasets(id) ON DELETE CASCADE,
    name TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'laeuft',
    stage TEXT NOT NULL DEFAULT 'daten',
    state TEXT NOT NULL DEFAULT '{}',
    log TEXT NOT NULL DEFAULT '[]',
    error TEXT NOT NULL DEFAULT '',
    driver TEXT NOT NULL DEFAULT '',
    beat REAL NOT NULL DEFAULT 0,
    created_by INTEGER REFERENCES users(id) ON DELETE SET NULL,
    created_at REAL NOT NULL,
    updated_at REAL NOT NULL,
    finished_at REAL
);
-- Blind A/B arena (aegis/finetune/arena.py, roadmap T2): one round = two local models answer the same question
CREATE TABLE IF NOT EXISTS ft_duels (
    id TEXT PRIMARY KEY,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    question TEXT NOT NULL,
    source TEXT NOT NULL DEFAULT 'eigene',
    dataset_id TEXT REFERENCES ft_datasets(id) ON DELETE SET NULL,
    model_a TEXT NOT NULL,
    model_b TEXT NOT NULL,
    label_a TEXT NOT NULL DEFAULT '',
    label_b TEXT NOT NULL DEFAULT '',
    answer_a TEXT NOT NULL DEFAULT '',
    answer_b TEXT NOT NULL DEFAULT '',
    seconds_a REAL NOT NULL DEFAULT 0,
    seconds_b REAL NOT NULL DEFAULT 0,
    status TEXT NOT NULL DEFAULT 'laeuft',
    winner TEXT NOT NULL DEFAULT '',
    better TEXT NOT NULL DEFAULT '',
    error TEXT NOT NULL DEFAULT '',
    example_id INTEGER REFERENCES ft_examples(id) ON DELETE SET NULL,
    attached INTEGER NOT NULL DEFAULT 0,
    created_at REAL NOT NULL,
    decided_at REAL
);
CREATE INDEX IF NOT EXISTS idx_ft_duels ON ft_duels(user_id, status, created_at);
-- Model tests on demand (aegis/finetune/modeltests.py, roadmap T4): one run of a fixed question set per row
CREATE TABLE IF NOT EXISTS ft_tests (
    id TEXT PRIMARY KEY,
    user_id INTEGER REFERENCES users(id) ON DELETE SET NULL,
    kind TEXT NOT NULL,
    version INTEGER NOT NULL DEFAULT 1,
    model TEXT NOT NULL,
    label TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL DEFAULT 'wartet',
    done INTEGER NOT NULL DEFAULT 0,
    total INTEGER NOT NULL DEFAULT 0,
    score REAL,
    result TEXT NOT NULL DEFAULT '{}',
    error TEXT NOT NULL DEFAULT '',
    node TEXT NOT NULL DEFAULT '',
    beat REAL NOT NULL DEFAULT 0,
    created_at REAL NOT NULL,
    finished_at REAL
);
CREATE INDEX IF NOT EXISTS idx_ft_tests ON ft_tests(model, kind, created_at);
-- Answers of a training graded by a local judge model (aegis/finetune/judge.py, roadmap T12): one row per run
CREATE TABLE IF NOT EXISTS ft_judgements (
    id TEXT PRIMARY KEY,
    job_id TEXT NOT NULL REFERENCES ft_jobs(id) ON DELETE CASCADE,
    user_id INTEGER REFERENCES users(id) ON DELETE SET NULL,
    model TEXT NOT NULL,
    label TEXT NOT NULL DEFAULT '',
    auto INTEGER NOT NULL DEFAULT 0,
    status TEXT NOT NULL DEFAULT 'wartet',
    done INTEGER NOT NULL DEFAULT 0,
    total INTEGER NOT NULL DEFAULT 0,
    result TEXT NOT NULL DEFAULT '{}',
    error TEXT NOT NULL DEFAULT '',
    node TEXT NOT NULL DEFAULT '',
    beat REAL NOT NULL DEFAULT 0,
    created_at REAL NOT NULL,
    finished_at REAL
);
CREATE INDEX IF NOT EXISTS idx_ft_judgements ON ft_judgements(job_id, created_at);
-- Versions of a dataset (aegis/finetune/versions.py, roadmap T11): manifest = content hash and state of every example,
-- pack = contents the version before did not have (both zlib-compressed JSON)
CREATE TABLE IF NOT EXISTS ft_versions (
    id TEXT PRIMARY KEY,
    dataset_id TEXT NOT NULL REFERENCES ft_datasets(id) ON DELETE CASCADE,
    number INTEGER NOT NULL,
    reason TEXT NOT NULL DEFAULT '',
    detail TEXT NOT NULL DEFAULT '',
    name TEXT NOT NULL DEFAULT '',
    system_prompt TEXT NOT NULL DEFAULT '',
    state TEXT NOT NULL DEFAULT '',
    examples INTEGER NOT NULL DEFAULT 0,
    approved INTEGER NOT NULL DEFAULT 0,
    tests INTEGER NOT NULL DEFAULT 0,
    added INTEGER NOT NULL DEFAULT 0,
    removed INTEGER NOT NULL DEFAULT 0,
    changed INTEGER NOT NULL DEFAULT 0,
    manifest BLOB,
    pack BLOB,
    created_by INTEGER REFERENCES users(id) ON DELETE SET NULL,
    created_at REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_ft_versions ON ft_versions(dataset_id, number);
CREATE TABLE IF NOT EXISTS ft_devices (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL DEFAULT '',
    hardware TEXT NOT NULL DEFAULT '{}',
    can_train INTEGER NOT NULL DEFAULT 0,
    tools TEXT NOT NULL DEFAULT 'fehlt',
    last_seen REAL NOT NULL
);
-- KI-Team (seit 0.49.0): KI-Mitarbeiter mit Persönlichkeit, eigener Datenbank und eigenen Werkzeugen, ihre Aufträge,
-- Beobachtungen („im Blick behalten“) und die Akten, die sie abgeben (aegis/team)
CREATE TABLE IF NOT EXISTS team_agents (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    role TEXT NOT NULL DEFAULT '',
    preset TEXT NOT NULL DEFAULT '',
    avatar TEXT NOT NULL DEFAULT '{}',
    personality TEXT NOT NULL DEFAULT '',
    instructions TEXT NOT NULL DEFAULT '',
    tools TEXT NOT NULL DEFAULT '[]',
    keywords TEXT NOT NULL DEFAULT '[]',
    kb_id TEXT NOT NULL DEFAULT '',
    kb_ids TEXT NOT NULL DEFAULT '[]',
    runtime TEXT NOT NULL DEFAULT 'lokal',
    provider TEXT NOT NULL DEFAULT '',
    model TEXT NOT NULL DEFAULT '',
    routine TEXT NOT NULL DEFAULT '',
    routine_rhythm TEXT NOT NULL DEFAULT 'aus',
    routine_last TEXT NOT NULL DEFAULT '',
    settings TEXT NOT NULL DEFAULT '{}',
    enabled INTEGER NOT NULL DEFAULT 1,
    created_by INTEGER REFERENCES users(id) ON DELETE SET NULL,
    created_at REAL NOT NULL,
    updated_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS team_tasks (
    id TEXT PRIMARY KEY,
    agent_id TEXT NOT NULL REFERENCES team_agents(id) ON DELETE CASCADE,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    kind TEXT NOT NULL,
    target TEXT NOT NULL DEFAULT '',
    instruction TEXT NOT NULL DEFAULT '',
    purpose TEXT NOT NULL DEFAULT '',
    note TEXT NOT NULL DEFAULT '',
    budget_minutes INTEGER NOT NULL DEFAULT 60,
    status TEXT NOT NULL DEFAULT 'wartet',
    phase TEXT NOT NULL DEFAULT '',
    state TEXT NOT NULL DEFAULT '{}',
    watch_id TEXT NOT NULL DEFAULT '',
    round INTEGER NOT NULL DEFAULT 1,
    akte_id TEXT NOT NULL DEFAULT '',
    channel TEXT NOT NULL DEFAULT 'web',
    error TEXT NOT NULL DEFAULT '',
    created_at REAL NOT NULL,
    started_at REAL,
    finished_at REAL
);
CREATE INDEX IF NOT EXISTS idx_team_tasks ON team_tasks(status, created_at);
-- „Abbrechen“ bzw. „Jetzt abschließen“ für einen Auftrag des KI-Teams (seit 0.65.0) – eigene Zeile wie ft_stops: Die
-- Aufträge laufen auf dem Pi, Mac und PC schreiben die Bitte hierher (und sagen dem Pi direkt Bescheid). Der Pi setzt sie
-- um; Fortschritts-Updates des Auftrags können sie so nicht überschreiben.
CREATE TABLE IF NOT EXISTS team_stops (
    task_id TEXT PRIMARY KEY,
    mode TEXT NOT NULL DEFAULT 'abbrechen',
    at REAL NOT NULL,
    node TEXT NOT NULL DEFAULT ''
);
CREATE TABLE IF NOT EXISTS team_watches (
    id TEXT PRIMARY KEY,
    agent_id TEXT NOT NULL REFERENCES team_agents(id) ON DELETE CASCADE,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    kind TEXT NOT NULL,
    target TEXT NOT NULL,
    purpose TEXT NOT NULL DEFAULT '',
    note TEXT NOT NULL DEFAULT '',
    cadence TEXT NOT NULL DEFAULT 'gestaffelt',
    minutes INTEGER NOT NULL DEFAULT 30,
    rounds INTEGER NOT NULL DEFAULT 0,
    next_run REAL,
    last_run REAL,
    enabled INTEGER NOT NULL DEFAULT 1,
    known TEXT NOT NULL DEFAULT '[]',
    approaches TEXT NOT NULL DEFAULT '[]',
    channel TEXT NOT NULL DEFAULT 'web',
    created_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS team_akten (
    id TEXT PRIMARY KEY,
    agent_id TEXT REFERENCES team_agents(id) ON DELETE SET NULL,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    task_id TEXT NOT NULL DEFAULT '',
    watch_id TEXT NOT NULL DEFAULT '',
    kind TEXT NOT NULL DEFAULT '',
    subject TEXT NOT NULL DEFAULT '',
    title TEXT NOT NULL DEFAULT '',
    summary TEXT NOT NULL DEFAULT '',
    markdown TEXT NOT NULL DEFAULT '',
    data TEXT NOT NULL DEFAULT '{}',
    pdf BLOB,
    round INTEGER NOT NULL DEFAULT 1,
    new_count INTEGER NOT NULL DEFAULT 0,
    risk TEXT NOT NULL DEFAULT '',
    pinned INTEGER NOT NULL DEFAULT 0,
    read_at REAL,
    created_at REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_team_akten ON team_akten(user_id, created_at);
-- Code-Arbeitsplätze der KI-Mitarbeiter (Coding-Agent): Dateien je Auftrag bzw. Gespräch, verschlüsselt wie alles hier
CREATE TABLE IF NOT EXISTS team_code (
    id TEXT PRIMARY KEY,
    workspace TEXT NOT NULL,
    path TEXT NOT NULL,
    content TEXT NOT NULL DEFAULT '',
    encoding TEXT NOT NULL DEFAULT 'text',
    size INTEGER NOT NULL DEFAULT 0,
    updated_at REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_team_code ON team_code(workspace, path);
-- Projekte des Coding-Agents: virtueller Ordner (team_code, Arbeitsplatz „p-<id>“), optional ein freigegebener
-- Ordner auf dem Rechner, angeheftet auf der Startseite, Auto-Modus (Kai baut selbstständig weiter), Testserver
CREATE TABLE IF NOT EXISTS team_projects (
    id TEXT PRIMARY KEY,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    agent_id TEXT NOT NULL DEFAULT '',
    name TEXT NOT NULL,
    description TEXT NOT NULL DEFAULT '',
    folder TEXT NOT NULL DEFAULT '',
    pinned INTEGER NOT NULL DEFAULT 0,
    auto INTEGER NOT NULL DEFAULT 0,
    goal TEXT NOT NULL DEFAULT '',
    command TEXT NOT NULL DEFAULT '',
    state TEXT NOT NULL DEFAULT '{}',
    created_at REAL NOT NULL,
    updated_at REAL NOT NULL
);
-- Gespräche, die in einem Projekt arbeiten (Code-Werkzeuge schreiben dann in den Projektordner)
CREATE TABLE IF NOT EXISTS team_project_links (
    conversation_id TEXT PRIMARY KEY,
    project_id TEXT NOT NULL,
    created_at REAL NOT NULL
);
-- Fragen der KI-Mitarbeiter an den Nutzer (per Telegram und in Ægis beantwortbar)
CREATE TABLE IF NOT EXISTS team_questions (
    id TEXT PRIMARY KEY,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    agent_id TEXT NOT NULL DEFAULT '',
    project_id TEXT NOT NULL DEFAULT '',
    task_id TEXT NOT NULL DEFAULT '',
    question TEXT NOT NULL,
    answer TEXT NOT NULL DEFAULT '',
    telegram_message_id INTEGER,
    used INTEGER NOT NULL DEFAULT 0,
    asked_at REAL NOT NULL,
    answered_at REAL
);
-- Profilbild eines KI-Mitarbeiters als PNG (von der Oberfläche gerendert) – für PDF-Berichte und Telegram
CREATE TABLE IF NOT EXISTS team_avatar_png (
    agent_id TEXT PRIMARY KEY,
    hash TEXT NOT NULL,
    png TEXT NOT NULL,
    updated_at REAL NOT NULL
);
-- Offene Rückfrage eines KI-Mitarbeiters in Telegram (Anlass einer Personenprüfung, „Im Blick behalten?“)
CREATE TABLE IF NOT EXISTS team_pending (
    user_id INTEGER PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE,
    kind TEXT NOT NULL,
    payload TEXT NOT NULL DEFAULT '{}',
    created_at REAL NOT NULL
);
-- Desktop-Zugriff (aegis/zugriff): Rechner, die Ægis nach ausdrücklicher Erlaubnis bedienen darf, und jede Anfrage
CREATE TABLE IF NOT EXISTS desktop_geraete (
    host TEXT PRIMARY KEY,
    name TEXT NOT NULL DEFAULT '',
    system TEXT NOT NULL DEFAULT '',
    owner_id INTEGER REFERENCES users(id) ON DELETE CASCADE,
    aktiv INTEGER NOT NULL DEFAULT 0,
    rechte TEXT NOT NULL DEFAULT '[]',
    last_seen REAL NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS desktop_zugriffe (
    id TEXT PRIMARY KEY,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    host TEXT NOT NULL,
    conversation_id TEXT NOT NULL DEFAULT '',
    channel TEXT NOT NULL DEFAULT 'web',
    wer TEXT NOT NULL DEFAULT 'Ægis',
    anlass TEXT NOT NULL DEFAULT '',
    schritte TEXT NOT NULL DEFAULT '[]',
    status TEXT NOT NULL DEFAULT 'wartet',
    created_at REAL NOT NULL,
    expires_at REAL NOT NULL,
    decided_at REAL,
    decided_by INTEGER REFERENCES users(id) ON DELETE SET NULL,
    decided_via TEXT NOT NULL DEFAULT '',
    started_at REAL,
    finished_at REAL,
    ergebnis TEXT NOT NULL DEFAULT '{}'
);
CREATE INDEX IF NOT EXISTS idx_desktop_zugriffe_user ON desktop_zugriffe(user_id, created_at);
CREATE INDEX IF NOT EXISTS idx_desktop_zugriffe_host ON desktop_zugriffe(host, status);
-- Live-Sitzung (0.87.0): einmal per Knopf erlaubt, dann laufen weitere Anfragen aus demselben Chat 15 Minuten ohne neue
-- Karte – nur mit den hier festgehaltenen Rechten, nie für Hintergrundaufträge. Beenden jederzeit (Chat, Telegram, Rechner).
CREATE TABLE IF NOT EXISTS desktop_sitzungen (
    id TEXT PRIMARY KEY,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    host TEXT NOT NULL,
    conversation_id TEXT NOT NULL DEFAULT '',
    rechte TEXT NOT NULL DEFAULT '[]',
    zugriff_id TEXT NOT NULL DEFAULT '',
    decided_via TEXT NOT NULL DEFAULT '',
    started_at REAL NOT NULL,
    ends_at REAL NOT NULL,
    ended_at REAL,
    ended_via TEXT NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS idx_desktop_sitzungen_host ON desktop_sitzungen(host, ends_at);
-- Recorded workflows (nightly list D16): steps that ran once, saved under a name and repeated without the model
CREATE TABLE IF NOT EXISTS desktop_ablaeufe (
    id TEXT PRIMARY KEY,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    host TEXT NOT NULL,
    name TEXT NOT NULL,
    schritte TEXT NOT NULL DEFAULT '[]',
    created_at REAL NOT NULL,
    updated_at REAL NOT NULL,
    zuletzt REAL,
    anzahl INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS idx_desktop_ablaeufe_user ON desktop_ablaeufe(user_id, name);
-- Telegram-Nachricht mit den Knöpfen zu einer Anfrage – nur dort, wo der Bot läuft (nicht abgeglichen)
CREATE TABLE IF NOT EXISTS desktop_zugriff_tg (
    zugriff_id TEXT PRIMARY KEY,
    chat_id TEXT NOT NULL DEFAULT '',
    message_id INTEGER,
    gemeldet TEXT NOT NULL DEFAULT ''
);
-- Tresor (2026-12-10): Zugangsdaten für Konnektoren und Wallets, AES-256-GCM-verschlüsselt (core.keys), reist im
-- Abgleich verschlüsselt mit (sync.py verschlüsselt jedes aes256gcm-Feld für die Reise um). Die KI liest hier nie.
CREATE TABLE IF NOT EXISTS vault_secrets (
    id TEXT PRIMARY KEY,
    owner TEXT NOT NULL UNIQUE,
    name TEXT NOT NULL DEFAULT '',
    kind TEXT NOT NULL DEFAULT 'konnektor',
    value TEXT NOT NULL,
    hint TEXT NOT NULL DEFAULT '',
    created_at REAL NOT NULL,
    updated_at REAL NOT NULL,
    created_by INTEGER,
    last_used REAL NOT NULL DEFAULT 0,
    uses INTEGER NOT NULL DEFAULT 0
);
-- Gerätegebundenes (z. B. bunq-Sitzung, an die IP des Servers gebunden) – nicht abgeglichen
CREATE TABLE IF NOT EXISTS vault_local (
    owner TEXT PRIMARY KEY,
    value TEXT NOT NULL,
    updated_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS connectors (
    id TEXT PRIMARY KEY,
    type TEXT NOT NULL,
    name TEXT NOT NULL,
    config TEXT NOT NULL DEFAULT '{}',
    enabled INTEGER NOT NULL DEFAULT 1,
    everyone INTEGER NOT NULL DEFAULT 0,
    telegram INTEGER NOT NULL DEFAULT 1,
    confirm_writes INTEGER NOT NULL DEFAULT 1,
    status TEXT NOT NULL DEFAULT '',
    status_text TEXT NOT NULL DEFAULT '',
    checked_at REAL NOT NULL DEFAULT 0,
    created_at REAL NOT NULL,
    created_by INTEGER,
    last_used REAL NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS wallets (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    kind TEXT NOT NULL,
    network TEXT NOT NULL DEFAULT '',
    address TEXT NOT NULL DEFAULT '',
    currency TEXT NOT NULL DEFAULT '',
    limits TEXT NOT NULL DEFAULT '{}',
    enabled INTEGER NOT NULL DEFAULT 1,
    locked INTEGER NOT NULL DEFAULT 0,
    lock_reason TEXT NOT NULL DEFAULT '',
    locked_at REAL NOT NULL DEFAULT 0,
    telegram INTEGER NOT NULL DEFAULT 0,
    note TEXT NOT NULL DEFAULT '',
    created_at REAL NOT NULL,
    created_by INTEGER
);
CREATE TABLE IF NOT EXISTS wallet_ledger (
    id TEXT PRIMARY KEY,
    wallet_id TEXT NOT NULL REFERENCES wallets(id) ON DELETE CASCADE,
    ts REAL NOT NULL,
    amount TEXT NOT NULL DEFAULT '0',
    asset TEXT NOT NULL DEFAULT '',
    amount_eur REAL NOT NULL DEFAULT 0,
    recipient TEXT NOT NULL DEFAULT '',
    purpose TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL,
    tx TEXT NOT NULL DEFAULT '',
    channel TEXT NOT NULL DEFAULT '',
    user_id INTEGER,
    note TEXT NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS idx_wallet_ledger ON wallet_ledger(wallet_id, ts);
-- Trading-Seite (2026-12-10): Sniper für Meme-Coins – Papierhandel, Probeläufe, echter Handel (aegis/trading)
CREATE TABLE IF NOT EXISTS trading_laeufe (
    id TEXT PRIMARY KEY,
    art TEXT NOT NULL,
    name TEXT NOT NULL DEFAULT '',
    ts REAL NOT NULL,
    start_usd REAL NOT NULL DEFAULT 0,
    config TEXT NOT NULL DEFAULT '{}',
    ergebnis TEXT NOT NULL DEFAULT '{}'
);
CREATE TABLE IF NOT EXISTS trading_positionen (
    id TEXT PRIMARY KEY,
    lauf TEXT NOT NULL,
    modus TEXT NOT NULL,
    quelle TEXT NOT NULL DEFAULT '',
    mint TEXT NOT NULL,
    symbol TEXT NOT NULL DEFAULT '',
    name TEXT NOT NULL DEFAULT '',
    geoeffnet REAL NOT NULL,
    geschlossen REAL NOT NULL DEFAULT 0,
    einsatz_usd REAL NOT NULL,
    menge REAL NOT NULL,
    rest REAL NOT NULL,
    einstieg REAL NOT NULL,
    hoechst REAL NOT NULL,
    letzter REAL NOT NULL DEFAULT 0,
    erloes_usd REAL NOT NULL DEFAULT 0,
    gebuehren_usd REAL NOT NULL DEFAULT 0,
    pnl_usd REAL NOT NULL DEFAULT 0,
    tp_erreicht INTEGER NOT NULL DEFAULT 0,
    status TEXT NOT NULL DEFAULT 'offen',
    grund TEXT NOT NULL DEFAULT '',
    sicherheit INTEGER NOT NULL DEFAULT 0,
    signal TEXT NOT NULL DEFAULT '',
    ki TEXT NOT NULL DEFAULT '',
    tx_kauf TEXT NOT NULL DEFAULT '',
    tx_verkauf TEXT NOT NULL DEFAULT '',
    wallet_id TEXT NOT NULL DEFAULT '',
    strategie TEXT NOT NULL DEFAULT '',
    wal TEXT NOT NULL DEFAULT '',
    ersteller TEXT NOT NULL DEFAULT '',
    kette TEXT NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS idx_trading_pos ON trading_positionen(lauf, status, geoeffnet);
CREATE TABLE IF NOT EXISTS trading_kandidaten (
    id TEXT PRIMARY KEY,
    lauf TEXT NOT NULL,
    ts REAL NOT NULL,
    mint TEXT NOT NULL,
    symbol TEXT NOT NULL DEFAULT '',
    name TEXT NOT NULL DEFAULT '',
    sicherheit INTEGER NOT NULL DEFAULT 0,
    ampel TEXT NOT NULL DEFAULT '',
    kaufbar INTEGER NOT NULL DEFAULT 0,
    gruende TEXT NOT NULL DEFAULT '[]',
    entscheidung TEXT NOT NULL DEFAULT '',
    begruendung TEXT NOT NULL DEFAULT '',
    signal TEXT NOT NULL DEFAULT '',
    daten TEXT NOT NULL DEFAULT '{}'
);
CREATE INDEX IF NOT EXISTS idx_trading_kand ON trading_kandidaten(lauf, ts);
CREATE TABLE IF NOT EXISTS trading_ereignisse (
    id TEXT PRIMARY KEY,
    lauf TEXT NOT NULL,
    ts REAL NOT NULL,
    art TEXT NOT NULL,
    text TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_trading_ereig ON trading_ereignisse(lauf, ts);
CREATE TABLE IF NOT EXISTS trading_verlauf (
    id TEXT PRIMARY KEY,
    lauf TEXT NOT NULL,
    ts REAL NOT NULL,
    wert_usd REAL NOT NULL,
    frei_usd REAL NOT NULL,
    offen_usd REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_trading_verlauf ON trading_verlauf(lauf, ts);
CREATE TABLE IF NOT EXISTS trading_signale (
    id TEXT PRIMARY KEY,
    lauf TEXT NOT NULL,
    ts REAL NOT NULL,
    konto TEXT NOT NULL DEFAULT '',
    text TEXT NOT NULL DEFAULT '',
    stichwort TEXT NOT NULL DEFAULT ''
);
-- Wal-Radar (0.78.0): Wallets, deren Käufe der Sniper bewertet und auf Wunsch kopiert
CREATE TABLE IF NOT EXISTS trading_wallets (
    id TEXT PRIMARY KEY,
    lauf TEXT NOT NULL,
    adresse TEXT NOT NULL,
    gefunden REAL NOT NULL DEFAULT 0,
    zuletzt REAL NOT NULL DEFAULT 0,
    quelle TEXT NOT NULL DEFAULT '',
    verlauf TEXT NOT NULL DEFAULT '[]',
    inspiziert INTEGER NOT NULL DEFAULT 0,
    trades INTEGER NOT NULL DEFAULT 0,
    kopie_pct REAL NOT NULL DEFAULT 0,
    eigen_pct REAL NOT NULL DEFAULT 0,
    t REAL NOT NULL DEFAULT 0,
    lockvogel_pct REAL NOT NULL DEFAULT 0,
    score REAL NOT NULL DEFAULT 0,
    status TEXT NOT NULL DEFAULT 'beobachten',
    unsere_n INTEGER NOT NULL DEFAULT 0,
    unsere_summe REAL NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS idx_trading_wallets ON trading_wallets(lauf, status);
-- Skill-Editor (2026-12-10): jede gespeicherte Fassung, zum Zurückholen
CREATE TABLE IF NOT EXISTS skill_versions (
    id TEXT PRIMARY KEY,
    skill_id INTEGER NOT NULL REFERENCES skills(id) ON DELETE CASCADE,
    ts REAL NOT NULL,
    user_id INTEGER,
    snapshot TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_skill_versions ON skill_versions(skill_id, ts);
-- iPhone widget (2026-12-15): Tailscale logins allowed to read the widget (brain picture and running tasks)
CREATE TABLE IF NOT EXISTS widget_access (
    id TEXT PRIMARY KEY,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    tailscale_login TEXT NOT NULL UNIQUE,
    created_at REAL NOT NULL,
    last_used_at REAL NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS audit_log (
    id INTEGER PRIMARY KEY,
    ts REAL NOT NULL,
    user_id INTEGER,
    actor TEXT NOT NULL DEFAULT '',
    action TEXT NOT NULL,
    detail TEXT NOT NULL DEFAULT '',
    ip TEXT NOT NULL DEFAULT ''
);
"""

KB_SCHEMA = """
CREATE TABLE IF NOT EXISTS documents (
    id INTEGER PRIMARY KEY,
    filename TEXT NOT NULL,
    mime TEXT NOT NULL,
    size INTEGER NOT NULL,
    sha256 TEXT NOT NULL,
    content BLOB NOT NULL,
    status TEXT NOT NULL DEFAULT 'wartet',
    error TEXT NOT NULL DEFAULT '',
    pages INTEGER NOT NULL DEFAULT 0,
    chunk_count INTEGER NOT NULL DEFAULT 0,
    ocr INTEGER NOT NULL DEFAULT 0,
    paged INTEGER NOT NULL DEFAULT 0,
    uploaded_by INTEGER,
    created_at REAL NOT NULL,
    indexed_at REAL,
    origin TEXT NOT NULL DEFAULT '',
    source TEXT NOT NULL DEFAULT ''
);
CREATE TABLE IF NOT EXISTS chunks (
    id INTEGER PRIMARY KEY,
    doc_id INTEGER NOT NULL REFERENCES documents(id) ON DELETE CASCADE,
    page INTEGER NOT NULL,
    idx INTEGER NOT NULL,
    text TEXT NOT NULL,
    embedding BLOB
);
CREATE INDEX IF NOT EXISTS idx_chunks_doc ON chunks(doc_id, page, idx);
CREATE VIRTUAL TABLE IF NOT EXISTS chunks_fts USING fts5(text, tokenize = 'unicode61 remove_diacritics 2');
-- T7: test questions of this database and what the search has learned from them (aegis/rag/suchtraining.py)
CREATE TABLE IF NOT EXISTS search_questions (
    id TEXT PRIMARY KEY,
    question TEXT NOT NULL,
    doc_id INTEGER NOT NULL REFERENCES documents(id) ON DELETE CASCADE,
    page INTEGER NOT NULL DEFAULT 1,
    passage TEXT NOT NULL,
    origin TEXT NOT NULL DEFAULT 'hand',
    part TEXT NOT NULL DEFAULT 'test',
    created_by INTEGER,
    created_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS search_tuning (
    id TEXT PRIMARY KEY,
    provider TEXT NOT NULL,
    model TEXT NOT NULL,
    active INTEGER NOT NULL DEFAULT 0,
    weights BLOB NOT NULL,
    report TEXT NOT NULL DEFAULT '{}',
    created_at REAL NOT NULL
);
"""
