"""Abgleich zwischen Mac-App und zentralem Server (Raspberry Pi) – in beide Richtungen.

Idee
----
* Die Mac-App arbeitet mit ihrem eigenen Backend (schnell, auch ohne Netz). Das iPhone arbeitet mit dem Pi.
  Beide Seiten gleichen ihre Datenbanken im Hintergrund ab; der Pi ist die Drehscheibe für alle Geräte.
* Jede abgeglichene Zeile hat eine **globale Kennung** (``gid``) und einen Stand (Zeitpunkt + Gerät). Trigger in
  jeder Datenbank halten in ``sync_rows`` fest, welche Zeile sich wann geändert hat (mit fortlaufender Nummer
  ``seq``). Ausgetauscht werden nur Zeilen mit neuerer Nummer als beim letzten Mal.
* Konflikte: Pro Zeile gewinnt die neueste Änderung. Neue Zeilen beider Seiten bleiben beide erhalten
  (z. B. Nachrichten im selben Gespräch).
* Ganzzahlige IDs vergeben beide Seiten selbst; beim Übernehmen werden sie über die ``gid`` auf die eigenen IDs
  umgeschrieben – auch in Fremdschlüsseln.
* API-Keys und andere feldweise verschlüsselte Werte reisen zusätzlich mit AES-256-GCM unter einem Schlüssel,
  den nur Mac und Pi kennen, und werden auf der Gegenseite mit deren eigenem Hauptschlüssel neu verschlüsselt.
* Wissensdatenbanken: Ein Dokument reist mit seinen Textabschnitten und Vektoren; die Gegenseite muss nichts neu
  einlesen.
* Nur der Pi führt Erinnerungen, geplante Aufträge und den Telegram-Bot aus – sonst liefe alles doppelt.
"""
from __future__ import annotations

import asyncio
import base64
import hashlib
import ipaddress
import json
import logging
import os
import re
import secrets
import shutil
import socket
import threading
import time
import uuid
from contextlib import contextmanager
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, Callable, Iterator
from urllib.parse import urlparse

import sqlcipher3
from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

from . import __version__
from .crypto import KeyRing
from .db import Database, now

if TYPE_CHECKING:  # pragma: no cover
    import httpx

    from .core import Core

log = logging.getLogger("aegis.sync")

ENCRYPTED_PREFIX = "aes256gcm:v1:"
# Bleiben auf dem jeweiligen Gerät: Anmeldungen, Fehlversuche, Telegram-Verknüpfungscodes, Push-Abos (gehören zum
# Server, der die Mitteilungen verschickt), Sanktionslisten (lädt jede Seite selbst), Tiefenrecherchen (laufen auf dem
# Gerät, auf dem sie gestartet wurden – sonst rechneten Mac und Pi dieselbe Recherche doppelt; der Bericht reist über
# „In Wissensdatenbank speichern“) und der Abgleich selbst.
EXCLUDED_TABLES = {"sessions", "login_attempts", "telegram_links", "push_subscriptions", "sanction_entries",
                   "sanction_lists", "local_research", "team_pending", "desktop_zugriff_tg",
                   "netz_wa_stand",  # reading position in WhatsApp chats: message numbers of this database
                   "vault_local"}  # vault_local: bunq-Sitzung u. Ä., an das Gerät gebunden
# Der VAPID-Schlüssel gehört zum Pi (sonst verlieren iPhones ihre Mitteilungen); Ollama-Adresse, „Mac rechnet mit“ und
# „Modelle angleichen“ gehören zum jeweiligen Gerät (aegis/localai), ebenso welches Training in seinen Modellen steckt.
LOCAL_SETTINGS = {"push_vapid_key", "ollama_url", "local_share", "local_mirror", "ft_installed"}
# Verweise auf Nutzer ohne deklarierten Fremdschlüssel
IMPLICIT_REFS = {("settings", "updated_by"): "users", ("knowledge_bases", "created_by"): "users",
                 ("osint_requests", "user_id"): "users", ("osint_dossier_items", "user_id"): "users",
                 ("audit_log", "user_id"): "users"}
# Abschnitte (chunks) und Volltextindex reisen mit ihrem Dokument
KB_TABLES = {"documents", "search_questions", "search_tuning"}
BATCH_BYTES = 8 * 1024 * 1024
BATCH_ROWS = 400
PULL_SECONDS = 15.0
# Änderungen, deren Verweis (noch) ins Leere zeigt, warten auf der Gegenseite. Verworfen wird erst, wenn beides
# überschritten ist – früher zählte nur die Zahl der Durchgänge, und ein großer WhatsApp-Chat (mehr als 20 Pakete à 400
# Nachrichten) verlor so seine ältesten Nachrichten, bevor der Chat selbst ankam.
PENDING_TRIES = 20
PENDING_SECONDS = 14 * 86400.0
# „Alles nachholen“: Kennungen beider Seiten vergleichen und Fehlendes in beide Richtungen nachliefern
FULL_CHECK_SECONDS = 24 * 3600.0
FULL_RETRY_SECONDS = 3600.0
FULL_CHECK_VERSION = 2  # erhöhen, wenn ein Update einen erneuten vollständigen Vergleich nötig macht
INVENTORY_PAGE = 20000
_KB_ID = re.compile(r"^[A-Za-z0-9_-]{1,64}$")
_IDENT = re.compile(r"^[A-Za-z_][A-Za-z0-9_]{0,63}$")
NOW_SQL = "((julianday('now') - 2440587.5) * 86400.0)"

SYNC_SCHEMA = """
CREATE TABLE IF NOT EXISTS sync_meta (
    id INTEGER PRIMARY KEY CHECK (id = 1),
    node TEXT NOT NULL,
    seq INTEGER NOT NULL DEFAULT 0,
    applying INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS sync_rows (
    gid TEXT PRIMARY KEY,
    tbl TEXT NOT NULL,
    pk TEXT,
    ver REAL NOT NULL,
    node TEXT NOT NULL,
    deleted INTEGER NOT NULL DEFAULT 0,
    seq INTEGER NOT NULL,
    src TEXT NOT NULL DEFAULT '',
    alias INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS idx_sync_rows_pk ON sync_rows(tbl, pk);
CREATE INDEX IF NOT EXISTS idx_sync_rows_seq ON sync_rows(seq);
"""

MAIN_SYNC_SCHEMA = """
CREATE TABLE IF NOT EXISTS sync_devices (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    node TEXT NOT NULL DEFAULT '',
    secret_hash TEXT NOT NULL,
    secret TEXT NOT NULL,
    created_at REAL NOT NULL,
    created_by INTEGER,
    last_seen REAL,
    last_ip TEXT NOT NULL DEFAULT '',
    revoked INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS sync_client (
    id INTEGER PRIMARY KEY CHECK (id = 1),
    url TEXT NOT NULL,
    device_id TEXT NOT NULL,
    secret TEXT NOT NULL,
    server_node TEXT NOT NULL DEFAULT '',
    server_name TEXT NOT NULL DEFAULT '',
    connected_at REAL NOT NULL,
    last_ok REAL,
    last_error TEXT NOT NULL DEFAULT '',
    last_error_at REAL
);
CREATE TABLE IF NOT EXISTS sync_cursors (
    db TEXT PRIMARY KEY,
    pulled INTEGER NOT NULL DEFAULT 0,
    pushed INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS sync_pending (
    id INTEGER PRIMARY KEY,
    db TEXT NOT NULL,
    src TEXT NOT NULL,
    payload TEXT NOT NULL,
    tries INTEGER NOT NULL DEFAULT 0,
    created_at REAL NOT NULL
);
"""
SYNC_TABLES = {"sync_meta", "sync_rows", "sync_devices", "sync_client", "sync_cursors", "sync_pending"}


class SyncError(Exception):
    def __init__(self, message: str, status: int = 400):
        super().__init__(message)
        self.status = status


# --- Tabellen beschreiben ------------------------------------------------------------------
@dataclass
class TableInfo:
    name: str
    pk: str
    kind: str  # int | text | ref
    pk_ref: str | None
    columns: list[str]
    notnull: set[str]
    refs: dict[str, str] = field(default_factory=dict)  # Spalte → Tabelle mit ganzzahliger ID
    uniques: list[list[str]] = field(default_factory=list)
    parents: set[str] = field(default_factory=set)  # alle Tabellen, auf die Fremdschlüssel zeigen (Reihenfolge)
    links: dict[str, str] = field(default_factory=dict)  # Spalte → Elterntabelle (alle Verweise, auch Text-IDs)

    def gid_prefix(self) -> str:
        return {"text": f"t:{self.name}:", "ref": f"r:{self.name}:"}.get(self.kind, "")


def _int_pk_tables(db: Database, names: list[str]) -> dict[str, str]:
    result = {}
    for name in names:
        cols = db.q(f'PRAGMA table_info("{name}")')
        pks = [c for c in cols if c["pk"]]
        if len(pks) == 1 and (pks[0]["type"] or "").upper() == "INTEGER":
            result[name] = pks[0]["name"]
    return result


def describe(db: Database, kind: str) -> dict[str, TableInfo]:
    """Welche Tabellen abgeglichen werden und wie (aus dem Schema gelesen, nichts fest verdrahtet außer Ausnahmen)."""
    rows = db.q("SELECT name, sql FROM sqlite_master WHERE type = 'table' AND name NOT LIKE 'sqlite_%'")
    names = [r["name"] for r in rows if _IDENT.match(r["name"]) and "VIRTUAL TABLE" not in (r["sql"] or "").upper()
             and not r["name"].startswith("chunks_fts")]
    if kind == "kb":
        names = [n for n in names if n in KB_TABLES]
    else:
        names = [n for n in names if n not in EXCLUDED_TABLES and n not in SYNC_TABLES]
    int_tables = _int_pk_tables(db, names)
    infos: dict[str, TableInfo] = {}
    for name in names:
        cols = db.q(f'PRAGMA table_info("{name}")')
        pks = [c for c in cols if c["pk"]]
        if len(pks) != 1 or not all(_IDENT.match(c["name"]) for c in cols):
            continue  # ohne eindeutigen Primärschlüssel nicht abgleichbar
        pk = pks[0]["name"]
        fk_rows = db.q(f'PRAGMA foreign_key_list("{name}")')
        fks = {f["from"]: f["table"] for f in fk_rows}
        refs = {col: table for col, table in fks.items() if table in int_tables}
        # Verweise auf den Primärschlüssel der Elterntabelle – damit Eltern vor ihren Kindern reisen
        links = {f["from"]: f["table"] for f in fk_rows if f["table"] in names and f["table"] != name}
        for (table, col), target in IMPLICIT_REFS.items():
            if table == name and target in int_tables:
                refs[col] = target
                links[col] = target
        pk_ref = refs.pop(pk, None)
        kind_ = "ref" if pk_ref else ("int" if name in int_tables else "text")
        uniques = []
        for index in db.q(f'PRAGMA index_list("{name}")'):
            if index["unique"] and index["origin"] != "pk":
                uniques.append([c["name"] for c in db.q(f'PRAGMA index_info("{index["name"]}")')])
        infos[name] = TableInfo(name, pk, kind_, pk_ref, [c["name"] for c in cols],
                                {c["name"] for c in cols if c["notnull"] and not c["pk"]}, refs, uniques,
                                set(fks.values()) | set(refs.values()), links)
    return infos


def order(infos: dict[str, TableInfo]) -> list[str]:
    """Eltern vor Kindern, damit Verweise beim Übernehmen schon auflösbar sind."""
    deps = {n: (i.parents | ({i.pk_ref} if i.pk_ref else set())) & set(infos) - {n} for n, i in infos.items()}
    result: list[str] = []
    while deps:
        ready = sorted(n for n, d in deps.items() if not d - set(result))
        if not ready:
            ready = sorted(deps)  # Kreis: Rest in fester Reihenfolge
        for name in ready:
            result.append(name)
            deps.pop(name)
    return result


# --- Vorbereiten: Tabellen und Trigger --------------------------------------------------------
def _gid_sql(info: TableInfo, ref: str) -> str:
    p = f'{ref}."{info.pk}"'
    if info.kind == "ref":
        parent = (f"(SELECT gid FROM sync_rows WHERE tbl = '{info.pk_ref}' AND pk = CAST({p} AS TEXT) "
                  "AND alias = 0 AND deleted = 0)")
        return f"coalesce('r:{info.name}:' || {parent}, (SELECT node FROM sync_meta) || ':{info.name}:' || {p})"
    if info.kind == "int":
        return f"((SELECT node FROM sync_meta) || ':{info.name}:' || {p})"
    return f"('t:{info.name}:' || CAST({p} AS TEXT))"


def _base_gid_sql(info: TableInfo, ref: str) -> str:
    p = f'{ref}."{info.pk}"'
    if info.kind == "ref":
        parent = (f"(SELECT gid FROM sync_rows WHERE tbl = '{info.pk_ref}' AND pk = CAST({p} AS TEXT) "
                  "AND alias = 0 AND deleted = 0)")
        return f"coalesce('r:{info.name}:' || {parent}, 'b:{info.name}:' || {p})"
    if info.kind == "int":
        return f"('b:{info.name}:' || {p})"
    return f"('t:{info.name}:' || CAST({p} AS TEXT))"


def _triggers(info: TableInfo) -> str:
    t, pk = info.name, info.pk
    new_pk, old_pk = f'CAST(NEW."{pk}" AS TEXT)', f'CAST(OLD."{pk}" AS TEXT)'
    guard = "WHEN (SELECT applying FROM sync_meta) = 0"
    upsert = ("ON CONFLICT(gid) DO UPDATE SET tbl = excluded.tbl, pk = excluded.pk, ver = excluded.ver, "
              "node = excluded.node, deleted = 0, seq = excluded.seq, src = '', alias = 0")
    values = (f"'{t}', {{pk}}, {NOW_SQL}, (SELECT node FROM sync_meta), 0, (SELECT seq FROM sync_meta), '', 0")
    return f"""
DROP TRIGGER IF EXISTS "sync_{t}_i";
DROP TRIGGER IF EXISTS "sync_{t}_u";
DROP TRIGGER IF EXISTS "sync_{t}_d";
CREATE TRIGGER "sync_{t}_i" AFTER INSERT ON "{t}" {guard} BEGIN
  UPDATE sync_meta SET seq = seq + 1;
  UPDATE sync_rows SET pk = NULL WHERE tbl = '{t}' AND pk = {new_pk};
  INSERT INTO sync_rows(gid, tbl, pk, ver, node, deleted, seq, src, alias)
    VALUES ({_gid_sql(info, "NEW")}, {values.format(pk=new_pk)}) {upsert};
END;
CREATE TRIGGER "sync_{t}_u" AFTER UPDATE ON "{t}" {guard} BEGIN
  UPDATE sync_meta SET seq = seq + 1;
  INSERT INTO sync_rows(gid, tbl, pk, ver, node, deleted, seq, src, alias)
    VALUES (coalesce((SELECT gid FROM sync_rows WHERE tbl = '{t}' AND pk = {new_pk} AND deleted = 0 AND alias = 0),
                     {_gid_sql(info, "NEW")}), {values.format(pk=new_pk)}) {upsert};
END;
CREATE TRIGGER "sync_{t}_d" AFTER DELETE ON "{t}" {guard} BEGIN
  UPDATE sync_meta SET seq = seq + 1;
  UPDATE sync_rows SET deleted = 1, ver = {NOW_SQL}, node = (SELECT node FROM sync_meta),
         seq = (SELECT seq FROM sync_meta), src = ''
   WHERE tbl = '{t}' AND pk = {old_pk} AND deleted = 0 AND alias = 0;
  DELETE FROM sync_rows WHERE tbl = '{t}' AND pk = {old_pk} AND alias = 1;
END;
"""


def prepare(db: Database, kind: str, node: str) -> dict[str, TableInfo]:
    """Richtet den Abgleich in einer Datenbank ein (wiederholbar): Tabellen, Trigger, Kennungen für vorhandene Zeilen."""
    for statement in SYNC_SCHEMA.split(";"):
        if statement.strip():
            db.x(statement)
    if kind == "main":
        for statement in MAIN_SYNC_SCHEMA.split(";"):
            if statement.strip():
                db.x(statement)
        columns = {c["name"] for c in db.q("PRAGMA table_info(sync_client)")}
        for name, ddl in (("last_full", "REAL"), ("full_version", "INTEGER NOT NULL DEFAULT 0"),
                          ("full_result", "TEXT NOT NULL DEFAULT ''"), ("hub_version", "TEXT NOT NULL DEFAULT ''")):
            if name not in columns:  # „Alles nachholen“ (0.39.0), Version des Pi (0.49.1)
                db.x(f"ALTER TABLE sync_client ADD COLUMN {name} {ddl}")
    infos = describe(db, kind)
    with db.tx():
        if db.one("SELECT 1 FROM sync_meta WHERE id = 1"):
            db.x("UPDATE sync_meta SET node = ?, applying = 0 WHERE id = 1", (node,))
        else:
            db.x("INSERT INTO sync_meta(id, node, seq, applying) VALUES(1, ?, 0, 0)", (node,))
        for name in order(infos):
            info = infos[name]
            for statement in _split_triggers(_triggers(info)):
                db.x(statement)
            db.x(f"""INSERT OR IGNORE INTO sync_rows(gid, tbl, pk, ver, node, deleted, seq, src, alias)
                     SELECT {_base_gid_sql(info, "x")}, '{name}', CAST(x."{info.pk}" AS TEXT), 0, '', 0, 0, '', 0
                       FROM "{name}" x
                      WHERE NOT EXISTS (SELECT 1 FROM sync_rows s WHERE s.tbl = '{name}'
                                          AND s.pk = CAST(x."{info.pk}" AS TEXT) AND s.deleted = 0)""")
    return infos


def _split_triggers(script: str) -> list[str]:
    """Teilt das Trigger-Skript in Einzelanweisungen (Trigger enthalten selbst Semikolons)."""
    statements, current = [], []
    for line in script.strip().splitlines():
        current.append(line)
        text = "\n".join(current).strip()
        if (text.startswith("DROP") and text.endswith(";")) or (text.startswith("CREATE TRIGGER") and text.endswith("END;")):
            statements.append(text[:-1])
            current = []
    return statements


def is_prepared(db: Database) -> bool:
    return bool(db.val("SELECT count(*) FROM sqlite_master WHERE type = 'table' AND name = 'sync_meta'"))


def local_seq(db: Database) -> int:
    return int(db.val("SELECT seq FROM sync_meta WHERE id = 1") or 0) if is_prepared(db) else 0


@contextmanager
def quiet(db: Database) -> Iterator[None]:
    """Änderungen, die nicht als eigene Änderung zählen sollen (Übernahme, Umzug), ohne Trigger ausführen."""
    if not is_prepared(db):
        yield
        return
    with db.tx():
        db.x("UPDATE sync_meta SET applying = 1")
        try:
            yield
        finally:
            db.x("UPDATE sync_meta SET applying = 0")


# --- Feldwerte für die Reise ------------------------------------------------------------------
class FieldCipher:
    """AES-256-GCM für API-Keys & Co. auf dem Weg zwischen Mac und Pi (Schlüssel aus dem Gerätegeheimnis)."""

    def __init__(self, secret: str):
        key = HKDF(algorithm=hashes.SHA256(), length=32, salt=b"aegis-sync-v1", info=b"fields").derive(secret.encode())
        self._aead = AESGCM(key)

    def seal(self, plain: str, aad: str) -> str:
        nonce = secrets.token_bytes(12)
        return base64.b64encode(nonce + self._aead.encrypt(nonce, plain.encode(), aad.encode())).decode()

    def open(self, token: str, aad: str) -> str:
        try:
            raw = base64.b64decode(token)
            return self._aead.decrypt(raw[:12], raw[12:], aad.encode()).decode()
        except (InvalidTag, ValueError) as exc:
            raise SyncError("Ein verschlüsselter Wert ließ sich nicht öffnen.") from exc


# --- Änderungen ausgeben ----------------------------------------------------------------------
def _gid_of(db: Database, table: str, pk: Any) -> str | None:
    if pk is None:
        return None
    return db.val("SELECT gid FROM sync_rows WHERE tbl = ? AND pk = ? AND alias = 0 ORDER BY deleted LIMIT 1",
                  (table, str(pk)))


def _pk_value(info: TableInfo, pk: str) -> Any:
    return int(pk) if info.kind in ("int", "ref") else pk


def _encode(db: Database, kind: str, info: TableInfo, entry: dict, keys: KeyRing,
            cipher: FieldCipher) -> tuple[dict | None, dict | None, int]:
    """Eine Zeile für die Reise: (Änderung, Rohzeile, ungefähre Größe). ``None``, wenn sie (noch) nicht reisen soll."""
    change = {"t": info.name, "g": entry["gid"], "v": entry["ver"], "n": entry["node"], "d": entry["deleted"],
              "s": entry["seq"]}
    if entry["deleted"]:
        return change, None, 200
    if entry["pk"] is None:
        return None, None, 0
    row = db.one(f'SELECT * FROM "{info.name}" WHERE "{info.pk}" = ?', (_pk_value(info, entry["pk"]),))
    if row is None:
        return None, None, 0
    size = 200
    encoded: dict[str, Any] = {}
    for col, value in row.items():
        if col == info.pk:
            continue
        if col in info.refs:
            encoded[col] = {"r": _gid_of(db, info.refs[col], value)} if value is not None else None
        elif isinstance(value, (bytes, memoryview)):
            encoded[col] = {"b": base64.b64encode(bytes(value)).decode()}
            size += len(value) * 4 // 3
        elif isinstance(value, str) and value.startswith(ENCRYPTED_PREFIX):
            try:
                encoded[col] = {"s": cipher.seal(keys.decrypt(value), f"{entry['gid']}/{col}")}
            except Exception:  # noqa: BLE001 – nicht mit diesem Schlüssel verschlüsselt
                continue
        else:
            encoded[col] = value
            size += len(value) if isinstance(value, str) else 8
    change["row"] = encoded
    if kind == "kb" and info.name == "documents":
        if row.get("status") in ("wartet", "verarbeitet"):
            return None, None, 0  # erst nach dem Einlesen – sonst läse die Gegenseite es ein zweites Mal ein
        chunks = []
        for chunk in db.q("SELECT page, idx, text, embedding FROM chunks WHERE doc_id = ? ORDER BY id",
                          (row[info.pk],)):
            emb = bytes(chunk["embedding"]) if chunk["embedding"] is not None else None
            chunks.append([chunk["page"], chunk["idx"], chunk["text"],
                           base64.b64encode(emb).decode() if emb is not None else None])
            size += len(chunk["text"]) + (len(emb) * 4 // 3 if emb else 0)
        change["chunks"] = chunks
    return change, row, size


def _parent_gid(db: Database, infos: dict[str, TableInfo], table: str, value: Any) -> str | None:
    parent = infos.get(table)
    if parent is None or value is None:
        return None
    if parent.kind == "text":
        return f"{parent.gid_prefix()}{value}"
    return _gid_of(db, table, value)


def _with_parents(db: Database, kind: str, infos: dict[str, TableInfo], items: list[tuple[dict, dict | None]],
                  upto: int, exclude_src: str, keys: KeyRing, cipher: FieldCipher) -> tuple[list[dict], int]:
    """Eltern, die erst später an der Reihe wären, reisen vor ihren Kindern mit.

    Beispiel WhatsApp: Ein importierter Chat bekommt nach seinen Nachrichten noch Zähler und Zeitpunkt – seine Zeile
    hat damit eine höhere Nummer als alle Nachrichten. Ohne diese Vorziehung kämen Tausende Nachrichten vor ihrem Chat
    an und müssten auf der Gegenseite warten."""
    seen = {change["g"] for change, _ in items}
    extra: list[dict] = []
    size = 0
    stack = [(change, row) for change, row in items if row is not None]
    while stack:
        change, row = stack.pop()
        info = infos.get(change["t"])
        if info is None:
            continue
        for col, table in info.links.items():
            gid = _parent_gid(db, infos, table, row.get(col))
            if gid is None or gid in seen:
                continue
            seen.add(gid)
            entry = db.one("SELECT * FROM sync_rows WHERE gid = ? AND alias = 0 AND deleted = 0", (gid,))
            if not entry or entry["seq"] <= upto or entry["src"] == exclude_src:
                continue  # schon unterwegs gewesen, kommt in diesem Paket oder stammt von der Gegenseite
            parent, parent_row, parent_size = _encode(db, kind, infos[table], entry, keys, cipher)
            if parent is None:
                continue
            extra.append(parent)
            size += parent_size
            if parent_row is not None:
                stack.append((parent, parent_row))
    return extra, size


def export_changes(db: Database, kind: str, since: int, *, exclude_src: str, keys: KeyRing, cipher: FieldCipher,
                   max_bytes: int = BATCH_BYTES) -> dict:
    """Alle Änderungen nach ``since`` (ohne die, die von ``exclude_src`` selbst stammen)."""
    if not is_prepared(db):
        return {"changes": [], "next": since, "more": False, "seq": 0}
    infos = describe(db, kind)
    rows = db.q("SELECT * FROM sync_rows WHERE seq > ? AND alias = 0 ORDER BY seq LIMIT ?", (since, BATCH_ROWS + 1))
    items: list[tuple[dict, dict | None]] = []
    size, last = 0, since
    more = len(rows) > BATCH_ROWS
    for entry in rows[:BATCH_ROWS]:
        if items and size >= max_bytes:
            more = True
            break
        last = entry["seq"]
        info = infos.get(entry["tbl"])
        if info is None or entry["src"] == exclude_src:
            continue
        if info.name == "settings" and any(entry["gid"] == f"t:settings:{k}" for k in LOCAL_SETTINGS):
            continue
        change, row, change_size = _encode(db, kind, info, entry, keys, cipher)
        if change is None:
            continue
        items.append((change, row))
        size += change_size
    parents, _ = _with_parents(db, kind, infos, items, last, exclude_src, keys, cipher)
    changes = parents + [change for change, _ in items]
    return {"changes": changes, "next": last, "more": more, "seq": local_seq(db)}


def export_rows(db: Database, kind: str, gids: list[str], *, keys: KeyRing, cipher: FieldCipher) -> list[dict]:
    """Ausgewählte Zeilen (nach Kennung) – für „Alles nachholen“: was der Gegenseite fehlt, gezielt nachliefern."""
    if not is_prepared(db):
        return []
    infos = describe(db, kind)
    changes = []
    for gid in gids[:BATCH_ROWS]:
        if not isinstance(gid, str):
            continue
        entry = db.one("SELECT * FROM sync_rows WHERE gid = ? AND alias = 0", (gid,))
        info = infos.get(entry["tbl"]) if entry else None
        if info is None:
            continue
        if info.name == "settings" and any(gid == f"t:settings:{k}" for k in LOCAL_SETTINGS):
            continue
        change, _, _ = _encode(db, kind, info, entry, keys, cipher)
        if change is not None:
            changes.append(change)
    return changes


def inventory(db: Database, after: str = "", limit: int = 20000) -> dict:
    """Alle Kennungen, die diese Datenbank kennt (auch gelöschte und zusammengeführte) – seitenweise nach Kennung.
    ``[gid, 1, seq]`` heißt: Die Zeile ist hier vorhanden und könnte nachgeliefert werden."""
    if not is_prepared(db):
        return {"items": [], "next": after, "more": False}
    limit = max(1, min(int(limit), 50000))
    rows = db.q("SELECT gid, pk, deleted, alias, seq FROM sync_rows WHERE gid > ? ORDER BY gid LIMIT ?",
                (after, limit + 1))
    items = [[r["gid"], int(not r["deleted"] and not r["alias"] and r["pk"] is not None), r["seq"]]
             for r in rows[:limit]]
    return {"items": items, "next": items[-1][0] if items else after, "more": len(rows) > limit}


# --- Änderungen übernehmen --------------------------------------------------------------------
class _Defer(Exception):
    """Ein Verweis zeigt (noch) ins Leere – später erneut versuchen."""


@dataclass
class ApplyResult:
    applied: int = 0
    skipped: int = 0
    deferred: int = 0
    conflicts: int = 0
    tables: set[str] = field(default_factory=set)
    settings: set[str] = field(default_factory=set)
    new_notifications: list[int] = field(default_factory=list)
    deleted_kbs: list[str] = field(default_factory=list)

    def as_dict(self) -> dict:
        return {"applied": self.applied, "skipped": self.skipped, "deferred": self.deferred,
                "conflicts": self.conflicts}


def _next_seq(db: Database) -> int:
    db.x("UPDATE sync_meta SET seq = seq + 1")
    return int(db.val("SELECT seq FROM sync_meta"))


def _local_pk(db: Database, gid: str | None) -> str | None:
    if gid is None:
        return None
    return db.val("SELECT pk FROM sync_rows WHERE gid = ? AND deleted = 0 AND pk IS NOT NULL", (gid,))


def _decode(db: Database, info: TableInfo, change: dict, keys: KeyRing, cipher: FieldCipher) -> dict:
    values = {}
    for col, value in (change.get("row") or {}).items():
        if col not in info.columns or col == info.pk:
            continue
        if isinstance(value, dict):
            if "r" in value:
                target = _local_pk(db, value["r"])
                if target is None:
                    # Fehlt der Verweis (noch)? Pflichtfelder warten, sonst ein paar Durchgänge, dann leer lassen
                    if value["r"] is not None and (col in info.notnull or change.get("_tries", 0) < 3):
                        raise _Defer(col)
                    values[col] = None
                    continue
                values[col] = int(target)
            elif "b" in value:
                values[col] = base64.b64decode(value["b"])
            elif "s" in value:
                values[col] = keys.encrypt(cipher.open(value["s"], f"{change['g']}/{col}"))
            else:
                raise SyncError("Unbekanntes Feldformat.")
        else:
            values[col] = value
    return values


def _write_entry(db: Database, change: dict, pk: Any, src: str, *, deleted: bool, alias: bool = False) -> None:
    db.x("INSERT INTO sync_rows(gid, tbl, pk, ver, node, deleted, seq, src, alias) VALUES(?,?,?,?,?,?,?,?,?) "
         "ON CONFLICT(gid) DO UPDATE SET tbl = excluded.tbl, pk = excluded.pk, ver = excluded.ver, "
         "node = excluded.node, deleted = excluded.deleted, seq = excluded.seq, src = excluded.src, "
         "alias = excluded.alias",
         (change["g"], change["t"], None if pk is None else str(pk), float(change["v"]), str(change["n"]),
          int(deleted), _next_seq(db), src, int(alias)))


def _find_unique(db: Database, info: TableInfo, values: dict) -> Any:
    for columns in info.uniques:
        if all(c in values and values[c] is not None for c in columns):
            where = " AND ".join(f'"{c}" = ?' for c in columns)
            found = db.val(f'SELECT "{info.pk}" FROM "{info.name}" WHERE {where}', [values[c] for c in columns])
            if found is not None:
                return found
    return None


def _replace_chunks(db: Database, doc_id: Any, chunks: list) -> None:
    db.x("DELETE FROM chunks_fts WHERE rowid IN (SELECT id FROM chunks WHERE doc_id = ?)", (doc_id,))
    db.x("DELETE FROM chunks WHERE doc_id = ?", (doc_id,))
    for page, idx, text, emb in chunks or []:
        chunk_id = db.x("INSERT INTO chunks(doc_id, page, idx, text, embedding) VALUES(?,?,?,?,?)",
                        (doc_id, int(page), int(idx), str(text), base64.b64decode(emb) if emb else None))
        db.x("INSERT INTO chunks_fts(rowid, text) VALUES(?,?)", (chunk_id, str(text)))


def _apply_one(db: Database, kind: str, infos: dict[str, TableInfo], change: dict, src: str, keys: KeyRing,
               cipher: FieldCipher, result: ApplyResult) -> None:
    info = infos.get(change.get("t"))
    if info is None or not isinstance(change.get("g"), str):
        result.skipped += 1
        return
    if info.name == "settings" and any(change["g"] == f"t:settings:{k}" for k in LOCAL_SETTINGS):
        result.skipped += 1
        return
    entry = db.one("SELECT * FROM sync_rows WHERE gid = ?", (change["g"],))
    if entry and (entry["ver"], entry["node"]) >= (float(change["v"]), str(change["n"])):
        result.skipped += 1
        return
    exists = bool(entry and entry["pk"] is not None and not entry["deleted"]
                  and db.val(f'SELECT 1 FROM "{info.name}" WHERE "{info.pk}" = ?', (_pk_value(info, entry["pk"]),)))
    if change.get("d"):
        if exists:
            pk = _pk_value(info, entry["pk"])
            if kind == "kb" and info.name == "documents":
                db.x("DELETE FROM chunks_fts WHERE rowid IN (SELECT id FROM chunks WHERE doc_id = ?)", (pk,))
            try:
                db.x(f'DELETE FROM "{info.name}" WHERE "{info.pk}" = ?', (pk,))
            except sqlcipher3.IntegrityError as exc:
                raise _Defer(info.pk) from exc  # erst die abhängigen Zeilen
            if kind == "main" and info.name == "knowledge_bases":
                result.deleted_kbs.append(str(pk))
        _write_entry(db, change, None, src, deleted=True)
        result.applied += 1
        result.tables.add(info.name)
        return
    values = _decode(db, info, change, keys, cipher)
    alias = False
    if exists:
        pk = _pk_value(info, entry["pk"])
        if values:
            sets = ", ".join(f'"{c}" = ?' for c in values)
            try:
                db.x(f'UPDATE "{info.name}" SET {sets} WHERE "{info.pk}" = ?', (*values.values(), pk))
            except sqlcipher3.IntegrityError:
                result.conflicts += 1
                log.warning("Abgleich: Änderung %s in %s passt nicht (Konflikt) – übersprungen", change["g"], info.name)
                return
        alias = bool(entry["alias"])
    else:
        if info.kind == "ref":
            parent = change["g"][len(info.gid_prefix()):] if change["g"].startswith(info.gid_prefix()) else None
            target = _local_pk(db, parent)
            if target is None:
                raise _Defer(info.pk)
            values[info.pk] = int(target)
        elif info.kind == "text":
            if not change["g"].startswith(info.gid_prefix()):
                result.skipped += 1
                return
            values[info.pk] = change["g"][len(info.gid_prefix()):]
        cols = list(values)
        placeholders = ", ".join("?" for _ in cols)
        try:
            names = ", ".join(f'"{c}"' for c in cols)
            pk = db.x(f'INSERT INTO "{info.name}"({names}) VALUES({placeholders})', [values[c] for c in cols])
            if info.kind in ("text", "ref"):
                pk = values[info.pk]
            # Alte Kennungen, die noch auf diese (wiederverwendete) ID zeigen, gelten nicht mehr
            db.x("UPDATE sync_rows SET pk = NULL WHERE tbl = ? AND pk = ? AND gid != ?",
                 (info.name, str(pk), change["g"]))
            if kind == "main" and info.name == "notifications":
                result.new_notifications.append(int(pk))
        except sqlcipher3.IntegrityError as exc:
            if "FOREIGN KEY" in str(exc).upper():
                raise _Defer(info.pk) from exc  # die Elternzeile kommt noch
            # Gibt es die Zeile hier schon (gleicher eindeutiger Wert, z. B. mitgelieferter Skill)? Dann beide
            # Kennungen auf dieselbe Zeile zeigen lassen und die neuere Fassung behalten.
            pk = values.get(info.pk) if info.kind in ("text", "ref") else _find_unique(db, info, values)
            if pk is None or not db.val(f'SELECT 1 FROM "{info.name}" WHERE "{info.pk}" = ?', (pk,)):
                result.conflicts += 1
                log.warning("Abgleich: Zeile %s in %s passt nicht (Konflikt) – übersprungen", change["g"], info.name)
                return
            update = {c: v for c, v in values.items() if c != info.pk}
            if update:
                sets = ", ".join(f'"{c}" = ?' for c in update)
                db.x(f'UPDATE "{info.name}" SET {sets} WHERE "{info.pk}" = ?', (*update.values(), pk))
            alias = info.kind == "int"
    if kind == "kb" and info.name == "documents" and "chunks" in change:
        _replace_chunks(db, pk, change["chunks"])
    if info.name == "settings":
        result.settings.add(str(pk))
    _write_entry(db, change, pk, src, deleted=False, alias=alias)
    result.applied += 1
    result.tables.add(info.name)


def apply_changes(db: Database, kind: str, changes: list, *, src: str, keys: KeyRing, cipher: FieldCipher,
                  db_name: str = "main") -> ApplyResult:
    """Übernimmt Änderungen der Gegenseite (neueste Änderung gewinnt). Nicht auflösbare Verweise warten im
    Zwischenspeicher der Hauptdatenbank auf den nächsten Durchgang."""
    if not isinstance(changes, list):
        raise SyncError("Änderungen fehlen.")
    infos = describe(db, kind)
    rank = {name: index for index, name in enumerate(order(infos))}
    result = ApplyResult()
    use_pending = kind == "main" and _has_table(db, "sync_pending")
    pending_rows = db.q("SELECT id, payload, tries, created_at FROM sync_pending WHERE db = ? AND src = ?",
                        (db_name, src)) \
        if use_pending else []
    queue = []
    for row in pending_rows:
        change = json.loads(row["payload"])
        change["_tries"] = int(row["tries"]) + 1
        change.setdefault("_first", row["created_at"])
        queue.append(change)
    queue += [c for c in changes if isinstance(c, dict)]
    # Neue und geänderte Zeilen: Eltern zuerst. Löschungen danach, Kinder zuerst.
    queue.sort(key=lambda c: (1, -rank.get(c.get("t"), 999), c.get("s", 0)) if c.get("d")
               else (0, rank.get(c.get("t"), 999), c.get("s", 0)))
    with db.tx():
        db.x("UPDATE sync_meta SET applying = 1")
        try:
            if pending_rows:
                db.x("DELETE FROM sync_pending WHERE db = ? AND src = ?", (db_name, src))
            deferred: list[dict] = []
            while queue:
                deferred = []
                for change in queue:
                    try:
                        _apply_one(db, kind, infos, change, src, keys, cipher, result)
                    except _Defer:
                        deferred.append(change)
                if len(deferred) == len(queue):
                    break
                queue = deferred
            kept = 0
            for change in deferred:
                tries = int(change.pop("_tries", 0))
                change["_first"] = float(change.get("_first") or now())
                if use_pending and (tries < PENDING_TRIES or now() - change["_first"] < PENDING_SECONDS):
                    db.x("INSERT INTO sync_pending(db, src, payload, tries, created_at) VALUES(?,?,?,?,?)",
                         (db_name, src, json.dumps(change), tries, now()))
                    kept += 1
                else:
                    log.warning("Abgleich: %s in %s bleibt unauflösbar – verworfen", change.get("g"), change.get("t"))
            result.deferred = kept
        finally:
            db.x("UPDATE sync_meta SET applying = 0")
    return result


def _has_table(db: Database, name: str) -> bool:
    return bool(db.val("SELECT count(*) FROM sqlite_master WHERE type = 'table' AND name = ?", (name,)))


# --- Dienst: Server- und Mac-Seite --------------------------------------------------------------
def _hash(secret: str) -> str:
    return hashlib.sha256(secret.encode()).hexdigest()


def _tailnet_ip(host: str) -> bool:
    try:
        ip = ipaddress.ip_address(host.strip("[]"))
    except ValueError:
        return False
    return ip in ipaddress.ip_network("100.64.0.0/10") or ip in ipaddress.ip_network("fd7a:115c:a1e0::/48")


def check_address(address: str) -> str:
    """Server-Adresse für den Abgleich: HTTPS, oder HTTP nur im Tailscale-Netz bzw. auf diesem Rechner."""
    from .migration import normalize_address

    base = normalize_address(address)
    parsed = urlparse(base)
    if parsed.scheme == "http":
        try:
            ip = ipaddress.ip_address(parsed.hostname or "")
        except ValueError as exc:
            raise SyncError("Für den Abgleich bitte die https://-Adresse des Pi verwenden.") from exc
        if not (ip.is_loopback or _tailnet_ip(str(ip))):
            raise SyncError("Für den Abgleich bitte die https://-Adresse des Pi verwenden.")
    return base


class SyncService:
    """Gehört zum Kern. Auf dem Pi: Geräte und Änderungen annehmen. Auf dem Mac: Abgleich im Hintergrund."""

    def __init__(self, core: "Core"):
        self.core = core
        self._lock = threading.RLock()
        self.client_factory: Callable[[str], "httpx.Client"] | None = None  # Tests
        self.status: dict = {"running": False}
        self._wake: asyncio.Event | None = None
        self._job: dict = {"state": "bereit"}
        self._full: dict = {"state": "bereit"}  # „Alles nachholen“
        self._full_retry = 0.0

    # -- Grundlagen
    @property
    def db(self) -> Database:
        return self.core.db

    def enabled(self) -> bool:
        return is_prepared(self.db)

    def node(self) -> str:
        return str(self.db.val("SELECT node FROM sync_meta WHERE id = 1") or "")

    def databases(self) -> list[str]:
        return ["main"] + [f"kb:{r['id']}" for r in self.db.q("SELECT id FROM knowledge_bases ORDER BY id")
                           if _KB_ID.match(r["id"])]

    def database(self, name: str) -> tuple[Database, str]:
        if name == "main":
            return self.db, "main"
        if name.startswith("kb:") and _KB_ID.match(name[3:]):
            kb_id = name[3:]
            if self.db.val("SELECT 1 FROM knowledge_bases WHERE id = ?", (kb_id,)):
                return self.core.kb.database(kb_id), "kb"
        raise SyncError("Unbekannte Datenbank.", 404)

    def enable(self, node: str | None = None) -> str:
        """Richtet den Abgleich in allen Datenbanken ein (Haupt- und Wissensdatenbanken)."""
        with self._lock:
            node = node or (self.node() if self.enabled() else "") or uuid.uuid4().hex[:12]
            prepare(self.db, "main", node)
            for name in self.databases()[1:]:
                db, _ = self.database(name)
                prepare(db, "kb", node)
            return node

    def prepare_kb(self, db: Database) -> None:
        """Hook beim Öffnen einer Wissensdatenbank."""
        if self.enabled():
            prepare(db, "kb", self.node())

    def adopt(self, node: str | None = None) -> str:
        """Nach Übernahme eines Gesamtstands: eigene Gerätekennung vergeben, Gegenseiten-Daten zurücksetzen."""
        node = node or uuid.uuid4().hex[:12]
        prepare(self.db, "main", node)
        with self.db.tx():
            self.db.x("DELETE FROM sync_devices")
            self.db.x("DELETE FROM sync_client")
            self.db.x("DELETE FROM sync_cursors")
            self.db.x("DELETE FROM sync_pending")
        for name in self.databases()[1:]:
            db, _ = self.database(name)
            prepare(db, "kb", node)
        return node

    def seqs(self) -> dict[str, int]:
        result = {}
        for name in self.databases():
            db, _ = self.database(name)
            result[name] = local_seq(db)
        return result

    # -- Pi: Geräte
    def create_device(self, name: str, node: str = "", user: dict | None = None) -> dict:
        if not self.enabled():
            self.enable()
        device_id, secret = uuid.uuid4().hex, secrets.token_urlsafe(32)
        self.db.x("INSERT INTO sync_devices(id, name, node, secret_hash, secret, created_at, created_by) "
                  "VALUES(?,?,?,?,?,?,?)",
                  (device_id, name[:80] or "Mac", node[:40], _hash(secret), self.core.keys.encrypt(secret), now(),
                   user["id"] if user else None))
        return {"device_id": device_id, "secret": secret, "server_node": self.node(), "seqs": self.seqs(),
                "server_name": self.core.get("company_name")}

    def device_for(self, authorization: str, ip: str = "") -> tuple[dict, FieldCipher]:
        scheme, _, value = (authorization or "").partition(" ")
        device_id, _, secret = value.partition(":")
        if scheme != "Aegis-Sync" or not device_id or not secret or not self.enabled():
            raise SyncError("Nicht angemeldet.", 401)
        row = self.db.one("SELECT * FROM sync_devices WHERE id = ? AND revoked = 0", (device_id,))
        if not row or not secrets.compare_digest(row["secret_hash"], _hash(secret)):
            raise SyncError("Dieses Gerät ist nicht (mehr) gekoppelt.", 401)
        self.db.x("UPDATE sync_devices SET last_seen = ?, last_ip = ? WHERE id = ?", (now(), ip, device_id))
        return row, FieldCipher(secret)

    def devices(self) -> list[dict]:
        if not self.enabled():
            return []
        return self.db.q("SELECT id, name, node, created_at, last_seen, last_ip, revoked FROM sync_devices "
                         "ORDER BY created_at")

    def revoke(self, device_id: str) -> None:
        if self.enabled():
            self.db.x("UPDATE sync_devices SET revoked = 1 WHERE id = ?", (device_id,))

    # -- Mac: Kopplung
    def client(self) -> dict | None:
        if not self.enabled():
            return None
        return self.db.one("SELECT * FROM sync_client WHERE id = 1")

    def is_client(self) -> bool:
        try:
            return self.client() is not None
        except Exception:  # noqa: BLE001
            return False

    def save_client(self, url: str, creds: dict, pushed: dict[str, int] | None = None) -> None:
        with self.db.tx():
            self.db.x("DELETE FROM sync_client")
            self.db.x("INSERT INTO sync_client(id, url, device_id, secret, server_node, server_name, connected_at) "
                      "VALUES(1,?,?,?,?,?,?)",
                      (url, creds["device_id"], self.core.keys.encrypt(creds["secret"]), creds.get("server_node", ""),
                       creds.get("server_name", ""), now()))
            self.db.x("DELETE FROM sync_cursors")
            local = self.seqs()
            names = set(local) | set(creds.get("seqs", {}))
            for name in names:
                self.db.x("INSERT INTO sync_cursors(db, pulled, pushed) VALUES(?,?,?)",
                          (name, int(creds.get("seqs", {}).get(name, 0)),
                           int((pushed or local).get(name, local.get(name, 0)))))

    def disconnect(self) -> None:
        if self.enabled():
            with self.db.tx():
                self.db.x("DELETE FROM sync_client")
                self.db.x("DELETE FROM sync_cursors")

    def _http(self, base: str) -> "httpx.Client":
        if self.client_factory:
            return self.client_factory(base)
        import httpx

        # Tailscale-IP-Adressen sind durch WireGuard fest einem Gerät zugeordnet; dort zeigt „tailscale serve“ das
        # Zertifikat des *.ts.net-Namens, das zur nackten IP nicht passt. Überall sonst wird das Zertifikat geprüft.
        verify = not _tailnet_ip(urlparse(base).hostname or "")
        return httpx.Client(base_url=base, verify=verify, timeout=httpx.Timeout(30.0, read=300.0, write=300.0),
                            follow_redirects=False, headers={"User-Agent": f"Aegis/{__version__} (Abgleich)"})

    def remote(self, method: str, path: str, payload: dict | None = None, timeout: float | None = None) -> dict:
        """Eine kleine Anfrage an den gekoppelten Pi mit dem Gerätezugang (z. B. Stand seiner Updates).
        ``timeout``: kürzer warten (z. B. Leitstand, der alle paar Sekunden fragt)."""
        row = self.client()
        if not row:
            raise SyncError("Dieses Gerät ist mit keinem Server gekoppelt.", 409)
        headers, _ = self._auth(row)
        client = None
        try:
            client = self._http(row["url"])
            extra = {"timeout": timeout} if timeout else {}
            response = client.request(method, path, headers=headers, json=payload, **extra)
        except Exception as exc:  # noqa: BLE001 – Netzwerk
            raise SyncError(f"Pi nicht erreichbar ({type(exc).__name__}).", 503) from exc
        finally:
            if client is not None:
                client.close()
        if response.status_code == 404:
            raise SyncError("Der Pi kennt das noch nicht – er läuft mit einer älteren Ægis-Version.", 404)
        self._check(response)
        return response.json()

    def download(self, path: str, target: Path, limit: int, deadline: float | None = None) -> str:
        """Eine Datei vom gekoppelten Pi laden (Gerätezugang) – gibt die SHA-256-Prüfsumme zurück.

        ``deadline``: höchstens so viele Sekunden für den ganzen Download. Ohne diese Grenze kann ein Download, der nur
        noch tröpfelt (z. B. während der Pi neu startet), stundenlang laufen – der Lesetimeout greift ja nur, wenn gar
        nichts mehr kommt."""
        row = self.client()
        if not row:
            raise SyncError("Dieses Gerät ist mit keinem Server gekoppelt.", 409)
        headers, _ = self._auth(row)
        digest, size = hashlib.sha256(), 0
        until = time.monotonic() + deadline if deadline else None
        client = None
        try:
            client = self._http(row["url"])
            with client.stream("GET", path, headers=headers) as response:
                if response.status_code == 404:
                    raise SyncError("Der Pi hat keinen Quellstand für diese Freigabe.", 404)
                self._check_stream(response)
                with open(target, "wb") as handle:
                    for chunk in response.iter_bytes():
                        size += len(chunk)
                        if size > limit:
                            raise SyncError("Die Datei vom Pi ist zu groß.", 413)
                        if until is not None and time.monotonic() > until:
                            raise SyncError(f"Der Download vom Pi dauert länger als {round(deadline / 60)} Minuten "
                                            f"(erst {size // 1024} KB angekommen).", 504)
                        digest.update(chunk)
                        handle.write(chunk)
        except SyncError:
            target.unlink(missing_ok=True)
            raise
        except Exception as exc:  # noqa: BLE001 – Netzwerk
            target.unlink(missing_ok=True)
            raise SyncError(f"Pi nicht erreichbar ({type(exc).__name__}).", 503) from exc
        finally:
            if client is not None:
                client.close()
        return digest.hexdigest()

    def _auth(self, client_row: dict) -> tuple[dict, FieldCipher]:
        secret = self.core.keys.decrypt(client_row["secret"])
        return {"Authorization": f"Aegis-Sync {client_row['device_id']}:{secret}"}, FieldCipher(secret)

    def _cursor(self, name: str) -> dict:
        row = self.db.one("SELECT * FROM sync_cursors WHERE db = ?", (name,))
        if not row:
            self.db.x("INSERT OR IGNORE INTO sync_cursors(db, pulled, pushed) VALUES(?, 0, 0)", (name,))
            row = {"db": name, "pulled": 0, "pushed": 0}
        return row

    def sync_once(self) -> dict:
        """Ein Durchgang: erst eigene Änderungen zum Pi, dann seine zum Mac – für alle Datenbanken."""
        with self._lock:
            row = self.client()
            if not row:
                return {"ok": False, "message": "Nicht gekoppelt."}
            headers, cipher = self._auth(row)
            totals = {"sent": 0, "received": 0, "conflicts": 0}
            client = None
            try:
                client = self._http(row["url"])
                done: set[str] = set()
                while True:
                    names = [n for n in self.databases() if n not in done]
                    if not names:
                        break
                    for name in names:
                        done.add(name)
                        if name in self.databases():  # eben gelöschte Wissensdatenbank überspringen
                            self._sync_db(client, headers, cipher, name, totals)
            except SyncError as exc:
                self._error(str(exc))
                raise
            except Exception as exc:  # noqa: BLE001 – Netzwerk
                message = f"Pi nicht erreichbar ({type(exc).__name__}) – Ægis arbeitet lokal weiter."
                self._error(message)
                raise SyncError(message, 503) from exc
            finally:
                if client is not None:
                    client.close()
            self.db.x("UPDATE sync_client SET last_ok = ?, last_error = '' WHERE id = 1", (now(),))
            return {"ok": True, **totals}

    def _error(self, message: str) -> None:
        try:
            self.db.x("UPDATE sync_client SET last_error = ?, last_error_at = ? WHERE id = 1", (message[:300], now()))
        except Exception:  # noqa: BLE001
            pass

    def _sync_db(self, client: "httpx.Client", headers: dict, cipher: FieldCipher, name: str, totals: dict) -> None:
        db, kind = self.database(name)
        cursor = self._cursor(name)
        # Eigene Änderungen schicken
        since = int(cursor["pushed"])
        while True:
            batch = export_changes(db, kind, since, exclude_src="__server__", keys=self.core.keys, cipher=cipher)
            own = [c for c in batch["changes"]]
            if own:
                response = client.post("/api/sync/changes", params={"db": name}, headers=headers,
                                       json={"changes": own})
                if response.status_code == 404 and name != "main":
                    # Der Pi kennt diese Wissensdatenbank (noch) nicht – sonst blieben alle weiteren Datenbanken
                    # hängen. Nichts gilt als gesendet; „Alles nachholen“ bringt die Datenbank selbst hinterher.
                    log.warning("Abgleich: %s gibt es auf dem Server nicht – später erneut", name)
                    return
                self._check(response)
                totals["sent"] += len(own)
                totals["conflicts"] += response.json().get("conflicts", 0)
            since = batch["next"]
            self.db.x("UPDATE sync_cursors SET pushed = ? WHERE db = ?", (since, name))
            if not batch["more"]:
                break
        # Änderungen vom Pi holen
        pulled = int(cursor["pulled"])
        while True:
            response = client.get("/api/sync/changes", params={"db": name, "since": pulled}, headers=headers)
            if response.status_code == 404 and name != "main":
                return  # Wissensdatenbank gibt es auf dem Pi (noch) nicht
            self._check(response)
            data = response.json()
            if name == "main":
                self._note_hub_version(data.get("version"))
            result = apply_changes(db, kind, data.get("changes", []), src="__server__", keys=self.core.keys,
                                   cipher=cipher, db_name=name)
            self.after_apply(kind, name, result)
            totals["received"] += result.applied
            pulled = int(data.get("next", pulled))
            self.db.x("UPDATE sync_cursors SET pulled = ? WHERE db = ?", (pulled, name))
            # Was wir eben übernommen haben, ist schon auf dem Pi: nicht zurückschicken
            if not data.get("more"):
                break

    def _note_hub_version(self, version: Any) -> None:
        """Neue Ægis-Version auf dem Pi: einmal „Alles nachholen“. Eine ältere Fassung überspringt Zeilen aus Tabellen,
        die sie noch nicht kennt (z. B. das KI-Team) – nach ihrem Update holt der Vergleich sie nach."""
        if not isinstance(version, str) or not version:
            return
        row = self.client() or {}
        if row.get("hub_version") == version:
            return
        self.db.x("UPDATE sync_client SET hub_version = ?, last_full = NULL WHERE id = 1", (version[:40],))
        log.info("Abgleich: Pi läuft jetzt mit %s – alles nachholen", version)

    @staticmethod
    def _check(response: "httpx.Response") -> None:
        if response.status_code == 200:
            return
        try:
            detail = response.json().get("detail", "")
        except Exception:  # noqa: BLE001
            detail = ""
        raise SyncError(detail or f"Der Pi antwortet mit Fehler {response.status_code}.", response.status_code)

    def after_apply(self, kind: str, name: str, result: ApplyResult) -> None:
        """Folgen übernommener Änderungen: Suchindex neu laden, gelöschte Wissensdatenbanken entfernen, Mitteilungen.
        (Ob der Telegram-Bot neu starten muss, entscheidet der Aufrufer anhand von ``result.settings``.)"""
        if kind == "kb" and result.applied:
            self.core.kb.invalidate(name[3:])
        for kb_id in result.deleted_kbs:
            self.core.kb.drop_files(kb_id)
        if result.new_notifications and not self.is_client():
            for notification_id in result.new_notifications:
                row = self.db.one("SELECT * FROM notifications WHERE id = ?", (notification_id,))
                if row:
                    try:
                        self.core.push.send(row["user_id"], row["text"], row["link"])
                    except Exception:  # noqa: BLE001
                        log.exception("Mitteilung zu übernommener Benachrichtigung")

    # -- Mac: Hintergrund
    def wake(self) -> None:
        if self._wake is not None:
            self._wake.set()

    async def loop(self) -> None:
        """Gleicht ab, solange Ægis läuft: wenige Sekunden nach jeder eigenen Änderung, sonst alle 15 Sekunden
        (Änderungen vom Pi abholen). Ist der Pi nicht erreichbar, wird es seltener versucht – Ægis arbeitet lokal
        einfach weiter."""
        self._wake = asyncio.Event()
        last_seq, last_run, pause = -1, 0.0, 0.0
        while True:
            try:
                await asyncio.wait_for(self._wake.wait(), timeout=3.0)
                forced = True
            except asyncio.TimeoutError:
                forced = False
            self._wake.clear()
            try:
                if not self.is_client():
                    continue
                await self._client_housekeeping()
                changed = local_seq(self.db) != last_seq
                due = time.monotonic() - last_run >= max(PULL_SECONDS, pause)
                if not (forced or due or (changed and time.monotonic() - last_run >= pause)):
                    continue
                last_run = time.monotonic()
                self.status["running"] = True
                await asyncio.to_thread(self.sync_once)
                last_seq, pause = local_seq(self.db), 0.0
                if self.full_due():
                    await asyncio.to_thread(self.full_check_quietly)
                    last_seq = local_seq(self.db)
            except SyncError:
                pause = min(max(pause * 2, 30.0), 300.0)
            except Exception:  # noqa: BLE001
                log.exception("Abgleich")
                pause = 120.0
            finally:
                self.status["running"] = False

    async def _client_housekeeping(self) -> None:
        """Als gekoppelter Mac läuft der Telegram-Bot nur auf dem Pi – sonst antworteten zwei Bots."""
        telegram = self.core.telegram
        if telegram is not None and getattr(telegram, "running", False):
            await telegram.stop()

    # -- Mac: alles nachholen
    def full_due(self) -> bool:
        if time.monotonic() < getattr(self, "_full_retry", 0.0) or self._full.get("state") == "laeuft":
            return False
        row = self.client()
        if not row:
            return False
        last = row.get("last_full")
        return (not last or int(row.get("full_version") or 0) < FULL_CHECK_VERSION
                or now() - float(last) >= FULL_CHECK_SECONDS)

    def full_check_quietly(self) -> None:
        """Für den Hintergrund: Fehler nur merken und in einer Stunde erneut versuchen."""
        try:
            self.full_check()
        except SyncError as exc:
            self._full_retry = time.monotonic() + FULL_RETRY_SECONDS
            log.info("Alles nachholen: %s", exc)
        except Exception:  # noqa: BLE001
            self._full_retry = time.monotonic() + FULL_RETRY_SECONDS
            log.exception("Alles nachholen")

    def start_full_check(self) -> dict:
        if not self.is_client():
            raise SyncError("Dieses Gerät ist mit keinem Server gekoppelt.", 409)
        with self._lock:
            if self._full.get("state") == "laeuft":
                return dict(self._full)
            self._full = {"state": "laeuft", "message": "Bestände werden verglichen …", "started_at": now()}
        thread = threading.Thread(target=self.full_check_quietly, daemon=True, name="aegis-nachholen")
        thread.start()
        self._full_thread = thread
        return dict(self._full)

    def wait_full(self, timeout: float | None = None) -> dict:
        thread = getattr(self, "_full_thread", None)
        if thread is not None:
            thread.join(timeout)
        return dict(self._full)

    def full_check(self) -> dict:
        """„Alles nachholen“: Beide Seiten vergleichen, welche Zeilen sie kennen – in jeder Datenbank. Was dem Pi fehlt,
        schickt dieses Gerät erneut; was hier fehlt, holt es gezielt vom Pi. Danach ein normaler Abgleich.

        Repariert Bestände, die früher unterwegs verloren gingen (z. B. die ältesten Nachrichten großer WhatsApp-Chats,
        Wissensdatenbanken, die der Pi nicht kannte) – und läuft danach einmal täglich als Sicherheitsnetz."""
        with self._lock:
            row = self.client()
            if not row:
                raise SyncError("Dieses Gerät ist mit keinem Server gekoppelt.", 409)
            self._full = {"state": "laeuft", "message": "Bestände werden verglichen …", "started_at": now()}
            headers, cipher = self._auth(row)
            report: dict[str, Any] = {"sent": 0, "fetched": 0, "databases": {}, "skipped": []}
            totals = {"sent": 0, "received": 0, "conflicts": 0}
            client = None
            try:
                client = self._http(row["url"])
                done: set[str] = set()
                while True:  # Die Hauptdatenbank zuerst – danach kennt der Pi auch alle Wissensdatenbanken
                    names = [n for n in self.databases() if n not in done]
                    if not names:
                        break
                    for name in names:
                        done.add(name)
                        if name not in self.databases():
                            continue
                        self._full.update(message=f"Vergleiche {self._label(name)} …")
                        part = self._full_db(client, headers, cipher, name, totals)
                        if part is None:
                            report["skipped"].append(name)
                            continue
                        report["sent"] += part["sent"]
                        report["fetched"] += part["fetched"]
                        if part["sent"] or part["fetched"]:
                            report["databases"][name] = part
            except SyncError as exc:
                self._full = {"state": "fehler", "message": str(exc), "finished_at": now()}
                raise
            except Exception as exc:  # noqa: BLE001 – Netzwerk
                message = f"Pi nicht erreichbar ({type(exc).__name__}) – „Alles nachholen“ läuft später erneut."
                self._full = {"state": "fehler", "message": message, "finished_at": now()}
                raise SyncError(message, 503) from exc
            finally:
                if client is not None:
                    client.close()
            report["checked_at"] = now()
            self.db.x("UPDATE sync_client SET last_full = ?, full_version = ?, full_result = ?, last_ok = ?, "
                      "last_error = '' WHERE id = 1",
                      (report["checked_at"], FULL_CHECK_VERSION, json.dumps(report), now()))
            if report["sent"] or report["fetched"]:
                self.core.audit("sync_full", f"Alles nachholen: {report['sent']} an den Server nachgeliefert, "
                                             f"{report['fetched']} vom Server geholt")
            self._full = {"state": "fertig", "message": "Alles ist auf beiden Seiten vorhanden.",
                          "finished_at": now(), **{k: report[k] for k in ("sent", "fetched")}}
            return report

    def _label(self, name: str) -> str:
        if name == "main":
            return "Hauptdatenbank (Chats, WhatsApp, Aufgaben …)"
        kb = self.db.one("SELECT name FROM knowledge_bases WHERE id = ?", (name[3:],))
        return f"Wissensdatenbank „{kb['name']}“" if kb else name

    def _remote_inventory(self, client: "httpx.Client", headers: dict, name: str) -> dict[str, tuple[int, int]] | None:
        known: dict[str, tuple[int, int]] = {}
        after = ""
        while True:
            response = client.get("/api/sync/inventory", params={"db": name, "after": after, "limit": INVENTORY_PAGE},
                                  headers=headers)
            if response.status_code == 404:
                detail = ""
                try:
                    detail = response.json().get("detail", "")
                except Exception:  # noqa: BLE001
                    pass
                if name != "main" and detail == "Unbekannte Datenbank.":
                    return None  # Wissensdatenbank kommt mit dem nächsten Durchgang
                raise SyncError("Der Pi kann „Alles nachholen“ noch nicht – er aktualisiert sich selbst; danach "
                                "läuft es von allein.", 404)
            self._check(response)
            data = response.json()
            for item in data.get("items", []):
                known[str(item[0])] = (int(item[1]), int(item[2]) if len(item) > 2 else 0)
            if not data.get("more"):
                return known
            after = str(data.get("next", ""))

    def _full_db(self, client: "httpx.Client", headers: dict, cipher: FieldCipher, name: str,
                 totals: dict) -> dict | None:
        db, kind = self.database(name)
        remote = self._remote_inventory(client, headers, name)
        if remote is None:
            return None
        infos = describe(db, kind)
        rank = {table: index for index, table in enumerate(order(infos))}
        local = db.q("SELECT gid, tbl, pk, deleted, alias, seq FROM sync_rows")
        known_here = {r["gid"] for r in local}
        cursor = self._cursor(name)
        # 1. Was dem Pi fehlt: neu nummerieren, damit der normale Abgleich es (Eltern zuerst) noch einmal schickt.
        #    Was nach dem letzten Senden entstand, schickt der normale Abgleich ohnehin.
        missing = []
        for r in local:
            if r["alias"] or r["deleted"] or r["pk"] is None or r["gid"] in remote or r["tbl"] not in infos \
                    or r["seq"] > int(cursor["pushed"]):
                continue
            if r["tbl"] == "settings" and any(r["gid"] == f"t:settings:{k}" for k in LOCAL_SETTINGS):
                continue
            info = infos[r["tbl"]]
            if not db.val(f'SELECT 1 FROM "{info.name}" WHERE "{info.pk}" = ?', (_pk_value(info, r["pk"]),)):
                continue
            missing.append(r)
        missing.sort(key=lambda r: (rank.get(r["tbl"], 999), r["gid"]))
        if missing:
            with db.tx():
                for r in missing:
                    db.x("UPDATE sync_rows SET seq = ?, src = '' WHERE gid = ?", (_next_seq(db), r["gid"]))
        # 2. Was hier fehlt: gezielt vom Pi holen
        wanted = [gid for gid, (live, seq) in remote.items()
                  if live and gid not in known_here and seq <= int(cursor["pulled"])]
        fetched, fetched_tables = 0, {}
        for start in range(0, len(wanted), BATCH_ROWS):
            response = client.post("/api/sync/fetch", params={"db": name}, headers=headers,
                                   json={"gids": wanted[start:start + BATCH_ROWS]})
            self._check(response)
            changes = response.json().get("changes", [])
            result = apply_changes(db, kind, changes, src="__server__", keys=self.core.keys, cipher=cipher,
                                   db_name=name)
            self.after_apply(kind, name, result)
            fetched += result.applied
            for change in changes:
                if isinstance(change, dict) and change.get("t") in result.tables:
                    fetched_tables[change["t"]] = fetched_tables.get(change["t"], 0) + 1
        # 3. Normaler Abgleich dieser Datenbank: schickt das eben neu Nummerierte
        self._full.update(message=f"Übertrage fehlende Einträge ({self._label(name)}) …")
        before = totals["sent"]
        self._sync_db(client, headers, cipher, name, totals)
        tables: dict[str, int] = {}
        for r in missing:
            tables[r["tbl"]] = tables.get(r["tbl"], 0) + 1
        return {"sent": len(missing), "fetched": fetched, "pushed": totals["sent"] - before, "tables": tables,
                "fetched_tables": fetched_tables}

    def full_status(self) -> dict:
        row = self.client() if self.enabled() else None
        result: dict[str, Any] = dict(self._full)
        if row:
            result["last_full"] = row.get("last_full")
            try:
                result["last_result"] = json.loads(row.get("full_result") or "{}")
            except ValueError:
                result["last_result"] = {}
        return result

    def overview(self) -> dict:
        enabled = self.enabled()
        client = self.client() if enabled else None
        result: dict[str, Any] = {"enabled": enabled, "node": self.node() if enabled else "",
                                  "role": "client" if client else ("server" if enabled and self.devices() else "aus"),
                                  "job": dict(self._job), "running": self.status.get("running", False)}
        if client:
            pending = 0
            for name in self.databases():
                db, _ = self.database(name)
                pending += int(db.val("SELECT count(*) FROM sync_rows WHERE seq > ? AND src = '' AND alias = 0",
                                      (self._cursor(name)["pushed"],)) or 0)
            result["client"] = {"url": client["url"], "server_name": client["server_name"],
                                "connected_at": client["connected_at"], "last_ok": client["last_ok"],
                                "last_error": client["last_error"], "last_error_at": client["last_error_at"],
                                "pending": pending}
            result["full"] = self.full_status()
        return result

    # -- Mac: mit einem bestehenden Pi koppeln (Stand vom Pi übernehmen)
    def job(self) -> dict:
        return dict(self._job)

    def start_connect(self, address: str, email: str, password: str, name: str) -> dict:
        base = check_address(address)
        with self._lock:
            if self._job.get("state") == "laeuft":
                raise SyncError("Die Kopplung läuft bereits.", 409)
            self._job = {"state": "laeuft", "message": "Verbindung zum Pi …", "started_at": now()}
        thread = threading.Thread(target=self._connect, args=(base, email, password, name), daemon=True,
                                  name="aegis-kopplung")
        thread.start()
        self._thread = thread
        return self.job()

    def wait_job(self, timeout: float | None = None) -> dict:
        thread = getattr(self, "_thread", None)
        if thread is not None:
            thread.join(timeout)
        return self.job()

    def _connect(self, base: str, email: str, password: str, name: str) -> None:
        from .migration import MigrationError

        try:
            result = self.connect(base, email, password, name)
        except SyncError as exc:
            self._job = {"state": "fehler", "message": str(exc)}
            return
        except MigrationError as exc:
            self._job = {"state": "fehler", "message": str(exc)}
            return
        except Exception as exc:  # noqa: BLE001
            log.exception("Kopplung")
            self._job = {"state": "fehler", "message": f"Die Kopplung ist fehlgeschlagen: {exc}"}
            return
        self._job = {"state": "fertig", "message": "Gekoppelt.", **result}

    def connect(self, base: str, email: str, password: str, name: str) -> dict:
        """Koppelt mit dem Pi und übernimmt dessen Stand (die bisherigen Daten dieses Geräts bleiben als Sicherung)."""
        from .migration import install_snapshot

        client = self._http(base)
        try:
            self._job.update(message="Anmeldung am Pi …")
            response = client.post("/api/sync/pair", json={"email": email, "password": password, "name": name})
            self._check(response)
            creds = response.json()
            headers = {"Authorization": f"Aegis-Sync {creds['device_id']}:{creds['secret']}"}
            cipher = FieldCipher(creds["secret"])
            self._job.update(message="Der Pi verpackt seinen Stand …")
            response = client.post("/api/sync/snapshot", headers=headers)
            self._check(response)
            offer = response.json()
            manifest = json.loads(cipher.open(offer["manifest"], "snapshot"))
            work = self.core.config.data_dir / f"umzug-ausgang-{secrets.token_hex(6)}"
            work.mkdir(mode=0o700)
            try:
                staged = []
                total = sum(f["size"] for f in manifest["files"]) or 1
                received = 0
                for index, entry in enumerate(manifest["files"]):
                    path = work / f"{index:03d}.db"
                    digest = hashlib.sha256()
                    with client.stream("GET", f"/api/sync/snapshot/{offer['token']}/files/{index}",
                                       headers=headers) as stream:
                        self._check_stream(stream)
                        with path.open("wb") as fh:
                            for chunk in stream.iter_bytes():
                                fh.write(chunk)
                                digest.update(chunk)
                                received += len(chunk)
                                self._job.update(message="Daten vom Pi werden geladen …",
                                                 progress=round(100 * received / total))
                    if digest.hexdigest() != entry["sha256"]:
                        raise SyncError("Eine Datei kam beschädigt an. Bitte erneut koppeln.")
                    staged.append((entry["name"], path))
                self._job.update(message="Daten werden mit dem Schlüssel dieses Macs verschlüsselt …")
                summary = install_snapshot(self.core, staged, manifest)  # vergibt auch eine eigene Gerätekennung
            finally:
                shutil.rmtree(work, ignore_errors=True)
                try:
                    client.delete(f"/api/sync/snapshot/{offer['token']}", headers=headers)
                except Exception:  # noqa: BLE001 – räumt der Pi sonst selbst auf
                    pass
            node = self.node()
            self.save_client(base, {**creds, "seqs": manifest.get("seqs", creds.get("seqs", {}))})
            self.core.audit("sync_connected", f"Mit {base} gekoppelt")
            return {"server_url": base, "server_name": creds.get("server_name", ""), "summary": summary, "node": node}
        finally:
            client.close()

    def finish_pairing(self, base: str, creds: dict, pushed: dict[str, int]) -> None:
        """Nach einem Umzug mit Kopplung: Zugang zum Pi speichern. ``pushed`` ist der Stand dieses Geräts beim
        Verpacken – alles danach Geänderte schickt der erste Abgleich hinterher."""
        self.save_client(check_address(base) if base else base, creds, pushed)
        self.core.audit("sync_connected", f"Mit {base} gekoppelt (Umzug)")

    @staticmethod
    def _check_stream(stream: "httpx.Response") -> None:
        if stream.status_code != 200:
            stream.read()
            SyncService._check(stream)


def device_name() -> str:
    try:
        host = socket.gethostname().split(".")[0]
    except OSError:  # pragma: no cover
        host = ""
    app = "Windows-App" if os.name == "nt" else "Mac-App"
    return f"{app} ({host})" if host else app
