"""AI Team: KI-Mitarbeiter, Aufträge, Beobachtungen und Akten (aegis/team)."""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import Response
from pydantic import BaseModel

from ..core import Core
from ..deps import current_user, get_core
from ..team import case_text, code, mission
from ..team.service import NOTE_KINDS, TeamError, team

router = APIRouter(prefix="/api/team", tags=["team"])


def _fail(exc: TeamError) -> HTTPException:
    return HTTPException(exc.status, str(exc))


class AgentBody(BaseModel):
    name: str | None = None
    role: str | None = None
    preset: str | None = None
    avatar: dict | None = None
    personality: str | None = None
    instructions: str | None = None
    tools: list[str] | None = None
    keywords: list[str] | None = None
    kb_ids: list[str] | None = None
    runtime: str | None = None
    provider: str | None = None
    model: str | None = None
    routine: str | None = None
    routine_rhythm: str | None = None
    settings: dict[str, Any] | None = None
    enabled: bool | None = None


class TaskBody(BaseModel):
    kind: str
    target: str = ""
    minutes: int | None = None
    hours: float | None = None
    note: str = ""
    instruction: str = ""
    watch: bool = False
    quick: bool = False
    hints: dict[str, Any] | None = None  # ort, firma, websites, geburtsjahr, weitere, location (Dialog „Auftrag geben“)


class NoteBody(BaseModel):
    kind: str = "wissen"
    title: str
    text: str


class StopBody(BaseModel):
    cancel: bool = False


class WatchBody(BaseModel):
    task_id: str = ""
    agent_id: str = ""
    kind: str = ""
    target: str = ""
    note: str = ""
    cadence: str = "gestaffelt"
    minutes: int | None = None


class WatchPatch(BaseModel):
    enabled: bool | None = None
    cadence: str | None = None
    minutes: int | None = None
    run_now: bool = False


class AktePatch(BaseModel):
    pinned: bool | None = None
    read: bool | None = None


@router.get("")
async def overview(user: dict = Depends(current_user), core: Core = Depends(get_core)):
    return await team(core).overview(user)


@router.get("/meta")
async def meta(user: dict = Depends(current_user), core: Core = Depends(get_core)):
    svc = team(core)
    return {**svc.meta(user), "local_models": await svc.local_models(), "ai_local_model": core.get("local_model"),
            "ai_local_label": svc.agent_label_for_default()}


@router.get("/kurz")
def roster_light(user: dict = Depends(current_user), core: Core = Depends(get_core)):
    """Leichte Teamliste für die linke Spalte (Avatar, Status) – ohne Rechner zu fragen, ohne Akten zu zählen."""
    return {"agents": team(core).roster_light()}


class AskBody(BaseModel):
    text: str


@router.post("/zuordnen")
def route_ask(body: AskBody, user: dict = Depends(current_user), core: Core = Depends(get_core)):
    """„Frag das Team“: Wer übernimmt das? Eindeutiger Treffer → dieser Mitarbeiter, sonst Ægis selbst."""
    hit = team(core).match_agent(body.text)
    if not hit:
        return {"agent": None, "reason": "Kein Mitarbeiter passt eindeutig – Ægis übernimmt selbst."}
    agent = hit["agent"]
    return {"agent": {"id": agent["id"], "name": agent["name"], "role": agent["role"], "avatar": agent["avatar"]},
            "reason": hit["reason"]}


@router.get("/rechner")
async def compute(frisch: bool = False, user: dict = Depends(current_user), core: Core = Depends(get_core)):
    """Rechnerstatus – sofort aus dem letzten Blick (frisch nachgesehen wird nebenher), ``frisch=1`` wartet."""
    return await team(core).compute(fresh=frisch)


@router.post("/agents")
def create_agent(body: AgentBody, user: dict = Depends(current_user), core: Core = Depends(get_core)):
    try:
        return team(core).create_agent(user, body.model_dump(exclude_none=True))
    except TeamError as exc:
        raise _fail(exc) from exc


@router.get("/agents/{agent_id}")
def get_agent(agent_id: str, user: dict = Depends(current_user), core: Core = Depends(get_core)):
    svc = team(core)
    try:
        agent = svc.agent(agent_id)
    except TeamError as exc:
        raise _fail(exc) from exc
    return {**agent, "tasks": svc.list_tasks(user, agent_id=agent_id, limit=30),
            "watches": svc.list_watches(user, agent_id=agent_id), "akten": svc.list_akten(user, agent_id=agent_id,
                                                                                        limit=30)}


@router.put("/agents/{agent_id}")
def update_agent(agent_id: str, body: AgentBody, user: dict = Depends(current_user), core: Core = Depends(get_core)):
    try:
        return team(core).update_agent(user, agent_id, body.model_dump(exclude_none=True))
    except TeamError as exc:
        raise _fail(exc) from exc


@router.delete("/agents/{agent_id}")
def delete_agent(agent_id: str, datenbank: bool = False, user: dict = Depends(current_user),
                 core: Core = Depends(get_core)):
    try:
        team(core).delete_agent(user, agent_id, drop_kb=datenbank)
    except TeamError as exc:
        raise _fail(exc) from exc
    return {"ok": True}


@router.post("/agents/{agent_id}/chat")
def agent_chat(agent_id: str, user: dict = Depends(current_user), core: Core = Depends(get_core)):
    svc = team(core)
    try:
        agent = svc.agent(agent_id)
    except TeamError as exc:
        raise _fail(exc) from exc
    return {"conversation_id": svc.conversation(user, agent, channel="web")}


@router.post("/agents/{agent_id}/tasks")
def create_task(agent_id: str, body: TaskBody, user: dict = Depends(current_user), core: Core = Depends(get_core)):
    minutes = body.minutes if body.minutes is not None else (round(body.hours * 60) if body.hours else None)
    svc = team(core)
    try:
        task = svc.create_task(user, agent_id, body.kind, body.target, minutes, body.note, body.instruction,
                               hints=body.hints, quick=body.quick)
    except TeamError as exc:
        raise _fail(exc) from exc
    if body.watch:
        svc.update_state(task["id"], watch_requested=True)
    return task


# --- Notizbuch: eigene Datenbank des Mitarbeiters ---------------------------------------------------------------------
@router.get("/agents/{agent_id}/notes")
def list_notes(agent_id: str, art: str = "", q: str = "", user: dict = Depends(current_user),
               core: Core = Depends(get_core)):
    svc = team(core)
    try:
        agent = svc.agent(agent_id)
    except TeamError as exc:
        raise _fail(exc) from exc
    if agent.get("kb_id") and core.kb.get(agent["kb_id"]) and not core.kb.can_access(user, core.kb.get(agent["kb_id"])):
        raise HTTPException(403, "Kein Zugriff auf das Notizbuch dieses Mitarbeiters.")
    notes = [{**n, "text": case_text.in_language(n["text"])} for n in svc.notes(agent, kind=art, query=q)]
    counts = {kind: 0 for kind in (*NOTE_KINDS, "akte", "dokument")}
    for note in svc.notes(agent, limit=500):
        counts[note["kind"]] = counts.get(note["kind"], 0) + 1
    return {"notes": notes, "counts": counts, "kinds": NOTE_KINDS, "kb_id": agent.get("kb_id")}


@router.post("/agents/{agent_id}/notes")
def add_note(agent_id: str, body: NoteBody, user: dict = Depends(current_user), core: Core = Depends(get_core)):
    svc = team(core)
    try:
        return svc.add_note(svc.agent(agent_id), body.kind, body.title, body.text, user)
    except TeamError as exc:
        raise _fail(exc) from exc


# --- Code-Arbeitsplätze ------------------------------------------------------------------------------------------------
def _workspace(core: Core, user: dict, workspace: str) -> str:
    """Nur eigene Arbeitsplätze (Gespräch gehört dem Nutzer) – Administratoren sehen alle."""
    if not workspace.startswith(("c-", "t-", "p-")) or len(workspace) > 80:
        raise HTTPException(404, "Projekt nicht gefunden.")
    if user.get("role") == "admin":
        return workspace
    if workspace.startswith("p-"):
        owner = core.db.val("SELECT user_id FROM team_projects WHERE id = ?", (workspace[2:],))
    elif workspace.startswith("c-"):
        owner = core.db.val("SELECT user_id FROM conversations WHERE id = ?", (workspace[2:],))
    else:
        owner = core.db.val("SELECT user_id FROM team_tasks WHERE id = ?", (workspace[2:],))
    if owner != user["id"]:
        raise HTTPException(404, "Projekt nicht gefunden.")
    return workspace


@router.get("/code/{workspace}")
def code_files(workspace: str, user: dict = Depends(current_user), core: Core = Depends(get_core)):
    workspace = _workspace(core, user, workspace)
    files = code.listing(core, workspace)
    preview = next((f["path"] for f in files if f["path"].lower() in ("index.html", "index.htm")), "") or \
        next((f["path"] for f in files if f["previewable"]), "")
    return {"workspace": workspace, "files": files, "preview": preview,
            "preview_url": code.preview_url(core, workspace, preview) if preview else "",
            "languages": code.available_languages(), "exec": code.exec_allowed(core)}


@router.get("/code/{workspace}/datei")
def code_file(workspace: str, path: str, download: bool = False, user: dict = Depends(current_user),
              core: Core = Depends(get_core)):
    workspace = _workspace(core, user, workspace)
    try:
        data, binary = code.read(core, workspace, path)
    except code.CodeError as exc:
        raise HTTPException(404, str(exc)) from exc
    from urllib.parse import quote

    name = path.rsplit("/", 1)[-1]
    return Response(data, media_type="application/octet-stream" if download or binary else "text/plain; charset=utf-8",
                    headers={"Content-Disposition": f"{'attachment' if download else 'inline'}; "
                                                    f"filename*=UTF-8''{quote(name)}",
                             "X-Content-Type-Options": "nosniff"})


@router.get("/code/{workspace}/zip")
def code_zip(workspace: str, name: str = "Projekt", user: dict = Depends(current_user), core: Core = Depends(get_core)):
    workspace = _workspace(core, user, workspace)
    from urllib.parse import quote

    clean = "".join(ch for ch in name if ch.isalnum() or ch in " ._-äöüÄÖÜß").strip()[:60] or "Projekt"
    return Response(code.zip_bytes(core, workspace), media_type="application/zip",
                    headers={"Content-Disposition": f"attachment; filename*=UTF-8''{quote(clean)}.zip"})


@router.get("/code/view/{workspace}/{expires}/{signature}/{path:path}")
def code_view(workspace: str, expires: int, signature: str, path: str, core: Core = Depends(get_core)):
    """HTML-Vorschau ohne Anmeldung, aber mit signierter, ablaufender Adresse – und in einem fremden Ursprung
    (CSP sandbox), damit die Seite nicht an Ægis herankommt."""
    if not code.check_signature(core, workspace, expires, signature):
        raise HTTPException(403, "Die Vorschau ist abgelaufen – bitte in Ægis neu öffnen.")
    try:
        data, _ = code.read(core, workspace, path or "index.html")
    except code.CodeError as exc:
        raise HTTPException(404, str(exc)) from exc
    return Response(data, media_type=code.mime_for(path or "index.html"),
                    headers={"Content-Security-Policy": code.PREVIEW_CSP, "X-Content-Type-Options": "nosniff",
                             "Referrer-Policy": "no-referrer", "Cache-Control": "no-store"})


@router.post("/agents/{agent_id}/routine")
def run_routine(agent_id: str, user: dict = Depends(current_user), core: Core = Depends(get_core)):
    svc = team(core)
    try:
        agent = svc.agent(agent_id)
        if not agent["routine"]:
            raise TeamError("Für diesen Mitarbeiter ist keine Tagesroutine beschrieben.")
        return svc.create_task(user, agent_id, "routine", "Tagesroutine (von Hand gestartet)",
                               instruction=agent["routine"])
    except TeamError as exc:
        raise _fail(exc) from exc


@router.get("/tasks")
def list_tasks(aktiv: bool = False, agent: str = "", user: dict = Depends(current_user),
               core: Core = Depends(get_core)):
    return team(core).list_tasks(user, agent_id=agent, active=aktiv)


@router.get("/tasks/{task_id}")
def get_task(task_id: str, user: dict = Depends(current_user), core: Core = Depends(get_core)):
    try:
        return team(core).task(task_id, user)
    except TeamError as exc:
        raise _fail(exc) from exc


@router.post("/tasks/{task_id}/stop")
def stop_task(task_id: str, body: StopBody, user: dict = Depends(current_user), core: Core = Depends(get_core)):
    try:
        return team(core).stop_task(user, task_id, cancel=body.cancel)
    except TeamError as exc:
        raise _fail(exc) from exc


@router.get("/watches")
def list_watches(user: dict = Depends(current_user), core: Core = Depends(get_core)):
    return team(core).list_watches(user)


@router.post("/watches")
def create_watch(body: WatchBody, user: dict = Depends(current_user), core: Core = Depends(get_core)):
    try:
        return team(core).create_watch(user, task_id=body.task_id, agent_id=body.agent_id, kind=body.kind,
                                       target=body.target, note=body.note, cadence=body.cadence, minutes=body.minutes)
    except TeamError as exc:
        raise _fail(exc) from exc


@router.patch("/watches/{watch_id}")
def update_watch(watch_id: str, body: WatchPatch, user: dict = Depends(current_user), core: Core = Depends(get_core)):
    try:
        return team(core).update_watch(user, watch_id, body.enabled, body.cadence, body.minutes, body.run_now)
    except TeamError as exc:
        raise _fail(exc) from exc


@router.delete("/watches/{watch_id}")
def delete_watch(watch_id: str, user: dict = Depends(current_user), core: Core = Depends(get_core)):
    try:
        team(core).delete_watch(user, watch_id)
    except TeamError as exc:
        raise _fail(exc) from exc
    return {"ok": True}


@router.get("/akten")
def list_akten(agent: str = "", art: str = "", q: str = "", beobachtung: str = "", ungelesen: bool = False,
               user: dict = Depends(current_user), core: Core = Depends(get_core)):
    return team(core).list_akten(user, agent_id=agent, kind=art, query=q, watch_id=beobachtung, unread=ungelesen)


@router.get("/akten/{akte_id}")
def get_akte(akte_id: str, user: dict = Depends(current_user), core: Core = Depends(get_core)):
    try:
        return team(core).akte(akte_id, user)
    except TeamError as exc:
        raise _fail(exc) from exc


@router.patch("/akten/{akte_id}")
def update_akte(akte_id: str, body: AktePatch, user: dict = Depends(current_user), core: Core = Depends(get_core)):
    try:
        return team(core).update_akte(user, akte_id, body.pinned, body.read)
    except TeamError as exc:
        raise _fail(exc) from exc


@router.delete("/akten/{akte_id}")
def delete_akte(akte_id: str, user: dict = Depends(current_user), core: Core = Depends(get_core)):
    try:
        team(core).delete_akte(user, akte_id)
    except TeamError as exc:
        raise _fail(exc) from exc
    return {"ok": True}


@router.get("/akten/{akte_id}/pdf")
def akte_pdf(akte_id: str, download: bool = False, user: dict = Depends(current_user), core: Core = Depends(get_core)):
    try:
        name, data = team(core).akte_pdf(user, akte_id)
    except TeamError as exc:
        raise _fail(exc) from exc
    from urllib.parse import quote

    disposition = "attachment" if download else "inline"
    return Response(data, media_type="application/pdf",
                    headers={"Content-Disposition": f"{disposition}; filename*=UTF-8''{quote(name)}"})


@router.post("/akten/{akte_id}/telegram")
async def akte_to_telegram(akte_id: str, user: dict = Depends(current_user), core: Core = Depends(get_core)):
    svc = team(core)
    try:
        row = svc.akte_row(akte_id, user)
    except TeamError as exc:
        raise _fail(exc) from exc
    bot = core.telegram
    if bot is None or not bot.running or not user.get("telegram_chat_id"):
        raise HTTPException(409, "Telegram ist nicht verbunden (Profil → Telegram verbinden).")
    akte = svc.akte_out(row)
    agent = svc.agent(row["agent_id"]) if row["agent_id"] else {"name": "Ægis", "settings": {}}
    task = svc.task(row["task_id"]) if row["task_id"] else {"round": row["round"], "id": "", "kind": row["kind"]}
    await bot.send_text(user["telegram_chat_id"], mission.telegram_report(svc, akte, agent, task))
    if row["pdf"]:
        name, data = svc.akte_pdf(user, akte_id)
        await bot.send_document(user["telegram_chat_id"], name, data, "application/pdf")
    info = (svc.akte(akte_id, user, mark_read=False).get("data") or {}).get("code") or {}
    if info.get("preview"):
        try:
            data, _ = code.read(core, info["workspace"], info["preview"])
            await bot.send_document(user["telegram_chat_id"], f"Übersicht {row['subject'][:60]}.html", data, "text/html")
        except code.CodeError:
            pass
    return {"ok": True}
