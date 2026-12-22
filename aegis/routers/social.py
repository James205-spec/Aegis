"""WhatsApp-Agent: Export importieren, Profil, Social-Dashboard, Kontakte, Entwürfe, Berichte, Löschen."""
from __future__ import annotations

import asyncio
import logging
import secrets

from fastapi import APIRouter, Depends, File, HTTPException, Request, UploadFile
from fastapi.responses import Response
from pydantic import BaseModel

from ..core import Core
from ..db import now
from ..deps import current_user, get_core
from ..social import autosync, service, store
from ..social.store import SocialError
from .wellbeing import router as wellbeing_router

router = APIRouter(prefix="/api/whatsapp", tags=["whatsapp"])
log = logging.getLogger("aegis.social")


router.include_router(wellbeing_router)  # /api/whatsapp/befinden – Selbstbeobachtung (aegis/social/wellbeing.py)


def social_user(user: dict = Depends(current_user), core: Core = Depends(get_core)) -> dict:
    if not store.allowed(core, user):
        raise HTTPException(403, "Der WhatsApp-Agent ist für Ihre Rolle nicht freigegeben.")
    return user


def _fail(exc: SocialError) -> HTTPException:
    return HTTPException(404 if "nicht gefunden" in str(exc) else 422, str(exc))


@router.get("/meta")
def meta(user: dict = Depends(current_user), core: Core = Depends(get_core)):
    if not store.allowed(core, user):
        return {"allowed": False}
    return service.meta(core, user)


@router.get("/dashboard")
def dashboard(user: dict = Depends(social_user), core: Core = Depends(get_core)):
    return service.dashboard(core, user)


@router.get("/me")
def me(user: dict = Depends(social_user), core: Core = Depends(get_core)):
    return service.me(core, user)


@router.post("/me/analyze")
async def analyze_me(user: dict = Depends(social_user), core: Core = Depends(get_core)):
    try:
        return await service.analyze_self(core, user)
    except SocialError as exc:
        raise _fail(exc) from exc


# --- Import --------------------------------------------------------------------------
@router.post("/import")
async def upload_export(file: UploadFile = File(...), user: dict = Depends(social_user), core: Core = Depends(get_core)):
    """Liest den Export für die Vorschau. Die Upload-Datei wird nur gelesen; Medien bleiben bis zur Bestätigung
    (höchstens 30 Minuten) im Speicher, danach werden sie ausgewertet und verworfen."""
    name = (file.filename or "WhatsApp Chat.zip").replace("\\", "/").rsplit("/", 1)[-1][:200]
    if not name.lower().endswith((".zip", ".txt")):
        raise HTTPException(415, "Bitte den WhatsApp-Export als ZIP- oder TXT-Datei hochladen.")
    stream = file.file
    stream.seek(0, 2)
    size = stream.tell()
    stream.seek(0)
    if size > core.config.max_media_mb * 1024 * 1024:
        raise HTTPException(413, f"Der Export ist größer als {core.config.max_media_mb} MB. Tipp: „Ohne Medien“ "
                                 "exportieren oder weniger Zeitraum wählen.")
    try:
        return await asyncio.to_thread(store.prepare, core, user, name, stream)
    except SocialError as exc:
        raise _fail(exc) from exc


class CommitBody(BaseModel):
    me_name: str
    contact_id: str | None = None
    contact_name: str = ""
    relation: str = "sonstige"
    new_contact: bool = False


@router.post("/import/{token}")
async def commit_export(token: str, body: CommitBody, request: Request, user: dict = Depends(social_user),
                        core: Core = Depends(get_core)):
    try:
        chat, media = store.commit(core, user, token, body.me_name, body.contact_id, body.contact_name, body.relation,
                                   body.new_contact)
    except SocialError as exc:
        raise _fail(exc) from exc
    if media:
        async def work() -> None:
            try:
                await store.process_media(core, user, chat["id"], media)
            except Exception:  # noqa: BLE001
                log.exception("Medien des WhatsApp-Imports")
                store._set_media(core, chat["id"], state="fehler", finished_at=now())

        task = asyncio.create_task(work())
        request.app.state.tasks.add(task)
        task.add_done_callback(request.app.state.tasks.discard)
    return chat


# --- Automatischer Abgleich (WhatsApp für Mac/Windows, iPhone-Backup, Eingangsordner) ----
@router.get("/auto")
def auto_overview(user: dict = Depends(social_user), core: Core = Depends(get_core)):
    return autosync.overview(core, user)


class SourceBody(BaseModel):
    kind: str
    path: str = ""
    new_chats: bool = False


@router.post("/auto/sources")
async def auto_create(body: SourceBody, user: dict = Depends(social_user), core: Core = Depends(get_core)):
    try:
        return await asyncio.to_thread(autosync.create_source, core, user, body.kind, body.path,
                                       {"new_chats": body.new_chats})
    except SocialError as exc:
        raise _fail(exc) from exc


class SourceChat(BaseModel):
    key: str
    selected: bool | None = None
    relation: str | None = None


class SourceUpdate(BaseModel):
    enabled: bool | None = None
    interval_min: int | None = None
    new_chats: bool | None = None
    chats: list[SourceChat] = []


@router.patch("/auto/sources/{source_id}")
def auto_update(source_id: str, body: SourceUpdate, user: dict = Depends(social_user), core: Core = Depends(get_core)):
    try:
        return autosync.update_source(core, user, source_id, enabled_=body.enabled, interval_min=body.interval_min,
                                      options=None if body.new_chats is None else {"new_chats": body.new_chats},
                                      chats=[c.model_dump() for c in body.chats])
    except SocialError as exc:
        raise _fail(exc) from exc


@router.post("/auto/sources/{source_id}/run")
async def auto_run(source_id: str, request: Request, user: dict = Depends(social_user), core: Core = Depends(get_core)):
    """Jetzt abgleichen. Nachrichten sind sofort da; Sprachnachrichten und Bilder laufen danach im Hintergrund."""
    try:
        state = await autosync.run_source(core, user, source_id, process_media=False)
    except SocialError as exc:
        raise _fail(exc) from exc
    return autosync._source_out(core, autosync.source_row(core, user, source_id)) | {"result": state}


@router.delete("/auto/sources/{source_id}")
def auto_delete(source_id: str, user: dict = Depends(social_user), core: Core = Depends(get_core)):
    try:
        autosync.delete_source(core, user, source_id)
    except SocialError as exc:
        raise _fail(exc) from exc
    return {"ok": True}


@router.get("/chats")
def list_chats(user: dict = Depends(social_user), core: Core = Depends(get_core)):
    return store.chats(core, user)


@router.get("/chats/{chat_id}")
def get_chat(chat_id: str, user: dict = Depends(social_user), core: Core = Depends(get_core)):
    try:
        return store.chat_out(store.chat_row(core, user, chat_id))
    except SocialError as exc:
        raise _fail(exc) from exc


@router.delete("/chats/{chat_id}")
def delete_chat(chat_id: str, user: dict = Depends(social_user), core: Core = Depends(get_core)):
    try:
        store.delete_chat(core, user, chat_id)
    except SocialError as exc:
        raise _fail(exc) from exc
    return {"ok": True}


# --- Kontakte ------------------------------------------------------------------------
class ContactBody(BaseModel):
    name: str | None = None
    relation: str | None = None
    relation_note: str | None = None
    phone: str | None = None
    notes: str | None = None
    target_days: int | None = None


@router.get("/contacts")
def list_contacts(user: dict = Depends(social_user), core: Core = Depends(get_core)):
    return store.contacts(core, user)


@router.get("/contacts/{contact_id}")
def get_contact(contact_id: str, user: dict = Depends(social_user), core: Core = Depends(get_core)):
    try:
        return service.contact_detail(core, user, contact_id)
    except SocialError as exc:
        raise _fail(exc) from exc


@router.patch("/contacts/{contact_id}")
def update_contact(contact_id: str, body: ContactBody, user: dict = Depends(social_user),
                   core: Core = Depends(get_core)):
    fields = body.model_dump(exclude_unset=True)
    try:
        return store.update_contact(core, user, contact_id, **fields)
    except SocialError as exc:
        raise _fail(exc) from exc


@router.delete("/contacts/{contact_id}")
def delete_contact(contact_id: str, user: dict = Depends(social_user), core: Core = Depends(get_core)):
    try:
        return store.delete_contact(core, user, contact_id)
    except SocialError as exc:
        raise _fail(exc) from exc


@router.get("/contacts/{contact_id}/messages")
def contact_messages(contact_id: str, before: float | None = None, user: dict = Depends(social_user),
                     core: Core = Depends(get_core)):
    try:
        return service.messages_page(core, user, contact_id, before)
    except SocialError as exc:
        raise _fail(exc) from exc


@router.post("/contacts/{contact_id}/analyze")
async def analyze_contact(contact_id: str, user: dict = Depends(social_user), core: Core = Depends(get_core)):
    try:
        return await service.analyze_contact(core, user, contact_id)
    except SocialError as exc:
        raise _fail(exc) from exc


@router.post("/contacts/{contact_id}/chat")
def contact_chat(contact_id: str, user: dict = Depends(social_user), core: Core = Depends(get_core)):
    """Öffnet das Gespräch über diese Person: Ægis kennt dort Kennzahlen, Einschätzung und den Chatverlauf."""
    try:
        return service.conversation_for(core, user, contact_id)
    except SocialError as exc:
        raise _fail(exc) from exc


class DraftRequest(BaseModel):
    instruction: str = ""


@router.post("/contacts/{contact_id}/drafts")
async def make_drafts(contact_id: str, body: DraftRequest, user: dict = Depends(social_user),
                      core: Core = Depends(get_core)):
    try:
        return await service.create_drafts(core, user, contact_id, body.instruction)
    except SocialError as exc:
        raise _fail(exc) from exc


@router.get("/drafts")
def list_drafts(user: dict = Depends(social_user), core: Core = Depends(get_core)):
    return service.drafts_for(core, user, limit=60)


class DraftDecision(BaseModel):
    action: str
    text: str = ""


@router.post("/drafts/{draft_id}")
def decide_draft(draft_id: int, body: DraftDecision, user: dict = Depends(social_user), core: Core = Depends(get_core)):
    try:
        return service.decide_draft(core, user, draft_id, body.action, body.text)
    except SocialError as exc:
        raise _fail(exc) from exc


@router.get("/media/{message_id}")
def media(message_id: int, user: dict = Depends(social_user), core: Core = Depends(get_core)):
    try:
        row = store.media_preview(core, user, message_id)
    except SocialError as exc:
        raise _fail(exc) from exc
    return Response(bytes(row["preview"]), media_type=row["mime"], headers={"Cache-Control": "private, max-age=600"})


@router.get("/search")
def search(q: str, contact_id: str | None = None, user: dict = Depends(social_user), core: Core = Depends(get_core)):
    rows = store.search(core, user, q, contact_id or None, 40)
    names = {c["id"]: c["name"] for c in store.contacts(core, user)}
    chats = {c["id"]: c for c in store.chats(core, user)}
    return [{"id": r["id"], "ts": r["ts"], "is_me": bool(r["is_me"]), "sender": r["sender"], "kind": r["kind"],
             "text": store.message_text(r), "contact_id": chats.get(r["chat_id"], {}).get("contact_id"),
             "contact_name": names.get(chats.get(r["chat_id"], {}).get("contact_id"), r.get("chat_title") or ""),
             "chat_title": chats.get(r["chat_id"], {}).get("title", "")} for r in rows]


@router.delete("/all")
def delete_all(user: dict = Depends(social_user), core: Core = Depends(get_core)):
    return store.delete_everything(core, user)


# --- Berichte ------------------------------------------------------------------------
def _store_file(core: Core, user: dict, name: str, data: bytes) -> dict:
    file_id = secrets.token_urlsafe(12)
    core.db.x("INSERT INTO files(id, user_id, name, mime, content, created_at) VALUES(?,?,?,?,?,?)",
              (file_id, user["id"], name, "application/pdf", data, now()))
    return {"id": file_id, "name": name, "mime": "application/pdf", "size": len(data), "url": f"/api/files/{file_id}"}


@router.post("/me/report")
async def me_report(user: dict = Depends(social_user), core: Core = Depends(get_core)):
    from ..social import pdf

    data = await asyncio.to_thread(pdf.profile_pdf, user, service.me(core, user), service.dashboard(core, user))
    return _store_file(core, user, f"Verhaltensprofil {user['name']}.pdf", data)


@router.post("/contacts/{contact_id}/report")
async def contact_report(contact_id: str, user: dict = Depends(social_user), core: Core = Depends(get_core)):
    from ..social import pdf

    try:
        detail = service.contact_detail(core, user, contact_id)
    except SocialError as exc:
        raise _fail(exc) from exc
    data = await asyncio.to_thread(pdf.contact_pdf, user, detail)
    return _store_file(core, user, f"Kontaktprofil {detail['contact']['name']}.pdf", data)
