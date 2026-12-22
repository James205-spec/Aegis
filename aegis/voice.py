"""Sprache: Ægis hört zu und antwortet hörbar.

Aufgabenteilung im Gespräch:

* **Voxtral Transcribe** (Mistral) macht aus Sprache Text – für Sprachnachrichten jeder Art: Aufnahmen im Chat,
  angehängte Audiodateien, Telegram-Sprachnachrichten, Videonachrichten und Tonspuren von Videos.
* Ein **Denkmodell** (Standard: Magistral, das Reasoning-Modell von Mistral) führt das Gespräch, nutzt die Tools
  und formuliert die Antwort – genau wie im Text-Chat.
* **Voxtral TTS** (Mistral) spricht die Antwort mit einer deutschen Stimme.

Statt Voxtral TTS kann Piper auf dem eigenen Gerät sprechen (Anbieter ``lokal``, aegis/stimme_lokal.py): kostenlos, ohne
Internet und auch im Lokal-Modus.

OpenAI ist als Ausweichanbieter für beide Richtungen möglich. Die Schlüssel kommen wie immer aus den Einstellungen.
Audiodaten werden nur für die Erkennung an den Anbieter geschickt und von Ægis nicht gespeichert.
"""
from __future__ import annotations

import asyncio
import base64
import re
import shutil
import subprocess
import tempfile
from dataclasses import dataclass
from pathlib import Path

import httpx

from .core import Core
from .llm import get_provider
from .llm.base import http_error
from .stimme_lokal import VOICES, LocalVoiceError, local_voice

# Formate, die Voxtral direkt versteht (wie die OpenAI-kompatible Transkriptions-API)
DIRECT_EXT = {".mp3", ".mpga", ".mpeg", ".wav", ".m4a", ".mp4", ".flac", ".ogg", ".oga", ".opus", ".webm", ".aac"}
# Weitere Audioformate (Sprachmemos, Diktiergeräte, Windows, Telefon) – werden mit ffmpeg nach MP3 umgewandelt
AUDIO_EXT = DIRECT_EXT | {".amr", ".awb", ".3gp", ".3ga", ".caf", ".aif", ".aiff", ".aifc", ".wma", ".m4b",
                          ".mka", ".spx", ".ac3", ".au", ".snd", ".gsm", ".ra", ".voc", ".wv", ".ape", ".dss"}
# Videos: Ægis transkribiert die Tonspur (nur mit ffmpeg)
VIDEO_EXT = {".mov", ".m4v", ".mkv", ".avi", ".wmv", ".mpg", ".3g2", ".flv", ".ts", ".mts"}

MIME = {".mp3": "audio/mpeg", ".mpga": "audio/mpeg", ".mpeg": "audio/mpeg", ".wav": "audio/wav",
        ".m4a": "audio/mp4", ".mp4": "audio/mp4", ".aac": "audio/aac", ".flac": "audio/flac", ".ogg": "audio/ogg",
        ".oga": "audio/ogg", ".opus": "audio/ogg", ".webm": "audio/webm"}
OUTPUT_MIME = {"mp3": "audio/mpeg", "wav": "audio/wav", "opus": "audio/ogg", "flac": "audio/flac", "pcm": "audio/pcm"}

# Voxtral-3-Stimmen (Stand November 2026). Eigene, geklonte Stimmen lassen sich per ID eintragen.
PRESET_VOICES = [
    ("voice_481", "Heidi", "Deutsch", "weiblich"),
    ("voice_478", "Sheila", "Englisch (US)", "weiblich"), ("voice_485", "Rob", "Englisch (US)", "männlich"),
    ("voice_3150", "James", "Englisch (US)", "männlich"), ("voice_1787", "Mary", "Englisch (UK)", "weiblich"),
    ("voice_1788", "David", "Englisch (UK)", "männlich"), ("voice_592", "Marie", "Französisch", "weiblich"),
    ("voice_483", "Elena", "Spanisch", "weiblich"), ("voice_482", "Lorenzo", "Italienisch", "männlich"),
    ("voice_480", "Gabriela", "Portugiesisch", "weiblich"), ("voice_3145", "Lotte", "Niederländisch", "weiblich"),
    ("voice_3154", "Leon", "Polnisch", "männlich"), ("voice_3138", "Oran", "Türkisch", "männlich"),
    ("voice_3140", "Taras", "Ukrainisch", "männlich"), ("voice_3132", "Tatiana", "Russisch", "weiblich"),
    ("voice_479", "Maryam", "Arabisch", "weiblich"),
]
# Ältere Modellnamen als Rückfallebene, falls ein Konto das neueste Modell noch nicht freigeschaltet hat
TTS_FALLBACK = {"voxtral-mini-tts-3-0": "voxtral-mini-tts-2603"}
STT_FALLBACK = {"voxtral-mini-transcribe-3-0": "voxtral-mini-latest", "voxtral-small-transcribe-3-0": "voxtral-mini-latest"}
OPENAI_STT_MODEL = "gpt-4o-mini-transcribe"
OPENAI_TTS_MODEL = "gpt-4o-mini-tts"
MAX_SPEECH_CHARS = 4000


class VoiceError(Exception):
    """Fehler mit einer für Nutzer verständlichen Meldung."""


@dataclass
class Transcript:
    text: str
    language: str = ""
    seconds: float | None = None
    model: str = ""


# --- Dateiformate ---------------------------------------------------------------
def _ext(name: str) -> str:
    return Path(name).suffix.lower()


def ffmpeg() -> str | None:
    return shutil.which("ffmpeg")


def is_audio(name: str) -> bool:
    return _ext(name) in AUDIO_EXT


def is_video(name: str) -> bool:
    return _ext(name) in VIDEO_EXT


def transcribable(name: str) -> bool:
    """Audio immer, Videos nur mit ffmpeg (für die Tonspur)."""
    return is_audio(name) or (is_video(name) and ffmpeg() is not None)


def _convert(name: str, data: bytes) -> bytes:
    """Wandelt Audio/Video mit ffmpeg in eine kleine Mono-MP3 (16 kHz) – das reicht für Sprache völlig."""
    binary = ffmpeg()
    if not binary:
        raise VoiceError("Für dieses Format braucht Ægis ffmpeg auf dem Server. Bitte als MP3, M4A, WAV oder OGG senden.")
    with tempfile.TemporaryDirectory(prefix="aegis-audio-") as tmp:
        source = Path(tmp) / ("eingabe" + (_ext(name) or ".bin"))
        target = Path(tmp) / "sprache.mp3"
        source.write_bytes(data)
        try:
            done = subprocess.run(
                [binary, "-nostdin", "-hide_banner", "-loglevel", "error", "-y", "-i", str(source),
                 "-vn", "-ac", "1", "-ar", "16000", "-b:a", "48k", str(target)],
                capture_output=True, timeout=600, check=False)
        except subprocess.TimeoutExpired as exc:
            raise VoiceError("Die Umwandlung der Aufnahme hat zu lange gedauert.") from exc
        if done.returncode != 0 or not target.exists() or target.stat().st_size == 0:
            if b"does not contain any stream" in done.stderr or b"Output file is empty" in done.stderr \
                    or b"matches no streams" in done.stderr:
                raise VoiceError("Die Datei enthält keine Tonspur.")
            raise VoiceError("Die Aufnahme ließ sich nicht lesen.")
        return target.read_bytes()


def prepare(name: str, data: bytes) -> tuple[str, bytes, str]:
    """Bringt eine Aufnahme in ein Format, das Voxtral sicher versteht."""
    if not data:
        raise VoiceError("Die Aufnahme ist leer.")
    ext = _ext(name)
    if ext in DIRECT_EXT and not (ext == ".mp4" and len(data) > 24 * 1024 * 1024 and ffmpeg()):
        return Path(name).name or f"aufnahme{ext}", data, MIME.get(ext, "application/octet-stream")
    if is_video(name) and not ffmpeg():
        raise VoiceError("Für die Tonspur von Videos braucht Ægis ffmpeg auf dem Server.")
    if not ffmpeg():  # ohne ffmpeg trotzdem versuchen – Voxtral liest viele Formate selbst
        return Path(name).name or "aufnahme", data, MIME.get(ext, "application/octet-stream")
    return (Path(name).stem or "aufnahme") + ".mp3", _convert(name, data), "audio/mpeg"


# --- Anbieter -------------------------------------------------------------------
def _provider(core: Core, kind: str, *, cloud_in_local: bool = False):
    """Liefert (Anbieter-ID, Provider) oder wirft eine verständliche Meldung.

    ``cloud_in_local``: Telegram-Sprachnachrichten dürfen auch im Lokal-Modus über die API (Voxtral von Mistral)
    abgehört werden, wenn die Einstellung ``telegram_stt_cloud`` an ist – nur die Aufnahme geht hinaus, das Gespräch
    selbst führt weiter das lokale Modell."""
    pid = core.get(f"{kind}_provider")
    what = "Spracherkennung" if kind == "stt" else "Sprachausgabe"
    if pid == "aus":
        raise VoiceError(f"Die {what} ist ausgeschaltet (Einstellungen → Sprache).")
    if pid not in ("mistral", "openai"):
        raise VoiceError(f"Für die {what} ist kein Anbieter gewählt.")
    from .llm import local_mode

    cloud = False
    if local_mode(core):  # Aufnahmen und Antworten gingen an den Cloud-Anbieter
        if not (cloud_in_local and kind == "stt" and core.get_bool("telegram_stt_cloud")):
            raise VoiceError(f"Im Lokal-Modus ist die {what} aus – sie liefe über einen Cloud-Anbieter. Im "
                             "Standard-Modus geht sie wieder.")
        cloud = True
    # raw: im Lokal-Modus würde get_provider sonst auf das lokale Modell umleiten (das kann nicht zuhören)
    provider = get_provider(core, pid, raw=cloud)
    if not provider.configured:
        raise VoiceError(f"Für die {what} fehlt der API-Key von {provider.label}. Ein Administrator kann ihn "
                         "unter Einstellungen → Schlüssel & Zugänge eintragen.")
    return pid, provider


def speaks_locally(core: Core) -> bool:
    """Piper reads aloud: chosen in the settings, or the local mode is on (no cloud then) and the voice is there."""
    from .llm import local_mode

    pid = core.get("tts_provider")
    return pid == "lokal" or (pid != "aus" and local_mode(core) and local_voice(core).ready())


def _local_status(core: Core) -> dict:
    service = local_voice(core)
    if service.ready():
        return {"tts": True, "tts_label": "Piper", "tts_model": VOICES[service.chosen()][0], "tts_local": True}
    return {"tts": False, "tts_local": True, "tts_error": "Die lokale Stimme wird gerade auf dieses Gerät geladen." if service.loading() else
            "Die lokale Stimme ist auf diesem Gerät noch nicht geladen (Einstellungen → Sprache)."}


async def _speak_locally(core: Core, text: str, fmt: str) -> tuple[bytes, str]:
    try:
        audio = await local_voice(core).speak(text)
    except LocalVoiceError as exc:
        raise VoiceError(str(exc)) from exc
    if fmt == "wav" or not ffmpeg():
        return audio, OUTPUT_MIME["wav"]
    return await asyncio.to_thread(_from_wav, audio, fmt)


def _from_wav(audio: bytes, fmt: str) -> tuple[bytes, str]:
    codec = {"opus": ["-c:a", "libopus", "-b:a", "32k", "-f", "ogg"]}.get(fmt, ["-c:a", "libmp3lame", "-b:a", "64k", "-f", "mp3"])
    try:
        done = subprocess.run([ffmpeg() or "ffmpeg", "-nostdin", "-hide_banner", "-loglevel", "error", "-i", "pipe:0", *codec, "pipe:1"],
                              input=audio, capture_output=True, timeout=120, check=False)
    except subprocess.TimeoutExpired as exc:
        raise VoiceError("Die Umwandlung der Stimme hat zu lange gedauert.") from exc
    if done.returncode or not done.stdout:
        raise VoiceError("Die Stimme ließ sich nicht umwandeln.")
    return done.stdout, OUTPUT_MIME["opus" if fmt == "opus" else "mp3"]


def status(core: Core) -> dict:
    """Was im Moment möglich ist – für die Oberfläche und Telegram."""
    out: dict = {"enabled": core.get_bool("voice_enabled"), "ffmpeg": ffmpeg() is not None}
    for kind in ("stt", "tts"):
        if kind == "tts" and speaks_locally(core):
            out.update(_local_status(core))
            continue
        try:
            pid, provider = _provider(core, kind)
            out[kind] = True
            out[f"{kind}_label"] = provider.label
            out[f"{kind}_model"] = _model(core, kind, pid)
        except VoiceError as exc:
            out[kind] = False
            out[f"{kind}_error"] = str(exc)
    # Telegram-Sprachnachrichten: im Lokal-Modus trotzdem über die API, wenn erlaubt (telegram_stt_cloud)
    try:
        _provider(core, "stt", cloud_in_local=True)
        out["telegram_stt"] = True
    except VoiceError as exc:
        out["telegram_stt"] = False
        out["telegram_stt_error"] = str(exc)
    out["voice"] = core.get("tts_voice")
    voice_pid, voice_model = reasoning_model(core)
    out["reasoning_model"] = voice_model if voice_pid else ""
    out["conversation"] = out["enabled"] and out["stt"]
    return out


def _model(core: Core, kind: str, pid: str) -> str:
    model = core.get(f"{kind}_model").strip()
    if pid == "openai" and (not model or model.startswith("voxtral")):
        return OPENAI_STT_MODEL if kind == "stt" else OPENAI_TTS_MODEL
    return model or ("voxtral-mini-latest" if kind == "stt" else "voxtral-mini-tts-3-0")


def reasoning_model(core: Core) -> tuple[str | None, str]:
    """Das Denkmodell für Gespräche per Sprache – leer, wenn das im Chat gewählte Modell gelten soll."""
    model = core.get("voice_model").strip()
    pid = core.get("voice_provider")
    if not model or pid in ("", "chat") or core.get("llm_provider") == "demo" or core.get("ai_mode") == "lokal":
        return None, ""
    try:
        if not get_provider(core, pid).configured:
            return None, ""
    except Exception:  # noqa: BLE001 – unbekannter Anbieter: einfach das Chat-Modell nehmen
        return None, ""
    return pid, model


def _model_error(response: httpx.Response) -> bool:
    if response.status_code not in (400, 404, 422):
        return False
    text = response.text.lower()
    return "model" in text and any(word in text for word in ("not found", "invalid", "unknown", "does not exist",
                                                              "not available", "no access"))


async def transcribe(core: Core, name: str, data: bytes, language: str | None = None, *,
                     cloud_in_local: bool = False) -> Transcript:
    """Sprache → Text mit Voxtral (oder OpenAI). ``cloud_in_local``: siehe ``_provider`` (Telegram)."""
    pid, provider = _provider(core, "stt", cloud_in_local=cloud_in_local)
    filename, payload, mime = await asyncio.to_thread(prepare, name, data)
    model = _model(core, "stt", pid)
    language = (language if language is not None else core.get("stt_language")).strip().lower()
    headers = {"Authorization": f"Bearer {provider.api_key}"}
    for attempt in range(2):
        form = {"model": model}
        if language and language != "auto":
            form["language"] = language
        try:
            async with provider.client(600) as client:
                response = await client.post(f"{provider.base_url}/audio/transcriptions", headers=headers,
                                             data=form, files={"file": (filename, payload, mime)})
        except httpx.HTTPError as exc:
            raise VoiceError(f"{provider.label} ist nicht erreichbar ({exc.__class__.__name__}).") from exc
        if attempt == 0 and pid == "mistral" and model in STT_FALLBACK and _model_error(response):
            model = STT_FALLBACK[model]
            continue
        break
    if response.status_code >= 400:
        raise VoiceError(str(http_error(f"Spracherkennung ({provider.label})", response)))
    body = response.json()
    usage = body.get("usage") or {}
    text = (body.get("text") or "").strip()
    return Transcript(text=text, language=body.get("language") or "", model=body.get("model") or model,
                      seconds=usage.get("prompt_audio_seconds") or body.get("duration"))


async def synthesize(core: Core, text: str, fmt: str = "mp3") -> tuple[bytes, str]:
    """Text → Sprache mit Voxtral TTS (oder OpenAI). Liefert (Audio, MIME-Typ)."""
    text = text.strip()[:MAX_SPEECH_CHARS]
    if not text:
        raise VoiceError("Es gibt nichts vorzulesen.")
    fmt = fmt if fmt in OUTPUT_MIME else "mp3"
    if speaks_locally(core):
        return await _speak_locally(core, text, fmt)
    pid, provider = _provider(core, "tts")
    model = _model(core, "tts", pid)
    voice = core.get("tts_voice").strip()
    headers = {"Authorization": f"Bearer {provider.api_key}", "Content-Type": "application/json"}
    for attempt in range(2):
        if pid == "mistral":
            payload = {"model": model, "input": text, "response_format": fmt}
            if voice:
                payload["voice_id"] = voice
        else:
            payload = {"model": model, "input": text, "response_format": fmt,
                       "voice": voice if voice and not voice.startswith(("voice_", "gb_", "en_", "fr_")) else "alloy"}
        try:
            async with provider.client(180) as client:
                response = await client.post(f"{provider.base_url}/audio/speech", headers=headers, json=payload)
        except httpx.HTTPError as exc:
            raise VoiceError(f"{provider.label} ist nicht erreichbar ({exc.__class__.__name__}).") from exc
        if attempt == 0 and pid == "mistral" and model in TTS_FALLBACK and _model_error(response):
            model = TTS_FALLBACK[model]
            continue
        break
    if response.status_code >= 400:
        raise VoiceError(str(http_error(f"Sprachausgabe ({provider.label})", response)))
    if response.headers.get("content-type", "").startswith("audio/"):
        audio = response.content  # OpenAI liefert die Datei direkt
    else:
        try:
            audio = base64.b64decode(response.json().get("audio_data") or "")
        except (ValueError, TypeError) as exc:
            raise VoiceError("Die Sprachausgabe lieferte keine Audiodaten.") from exc
    if not audio:
        raise VoiceError("Die Sprachausgabe lieferte keine Audiodaten.")
    return audio, OUTPUT_MIME[fmt]


async def list_voices(core: Core) -> list[dict]:
    """Stimmen des Mistral-Kontos (Voreinstellungen und eigene) – ohne Verbindung die bekannte Liste."""
    presets = [{"id": vid, "name": name, "language": lang, "gender": gender, "type": "preset"}
               for vid, name, lang, gender in PRESET_VOICES]
    try:
        pid, provider = _provider(core, "tts")
    except VoiceError:
        return presets
    if pid != "mistral":
        return [{"id": v, "name": v.capitalize(), "language": "mehrsprachig", "gender": "", "type": "preset"}
                for v in ("alloy", "ash", "coral", "echo", "fable", "nova", "onyx", "sage", "shimmer")]
    try:
        async with provider.client(20) as client:
            response = await client.get(f"{provider.base_url.removesuffix('/v1')}/v2/audio/voices",
                                        headers={"Authorization": f"Bearer {provider.api_key}"},
                                        params={"page_size": 100})
        if response.status_code >= 400:
            return presets
        items = response.json().get("data") or []
    except (httpx.HTTPError, ValueError):
        return presets
    known = {p["id"]: p for p in presets}
    out = []
    for item in items:
        vid = item.get("id") or item.get("slug")
        if not vid:
            continue
        base = known.get(vid, {})
        langs = item.get("languages") or []
        out.append({"id": vid, "name": item.get("name") or base.get("name") or vid,
                    "language": base.get("language") or ", ".join(langs), "gender": item.get("gender") or "",
                    "type": item.get("type") or "custom"})
    return out or presets


# --- Text zum Vorlesen ----------------------------------------------------------
_EMOJI = re.compile("[\U0001F300-\U0001FAFF\U00002600-\U000027BF\U0001F000-\U0001F2FF️‍]")


def speakable(markdown: str) -> str:
    """Macht aus einer Markdown-Antwort gesprochenen Text: ohne Quellenmarken, Tabellen, Code und Links."""
    text = markdown.replace("\r\n", "\n")
    text = re.sub(r"```.*?```", " (Den Code finden Sie im Chat.) ", text, flags=re.S)
    lines = []
    table = False
    for line in text.split("\n"):
        if re.match(r"^\s*\|.*\|\s*$", line):
            if not table:
                lines.append("(Die Tabelle finden Sie im Chat.)")
            table = True
            continue
        table = False
        line = re.sub(r"^\s{0,3}#{1,6}\s*", "", line)               # Überschriften
        line = re.sub(r"^\s*(?:[-*•+]|\d+[.)])\s+", "", line)       # Aufzählungen
        line = re.sub(r"^\s*>\s?", "", line)                         # Zitate
        if re.match(r"^\s*([-*_]\s*){3,}$", line):                  # Trennlinien
            continue
        lines.append(line)
    text = "\n".join(lines)
    text = re.sub(r"!\[[^\]]*\]\([^)]*\)", "", text)                 # Bilder
    text = re.sub(r"\[([^\]]+)\]\((?:[^)]*)\)", r"\1", text)         # Links → Linktext
    text = re.sub(r"(?:\[\d{1,3}\])+", "", text)                      # Quellenmarken [1][2]
    text = re.sub(r"https?://\S+", "(Link im Chat)", text)
    text = re.sub(r"`([^`]*)`", r"\1", text)
    text = re.sub(r"(\*\*|__|\*|_|~~)(?=\S)(.+?)(?<=\S)\1", r"\2", text)
    text = _EMOJI.sub("", text)
    text = re.sub(r"[ \t]+", " ", text)
    text = re.sub(r" +([.,;:!?])", r"\1", text)
    paragraphs = [p.strip() for p in re.split(r"\n\s*\n", text) if p.strip()]
    # Zeilen eines Absatzes (z. B. frühere Aufzählungspunkte) als eigene Sätze lesen
    out = []
    for p in paragraphs:
        parts = [s.strip() for s in p.split("\n") if s.strip()]
        out.append(" ".join(s if s[-1] in ".!?:;…)" else s + "." for s in parts))
    return "\n\n".join(out).strip()


def speech_parts(markdown: str, first: int = 220, rest: int = 700, limit: int = MAX_SPEECH_CHARS) -> list[str]:
    """Teilt den Vorlesetext in Stücke: ein kurzes erstes (schneller Start), dann größere – immer an Satzgrenzen."""
    text = speakable(markdown)
    if len(text) > limit:
        cut = text[:limit]
        end = max(cut.rfind(". "), cut.rfind("! "), cut.rfind("? "), cut.rfind("\n"))
        text = (cut[:end + 1] if end > limit // 2 else cut).rstrip() + " Den Rest finden Sie im Chat."
    sentences = [s.strip() for s in re.split(r"(?<=[.!?…:])\s+|\n+", text) if s.strip()]
    parts: list[str] = []
    current = ""
    for sentence in sentences:
        size = first if not parts else rest
        if current and len(current) + 1 + len(sentence) > size:
            parts.append(current)
            current = sentence
        else:
            current = f"{current} {sentence}".strip()
    if current:
        parts.append(current)
    return parts
