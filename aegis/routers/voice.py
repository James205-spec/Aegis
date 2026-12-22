"""Sprache: Aufnahmen transkribieren (Voxtral), Antworten vorlesen (Voxtral TTS), Stimmen auflisten."""
from __future__ import annotations

from fastapi import APIRouter, Depends, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import Response
from pydantic import BaseModel, Field

from .. import voice
from ..core import Core
from ..deps import client_ip, current_user, get_core, require_admin
from ..stimme_lokal import VOICES, LocalVoiceError, local_voice

router = APIRouter(prefix="/api/voice", tags=["sprache"])

MAX_RECORDING_MB = 100


class SpeakBody(BaseModel):
    text: str = Field(..., max_length=20_000)
    format: str = "mp3"


class ScriptBody(BaseModel):
    text: str = Field(..., max_length=200_000)


def _enabled(core: Core) -> None:
    if not core.get_bool("voice_enabled"):
        raise HTTPException(403, "Die Sprachfunktionen sind ausgeschaltet.")


@router.get("/status")
def voice_status(_: dict = Depends(current_user), core: Core = Depends(get_core)):
    return voice.status(core)


@router.post("/transcribe")
async def transcribe(request: Request, file: UploadFile = File(...), language: str = Form(""),
                     user: dict = Depends(current_user), core: Core = Depends(get_core)):
    """Sprache → Text. Die Aufnahme wird nicht gespeichert."""
    _enabled(core)
    name = (file.filename or "aufnahme.webm").replace("\\", "/").rsplit("/", 1)[-1][:200]
    if not voice.transcribable(name):
        raise HTTPException(415, "Dieses Format kann Ægis nicht abhören.")
    limit = MAX_RECORDING_MB * 1024 * 1024
    data = await file.read(limit + 1)
    if len(data) > limit:
        raise HTTPException(413, f"Die Aufnahme ist größer als {MAX_RECORDING_MB} MB.")
    try:
        result = await voice.transcribe(core, name, data, language or None)
    except voice.VoiceError as exc:
        raise HTTPException(422, str(exc)) from exc
    core.audit("voice_transcribed", f"{round(result.seconds or 0)} s", user, client_ip(request))
    return {"text": result.text, "language": result.language, "seconds": result.seconds, "model": result.model}


@router.post("/script")
def script(body: ScriptBody, _: dict = Depends(current_user), core: Core = Depends(get_core)):
    """Zerlegt eine Antwort in vorlesbare Stücke (ohne Markdown, Quellenmarken, Tabellen)."""
    _enabled(core)
    return {"parts": voice.speech_parts(body.text)}


@router.post("/speak")
async def speak(body: SpeakBody, _: dict = Depends(current_user), core: Core = Depends(get_core)):
    """Text → Sprache. Liefert die Audiodatei direkt."""
    _enabled(core)
    try:
        audio, mime = await voice.synthesize(core, voice.speakable(body.text), body.format)
    except voice.VoiceError as exc:
        raise HTTPException(422, str(exc)) from exc
    return Response(audio, media_type=mime, headers={"Cache-Control": "no-store"})


# --- Local voice (aegis/stimme_lokal.py) --------------------------------------------------------------------------------
class VoiceChoice(BaseModel):
    stimme: str = Field(default="", max_length=60)
    tempo: float | None = Field(default=None, ge=0.6, le=1.6)
    verwenden: bool | None = None  # read aloud with it from now on


@router.get("/lokal")
def local_status(_: dict = Depends(require_admin), core: Core = Depends(get_core)):
    return {**local_voice(core).status(), "aktiv": core.get("tts_provider") == "lokal"}


@router.post("/lokal")
async def local_choose(body: VoiceChoice, request: Request, admin: dict = Depends(require_admin), core: Core = Depends(get_core)):
    """Choose voice and speed. What is missing on this device is loaded in the background."""
    service = local_voice(core)
    if body.stimme and body.stimme not in VOICES:
        raise HTTPException(422, "Diese Stimme gibt es nicht.")
    if body.stimme:
        core.set("local_voice", body.stimme, admin["id"])
    if body.tempo is not None:
        core.set("local_voice_speed", f"{body.tempo:g}", admin["id"])
    if body.verwenden:
        core.set("tts_provider", "lokal", admin["id"])
    core.audit("stimme_gewaehlt", service.chosen(), admin, client_ip(request))
    if not service.ready() and not service.loading():
        service.start_install(user=admin)
    return local_status(admin, core)


@router.post("/lokal/entfernen")
async def local_remove(admin: dict = Depends(require_admin), core: Core = Depends(get_core)):
    try:
        await local_voice(core).remove()
    except LocalVoiceError as exc:
        raise HTTPException(409, str(exc)) from exc
    if core.get("tts_provider") == "lokal":  # otherwise the next answer would load it again
        core.set("tts_provider", "aus", admin["id"])
    core.audit("stimme_entfernt", "", admin)
    return local_status(admin, core)


@router.get("/voices")
async def voices(_: dict = Depends(require_admin), core: Core = Depends(get_core)):
    return await voice.list_voices(core)
