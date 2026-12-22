"""KI-Radar: Neuigkeiten lesen, Quellen verwalten, Mitteilungen einstellen."""
from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel

from ..core import Core
from ..deps import client_ip, current_user, get_core
from ..radar.net import RadarError

router = APIRouter(prefix="/api/radar", tags=["radar"])


def radar_user(user: dict = Depends(current_user), core: Core = Depends(get_core)) -> dict:
    if not core.radar.allowed(user):
        raise HTTPException(403, "Das KI-Radar ist für Ihre Rolle nicht freigegeben.")
    return user


def radar_manager(user: dict = Depends(radar_user), core: Core = Depends(get_core)) -> dict:
    if not core.radar.can_manage(user):
        raise HTTPException(403, "Quellen verwalten Administratoren und Teamleitungen.")
    return user


def _fail(exc: RadarError) -> HTTPException:
    return HTTPException(404 if "nicht gefunden" in str(exc) else 422, str(exc))


@router.get("/meta")
def meta(user: dict = Depends(current_user), core: Core = Depends(get_core)):
    if not core.radar.allowed(user):
        return {"allowed": False}
    return core.radar.meta(user)


@router.get("/items")
def items(kind: str = "", q: str = "", wichtig: bool = False, gemerkt: bool = False, quelle: int | None = None,
          before: float | None = None, limit: int = 60, user: dict = Depends(radar_user),
          core: Core = Depends(get_core)):
    rows = core.radar.items(user, kind=kind, query=q, important=wichtig, marked=gemerkt, source_id=quelle,
                            before=before, limit=limit)
    return {"items": rows, "models": core.radar.models(user) if not (kind or q or gemerkt or quelle or before) else []}


@router.post("/seen")
def seen(user: dict = Depends(radar_user), core: Core = Depends(get_core)):
    core.radar.set_prefs(user, seen=True)
    return {"ok": True}


class PrefsBody(BaseModel):
    notify: str | None = None
    delivery: str | None = None  # aus · sofort · abend · beides
    digest_time: str | None = None  # HH:MM, empty = default
    compare: str | None = None  # comparison model, empty = default


@router.put("/prefs")
def prefs(body: PrefsBody, user: dict = Depends(radar_user), core: Core = Depends(get_core)):
    try:
        return core.radar.set_prefs(user, notify=body.notify, delivery=body.delivery, digest_time=body.digest_time,
                                    compare=body.compare)
    except RadarError as exc:
        raise _fail(exc) from exc


# --- Abendbericht (PDF) ----------------------------------------------------------------------------------------
@router.get("/berichte")
def digests(user: dict = Depends(radar_user), core: Core = Depends(get_core)):
    prefs = core.radar.prefs(user)
    return {"reports": core.radar.evening.list(user), "next": core.radar.evening.next_run(prefs),
            "next_label": core.radar.evening.next_label(prefs),
            "delivery": prefs["delivery"], "digest_time": prefs["digest_time"], "compare": prefs["compare"]}


@router.post("/berichte")
async def make_digest(user: dict = Depends(radar_user), core: Core = Depends(get_core)):
    """Report now (preview of the last 24 hours) – the evening report itself comes by schedule."""
    try:
        result = await core.radar.evening.create(user, origin="manuell")
    except RadarError as exc:
        raise HTTPException(409, str(exc)) from exc
    return {k: v for k, v in result.items() if k != "pdf"}


@router.delete("/berichte/{digest_id}")
def delete_digest(digest_id: int, user: dict = Depends(radar_user), core: Core = Depends(get_core)):
    try:
        core.radar.evening.delete(user, digest_id)
    except RadarError as exc:
        raise _fail(exc) from exc
    return {"ok": True}


class MarkBody(BaseModel):
    marked: bool = True


@router.post("/items/{item_id}/mark")
def mark(item_id: int, body: MarkBody, user: dict = Depends(radar_user), core: Core = Depends(get_core)):
    try:
        core.radar.mark(user, item_id, body.marked)
    except RadarError as exc:
        raise _fail(exc) from exc
    return {"marked": body.marked}


@router.get("/sources")
def sources(user: dict = Depends(radar_user), core: Core = Depends(get_core)):
    return {"sources": core.radar.sources(), "can_manage": core.radar.can_manage(user)}


class SourceBody(BaseModel):
    input: str
    name: str = ""


@router.post("/sources")
async def add_source(body: SourceBody, request: Request, user: dict = Depends(radar_manager),
                     core: Core = Depends(get_core)):
    try:
        source = await core.radar.add_source(user, body.input[:500], body.name)
    except RadarError as exc:
        raise _fail(exc) from exc
    core.audit("radar_source_added", f"{source['kind_label']}: {source['name']}", user, client_ip(request))
    return source


class SourcePatch(BaseModel):
    enabled: bool | None = None
    priority: str | None = None
    interval: int | None = None
    name: str | None = None


@router.patch("/sources/{source_id}")
def patch_source(source_id: int, body: SourcePatch, user: dict = Depends(radar_manager),
                 core: Core = Depends(get_core)):
    try:
        return core.radar.update_source(source_id, body.model_dump(exclude_none=True))
    except RadarError as exc:
        raise _fail(exc) from exc


@router.delete("/sources/{source_id}")
def delete_source(source_id: int, request: Request, user: dict = Depends(radar_manager),
                  core: Core = Depends(get_core)):
    try:
        name = core.radar.source(source_id)["name"]
        core.radar.delete_source(source_id)
    except RadarError as exc:
        raise _fail(exc) from exc
    core.audit("radar_source_deleted", name, user, client_ip(request))
    return {"ok": True}


class PollBody(BaseModel):
    source_id: int | None = None


@router.post("/poll")
async def poll(body: PollBody, user: dict = Depends(radar_manager), core: Core = Depends(get_core)):
    try:
        return {"started": core.radar.start_poll(body.source_id)}
    except RadarError as exc:
        raise HTTPException(409, str(exc)) from exc
