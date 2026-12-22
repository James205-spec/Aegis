"""Comparing and testing local models: blind A/B arena (roadmap T2) and fixed model tests (T4); examples from a teacher
model (T6), dataset versions (T11) and the local judge (T12)."""
from __future__ import annotations

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field

from ..core import Core
from ..deps import get_core
from ..finetune import FinetuneError
from ..finetune.arena import ArenaError
from ..finetune.dataset import DatasetError
from ..finetune.judge import JudgeError
from ..finetune.modeltests import TestError
from ..finetune.versions import VersionError
from .finetune import _fail, ft_user

router = APIRouter(prefix="/api/finetune", tags=["finetune"])
ERRORS = (ArenaError, TestError, JudgeError, VersionError, FinetuneError, DatasetError)


class DuelIn(BaseModel):
    models: list[str] = Field(default_factory=list, max_length=20)
    question: str = Field("", max_length=8000)
    dataset_id: str = ""
    source: str = ""


class PickIn(BaseModel):
    pick: str
    better: str = Field("", max_length=16000)


@router.get("/arena")
async def arena(user: dict = Depends(ft_user), core: Core = Depends(get_core)):
    return await core.finetune.arena.overview(user)


@router.post("/arena")
async def arena_start(body: DuelIn, user: dict = Depends(ft_user), core: Core = Depends(get_core)):
    try:
        return await core.finetune.arena.start(user, body.models, body.question, body.dataset_id, body.source)
    except ERRORS as exc:
        raise _fail(exc) from exc


@router.get("/arena/{duel_id}")
async def arena_round(duel_id: str, user: dict = Depends(ft_user), core: Core = Depends(get_core)):
    try:
        return core.finetune.arena.get(user, duel_id)
    except ERRORS as exc:
        raise _fail(exc) from exc


@router.post("/arena/{duel_id}/pick")
async def arena_pick(duel_id: str, body: PickIn, user: dict = Depends(ft_user), core: Core = Depends(get_core)):
    try:
        return core.finetune.arena.decide(user, duel_id, body.pick, body.better)
    except ERRORS as exc:
        raise _fail(exc) from exc


@router.post("/arena/{duel_id}/undo")
async def arena_undo(duel_id: str, user: dict = Depends(ft_user), core: Core = Depends(get_core)):
    try:
        return core.finetune.arena.undo(user, duel_id)
    except ERRORS as exc:
        raise _fail(exc) from exc


@router.delete("/arena/{duel_id}")
async def arena_discard(duel_id: str, user: dict = Depends(ft_user), core: Core = Depends(get_core)):
    try:
        core.finetune.arena.discard(user, duel_id)
    except ERRORS as exc:
        raise _fail(exc) from exc
    return {"ok": True}


# --- Model tests ------------------------------------------------------------------------------------------------------
class TestIn(BaseModel):
    kind: str = "werkzeuge"
    models: list[str] = Field(default_factory=list, max_length=20)


@router.get("/tests")
async def tests(user: dict = Depends(ft_user), core: Core = Depends(get_core)):
    return await core.finetune.modeltests.overview(user)


@router.post("/tests")
async def tests_start(body: TestIn, user: dict = Depends(ft_user), core: Core = Depends(get_core)):
    try:
        return {"tests": await core.finetune.modeltests.start(user, body.kind, body.models)}
    except ERRORS as exc:
        raise _fail(exc) from exc


@router.get("/tests/{test_id}")
async def test_detail(test_id: str, user: dict = Depends(ft_user), core: Core = Depends(get_core)):
    try:
        return core.finetune.modeltests.get(test_id)
    except ERRORS as exc:
        raise _fail(exc) from exc


@router.post("/tests/{test_id}/stop")
async def test_stop(test_id: str, user: dict = Depends(ft_user), core: Core = Depends(get_core)):
    try:
        return core.finetune.modeltests.stop(user, test_id)
    except ERRORS as exc:
        raise _fail(exc) from exc


# --- New examples from a teacher model (roadmap T6) -------------------------------------------------------------------------
class SynthesisIn(BaseModel):
    count: int = Field(50, ge=1, le=1000)
    methods: list[str] | None = None
    teacher: str = Field("", max_length=200)
    review: bool = False


@router.post("/datasets/{dataset_id}/synthesize")
async def synthesize(dataset_id: str, body: SynthesisIn, user: dict = Depends(ft_user), core: Core = Depends(get_core)):
    try:
        return await core.finetune.synthetic.start(user, dataset_id, body.count, body.methods, body.teacher, body.review)
    except ERRORS as exc:
        raise _fail(exc) from exc


@router.post("/datasets/{dataset_id}/synthesize/stop")
async def synthesize_stop(dataset_id: str, user: dict = Depends(ft_user), core: Core = Depends(get_core)):
    try:
        return core.finetune.synthetic.stop(user, dataset_id)
    except ERRORS as exc:
        raise _fail(exc) from exc


# --- Versions of a dataset (roadmap T11) ------------------------------------------------------------------------------------
class VersionNameIn(BaseModel):
    name: str = Field("", max_length=200)
    version: str = Field("", max_length=40)


@router.get("/datasets/{dataset_id}/versions")
def versions(dataset_id: str, user: dict = Depends(ft_user), core: Core = Depends(get_core)):
    try:
        return core.finetune.versions.list(dataset_id)
    except ERRORS as exc:
        raise _fail(exc) from exc


@router.post("/datasets/{dataset_id}/versions")
def version_name(dataset_id: str, body: VersionNameIn, user: dict = Depends(ft_user), core: Core = Depends(get_core)):
    try:
        return core.finetune.versions.remember(user, dataset_id, body.name, body.version)
    except ERRORS as exc:
        raise _fail(exc) from exc


@router.delete("/datasets/{dataset_id}/versions")
def versions_forget(dataset_id: str, user: dict = Depends(ft_user), core: Core = Depends(get_core)):
    try:
        return {"deleted": core.finetune.versions.forget(user, dataset_id)}
    except ERRORS as exc:
        raise _fail(exc) from exc


@router.get("/datasets/{dataset_id}/versions/{version}")
def version_compare(dataset_id: str, version: str, base: str = "", user: dict = Depends(ft_user), core: Core = Depends(get_core)):
    try:
        return core.finetune.versions.compare(dataset_id, version, base)
    except ERRORS as exc:
        raise _fail(exc) from exc


@router.post("/datasets/{dataset_id}/versions/{version}/restore")
def version_restore(dataset_id: str, version: str, user: dict = Depends(ft_user), core: Core = Depends(get_core)):
    try:
        return core.finetune.versions.restore(user, dataset_id, version)
    except ERRORS as exc:
        raise _fail(exc) from exc


@router.delete("/datasets/{dataset_id}/versions/{version}")
def version_delete(dataset_id: str, version: str, user: dict = Depends(ft_user), core: Core = Depends(get_core)):
    try:
        core.finetune.versions.delete(user, dataset_id, version)
    except ERRORS as exc:
        raise _fail(exc) from exc
    return {"ok": True}


# --- A local model as judge of a training -----------------------------------------------------------------------------
class JudgeIn(BaseModel):
    model: str = Field("", max_length=200)


@router.get("/jobs/{job_id}/judge")
async def judge(job_id: str, user: dict = Depends(ft_user), core: Core = Depends(get_core)):
    try:
        return await core.finetune.judge.overview(user, job_id)
    except ERRORS as exc:
        raise _fail(exc) from exc


@router.get("/jobs/{job_id}/judge/run")
def judge_run(job_id: str, user: dict = Depends(ft_user), core: Core = Depends(get_core)):
    return {"run": core.finetune.judge.latest(job_id)}


@router.post("/jobs/{job_id}/judge")
async def judge_start(job_id: str, body: JudgeIn, user: dict = Depends(ft_user), core: Core = Depends(get_core)):
    try:
        return {"run": await core.finetune.judge.start(user, job_id, body.model)}
    except ERRORS as exc:
        raise _fail(exc) from exc


@router.post("/jobs/{job_id}/judge/stop")
async def judge_stop(job_id: str, user: dict = Depends(ft_user), core: Core = Depends(get_core)):
    try:
        return {"run": core.finetune.judge.stop(user, job_id)}
    except ERRORS as exc:
        raise _fail(exc) from exc
