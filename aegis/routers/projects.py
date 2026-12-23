"""Projekte des Coding-Agents, „Localhost“-Testserver, Fragen der KI-Mitarbeiter und Profilbilder als PNG
(aegis/team/projects.py, live.py, questions.py)."""
from __future__ import annotations

import base64
import binascii
import hashlib
import json
import re

import httpx
from fastapi import APIRouter, Depends, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import Response
from pydantic import BaseModel

from ..core import Core
from ..db import now
from ..deps import current_user, get_core
from ..team import code, live, projects, questions
from ..team.service import TeamError

router = APIRouter(prefix="/api/team", tags=["team"])
MAX_UPLOAD = 60_000_000


def _fail(exc: TeamError | code.CodeError) -> HTTPException:
    return HTTPException(getattr(exc, "status", 400), str(exc))


class ProjectBody(BaseModel):
    name: str | None = None
    description: str | None = None
    folder: str | None = None
    pinned: bool | None = None
    auto: bool | None = None
    goal: str | None = None
    command: str | None = None
    agent_id: str | None = None
    auto_minutes: int | None = None


class TaskBody(BaseModel):
    instruction: str
    minutes: int | None = None


class FromWorkspace(BaseModel):
    workspace: str
    name: str
    description: str = ""


class AnswerBody(BaseModel):
    text: str


class AvatarBody(BaseModel):
    png: str
    hash: str


@router.get("/projekte")
def list_projects(angeheftet: bool = False, user: dict = Depends(current_user), core: Core = Depends(get_core)):
    return [projects.out(core, r) for r in projects.list_rows(core, user, pinned=angeheftet)]


@router.post("/projekte")
def create_project(body: ProjectBody, user: dict = Depends(current_user), core: Core = Depends(get_core)):
    try:
        return projects.create(core, user, body.name or "", body.description or "", body.agent_id or "",
                               body.folder or "", bool(body.pinned))
    except TeamError as exc:
        raise _fail(exc) from exc


@router.post("/projekte/aus-arbeitsplatz")
def project_from_workspace(body: FromWorkspace, user: dict = Depends(current_user), core: Core = Depends(get_core)):
    """„Als Projekt speichern“: Dateien aus einem Chat oder Auftrag in ein neues Projekt übernehmen."""
    from .team import _workspace

    workspace = _workspace(core, user, body.workspace)
    try:
        created = projects.create(core, user, body.name, body.description)
    except TeamError as exc:
        raise _fail(exc) from exc
    code.copy(core, workspace, code.workspace_for_project(created["id"]))
    return projects.out(core, projects.row(core, created["id"]), full=True)


@router.get("/projekte/{project_id}")
def get_project(project_id: str, user: dict = Depends(current_user), core: Core = Depends(get_core)):
    try:
        return projects.out(core, projects.row(core, project_id, user), full=True)
    except TeamError as exc:
        raise _fail(exc) from exc


@router.patch("/projekte/{project_id}")
def update_project(project_id: str, body: ProjectBody, user: dict = Depends(current_user),
                   core: Core = Depends(get_core)):
    try:
        return projects.update(core, user, project_id, **body.model_dump())
    except TeamError as exc:
        raise _fail(exc) from exc


@router.delete("/projekte/{project_id}")
def delete_project(project_id: str, user: dict = Depends(current_user), core: Core = Depends(get_core)):
    try:
        projects.delete(core, user, project_id)
    except TeamError as exc:
        raise _fail(exc) from exc
    return {"ok": True}


@router.post("/projekte/{project_id}/aufgabe")
def project_task(project_id: str, body: TaskBody, user: dict = Depends(current_user), core: Core = Depends(get_core)):
    try:
        return projects.give_task(core, user, project_id, body.instruction, body.minutes)
    except TeamError as exc:
        raise _fail(exc) from exc


@router.post("/projekte/{project_id}/chat")
def project_chat(project_id: str, user: dict = Depends(current_user), core: Core = Depends(get_core)):
    try:
        return {"conversation_id": projects.chat(core, user, project_id)}
    except TeamError as exc:
        raise _fail(exc) from exc


@router.post("/projekte/{project_id}/hochladen")
async def project_upload(project_id: str, files: list[UploadFile] = File(...), paths: list[str] = Form(default=[]),
                         user: dict = Depends(current_user), core: Core = Depends(get_core)):
    """Ordner (mit relativen Pfaden) oder ein ZIP ins Projekt hochladen – von jedem Gerät aus."""
    try:
        projects.row(core, project_id, user)
    except TeamError as exc:
        raise _fail(exc) from exc
    workspace = code.workspace_for_project(project_id)
    items, total = [], 0
    for index, upload in enumerate(files):
        data = await upload.read()
        total += len(data)
        if total > MAX_UPLOAD:
            raise HTTPException(413, "Zu groß – höchstens 60 MB je Hochladen.")
        name = paths[index] if index < len(paths) and paths[index] else (upload.filename or "datei")
        if len(files) == 1 and name.lower().endswith(".zip"):
            try:
                return code.import_zip(core, workspace, data)
            except code.CodeError as exc:
                raise _fail(exc) from exc
        parts = name.replace("\\", "/").split("/")
        if len(files) > 1 and len(parts) > 1 and all((p or "").replace("\\", "/").split("/")[0] == parts[0]
                                                     for p in paths if p):
            parts = parts[1:]  # gemeinsamer Ordnername beim Hochladen eines ganzen Ordners
        items.append(("/".join(parts), data))
    result = code.import_files(core, workspace, items)
    core.db.x("UPDATE team_projects SET updated_at = ? WHERE id = ?", (now(), project_id))
    return result


@router.post("/projekte/{project_id}/ordner/{richtung}")
def project_folder(project_id: str, richtung: str, user: dict = Depends(current_user), core: Core = Depends(get_core)):
    try:
        project = projects.row(core, project_id, user)
    except TeamError as exc:
        raise _fail(exc) from exc
    if not project["folder"]:
        raise HTTPException(400, "Mit diesem Projekt ist kein Ordner verbunden.")
    if richtung == "einlesen":
        return projects.sync_in(core, project) or {"uebernommen": 0}
    if richtung == "schreiben":
        return projects.sync_out(core, project) or {"geschrieben": 0}
    raise HTTPException(404, "Unbekannt.")


@router.post("/projekte/{project_id}/tests")
async def project_tests(project_id: str, user: dict = Depends(current_user), core: Core = Depends(get_core)):
    try:
        projects.row(core, project_id, user)
        result = await code.run_tests(core, code.workspace_for_project(project_id), user=user)
    except (TeamError, code.CodeError) as exc:
        raise _fail(exc) from exc
    projects.save_state(core, project_id, last_tests={k: result[k] for k in ("ok", "bestanden", "fehlgeschlagen")})
    return result


# --- Localhost --------------------------------------------------------------------------------------------------------
@router.get("/projekte/{project_id}/live")
def live_status(project_id: str, user: dict = Depends(current_user), core: Core = Depends(get_core)):
    try:
        project = projects.row(core, project_id, user)
    except TeamError as exc:
        raise _fail(exc) from exc
    return {**live.status(core, project_id, live.detect(core, project)), "url": live.url(core, project_id),
            "allowed": live.allowed(core)}


@router.post("/projekte/{project_id}/live/{aktion}")
async def live_action(project_id: str, aktion: str, user: dict = Depends(current_user), core: Core = Depends(get_core)):
    try:
        project = projects.row(core, project_id, user)
        if aktion == "start":
            info = await live.start(core, project)
        elif aktion == "stop":
            await live.stop(project_id)
            info = live.status(core, project_id, live.detect(core, project))
        else:
            raise HTTPException(404, "Unbekannt.")
    except (TeamError, code.CodeError) as exc:
        raise _fail(exc) from exc
    return {**info, "url": live.url(core, project_id), "allowed": live.allowed(core)}


@router.api_route("/live/{project_id}/{expires}/{signature}/{path:path}",
                  methods=["GET", "POST", "PUT", "PATCH", "DELETE", "HEAD", "OPTIONS"])
async def live_proxy(project_id: str, expires: int, signature: str, path: str, request: Request,
                     core: Core = Depends(get_core)):
    """Die App des Projekts – ohne Anmeldung, aber nur mit signierter, ablaufender Adresse und im fremden Ursprung."""
    if not live.check(core, project_id, expires, signature):
        raise HTTPException(403, "Die Adresse ist abgelaufen – bitte in Ægis neu öffnen.")
    base = f"/api/team/live/{project_id}/{expires}/{signature}/"
    if request.method == "OPTIONS":
        return Response(status_code=204, headers={
            "Access-Control-Allow-Origin": "*", "Access-Control-Allow-Methods": "GET, POST, PUT, PATCH, DELETE, HEAD",
            "Access-Control-Allow-Headers": request.headers.get("access-control-request-headers", "content-type"),
            "Access-Control-Max-Age": "600"})
    server = live.running(project_id)
    if server is None:
        if request.method not in ("GET", "HEAD"):
            raise HTTPException(409, "Der Testserver läuft nicht – in Ægis unter Projekte starten.")
        try:
            data, mime = live.static_file(core, project_id, path)
        except code.CodeError as exc:
            return Response(json.dumps({"detail": str(exc)}), status_code=404,
                            headers=live.headers_for("application/json"))
        if mime == "text/html":
            data = live.rewrite_html(data.decode("utf-8", errors="replace"), base).encode()
            mime = "text/html; charset=utf-8"
        return Response(data, headers=live.headers_for(mime))
    server.last_used = now()
    target = f"http://127.0.0.1:{server.port}/{path}"
    if request.url.query:
        target += "?" + request.url.query
    headers = {k: v for k, v in request.headers.items() if k.lower() not in live._HOP | {"cookie", "origin", "referer"}}
    try:
        async with httpx.AsyncClient(timeout=60, follow_redirects=False) as client:
            upstream = await client.request(request.method, target, headers=headers, content=await request.body())
    except httpx.HTTPError as exc:
        raise HTTPException(502, f"Der Testserver antwortet nicht ({exc.__class__.__name__}).") from exc
    content_type = upstream.headers.get("content-type", "application/octet-stream")
    body = upstream.content
    if content_type.startswith("text/html"):
        body = live.rewrite_html(body.decode(upstream.encoding or "utf-8", errors="replace"), base).encode()
        content_type = "text/html; charset=utf-8"
    out_headers = live.headers_for(content_type)
    location = upstream.headers.get("location")
    if location:
        out_headers["Location"] = re.sub(r"^(?:https?://127\.0\.0\.1:\d+)?/", base, location)
    return Response(body, status_code=upstream.status_code, headers=out_headers)


# --- Fragen -----------------------------------------------------------------------------------------------------------
@router.get("/fragen")
def list_questions(offen: bool = True, user: dict = Depends(current_user), core: Core = Depends(get_core)):
    return questions.open_for(core, user_id=user["id"]) if offen else []


@router.post("/fragen/{question_id}/antwort")
def answer_question(question_id: str, body: AnswerBody, user: dict = Depends(current_user),
                    core: Core = Depends(get_core)):
    try:
        return questions.answer(core, user, question_id, body.text)
    except TeamError as exc:
        raise _fail(exc) from exc


# --- Profilbild als PNG (für PDF-Berichte) ------------------------------------------------------------------------
@router.put("/agents/{agent_id}/bild")
def put_avatar_png(agent_id: str, body: AvatarBody, user: dict = Depends(current_user), core: Core = Depends(get_core)):
    """Die Oberfläche rendert den Avatar (SVG) als PNG und legt ihn ab – die PDF-Berichte zeigen ihn dann."""
    if not core.db.one("SELECT 1 FROM team_agents WHERE id = ?", (agent_id,)):
        raise HTTPException(404, "KI-Mitarbeiter nicht gefunden.")
    raw = body.png.split(",", 1)[-1]
    try:
        data = base64.b64decode(raw, validate=True)
    except (binascii.Error, ValueError) as exc:
        raise HTTPException(400, "Kein gültiges Bild.") from exc
    if not data.startswith(b"\x89PNG") or len(data) > 400_000:
        raise HTTPException(400, "Bitte ein PNG bis 400 KB.")
    digest = (body.hash or hashlib.sha1(data).hexdigest())[:64]
    core.db.x("INSERT INTO team_avatar_png(agent_id, hash, png, updated_at) VALUES(?,?,?,?) ON CONFLICT(agent_id) "
              "DO UPDATE SET hash = excluded.hash, png = excluded.png, updated_at = excluded.updated_at",
              (agent_id, digest, base64.b64encode(data).decode(), now()))
    return {"ok": True, "hash": digest}


@router.get("/agents/{agent_id}/bild")
def get_avatar_png(agent_id: str, user: dict = Depends(current_user), core: Core = Depends(get_core)):
    row = core.db.one("SELECT png, hash FROM team_avatar_png WHERE agent_id = ?", (agent_id,))
    if not row:
        raise HTTPException(404, "Noch kein Bild.")
    return Response(base64.b64decode(row["png"]), media_type="image/png", headers={"ETag": row["hash"]})


@router.get("/bilder")
def avatar_hashes(user: dict = Depends(current_user), core: Core = Depends(get_core)):
    """Welche Profilbilder schon als PNG vorliegen (Kennung → Prüfsumme) – die Oberfläche rendert nur Fehlende neu."""
    return {r["agent_id"]: r["hash"] for r in core.db.q("SELECT agent_id, hash FROM team_avatar_png")}
