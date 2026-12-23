"""Ablage des WhatsApp-Agenten: Import, Kontakte, Chats, Nachrichten, Medien und Löschen.

Alles liegt in der SQLCipher-Datenbank (AES-256) und gehört genau einem Nutzer. Keine Abfrage liefert Daten
eines anderen Nutzers – auch nicht für Administratoren.
"""
from __future__ import annotations

import asyncio
import io
import json
import logging
import re
import secrets
import time
from dataclasses import dataclass

from ..core import Core
from ..db import now
from . import parser

log = logging.getLogger("aegis.social")

RELATIONS = {
    "familie": "Familie", "partner": "Partnerschaft", "freunde": "Freunde", "arbeit": "Arbeit",
    "bekannte": "Bekannte", "sonstige": "Sonstige",
}
# Wie oft man sich ungefähr melden möchte (Tage) – Vorgabe je Beziehung, je Kontakt änderbar
DEFAULT_TARGET_DAYS = {"partner": 1, "familie": 7, "freunde": 14, "arbeit": 30, "bekannte": 60, "sonstige": 90}
PENDING_TTL = 1800
MEDIA_KINDS = ("audio", "video", "bild")


class SocialError(Exception):
    """Fehler mit einer für Nutzer verständlichen Meldung."""


# --- Rechte ------------------------------------------------------------------------
def allowed_roles(core: Core) -> list[str]:
    return [r for r in core.get("social_roles").split(",") if r]


def allowed(core: Core, user: dict | None) -> bool:
    return bool(user) and core.get_bool("social_enabled") and user["role"] in allowed_roles(core)


def wall_now() -> float:
    """Jetzt als Wanduhr-Sekunden (Ortszeit als UTC) – passend zu den Zeitstempeln der Exporte."""
    return time.time() + (time.localtime().tm_gmtoff or 0)


# --- Profil (wer bin ich in den Chats?) ---------------------------------------------
def profile(core: Core, user: dict) -> dict:
    row = core.db.one("SELECT * FROM social_profiles WHERE user_id = ?", (user["id"],))
    if not row:
        return {"me_names": [], "analysis": {}, "analysis_at": None}
    return {"me_names": json.loads(row["me_names"] or "[]"), "analysis": json.loads(row["analysis"] or "{}"),
            "analysis_at": row["analysis_at"]}


def _save_profile(core: Core, user: dict, **fields) -> None:
    current = profile(core, user)
    current.update(fields)
    core.db.x("INSERT INTO social_profiles(user_id, me_names, analysis, analysis_at, updated_at) VALUES(?,?,?,?,?) "
              "ON CONFLICT(user_id) DO UPDATE SET me_names = excluded.me_names, analysis = excluded.analysis, "
              "analysis_at = excluded.analysis_at, updated_at = excluded.updated_at",
              (user["id"], json.dumps(current["me_names"], ensure_ascii=False),
               json.dumps(current["analysis"], ensure_ascii=False), current["analysis_at"], now()))


def save_profile_analysis(core: Core, user: dict, analysis: dict) -> None:
    _save_profile(core, user, analysis=analysis, analysis_at=now())


def add_me_name(core: Core, user: dict, name: str) -> None:
    names = profile(core, user)["me_names"]
    if name and name not in names:
        _save_profile(core, user, me_names=[*names, name][-8:])


# --- Kontakte ------------------------------------------------------------------------
def contact_out(row: dict) -> dict:
    out = {k: row[k] for k in ("id", "name", "relation", "relation_note", "phone", "target_days", "notes",
                               "analysis_at", "created_at", "updated_at")}
    out["aliases"] = json.loads(row["aliases"] or "[]")
    out["relation_label"] = RELATIONS.get(row["relation"], row["relation"])
    out["target"] = row["target_days"] or DEFAULT_TARGET_DAYS.get(row["relation"], 30)
    return out


def contacts(core: Core, user: dict) -> list[dict]:
    rows = core.db.q("SELECT * FROM social_contacts WHERE user_id = ? ORDER BY name COLLATE NOCASE", (user["id"],))
    return [contact_out(r) for r in rows]


def contact_row(core: Core, user: dict, contact_id: str) -> dict:
    row = core.db.one("SELECT * FROM social_contacts WHERE id = ? AND user_id = ?", (contact_id, user["id"]))
    if not row:
        raise SocialError("Kontakt nicht gefunden.")
    return row


def contact(core: Core, user: dict, contact_id: str) -> dict:
    return contact_out(contact_row(core, user, contact_id))


def contact_analysis(core: Core, user: dict, contact_id: str) -> dict:
    return json.loads(contact_row(core, user, contact_id)["analysis"] or "{}")


def save_contact_analysis(core: Core, user: dict, contact_id: str, analysis: dict) -> None:
    contact_row(core, user, contact_id)
    core.db.x("UPDATE social_contacts SET analysis = ?, analysis_at = ?, updated_at = ? WHERE id = ?",
              (json.dumps(analysis, ensure_ascii=False), now(), now(), contact_id))


def find_contact(core: Core, user: dict, ref: str) -> dict | None:
    """Kontakt per ID, Name oder WhatsApp-Namen (ohne Groß-/Kleinschreibung, eindeutig)."""
    ref = (ref or "").strip()
    if not ref:
        return None
    rows = core.db.q("SELECT * FROM social_contacts WHERE user_id = ?", (user["id"],))
    low = ref.lower()
    for row in rows:
        if row["id"] == ref:
            return contact_out(row)
    exact = [r for r in rows if r["name"].lower() == low or low in [a.lower() for a in json.loads(r["aliases"])]]
    if len(exact) == 1:
        return contact_out(exact[0])
    partial = [r for r in rows if low in r["name"].lower() or any(low in a.lower() for a in json.loads(r["aliases"]))]
    return contact_out(partial[0]) if len(partial) == 1 else None


def create_contact(core: Core, user: dict, name: str, relation: str = "sonstige", aliases: list[str] | None = None,
                   relation_note: str = "") -> dict:
    name = re.sub(r"\s+", " ", name or "").strip()[:80]
    if not name:
        raise SocialError("Bitte einen Namen angeben.")
    relation = relation if relation in RELATIONS else "sonstige"
    contact_id = secrets.token_urlsafe(9)
    core.db.x("INSERT INTO social_contacts(id, user_id, name, aliases, relation, relation_note, created_at, updated_at) "
              "VALUES(?,?,?,?,?,?,?,?)", (contact_id, user["id"], name, json.dumps(aliases or [name], ensure_ascii=False),
                                          relation, relation_note[:120], now(), now()))
    return contact(core, user, contact_id)


def update_contact(core: Core, user: dict, contact_id: str, **fields) -> dict:
    row = contact_row(core, user, contact_id)
    sets, values = [], []
    if fields.get("name") is not None:
        name = re.sub(r"\s+", " ", fields["name"]).strip()[:80]
        if not name:
            raise SocialError("Bitte einen Namen angeben.")
        sets.append("name = ?")
        values.append(name)
    if fields.get("relation") is not None:
        if fields["relation"] not in RELATIONS:
            raise SocialError("Unbekannte Beziehung.")
        sets.append("relation = ?")
        values.append(fields["relation"])
    for key, limit in (("relation_note", 120), ("notes", 4000)):
        if fields.get(key) is not None:
            sets.append(f"{key} = ?")
            values.append(str(fields[key])[:limit])
    if fields.get("phone") is not None:
        phone = re.sub(r"[^\d+]", "", str(fields["phone"]))
        if phone and not re.fullmatch(r"\+?\d{6,16}", phone):
            raise SocialError("Die Telefonnummer bitte mit Ländervorwahl angeben, z. B. +49 170 1234567.")
        sets.append("phone = ?")
        values.append(phone)
    if "target_days" in fields:
        value = fields["target_days"]
        if value in (None, "", 0):
            value = None
        else:
            try:
                value = int(value)
            except (TypeError, ValueError) as exc:
                raise SocialError("Der Rhythmus muss eine Zahl von Tagen sein.") from exc
            if not 1 <= value <= 365:
                raise SocialError("Der Rhythmus muss zwischen 1 und 365 Tagen liegen.")
        sets.append("target_days = ?")
        values.append(value)
    if sets:
        core.db.x(f"UPDATE social_contacts SET {', '.join(sets)}, updated_at = ? WHERE id = ?",
                  (*values, now(), row["id"]))
    return contact(core, user, contact_id)


def delete_contact(core: Core, user: dict, contact_id: str) -> dict:
    """Löscht alles zu einem Kontakt: Einzelchats mit allen Nachrichten und Medien, seine Nachrichten in Gruppen,
    die KI-Einschätzung, Entwürfe und die Gespräche über ihn."""
    from ..netz import whatsapp as netz

    row = contact_row(core, user, contact_id)
    aliases = json.loads(row["aliases"] or "[]")
    with core.db.tx():
        chats = core.db.q("SELECT id FROM social_chats WHERE contact_id = ?", (contact_id,))
        netz.forget_chats(core, user["id"], [c["id"] for c in chats], row)  # what the knowledge graph learned from them
        messages = sum(core.db.val("SELECT count(*) FROM social_messages WHERE chat_id = ?", (c["id"],)) or 0
                       for c in chats)
        group_removed = 0
        if aliases:
            marks = ",".join("?" * len(aliases))
            groups = [g["id"] for g in core.db.q("SELECT id FROM social_chats WHERE user_id = ? AND kind = 'gruppe'",
                                                  (user["id"],))]
            for group_id in groups:
                group_removed += core.db.val(f"SELECT count(*) FROM social_messages WHERE chat_id = ? AND is_me = 0 "
                                             f"AND sender IN ({marks})", (group_id, *aliases)) or 0
                core.db.x(f"DELETE FROM social_messages WHERE chat_id = ? AND is_me = 0 AND sender IN ({marks})",
                          (group_id, *aliases))
                _refresh_chat(core, group_id)
        conversations = core.db.q("SELECT id FROM conversations WHERE user_id = ? AND social_contact_id = ?",
                                  (user["id"], contact_id))
        for conv in conversations:
            core.db.x("DELETE FROM conversations WHERE id = ?", (conv["id"],))
        _forget_sources(core, [c["id"] for c in chats])
        core.db.x("DELETE FROM social_contacts WHERE id = ?", (contact_id,))  # Chats, Medien, Entwürfe per CASCADE
    core.audit("social_contact_deleted", f"{len(chats)} Chat(s), {messages + group_removed} Nachrichten", user)
    return {"chats": len(chats), "messages": messages, "group_messages": group_removed,
            "conversations": len(conversations)}


def delete_everything(core: Core, user: dict) -> dict:
    counts = {"contacts": core.db.val("SELECT count(*) FROM social_contacts WHERE user_id = ?", (user["id"],)),
              "chats": core.db.val("SELECT count(*) FROM social_chats WHERE user_id = ?", (user["id"],))}
    from ..netz import whatsapp as netz

    with core.db.tx():
        netz.forget_all(core, user["id"])
        core.db.x("DELETE FROM conversations WHERE user_id = ? AND social_contact_id IS NOT NULL", (user["id"],))
        core.db.x("DELETE FROM social_chats WHERE user_id = ?", (user["id"],))
        core.db.x("DELETE FROM social_contacts WHERE user_id = ?", (user["id"],))
        core.db.x("DELETE FROM social_profiles WHERE user_id = ?", (user["id"],))
        core.db.x("DELETE FROM social_sources WHERE user_id = ?", (user["id"],))  # Quellen des automatischen Abgleichs
    core.audit("social_all_deleted", f"{counts['contacts']} Kontakte, {counts['chats']} Chats", user)
    return counts


# --- Chats ---------------------------------------------------------------------------
def chat_out(row: dict) -> dict:
    out = {k: row[k] for k in ("id", "contact_id", "title", "kind", "platform", "me_name", "source_name",
                               "message_count", "first_ts", "last_ts", "imported_at", "updated_at")}
    out["media"] = json.loads(row["media"] or "{}")
    return out


def chats(core: Core, user: dict, contact_id: str | None = None) -> list[dict]:
    sql = "SELECT * FROM social_chats WHERE user_id = ?"
    args: list = [user["id"]]
    if contact_id:
        sql += " AND contact_id = ?"
        args.append(contact_id)
    return [chat_out(r) for r in core.db.q(sql + " ORDER BY last_ts DESC", args)]


def chat_row(core: Core, user: dict, chat_id: str) -> dict:
    row = core.db.one("SELECT * FROM social_chats WHERE id = ? AND user_id = ?", (chat_id, user["id"]))
    if not row:
        raise SocialError("Chat nicht gefunden.")
    return row


def _forget_sources(core: Core, chat_ids: list[str]) -> None:
    """Gelöschte Chats holt der automatische Abgleich nicht von selbst zurück: Er nimmt sie aus der Auswahl."""
    for chat_id in chat_ids:
        core.db.x("UPDATE social_source_chats SET selected = 0, chat_id = NULL, updated_at = ? WHERE chat_id = ?",
                  (now(), chat_id))


def delete_chat(core: Core, user: dict, chat_id: str) -> None:
    from ..netz import whatsapp as netz

    row = chat_row(core, user, chat_id)
    _forget_sources(core, [row["id"]])
    netz.forget_chats(core, user["id"], [row["id"]])
    core.db.x("DELETE FROM social_chats WHERE id = ?", (row["id"],))
    core.audit("social_chat_deleted", row["kind"], user)


def _refresh_chat(core: Core, chat_id: str) -> None:
    stats = core.db.one("SELECT count(*) AS n, min(ts) AS a, max(ts) AS b FROM social_messages "
                        "WHERE chat_id = ? AND kind != 'system'", (chat_id,))
    core.db.x("UPDATE social_chats SET message_count = ?, first_ts = ?, last_ts = ?, updated_at = ? WHERE id = ?",
              (stats["n"] or 0, stats["a"], stats["b"], now(), chat_id))


def _set_media(core: Core, chat_id: str, **fields) -> dict:
    row = core.db.one("SELECT media FROM social_chats WHERE id = ?", (chat_id,))
    if not row:
        return {}
    media = json.loads(row["media"] or "{}")
    media.update(fields)
    core.db.x("UPDATE social_chats SET media = ? WHERE id = ?", (json.dumps(media, ensure_ascii=False), chat_id))
    return media


# --- Nachrichten ---------------------------------------------------------------------
MESSAGE_COLUMNS = "m.id, m.chat_id, m.ts, m.sender, m.is_me, m.kind, m.text, m.media_name, m.transcript, m.vision, m.edited"


def messages_for(core: Core, user: dict, *, contact_id: str | None = None, chat_id: str | None = None,
                 include_groups: bool = False, since: float | None = None, limit: int | None = None,
                 newest: bool = False) -> list[dict]:
    """Nachrichten eines Kontakts (Einzelchats, optional seine Nachrichten in Gruppen) oder eines Chats."""
    args: list = [user["id"]]
    where = ["c.user_id = ?", "m.kind != 'system'"]
    if chat_id:
        where.append("m.chat_id = ?")
        args.append(chat_id)
    elif contact_id:
        row = contact_row(core, user, contact_id)
        aliases = json.loads(row["aliases"] or "[]")
        clause = "c.contact_id = ?"
        args.append(contact_id)
        if include_groups and aliases:
            clause = f"({clause} OR (c.kind = 'gruppe' AND m.is_me = 0 AND m.sender IN ({','.join('?' * len(aliases))})))"
            args.extend(aliases)
        where.append(clause)
    if since is not None:
        where.append("m.ts >= ?")
        args.append(since)
    sql = (f"SELECT {MESSAGE_COLUMNS}, c.kind AS chat_kind, c.title AS chat_title FROM social_messages m "
           f"JOIN social_chats c ON c.id = m.chat_id WHERE {' AND '.join(where)} ORDER BY m.ts {'DESC' if newest else 'ASC'}, m.id")
    if limit:
        sql += f" LIMIT {int(limit)}"
    rows = core.db.q(sql, args)
    return list(reversed(rows)) if newest else rows


def all_messages(core: Core, user: dict) -> list[dict]:
    """Alle Nachrichten des Nutzers mit Kontakt und Beziehung – Grundlage für Profil und Dashboard."""
    return core.db.q(
        f"SELECT {MESSAGE_COLUMNS}, c.kind AS chat_kind, c.contact_id, k.relation, k.name AS contact_name "
        "FROM social_messages m JOIN social_chats c ON c.id = m.chat_id "
        "LEFT JOIN social_contacts k ON k.id = c.contact_id "
        "WHERE c.user_id = ? AND m.kind != 'system' ORDER BY m.chat_id, m.ts, m.id", (user["id"],))


def message_text(row: dict) -> str:
    """Was in einer Nachricht „gesagt“ wurde – Text, Transkript oder Bildbeschreibung."""
    if row.get("transcript"):
        prefix = "🎙 " if row["kind"] == "audio" else "🎬 "
        return prefix + row["transcript"] + (f" ({row['text']})" if row.get("text") else "")
    if row.get("vision"):
        try:
            vision = json.loads(row["vision"])
        except ValueError:
            vision = {}
        label = vision.get("beschreibung") or ""
        caption = row.get("text") or ""
        return f"[Bild: {label}]" + (f" {caption}" if caption else "") if label else (caption or "[Bild]")
    if row["kind"] != "text" and not row.get("text"):
        return f"[{parser.KIND_LABEL.get(row['kind'], row['kind'])}]"
    return row.get("text") or ""


def search(core: Core, user: dict, query: str, contact_id: str | None = None, limit: int = 30) -> list[dict]:
    """Volltextsuche in Texten, Transkripten und Bildbeschreibungen (alle Wörter müssen vorkommen)."""
    words = [w.lower() for w in re.findall(r"[\wäöüÄÖÜß']+", query or "") if len(w) > 1][:6]
    if not words:
        return []
    rows = messages_for(core, user, contact_id=contact_id, include_groups=True) if contact_id else all_messages(core, user)
    out = []
    for row in reversed(rows):
        hay = f"{row['text']} {row['transcript']} {row['vision']}".lower()
        if all(word in hay for word in words):
            out.append(row)
            if len(out) >= limit:
                break
    return out


def context_around(core: Core, message_id: int, before: int = 3, after: int = 3) -> list[dict]:
    row = core.db.one("SELECT chat_id, ts, id FROM social_messages WHERE id = ?", (message_id,))
    if not row:
        return []
    earlier = core.db.q(f"SELECT {MESSAGE_COLUMNS} FROM social_messages m WHERE chat_id = ? AND (ts < ? OR (ts = ? AND id < ?)) "
                        "AND kind != 'system' ORDER BY ts DESC, id DESC LIMIT ?", (row["chat_id"], row["ts"], row["ts"], row["id"], before))
    later = core.db.q(f"SELECT {MESSAGE_COLUMNS} FROM social_messages m WHERE chat_id = ? AND (ts > ? OR (ts = ? AND id >= ?)) "
                      "AND kind != 'system' ORDER BY ts, id LIMIT ?", (row["chat_id"], row["ts"], row["ts"], row["id"], after + 1))
    return list(reversed(earlier)) + later


def media_preview(core: Core, user: dict, message_id: int) -> dict:
    row = core.db.one("SELECT s.mime, s.preview FROM social_media s JOIN social_chats c ON c.id = s.chat_id "
                      "WHERE s.message_id = ? AND c.user_id = ?", (message_id, user["id"]))
    if not row:
        raise SocialError("Bild nicht gefunden.")
    return row


# --- Import --------------------------------------------------------------------------
@dataclass
class Pending:
    user_id: int
    chat: parser.ParsedChat
    ts: float


def _pending(core: Core) -> dict[str, Pending]:
    store = core.__dict__.setdefault("_social_pending", {})
    for token in [t for t, item in store.items() if item.ts < time.time() - PENDING_TTL]:
        store.pop(token, None)
    return store


def media_limits(core: Core) -> dict[str, int]:
    from .. import voice

    transcribe = core.get_bool("social_transcribe") and core.get_bool("voice_enabled")
    return {"audio": max(0, core.get_int("social_max_audio", 300)) if transcribe else 0,
            "video": min(20, max(0, core.get_int("social_max_audio", 300))) if transcribe and voice.ffmpeg() else 0,
            "bild": max(0, core.get_int("social_max_images", 120))
            if core.get_bool("social_vision") or core.get_bool("social_keep_images") else 0}


def _guess_me(core: Core, user: dict, participants: list[str]) -> str:
    names = profile(core, user)["me_names"]
    for name in participants:
        if name in names:
            return name
    known = {r["me_name"] for r in core.db.q("SELECT me_name FROM social_chats WHERE user_id = ?", (user["id"],))}
    for name in participants:
        if name in known:
            return name
    # Häufig heißt man in den eigenen Exporten wie sein Ægis-Konto
    first = (user.get("name") or "").split()[0].lower() if user.get("name") else ""
    for name in participants:
        if first and name.lower().split()[0] == first:
            return name
    return ""


def prepare(core: Core, user: dict, filename: str, source) -> dict:
    """Liest einen Export und legt ihn für die Vorschau bereit (30 Minuten, nur im Speicher)."""
    try:
        chat = parser.parse_export(filename, source, media_limits(core))
    except parser.ExportError as exc:
        raise SocialError(str(exc)) from exc
    if not chat.participants:
        raise SocialError("Im Export stehen keine Nachrichten.")
    token = secrets.token_urlsafe(16)
    _pending(core)[token] = Pending(user["id"], chat, time.time())
    return preview(core, user, token)


def preview(core: Core, user: dict, token: str) -> dict:
    item = _pending(core).get(token)
    if not item or item.user_id != user["id"]:
        raise SocialError("Die Vorschau ist abgelaufen – bitte den Export erneut hochladen.")
    chat = item.chat
    counts = chat.counts()
    participants = chat.participants
    me = _guess_me(core, user, participants)
    others = [p for p in participants if p != me]
    kinds: dict[str, int] = {}
    for message in chat.messages:
        if message.sender:
            kinds[message.kind] = kinds.get(message.kind, 0) + 1
    group = chat.is_group
    suggested = None if group else find_contact(core, user, others[0] if others else chat.title) \
        or find_contact(core, user, chat.title)
    stamps = [m.ts for m in chat.messages if m.sender]
    media_files = {k: sum(1 for m in chat.messages if m.kind == k and m.media in chat.media) for k in MEDIA_KINDS}
    return {
        "token": token, "title": chat.title, "platform": chat.platform, "group": group,
        "participants": [{"name": p, "messages": counts[p]} for p in participants],
        "me": me, "other": "" if group else (others[0] if others else ""),
        "first_ts": min(stamps), "last_ts": max(stamps), "messages": sum(counts.values()), "kinds": kinds,
        "media_files": media_files, "media_in_archive": len(chat.media_names), "skipped_media": chat.skipped_media,
        "limits": media_limits(core), "suggested_contact": suggested,
        "relations": RELATIONS, "source_name": chat.source_name,
    }


def commit(core: Core, user: dict, token: str, me_name: str, contact_id: str | None = None,
           contact_name: str = "", relation: str = "sonstige", new_contact: bool = False) -> tuple[dict, dict[str, bytes]]:
    """Schreibt den Chat in die Datenbank. Liefert (Chat, Medien zum Auswerten)."""
    store = _pending(core)
    item = store.get(token)
    if not item or item.user_id != user["id"]:
        raise SocialError("Die Vorschau ist abgelaufen – bitte den Export erneut hochladen.")
    result = import_parsed(core, user, item.chat, me_name, contact_id, contact_name, relation, new_contact)
    store.pop(token, None)
    return result


def import_parsed(core: Core, user: dict, chat: parser.ParsedChat, me_name: str, contact_id: str | None = None,
                  contact_name: str = "", relation: str = "sonstige", new_contact: bool = False,
                  source: str = "export") -> tuple[dict, dict[str, bytes]]:
    """Schreibt einen gelesenen Export in die Datenbank – vom Hochladen, aus Telegram oder aus dem Eingangsordner."""
    if me_name not in chat.participants:
        raise SocialError("Bitte auswählen, welcher Name im Chat Sie sind.")
    group = chat.is_group
    others = [p for p in chat.participants if p != me_name]
    contact_ref = None
    if not group:
        known = None if (contact_id or new_contact or contact_name) else find_contact(core, user, others[0] if others else chat.title)
        if contact_id or known:
            contact_ref = contact(core, user, contact_id) if contact_id else known
        else:
            contact_ref = create_contact(core, user, contact_name or (others[0] if others else chat.title), relation,
                                         aliases=others[:1] or [chat.title])
        alias = others[0] if others else ""
        if alias and alias not in contact_ref["aliases"]:
            core.db.x("UPDATE social_contacts SET aliases = ?, updated_at = ? WHERE id = ?",
                      (json.dumps([*contact_ref["aliases"], alias], ensure_ascii=False), now(), contact_ref["id"]))
    existing = core.db.one("SELECT * FROM social_chats WHERE user_id = ? AND kind = ? AND title = ? AND "
                           + ("contact_id = ?" if contact_ref else "contact_id IS NULL"),
                           (user["id"], "gruppe" if group else "einzel", chat.title,
                            *([contact_ref["id"]] if contact_ref else [])))
    chat_id = existing["id"] if existing else secrets.token_urlsafe(9)
    with core.db.tx():
        if not existing:
            core.db.x("INSERT INTO social_chats(id, user_id, contact_id, title, kind, platform, me_name, source_name, "
                      "imported_at, updated_at) VALUES(?,?,?,?,?,?,?,?,?,?)",
                      (chat_id, user["id"], contact_ref["id"] if contact_ref else None, chat.title[:120],
                       "gruppe" if group else "einzel", chat.platform, me_name, chat.source_name[:200], now(), now()))
        else:
            core.db.x("UPDATE social_chats SET me_name = ?, source_name = ? WHERE id = ?",
                      (me_name, chat.source_name[:200], chat_id))
        rows = [(chat_id, m.ts, m.sender, int(m.sender == me_name), m.kind, m.text[:20000], m.media, int(m.edited),
                 m.digest()) for m in chat.messages]
        before = core.db.val("SELECT count(*) FROM social_messages WHERE chat_id = ?", (chat_id,)) or 0
        core.db.many("INSERT OR IGNORE INTO social_messages(chat_id, ts, sender, is_me, kind, text, media_name, edited, "
                     "digest) VALUES(?,?,?,?,?,?,?,?,?)", rows)
        added = (core.db.val("SELECT count(*) FROM social_messages WHERE chat_id = ?", (chat_id,)) or 0) - before
        _refresh_chat(core, chat_id)
    add_me_name(core, user, me_name)
    media = {name: data for name, data in chat.media.items()}
    pending_media = {k: sum(1 for m in chat.messages if m.kind == k and m.media in media) for k in MEDIA_KINDS}
    _set_media(core, chat_id, state="wartet" if any(pending_media.values()) else "fertig", total=pending_media,
               done={k: 0 for k in MEDIA_KINDS}, errors=[], added=added, merged=bool(existing),
               not_exported=sum(1 for m in chat.messages if m.kind == "medien"))
    core.audit("social_chat_imported", f"{'Gruppe' if group else 'Einzelchat'}, {added} neue Nachrichten"
               + ("" if source == "export" else f" ({source})"), user)
    return chat_out(chat_row(core, user, chat_id)), media


# --- Medien auswerten ---------------------------------------------------------------
def _preview_jpeg(data: bytes) -> tuple[bytes, str] | None:
    try:
        from PIL import Image, ImageOps

        try:
            import pillow_heif  # noqa: F401

            pillow_heif.register_heif_opener()
        except Exception:  # noqa: BLE001 – ohne HEIF-Unterstützung eben nur die üblichen Formate
            pass
        with Image.open(io.BytesIO(data)) as image:
            image = ImageOps.exif_transpose(image).convert("RGB")
            image.thumbnail((640, 640))
            out = io.BytesIO()
            image.save(out, "JPEG", quality=78, optimize=True)  # neu gespeichert: ohne EXIF und GPS
            return out.getvalue(), "image/jpeg"
    except Exception:  # noqa: BLE001 – kein lesbares Bild
        return None


async def process_media(core: Core, user: dict, chat_id: str, media: dict[str, bytes]) -> dict:
    """Sprachnachrichten und Videos transkribieren (Voxtral), Bilder beschreiben (Bildmodell)."""
    from .. import voice
    from . import ai

    rows = core.db.q("SELECT id, kind, media_name, ts, is_me FROM social_messages WHERE chat_id = ? AND media_name != '' "
                     "AND kind IN ('audio', 'video', 'bild') ORDER BY ts DESC", (chat_id,))
    jobs = [r for r in rows if r["media_name"] in media]
    done = {k: 0 for k in MEDIA_KINDS}
    errors: list[str] = []
    _set_media(core, chat_id, state="laeuft", started_at=now())
    vision_target = ai.vision_model(core)
    keep = core.get_bool("social_keep_images")
    semaphore = asyncio.Semaphore(3)
    lock = asyncio.Lock()

    async def note_error(text: str) -> None:
        async with lock:
            if text not in errors:
                errors.append(text)
            _set_media(core, chat_id, errors=errors[:5])

    async def one(row: dict) -> None:
        data = media.get(row["media_name"])
        if not data:
            return
        async with semaphore:
            try:
                if row["kind"] in ("audio", "video"):
                    result = await voice.transcribe(core, row["media_name"], data)
                    core.db.x("UPDATE social_messages SET transcript = ? WHERE id = ?",
                              (result.text or "(keine Sprache zu hören)", row["id"]))
                else:
                    shrunk = await asyncio.to_thread(_preview_jpeg, data)
                    if shrunk and keep:
                        core.db.x("INSERT OR REPLACE INTO social_media(message_id, chat_id, mime, preview) VALUES(?,?,?,?)",
                                  (row["id"], chat_id, shrunk[1], shrunk[0]))
                    if vision_target and shrunk:
                        described = await ai.describe_image(core, vision_target, shrunk[0])
                        core.db.x("UPDATE social_messages SET vision = ? WHERE id = ?",
                                  (json.dumps(described, ensure_ascii=False), row["id"]))
            except voice.VoiceError as exc:
                await note_error(f"Sprachnachrichten: {exc}")
                if "fehlt der API-Key" in str(exc) or "ausgeschaltet" in str(exc):
                    raise
            except Exception as exc:  # noqa: BLE001 – ein Bild/eine Aufnahme darf den Rest nicht aufhalten
                await note_error(f"{'Bilder' if row['kind'] == 'bild' else 'Aufnahmen'}: {exc}"[:240])
            finally:
                media.pop(row["media_name"], None)
                async with lock:
                    done[row["kind"]] += 1
                    _set_media(core, chat_id, done=dict(done))

    try:
        results = await asyncio.gather(*(one(r) for r in jobs), return_exceptions=True)
        stopped = any(isinstance(r, Exception) for r in results)
    finally:
        media.clear()
    if not vision_target and any(r["kind"] == "bild" for r in jobs):
        errors.append("Bilder: Kein Bildmodell eingerichtet – nur Vorschaubilder gespeichert."
                      if keep else "Bilder: Kein Bildmodell eingerichtet.")
    state = "fertig" if not stopped else "teilweise"
    return _set_media(core, chat_id, state=state, done=done, errors=errors[:5], finished_at=now())
