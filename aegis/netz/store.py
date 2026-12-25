"""Storage of the knowledge graph: nodes (people, places, topics, companies, the user), facts and links.

Everything belongs to exactly one user and lives in the encrypted main database. Ids are built from the user's account and
the name, so the same person learned on two coupled devices becomes one row after the sync.

``privat = 1`` marks what comes from conversations a local model answered or that used a "local only" database: such
facts are never put into a prompt that leaves the house (see ``erinnern``).
"""
from __future__ import annotations

import hashlib
import json
import re
import secrets
from typing import TYPE_CHECKING, Any

from ..db import now
from ..rag.routing import _GENERIC, load_terms, norm, tokens
from ..rag.wortsuche import query_terms, stem

if TYPE_CHECKING:
    from ..core import Core

KINDS = {"person": "Person", "ort": "Ort", "thema": "Thema", "ereignis": "Ereignis", "firma": "Firma", "ich": "Sie selbst"}
CHOICES = ("person", "ort", "thema", "ereignis", "firma")  # what a user or the model may create
MAX_NAME = 80
MAX_FACT = 300
MAX_SUMMARY = 240
MAX_FACTS = 80      # per node – the oldest learned one makes room
MAX_ALIASES = 12
MAX_NODES = 3000    # per user – protects the picture and the recall from running wild

# Words that name nobody and nothing in particular – never a node of their own
_EMPTY = {
    "er", "sie", "es", "ich", "du", "wir", "ihr", "man", "jemand", "niemand", "nutzer", "benutzer", "user", "kunde",
    "kundin", "kunden", "person", "firma", "ort", "thema", "stadt", "unternehmen", "ki", "ai", "assistent", "aegis",
    "agent", "chat", "mitarbeiter", "mitarbeiterin", "team", "herr", "frau", "unbekannt", "customer", "company", "city",
    "someone", "assistant",
}


class NetzError(Exception):
    def __init__(self, message: str, status: int = 400):
        super().__init__(message)
        self.status = status


def _hash(*parts: Any) -> str:
    return hashlib.sha256("\x1f".join(str(p) for p in parts).encode()).hexdigest()[:24]


def _clean(text: Any, limit: int) -> str:
    text = re.sub(r"\s+", " ", str(text or "").replace("*", "")).strip()
    return text if len(text) <= limit else text[:limit - 1].rstrip() + "…"


def key_of(name: str) -> str:
    return " ".join(tokens(name))


def _account(core: "Core", user_id: int) -> str:
    return str(core.db.val("SELECT email FROM users WHERE id = ?", (user_id,)) or user_id).lower()


def usable_name(name: str) -> bool:
    words = tokens(name)
    return bool(words) and len("".join(words)) >= 2 and not all(w in _EMPTY or w.isdigit() for w in words)


# --- Reading ---------------------------------------------------------------------------------------------------------
def _row(row: dict) -> dict:
    row["aliases"] = load_terms(row["aliases"])
    row["privat"] = bool(row["privat"])
    return row


def nodes(core: "Core", user_id: int, *, blocked: bool = False) -> list[dict]:
    where = "" if blocked else " AND status = 'aktiv'"
    return [_row(r) for r in core.db.q(f"SELECT * FROM netz_knoten WHERE user_id = ?{where} ORDER BY created_at, id",
                                       (user_id,))]


def node(core: "Core", user_id: int, node_id: str) -> dict:
    row = core.db.one("SELECT * FROM netz_knoten WHERE id = ? AND user_id = ? AND status = 'aktiv'", (node_id, user_id))
    if not row:
        raise NetzError("Diesen Eintrag gibt es im Wissensnetz nicht mehr.", 404)
    return _row(row)


def facts(core: "Core", user_id: int, node_id: str | None = None) -> list[dict]:
    where, args = ("", (user_id,)) if node_id is None else (" AND node_id = ?", (user_id, node_id))
    rows = core.db.q(f"SELECT * FROM netz_fakten WHERE user_id = ?{where} ORDER BY created_at, rowid", args)
    for row in rows:
        row["privat"] = bool(row["privat"])
    return rows


def edges(core: "Core", user_id: int, node_id: str | None = None) -> list[dict]:
    where, args = ("", (user_id,)) if node_id is None else (" AND (a = ? OR b = ?)", (user_id, node_id, node_id))
    return core.db.q(f"SELECT * FROM netz_kanten WHERE user_id = ?{where} ORDER BY created_at, rowid", args)


def names_of(row: dict) -> list[str]:
    return [row["name"], *row["aliases"]]


def resolve(known: list[dict], name: str, kind: str | None = None) -> dict | None:
    """The node a name means: same name or alias first; a single first or last name counts when it fits exactly one person."""
    key = key_of(name)
    if not key:
        return None
    same = [n for n in known if key in {key_of(x) for x in names_of(n)}]
    if kind:
        same = [n for n in same if n["kind"] == kind] or [n for n in same if n["status"] == "gesperrt"]
    if same:
        return next((n for n in same if n["status"] == "aktiv"), same[0])
    if kind not in (None, "person"):
        return None
    words = key.split()
    people = [n for n in known if n["kind"] == "person"]
    if len(words) == 1 and words[0] not in _GENERIC:  # "Lukas" → "Lukas Becker"
        hits = [n for n in people if any(words[0] in key_of(x).split() for x in names_of(n))]
        return hits[0] if len(hits) == 1 else None
    if len(words) > 1:  # "Lukas Becker" → a "Lukas" known so far only by first name
        hits = [n for n in people if len(key_of(n["name"]).split()) == 1 and key_of(n["name"]) == words[0]
                and words[0] not in _GENERIC]
        return hits[0] if len(hits) == 1 else None
    return None


def ambiguous(known: list[dict], name: str, kind: str | None = "person") -> bool:
    """A single first name that fits several people: better no entry than one on the wrong person."""
    words = key_of(name).split()
    if kind != "person" or len(words) != 1 or any(key_of(n["name"]) == words[0] for n in known):
        return False
    return sum(1 for n in known if n["kind"] == "person" and n["status"] == "aktiv"
               and any(words[0] in key_of(x).split() for x in names_of(n))) > 1


def find(core: "Core", user_id: int, name: str) -> list[dict]:
    """Nodes for a spoken name: the exact one, otherwise everything that contains the words."""
    known = nodes(core, user_id)
    hit = resolve(known, name)
    if hit:
        return [hit]
    words = tokens(name)
    return [n for n in known if words and all(any(w in t for t in tokens(" ".join(names_of(n)))) for w in words)]


# --- Writing ---------------------------------------------------------------------------------------------------------
def _alias_list(name: str, values: list[Any]) -> list[str]:
    out, seen = [], {key_of(name)}
    for value in values:
        alias = _clean(value, MAX_NAME)
        if usable_name(alias) and key_of(alias) not in seen:
            seen.add(key_of(alias))
            out.append(alias)
    return out[:MAX_ALIASES]


def myself(core: "Core", user_id: int) -> dict:
    """The node for the user. Created on first use, so that facts and links can hang on it."""
    row = core.db.one("SELECT * FROM netz_knoten WHERE user_id = ? AND kind = 'ich' ORDER BY id LIMIT 1", (user_id,))
    if not row:
        name = core.db.val("SELECT name FROM users WHERE id = ?", (user_id,)) or "Ich"
        ts = now()
        core.db.x("INSERT OR IGNORE INTO netz_knoten(id, user_id, kind, name, created_at, updated_at) VALUES(?,?,?,?,?,?)",
                  (_hash(_account(core, user_id), "ich"), user_id, "ich", name, ts, ts))
        row = core.db.one("SELECT * FROM netz_knoten WHERE user_id = ? AND kind = 'ich' LIMIT 1", (user_id,))
    return _row(row)


def upsert(core: "Core", user_id: int, name: str, kind: str, *, aliases: list[Any] = (), summary: str = "",
           private: bool = False, origin: str = "ki", when: float | None = None, conversation_id: str = "",
           known: list[dict] | None = None) -> dict | None:
    """Creates a node or adds to the one that already means the same. ``None`` when the user wants it forgotten."""
    name = _clean(name, MAX_NAME).strip(" .,;:\"'„“”")
    if kind not in CHOICES:
        raise NetzError("Unbekannte Art. Möglich sind Person, Ort, Thema, Ereignis und Firma.")
    if not usable_name(name):
        raise NetzError("Bitte einen eindeutigen Namen angeben.")
    when = when or now()
    known = nodes(core, user_id, blocked=True) if known is None else known
    hit = resolve(known, name, kind)
    if not hit:
        hit = next((n for n in (resolve(known, a, kind) for a in aliases if len(tokens(str(a))) > 1) if n), None)
    summary = _clean(summary, MAX_SUMMARY)
    if hit and hit["status"] == "gesperrt":
        if origin == "ki":
            return None
        core.db.x("DELETE FROM netz_knoten WHERE id = ?", (hit["id"],))  # wanted again
        known.remove(hit)
        hit = None
    if hit:
        better = kind == "person" and len(tokens(hit["name"])) == 1 and len(tokens(name)) > 1 and hit["origin"] == "ki"
        shown = name if better else hit["name"]
        merged = _alias_list(shown, [*hit["aliases"], hit["name"], name, *aliases])
        keep_private = hit["privat"] and private  # known from an open conversation too: the name is no secret any more
        text = hit["summary"] if (hit["summary"] and hit["origin"] == "nutzer") or not summary \
            or (private and not keep_private) else summary
        core.db.x("UPDATE netz_knoten SET name = ?, aliases = ?, summary = ?, privat = ?, mentions = mentions + 1, "
                  "last_seen = max(coalesce(last_seen, 0), ?), created_at = min(created_at, ?), updated_at = ? WHERE id = ?",
                  (shown, json.dumps(merged, ensure_ascii=False), text, int(keep_private), when, when, now(), hit["id"]))
        node_id = hit["id"]
    else:
        if len(known) >= MAX_NODES:
            raise NetzError("Das Wissensnetz ist voll. Bitte zuerst Einträge löschen.", 409)
        node_id = _hash(_account(core, user_id), kind, key_of(name))
        if core.db.one("SELECT id FROM netz_knoten WHERE id = ?", (node_id,)):
            node_id = secrets.token_hex(12)
        core.db.x("INSERT INTO netz_knoten(id, user_id, kind, name, aliases, summary, privat, origin, mentions, created_at, "
                  "updated_at, last_seen) VALUES(?,?,?,?,?,?,?,?,1,?,?,?)",
                  (node_id, user_id, kind, name, json.dumps(_alias_list(name, list(aliases)), ensure_ascii=False), summary,
                   int(private), origin, when, now(), when))
    fresh = _row(core.db.one("SELECT * FROM netz_knoten WHERE id = ?", (node_id,)))
    known[:] = [n for n in known if n["id"] != node_id] + [fresh]
    if conversation_id:
        source(core, user_id, node_id, conversation_id, when)
    return fresh


def source(core: "Core", user_id: int, node_id: str, conversation_id: str, when: float) -> None:
    if core.db.one("SELECT id FROM conversations WHERE id = ? AND user_id = ?", (conversation_id, user_id)):
        core.db.x("INSERT OR IGNORE INTO netz_quellen(id, user_id, node_id, conversation_id, created_at) VALUES(?,?,?,?,?)",
                  (_hash(node_id, conversation_id), user_id, node_id, conversation_id, when))


def chat_source(core: "Core", user_id: int, node_id: str, chat_id: str, when: float) -> None:
    """The WhatsApp chat an entry comes from (see ``whatsapp``)."""
    core.db.x("INSERT OR IGNORE INTO netz_wa_quellen(id, user_id, node_id, chat_id, created_at) VALUES(?,?,?,?,?)",
              (_hash(node_id, "wa:" + chat_id), user_id, node_id, chat_id, when))


def recording_source(core: "Core", user_id: int, node_id: str, recording_id: str, when: float) -> None:
    """The recording an entry comes from (see ``aufnahmen``)."""
    core.db.x("INSERT OR IGNORE INTO netz_rec_quellen(id, user_id, node_id, recording_id, created_at) VALUES(?,?,?,?,?)",
              (_hash(node_id, "rec:" + recording_id), user_id, node_id, recording_id, when))


def drop_unsourced(core: "Core", node_ids) -> None:
    """After a chat or a recording is gone: learned entries nothing else speaks for go too."""
    for node_id in node_ids:
        core.db.x("DELETE FROM netz_knoten WHERE id = ? AND origin = 'ki' AND kind != 'ich' AND status = 'aktiv' "
                  "AND NOT EXISTS (SELECT 1 FROM netz_fakten f WHERE f.node_id = netz_knoten.id) "
                  "AND NOT EXISTS (SELECT 1 FROM netz_quellen q WHERE q.node_id = netz_knoten.id) "
                  "AND NOT EXISTS (SELECT 1 FROM netz_wa_quellen w WHERE w.node_id = netz_knoten.id) "
                  "AND NOT EXISTS (SELECT 1 FROM netz_rec_quellen r WHERE r.node_id = netz_knoten.id)", (node_id,))
        core.db.x("UPDATE netz_knoten SET summary = '' WHERE id = ? AND origin = 'ki'", (node_id,))  # may stem from there


def _same_fact(a: str, b: str) -> bool:
    x, y = ({stem(t) for t in query_terms(t_)} for t_ in (a, b))
    digits = [{t for t in s if any(c.isdigit() for c in t)} for s in (x, y)]
    if digits[0] != digits[1]:  # "since 2024" and "since 2025" are two statements
        return False
    return key_of(a) == key_of(b) or (len(x & y) / max(1, len(x | y))) >= 0.8


def add_fact(core: "Core", user_id: int, node_id: str, text: str, *, private: bool = False, origin: str = "ki",
             conversation_id: str = "", when: float | None = None) -> dict | None:
    """Stores a statement about a node. Nothing new (same words) → ``None``."""
    text = _clean(text, MAX_FACT)
    if len(text) < 3:
        raise NetzError("Bitte einen Satz eingeben, den sich Ægis merken soll.")
    existing = facts(core, user_id, node_id)
    twin = next((f for f in existing if _same_fact(f["text"], text)), None)
    if twin:
        if twin["privat"] and not private:
            core.db.x("UPDATE netz_fakten SET privat = 0 WHERE id = ?", (twin["id"],))
        return None
    if len(existing) >= MAX_FACTS:
        oldest = next((f for f in existing if f["origin"] == "ki"), None)
        if not oldest:
            raise NetzError(f"Zu einem Eintrag passen höchstens {MAX_FACTS} Angaben. Bitte zuerst eine löschen.", 409)
        if when and when < oldest["created_at"]:  # older than everything that is kept
            return None
        core.db.x("DELETE FROM netz_fakten WHERE id = ?", (oldest["id"],))
    fact_id = _hash(node_id, key_of(text))
    if core.db.one("SELECT id FROM netz_fakten WHERE id = ?", (fact_id,)):
        fact_id = secrets.token_hex(12)
    core.db.x("INSERT INTO netz_fakten(id, user_id, node_id, text, privat, origin, conversation_id, created_at) "
              "VALUES(?,?,?,?,?,?,?,?)",
              (fact_id, user_id, node_id, text, int(private), origin, conversation_id, when or now()))
    core.db.x("UPDATE netz_knoten SET updated_at = ? WHERE id = ?", (now(), node_id))
    return core.db.one("SELECT * FROM netz_fakten WHERE id = ?", (fact_id,))


def _fact(core: "Core", user_id: int, fact_id: str) -> dict:
    row = core.db.one("SELECT * FROM netz_fakten WHERE id = ? AND user_id = ?", (fact_id, user_id))
    if not row:
        raise NetzError("Diese Angabe gibt es nicht mehr.", 404)
    return row


def edit_fact(core: "Core", user_id: int, fact_id: str, text: str) -> None:
    row = _fact(core, user_id, fact_id)
    text = _clean(text, MAX_FACT)
    if len(text) < 3:
        raise NetzError("Bitte einen Satz eingeben, den sich Ægis merken soll.")
    core.db.x("UPDATE netz_fakten SET text = ?, origin = 'nutzer' WHERE id = ?", (text, row["id"]))


def delete_fact(core: "Core", user_id: int, fact_id: str) -> None:
    core.db.x("DELETE FROM netz_fakten WHERE id = ?", (_fact(core, user_id, fact_id)["id"],))


def link(core: "Core", user_id: int, a: str, b: str, label: str = "", *, private: bool = False, origin: str = "ki",
         when: float | None = None, source: str = "") -> dict:
    """Connects two nodes (one link per pair). A new label replaces an empty or a learned one."""
    if a == b:
        raise NetzError("Ein Eintrag lässt sich nicht mit sich selbst verbinden.")
    for node_id in (a, b):
        node(core, user_id, node_id)
    label = _clean(label, 60)
    row = core.db.one("SELECT * FROM netz_kanten WHERE user_id = ? AND ((a = ? AND b = ?) OR (a = ? AND b = ?))",
                      (user_id, a, b, b, a))
    if row:
        if label and (origin == "nutzer" or not row["label"] or row["origin"] == "ki") and (not private or row["privat"]):
            core.db.x("UPDATE netz_kanten SET a = ?, b = ?, label = ?, origin = ? WHERE id = ?",
                      (a, b, label, origin, row["id"]))
        if row["privat"] and not private:
            core.db.x("UPDATE netz_kanten SET privat = 0 WHERE id = ?", (row["id"],))
        if row["quelle"].startswith(("wa:", "rec:")) and not source.startswith(("wa:", "rec:")):  # known from a conversation too
            core.db.x("UPDATE netz_kanten SET quelle = ? WHERE id = ?", (source, row["id"]))
        edge_id = row["id"]
    else:
        edge_id = _hash(*sorted((a, b)))
        core.db.x("INSERT INTO netz_kanten(id, user_id, a, b, label, privat, origin, created_at, quelle) VALUES(?,?,?,?,?,?,?,?,?)",
                  (edge_id, user_id, a, b, label, int(private), origin, when or now(), source))
    return core.db.one("SELECT * FROM netz_kanten WHERE id = ?", (edge_id,))


def unlink(core: "Core", user_id: int, edge_id: str) -> None:
    if not core.db.one("SELECT id FROM netz_kanten WHERE id = ? AND user_id = ?", (edge_id, user_id)):
        raise NetzError("Diese Verbindung gibt es nicht mehr.", 404)
    core.db.x("DELETE FROM netz_kanten WHERE id = ?", (edge_id,))


def update(core: "Core", user_id: int, node_id: str, *, name: str | None = None, kind: str | None = None,
           aliases: list[Any] | None = None, summary: str | None = None, private: bool | None = None) -> dict:
    row = node(core, user_id, node_id)
    if row["kind"] == "ich" and (name is not None or kind is not None):
        raise NetzError("Ihr eigener Eintrag heißt wie Ihr Konto.")
    if kind is not None and kind not in CHOICES:
        raise NetzError("Unbekannte Art. Möglich sind Person, Ort, Thema, Ereignis und Firma.")
    shown = _clean(name, MAX_NAME) if name is not None else row["name"]
    if not usable_name(shown):
        raise NetzError("Bitte einen eindeutigen Namen angeben.")
    other = [n for n in nodes(core, user_id) if n["id"] != node_id and n["kind"] == (kind or row["kind"])
             and key_of(n["name"]) == key_of(shown)]
    if other and name is not None and key_of(shown) != key_of(row["name"]):
        raise NetzError(f"„{other[0]['name']}“ gibt es schon. Die beiden lassen sich zusammenführen.", 409)
    names = _alias_list(shown, row["aliases"] if aliases is None else aliases)
    core.db.x("UPDATE netz_knoten SET name = ?, kind = ?, aliases = ?, summary = ?, privat = ?, origin = 'nutzer', "
              "updated_at = ? WHERE id = ?",
              (shown, kind or row["kind"], json.dumps(names, ensure_ascii=False),
               _clean(summary, MAX_SUMMARY) if summary is not None else row["summary"],
               int(row["privat"] if private is None else private), now(), node_id))
    if private is not None:
        core.db.x("UPDATE netz_fakten SET privat = ? WHERE node_id = ?", (int(private), node_id))
        core.db.x("UPDATE netz_kanten SET privat = ? WHERE a = ? OR b = ?", (int(private), node_id, node_id))
    return node(core, user_id, node_id)


def merge(core: "Core", user_id: int, keep_id: str, gone_id: str) -> dict:
    """Two entries that mean the same become one: facts, links and sources move over."""
    keep, gone = node(core, user_id, keep_id), node(core, user_id, gone_id)
    if keep_id == gone_id:
        raise NetzError("Bitte zwei verschiedene Einträge auswählen.")
    if gone["kind"] == "ich":
        keep, gone, keep_id, gone_id = gone, keep, gone_id, keep_id
    with core.db.tx():
        for fact in facts(core, user_id, gone_id):
            add_fact(core, user_id, keep_id, fact["text"], private=fact["privat"], origin=fact["origin"],
                     conversation_id=fact["conversation_id"], when=fact["created_at"])
        for edge in edges(core, user_id, gone_id):
            a, b = (keep_id if x == gone_id else x for x in (edge["a"], edge["b"]))
            if a != b:
                link(core, user_id, a, b, edge["label"], private=bool(edge["privat"]), origin=edge["origin"],
                     when=edge["created_at"], source=edge["quelle"])
        for row in core.db.q("SELECT conversation_id, created_at FROM netz_quellen WHERE node_id = ?", (gone_id,)):
            source(core, user_id, keep_id, row["conversation_id"], row["created_at"])
        for row in core.db.q("SELECT chat_id, created_at FROM netz_wa_quellen WHERE node_id = ?", (gone_id,)):
            chat_source(core, user_id, keep_id, row["chat_id"], row["created_at"])
        for row in core.db.q("SELECT recording_id, created_at FROM netz_rec_quellen WHERE node_id = ?", (gone_id,)):
            recording_source(core, user_id, keep_id, row["recording_id"], row["created_at"])
        core.db.x("UPDATE gift_ideas SET node_id = ? WHERE node_id = ?", (keep_id, gone_id))
        names = _alias_list(keep["name"], [*keep["aliases"], *([] if keep["kind"] == "ich" else names_of(gone))])
        core.db.x("UPDATE netz_knoten SET aliases = ?, summary = ?, privat = ?, mentions = mentions + ?, updated_at = ? "
                  "WHERE id = ?", (json.dumps(names, ensure_ascii=False), keep["summary"] or gone["summary"],
                                   int(keep["privat"] and gone["privat"]), gone["mentions"], now(), keep_id))
        core.db.x("DELETE FROM netz_knoten WHERE id = ?", (gone_id,))
    return node(core, user_id, keep_id)


def forget(core: "Core", user_id: int, node_id: str, *, block: bool = False) -> dict:
    """Deletes a node with everything on it. ``block`` keeps just the name, so that Ægis does not learn it again."""
    row = node(core, user_id, node_id)
    with core.db.tx():
        if block and row["kind"] != "ich":
            for table, column in (("netz_fakten", "node_id"), ("netz_quellen", "node_id"), ("netz_wa_quellen", "node_id"), ("netz_rec_quellen", "node_id"),
                                  ("netz_kanten", "a"), ("netz_kanten", "b"), ("gift_ideas", "node_id")):
                core.db.x(f"DELETE FROM {table} WHERE {column} = ?", (node_id,))
            core.db.x("UPDATE netz_knoten SET status = 'gesperrt', summary = '', mentions = 0, updated_at = ? WHERE id = ?",
                      (now(), node_id))
        else:
            core.db.x("DELETE FROM netz_knoten WHERE id = ?", (node_id,))
    return row


def clear(core: "Core", user_id: int) -> int:
    count = core.db.val("SELECT count(*) FROM netz_knoten WHERE user_id = ? AND status = 'aktiv'", (user_id,))
    core.db.x("DELETE FROM netz_knoten WHERE user_id = ?", (user_id,))
    return count


def counts(core: "Core", user_id: int) -> dict:
    kinds = {r["kind"]: r["n"] for r in core.db.q("SELECT kind, count(*) AS n FROM netz_knoten WHERE user_id = ? AND "
                                                  "status = 'aktiv' GROUP BY kind", (user_id,))}
    return {"kinds": kinds, "nodes": sum(n for k, n in kinds.items() if k != "ich"),
            "facts": core.db.val("SELECT count(*) FROM netz_fakten WHERE user_id = ?", (user_id,)),
            "edges": core.db.val("SELECT count(*) FROM netz_kanten WHERE user_id = ?", (user_id,)),
            "blocked": core.db.val("SELECT count(*) FROM netz_knoten WHERE user_id = ? AND status = 'gesperrt'", (user_id,))}


# --- Settings per user -----------------------------------------------------------------------------------------------
def prefs(core: "Core", user_id: int) -> dict:
    row = core.db.one("SELECT * FROM netz_prefs WHERE user_id = ?", (user_id,))
    if not row:  # from now on: older conversations are only read when the user asks for it
        ts = now()
        core.db.x("INSERT OR IGNORE INTO netz_prefs(user_id, auto, seit, updated_at) VALUES(?,1,?,?)", (user_id, ts, ts))
        row = core.db.one("SELECT * FROM netz_prefs WHERE user_id = ?", (user_id,))
    for name in ("auto", "whatsapp", "aufnahmen", "rec_alle"):
        row[name] = bool(row[name])
    return row


def set_auto(core: "Core", user_id: int, on: bool) -> dict:
    before = prefs(core, user_id)
    since = before["seit"] if before["auto"] or not on else now()  # what was said while it was off stays unread
    core.db.x("UPDATE netz_prefs SET auto = ?, seit = ?, nachholen = CASE WHEN ? THEN nachholen ELSE 0 END, updated_at = ? "
              "WHERE user_id = ?", (int(on), since, int(on), now(), user_id))
    return prefs(core, user_id)
