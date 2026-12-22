"""Recherche-Akten: gesammelte Erkenntnisse zu einem Thema speichern, ergänzen und mit der KI besprechen.

Eine Akte bündelt Momentaufnahmen von Recherchen, eigene Notizen, Links, Dateien (Fotos, Videos, Dokumente, Audio)
und Ergänzungen der KI. Dateien liegen – wie alles andere – in der AES-256-verschlüsselten Datenbank; ihr Text und
ihre Metadaten werden beim Ablegen einmal ausgelesen, damit die KI sie kennt, ohne sie erneut zu verarbeiten. Sie gehört der
Person, die sie angelegt hat (Administratoren sehen alle). Momentaufnahmen enthalten nur die Ergebnisse, nicht das
Anfrageprotokoll; die Akte wird gelöscht, wenn sie länger als die eingestellte Frist nicht bearbeitet wurde.
"""
from __future__ import annotations

import asyncio
import datetime as dt
import io
import json
import secrets

from ..core import Core
from ..db import now
from .report import SEVERITY_LABEL

KINDS = {"recherche": "Recherche", "notiz": "Notiz", "link": "Link", "datei": "Datei"}
AUTHORS = {"nutzer": "Nutzer", "ki": "Ægis"}
MAX_ITEMS = 300
MAX_CONTENT = 20_000
MAX_FILE_TEXT = 12_000  # ausgelesener Text je Datei, den die KI später sieht
MEDIA_LABEL = {"image": "Bild", "video": "Video", "audio": "Audio"}
# Diese Typen zeigt der Browser direkt an; alles andere (auch SVG/HTML) wird nur heruntergeladen.
INLINE_MIME = {"image/jpeg", "image/png", "image/webp", "image/gif", "image/avif", "image/bmp", "video/mp4",
               "video/quicktime", "video/webm", "video/ogg", "audio/mpeg", "audio/mp4", "audio/x-m4a", "audio/aac",
               "audio/wav", "audio/x-wav", "audio/ogg", "audio/flac", "audio/webm", "application/pdf", "text/plain"}


class DossierError(Exception):
    """Fehler, die dem Nutzer angezeigt werden."""


def _out(row: dict) -> dict:
    return {"id": row["id"], "title": row["title"], "description": row["description"], "user_id": row["user_id"],
            "user_name": row.get("user_name") or "", "created_at": row["created_at"], "updated_at": row["updated_at"],
            "item_count": row.get("item_count", 0), "case_count": row.get("case_count", 0)}


def item_out(row: dict) -> dict:
    data = json.loads(row["data"] or "{}")
    out = {"id": row["id"], "kind": row["kind"], "kind_label": KINDS.get(row["kind"], row["kind"]),
           "author": row["author"], "author_label": AUTHORS.get(row["author"], row["author"]),
           "user_name": row.get("user_name") or "", "case_id": row["case_id"], "title": row["title"],
           "content": row["content"], "url": row["url"], "data": data,
           "created_at": row["created_at"], "updated_at": row["updated_at"]}
    if row["kind"] == "datei" and data.get("file_id"):
        base = f"/api/osint/dossiers/{row['dossier_id']}/files/{data['file_id']}"
        out["file_url"] = base
        out["preview_url"] = f"{base}?preview=1" if data.get("preview") else (
            base if data.get("mime") in INLINE_MIME and data.get("media") == "image" else "")
        out["kind_label"] = MEDIA_LABEL.get(data.get("media"), "Datei")
    return out


def retention_days(core: Core) -> int:
    return max(7, min(core.get_int("osint_dossier_retention_days", 365), 3650))


# --- Akten -----------------------------------------------------------------------------
def create(core: Core, user: dict, title: str, description: str = "") -> dict:
    title = " ".join((title or "").split())[:120]
    if len(title) < 2:
        raise DossierError("Bitte einen Titel für die Akte angeben.")
    dossier_id = secrets.token_urlsafe(9)
    core.db.x("INSERT INTO osint_dossiers(id, user_id, title, description, created_at, updated_at) VALUES(?,?,?,?,?,?)",
              (dossier_id, user["id"], title, (description or "").strip()[:2000], now(), now()))
    core.audit("osint_dossier_created", title, user)
    return get(core, dossier_id, user)


def _row(core: Core, dossier_id: str, user: dict | None) -> dict:
    row = core.db.one("SELECT d.*, u.name AS user_name FROM osint_dossiers d LEFT JOIN users u ON u.id = d.user_id "
                      "WHERE d.id = ?", ((dossier_id or "").strip(),))
    if not row or (user is not None and user.get("role") != "admin" and row["user_id"] != user["id"]):
        raise DossierError("Akte nicht gefunden.")
    return row


def get(core: Core, dossier_id: str, user: dict | None) -> dict:
    row = _row(core, dossier_id, user)
    items = core.db.q("SELECT i.*, u.name AS user_name FROM osint_dossier_items i LEFT JOIN users u ON u.id = i.user_id "
                      "WHERE i.dossier_id = ? ORDER BY i.created_at, i.id", (row["id"],))
    out = _out(row)
    out["items"] = [item_out(i) for i in items]
    out["item_count"] = len(items)
    out["case_count"] = sum(1 for i in items if i["kind"] == "recherche")
    out["expires_at"] = row["updated_at"] + retention_days(core) * 86400
    live = {r["id"] for r in core.db.q("SELECT id FROM osint_cases WHERE id IN (" + ",".join(
        "?" * len([i for i in items if i["case_id"]])) + ")", [i["case_id"] for i in items if i["case_id"]])} \
        if any(i["case_id"] for i in items) else set()
    for item in out["items"]:
        item["case_available"] = bool(item["case_id"]) and item["case_id"] in live
    return out


def list_for(core: Core, user: dict) -> list[dict]:
    purge_expired(core)
    where, params = ("", ()) if user.get("role") == "admin" else ("WHERE d.user_id = ?", (user["id"],))
    rows = core.db.q(
        "SELECT d.*, u.name AS user_name, "
        "(SELECT count(*) FROM osint_dossier_items i WHERE i.dossier_id = d.id) AS item_count, "
        "(SELECT count(*) FROM osint_dossier_items i WHERE i.dossier_id = d.id AND i.kind = 'recherche') AS case_count "
        f"FROM osint_dossiers d LEFT JOIN users u ON u.id = d.user_id {where} ORDER BY d.updated_at DESC LIMIT 200",
        params)
    out = []
    for row in rows:
        item = _out(row)
        risks = [json.loads(r["data"] or "{}").get("risk") for r in core.db.q(
            "SELECT data FROM osint_dossier_items WHERE dossier_id = ? AND kind = 'recherche'", (row["id"],))]
        item["risk"] = next((r for r in ("hoch", "mittel", "gering") if r in risks), None)
        out.append(item)
    return out


def resolve(core: Core, user: dict, ref: str | None, fallback: str = "") -> dict:
    """Findet eine Akte über ID oder Titel (für KI und Telegram). Leer = ``fallback`` (Akte des Gesprächs)."""
    ref = (ref or "").strip() or fallback
    if not ref:
        raise DossierError("Welche Akte? Bitte Titel oder Nummer angeben – osint_dossiers listet alle Akten.")
    try:
        return get(core, ref, user)
    except DossierError:
        pass
    own = list_for(core, user)
    needle = ref.lower()
    match = next((d for d in own if d["title"].lower() == needle), None) \
        or next((d for d in own if needle in d["title"].lower()), None)
    if not match:
        raise DossierError(f"Keine Akte „{ref}“ gefunden.")
    return get(core, match["id"], user)


def update(core: Core, dossier_id: str, user: dict, title: str | None = None, description: str | None = None) -> dict:
    row = _row(core, dossier_id, user)
    new_title = " ".join((title if title is not None else row["title"]).split())[:120]
    if len(new_title) < 2:
        raise DossierError("Bitte einen Titel für die Akte angeben.")
    new_desc = (description if description is not None else row["description"]).strip()[:2000]
    core.db.x("UPDATE osint_dossiers SET title = ?, description = ?, updated_at = ? WHERE id = ?",
              (new_title, new_desc, now(), row["id"]))
    return get(core, row["id"], user)


def delete(core: Core, dossier_id: str, user: dict) -> None:
    row = _row(core, dossier_id, user)
    core.db.x("UPDATE conversations SET dossier_id = NULL WHERE dossier_id = ?", (row["id"],))
    core.db.x("DELETE FROM osint_dossier_files WHERE dossier_id = ?", (row["id"],))
    core.db.x("DELETE FROM osint_dossier_items WHERE dossier_id = ?", (row["id"],))
    core.db.x("DELETE FROM osint_dossiers WHERE id = ?", (row["id"],))
    core.audit("osint_dossier_deleted", row["title"], user)


def _touch(core: Core, dossier_id: str) -> None:
    core.db.x("UPDATE osint_dossiers SET updated_at = ? WHERE id = ?", (now(), dossier_id))


def purge_expired(core: Core) -> int:
    limit = now() - retention_days(core) * 86400
    stale = [r["id"] for r in core.db.q("SELECT id FROM osint_dossiers WHERE updated_at < ?", (limit,))]
    if stale:
        marks = ",".join("?" * len(stale))
        core.db.x(f"UPDATE conversations SET dossier_id = NULL WHERE dossier_id IN ({marks})", stale)
        core.db.x(f"DELETE FROM osint_dossier_files WHERE dossier_id IN ({marks})", stale)
        core.db.x(f"DELETE FROM osint_dossier_items WHERE dossier_id IN ({marks})", stale)
        core.db.x(f"DELETE FROM osint_dossiers WHERE id IN ({marks})", stale)
    return len(stale)


# --- Einträge ----------------------------------------------------------------------------
def add_item(core: Core, dossier_id: str, user: dict, kind: str, title: str = "", content: str = "", url: str = "",
             data: dict | None = None, author: str = "nutzer", case_id: str | None = None) -> dict:
    row = _row(core, dossier_id, user)
    if kind not in KINDS:
        raise DossierError("Unbekannte Art von Eintrag.")
    if author not in AUTHORS:
        author = "nutzer"
    title = " ".join((title or "").split())[:200]
    content = (content or "").strip()[:MAX_CONTENT]
    url = (url or "").strip()[:1000]
    if url and not url.lower().startswith(("https://", "http://")):
        raise DossierError("Links müssen mit https:// oder http:// beginnen.")
    if kind == "notiz" and not content:
        raise DossierError("Die Notiz ist leer.")
    if kind == "link" and not url:
        raise DossierError("Bitte eine Adresse angeben.")
    if kind == "datei" and not (data or {}).get("file_id"):
        raise DossierError("Dateien bitte über „Datei hinzufügen“ hochladen.")
    count = core.db.val("SELECT count(*) FROM osint_dossier_items WHERE dossier_id = ?", (row["id"],))
    if count >= MAX_ITEMS:
        raise DossierError(f"Eine Akte fasst höchstens {MAX_ITEMS} Einträge – bitte eine neue Akte anlegen.")
    item_id = core.db.x(
        "INSERT INTO osint_dossier_items(dossier_id, kind, author, user_id, case_id, title, content, url, data, "
        "created_at, updated_at) VALUES(?,?,?,?,?,?,?,?,?,?,?)",
        (row["id"], kind, author, user["id"], case_id, title, content, url,
         json.dumps(data or {}, ensure_ascii=False, default=str), now(), now()))
    _touch(core, row["id"])
    item = core.db.one("SELECT i.*, u.name AS user_name FROM osint_dossier_items i LEFT JOIN users u ON u.id = i.user_id "
                       "WHERE i.id = ?", (item_id,))
    return item_out(item)


def _person_snapshot(case: dict, result: dict, number: int | None) -> tuple[str, str, dict] | None:
    from .person import candidate_markdown

    section = (result.get("sections") or {}).get("person") or {}
    candidates = section.get("candidates") or []
    chosen = [c for c in candidates if number is None or c["n"] == number]
    if not chosen:
        return None
    keep = ("n", "name", "city", "birth_year", "match", "reasons", "positions", "holdings", "relations", "family",
            "mentions", "press", "sanctions", "facts", "charts", "timeline", "confidence_counts")
    people = []
    for cand in chosen:
        slim = {k: cand.get(k) for k in keep}
        slim["images"] = [{k: i.get(k) for k in ("id", "kind_label", "thumb", "url", "page_url", "alt", "source")}
                          for i in (cand.get("images") or [])[:6]]
        slim["companies"] = [{k: c.get(k) for k in ("name", "register", "city", "status_label", "roles", "website")}
                             for c in (cand.get("companies") or [])[:8]]
        people.append(slim)
    sources = [{"n": s["n"], "title": s["title"], "url": s["url"], "source_name": s["source_name"]}
               for s in result.get("sources") or []][:60]
    data = {"case_id": case["id"], "kind": case["kind"], "kind_label": case["kind_label"], "target": case["target"],
            "purpose_label": case["purpose_label"], "risk": result.get("risk"), "score": result.get("score"),
            "summary": result.get("summary", ""), "case_created_at": case["created_at"], "findings": [], "ok": [],
            "facts": [{"label": f["label"], "value": f["value"], "source": f.get("source")} for f in
                      (chosen[0].get("facts") or [])][:16], "charts": (chosen[0].get("charts") or [])[:3],
            "sources": sources, "person": people, "candidate": number}
    title = (f"Personen-Akte: {chosen[0]['name']}" + (f" ({chosen[0]['city']})" if chosen[0]["city"] else "")
             if number else f"{case['kind_label']}: {case['target']}")
    created = dt.datetime.fromtimestamp(case["created_at"]).strftime("%d.%m.%Y")
    text = [f"Personenprüfung vom {created} · Zweck: {case['purpose_label']} ({case.get('purpose_note') or ''})."]
    text += [candidate_markdown(case, c, result.get("sources") or []) for c in chosen]
    return title, "\n\n".join(text), data


def snapshot(case: dict, number: int | None = None) -> tuple[str, str, dict]:
    """Momentaufnahme einer Recherche: Titel, Text für die KI, Daten für die Anzeige."""
    result = case.get("result") or {}
    if case.get("kind") == "personcheck":
        person_view = _person_snapshot(case, result, number)
        if person_view:
            return person_view
    findings = [f for f in result.get("findings") or [] if f["severity"] != "ok"]
    good = [f for f in result.get("findings") or [] if f["severity"] == "ok"]
    numbers = {}
    for f in findings[:14]:
        numbers.update({n: True for n in f.get("sources") or []})
    sources = [{"n": s["n"], "title": s["title"], "url": s["url"], "source_name": s["source_name"]}
               for s in result.get("sources") or []][:40]
    data = {
        "case_id": case["id"], "kind": case["kind"], "kind_label": case["kind_label"], "target": case["target"],
        "purpose_label": case["purpose_label"], "risk": result.get("risk"), "score": result.get("score"),
        "summary": result.get("summary", ""), "case_created_at": case["created_at"],
        "findings": [{k: f.get(k) for k in ("severity", "area", "title", "detail", "advice", "sources")}
                     for f in findings[:14]],
        "ok": [f["title"] for f in good[:10]],
        "facts": [{"label": f["label"], "value": f["value"], "source": f.get("source")} for f in result.get("facts") or []][:16],
        "charts": [c for c in result.get("charts") or [] if c.get("key") != "zeitreihe"][:4],
        "sources": sources,
    }
    title = f"{case['kind_label']}: {case['target']}"
    created = dt.datetime.fromtimestamp(case["created_at"]).strftime("%d.%m.%Y")
    lines = [f"Recherche vom {created} · Zweck: {case['purpose_label']} · Risiko {data['risk']} ({data['score']}/100)."]
    lines += [f"- {f['label']}: {f['value']}" for f in data["facts"]]
    if findings:
        lines.append("Befunde:")
        lines += [f"- [{SEVERITY_LABEL[f['severity']]}] {f['title']}" + (f" – {f['detail'][:240]}" if f.get("detail") else "")
                  for f in findings[:14]]
    if good:
        lines.append("Ohne Befund: " + "; ".join(f["title"] for f in good[:10]))
    sections = result.get("sections") or {}
    reg = sections.get("register") or {}
    if reg.get("found"):
        lines.append(f"Handelsregister: {reg['name']}, {reg['register']}, {reg['address']} ({reg['status_label']}).")
        if reg.get("management"):
            lines.append("Vertretung: " + "; ".join(f"{p['name']} ({p['role']}"
                                                    + (f", seit {p['since']}" if p["since"] else "") + ")"
                                                    for p in reg["management"][:8]))
        if reg.get("owners"):
            lines.append("Gesellschafter: " + "; ".join(
                f"{o['name']}" + (f" {o['share']} %" if o["share"] is not None else "") for o in reg["owners"][:8]))
        if reg.get("financials"):
            lines.append("Bilanzkennzahlen (Bundesanzeiger, in Euro):")
            lines += [f"- {r['year']}: Umsatz {r['revenue']}, Jahresergebnis {r['earnings']}, Eigenkapital "
                      f"{r['equity']}, Mitarbeiter {r['employees']}" for r in reg["financials"]]
            data["financials"] = reg["financials"]
    differing = [r for r in (sections.get("consistency") or {}).get("rows") or [] if r["status"] == "abweichung"]
    if differing:
        lines.append("Abweichungen zwischen den Quellen:")
        lines += [f"- {r['field']}: " + "; ".join(f"{v['source']}: {v['value']}" for v in r["values"])
                  for r in differing[:8]]
    ai = sections.get("ai") or {}
    if ai.get("items"):
        lines.append(f"KI-Analyse ({ai.get('model')}): {ai.get('summary') or ''}")
        lines += [f"- {i['title']} – {i['text'][:240]}" for i in ai["items"][:6]]
    return title, "\n".join(lines), data


def add_case(core: Core, dossier_id: str, user: dict, case: dict, author: str = "nutzer") -> dict:
    if case.get("status") == "laeuft":
        raise DossierError("Die Recherche läuft noch – bitte warten, bis sie fertig ist.")
    existing = core.db.one("SELECT id FROM osint_dossier_items WHERE dossier_id = ? AND case_id = ?",
                           (dossier_id, case["id"]))
    if existing:
        raise DossierError("Diese Recherche ist bereits in der Akte.")
    title, content, data = snapshot(case)
    return add_item(core, dossier_id, user, "recherche", title, content, data=data, author=author, case_id=case["id"])


def _item_row(core: Core, dossier_id: str, item_id: int, user: dict) -> dict:
    _row(core, dossier_id, user)
    item = core.db.one("SELECT * FROM osint_dossier_items WHERE id = ? AND dossier_id = ?", (item_id, dossier_id))
    if not item:
        raise DossierError("Eintrag nicht gefunden.")
    return item


def update_item(core: Core, dossier_id: str, item_id: int, user: dict, title: str | None = None,
                content: str | None = None, url: str | None = None) -> dict:
    item = _item_row(core, dossier_id, item_id, user)
    new = {"title": " ".join((title if title is not None else item["title"]).split())[:200],
           "content": (content if content is not None else item["content"]).strip()[:MAX_CONTENT],
           "url": (url if url is not None else item["url"]).strip()[:1000]}
    if new["url"] and not new["url"].lower().startswith(("https://", "http://")):
        raise DossierError("Links müssen mit https:// oder http:// beginnen.")
    if item["kind"] == "notiz" and not new["content"]:
        raise DossierError("Die Notiz ist leer.")
    core.db.x("UPDATE osint_dossier_items SET title = ?, content = ?, url = ?, updated_at = ? WHERE id = ?",
              (new["title"], new["content"], new["url"], now(), item_id))
    _touch(core, dossier_id)
    row = core.db.one("SELECT i.*, u.name AS user_name FROM osint_dossier_items i LEFT JOIN users u ON u.id = i.user_id "
                      "WHERE i.id = ?", (item_id,))
    return item_out(row)


def delete_item(core: Core, dossier_id: str, item_id: int, user: dict) -> None:
    _item_row(core, dossier_id, item_id, user)
    core.db.x("DELETE FROM osint_dossier_files WHERE item_id = ?", (item_id,))
    core.db.x("DELETE FROM osint_dossier_items WHERE id = ?", (item_id,))
    _touch(core, dossier_id)


# --- Dateien ------------------------------------------------------------------------------
def _safe_name(name: str) -> str:
    name = (name or "datei").replace("\\", "/").rsplit("/", 1)[-1].strip().replace("\x00", "")
    return name[:200] or "datei"


def _mime(name: str) -> str:
    from ..rag.extract import TEXT_EXT, extension, mime_for

    mime = mime_for(name)
    if mime == "text/plain" and extension(name) not in TEXT_EXT:
        return "application/octet-stream"
    return mime


def _preview(name: str, data: bytes, media: str | None) -> bytes | None:
    """Verkleinerte JPEG-Ansicht für Fotos – so zeigt der Browser auch HEIC, TIFF oder riesige Bilder an."""
    if media != "image" or name.lower().endswith((".gif", ".svg")):
        return None
    from PIL import ImageOps

    from ..media import MediaError, open_image

    try:
        image = open_image(data)
        image = ImageOps.exif_transpose(image) or image
        image.thumbnail((1600, 1600))
        output = io.BytesIO()
        image.convert("RGB").save(output, "JPEG", quality=85)  # ohne EXIF: die Vorschau verrät keinen Ort
        return output.getvalue()
    except (MediaError, OSError, ValueError):
        return None


async def add_file(core: Core, dossier_id: str, user: dict, name: str, data: bytes, note: str = "",
                   title: str = "", author: str = "nutzer", text: str | None = None,
                   meta: dict | None = None) -> dict:
    """Legt eine Datei in der Akte ab. Text (auch per OCR) und Metadaten werden einmal ausgelesen und gespeichert."""
    from ..llm import LLMError
    from ..rag.extract import SUPPORTED_EXT, ExtractionError, extension
    from . import metadata

    row = _row(core, dossier_id, user)
    name = _safe_name(name)
    if not data:
        raise DossierError(f"„{name}“ ist leer.")
    limit = core.config.max_upload_mb * 1024 * 1024
    if len(data) > limit:
        raise DossierError(f"„{name}“ ist größer als {core.config.max_upload_mb} MB.")
    mime = _mime(name)
    if meta is None:  # bereits ausgelesene Chat-Anhänge bringen Text und Metadaten mit
        meta = await asyncio.to_thread(metadata.safe_inspect, name, data)
    media = (meta or {}).get("media") or next((m for m in ("image", "video", "audio") if mime.startswith(m)), None)
    if text is None and extension(name) in SUPPORTED_EXT:
        text = ""
        try:
            text = await core.kb.extract_text(name, mime, data)
        except (ExtractionError, LLMError):
            text = ""
    text = text or ""
    preview = await asyncio.to_thread(_preview, name, data, media)
    file_id = secrets.token_urlsafe(12)
    info = {"file_id": file_id, "name": name, "mime": mime, "size": len(data), "media": media,
            "preview": bool(preview), "text": text[:MAX_FILE_TEXT], "text_chars": len(text)}
    if meta and not meta.get("error"):
        info["meta"] = {"type": meta.get("type", ""), "fields": meta.get("fields", {}), "gps": meta.get("gps")}
    item = add_item(core, row["id"], user, "datei", title or name, note, data=info, author=author)
    try:
        core.db.x("INSERT INTO osint_dossier_files(id, dossier_id, item_id, name, mime, size, content, preview, "
                  "created_at) VALUES(?,?,?,?,?,?,?,?,?)",
                  (file_id, row["id"], item["id"], name, mime, len(data), data, preview, now()))
    except Exception:
        core.db.x("DELETE FROM osint_dossier_items WHERE id = ?", (item["id"],))
        raise
    core.audit("osint_dossier_file_added", f"{name} → {row['title']}", user)
    return item


def get_file(core: Core, dossier_id: str, file_id: str, user: dict) -> dict:
    row = _row(core, dossier_id, user)
    found = core.db.one("SELECT * FROM osint_dossier_files WHERE id = ? AND dossier_id = ?", (file_id, row["id"]))
    if not found:
        raise DossierError("Datei nicht gefunden.")
    return found


def _human_size(size: int) -> str:
    from .mediameta import human_size

    return human_size(size)


# --- Gespräch mit der KI -------------------------------------------------------------------
def conversation_for(core: Core, dossier_id: str, user: dict, channel: str = "web", reuse: bool = True) -> dict:
    """Das Gespräch zu dieser Akte (je Person und Kanal eines; wird bei Bedarf angelegt)."""
    from ..agent.runner import create_conversation

    row = _row(core, dossier_id, user)
    conv = core.db.one("SELECT * FROM conversations WHERE dossier_id = ? AND user_id = ? AND channel = ? "
                       "ORDER BY updated_at DESC LIMIT 1", (row["id"], user["id"], channel)) if reuse else None
    if conv:
        return conv
    conv = create_conversation(core, user["id"], channel, title=f"Akte: {row['title']}"[:80])
    core.db.x("UPDATE conversations SET dossier_id = ? WHERE id = ?", (row["id"], conv["id"]))
    return core.db.one("SELECT * FROM conversations WHERE id = ?", (conv["id"],))


def _when(ts: float) -> str:
    return dt.datetime.fromtimestamp(ts).strftime("%d.%m.%Y %H:%M")


def as_markdown(dossier: dict, limit: int | None = None, base_url: str = "") -> str:
    """Inhalt der Akte als Markdown – für die KI (mit Längenbegrenzung) und den PDF-Export."""
    head = [f"# Recherche-Akte: {dossier['title']}", ""]
    if dossier["description"]:
        head += [dossier["description"], ""]
    head += [f"Angelegt {_when(dossier['created_at'])} von {dossier['user_name'] or '–'} · zuletzt geändert "
             f"{_when(dossier['updated_at'])} · {dossier['item_count']} Einträge", ""]
    blocks = []
    for number, item in enumerate(dossier["items"], 1):
        author = "Ægis (KI)" if item["author"] == "ki" else (item["user_name"] or "Nutzer")
        title = item["title"] or item["kind_label"]
        lines = [f"## {number}. {title}", f"*{item['kind_label']} · {author} · {_when(item['created_at'])}*", ""]
        if item["kind"] == "recherche":
            lines.append(item["content"])
            if base_url and item.get("case_available"):
                lines.append(f"Vollständiger Bericht: {base_url}/#/recherche/{item['case_id']}")
        elif item["kind"] == "link":
            lines.append(f"{item['url']}" + (f"\n\n{item['content']}" if item["content"] else ""))
        elif item["kind"] == "datei":
            info = item["data"]
            lines.append(f"Datei: {info.get('name')} ({info.get('mime')}, {_human_size(info.get('size', 0))})")
            if item["content"]:
                lines += ["", item["content"]]
            meta = info.get("meta") or {}
            if meta.get("fields"):
                lines += ["", "Metadaten: " + "; ".join(f"{k}: {v}" for k, v in list(meta["fields"].items())[:20])]
            if meta.get("gps"):
                lines.append(f"GPS-Position: {meta['gps']['lat']}, {meta['gps']['lon']}")
            if info.get("text"):
                cut = " (Auszug)" if info.get("text_chars", 0) > len(info["text"]) else ""
                lines += ["", f"Inhalt{cut}:", info["text"]]
        else:
            lines.append(item["content"])
        quellen = item["data"].get("sources") if item["kind"] != "recherche" else None
        if quellen:
            lines += ["", "Quellen: " + "; ".join(f"{s.get('title') or s['url']} ({s['url']})" for s in quellen[:12])]
        blocks.append("\n".join(lines) + "\n")
    if limit is None:
        return "\n".join(head + blocks)
    text = "\n".join(head)
    kept: list[str] = []
    budget = limit - len(text)
    for block in reversed(blocks):  # jüngste Einträge haben Vorrang; ältere erscheinen notfalls nur mit Titel
        if len(block) <= budget:
            kept.insert(0, block)
            budget -= len(block)
        else:
            first = block.split("\n", 1)[0]
            kept.insert(0, first + " (gekürzt – vollständig über osint_dossier_read)\n")
            budget -= len(first) + 60
    return text + "\n" + "\n".join(kept)
