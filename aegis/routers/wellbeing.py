"""Befinden im WhatsApp-Agenten: Selbstbeobachtung aus eigenen Nachrichten, Arbeitszeiten vom iPhone, Löschen.

Alle Wege außer der Meldung des iPhones verlangen die Anmeldung und liefern nur die Daten der angemeldeten Person.
"""
from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from ..core import Core
from ..deps import current_user, get_core
from ..social import wellbeing
from ..social.store import SocialError

router = APIRouter(prefix="/befinden", tags=["befinden"])


def wellbeing_user(user: dict = Depends(current_user), core: Core = Depends(get_core)) -> dict:
    if not wellbeing.allowed(core, user):
        raise HTTPException(403, "Der Bereich „Befinden“ ist nicht freigegeben.")
    return user


def _fail(exc: SocialError) -> HTTPException:
    return HTTPException(404 if "nicht gefunden" in str(exc) else 422, str(exc))


@router.get("")
def overview(user: dict = Depends(current_user), core: Core = Depends(get_core)):
    if not wellbeing.allowed(core, user):
        return {"allowed": False}
    from ..localai import wellbeing as local_wellbeing

    return wellbeing.overview(core, user) | {"local_ai": local_wellbeing.available(core)}


@router.post("/lokal")
async def local_reflection(user: dict = Depends(wellbeing_user), core: Core = Depends(get_core)):
    """Einschätzung in eigenen Worten vom lokalen Modell (nur im Lokal-Modus, nie über einen Cloud-Anbieter)."""
    from ..llm.base import LLMError
    from ..localai import wellbeing as local_wellbeing

    data = wellbeing.overview(core, user)
    if not data.get("consent"):
        raise HTTPException(403, "Bitte zuerst zustimmen.")
    try:
        return await local_wellbeing.reflect(core, data)
    except LLMError as exc:
        raise HTTPException(409, str(exc)) from exc


class ConsentBody(BaseModel):
    consent: bool


@router.post("/zustimmung")
def consent(body: ConsentBody, user: dict = Depends(wellbeing_user), core: Core = Depends(get_core)):
    """Zustimmen – oder zurückziehen: Dann löscht Ægis Arbeitszeiten, Selbsteinschätzungen und den iPhone-Zugang."""
    if body.consent:
        wellbeing.give_consent(core, user)
        return {"consent": True}
    return {"consent": False, "deleted": wellbeing.delete_all(core, user)}


@router.delete("")
def delete_all(user: dict = Depends(wellbeing_user), core: Core = Depends(get_core)):
    return {"consent": False, "deleted": wellbeing.delete_all(core, user)}


class SettingsBody(BaseModel):
    notify: bool


@router.post("/einstellungen")
def settings(body: SettingsBody, user: dict = Depends(wellbeing_user), core: Core = Depends(get_core)):
    try:
        wellbeing.set_notify(core, user, body.notify)
    except SocialError as exc:
        raise _fail(exc) from exc
    return {"notify": body.notify}


class CheckinBody(BaseModel):
    mood: int
    note: str = ""


@router.post("/checkin")
def checkin(body: CheckinBody, user: dict = Depends(wellbeing_user), core: Core = Depends(get_core)):
    try:
        return wellbeing.checkin(core, user, body.mood, body.note)
    except SocialError as exc:
        raise _fail(exc) from exc


class TrackingBody(BaseModel):
    enabled: bool


@router.post("/standort")
def tracking(body: TrackingBody, user: dict = Depends(wellbeing_user), core: Core = Depends(get_core)):
    """Ein: neuer Zugangscode für die Kurzbefehle-Automation (nur jetzt sichtbar). Aus: Code wird wertlos."""
    try:
        if body.enabled:
            token = wellbeing.enable_tracking(core, user)
            return {"enabled": True, "token": token, "paths": {
                "ankunft": f"/api/whatsapp/befinden/ort/{token}/ankunft",
                "abfahrt": f"/api/whatsapp/befinden/ort/{token}/abfahrt"}}
        wellbeing.disable_tracking(core, user)
    except SocialError as exc:
        raise _fail(exc) from exc
    return {"enabled": False}


class WorkBody(BaseModel):
    day: str
    start: str
    end: str


@router.post("/arbeit")
def add_work(body: WorkBody, user: dict = Depends(wellbeing_user), core: Core = Depends(get_core)):
    try:
        return wellbeing.add_work(core, user, body.day, body.start, body.end)
    except SocialError as exc:
        raise _fail(exc) from exc


@router.delete("/arbeit")
def delete_work_all(user: dict = Depends(wellbeing_user), core: Core = Depends(get_core)):
    return {"deleted": wellbeing.delete_work(core, user)}


@router.delete("/arbeit/{work_id}")
def delete_work(work_id: int, user: dict = Depends(wellbeing_user), core: Core = Depends(get_core)):
    try:
        return {"deleted": wellbeing.delete_work(core, user, work_id)}
    except SocialError as exc:
        raise _fail(exc) from exc


@router.post("/ort/{token}/{event}")
def report(token: str, event: str, core: Core = Depends(get_core)):
    """Meldung der Kurzbefehle-Automation auf dem iPhone – ohne Anmeldung, nur mit dem persönlichen Zugangscode.

    Übertragen wird allein das Ereignis („ankunft“ oder „abfahrt“). Ægis nimmt keine Koordinaten an."""
    if not core.get_bool("social_enabled") or not core.get_bool("social_wellbeing"):
        raise HTTPException(404, "Zugang nicht gefunden.")
    try:
        return wellbeing.report(core, token, event)
    except SocialError as exc:
        raise HTTPException(404, "Zugang nicht gefunden.") from exc
