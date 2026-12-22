"""Search quality of a knowledge base: test questions, measurement, training (docs/search-training.md). Administrators only."""
from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from ..core import Core
from ..deps import get_core, require_admin
from ..rag import suchtraining
from ..rag.store import KnowledgeError

router = APIRouter(prefix="/api/kb/{kb_id}/quality", tags=["wissen"])


class Question(BaseModel):
    question: str = Field(max_length=300)
    chunk_id: int


class Generate(BaseModel):
    count: int = 100
    writer: str = ""


class Active(BaseModel):
    active: bool


def _checked(core: Core, admin: dict, kb_id: str):
    try:
        core.kb.require(kb_id, admin)
    except KnowledgeError as exc:
        raise HTTPException(404, str(exc)) from exc
    return suchtraining.search_training(core)


@router.get("")
async def overview(kb_id: str, admin: dict = Depends(require_admin), core: Core = Depends(get_core)):
    return await _checked(core, admin, kb_id).overview(admin, kb_id)


@router.get("/job")
def job(kb_id: str, admin: dict = Depends(require_admin), core: Core = Depends(get_core)):
    return {"job": _checked(core, admin, kb_id).jobs.get(kb_id)}


@router.post("/questions")
async def add_question(kb_id: str, body: Question, admin: dict = Depends(require_admin), core: Core = Depends(get_core)):
    service = _checked(core, admin, kb_id)
    try:
        suchtraining.add(core, admin, kb_id, body.question, body.chunk_id)
    except KnowledgeError as exc:
        raise HTTPException(422, str(exc)) from exc
    return await service.overview(admin, kb_id)


@router.delete("/questions")
async def delete_written(kb_id: str, admin: dict = Depends(require_admin), core: Core = Depends(get_core)):
    """All questions the model wrote; those entered by hand stay."""
    service = _checked(core, admin, kb_id)
    suchtraining.remove(core, kb_id)
    return await service.overview(admin, kb_id)


@router.delete("/questions/{question_id}")
async def delete_question(kb_id: str, question_id: str, admin: dict = Depends(require_admin), core: Core = Depends(get_core)):
    service = _checked(core, admin, kb_id)
    if not suchtraining.remove(core, kb_id, [question_id]):
        raise HTTPException(404, "Frage nicht gefunden.")
    return await service.overview(admin, kb_id)


async def _start(action):
    try:
        return {"job": await action}
    except KnowledgeError as exc:
        raise HTTPException(422, str(exc)) from exc


@router.post("/generate")
async def generate(kb_id: str, body: Generate, admin: dict = Depends(require_admin), core: Core = Depends(get_core)):
    return await _start(_checked(core, admin, kb_id).generate(admin, kb_id, body.count, body.writer))


@router.post("/measure")
async def measure(kb_id: str, admin: dict = Depends(require_admin), core: Core = Depends(get_core)):
    return await _start(_checked(core, admin, kb_id).measure(admin, kb_id))


@router.post("/train")
async def train(kb_id: str, admin: dict = Depends(require_admin), core: Core = Depends(get_core)):
    return await _start(_checked(core, admin, kb_id).train(admin, kb_id))


@router.post("/stop")
async def stop(kb_id: str, admin: dict = Depends(require_admin), core: Core = Depends(get_core)):
    _checked(core, admin, kb_id).cancel(kb_id)
    return {"ok": True}


@router.put("/tuning")
async def set_active(kb_id: str, body: Active, admin: dict = Depends(require_admin), core: Core = Depends(get_core)):
    try:
        return _checked(core, admin, kb_id).activate(admin, kb_id, body.active)
    except KnowledgeError as exc:
        raise HTTPException(422, str(exc)) from exc
