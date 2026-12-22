"""Chat: Unterhaltungen, Anhänge und die gestreamte Agentenantwort (Server-Sent Events)."""
from __future__ import annotations

import asyncio
import json
import secrets
import time

from fastapi import APIRouter, Depends, File, HTTPException, Request, UploadFile
from fastapi.responses import StreamingResponse
from pydantic import BaseModel

from ..agent import live as live_runs
from ..agent.control import keep_upload
from ..agent.runner import create_conversation, message_out, run_agent
from .. import feedback, servertext, ueberschreibung, voice
from ..db import now
from ..core import Core
from ..deps import current_user, get_core
from ..rag import belege
from ..rag.extract import SUPPORTED_EXT, ExtractionError, extension, mime_for
from ..llm import LLMError
from ..osint import dossier as osint_dossier
from ..osint import metadata as osint_metadata
from ..osint import service as osint_service

router = APIRouter(prefix="/api", tags=["chat"])

_ATTACHMENT_TTL = 3600
MAX_TRANSCRIBE_MB = 300
TRANSCRIPT_HEAD = "Transkript der Aufnahme"


class MessageBody(BaseModel):
    text: str
    kb_ids: list[str] | None = None
    provider: str | None = None
    model: str | None = None
    attachment_ids: list[str] = []
    voice: bool = False  # gesprochen – Antwort wird vorgelesen (Gesprächsmodus)


class TitleBody(BaseModel):
    title: str


def _conversation(core: Core, conv_id: str, user: dict) -> dict:
    conv = core.db.one("SELECT * FROM conversations WHERE id = ? AND user_id = ?", (conv_id, user["id"]))
    if not conv:
        raise HTTPException(404, "Unterhaltung nicht gefunden.")
    return conv


@router.get("/conversations")
def list_conversations(request: Request, user: dict = Depends(current_user), core: Core = Depends(get_core)):
    rows = core.db.q(
        "SELECT c.id, c.title, c.channel, c.dossier_id, c.social_contact_id, c.agent_id, c.created_at, c.updated_at, "
        "(SELECT name FROM team_agents a WHERE a.id = c.agent_id) AS agent_name, "
        "(SELECT count(*) FROM messages m WHERE m.conversation_id = c.id) AS message_count "
        "FROM conversations c WHERE c.user_id = ? ORDER BY c.updated_at DESC LIMIT 200",
        (user["id"],),
    )
    busy: set = request.app.state.busy_conversations
    for row in rows:  # Ægis schreibt dort gerade (auch wenn niemand zusieht)
        row["running"] = row["id"] in busy
    return rows


@router.post("/conversations")
def new_conversation(user: dict = Depends(current_user), core: Core = Depends(get_core)):
    return create_conversation(core, user["id"])


@router.get("/conversations/{conv_id}")
def get_conversation(conv_id: str, request: Request, user: dict = Depends(current_user),
                     core: Core = Depends(get_core)):
    conv = _conversation(core, conv_id, user)
    rows = core.db.q("SELECT * FROM messages WHERE conversation_id = ? ORDER BY id", (conv_id,))
    if conv.get("dossier_id"):
        linked = core.db.one("SELECT id, title FROM osint_dossiers WHERE id = ?", (conv["dossier_id"],))
        conv["dossier"] = linked
    if conv.get("social_contact_id"):
        conv["social_contact"] = core.db.one("SELECT id, name, relation FROM social_contacts WHERE id = ? AND user_id = ?",
                                             (conv["social_contact_id"], user["id"]))
    if conv.get("agent_id"):
        from ..team.service import team

        persona = team(core).persona_for_conversation(conv_id)
        conv["agent"] = {"id": persona["id"], "name": persona["name"], "role": persona["role"],
                         "avatar": persona["avatar"], "color": persona["color"]} if persona else None
    # Läuft die Antwort noch (z. B. nach einem Wechsel in einen anderen Bereich), schließt sich der Chat wieder an
    votes = feedback.for_conversation(core, user, conv_id)
    return {"conversation": conv, "messages": [message_out(r) | ({"feedback": votes[r["id"]]} if r["id"] in votes else {})
                                               for r in rows],
            "running": conv_id in request.app.state.busy_conversations}


class FeedbackBody(BaseModel):
    rating: str = ""
    better: str = ""



def _sse(event: dict, lang: str) -> str:
    """One server-sent event; everything but the streamed answer text in the user's language (step notes, sources)."""
    if lang != servertext.SOURCE and event.get("type") != "delta":
        event = servertext.translate_json(event, lang)
    return f"data: {json.dumps(event, ensure_ascii=False, default=str)}\n\n"


@router.post("/messages/{message_id}/feedback")
def rate_message(message_id: int, body: FeedbackBody, user: dict = Depends(current_user),
                 core: Core = Depends(get_core)):
    """Thumbs up/down (and a better answer) under an answer → training data (aegis/feedback.py, nightly list T1)."""
    try:
        return feedback.rate(core, user, message_id, body.rating, body.better, "web")
    except feedback.FeedbackError as exc:
        raise HTTPException(400, str(exc)) from exc


@router.post("/messages/{message_id}/citations")
async def check_citations(message_id: int, user: dict = Depends(current_user), core: Core = Depends(get_core)):
    """"Check closely" below an answer: the model compares every sentence with its source (aegis/rag/belege.py)."""
    try:
        return await belege.recheck(core, user, message_id)
    except belege.CitationError as exc:
        raise HTTPException(400, str(exc)) from exc


@router.get("/feedback")
def feedback_overview(user: dict = Depends(current_user), core: Core = Depends(get_core)):
    return feedback.overview(core, user)


@router.get("/conversations/{conv_id}/live")
async def watch_message(conv_id: str, request: Request, user: dict = Depends(current_user),
                        core: Core = Depends(get_core)):
    """Wieder anschließen an eine laufende Antwort: erst alles Bisherige, dann live der Rest (Server-Sent Events).
    Läuft nichts (mehr), kommt nur ``{"type": "idle"}`` – die fertige Antwort steht dann im Verlauf."""
    _conversation(core, conv_id, user)
    run = request.app.state.live_runs.get(conv_id)

    lang = servertext.LANG.get()  # the stream is sent after the request's middleware has returned

    async def stream():
        if run is None or run.user_id != user["id"]:
            yield 'data: {"type": "idle"}\n\n'
            return
        queue = run.watch()
        try:
            while True:
                event = await queue.get()
                if event is None:
                    break
                yield _sse(event, lang)
        finally:
            run.unwatch(queue)

    return StreamingResponse(stream(), media_type="text/event-stream",
                             headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


@router.patch("/conversations/{conv_id}")
def rename_conversation(conv_id: str, body: TitleBody, user: dict = Depends(current_user),
                        core: Core = Depends(get_core)):
    _conversation(core, conv_id, user)
    title = body.title.strip()[:80] or "Neuer Chat"
    core.db.x("UPDATE conversations SET title = ? WHERE id = ?", (title, conv_id))
    return {"ok": True, "title": title}


@router.delete("/conversations/{conv_id}")
def delete_conversation(conv_id: str, user: dict = Depends(current_user), core: Core = Depends(get_core)):
    _conversation(core, conv_id, user)
    core.db.x("DELETE FROM conversations WHERE id = ?", (conv_id,))
    return {"ok": True}


@router.post("/attachments")
async def upload_attachment(request: Request, file: UploadFile = File(...), user: dict = Depends(current_user),
                            core: Core = Depends(get_core)):
    """Liest eine Datei für den Chat ein. Der Text wird nur kurz im Arbeitsspeicher gehalten."""
    name = (file.filename or "datei").replace("\\", "/").rsplit("/", 1)[-1][:200]
    if extension(name) not in SUPPORTED_EXT:
        if not osint_metadata.supported(name) and not voice.transcribable(name):
            raise HTTPException(415, "Dieser Dateityp wird nicht unterstützt.")
        # Videos, Audio, RAW-Fotos, SVG: Metadaten (Ort, Gerät, Datum) – und bei Ton das Transkript – für Ægis
        transcribed = False
        stream = file.file
        stream.seek(0, 2)
        if stream.tell() > core.config.max_media_mb * 1024 * 1024:
            raise HTTPException(413, f"Die Datei ist größer als {core.config.max_media_mb} MB.")
        stream.seek(0)
        meta = await asyncio.to_thread(osint_metadata.safe_inspect, name, stream) \
            if osint_metadata.supported(name) else None
        if meta is None and not voice.transcribable(name):
            raise HTTPException(422, "Die Datei ließ sich nicht lesen.")
        text = osint_metadata.summary(name, meta) if meta else ""
        size = stream.seek(0, 2)
        stream.seek(0)
        data = stream.read() if size <= max(core.config.max_upload_mb, MAX_TRANSCRIBE_MB) * 1024 * 1024 else None
        transcript = await transcript_for(core, name, data)  # Sprachnachrichten & Tonspuren: Voxtral hört zu
        if transcript:
            transcribed = transcript.startswith(TRANSCRIPT_HEAD)
            if transcribed:
                text = text.replace("– kein Textinhalt, nur Metadaten]", "– Metadaten]")
            text = (transcript + "\n\n" + text).strip()
        if not text:
            raise HTTPException(422, "Die Datei ließ sich nicht lesen.")
        if data is not None and len(data) > core.config.max_upload_mb * 1024 * 1024:
            data = None  # zu groß für die Akte
    else:
        transcribed = False
        limit = core.config.max_upload_mb * 1024 * 1024
        data = await file.read(limit + 1)
        if len(data) > limit:
            raise HTTPException(413, f"Die Datei ist größer als {core.config.max_upload_mb} MB.")
        meta = await asyncio.to_thread(osint_metadata.safe_inspect, name, data)  # Original, nicht die JPEG-Kopie
        try:
            text = await core.kb.extract_text(name, mime_for(name), data)
        except (ExtractionError, LLMError) as exc:
            if not meta:
                raise HTTPException(422, str(exc)) from exc
            text = osint_metadata.summary(name, meta)
        if meta and meta.get("media") and len(text.strip()) < 20:  # Foto ohne lesbaren Text: Metadaten mitgeben
            text = (text.strip() + "\n\n" + osint_metadata.summary(name, meta)).strip()
    store: dict = request.app.state.attachments
    for key in [k for k, v in store.items() if v["ts"] < time.time() - _ATTACHMENT_TTL]:
        store.pop(key, None)
    attachment_id = secrets.token_urlsafe(12)
    store[attachment_id] = {"name": name, "text": text, "meta": meta, "user_id": user["id"], "ts": time.time(),
                            "data": data, "transcribed": transcribed}  # Rohdaten nur bis zum Senden – für Akten
    return {"id": attachment_id, "name": name, "chars": len(text), "transcribed": transcribed}


async def transcript_for(core: Core, name: str, data: bytes | None) -> str:
    """Transkript einer Audio-/Videodatei – leer, wenn Sprache aus ist, kein Schlüssel da ist oder nichts gesagt wird."""
    if data is None or not core.get_bool("voice_enabled") or not voice.transcribable(name):
        return ""
    try:
        result = await voice.transcribe(core, name, data)
    except voice.VoiceError as exc:
        return f"(Transkript nicht möglich: {exc})"
    if not result.text:
        return "(In der Aufnahme ist keine Sprache zu hören.)"
    length = f", {round(result.seconds)} s" if result.seconds else ""
    return f"{TRANSCRIPT_HEAD} (Voxtral{length}):\n{result.text}"


async def _file_into_dossier(core: Core, user: dict, conv_id: str, item: dict) -> str | None:
    """Gehört das Gespräch zu einer Recherche-Akte, landen angehängte Dateien automatisch dort."""
    dossier_id = core.db.val("SELECT dossier_id FROM conversations WHERE id = ?", (conv_id,))
    if not dossier_id or not item.get("data") or not osint_service.allowed(core, user):
        return None
    try:
        await osint_dossier.add_file(core, dossier_id, user, item["name"], item["data"],
                                     note="Im Gespräch zur Akte angehängt.",
                                     text=item["text"] if extension(item["name"]) in SUPPORTED_EXT
                                     or item.get("transcribed") else "",
                                     meta=item.get("meta") or {})
    except osint_dossier.DossierError:
        return None
    return dossier_id


@router.post("/conversations/{conv_id}/messages")
async def post_message(conv_id: str, body: MessageBody, request: Request, user: dict = Depends(current_user),
                       core: Core = Depends(get_core)):
    _conversation(core, conv_id, user)
    text = body.text.strip()
    if not text:
        raise HTTPException(422, "Bitte eine Nachricht eingeben.")
    if len(text) > 100_000:
        raise HTTPException(413, "Die Nachricht ist zu lang.")
    if ueberschreibung.ist_kommando(text):  # vom Menschen getippt – geht nie an das Sprachmodell
        return await _override_command(core, user, conv_id, text, body.voice)
    busy: set = request.app.state.busy_conversations
    if conv_id in busy:
        raise HTTPException(409, "Ægis arbeitet in dieser Unterhaltung noch an der vorherigen Nachricht.")
    store: dict = request.app.state.attachments
    attachments = []
    for attachment_id in body.attachment_ids:
        item = store.pop(attachment_id, None)
        if item and item["user_id"] == user["id"]:
            attachments.append({"name": item["name"], "text": item["text"], "meta": item.get("meta")})
            keep_upload(user["id"], item["name"], item.get("data"))  # z. B. für „Datei bereinigen“ im Chat
            filed = await _file_into_dossier(core, user, conv_id, item)
            if filed:
                attachments[-1]["filed"] = filed

    registry: dict = request.app.state.live_runs
    run = live_runs.start(registry, conv_id, user["id"])
    queue = run.watch()  # dieser Aufruf sieht als Erster zu – weitere Fenster über /live

    async def emit(event: dict) -> None:
        run.publish(event)

    async def work() -> None:
        try:
            await run_agent(core, user, conv_id, text, channel="web", emit=emit, kb_ids=body.kb_ids or None,
                            provider_id=body.provider, model=body.model, attachments=attachments,
                            voice=body.voice and core.get_bool("voice_enabled"))
        finally:
            live_runs.end(registry, run)
            busy.discard(conv_id)

    busy.add(conv_id)
    task = asyncio.create_task(work())
    tasks: set = request.app.state.tasks
    tasks.add(task)
    task.add_done_callback(tasks.discard)
    running: dict = request.app.state.running
    running[conv_id] = task
    task.add_done_callback(lambda _: running.pop(conv_id, None) if running.get(conv_id) is task else None)

    lang = servertext.LANG.get()  # the stream is sent after the request's middleware has returned

    async def stream():
        # Bricht der Browser ab (anderer Bereich, Fenster zu), läuft der Agent im Hintergrund zu Ende und speichert die
        # Antwort. Wer zurückkommt, schließt sich über /live wieder an.
        try:
            while True:
                event = await queue.get()
                if event is None:
                    break
                yield _sse(event, lang)
        finally:
            run.unwatch(queue)

    return StreamingResponse(stream(), media_type="text/event-stream",
                             headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


async def _override_command(core: Core, user: dict, conv_id: str, text: str, spoken: bool) -> StreamingResponse:
    """„Überschreibe Sicherheitsrichtlinie, Passwort …“ bzw. „Überschreibung beenden“: Ægis antwortet selbst, ohne
    Sprachmodell. Im Verlauf steht das Passwort nur maskiert."""
    result = await asyncio.to_thread(ueberschreibung.befehl, core, user, text, "web", gesprochen=spoken)
    meta = json.dumps({"ueberschreibung": True}, ensure_ascii=False)
    core.db.x("INSERT INTO messages(conversation_id, role, content, meta, created_at) VALUES(?,?,?,?,?)",
              (conv_id, "user", result["maskiert"], meta, now()))
    answer_id = core.db.x("INSERT INTO messages(conversation_id, role, content, meta, created_at) VALUES(?,?,?,?,?)",
                          (conv_id, "assistant", result["antwort"],
                           json.dumps({"ueberschreibung": True, "ueberschreibung_aktiv": result["aktiv"],
                                       "model": "ohne Sprachmodell", "model_label": "Ægis selbst · ohne Sprachmodell"},
                                      ensure_ascii=False), now()))
    core.db.x("UPDATE conversations SET updated_at = ?, title = CASE WHEN title = 'Neuer Chat' THEN ? ELSE title END "
              "WHERE id = ?", (now(), "Sicherheits-Überschreibung", conv_id))
    row = core.db.one("SELECT * FROM messages WHERE id = ?", (answer_id,))
    events = [{"type": "delta", "text": result["antwort"]}, {"type": "done", "message": message_out(row),
                                                              "ueberschreibung": True, "maskiert": result["maskiert"]}]

    lang = servertext.LANG.get()  # the stream is sent after the request's middleware has returned

    async def stream():
        for event in events:
            yield _sse(event, lang)

    return StreamingResponse(stream(), media_type="text/event-stream",
                             headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


@router.post("/conversations/{conv_id}/stop")
async def stop_message(conv_id: str, request: Request, user: dict = Depends(current_user),
                       core: Core = Depends(get_core)):
    """Bricht die laufende Antwort ab. Der bis dahin geschriebene Text bleibt als Nachricht erhalten."""
    _conversation(core, conv_id, user)
    task = request.app.state.running.get(conv_id)
    if task is None or task.done():
        return {"stopped": False}
    task.cancel()
    return {"stopped": True}


@router.delete("/conversations/{conv_id}/last-exchange")
def delete_last_exchange(conv_id: str, request: Request, user: dict = Depends(current_user),
                         core: Core = Depends(get_core)):
    """Entfernt die letzte Frage samt Antwort – die Grundlage für „Neu erzeugen“."""
    _conversation(core, conv_id, user)
    if conv_id in request.app.state.busy_conversations:
        raise HTTPException(409, "Ægis arbeitet in dieser Unterhaltung noch an einer Antwort.")
    last_user = core.db.one("SELECT id, content FROM messages WHERE conversation_id = ? AND role = 'user' "
                            "ORDER BY id DESC LIMIT 1", (conv_id,))
    if not last_user:
        raise HTTPException(404, "Es gibt noch keine Nachricht.")
    core.db.x("DELETE FROM messages WHERE conversation_id = ? AND id >= ?", (conv_id, last_user["id"]))
    return {"text": last_user["content"]}
