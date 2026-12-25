"""Überall-Suche: ein Suchfeld für alles in Ægis (Strg/⌘ K, Chat-Werkzeug, Telegram /ueberall).

Durchsucht Inhalte, nicht nur Titel: Chat-Nachrichten, Akten des KI-Teams, Projekte, Aufgaben, Notizen, geplante
Aufträge, Recherche-Akten, WhatsApp-Kontakte, E-Mails, Wissensnetz, KI-Mitarbeiter und das Firmenwissen (nur Stichwortsuche – kostet keine
API-Aufrufe). Jeder Treffer hat einen Auszug mit der Fundstelle und einen Link in die Oberfläche.

Rechte wie überall: Jeder sieht nur, was er auch in der jeweiligen Ansicht sieht (eigene Gespräche, eigene Akten –
Administratoren alle Akten –, freigegebene Wissensdatenbanken …).
"""
from __future__ import annotations

import datetime as dt
import logging
import re
from typing import TYPE_CHECKING

from .security import role_at_least

if TYPE_CHECKING:
    from .core import Core

log = logging.getLogger("aegis.search")

GROUPS = {
    "chats": ("Chats", "chat"), "akten": ("Akten", "folder"), "projekte": ("Projekte", "code"),
    "aufgaben": ("Aufgaben", "tasks"), "notizen": ("Notizen", "pen"), "auftraege": ("Aufträge", "clock"),
    "recherche": ("Recherche-Akten", "radar"), "kontakte": ("Kontakte", "bubbles"), "team": ("KI-Team", "users"),
    "mails": ("E-Mails", "mail"), "aufnahmen": ("Aufnahmen", "mic"), "netz": ("Wissensnetz", "network"), "wissen": ("Firmenwissen", "book"),
}
MAX_PER_GROUP = 6
_WORD = re.compile(r"[\wäöüÄÖÜß@.+-]{2,}")


def words_of(query: str) -> list[str]:
    return [w.lower() for w in _WORD.findall(query or "")][:6]


def snippet(text: str, words: list[str], width: int = 180) -> str:
    """Auszug rund um die erste Fundstelle, ohne Zeilenumbrüche."""
    clean = re.sub(r"\s+", " ", text or "").strip()
    low = clean.lower()
    at = min((p for p in (low.find(w) for w in words) if p >= 0), default=0)
    start = max(0, at - width // 3)
    if start:
        space = clean.rfind(" ", 0, start)
        start = space + 1 if space > start - 30 else start
    out = clean[start:start + width]
    return ("…" if start else "") + out + ("…" if len(clean) > start + width else "")


def _like(columns: list[str], words: list[str]) -> tuple[str, list[str]]:
    """Jedes Wort muss in mindestens einer der Spalten vorkommen."""
    parts, args = [], []
    for word in words:
        parts.append("(" + " OR ".join(f"lower(coalesce({c}, '')) LIKE ?" for c in columns) + ")")
        args.extend([f"%{word}%"] * len(columns))
    return " AND ".join(parts), args


def _when(ts: float | None) -> str:
    return dt.datetime.fromtimestamp(ts).strftime("%d.%m.%Y") if ts else ""


def _score(title: str, words: list[str]) -> int:
    low = (title or "").lower()
    return sum(3 if low.startswith(w) else 2 if w in low else 0 for w in words)


def search(core: "Core", user: dict, query: str, groups: list[str] | None = None,
           limit: int = MAX_PER_GROUP) -> dict:
    """Alles außer dem Firmenwissen (das ist asynchron – ``asearch`` sucht beides)."""
    words = words_of(query)
    if not words:
        return {"query": query, "groups": [], "total": 0}
    wanted = [g for g in (groups or GROUPS) if g in GROUPS]
    db = core.db
    uid = user["id"]
    admin = user.get("role") == "admin"
    out: dict[str, list[dict]] = {}

    def add(group: str, title: str, text: str, link: str, when: float | None = None, hint: str = "") -> None:
        out.setdefault(group, []).append({
            "title": (title or "Ohne Titel")[:140], "snippet": snippet(text, words) if text else "",
            "link": link, "date": _when(when), "hint": hint, "score": _score(title, words), "ts": when or 0,
        })

    if "chats" in wanted:
        where, args = _like(["c.title"], words)
        seen = set()
        for row in db.q(f"SELECT c.id, c.title, c.updated_at FROM conversations c WHERE c.user_id = ? AND {where} "
                        "ORDER BY c.updated_at DESC LIMIT ?", (uid, *args, limit)):
            seen.add(row["id"])
            add("chats", row["title"], "", f"#/chat/{row['id']}", row["updated_at"], "Titel")
        where, args = _like(["m.content"], words)
        for row in db.q(f"SELECT m.content, m.role, m.created_at, c.id, c.title FROM messages m JOIN conversations c "
                        f"ON c.id = m.conversation_id WHERE c.user_id = ? AND {where} ORDER BY m.id DESC LIMIT ?",
                        (uid, *args, limit * 3)):
            if row["id"] in seen:
                continue
            seen.add(row["id"])
            add("chats", row["title"], row["content"], f"#/chat/{row['id']}", row["created_at"],
                "du" if row["role"] == "user" else "Ægis")

    if "akten" in wanted:
        where, args = _like(["title", "subject", "summary", "markdown"], words)
        scope, extra = ("", []) if admin else ("user_id = ? AND ", [uid])
        for row in db.q(f"SELECT id, title, subject, summary, markdown, created_at, agent_id FROM team_akten WHERE "
                        f"{scope}{where} ORDER BY created_at DESC LIMIT ?", (*extra, *args, limit)):
            text = row["summary"] if any(w in (row["summary"] or "").lower() for w in words) else row["markdown"]
            add("akten", row["title"], text, f"#/akten/{row['id']}", row["created_at"], row["subject"])

    if "projekte" in wanted:
        where, args = _like(["name", "description", "goal"], words)
        scope, extra = ("", []) if admin else ("user_id = ? AND ", [uid])
        for row in db.q(f"SELECT id, name, description, goal, updated_at FROM team_projects WHERE {scope}{where} "
                        "ORDER BY updated_at DESC LIMIT ?", (*extra, *args, limit)):
            add("projekte", row["name"], row["description"] or row["goal"], f"#/projekte/{row['id']}",
                row["updated_at"])

    if "aufgaben" in wanted:
        where, args = _like(["title", "description"], words)
        scope, extra = ("", []) if role_at_least(user["role"], "manager") else \
            ("(creator_id = ? OR assignee_id = ?) AND ", [uid, uid])
        for row in db.q(f"SELECT id, title, description, status, updated_at FROM todos WHERE {scope}{where} "
                        "ORDER BY status = 'erledigt', updated_at DESC LIMIT ?", (*extra, *args, limit)):
            add("aufgaben", f"#{row['id']} {row['title']}", row["description"], f"#/aufgaben?aufgabe={row['id']}",
                row["updated_at"], row["status"])

    if "notizen" in wanted:
        where, args = _like(["title", "content"], words)
        for row in db.q(f"SELECT id, title, content, created_at FROM notes WHERE user_id = ? AND {where} "
                        "ORDER BY created_at DESC LIMIT ?", (uid, *args, limit)):
            add("notizen", row["title"], row["content"], f"#/profil?notiz={row['id']}", row["created_at"])

    if "auftraege" in wanted:
        where, args = _like(["title", "prompt"], words)
        for row in db.q(f"SELECT id, title, prompt, created_at, enabled FROM schedules WHERE user_id = ? AND {where} "
                        "ORDER BY created_at DESC LIMIT ?", (uid, *args, limit)):
            add("auftraege", row["title"], row["prompt"], "#/auftraege", row["created_at"],
                "" if row["enabled"] else "pausiert")

    if "recherche" in wanted and _osint_allowed(core, user):
        where, args = _like(["title", "description"], words)
        scope, extra = ("", []) if admin else ("user_id = ? AND ", [uid])
        for row in db.q(f"SELECT id, title, description, updated_at FROM osint_dossiers WHERE {scope}{where} "
                        "ORDER BY updated_at DESC LIMIT ?", (*extra, *args, limit)):
            add("recherche", row["title"], row["description"], f"#/recherche/akte/{row['id']}", row["updated_at"])
        where, args = _like(["target", "summary"], words)
        scope, extra = ("", []) if admin else ("user_id = ? AND ", [uid])
        for row in db.q(f"SELECT id, target, summary, kind, created_at FROM osint_cases WHERE {scope}{where} "
                        "ORDER BY created_at DESC LIMIT ?", (*extra, *args, limit)):
            add("recherche", row["target"], row["summary"], f"#/recherche/{row['id']}", row["created_at"],
                "Prüfung")

    if "kontakte" in wanted:
        where, args = _like(["name", "aliases", "relation", "notes"], words)
        for row in db.q(f"SELECT id, name, relation, notes, updated_at FROM social_contacts WHERE user_id = ? AND "
                        f"{where} ORDER BY updated_at DESC LIMIT ?", (uid, *args, limit)):
            add("kontakte", row["name"], row["notes"] or row["relation"], f"#/whatsapp/kontakt/{row['id']}",
                row["updated_at"], row["relation"])

    if "mails" in wanted and core.get_bool("mail_enabled"):
        where, args = _like(["subject", "from_name", "from_addr", "body"], words)
        for row in db.q(f"SELECT id, subject, from_name, from_addr, body, ts, category FROM mail_messages WHERE "
                        f"user_id = ? AND {where} ORDER BY ts DESC LIMIT ?", (uid, *args, limit)):
            add("mails", row["subject"] or "(ohne Betreff)", row["body"], f"#/mails/mail/{row['id']}", row["ts"],
                row["from_name"] or row["from_addr"])

    if "aufnahmen" in wanted and core.get_bool("plaud_enabled"):
        where, args = _like(["title", "summary", "body"], words)
        for row in db.q(f"SELECT id, title, summary, body, started_at, created_at FROM recordings WHERE user_id = ? AND "
                        f"status != 'geloescht' AND {where} ORDER BY started_at DESC LIMIT ?", (uid, *args, limit)):
            text = row["summary"] if any(w in row["summary"].lower() for w in words) else row["body"]
            add("aufnahmen", row["title"] or "Aufnahme", text, f"#/aufnahmen/{row['id']}", row["started_at"] or row["created_at"])

        where, args = _like(["name", "about", "overview"], words)
        for row in db.q(f"SELECT id, name, about, updated_at FROM recording_topics WHERE user_id = ? AND {where} ORDER BY updated_at DESC LIMIT ?", (uid, *args, limit)):
            add("aufnahmen", f"Thema: {row['name']}", row["about"], f"#/aufnahmen/thema/{row['id']}", row["updated_at"])

    if "netz" in wanted:
        where, args = _like(["k.name", "k.aliases", "k.summary", "f.texts"], words)
        for row in db.q("SELECT k.id, k.name, k.summary, k.updated_at, f.texts FROM netz_knoten k LEFT JOIN (SELECT node_id, "
                        "group_concat(text, ' · ') AS texts FROM netz_fakten WHERE user_id = ? GROUP BY node_id) f ON "
                        f"f.node_id = k.id WHERE k.user_id = ? AND k.status = 'aktiv' AND k.kind != 'ich' AND {where} "
                        "ORDER BY k.updated_at DESC LIMIT ?", (uid, uid, *args, limit)):
            add("netz", row["name"], row["texts"] or row["summary"], f"#/netz?k=k:{row['id']}", row["updated_at"], row["summary"])

    if "team" in wanted:
        where, args = _like(["name", "role", "personality", "keywords"], words)
        for row in db.q(f"SELECT id, name, role, personality FROM team_agents WHERE {where} ORDER BY name LIMIT ?",
                        (*args, limit)):
            add("team", row["name"], row["personality"], f"#/team/{row['id']}", None, row["role"])

    groups_out = []
    for key in wanted:
        items = out.get(key) or []
        if not items:
            continue
        items.sort(key=lambda i: (-i["score"], -i["ts"]))
        label, icon = GROUPS[key]
        groups_out.append({"key": key, "label": label, "icon": icon, "items": items[:limit]})
    return {"query": query, "words": words, "groups": groups_out, "total": sum(len(g["items"]) for g in groups_out)}


async def asearch(core: "Core", user: dict, query: str, groups: list[str] | None = None,
                  limit: int = MAX_PER_GROUP) -> dict:
    """Wie ``search``, aber aus asynchronem Code (Router, Chat-Werkzeug, Telegram)."""
    wanted = [g for g in (groups or GROUPS) if g in GROUPS]
    rest = [g for g in wanted if g != "wissen"]
    data = search(core, user, query, rest, limit) if rest else {"query": query, "words": words_of(query),
                                                               "groups": [], "total": 0}
    words = words_of(query)
    if "wissen" in wanted and words and core.kb is not None:
        try:
            hits = (await core.kb.search(user, " ".join(words), top_k=limit, mode="stichwort")).get("hits", [])
        except Exception:  # noqa: BLE001
            log.exception("Überall-Suche im Wissen")
            hits = []
        items = []
        for hit in hits[:limit]:
            link = hit["url"].split("#", 1)[-1]
            items.append({"title": hit["title"], "snippet": snippet(hit["text"], words), "link": "#" + link.lstrip("#"),
                          "date": "", "hint": hit["kb_name"], "score": _score(hit["title"], words), "ts": 0})
        if items:
            label, icon = GROUPS["wissen"]
            data["groups"].append({"key": "wissen", "label": label, "icon": icon, "items": items})
            data["total"] += len(items)
    return data


def _osint_allowed(core: "Core", user: dict) -> bool:
    try:
        from .osint import service as osint_service

        return bool(osint_service.allowed(core, user))
    except Exception:  # noqa: BLE001
        return False


def as_text(data: dict, base_url: str = "") -> str:
    if not data["total"]:
        return f"Zu „{data['query']}“ habe ich in Ægis nichts gefunden."
    lines = [f"Überall-Suche „{data['query']}“ – {data['total']} Treffer"]
    for group in data["groups"]:
        lines.append(f"\n{group['label']}:")
        for item in group["items"][:4]:
            line = f"• {item['title']}"
            if item["hint"]:
                line += f" ({item['hint']})"
            if item["snippet"]:
                line += f" – {item['snippet'][:140]}"
            if base_url:
                line += f"\n  {base_url}/{item['link']}"
            lines.append(line)
    return "\n".join(lines)
