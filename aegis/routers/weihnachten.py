"""Christmas: advent calendar, gift ideas and greetings (aegis/weihnachten) – everybody sees only their own."""
from __future__ import annotations

from contextlib import contextmanager

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from ..core import Core
from ..deps import current_user, get_core
from ..weihnachten import WeihnachtenError, geschenke, gruesse, kalender

router = APIRouter(prefix="/api/weihnachten", tags=["weihnachten"])


class SuggestBody(BaseModel):
    person: str = Field(max_length=100)
    budget: int = Field(0, ge=0, le=geschenke.MAX_BUDGET)
    occasion: str = Field("", max_length=30)
    hint: str = Field("", max_length=400)


class IdeaBody(BaseModel):
    person: str = Field(max_length=100)
    title: str = Field(max_length=200)
    occasion: str = Field("", max_length=30)


class IdeaPatch(BaseModel):
    status: str = Field(max_length=20)


class DraftBody(BaseModel):
    name: str = Field(max_length=100)
    occasion: str = Field("", max_length=30)
    tone: str = Field("", max_length=30)
    hint: str = Field("", max_length=500)


class GreetingBody(BaseModel):
    recipient: int
    text: str = Field(max_length=5000)
    name: str = Field("", max_length=100)
    at: float | None = None


@contextmanager
def _errors():
    try:
        yield
    except WeihnachtenError as exc:
        raise HTTPException(exc.status, str(exc)) from exc


@router.get("/kalender")
def calendar(user: dict = Depends(current_user), core: Core = Depends(get_core)):
    return kalender.status(core, user)


@router.post("/kalender/{nr}")
def open_door(nr: int, user: dict = Depends(current_user), core: Core = Depends(get_core)):
    with _errors():
        return kalender.open_door(core, user, nr)


@router.get("/geschenke")
def gifts(user: dict = Depends(current_user), core: Core = Depends(get_core)):
    return {"people": geschenke.people(core, user), "ideas": geschenke.ideas(core, user)}


@router.post("/geschenke/vorschlagen")
async def suggest(body: SuggestBody, user: dict = Depends(current_user), core: Core = Depends(get_core)):
    with _errors():
        return await geschenke.suggest(core, user, body.person, budget=body.budget, occasion=body.occasion, hint=body.hint)


@router.post("/geschenke")
def add_idea(body: IdeaBody, user: dict = Depends(current_user), core: Core = Depends(get_core)):
    with _errors():
        return geschenke.add(core, user, body.person, body.title, body.occasion)


@router.patch("/geschenke/{idea_id}")
def change_idea(idea_id: str, body: IdeaPatch, user: dict = Depends(current_user), core: Core = Depends(get_core)):
    with _errors():
        geschenke.set_status(core, user, idea_id, body.status)
    return {"ok": True}


@router.delete("/geschenke/{idea_id}")
def delete_idea(idea_id: str, user: dict = Depends(current_user), core: Core = Depends(get_core)):
    with _errors():
        geschenke.delete(core, user, idea_id)
    return {"ok": True}


@router.get("/gruesse")
def greetings(user: dict = Depends(current_user), core: Core = Depends(get_core)):
    return {"greetings": gruesse.listing(core, user), "recipients": gruesse.recipients(core, user), "bot": gruesse.bot_state(core),
            "people": [p["name"] for p in geschenke.people(core, user)], "max": gruesse.MAX_TEXT}


@router.post("/gruesse/entwurf")
async def draft(body: DraftBody, user: dict = Depends(current_user), core: Core = Depends(get_core)):
    with _errors():
        return await gruesse.draft(core, user, body.name, occasion=body.occasion, tone=body.tone, hint=body.hint)


@router.post("/gruesse")
async def send(body: GreetingBody, user: dict = Depends(current_user), core: Core = Depends(get_core)):
    with _errors():
        return await gruesse.send(core, user, body.recipient, body.text, name=body.name, at=body.at)


@router.delete("/gruesse/{greeting_id}")
def remove(greeting_id: str, user: dict = Depends(current_user), core: Core = Depends(get_core)):
    with _errors():
        gruesse.remove(core, user, greeting_id)
    return {"ok": True}
