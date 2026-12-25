"""Recordings from Plaud: connect, list, read, listen, tasks (aegis/plaud)."""
from __future__ import annotations

import html
import re
from urllib.parse import quote

import httpx
from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import HTMLResponse, Response, StreamingResponse
from pydantic import BaseModel, Field
from starlette.background import BackgroundTask

from .. import netguard, servertext
from ..core import Core
from ..deps import current_user, get_core, optional_user
from ..netz import aufnahmen as netz
from ..plaud import PlaudError, SignInNeeded, abruf, arten, auswerten, client, store, themen
from ..rag.store import KnowledgeError

router = APIRouter(prefix="/api/aufnahmen", tags=["aufnahmen"])


def plaud_user(user: dict = Depends(current_user), core: Core = Depends(get_core)) -> dict:
    if not store.allowed(core, user):
        raise HTTPException(403, "Die Aufnahmen sind ausgeschaltet (Einstellungen → Aufnahmen).")
    return user


def _fail(exc: PlaudError) -> HTTPException:
    return HTTPException(exc.status, str(exc))


def _detail(core: Core, user: dict, rec_id: str) -> dict:
    return store.detail(core, user, rec_id) | {"netz": netz.entries(core, user, [rec_id])}


def _topic(core: Core, user: dict, topic_id: str) -> dict:
    found = themen.detail(core, user, topic_id)
    return found | {"netz": netz.entries(core, user, [r["id"] for r in found["recordings"]])}


class ConnectBody(BaseModel):
    origin: str = Field(..., max_length=300)


class AddressBody(BaseModel):
    address: str = Field(..., max_length=4000)


class TaskBody(BaseModel):
    status: str


class KindBody(BaseModel):
    art: str = Field(..., max_length=20)


class TopicBody(BaseModel):
    """``thema``: id, "" = none. ``neu``: name of a new topic."""
    thema: str = Field("", max_length=40)
    neu: str = Field("", max_length=200)


class NameBody(BaseModel):
    name: str = Field(..., max_length=200)


class StepBody(BaseModel):
    schritt: str = Field("", max_length=40)


class KnowledgeBody(BaseModel):
    kb_id: str


@router.get("")
def listing(q: str = "", offset: int = 0, art: str = "", limit: int = 40, user: dict = Depends(plaud_user), core: Core = Depends(get_core)):
    return store.listing(core, user, q[:200], limit, offset, art[:20])


@router.get("/stand")
def overview(user: dict = Depends(plaud_user), core: Core = Depends(get_core)):
    return abruf.overview(core, user)


@router.get("/aufgaben")
def tasks(user: dict = Depends(plaud_user), core: Core = Depends(get_core)):
    return {"items": store.tasks(core, user)}


# --- Connection ------------------------------------------------------------------------------------------------------------
@router.post("/plaud/verbinden")
async def connect(body: ConnectBody, request: Request, user: dict = Depends(plaud_user), core: Core = Depends(get_core)):
    from ..app import same_origin

    if not same_origin(request, body.origin):
        raise HTTPException(422, "Diese Adresse gehört nicht zu Ægis.")
    try:
        return await client.begin(core, user, body.origin)
    except PlaudError as exc:
        raise _fail(exc) from exc


@router.get("/plaud/zurueck", include_in_schema=False)
async def back_from_plaud(state: str = "", code: str = "", error: str = "", user: dict | None = Depends(optional_user),
                          core: Core = Depends(get_core)):
    """Plaud sends the browser here after the sign-in. That can be another browser than the one with the Ægis session (desktop app),
    so the random ``state`` identifies the user. It works once, for 15 minutes."""
    try:
        if user and client.waiting(state) not in (None, user["id"]):
            raise PlaudError("Diese Anmeldung gehört zu einem anderen Konto in Ægis.", 403)
        await abruf.connected(core, await client.finish(core, state, code, error))
    except PlaudError as exc:
        return _page("Das hat nicht geklappt", str(exc), user, exc.status)
    return _page("Plaud ist verbunden", "Ægis holt jetzt deine Aufnahmen. Du kannst diese Seite schließen.", user)


def _page(title: str, text: str, user: dict | None, status: int = 200) -> HTMLResponse:
    title, text, back = (html.escape(servertext.translate(t)) for t in (title, text, "Zu den Aufnahmen"))
    link = f'<a href="/#/aufnahmen">{back}</a>' if user else ""  # without a session this is not the browser Ægis runs in
    return HTMLResponse(f"""<!doctype html><html lang="{servertext.LANG.get() or 'de'}"><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1"><title>{title}</title>
<style>:root{{color-scheme:light dark}}body{{font:17px/1.5 -apple-system,system-ui,sans-serif;min-height:100vh;margin:0;display:grid;
place-content:center;text-align:center;padding:24px;box-sizing:border-box}}h1{{font-size:24px;margin:0 0 8px}}p{{margin:0 0 20px;max-width:32em}}
a{{color:#3b6fe0}}</style><h1>{title}</h1><p>{text}</p>{link}</html>""", status_code=status,
                        headers={"Referrer-Policy": "no-referrer"})


@router.post("/plaud/adresse")
async def pasted(body: AddressBody, user: dict = Depends(plaud_user), core: Core = Depends(get_core)):
    """The way without a redirect: the user copies the address the browser ended on."""
    values = client.from_address(body.address)
    if client.waiting(values["state"]) != user["id"]:
        raise HTTPException(422, "Das ist nicht die Adresse der Plaud-Anmeldung. Sie beginnt mit http und enthält „code=“.")
    try:
        await abruf.connected(core, await client.finish(core, **values))
    except PlaudError as exc:
        raise _fail(exc) from exc
    return abruf.overview(core, user)


@router.delete("/plaud")
async def disconnect(aufnahmen: bool = False, user: dict = Depends(plaud_user), core: Core = Depends(get_core)):
    await abruf.disconnect(core, user, aufnahmen)
    return abruf.overview(core, user)


@router.post("/abrufen")
async def fetch_now(user: dict = Depends(plaud_user), core: Core = Depends(get_core)):
    try:
        abruf.check(core, user)
    except PlaudError as exc:
        raise _fail(exc) from exc
    abruf.in_background(abruf.run(core, user))
    return {"ok": True}


# --- Tasks -----------------------------------------------------------------------------------------------------------------
@router.patch("/aufgaben/{task_id}")
def set_task(task_id: str, body: TaskBody, user: dict = Depends(plaud_user), core: Core = Depends(get_core)):
    try:
        store.set_task(core, user, task_id, body.status)
    except PlaudError as exc:
        raise _fail(exc) from exc
    return {"ok": True}


@router.post("/aufgaben/{task_id}/board")
def to_board(task_id: str, user: dict = Depends(plaud_user), core: Core = Depends(get_core)):
    try:
        return {"todo_id": store.to_board(core, user, task_id)}
    except PlaudError as exc:
        raise _fail(exc) from exc


# --- Topics ----------------------------------------------------------------------------------------------------------------
@router.get("/themen")
def topics(user: dict = Depends(plaud_user), core: Core = Depends(get_core)):
    return themen.listing(core, user)


@router.post("/themen")
def new_topic(body: NameBody, user: dict = Depends(plaud_user), core: Core = Depends(get_core)):
    try:
        return themen.detail(core, user, themen.create(core, user, body.name))
    except PlaudError as exc:
        raise _fail(exc) from exc


@router.get("/themen/{topic_id}")
def topic(topic_id: str, user: dict = Depends(plaud_user), core: Core = Depends(get_core)):
    try:
        return _topic(core, user, topic_id)
    except PlaudError as exc:
        raise _fail(exc) from exc


@router.patch("/themen/{topic_id}")
def rename_topic(topic_id: str, body: NameBody, user: dict = Depends(plaud_user), core: Core = Depends(get_core)):
    try:
        themen.rename(core, user, topic_id, body.name)
    except PlaudError as exc:
        raise _fail(exc) from exc
    return {"ok": True}


@router.delete("/themen/{topic_id}")
def dissolve_topic(topic_id: str, user: dict = Depends(plaud_user), core: Core = Depends(get_core)):
    try:
        themen.dissolve(core, user, topic_id)
    except PlaudError as exc:
        raise _fail(exc) from exc
    return {"ok": True}


@router.post("/themen/{topic_id}/ordnen")
async def order_topic(topic_id: str, user: dict = Depends(plaud_user), core: Core = Depends(get_core)):
    try:
        await themen.order(core, user, topic_id)
        return _topic(core, user, topic_id)
    except PlaudError as exc:
        raise _fail(exc) from exc


@router.patch("/themen/{topic_id}/schritte/{step_id}")
def change_step(topic_id: str, step_id: str, body: TaskBody, user: dict = Depends(plaud_user), core: Core = Depends(get_core)):
    try:
        themen.set_step(core, user, topic_id, step_id, body.status)
    except PlaudError as exc:
        raise _fail(exc) from exc
    return {"ok": True}


@router.post("/themen/{topic_id}/board")
def steps_to_board(topic_id: str, body: StepBody, user: dict = Depends(plaud_user), core: Core = Depends(get_core)):
    try:
        return {"anzahl": themen.step_to_board(core, user, topic_id, body.schritt)}
    except PlaudError as exc:
        raise _fail(exc) from exc


@router.get("/themen/{topic_id}/pdf")
def topic_pdf(topic_id: str, user: dict = Depends(plaud_user), core: Core = Depends(get_core)):
    from ..agent.documents import markdown_to_pdf

    try:
        found = themen.detail(core, user, topic_id)
    except PlaudError as exc:
        raise _fail(exc) from exc
    name = store.file_name({"started_at": None, "title": found["name"]}, "pdf")
    return Response(markdown_to_pdf(themen.markdown(found), found["name"]), media_type="application/pdf",
                    headers={"Content-Disposition": f"attachment; filename*=UTF-8''{quote(name)}"})


# --- One recording ---------------------------------------------------------------------------------------------------------
@router.get("/{rec_id}")
def detail(rec_id: str, user: dict = Depends(plaud_user), core: Core = Depends(get_core)):
    try:
        return _detail(core, user, rec_id)
    except PlaudError as exc:
        raise _fail(exc) from exc


@router.delete("/{rec_id}")
def delete(rec_id: str, user: dict = Depends(plaud_user), core: Core = Depends(get_core)):
    try:
        store.delete(core, user, rec_id)
    except PlaudError as exc:
        raise _fail(exc) from exc
    return {"ok": True}


@router.post("/{rec_id}/auswerten")
async def analyse(rec_id: str, user: dict = Depends(plaud_user), core: Core = Depends(get_core)):
    try:
        await auswerten.run(core, user, rec_id)
        return _detail(core, user, rec_id)
    except PlaudError as exc:
        raise _fail(exc) from exc


@router.post("/{rec_id}/art")
async def set_kind(rec_id: str, body: KindBody, user: dict = Depends(plaud_user), core: Core = Depends(get_core)):
    """The user corrects the kind; then Ægis reads the recording again that way. Without a model at least the kind is right."""
    try:
        rec, problem = store.set_kind(core, user, rec_id, body.art), ""
        if rec["segments"] != "[]" and core.get_bool("plaud_ai_enabled") and auswerten.target(core):
            try:
                await auswerten.run(core, user, rec_id)
            except PlaudError as exc:
                problem = str(exc)
        return _detail(core, user, rec_id) | {"problem": problem}
    except PlaudError as exc:
        raise _fail(exc) from exc


@router.post("/{rec_id}/thema")
def set_topic(rec_id: str, body: TopicBody, user: dict = Depends(plaud_user), core: Core = Depends(get_core)):
    try:
        themen.put(core, user, rec_id, themen.create(core, user, body.neu) if body.neu.strip() else body.thema)
        return _detail(core, user, rec_id)
    except PlaudError as exc:
        raise _fail(exc) from exc


@router.post("/{rec_id}/board")
def recording_to_board(rec_id: str, user: dict = Depends(plaud_user), core: Core = Depends(get_core)):
    """All open tasks of one recording at once."""
    try:
        return {"anzahl": store.all_to_board(core, user, rec_id)}
    except PlaudError as exc:
        raise _fail(exc) from exc


@router.post("/{rec_id}/verschriften")
async def transcribe(rec_id: str, user: dict = Depends(plaud_user), core: Core = Depends(get_core)):
    try:
        await abruf.transcribe(core, user, rec_id)
        return _detail(core, user, rec_id)
    except PlaudError as exc:
        raise _fail(exc) from exc


@router.post("/{rec_id}/wissen")
def to_knowledge(rec_id: str, body: KnowledgeBody, user: dict = Depends(plaud_user), core: Core = Depends(get_core)):
    try:
        return store.to_knowledge(core, user, rec_id, body.kb_id)
    except PlaudError as exc:
        raise _fail(exc) from exc
    except KnowledgeError as exc:
        raise HTTPException(422, str(exc)) from exc


@router.get("/{rec_id}/text")
def as_file(rec_id: str, user: dict = Depends(plaud_user), core: Core = Depends(get_core)):
    try:
        rec = store.row(core, user, rec_id)
    except PlaudError as exc:
        raise _fail(exc) from exc
    name = store.file_name(rec)
    return Response(store.markdown(rec, store.report_markdown(core, user, rec)), media_type="text/markdown; charset=utf-8",
                    headers={"Content-Disposition": f"attachment; filename*=UTF-8''{quote(name)}"})


@router.get("/{rec_id}/pdf")
def as_pdf(rec_id: str, user: dict = Depends(plaud_user), core: Core = Depends(get_core)):
    """Minutes, call note or note to hand on: without the transcript."""
    from ..agent.documents import markdown_to_pdf

    try:
        rec = store.row(core, user, rec_id)
    except PlaudError as exc:
        raise _fail(exc) from exc
    report = store.report_markdown(core, user, rec)
    if not report and not rec["summary"]:
        raise HTTPException(422, "Zu dieser Aufnahme gibt es noch kein Ergebnis.")
    return Response(markdown_to_pdf(store.markdown(rec, report, transcript=False), rec["title"]), media_type="application/pdf",
                    headers={"Content-Disposition": f"attachment; filename*=UTF-8''{quote(store.file_name(rec, 'pdf'))}"})


@router.get("/{rec_id}/ton")
async def sound(rec_id: str, request: Request, user: dict = Depends(plaud_user), core: Core = Depends(get_core)):
    """Passes the sound through from Plaud, piece by piece. Ægis does not keep it."""
    try:
        link = await abruf.audio_link(core, user, rec_id)
    except (PlaudError, SignInNeeded) as exc:
        raise _fail(exc) from exc
    wanted = request.headers.get("range") or ""
    headers = {"Range": wanted} if re.fullmatch(r"bytes=\d*-\d*", wanted) else {}
    http = httpx.AsyncClient(timeout=60, transport=netguard.transport(core.http_transport))

    async def close() -> None:
        await http.aclose()

    try:
        answer = await http.send(http.build_request("GET", link, headers=headers | {"Accept-Encoding": "identity"}), stream=True)
    except httpx.HTTPError as exc:
        await close()
        raise HTTPException(502, "Der Ton ließ sich nicht von Plaud laden.") from exc
    if answer.status_code not in (200, 206):
        await answer.aclose()
        await close()
        raise HTTPException(502, "Der Ton ließ sich nicht von Plaud laden.")
    kind = answer.headers.get("content-type", "").split(";")[0].strip().lower()
    passed = {k: answer.headers[k] for k in ("content-length", "content-range") if k in answer.headers and "content-encoding" not in answer.headers}

    async def finish() -> None:
        await answer.aclose()
        await close()

    return StreamingResponse(answer.aiter_bytes(), status_code=answer.status_code, media_type=kind if kind.startswith("audio/") else "audio/mpeg",
                             headers=passed | {"Accept-Ranges": "bytes", "Cache-Control": "private, no-store"}, background=BackgroundTask(finish))
