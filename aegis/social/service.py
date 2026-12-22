"""Zusammenspiel für Oberfläche, Chat-Tools und Telegram: Übersicht, Profil, Kontakt, Entwürfe, Akte für den Chat."""
from __future__ import annotations

import json
import secrets
from urllib.parse import quote

from ..core import Core
from ..db import now
from . import ai, stats, store, style
from . import text as tx
from .store import SocialError

DRAFT_STATUS = {"entwurf": "Entwurf", "freigegeben": "Freigegeben", "verworfen": "Verworfen"}


def _rows(core: Core, user: dict) -> list[dict]:
    """Alle Nachrichten des Nutzers – zwischengespeichert, bis sich etwas ändert."""
    cache = core.__dict__.setdefault("_social_rows", {})
    key = (core.db.val("SELECT count(*) FROM social_messages m JOIN social_chats c ON c.id = m.chat_id WHERE c.user_id = ?",
                       (user["id"],)),
           core.db.val("SELECT max(updated_at) FROM social_chats WHERE user_id = ?", (user["id"],)),
           core.db.val("SELECT max(updated_at) FROM social_contacts WHERE user_id = ?", (user["id"],)),
           core.db.val("SELECT count(*) FROM social_messages m JOIN social_chats c ON c.id = m.chat_id "
                       "WHERE c.user_id = ? AND (m.transcript != '' OR m.vision != '')", (user["id"],)))
    hit = cache.get(user["id"])
    if hit and hit[0] == key:
        return hit[1]
    rows = store.all_messages(core, user)
    cache[user["id"]] = (key, rows)
    return rows


def meta(core: Core, user: dict) -> dict:
    from .. import voice

    return {
        "allowed": store.allowed(core, user), "relations": store.RELATIONS, "targets": store.DEFAULT_TARGET_DAYS,
        "ai": bool(ai.text_model(core)), "vision": bool(ai.vision_model(core)),
        "transcribe": core.get_bool("social_transcribe") and voice.status(core).get("stt", False),
        "limits": store.media_limits(core), "note": ai.NOTE, "dimensions": ai.DIMENSIONS,
        "me_names": store.profile(core, user)["me_names"],
        "wellbeing": core.get_bool("social_wellbeing"),
        "counts": {"contacts": core.db.val("SELECT count(*) FROM social_contacts WHERE user_id = ?", (user["id"],)),
                   "chats": core.db.val("SELECT count(*) FROM social_chats WHERE user_id = ?", (user["id"],)),
                   "drafts": core.db.val("SELECT count(*) FROM social_drafts WHERE user_id = ? AND status = 'entwurf'",
                                         (user["id"],))},
    }


def dashboard(core: Core, user: dict) -> dict:
    contacts = store.contacts(core, user)
    rows = _rows(core, user)
    data = stats.overview(contacts, rows)
    for person in data["people"]:
        person["contact"] = {k: person["contact"][k] for k in ("id", "name", "relation", "relation_label", "target")}
    data["chats"] = store.chats(core, user)
    return data


def me(core: Core, user: dict) -> dict:
    rows = _rows(core, user)
    feat = style.features(rows)
    prof = store.profile(core, user)
    return {"stats": stats.self_stats(rows), "style": feat, "rules": style.rules(feat),
            "examples": style.examples(rows)["general"][:12], "analysis": prof["analysis"],
            "analysis_at": prof["analysis_at"], "me_names": prof["me_names"]}


def contact_detail(core: Core, user: dict, contact_id: str) -> dict:
    contact = store.contact(core, user, contact_id)
    rows = store.messages_for(core, user, contact_id=contact_id)
    pair = stats.pair_stats(rows, contact["name"], contact["target"])
    analysis = store.contact_analysis(core, user, contact_id)
    group_count = len(store.messages_for(core, user, contact_id=contact_id, include_groups=True)) - len(rows)
    images = [r for r in rows if r["kind"] == "bild"]
    has_preview = {r["message_id"] for r in core.db.q(
        "SELECT s.message_id FROM social_media s JOIN social_chats c ON c.id = s.chat_id WHERE c.contact_id = ?",
        (contact_id,))}
    gallery = [{"id": r["id"], "ts": r["ts"], "is_me": bool(r["is_me"]), "caption": r["text"],
                "vision": json.loads(r["vision"]) if r["vision"] else None, "preview": r["id"] in has_preview}
               for r in reversed(images) if r["id"] in has_preview or r["vision"]][:48]
    voice_notes = [{"id": r["id"], "ts": r["ts"], "is_me": bool(r["is_me"]), "text": r["transcript"]}
                   for r in reversed(rows) if r["kind"] in ("audio", "video") and r["transcript"]][:40]
    return {
        "contact": contact, "stats": pair, "analysis": analysis, "chats": store.chats(core, user, contact_id),
        "group_messages": group_count, "recent": [_message_out(r) for r in rows[-60:]],
        "gallery": gallery, "voice_notes": voice_notes, "drafts": drafts_for(core, user, contact_id),
        "conversations": core.db.q("SELECT id, title, updated_at FROM conversations WHERE user_id = ? AND "
                                   "social_contact_id = ? ORDER BY updated_at DESC LIMIT 10", (user["id"], contact_id)),
        "wa_link": wa_link(contact.get("phone"), ""),
    }


def _message_out(row: dict) -> dict:
    vision = json.loads(row["vision"]) if row.get("vision") else None
    return {"id": row["id"], "ts": row["ts"], "is_me": bool(row["is_me"]), "sender": row["sender"], "kind": row["kind"],
            "text": row["text"], "transcript": row["transcript"], "vision": vision, "edited": bool(row["edited"]),
            "chat_kind": row.get("chat_kind", "einzel")}


def messages_page(core: Core, user: dict, contact_id: str, before: float | None = None, limit: int = 80) -> list[dict]:
    store.contact_row(core, user, contact_id)
    rows = store.messages_for(core, user, contact_id=contact_id)
    if before:
        rows = [r for r in rows if r["ts"] < before]
    return [_message_out(r) for r in rows[-limit:]]


async def analyze_contact(core: Core, user: dict, contact_id: str) -> dict:
    contact = store.contact(core, user, contact_id)
    rows = store.messages_for(core, user, contact_id=contact_id)
    if len(rows) < 10:
        raise SocialError("Für eine Einschätzung braucht Ægis mindestens zehn Nachrichten.")
    pair = stats.pair_stats(rows, contact["name"], contact["target"])
    group_rows = store.messages_for(core, user, contact_id=contact_id, include_groups=True)
    try:
        result = await ai.assess_contact(core, contact, group_rows, pair)
    except ai.SocialAIError as exc:
        raise SocialError(str(exc)) from exc
    store.save_contact_analysis(core, user, contact_id, result)
    core.audit("social_contact_analyzed", result.get("model", ""), user)
    return result


async def analyze_self(core: Core, user: dict) -> dict:
    rows = _rows(core, user)
    if sum(1 for r in rows if r["is_me"]) < 20:
        raise SocialError("Für Ihr Profil braucht Ægis mindestens 20 eigene Nachrichten.")
    try:
        result = await ai.assess_self(core, rows, stats.self_stats(rows), style.features(rows))
    except ai.SocialAIError as exc:
        raise SocialError(str(exc)) from exc
    store.save_profile_analysis(core, user, result)
    core.audit("social_profile_analyzed", result.get("model", ""), user)
    return result


# --- Entwürfe ----------------------------------------------------------------------------
def wa_link(phone: str | None, text: str) -> str:
    """Offizieller „Click to Chat“-Link: öffnet WhatsApp mit vorausgefülltem Text – senden muss der Nutzer selbst."""
    number = (phone or "").lstrip("+")
    base = f"https://wa.me/{number}" if number else "https://wa.me/"
    return base + (f"?text={quote(text)}" if text else "")


def _draft_out(row: dict, phone: str = "") -> dict:
    variants = json.loads(row["variants"] or "[]")
    return {"id": row["id"], "contact_id": row["contact_id"], "instruction": row["instruction"],
            "incoming": row["incoming"], "variants": variants, "status": row["status"],
            "status_label": DRAFT_STATUS.get(row["status"], row["status"]), "final_text": row["final_text"],
            "author": row["author"], "created_at": row["created_at"], "decided_at": row["decided_at"],
            "wa_link": wa_link(phone, row["final_text"]) if row["status"] == "freigegeben" else ""}


def drafts_for(core: Core, user: dict, contact_id: str | None = None, limit: int = 30) -> list[dict]:
    sql = ("SELECT d.*, k.phone, k.name AS contact_name FROM social_drafts d JOIN social_contacts k ON k.id = d.contact_id "
           "WHERE d.user_id = ?")
    args: list = [user["id"]]
    if contact_id:
        sql += " AND d.contact_id = ?"
        args.append(contact_id)
    rows = core.db.q(sql + " ORDER BY d.created_at DESC LIMIT ?", (*args, limit))
    return [_draft_out(r, r["phone"]) | {"contact_name": r["contact_name"]} for r in rows]


async def create_drafts(core: Core, user: dict, contact_id: str, instruction: str = "", author: str = "nutzer") -> dict:
    contact = store.contact(core, user, contact_id)
    rows = _rows(core, user)
    recent = store.messages_for(core, user, contact_id=contact_id, limit=40, newest=True)
    feat = style.features(rows)
    if not feat.get("enough"):
        raise SocialError("Für Ihren Schreibstil braucht Ægis mindestens fünf eigene Textnachrichten.")
    profile_style = (store.profile(core, user)["analysis"] or {}).get("schreibstil") or {}
    try:
        result = await ai.drafts(core, contact, recent, feat, profile_style, style.examples(rows, contact_id),
                                 instruction[:500])
    except ai.SocialAIError as exc:
        raise SocialError(str(exc)) from exc
    draft_id = core.db.x("INSERT INTO social_drafts(user_id, contact_id, instruction, incoming, variants, status, "
                         "author, created_at) VALUES(?,?,?,?,?,?,?,?)",
                         (user["id"], contact_id, instruction[:500], result["incoming"],
                          json.dumps(result["variants"], ensure_ascii=False), "entwurf", author, now()))
    row = core.db.one("SELECT * FROM social_drafts WHERE id = ?", (draft_id,))
    return _draft_out(row, contact.get("phone", "")) | {"model": result["model"], "contact_name": contact["name"]}


def decide_draft(core: Core, user: dict, draft_id: int, action: str, text: str = "") -> dict:
    """Freigeben (der Nutzer kopiert den Text oder öffnet WhatsApp und sendet selbst) oder verwerfen."""
    row = core.db.one("SELECT d.*, k.phone FROM social_drafts d JOIN social_contacts k ON k.id = d.contact_id "
                      "WHERE d.id = ? AND d.user_id = ?", (draft_id, user["id"]))
    if not row:
        raise SocialError("Entwurf nicht gefunden.")
    if action == "freigeben":
        final = text.strip()[:4000]
        if not final:
            raise SocialError("Der freigegebene Text ist leer.")
        core.db.x("UPDATE social_drafts SET status = 'freigegeben', final_text = ?, decided_at = ? WHERE id = ?",
                  (final, now(), draft_id))
        core.audit("social_draft_approved", f"Entwurf {draft_id}", user)
    elif action == "verwerfen":
        core.db.x("UPDATE social_drafts SET status = 'verworfen', decided_at = ? WHERE id = ?", (now(), draft_id))
    else:
        raise SocialError("Unbekannte Aktion.")
    row = core.db.one("SELECT d.*, k.phone FROM social_drafts d JOIN social_contacts k ON k.id = d.contact_id "
                      "WHERE d.id = ?", (draft_id,))
    return _draft_out(row, row["phone"])


# --- Gespräch über einen Kontakt -----------------------------------------------------------
def conversation_for(core: Core, user: dict, contact_id: str, channel: str = "web", reuse: bool = True) -> dict:
    contact = store.contact(core, user, contact_id)
    if reuse:
        row = core.db.one("SELECT * FROM conversations WHERE user_id = ? AND social_contact_id = ? AND channel = ? "
                          "ORDER BY updated_at DESC LIMIT 1", (user["id"], contact_id, channel))
        if row:
            return row
    conv_id = secrets.token_urlsafe(9)
    core.db.x("INSERT INTO conversations(id, user_id, title, channel, created_at, updated_at, social_contact_id) "
              "VALUES(?,?,?,?,?,?,?)", (conv_id, user["id"], f"Über {contact['name']}", channel, now(), now(), contact_id))
    return core.db.one("SELECT * FROM conversations WHERE id = ?", (conv_id,))


def contact_markdown(core: Core, user: dict, contact_id: str, limit: int = 20000) -> str:
    """Kontaktakte für das Sprachmodell: Kennzahlen, Einschätzung, offene Fäden und die jüngsten Nachrichten."""
    contact = store.contact(core, user, contact_id)
    rows = store.messages_for(core, user, contact_id=contact_id)
    pair = stats.pair_stats(rows, contact["name"], contact["target"])
    analysis = store.contact_analysis(core, user, contact_id)
    lines = [f"# {contact['name']} ({contact['relation_label']}"
             + (f", {contact['relation_note']}" if contact["relation_note"] else "") + ")"]
    if contact["notes"]:
        lines += ["", "Notizen des Nutzers: " + contact["notes"]]
    if not pair.get("empty"):
        lines += ["", "## Kennzahlen (regelbasiert)",
                  f"- Chat von {stats.date_de(pair['first_ts'])} bis {stats.date_de(pair['last_ts'])}, "
                  f"{pair['messages']} Nachrichten ({pair['share_me']} % vom Nutzer), {pair['contact_days']} Kontakttage",
                  f"- Letzter Kontakt {stats.days_ago(pair['days_since'])}; Ziel: alle {contact['target']} Tage "
                  f"→ {pair['status']['label']}",
                  f"- Gespräche begonnen: Nutzer {pair['initiated_me']} %, {contact['name']} {100 - pair['initiated_me']} %",
                  f"- Antwortzeit (Median): Nutzer {tx.human_duration(pair['reply_me'])}, {contact['name']} "
                  f"{tx.human_duration(pair['reply_them'])}",
                  f"- {contact['name']}: {pair['them']['avg_words']} Wörter je Nachricht, Emojis in "
                  f"{pair['them']['emoji_share']} %, {pair['them']['voice_notes']} Sprachnachrichten, "
                  f"häufige Wörter: {', '.join(pair['them']['topics'][:12])}"]
    if analysis:
        lines += ["", f"## KI-Einschätzung des Kommunikationsverhaltens (Stand {stats.date_de(contact['analysis_at'])})",
                  analysis.get("kurzbild", "")]
        if analysis.get("ton"):
            lines.append(f"- Ton: {analysis['ton']['label']} – {analysis['ton']['erklaerung']}")
        for key, title in (("themen", "Themen"), ("wichtig", "Wichtig im Gespräch"), ("dynamik", "Dynamik"),
                           ("offene_faeden", "Offene Fäden"), ("anlaesse", "Anlässe")):
            items = analysis.get(key) or []
            if items:
                lines.append(f"- {title}: " + "; ".join(
                    (i.get("thema") or i.get("punkt") or i.get("anlass") or "") + (f" ({i['datum']})" if i.get("datum") else "")
                    + (f" – „{i['beleg']}“" if i.get("beleg") else "") for i in items))
    lines += ["", "## Jüngste Nachrichten (älteste zuerst)"]
    recent = [ai._line(r, "Nutzer", contact["name"]) for r in rows[-80:]]
    body = "\n".join(lines)
    tail = "\n".join(recent)
    if len(body) + len(tail) > limit:
        tail = tail[-(limit - len(body)):]
    return body + "\n" + tail
