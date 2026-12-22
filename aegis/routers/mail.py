"""E-Mails: lokal vom Mac oder PC abrufen (Apple Mail, Thunderbird, Outlook, Eingangsordner), in Rechnungen und
Aufgaben aufteilen, Rechnungen als bezahlt markieren, Aufgaben ins Aufgaben-Board übernehmen."""
from __future__ import annotations

import json
import mimetypes
from urllib.parse import quote

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import Response
from pydantic import BaseModel

from ..core import Core
from ..deps import current_user, get_core
from ..mail import abruf, entwurf, quellen, store
from ..mail.store import MailError

router = APIRouter(prefix="/api/mails", tags=["mails"])


def mail_user(user: dict = Depends(current_user), core: Core = Depends(get_core)) -> dict:
    if not store.allowed(core, user):
        raise HTTPException(403, "Der E-Mail-Bereich ist ausgeschaltet (Einstellungen → E-Mail).")
    return user


def _fail(exc: Exception) -> HTTPException:
    return HTTPException(404 if "nicht gefunden" in str(exc) else 422, str(exc))


@router.get("/overview")
def overview(user: dict = Depends(mail_user), core: Core = Depends(get_core)):
    return abruf.overview(core, user)


@router.get("/rechnungen")
def invoices(status: str = "offen", user: dict = Depends(mail_user), core: Core = Depends(get_core)):
    return {"items": store.invoices(core, user, status), "stats": store.stats(core, user)}


class InvoiceUpdate(BaseModel):
    status: str | None = None
    issuer: str | None = None
    number: str | None = None
    amount: str | float | None = None
    due_date: str | None = None
    invoice_date: str | None = None
    iban: str | None = None
    note: str | None = None


@router.patch("/rechnungen/{invoice_id}")
def update_invoice(invoice_id: str, body: InvoiceUpdate, user: dict = Depends(mail_user),
                   core: Core = Depends(get_core)):
    try:
        return store.update_invoice(core, user, invoice_id, **body.model_dump(exclude_unset=True))
    except MailError as exc:
        raise _fail(exc) from exc


@router.get("/aufgaben")
def tasks(status: str = "offen", user: dict = Depends(mail_user), core: Core = Depends(get_core)):
    return {"items": store.tasks(core, user, status), "stats": store.stats(core, user)}


class TaskUpdate(BaseModel):
    status: str | None = None
    title: str | None = None
    detail: str | None = None
    due_date: str | None = None
    priority: str | None = None


@router.patch("/aufgaben/{task_id}")
def update_task(task_id: str, body: TaskUpdate, user: dict = Depends(mail_user), core: Core = Depends(get_core)):
    try:
        return store.update_task(core, user, task_id, **body.model_dump(exclude_unset=True))
    except MailError as exc:
        raise _fail(exc) from exc


@router.post("/aufgaben/{task_id}/board")
def task_to_board(task_id: str, user: dict = Depends(mail_user), core: Core = Depends(get_core)):
    try:
        return store.to_board(core, user, task_id)
    except MailError as exc:
        raise _fail(exc) from exc


@router.get("/liste")
def messages(q: str = "", kategorie: str = "", offset: int = 0, ansicht: str = "", konto: str = "",
             sortierung: str = "neu", absender: str = "", user: dict = Depends(mail_user), core: Core = Depends(get_core)):
    return store.messages(core, user, q, kategorie, 60, max(0, offset), view=ansicht, account=konto, sort=sortierung,
                          sender=absender)


@router.get("/facetten")
def facets(user: dict = Depends(mail_user), core: Core = Depends(get_core)):
    return store.facets(core, user)


class SeenBody(BaseModel):
    ids: list[str] | None = None
    alle: bool = False
    gelesen: bool = True


@router.post("/gelesen")
def mark_seen(body: SeenBody, user: dict = Depends(mail_user), core: Core = Depends(get_core)):
    if not body.alle and not body.ids:
        raise HTTPException(422, "Welche Mails? ids oder alle=true.")
    return {"geaendert": store.set_seen(core, user, None if body.alle else body.ids, body.gelesen)}


@router.get("/mail/{mail_id}")
def message(mail_id: str, user: dict = Depends(mail_user), core: Core = Depends(get_core)):
    try:
        out = store.message(core, user, mail_id)
    except MailError as exc:
        raise _fail(exc) from exc
    out["drafts"] = entwurf.drafts(core, user, "offen", mail_id, 5)
    return out


# --- Entwürfe ---------------------------------------------------------------------------------------------------
@router.get("/entwurf-modell")
def draft_model(user: dict = Depends(mail_user), core: Core = Depends(get_core)):
    """Wer schreibt gerade die Entwürfe – Lokal- oder API-Modus, welches Modell."""
    return entwurf.public_info(core, user) | {"prefs": entwurf.prefs(core, user)}


@router.get("/entwuerfe")
def list_drafts(status: str = "offen", user: dict = Depends(mail_user), core: Core = Depends(get_core)):
    return {"items": entwurf.drafts(core, user, status), "counts": entwurf.counts(core, user),
            "model": entwurf.public_info(core, user)}


class DraftCreate(BaseModel):
    art: str = "antwort"
    mail_id: str = ""
    an: list[str] | str | None = None
    cc: list[str] | str | None = None
    betreff: str = ""
    anweisung: str = ""
    ton: str | None = None


@router.post("/entwuerfe")
async def create_draft(body: DraftCreate, user: dict = Depends(mail_user), core: Core = Depends(get_core)):
    try:
        return await entwurf.create(core, user, body.art, body.mail_id, body.an, body.cc, body.betreff, body.anweisung,
                                    body.ton if body.ton is not None else "x")
    except MailError as exc:
        raise _fail(exc) from exc


@router.get("/entwuerfe/{draft_id}")
def get_draft(draft_id: str, user: dict = Depends(mail_user), core: Core = Depends(get_core)):
    try:
        return entwurf.get(core, user, draft_id)
    except MailError as exc:
        raise _fail(exc) from exc


class DraftUpdate(BaseModel):
    an: list[str] | str | None = None
    cc: list[str] | str | None = None
    betreff: str | None = None
    text: str | None = None
    von: str | None = None


@router.patch("/entwuerfe/{draft_id}")
def update_draft(draft_id: str, body: DraftUpdate, user: dict = Depends(mail_user), core: Core = Depends(get_core)):
    try:
        return entwurf.update(core, user, draft_id, body.an, body.cc, body.betreff, body.text, body.von)
    except MailError as exc:
        raise _fail(exc) from exc


class DraftRewrite(BaseModel):
    anweisung: str = ""
    ton: str | None = None


@router.post("/entwuerfe/{draft_id}/neu-formulieren")
async def rewrite_draft(draft_id: str, body: DraftRewrite, user: dict = Depends(mail_user),
                        core: Core = Depends(get_core)):
    try:
        return await entwurf.rewrite(core, user, draft_id, body.anweisung, body.ton)
    except MailError as exc:
        raise _fail(exc) from exc


@router.post("/entwuerfe/{draft_id}/freigeben")
def approve_draft(draft_id: str, body: DraftUpdate, user: dict = Depends(mail_user), core: Core = Depends(get_core)):
    try:
        return entwurf.approve(core, user, draft_id, body.text, body.betreff, body.an, body.cc)
    except MailError as exc:
        raise _fail(exc) from exc


@router.post("/entwuerfe/{draft_id}/gesendet")
def draft_sent(draft_id: str, user: dict = Depends(mail_user), core: Core = Depends(get_core)):
    try:
        return entwurf.mark_sent(core, user, draft_id)
    except MailError as exc:
        raise _fail(exc) from exc


@router.post("/entwuerfe/{draft_id}/senden")
async def send_draft(draft_id: str, user: dict = Depends(mail_user), core: Core = Depends(get_core)):
    try:
        return await entwurf.send(core, user, draft_id)
    except MailError as exc:
        raise _fail(exc) from exc


@router.post("/entwuerfe/{draft_id}/verwerfen")
def discard_draft(draft_id: str, user: dict = Depends(mail_user), core: Core = Depends(get_core)):
    try:
        return entwurf.discard(core, user, draft_id)
    except MailError as exc:
        raise _fail(exc) from exc


@router.delete("/entwuerfe/{draft_id}")
def delete_draft(draft_id: str, user: dict = Depends(mail_user), core: Core = Depends(get_core)):
    try:
        entwurf.delete(core, user, draft_id)
    except MailError as exc:
        raise _fail(exc) from exc
    return {"ok": True}


@router.get("/entwuerfe/{draft_id}/eml")
def draft_eml(draft_id: str, user: dict = Depends(mail_user), core: Core = Depends(get_core)):
    try:
        name, data = entwurf.eml(core, user, draft_id)
    except MailError as exc:
        raise _fail(exc) from exc
    return Response(data, media_type="message/rfc822",
                    headers={"Content-Disposition": f"attachment; filename*=UTF-8''{quote(name)}"})


class PrefsBody(BaseModel):
    unterschrift: str | None = None
    ton: str | None = None
    adressen: list[str] | str | None = None


@router.put("/einstellungen")
def save_prefs(body: PrefsBody, user: dict = Depends(mail_user), core: Core = Depends(get_core)):
    try:
        return entwurf.save_prefs(core, user, body.unterschrift, body.ton, body.adressen)
    except MailError as exc:
        raise _fail(exc) from exc


class Recategorize(BaseModel):
    kategorie: str


@router.post("/mail/{mail_id}/einordnen")
def recategorize(mail_id: str, body: Recategorize, user: dict = Depends(mail_user), core: Core = Depends(get_core)):
    try:
        return store.recategorize(core, user, mail_id, body.kategorie)
    except MailError as exc:
        raise _fail(exc) from exc


@router.post("/mail/{mail_id}/neu-einordnen")
async def reclassify(mail_id: str, user: dict = Depends(mail_user), core: Core = Depends(get_core)):
    try:
        store.message(core, user, mail_id)
    except MailError as exc:
        raise _fail(exc) from exc
    await store.classify(core, user, [mail_id])
    return store.message(core, user, mail_id)


@router.get("/mail/{mail_id}/anhang")
def attachment(mail_id: str, name: str, user: dict = Depends(mail_user), core: Core = Depends(get_core)):
    row = core.db.one("SELECT origin, host FROM mail_messages WHERE id = ? AND user_id = ?", (mail_id, user["id"]))
    if not row:
        raise HTTPException(404, "Mail nicht gefunden.")
    if row["host"] != abruf.host():
        raise HTTPException(422, f"Der Anhang liegt auf dem Rechner „{row['host']}“ – dort in Ægis öffnen.")
    try:
        data = quellen.original_attachment(json.loads(row["origin"] or "{}"), name)
    except (quellen.QuellenError, OSError) as exc:
        raise HTTPException(422, str(exc) or "Der Anhang ließ sich nicht lesen.") from exc
    mime = mimetypes.guess_type(name)[0] or "application/octet-stream"
    safe = name.replace('"', "").replace("\n", " ")[:160]
    return Response(data, media_type=mime, headers={
        "Content-Disposition": f"inline; filename*=UTF-8''{quote(safe)}",
        "Cache-Control": "no-store"})


@router.delete("/mail/{mail_id}")
def delete_message(mail_id: str, user: dict = Depends(mail_user), core: Core = Depends(get_core)):
    try:
        store.delete_message(core, user, mail_id)
    except MailError as exc:
        raise _fail(exc) from exc
    return {"ok": True}


@router.delete("/alle")
def delete_all(user: dict = Depends(mail_user), core: Core = Depends(get_core)):
    return {"ok": True, "deleted": store.delete_all(core, user)}


# --- Quellen ------------------------------------------------------------------------------------------------------
class SourceBody(BaseModel):
    kind: str
    path: str = ""


@router.post("/quellen")
def create_source(body: SourceBody, user: dict = Depends(mail_user), core: Core = Depends(get_core)):
    try:
        return abruf.create_source(core, user, body.kind, body.path)
    except MailError as exc:
        raise _fail(exc) from exc


class SourceUpdate(BaseModel):
    enabled: bool | None = None
    interval_min: int | None = None


@router.patch("/quellen/{source_id}")
def update_source(source_id: str, body: SourceUpdate, user: dict = Depends(mail_user), core: Core = Depends(get_core)):
    try:
        return abruf.update_source(core, user, source_id, enabled_=body.enabled, interval_min=body.interval_min)
    except MailError as exc:
        raise _fail(exc) from exc


@router.post("/quellen/{source_id}/abrufen")
async def run_source(source_id: str, warten: bool = False, user: dict = Depends(mail_user),
                     core: Core = Depends(get_core)):
    """Jetzt abrufen – läuft im Hintergrund (``warten=true``: bis der Durchlauf fertig ist)."""
    try:
        if warten:
            state = await abruf.run_source(core, user, source_id)
            return abruf.source_out(core, abruf.source_row(core, user, source_id)) | {"result": state}
        return abruf.start_source(core, user, source_id)
    except MailError as exc:
        raise _fail(exc) from exc


@router.delete("/quellen/{source_id}")
def delete_source(source_id: str, mit_mails: bool = False, user: dict = Depends(mail_user),
                  core: Core = Depends(get_core)):
    try:
        abruf.delete_source(core, user, source_id, with_mails=mit_mails)
    except MailError as exc:
        raise _fail(exc) from exc
    return {"ok": True}
