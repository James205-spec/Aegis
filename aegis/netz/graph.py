"""The picture of the knowledge graph: everything a user may see as nodes and edges.

Remembered people, places, topics and companies come from ``store``; around them stand the knowledge bases with their
documents, the chats, dossiers, research, notes, projects and AI team members that already exist in Ægis. The same person
from a WhatsApp contact, a knowledge base and the memory is one node.

Node ids carry their origin ("k:" memory, "db:" knowledge base, "dok:", "chat:" …). Rights are those of the single pages:
own chats, notes and dossiers, released knowledge bases, contacts only with access to WhatsApp.
"""
from __future__ import annotations

import json
import posixpath
import time
from typing import TYPE_CHECKING, Any
from urllib.parse import quote

from ..rag.routing import _GENERIC, load_terms, tokens
from . import store

if TYPE_CHECKING:
    from ..core import Core

MEMORY = ("person", "ort", "thema", "ereignis", "firma")
MAX_DOCS = 40        # per knowledge base, newest first – the database node says how many there are
MAX_CHATS = 300
MAX_CONTACTS = 80
MAX_GROUPS = 60
MAX_RECORDINGS = 200
MAX_OTHER = 120      # dossiers, research, notes … each
WIDGET_NODES = 55
KEEP = 5.0           # seconds a finished picture is reused (page and widget ask right after each other)

_cache: dict[tuple[str, int], tuple[float, dict]] = {}
_members: dict[tuple[str, str], tuple[float, list[str]]] = {}  # WhatsApp group → (updated_at, who writes in it)
_chat_kbs: dict[tuple[str, str], tuple[float, dict]] = {}   # conversation → (updated_at, sources used in it)


def touch(core: "Core", user_id: int) -> None:
    """Something changed: the next request draws a new picture."""
    _cache.pop((str(core.config.data_dir), user_id), None)


class _Net:
    def __init__(self) -> None:
        self.nodes: dict[str, dict] = {}
        self.edges: dict[tuple[str, str], dict] = {}

    def node(self, node_id: str, kind: str, name: str, *, href: str = "", ts: float | None = None, **more: Any) -> str:
        if node_id not in self.nodes:
            self.nodes[node_id] = {"id": node_id, "kind": kind, "name": (name or "Ohne Titel")[:120], "href": href,
                                   "ts": round(ts or 0), **{k: v for k, v in more.items() if v}}
        return node_id

    def edge(self, a: str, b: str, label: str = "", edge_id: str = "") -> None:
        if a == b or a not in self.nodes or b not in self.nodes:
            return
        key = (a, b) if (a, b) in self.edges or (b, a) not in self.edges else (b, a)
        old = self.edges.get(key)
        if old is None:
            self.edges[key] = {"a": a, "b": b, **({"label": label} if label else {}), **({"id": edge_id} if edge_id else {})}
        elif label and not old.get("label"):
            old.update(a=a, b=b, label=label, **({"id": edge_id} if edge_id else {}))


class _Names:
    """Finds the names of remembered nodes in titles and notes, in one pass over the words."""

    def __init__(self) -> None:
        self.by_first: dict[str, list[tuple[list[str], str]]] = {}

    def add(self, name: str, node_id: str) -> None:
        phrase = tokens(name)
        if not phrase or len("".join(phrase)) < 3 or (len(phrase) == 1 and phrase[0] in _GENERIC - {"mama", "papa"}):
            return
        self.by_first.setdefault(phrase[0], []).append((phrase, node_id))

    def find(self, text: str) -> set[str]:
        words = tokens(text)
        hits = set()
        for i, word in enumerate(words):
            for first in (word, word[:-1] if word.endswith("s") else ""):
                for phrase, node_id in self.by_first.get(first, ()):
                    if len(phrase) == 1 or (first == word and words[i:i + len(phrase)] == phrase) or (
                            first == word and words[i:i + len(phrase) - 1] == phrase[:-1] and len(words) >= i + len(phrase)
                            and words[i + len(phrase) - 1] == phrase[-1] + "s"):
                        hits.add(node_id)
        return hits


def _memory(core: "Core", user: dict, net: _Net, names: _Names) -> dict[str, str]:
    """Remembered nodes and links. Returns normalized name → node id, for everything that comes later."""
    uid = user["id"]
    index: dict[str, str] = {}
    counts = {r["node_id"]: r["n"] for r in core.db.q("SELECT node_id, count(*) AS n FROM netz_fakten WHERE user_id = ? "
                                                      "GROUP BY node_id", (uid,))}
    net.node("aegis", "aegis", "Ægis", href="#/start")
    own = "ich"
    net.node(own, "ich", user["name"], ts=user.get("created_at"))
    net.edge(own, "aegis")
    ids = {}
    for n in store.nodes(core, uid):
        if n["kind"] == "ich":
            ids[n["id"]] = own
            net.nodes[own].update(ref=n["id"], facts=counts.get(n["id"], 0))
            continue
        node_id = net.node("k:" + n["id"], n["kind"], n["name"], ts=n["created_at"], ref=n["id"], sub=n["summary"],
                           facts=counts.get(n["id"], 0), private=n["privat"], also=n["aliases"])
        ids[n["id"]] = node_id
        for name in store.names_of(n):
            names.add(name, node_id)
            index.setdefault(f"{n['kind']}:{store.key_of(name)}", node_id)
    for e in store.edges(core, uid):
        if e["a"] in ids and e["b"] in ids:
            net.edge(ids[e["a"]], ids[e["b"]], e["label"], e["id"])
    return index


def _contacts(core: "Core", user: dict, net: _Net, names: _Names, index: dict[str, str]) -> dict[str, str]:
    from ..social import store as social

    if not social.allowed(core, user):
        return {}
    out = {}
    linked = {r["contact_id"] for r in core.db.q("SELECT contact_id FROM kb_contacts WHERE user_id = ?", (user["id"],))}
    rows = core.db.q("SELECT c.id, c.name, c.aliases, c.relation, c.created_at, max(ch.last_ts) AS last FROM social_contacts c "
                     "LEFT JOIN social_chats ch ON ch.contact_id = c.id WHERE c.user_id = ? GROUP BY c.id "
                     "ORDER BY last DESC", (user["id"],))
    for i, row in enumerate(rows):
        all_names = [row["name"], *load_terms(row["aliases"])]
        node_id = next((index[k] for n in all_names if (k := f"person:{store.key_of(n)}") in index), None)
        if node_id is None and i >= MAX_CONTACTS and row["id"] not in linked:
            continue
        href = f"#/whatsapp/kontakt/{row['id']}"
        if node_id is None:
            node_id = net.node("wa:" + row["id"], "person", row["name"], href=href, ts=row["created_at"], source="whatsapp")
            for name in all_names:
                names.add(name, node_id)
                index.setdefault(f"person:{store.key_of(name)}", node_id)
        else:
            net.nodes[node_id]["contact"] = href
        net.edge("ich", node_id, social.RELATIONS.get(row["relation"], "") if row["relation"] != "sonstige" else "")
        out[row["id"]] = node_id
    _groups(core, user, net, names, index)
    # What was learned from a chat hangs on the person or group it was read in
    chats = {r["id"]: r for r in core.db.q("SELECT id, kind, contact_id FROM social_chats WHERE user_id = ?", (user["id"],))}
    for row in core.db.q("SELECT node_id, chat_id FROM netz_wa_quellen WHERE user_id = ?", (user["id"],)):
        chat = chats.get(row["chat_id"])
        if chat:
            home = f"wag:{chat['id']}" if chat["kind"] == "gruppe" else out.get(chat["contact_id"], "")
            net.edge(home, "k:" + row["node_id"])
    return out


def _groups(core: "Core", user: dict, net: _Net, names: _Names, index: dict[str, str]) -> None:
    """WhatsApp groups with the people who write in them."""
    for row in core.db.q("SELECT id, title, updated_at, first_ts, imported_at, message_count FROM social_chats WHERE user_id = ? "
                         "AND kind = 'gruppe' ORDER BY last_ts DESC LIMIT ?", (user["id"], MAX_GROUPS)):
        node_id = net.node("wag:" + row["id"], "gruppe", row["title"], href="#/whatsapp/kontakte", ts=row["first_ts"] or row["imported_at"])
        net.edge("ich", node_id)
        key = (str(core.config.data_dir), row["id"])
        known = _members.get(key)
        if not known or known[0] != row["updated_at"]:
            known = _members[key] = (row["updated_at"], [r["sender"] for r in core.db.q(
                "SELECT DISTINCT sender FROM social_messages WHERE chat_id = ? AND is_me = 0 AND kind != 'system'", (row["id"],))])
        for sender in known[1]:
            net.edge(index.get(f"person:{store.key_of(sender)}", ""), node_id)
        for hit in names.find(row["title"]):
            net.edge(hit, node_id)


def _knowledge(core: "Core", user: dict, net: _Net, names: _Names, index: dict[str, str], contacts: dict[str, str]) -> None:
    kbs = core.kb.list_for(user)
    links: dict[str, list[str]] = {}
    for row in core.db.q("SELECT kb_id, contact_id FROM kb_contacts WHERE user_id = ?", (user["id"],)):
        links.setdefault(row["kb_id"], []).append(row["contact_id"])
    for kb in kbs:
        node_id = net.node("db:" + kb["id"], "datenbank", kb["name"], href=f"#/wissen/{quote(kb['id'])}", ts=kb["created_at"],
                           sub=kb["description"], count=kb["documents"], private=kb["indexing"] == "lokal")
        net.edge("aegis", node_id)
        for contact_id in links.get(kb["id"], []):
            if contact_id in contacts:
                net.edge(contacts[contact_id], node_id)
        for person in kb["persons"]:
            key = f"person:{store.key_of(person)}"
            if key not in index:
                index[key] = net.node(f"p:{store.key_of(person)}", "person", person, ts=kb["created_at"], source="wissen")
                names.add(person, index[key])
            net.edge(index[key], node_id)
    for kb in kbs:
        node_id = "db:" + kb["id"]
        for hit in names.find(" ".join([kb["name"], kb["description"], *kb["keywords"]])):
            net.edge(hit, node_id)
        for doc in core.kb.documents(kb["id"])[:MAX_DOCS]:
            title = posixpath.basename(doc["filename"]) or doc["filename"]
            doc_id = net.node(f"dok:{kb['id']}:{doc['id']}", "dokument", title,
                              href=f"#/quelle/{quote(kb['id'])}/{doc['id']}?seite=1", ts=doc["created_at"])
            net.edge(node_id, doc_id)
            for hit in names.find(posixpath.splitext(doc["filename"])[0].replace("_", " ")):
                net.edge(hit, doc_id)


def _recordings(core: "Core", user: dict, net: _Net, names: _Names, index: dict[str, str]) -> None:
    """Recordings and their folders. A folder is a topic; if Ægis remembers one of that name, both are the same node."""
    from ..plaud import store as plaud

    if not plaud.allowed(core, user):
        return
    uid = user["id"]
    folders = {}
    for row in core.db.q("SELECT id, name, about, created_at FROM recording_topics WHERE user_id = ?", (uid,)):
        key, href = f"thema:{store.key_of(row['name'])}", f"#/aufnahmen/thema/{row['id']}"
        if key in index:
            net.nodes[index[key]]["folder"] = href
        else:
            index[key] = net.node("rt:" + row["id"], "thema", row["name"], href=href, ts=row["created_at"], sub=row["about"], source="aufnahmen")
            names.add(row["name"], index[key])
        folders[row["id"]] = index[key]
    learned: dict[str, list[str]] = {}
    for row in core.db.q("SELECT node_id, recording_id FROM netz_rec_quellen WHERE user_id = ?", (uid,)):
        learned.setdefault(row["recording_id"], []).append("k:" + row["node_id"])
    for row in core.db.q("SELECT id, title, short, report, topic_id, coalesce(started_at, created_at) AS ts FROM recordings WHERE user_id = ? "
                         "AND status = 'fertig' ORDER BY ts DESC LIMIT ?", (uid, MAX_RECORDINGS)):
        node_id = net.node("rec:" + row["id"], "aufnahme", row["title"], href=f"#/aufnahmen/{row['id']}", ts=row["ts"],
                           sub=json.loads(row["report"] or "{}").get("worum") or row["short"])
        linked = {folders.get(row["topic_id"], ""), *learned.get(row["id"], []), *names.find(row["title"])} & set(net.nodes)
        for other in linked or {"ich"}:  # not read yet, or nothing in it: it still belongs to somebody
            net.edge(node_id, other)


def _used_in(core: "Core", conv: dict) -> dict:
    """Which databases and documents the answers of a chat relied on. Remembered until the chat goes on."""
    key = (str(core.config.data_dir), conv["id"])
    known = _chat_kbs.get(key)
    if known and known[0] == conv["updated_at"]:
        return known[1]
    kbs, docs = set(), set()
    for row in core.db.q("SELECT meta FROM messages WHERE conversation_id = ? AND role = 'assistant' "
                         "AND meta LIKE '%\"kb_id\"%'", (conv["id"],)):
        for source in json.loads(row["meta"] or "{}").get("sources") or []:
            if source.get("kb_id") and source.get("cited", True):
                kbs.add(str(source["kb_id"]))
                docs.add((str(source["kb_id"]), source.get("doc_id")))
    used = {"kbs": kbs, "docs": docs}
    if len(_chat_kbs) > 5000:
        _chat_kbs.clear()
    _chat_kbs[key] = (conv["updated_at"], used)
    return used


def _chats(core: "Core", user: dict, net: _Net, contacts: dict[str, str]) -> None:
    uid = user["id"]
    learned: dict[str, list[str]] = {}
    for row in core.db.q("SELECT node_id, conversation_id FROM netz_quellen WHERE user_id = ?", (uid,)):
        learned.setdefault(row["conversation_id"], []).append("k:" + row["node_id"])
    projects = {r["conversation_id"]: r["project_id"] for r in core.db.q("SELECT conversation_id, project_id FROM "
                                                                         "team_project_links")}
    for conv in core.db.q("SELECT id, title, updated_at, created_at, dossier_id, social_contact_id FROM conversations WHERE "
                          "user_id = ? AND channel != 'auftrag' ORDER BY updated_at DESC LIMIT ?", (uid, MAX_CHATS)):
        node_id = net.node("chat:" + conv["id"], "chat", conv["title"], href=f"#/chat/{conv['id']}", ts=conv["created_at"])
        for other in learned.get(conv["id"], []):
            net.edge(node_id, other)
        used = _used_in(core, conv)
        for kb_id in used["kbs"]:
            net.edge(node_id, "db:" + kb_id)
        for kb_id, doc_id in used["docs"]:
            net.edge(node_id, f"dok:{kb_id}:{doc_id}")
        if conv["dossier_id"]:
            net.edge(node_id, "akte:" + conv["dossier_id"])
        if conv["social_contact_id"] in contacts:
            net.edge(node_id, contacts[conv["social_contact_id"]])
        if conv["id"] in projects:
            net.edge(node_id, "projekt:" + projects[conv["id"]])


def _work(core: "Core", user: dict, net: _Net, names: _Names, index: dict[str, str]) -> None:
    """AI team, dossiers, research, projects, notes and remembered sentences."""
    from ..search import _osint_allowed

    uid = user["id"]
    db = core.db

    def named(node_id: str, *texts: str) -> None:
        for hit in names.find(" ".join(t or "" for t in texts)):
            net.edge(hit, node_id)

    for row in db.q("SELECT id, name, role, kb_id, kb_ids, created_at FROM team_agents WHERE enabled = 1"):
        node_id = net.node("ki:" + row["id"], "ki", row["name"], href=f"#/team/{row['id']}", ts=row["created_at"], sub=row["role"])
        net.edge("aegis", node_id)
        for kb_id in {row["kb_id"], *load_terms(row["kb_ids"])}:
            net.edge(node_id, f"db:{kb_id}")
    for row in db.q("SELECT id, title, subject, agent_id, created_at FROM team_akten WHERE user_id = ? ORDER BY created_at "
                    "DESC LIMIT ?", (uid, MAX_OTHER)):
        node_id = net.node("takte:" + row["id"], "akte", row["title"] or row["subject"], href=f"#/akten/{row['id']}",
                           ts=row["created_at"])
        net.edge(f"ki:{row['agent_id']}", node_id)
        named(node_id, row["title"], row["subject"])
    if _osint_allowed(core, user):
        for row in db.q("SELECT id, title, description, created_at FROM osint_dossiers WHERE user_id = ? ORDER BY updated_at "
                        "DESC LIMIT ?", (uid, MAX_OTHER)):
            node_id = net.node("akte:" + row["id"], "akte", row["title"], href=f"#/recherche/akte/{row['id']}",
                               ts=row["created_at"])
            named(node_id, row["title"], row["description"])
        for row in db.q("SELECT id, target, created_at FROM osint_cases WHERE user_id = ? ORDER BY created_at DESC LIMIT ?",
                        (uid, MAX_OTHER)):
            node_id = net.node("fall:" + row["id"], "recherche", row["target"], href=f"#/recherche/{row['id']}",
                               ts=row["created_at"])
            named(node_id, row["target"])
        for row in db.q("SELECT i.dossier_id, i.case_id FROM osint_dossier_items i JOIN osint_dossiers d ON d.id = i.dossier_id "
                        "WHERE d.user_id = ? AND i.case_id IS NOT NULL", (uid,)):
            net.edge("akte:" + row["dossier_id"], "fall:" + row["case_id"])
    for row in db.q("SELECT id, name, description, agent_id, created_at FROM team_projects WHERE user_id = ? ORDER BY "
                    "updated_at DESC LIMIT ?", (uid, MAX_OTHER)):
        node_id = net.node("projekt:" + row["id"], "projekt", row["name"], href=f"#/projekte/{row['id']}", ts=row["created_at"])
        net.edge(f"ki:{row['agent_id']}", node_id)
        named(node_id, row["name"], row["description"])
    for row in db.q("SELECT id, title, content, created_at FROM notes WHERE user_id = ? ORDER BY created_at DESC LIMIT ?",
                    (uid, MAX_OTHER)):
        node_id = net.node(f"notiz:{row['id']}", "notiz", row["title"], href=f"#/profil?notiz={row['id']}", ts=row["created_at"])
        named(node_id, row["title"], row["content"][:4000])
    for row in db.q("SELECT id, text, created_at FROM memories WHERE user_id = ?", (uid,)):
        node_id = net.node(f"satz:{row['id']}", "merksatz", row["text"], href="#/profil", ts=row["created_at"])
        net.edge("ich", node_id)
        named(node_id, row["text"])


def build(core: "Core", user: dict) -> dict:
    key = (str(core.config.data_dir), user["id"])
    cached = _cache.get(key)
    if cached and time.monotonic() - cached[0] < KEEP:
        return cached[1]
    net, names = _Net(), _Names()
    index = _memory(core, user, net, names)
    contacts = _contacts(core, user, net, names, index)
    _knowledge(core, user, net, names, index, contacts)
    _recordings(core, user, net, names, index)
    _work(core, user, net, names, index)
    _chats(core, user, net, contacts)
    data = {"nodes": list(net.nodes.values()), "edges": list(net.edges.values())}
    _cache[key] = (time.monotonic(), data)
    return data


def excerpt(data: dict, limit: int = WIDGET_NODES) -> dict:
    """The part for the start page: what is connected best and what was learned last, without loose ends."""
    degree: dict[str, int] = {}
    for e in data["edges"]:
        for end in (e["a"], e["b"]):
            degree[end] = degree.get(end, 0) + 1
    newest = max((n["ts"] for n in data["nodes"]), default=0)
    bonus = {"aegis": 1000, "ich": 1000, "datenbank": 60, "person": 40, "firma": 30, "ort": 30, "thema": 30, "ereignis": 25, "ki": 15}

    def rank(n: dict) -> float:
        fresh = max(0.0, 1 - (newest - n["ts"]) / (30 * 86400)) if n["ts"] else 0
        return bonus.get(n["kind"], 0) + 4 * min(degree.get(n["id"], 0), 12) + 12 * fresh

    linked = [n for n in data["nodes"] if degree.get(n["id"]) or n["kind"] in ("aegis", "ich")]
    kept = {n["id"] for n in sorted(linked, key=rank, reverse=True)[:limit]}
    edges = [e for e in data["edges"] if e["a"] in kept and e["b"] in kept]
    held = {x for e in edges for x in (e["a"], e["b"])} | {"aegis", "ich"}
    return {"nodes": [n for n in data["nodes"] if n["id"] in kept & held], "edges": edges}


def around(core: "Core", user: dict, node_id: str) -> list[dict]:
    """Direct neighbors of a node with the label of the link."""
    data = build(core, user)
    by_id = {n["id"]: n for n in data["nodes"]}
    out = []
    for e in data["edges"]:
        if node_id in (e["a"], e["b"]):
            other = by_id[e["b"] if e["a"] == node_id else e["a"]]
            out.append({"id": other["id"], "kind": other["kind"], "name": other["name"], "href": other["href"],
                        "label": e.get("label", ""), "edge": e.get("id", "")})
    return out


def widget(core: "Core", user: dict) -> dict:
    """What the start page shows: the best connected part, how much there is, and what was learned last."""
    data = build(core, user)
    counts: dict[str, int] = {}
    for n in data["nodes"]:
        counts[n["kind"]] = counts.get(n["kind"], 0) + 1
    known = sorted((n for n in store.nodes(core, user["id"]) if n["kind"] != "ich"),
                   key=lambda n: -(n["last_seen"] or n["created_at"]))
    recent = [{"id": "k:" + n["id"], "kind": n["kind"], "name": n["name"]} for n in known[:4]]
    return {**excerpt(data), "counts": counts, "recent": recent, "total": len(data["nodes"])}
