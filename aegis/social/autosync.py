"""Automatischer Abgleich: WhatsApp-Chats ohne täglichen Export aktuell halten.

Drei Quellen, alle ohne Verbindung zu WhatsApp und ohne Risiko für die Nummer:

* ``mac`` – die offizielle App **WhatsApp für Mac** speichert alle Chats in einer lokalen Datenbank. Die Mac-App
  von Ægis liest neue Nachrichten daraus im eingestellten Takt (Standard: alle 5 Minuten), solange sie läuft.
  Über den Abgleich Mac ↔ Pi landen sie auch auf dem Pi und auf dem iPhone.
* ``windows`` – **WhatsApp für Windows** (Microsoft Store, Beta, alte Installation): Ægis findet den Ordner selbst und
  sagt ehrlich, ob die Chats lesbar sind. Meist sind sie verschlüsselt – dann schlägt Ægis iPhone-Backup oder
  Eingangsordner vor (siehe ``wadb.inspect_windows``).
* ``iphone`` – ein **unverschlüsseltes iPhone-Backup** (Finder auf dem Mac, „Apple-Geräte“/iTunes unter Windows) hat
  dieselbe Datenbank (mit dem ganzen Verlauf). Ægis liest nach jedem neuen Backup nach.
* ``ordner`` – ein **Eingangsordner** für Exporte (Standard: ``Ægis/WhatsApp-Eingang``). Was dort landet – etwa über
  „Chat exportieren“ → „In Dateien sichern“ in iCloud Drive –, importiert Ægis selbst.

Jede Quelle gehört einem Nutzer und läuft nur auf dem Rechner, auf dem sie eingerichtet wurde (Hostname), auch wenn
die Einstellung über den Abgleich auf den Pi wandert. Neue Nachrichten werden je Chat ab der zuletzt gelesenen
Nachricht übernommen (``last_pk``); was schon aus einem Export da ist, erkennt Ægis wieder (gleiche Zeit ±2 Minuten,
Absender, Art und Text) und übernimmt es nicht doppelt.
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
import re
import secrets
import socket
import threading
from pathlib import Path

from ..core import Core
from ..db import now
from . import parser, store, wadb
from .store import SocialError

log = logging.getLogger("aegis.social.auto")

KINDS = {"mac": "WhatsApp für Mac", "windows": "WhatsApp für Windows", "iphone": "iPhone-Backup",
         "ordner": "Eingangsordner"}
DEFAULT_INTERVAL = {"mac": 5, "windows": 5, "iphone": 60, "ordner": 10}
INBOX_NAME = "WhatsApp-Eingang"
DUP_WINDOW = 120            # Sekunden: so weit dürfen Export- und Datenbankzeit auseinanderliegen
MAX_FOLDER_FILES = 200
_locks: dict[str, threading.Lock] = {}


def host() -> str:
    return (socket.gethostname() or "").split(".")[0].lower()[:80]


def enabled(core: Core) -> bool:
    return core.get_bool("social_auto")


def local_device(core: Core) -> bool:
    """Läuft das Backend auf dem Gerät des Nutzers (Mac-App, eigener Ægis-Ordner)?"""
    from .. import drops

    return drops.local_folder(core) is not None


def may_configure(core: Core, user: dict) -> bool:
    """Lesen von Ordnern auf dem Server: nur auf dem eigenen Gerät oder für Administratoren."""
    return local_device(core) or user.get("role") == "admin"


def platform() -> str:
    """mac | windows | server – entscheidet, welche Wege die Seite „Automatisch“ zuerst zeigt."""
    import sys

    return "windows" if wadb.is_windows() else "mac" if sys.platform == "darwin" else "server"


def default_inbox(core: Core) -> Path:
    from .. import drops

    return (drops.local_folder(core) or drops.default_folder()) / INBOX_NAME


# --- Ausgabe -----------------------------------------------------------------------------
def _source_out(core: Core, row: dict, with_chats: bool = True) -> dict:
    out = {k: row[k] for k in ("id", "kind", "path", "label", "host", "interval_min", "last_run", "created_at")}
    out["enabled"] = bool(row["enabled"])
    out["kind_label"] = KINDS.get(row["kind"], row["kind"])
    out["options"] = json.loads(row["options"] or "{}")
    out["state"] = json.loads(row["state"] or "{}")
    out["here"] = row["host"] == host()
    out["next_run"] = (row["last_run"] or 0) + row["interval_min"] * 60 if row["enabled"] else None
    if with_chats:
        chats = core.db.q("SELECT * FROM social_source_chats WHERE source_id = ? ORDER BY selected DESC, "
                          "coalesce(last_ts, 0) DESC, title", (row["id"],))
        out["chats"] = [{k: c[k] for k in ("key", "title", "kind", "phone", "relation", "chat_id", "messages",
                                             "last_ts", "error")} | {"selected": bool(c["selected"])} for c in chats]
        out["selected"] = sum(1 for c in chats if c["selected"])
    return out


def sources(core: Core, user: dict) -> list[dict]:
    rows = core.db.q("SELECT * FROM social_sources WHERE user_id = ? ORDER BY created_at", (user["id"],))
    return [_source_out(core, r) for r in rows]


def source_row(core: Core, user: dict, source_id: str) -> dict:
    row = core.db.one("SELECT * FROM social_sources WHERE id = ? AND user_id = ?", (source_id, user["id"]))
    if not row:
        raise SocialError("Quelle nicht gefunden.")
    return row


def overview(core: Core, user: dict) -> dict:
    """Alles für die Seite „Automatisch“: Quellen, Fundorte auf diesem Rechner, Hinweise."""
    configure = may_configure(core, user)
    found = wadb.discover() if configure else []
    mine = sources(core, user)
    known = [(s["kind"], s["path"]) for s in mine if s["here"]]

    def configured(item: dict) -> bool:  # WhatsApp für Windows: Quelle zeigt auf die Datenbank im gefundenen Ordner
        return any(k == item["kind"] and (p == item["path"] or p.startswith(item["path"].rstrip("/\\") + os.sep))
                   for k, p in known)

    return {
        "enabled": enabled(core), "host": host(), "local": local_device(core), "may_configure": configure,
        "platform": platform(), "sources": mine,
        "found": [f | {"configured": configured(f)} for f in found],
        "inbox": str(default_inbox(core)), "kinds": KINDS, "intervals": DEFAULT_INTERVAL,
        "inbox_suggestions": [c | {"path": str(Path(c["path"]) / INBOX_NAME)} for c in wadb.cloud_folders()]
        if configure else [],
        "relations": store.RELATIONS, "me_names": store.profile(core, user)["me_names"],
    }


# --- Einrichten ----------------------------------------------------------------------------
def create_source(core: Core, user: dict, kind: str, path: str = "", options: dict | None = None) -> dict:
    if not enabled(core):
        raise SocialError("Der automatische Abgleich ist ausgeschaltet (Einstellungen → WhatsApp).")
    if kind not in KINDS:
        raise SocialError("Unbekannte Quelle.")
    if not may_configure(core, user):
        raise SocialError("Quellen auf dem Rechner richten Sie in der Ægis-App auf Ihrem Mac oder Windows-PC ein – dieser Server kann "
                          "Ihre WhatsApp-Daten nicht sehen.")
    label = KINDS[kind]
    if kind == "ordner":
        folder = Path(os.path.expandvars(os.path.expanduser(path.strip()))) if path.strip() else default_inbox(core)
        if not path.strip():
            folder.mkdir(parents=True, exist_ok=True)
        if not folder.is_dir():
            raise SocialError(f"Der Ordner „{folder}“ existiert nicht.")
        resolved = str(folder)
        label = f"Eingangsordner {folder.name}"
    else:
        try:
            location = wadb.resolve(kind, path)
        except wadb.WaDbError as exc:
            raise SocialError(str(exc)) from exc
        resolved, label = str(location.path), location.label or label
    duplicate = core.db.one("SELECT id FROM social_sources WHERE user_id = ? AND kind = ? AND path = ? AND host = ?",
                            (user["id"], kind, resolved, host()))
    if duplicate:
        source_id = duplicate["id"]
    else:
        source_id = secrets.token_urlsafe(9)
        defaults = {"new_chats": False} | (options or {})
        core.db.x("INSERT INTO social_sources(id, user_id, kind, path, label, host, enabled, interval_min, options, "
                  "state, created_at, updated_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
                  (source_id, user["id"], kind, resolved, label[:120], host(), 1, DEFAULT_INTERVAL[kind],
                   json.dumps(defaults), "{}", now(), now()))
        core.audit("social_source_created", KINDS[kind], user)
    if kind != "ordner":
        scan(core, user, source_id)
    return _source_out(core, source_row(core, user, source_id))


def update_source(core: Core, user: dict, source_id: str, *, enabled_: bool | None = None, interval_min: int | None = None,
                  options: dict | None = None, chats: list[dict] | None = None) -> dict:
    row = source_row(core, user, source_id)
    fields: dict = {}
    if enabled_ is not None:
        fields["enabled"] = int(bool(enabled_))
    if interval_min is not None:
        fields["interval_min"] = max(1, min(24 * 60, int(interval_min)))
    if options is not None:
        merged = json.loads(row["options"] or "{}") | {k: bool(v) for k, v in options.items() if k == "new_chats"}
        fields["options"] = json.dumps(merged)
    if options is not None or chats:
        _state(core, source_id, fp="")  # geänderte Auswahl: beim nächsten Durchlauf neu lesen
    if fields:
        sets = ", ".join(f"{k} = ?" for k in fields)
        core.db.x(f"UPDATE social_sources SET {sets}, updated_at = ? WHERE id = ?", (*fields.values(), now(), source_id))
    for item in chats or []:
        relation = item.get("relation") if item.get("relation") in store.RELATIONS else None
        core.db.x("UPDATE social_source_chats SET selected = coalesce(?, selected), relation = coalesce(?, relation), "
                  "updated_at = ? WHERE source_id = ? AND key = ?",
                  (None if item.get("selected") is None else int(bool(item["selected"])), relation, now(), source_id,
                   str(item.get("key", ""))))
    return _source_out(core, source_row(core, user, source_id))


def delete_source(core: Core, user: dict, source_id: str) -> None:
    """Beendet den Abgleich. Bereits übernommene Chats bleiben in Ægis."""
    row = source_row(core, user, source_id)
    core.db.x("DELETE FROM social_sources WHERE id = ?", (row["id"],))
    core.audit("social_source_deleted", KINDS.get(row["kind"], row["kind"]), user)


def _state(core: Core, source_id: str, **fields) -> dict:
    row = core.db.one("SELECT state FROM social_sources WHERE id = ?", (source_id,))
    state = json.loads((row or {}).get("state") or "{}") | fields
    core.db.x("UPDATE social_sources SET state = ? WHERE id = ?", (json.dumps(state, ensure_ascii=False), source_id))
    return state


# --- Zuordnung -----------------------------------------------------------------------------
def _norm_phone(value: str) -> str:
    digits = re.sub(r"\D", "", value or "")
    if digits.startswith("00"):
        digits = digits[2:]
    elif digits.startswith("0"):
        digits = "49" + digits[1:]  # nationale Schreibweise: Deutschland als Annahme
    return digits


def _match_contact(core: Core, user: dict, title: str, phone: str) -> dict | None:
    """Vorhandenen Kontakt finden – nur eindeutig über Telefonnummer oder exakten Namen, nie ungefähr."""
    rows = core.db.q("SELECT * FROM social_contacts WHERE user_id = ?", (user["id"],))
    wanted = _norm_phone(phone)
    if wanted:
        hits = [r for r in rows if r["phone"] and _norm_phone(r["phone"]) == wanted]
        if len(hits) == 1:
            return store.contact_out(hits[0])
    low = (title or "").strip().lower()
    exact = [r for r in rows if r["name"].lower() == low or low in [a.lower() for a in json.loads(r["aliases"] or "[]")]]
    return store.contact_out(exact[0]) if len(exact) == 1 else None


def _match_chat(core: Core, user: dict, item: dict) -> dict | None:
    if item["kind"] == "gruppe":
        return core.db.one("SELECT * FROM social_chats WHERE user_id = ? AND kind = 'gruppe' AND title = ? "
                           "ORDER BY message_count DESC LIMIT 1", (user["id"], item["title"]))
    contact = _match_contact(core, user, item["title"], item.get("phone", ""))
    if not contact:
        return None
    return core.db.one("SELECT * FROM social_chats WHERE user_id = ? AND kind = 'einzel' AND contact_id = ? "
                       "ORDER BY message_count DESC LIMIT 1", (user["id"], contact["id"]))


def _me_name(core: Core, user: dict) -> str:
    names = store.profile(core, user)["me_names"]
    if names:
        return names[0]
    return ((user.get("name") or "").split() or ["Ich"])[0][:80]


# --- Datenbank-Quellen (WhatsApp für Mac, iPhone-Backup) --------------------------------------
def scan(core: Core, user: dict, source_id: str) -> dict:
    """Liest nur die Chatliste und schlägt die Auswahl vor – übernimmt noch keine Nachricht."""
    row = source_row(core, user, source_id)
    try:
        location = wadb.resolve(row["kind"], row["path"])
        with wadb.snapshot(location) as reader:
            return _scan_with(core, user, row, reader)
    except wadb.WaDbError as exc:
        _state(core, source_id, error=str(exc), error_at=now())
        raise SocialError(str(exc)) from exc


def _scan_with(core: Core, user: dict, row: dict, reader: wadb.Reader) -> dict:
    source_id = row["id"]
    found = reader.chats()
    options = json.loads(row["options"] or "{}")
    existing = {r["key"]: r for r in core.db.q("SELECT * FROM social_source_chats WHERE source_id = ?", (source_id,))}
    new = 0
    with core.db.tx():
        for item in found:
            if item["key"] in existing:
                core.db.x("UPDATE social_source_chats SET title = ?, phone = ?, messages = ?, last_ts = ?, updated_at = ? "
                          "WHERE id = ?", (item["title"], item["phone"], item["messages"], item["last_ts"], now(),
                                           existing[item["key"]]["id"]))
                continue
            known = _match_chat(core, user, item)
            contact = _match_contact(core, user, item["title"], item["phone"]) if item["kind"] == "einzel" else None
            selected = bool(known) or (item["kind"] == "einzel" and bool(options.get("new_chats")))
            if existing:  # neue Chats nach dem ersten Einrichten: nur mit „neue Chats automatisch aufnehmen“
                new += 1
            core.db.x("INSERT INTO social_source_chats(source_id, key, title, kind, phone, selected, relation, chat_id, "
                      "messages, last_ts, updated_at) VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                      (source_id, item["key"], item["title"], item["kind"], item["phone"], int(bool(selected)),
                       (contact or {}).get("relation") or "sonstige", known["id"] if known else None, item["messages"],
                       item["last_ts"], now()))
    _state(core, source_id, chats_found=len(found), scanned_at=now(), new_chats=new)
    return {"chats": len(found), "new": new}


def _target_chat(core: Core, user: dict, item: dict, me_name: str, platform: str) -> tuple[str, str]:
    """(chat_id, me_name im Chat) – vorhandenen Chat weiterführen oder neu anlegen (mit Kontakt)."""
    if item["chat_id"]:
        row = core.db.one("SELECT id, me_name FROM social_chats WHERE id = ? AND user_id = ?", (item["chat_id"], user["id"]))
        if row:
            return row["id"], row["me_name"] or me_name
    known = _match_chat(core, user, item)
    if known:
        core.db.x("UPDATE social_source_chats SET chat_id = ? WHERE id = ?", (known["id"], item["id"]))
        return known["id"], known["me_name"] or me_name
    contact_id = None
    if item["kind"] == "einzel":
        contact = _match_contact(core, user, item["title"], item["phone"]) or \
            store.create_contact(core, user, item["title"], item["relation"], aliases=[item["title"]])
        contact_id = contact["id"]
        if item["phone"] and not contact.get("phone"):
            core.db.x("UPDATE social_contacts SET phone = ?, updated_at = ? WHERE id = ?", (item["phone"], now(), contact_id))
        if item["title"] not in contact["aliases"]:
            core.db.x("UPDATE social_contacts SET aliases = ?, updated_at = ? WHERE id = ?",
                      (json.dumps([*contact["aliases"], item["title"]], ensure_ascii=False), now(), contact_id))
    chat_id = secrets.token_urlsafe(9)
    core.db.x("INSERT INTO social_chats(id, user_id, contact_id, title, kind, platform, me_name, source_name, imported_at, "
              "updated_at) VALUES(?,?,?,?,?,?,?,?,?,?)",
              (chat_id, user["id"], contact_id, item["title"][:120], item["kind"], platform, me_name,
               KINDS.get(platform, platform), now(), now()))
    core.db.x("UPDATE social_source_chats SET chat_id = ? WHERE id = ?", (chat_id, item["id"]))
    return chat_id, me_name


def _insert_new(core: Core, chat_id: str, me_name: str, messages: list[wadb.DbMessage]) -> list[wadb.DbMessage]:
    """Schreibt neue Nachrichten, ohne doppelt zu übernehmen, was schon aus einem Export da ist."""
    if not messages:
        return []
    first = min(m.message.ts for m in messages) - DUP_WINDOW
    seen: dict[tuple, list[float]] = {}
    for row in core.db.q("SELECT ts, is_me, kind, text FROM social_messages WHERE chat_id = ? AND ts >= ?", (chat_id, first)):
        seen.setdefault((row["is_me"], row["kind"], row["text"][:500]), []).append(row["ts"])
    fresh: list[wadb.DbMessage] = []
    for item in messages:
        m = item.message
        if item.is_me:
            m.sender = me_name
        stamps = seen.get((int(item.is_me), m.kind, m.text[:500]), [])
        if any(abs(ts - m.ts) <= DUP_WINDOW for ts in stamps):
            continue
        fresh.append(item)
    digests = {r["digest"] for r in core.db.q("SELECT digest FROM social_messages WHERE chat_id = ? AND ts >= ?",
                                               (chat_id, first))}
    unique: dict[str, wadb.DbMessage] = {}
    for item in fresh:
        digest = item.message.digest()
        if digest not in digests and digest not in unique:
            unique[digest] = item
    core.db.many("INSERT OR IGNORE INTO social_messages(chat_id, ts, sender, is_me, kind, text, media_name, edited, digest) "
                 "VALUES(?,?,?,?,?,?,?,?,?)",
                 [(chat_id, i.message.ts, i.message.sender, int(i.is_me), i.message.kind, i.message.text, i.message.media,
                   0, digest) for digest, i in unique.items()])
    store._refresh_chat(core, chat_id)
    return list(unique.values())


def _sync_database(core: Core, user: dict, row: dict) -> tuple[dict, list[tuple[str, dict[str, bytes]]]]:
    """Neue Nachrichten aller ausgewählten Chats übernehmen. Liefert (Ergebnis, Medien je Chat)."""
    location = wadb.resolve(row["kind"], row["path"])
    result = {"chats": 0, "added": 0, "new_chats": 0, "touched": []}
    media_jobs: list[tuple[str, dict[str, bytes]]] = []
    fingerprint = _db_fingerprint(location)
    if fingerprint and fingerprint == json.loads(row["state"] or "{}").get("fp"):
        return result | {"unchanged": True}, media_jobs  # WhatsApp hat seit dem letzten Mal nichts geschrieben
    me_name = _me_name(core, user)
    limits = dict(store.media_limits(core))
    with wadb.snapshot(location) as reader:
        result["new_chats"] = _scan_with(core, user, row, reader)["new"]
        items = core.db.q("SELECT * FROM social_source_chats WHERE source_id = ? AND selected = 1 "
                          "ORDER BY coalesce(last_ts, 0) DESC", (row["id"],))
        for item in items:
            try:
                messages = reader.messages(item["key"], item["last_pk"], me_name)
                if not messages:
                    continue
                with core.db.tx():
                    chat_id, chat_me = _target_chat(core, user, item, me_name, row["kind"])
                    fresh = _insert_new(core, chat_id, chat_me, messages)
                    core.db.x("UPDATE social_source_chats SET last_pk = ?, error = '', updated_at = ? WHERE id = ?",
                              (max(m.pk for m in messages), now(), item["id"]))
                result["chats"] += 1
                result["added"] += len(fresh)
                if fresh:
                    result["touched"].append({"title": item["title"], "added": len(fresh), "chat_id": chat_id,
                                              "contact_id": core.db.val("SELECT contact_id FROM social_chats WHERE id = ?",
                                                                        (chat_id,))})
                # Medien der neuen Nachrichten: die neuesten zuerst, im Rahmen der Grenzen je Durchlauf
                media: dict[str, bytes] = {}
                for entry in reversed(fresh):
                    kind = entry.message.kind
                    if kind not in store.MEDIA_KINDS or not entry.media_path or limits.get(kind, 0) <= 0:
                        continue
                    data = reader.read_media(entry.media_path)
                    if data:
                        media[entry.message.media] = data
                        limits[kind] -= 1
                if media:
                    pending = {k: sum(1 for e in fresh if e.message.kind == k and e.message.media in media)
                               for k in store.MEDIA_KINDS}
                    store._set_media(core, chat_id, state="wartet", total=pending, done={k: 0 for k in store.MEDIA_KINDS},
                                     errors=[], added=len(fresh), merged=True)
                    media_jobs.append((chat_id, media))
            except Exception as exc:  # noqa: BLE001 – ein kaputter Chat hält die anderen nicht auf
                log.exception("Automatischer Abgleich: Chat %s", item["key"])
                core.db.x("UPDATE social_source_chats SET error = ? WHERE id = ?", (str(exc)[:200], item["id"]))
    if result["added"]:
        store.add_me_name(core, user, me_name)
    _state(core, row["id"], fp=fingerprint)
    return result, media_jobs


def _db_fingerprint(location: wadb.Location) -> str:
    """Größe und Änderungszeit von Datenbank und WAL – gleich geblieben heißt: nichts Neues."""
    parts = []
    try:
        database = location.database()
        for path in (database, Path(f"{database}-wal")):
            if path.exists():
                stat = path.stat()
                parts.append(f"{stat.st_size}:{stat.st_mtime_ns}")
    except (OSError, wadb.WaDbError):
        return ""
    return "|".join(parts)


# --- Eingangsordner -----------------------------------------------------------------------
def _folder_files(folder: Path) -> list[Path]:
    files: list[Path] = []
    for path in sorted(folder.iterdir()):
        if path.name.startswith(".") or not path.is_file():
            continue
        if path.suffix.lower() in (".zip", ".txt"):
            files.append(path)
        if len(files) >= MAX_FOLDER_FILES:
            break
    return files


def _guess_me_for(core: Core, user: dict, chat: parser.ParsedChat) -> str:
    names = chat.participants
    me = store._guess_me(core, user, names)
    if not me and not chat.is_group and len(names) == 2 and chat.title in names:
        me = next(n for n in names if n != chat.title)
    return me


def _sync_folder(core: Core, user: dict, row: dict) -> tuple[dict, list[tuple[str, dict[str, bytes]]]]:
    folder = Path(row["path"])
    if not folder.is_dir():
        raise SocialError(f"Der Eingangsordner „{folder}“ fehlt.")
    result = {"chats": 0, "added": 0, "new_chats": 0, "touched": [], "files": 0, "skipped": []}
    media_jobs: list[tuple[str, dict[str, bytes]]] = []
    known = {r["key"]: r for r in core.db.q("SELECT * FROM social_source_chats WHERE source_id = ?", (row["id"],))}
    try:
        files = _folder_files(folder)
    except PermissionError as exc:
        raise SocialError(wadb.permission_hint().replace("die Daten von WhatsApp", "den Eingangsordner")) from exc
    for path in files:
        stat = path.stat()
        fingerprint = f"{stat.st_size}:{int(stat.st_mtime)}"
        entry = known.get(path.name)
        if entry and entry["fingerprint"] == fingerprint:
            continue
        if stat.st_size > core.config.max_media_mb * 1024 * 1024:
            error = f"größer als {core.config.max_media_mb} MB"
            chat = None
        else:
            error, chat = "", None
            try:
                with path.open("rb") as handle:
                    chat = parser.parse_export(path.name, handle, store.media_limits(core))
                if not chat.participants:
                    error = "keine Nachrichten"
            except (parser.ExportError, OSError) as exc:
                error = str(exc)
        chat_id, added = None, 0
        if chat and not error:
            me = _guess_me_for(core, user, chat)
            if not me:
                error = (f"Unklar, welcher Name Sie sind ({', '.join(chat.participants[:4])}). Bitte diesen Chat einmal "
                         "von Hand importieren – danach erkennt Ægis Sie.")
            else:
                relation = entry["relation"] if entry else "sonstige"
                saved, media = store.import_parsed(core, user, chat, me, relation=relation, source="Eingangsordner")
                chat_id, added = saved["id"], saved["media"].get("added", 0)
                result["chats"] += 1
                result["added"] += added
                if added:
                    result["touched"].append({"title": saved["title"], "added": added, "chat_id": chat_id,
                                              "contact_id": saved.get("contact_id")})
                if media:
                    media_jobs.append((chat_id, media))
        if error:
            result["skipped"].append({"file": path.name, "error": error[:200]})
        values = (chat.title if chat else path.stem)[:120], "gruppe" if chat and chat.is_group else "einzel"
        if entry:
            core.db.x("UPDATE social_source_chats SET title = ?, kind = ?, fingerprint = ?, chat_id = coalesce(?, chat_id), "
                      "error = ?, messages = ?, last_ts = ?, updated_at = ? WHERE id = ?",
                      (*values, fingerprint, chat_id, error[:200], len(chat.messages) if chat else 0,
                       max((m.ts for m in chat.messages), default=None) if chat else None, now(), entry["id"]))
        else:
            core.db.x("INSERT INTO social_source_chats(source_id, key, title, kind, selected, chat_id, fingerprint, error, "
                      "messages, last_ts, updated_at) VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                      (row["id"], path.name, *values, 1, chat_id, fingerprint, error[:200],
                       len(chat.messages) if chat else 0, max((m.ts for m in chat.messages), default=None) if chat else None,
                       now()))
        result["files"] += 1
    return result, media_jobs


# --- Ausführen ----------------------------------------------------------------------------
async def run_source(core: Core, user: dict, source_id: str, process_media: bool = True) -> dict:
    """Ein Durchlauf einer Quelle – vom Takt, von „Jetzt abgleichen“ oder aus Telegram."""
    row = source_row(core, user, source_id)
    if row["host"] != host():
        raise SocialError(f"Diese Quelle liegt auf dem Rechner „{row['host']}“ und wird dort abgeglichen, solange Ægis "
                          "dort läuft.")
    lock = _locks.setdefault(source_id, threading.Lock())
    if not lock.acquire(blocking=False):
        raise SocialError("Der Abgleich läuft gerade.")
    try:
        core.db.x("UPDATE social_sources SET last_run = ? WHERE id = ?", (now(), source_id))
        _state(core, source_id, running=True, started_at=now())
        try:
            work = _sync_folder if row["kind"] == "ordner" else _sync_database
            result, media_jobs = await asyncio.to_thread(work, core, user, row)
        except (SocialError, wadb.WaDbError) as exc:
            _state(core, source_id, running=False, ok=False, error=str(exc), error_at=now(), finished_at=now())
            raise SocialError(str(exc)) from exc
        except Exception as exc:  # noqa: BLE001
            log.exception("Automatischer Abgleich")
            _state(core, source_id, running=False, ok=False, error=f"Unerwarteter Fehler: {exc}"[:240], error_at=now(),
                   finished_at=now())
            raise SocialError("Der Abgleich ist fehlgeschlagen.") from exc
        state = _state(core, source_id, running=False, ok=True, error="", finished_at=now(), added=result["added"],
                       chats=result["chats"], touched=result["touched"][:8], skipped=result.get("skipped", [])[:8],
                       new_chats=result.get("new_chats", 0),
                       total_added=json.loads(row["state"] or "{}").get("total_added", 0) + result["added"])
        if result["added"]:
            core.audit("social_auto_synced", f"{KINDS.get(row['kind'])}: {result['added']} neue Nachrichten in "
                                             f"{len(result['touched'])} Chats", user)
    finally:
        lock.release()
    if media_jobs:
        work = _process_media(core, user, media_jobs)
        if process_media:
            await work
        else:  # „Jetzt abgleichen“: Nachrichten sofort zeigen, Sprachnachrichten und Bilder im Hintergrund
            task = asyncio.create_task(work)
            _tasks.add(task)
            task.add_done_callback(_tasks.discard)
    return state | {"media_chats": len(media_jobs)}


_tasks: set[asyncio.Task] = set()


async def _process_media(core: Core, user: dict, jobs: list[tuple[str, dict[str, bytes]]]) -> None:
    for chat_id, media in jobs:
        try:
            await store.process_media(core, user, chat_id, media)
        except Exception:  # noqa: BLE001
            log.exception("Medien des automatischen Abgleichs")
            store._set_media(core, chat_id, state="fehler", finished_at=now())


async def run_user(core: Core, user: dict) -> list[dict]:
    """Alle Quellen eines Nutzers auf diesem Rechner sofort abgleichen (Telegram, Chat)."""
    out = []
    for row in core.db.q("SELECT * FROM social_sources WHERE user_id = ? AND enabled = 1", (user["id"],)):
        if row["host"] != host():
            out.append({"source": _source_out(core, row, False), "remote": True})
            continue
        try:
            out.append({"source": _source_out(core, row, False), "result": await run_source(core, user, row["id"])})
        except SocialError as exc:
            out.append({"source": _source_out(core, row, False), "error": str(exc)})
    return out


async def run_due(core: Core) -> int:
    """Vom Hintergrunddienst: fällige Quellen dieses Rechners abgleichen."""
    if not enabled(core):
        return 0
    count = 0
    for row in core.db.q("SELECT * FROM social_sources WHERE enabled = 1 AND host = ?", (host(),)):
        if (row["last_run"] or 0) + row["interval_min"] * 60 > now():
            continue
        user = core.db.one("SELECT * FROM users WHERE id = ?", (row["user_id"],))
        if not user or not store.allowed(core, user):
            continue
        try:
            await run_source(core, user, row["id"])
            count += 1
        except SocialError as exc:
            log.info("Automatischer Abgleich %s: %s", row["kind"], exc)
    return count


async def loop(core: Core) -> None:
    await asyncio.sleep(15)
    while True:
        try:
            await run_due(core)
        except Exception:  # noqa: BLE001
            log.exception("Automatischer WhatsApp-Abgleich")
        await asyncio.sleep(60)


def status_text(core: Core, user: dict) -> str:
    """Kurzer Stand für Telegram und Chat."""
    rows = core.db.q("SELECT * FROM social_sources WHERE user_id = ? ORDER BY created_at", (user["id"],))
    if not rows:
        return ("Noch kein automatischer Abgleich eingerichtet. Öffnen Sie Ægis auf dem Mac oder PC → WhatsApp → "
                "Automatisch: Ægis findet dort selbst, woher es neue Nachrichten lesen kann (WhatsApp für Mac, "
                "iPhone-Backup, Eingangsordner), ohne dass Sie exportieren müssen.")
    lines = ["Automatischer WhatsApp-Abgleich:"]
    for row in rows:
        src = _source_out(core, row)
        st = src["state"]
        when = f"zuletzt {_clock(src['last_run'])}" if src["last_run"] else "noch nie gelaufen"
        status = "aus" if not src["enabled"] else ("Fehler: " + st["error"]) if st.get("error") else \
            f"{st.get('added', 0)} neue Nachrichten beim letzten Mal"
        lines.append(f"• {src['label']} auf „{src['host']}“ – {src['selected']} Chats, alle {src['interval_min']} Min., "
                     f"{when}, {status}")
    return "\n".join(lines)


def _clock(ts: float | None) -> str:
    import time as _time

    return _time.strftime("%d.%m. um %H:%M", _time.localtime(ts)) if ts else ""
