"""Sprache: Voxtral hört zu (Transkription), ein Denkmodell antwortet, Voxtral TTS spricht. Mistral nachgestellt."""
from __future__ import annotations

import asyncio
import base64
import json
import shutil
import subprocess

import httpx
import pytest

from aegis import voice
from aegis.agent.runner import create_conversation, run_agent
from aegis.db import now
from aegis.security import hash_password

from .conftest import ask, make_user, EMPLOYEE, login_as, standalone_core
from .test_telegram import FakeTelegram, link, update

FAKE_MP3 = b"ID3\x03\x00\x00\x00\x00\x00\x00" + b"\xff\xfb\x90\x00" * 64
HAS_FFMPEG = shutil.which("ffmpeg") is not None


class FakeMistral:
    """Antwortet wie die Mistral-API auf Transkription, Sprachausgabe, Stimmen und Chat."""

    def __init__(self, transcript: str = "Wie viele Tage Urlaub habe ich?", fail_models: tuple[str, ...] = ()):
        self.transcript = transcript
        self.fail_models = fail_models
        self.calls: list[dict] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        assert request.headers["authorization"] == "Bearer mistral-test-key"
        path = request.url.path
        if path == "/v1/audio/transcriptions":
            body = request.read()
            model = body.split(b'name="model"\r\n\r\n')[1].split(b"\r\n")[0].decode()
            filename = body.split(b'filename="')[1].split(b'"')[0].decode()
            language = body.split(b'name="language"\r\n\r\n')[1].split(b"\r\n")[0].decode() \
                if b'name="language"' in body else ""
            self.calls.append({"kind": "stt", "model": model, "filename": filename, "language": language,
                               "size": len(body)})
            if model in self.fail_models:
                return httpx.Response(400, json={"message": f"Invalid model: {model} not found"})
            return httpx.Response(200, json={"model": model, "text": self.transcript, "language": "de",
                                             "segments": [], "usage": {"prompt_audio_seconds": 3.2}})
        if path == "/v1/audio/speech":
            payload = json.loads(request.content)
            self.calls.append({"kind": "tts", **payload})
            if payload["model"] in self.fail_models:
                return httpx.Response(404, json={"message": f"Model {payload['model']} does not exist"})
            return httpx.Response(200, json={"audio_data": base64.b64encode(FAKE_MP3).decode()})
        if path == "/v2/audio/voices":
            return httpx.Response(200, json={"data": [
                {"id": "voice_481", "name": "Heidi", "type": "preset", "languages": ["de"], "gender": "female"},
                {"id": "c0ffee", "name": "Firmenstimme", "type": "custom", "languages": ["de"], "gender": "male"},
            ], "next_page_token": None})
        if path == "/v1/chat/completions":
            payload = json.loads(request.content)
            self.calls.append({"kind": "chat", **payload})
            chunk = {"choices": [{"delta": {"content": [
                {"type": "thinking", "thinking": [{"type": "text", "text": "Ich prüfe den Urlaubsanspruch."}]},
                {"type": "text", "text": "Sie haben **30 Tage** Urlaub [1]."}]}}]}
            body = f"data: {json.dumps(chunk)}\n\ndata: [DONE]\n\n"
            return httpx.Response(200, text=body, headers={"content-type": "text/event-stream"})
        raise AssertionError(f"Unerwartete Anfrage: {request.method} {request.url}")


def sound(ext: str, seconds: float = 1.0, video: bool = False) -> bytes:
    """Erzeugt mit ffmpeg eine echte kleine Audio- oder Videodatei."""
    import tempfile
    from pathlib import Path

    with tempfile.TemporaryDirectory() as tmp:
        target = Path(tmp) / f"probe{ext}"
        args = ["ffmpeg", "-loglevel", "error", "-y", "-f", "lavfi", "-i", f"sine=frequency=440:duration={seconds}"]
        if video:
            args += ["-f", "lavfi", "-i", f"color=c=blue:s=64x64:d={seconds}", "-shortest"]
        subprocess.run([*args, str(target)], check=True, capture_output=True)
        return target.read_bytes()


@pytest.fixture
def mistral(core):
    fake = FakeMistral()
    core.http_transport = httpx.MockTransport(fake)
    core.set("mistral_api_key", "mistral-test-key")
    return fake


# --- Text zum Vorlesen -----------------------------------------------------------
def test_markdown_becomes_speakable_text():
    answer = ("## Ergebnis\n\nSie haben **30 Tage** Urlaub [1][2]. Details: [Handbuch](https://firma.de/hb) 🎉\n\n"
              "- Antrag zwei Wochen vorher\n- Resturlaub verfällt im März\n\n"
              "| Monat | Tage |\n|---|---|\n| Mai | 3 |\n\n```python\nprint(1)\n```\nMehr unter https://x.de/a")
    text = voice.speakable(answer)
    assert "[1]" not in text and "**" not in text and "|" not in text and "🎉" not in text
    assert "Sie haben 30 Tage Urlaub." in text and "Details: Handbuch" in text
    assert "Antrag zwei Wochen vorher." in text and "Resturlaub verfällt im März." in text
    assert "(Die Tabelle finden Sie im Chat.)" in text and "(Den Code finden Sie im Chat.)" in text
    assert "https://" not in text and "(Link im Chat)" in text
    assert not text.startswith("#")


def test_speech_is_split_at_sentences_with_a_short_first_part():
    answer = " ".join(f"Das ist Satz Nummer {i} mit ein paar Worten mehr." for i in range(1, 60))
    parts = voice.speech_parts(answer)
    assert len(parts) > 3
    assert len(parts[0]) <= 220 and all(len(p) <= 700 for p in parts)
    assert all(p.endswith(".") for p in parts)
    assert " ".join(parts).startswith("Das ist Satz Nummer 1 ")
    long = voice.speech_parts("Ein Satz. " * 2000)
    assert sum(len(p) for p in long) < voice.MAX_SPEECH_CHARS + 100
    assert long[-1].endswith("Den Rest finden Sie im Chat.")
    assert voice.speech_parts("") == []


# --- Formate ----------------------------------------------------------------------
def test_recognises_audio_formats_of_every_kind():
    for name in ("memo.m4a", "sprachnachricht.ogg", "diktat.wav", "telefon.amr", "iphone.caf", "alt.wma", "x.opus"):
        assert voice.is_audio(name) and voice.transcribable(name), name
    assert not voice.transcribable("bericht.pdf")
    assert voice.is_video("clip.mov")


def test_common_formats_go_to_voxtral_unchanged():
    name, data, mime = voice.prepare("aufnahme.webm", b"webm-daten")
    assert (name, data, mime) == ("aufnahme.webm", b"webm-daten", "audio/webm")
    assert voice.prepare("sprachnachricht.ogg", b"x")[2] == "audio/ogg"
    with pytest.raises(voice.VoiceError):
        voice.prepare("leer.mp3", b"")


@pytest.mark.skipif(not HAS_FFMPEG, reason="ffmpeg fehlt")
def test_rare_formats_and_video_soundtracks_are_converted_to_mp3():
    name, data, mime = voice.prepare("diktiergeraet.aiff", sound(".aiff"))
    assert name == "diktiergeraet.mp3" and mime == "audio/mpeg" and len(data) > 1000
    name, data, mime = voice.prepare("besprechung.mov", sound(".mov", video=True))
    assert name == "besprechung.mp3" and mime == "audio/mpeg" and len(data) > 1000
    with pytest.raises(voice.VoiceError, match="lesen|Tonspur"):
        voice.prepare("kaputt.aiff", b"kein audio")


# --- Anbieter ---------------------------------------------------------------------
def test_transcription_uses_voxtral(core, mistral):
    core.set("stt_language", "de")
    result = asyncio.run(voice.transcribe(core, "frage.webm", b"audio"))
    assert result.text == "Wie viele Tage Urlaub habe ich?" and result.seconds == 3.2
    call = mistral.calls[-1]
    assert call == {**call, "kind": "stt", "model": "voxtral-mini-latest", "filename": "frage.webm", "language": "de"}


def test_newest_transcription_model_falls_back_to_voxtral_mini(core, mistral):
    mistral.fail_models = ("voxtral-mini-transcribe-3-0",)
    core.set("stt_model", "voxtral-mini-transcribe-3-0")
    assert asyncio.run(voice.transcribe(core, "frage.mp3", b"audio")).text
    assert [c["model"] for c in mistral.calls] == ["voxtral-mini-transcribe-3-0", "voxtral-mini-latest"]


def test_speech_uses_voxtral_tts_with_the_german_voice(core, mistral):
    audio, mime = asyncio.run(voice.synthesize(core, "Guten Morgen!"))
    assert audio == FAKE_MP3 and mime == "audio/mpeg"
    call = mistral.calls[-1]
    assert call["model"] == "voxtral-mini-tts-3-0" and call["voice_id"] == "voice_481"
    assert call["input"] == "Guten Morgen!" and call["response_format"] == "mp3"


def test_speech_model_falls_back_when_account_lacks_voxtral_3(core, mistral):
    mistral.fail_models = ("voxtral-mini-tts-3-0",)
    asyncio.run(voice.synthesize(core, "Hallo", "opus"))
    assert [c["model"] for c in mistral.calls] == ["voxtral-mini-tts-3-0", "voxtral-mini-tts-2603"]
    assert mistral.calls[-1]["response_format"] == "opus"


def test_openai_works_as_alternative(core):
    seen = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append((request.url.path, request.read()))
        if request.url.path.endswith("/audio/speech"):
            return httpx.Response(200, content=b"OGGDATA", headers={"content-type": "audio/ogg"})
        return httpx.Response(200, json={"text": "Hallo aus OpenAI"})

    core.http_transport = httpx.MockTransport(handler)
    core.set("openai_api_key", "sk-test")
    core.set("stt_provider", "openai")
    core.set("tts_provider", "openai")
    assert asyncio.run(voice.transcribe(core, "a.mp3", b"x")).text == "Hallo aus OpenAI"
    assert asyncio.run(voice.synthesize(core, "Hallo", "opus")) == (b"OGGDATA", "audio/ogg")
    assert b"gpt-4o-mini-transcribe" in seen[0][1]
    speech = json.loads(seen[1][1])
    assert speech["model"] == "gpt-4o-mini-tts" and speech["voice"] == "alloy"


def test_clear_messages_without_key_or_when_switched_off(core):
    with pytest.raises(voice.VoiceError, match="API-Key von Mistral AI"):
        asyncio.run(voice.transcribe(core, "a.mp3", b"x"))
    core.set("tts_provider", "aus")
    with pytest.raises(voice.VoiceError, match="ausgeschaltet"):
        asyncio.run(voice.synthesize(core, "Hallo"))
    state = voice.status(core)
    assert state["stt"] is False and "API-Key" in state["stt_error"] and state["tts"] is False


def test_api_key_is_rejected_with_a_helpful_message(core):
    core.http_transport = httpx.MockTransport(lambda r: httpx.Response(401, json={"message": "Unauthorized"}))
    core.set("mistral_api_key", "falsch")
    with pytest.raises(voice.VoiceError, match="API-Key wurde abgelehnt"):
        asyncio.run(voice.transcribe(core, "a.mp3", b"x"))


# --- HTTP-Schnittstelle -----------------------------------------------------------
def test_voice_endpoints(admin, core, mistral):
    status = admin.get("/api/voice/status").json()
    assert status["stt"] and status["tts"] and status["stt_model"] == "voxtral-mini-latest"
    assert status["voice"] == "voice_481" and status["conversation"]

    response = admin.post("/api/voice/transcribe", files={"file": ("aufnahme.webm", b"webm-audio", "audio/webm")})
    assert response.status_code == 200, response.text
    assert response.json()["text"] == "Wie viele Tage Urlaub habe ich?"
    assert admin.post("/api/voice/transcribe", files={"file": ("bericht.pdf", b"%PDF", "application/pdf")}).status_code == 415

    parts = admin.post("/api/voice/script", json={"text": "## Hallo\n\nSie haben **30 Tage** [1]."}).json()["parts"]
    assert parts == ["Hallo. Sie haben 30 Tage."]
    speech = admin.post("/api/voice/speak", json={"text": "Sie haben **30 Tage** Urlaub [1]."})
    assert speech.status_code == 200 and speech.headers["content-type"] == "audio/mpeg"
    assert speech.content == FAKE_MP3
    assert mistral.calls[-1]["input"] == "Sie haben 30 Tage Urlaub."

    voices = admin.get("/api/voice/voices").json()
    assert {"id": "c0ffee", "name": "Firmenstimme"}.items() <= voices[1].items()
    # Nicht jeder darf die Stimmen des Firmenkontos sehen; Sprechen dürfen alle
    make_user(admin, EMPLOYEE)
    employee = login_as(admin.app, EMPLOYEE)
    assert employee.get("/api/voice/voices").status_code == 403
    assert employee.post("/api/voice/speak", json={"text": "Hallo"}).status_code == 200
    # Abschaltbar
    admin.put("/api/settings", json={"voice_enabled": False})
    assert employee.post("/api/voice/speak", json={"text": "Hallo"}).status_code == 403
    # Audiodaten erscheinen nicht im Protokoll, nur die Länge
    detail = core.db.val("SELECT detail FROM audit_log WHERE action = 'voice_transcribed'")
    assert detail == "3 s"


def test_audio_attachment_is_transcribed_in_chat(admin, core, mistral):
    mistral.transcript = "Bitte bis Freitag das Angebot an Polarstern schicken."
    response = admin.post("/api/attachments", files={"file": ("sprachmemo.m4a", b"m4a-audio", "audio/mp4")})
    assert response.status_code == 200, response.text
    assert response.json()["transcribed"] is True
    message, _ = ask(admin, "Was soll ich tun?", attachment_ids=[response.json()["id"]])
    stored = core.db.one("SELECT text FROM attachments")
    assert stored["text"].startswith("Transkript der Aufnahme (Voxtral, 3 s):")
    assert "Angebot an Polarstern" in stored["text"]


def test_voice_message_uses_the_reasoning_model(core, mistral):
    core.set("llm_provider", "mistral")
    core.set("embed_provider", "lokal")
    uid = core.db.x("INSERT INTO users(email, name, password_hash, role, created_at) VALUES(?,?,?,?,?)",
                    ("ada@firma.de", "Ada", hash_password("Sehr-Geheim-2026"), "admin", now()))
    user = core.user_by_id(uid)
    conv = create_conversation(core, uid)
    message = asyncio.run(run_agent(core, user, conv["id"], "Wie viele Tage Urlaub habe ich?", voice=True))
    chat = [c for c in mistral.calls if c["kind"] == "chat"][-1]
    assert chat["model"] == "magistral-medium-latest"
    assert "Gespräch per Sprache" in chat["messages"][0]["content"]
    assert message["content"] == "Sie haben **30 Tage** Urlaub [1]."  # ohne das Nachdenken
    assert message["meta"]["voice"] is True and message["meta"]["model"] == "magistral-medium-latest"
    question = core.db.one("SELECT meta FROM messages WHERE role = 'user'")
    assert json.loads(question["meta"])["voice"] is True
    # Ohne Sprache denkt das normale Chat-Modell
    asyncio.run(run_agent(core, user, conv["id"], "Und im nächsten Jahr?"))
    assert [c for c in mistral.calls if c["kind"] == "chat"][-1]["model"] == "ministral-14b-2512"  # Standard seit 0.56
    # „chat“: das im Chat gewählte Modell denkt auch im Gespräch
    core.set("voice_provider", "chat")
    asyncio.run(run_agent(core, user, conv["id"], "Danke!", voice=True))
    assert [c for c in mistral.calls if c["kind"] == "chat"][-1]["model"] == "ministral-14b-2512"


# --- Telegram ---------------------------------------------------------------------
@pytest.fixture
def telegram(config):
    fake_tg = FakeTelegram()
    fake_mistral = FakeMistral(transcript="Wie spät ist es?")
    voices: list[bytes] = []

    def route(request: httpx.Request) -> httpx.Response:
        if request.url.host == "api.mistral.ai":
            return fake_mistral(request)
        if request.url.path.endswith("/sendVoice"):
            voices.append(request.read())
            return httpx.Response(200, json={"ok": True, "result": {}})
        return fake_tg(request)

    core = standalone_core(config, httpx.MockTransport(route))
    core.db.x("INSERT INTO users(email, name, password_hash, role, created_at) VALUES(?,?,?,?,?)",
              ("max@firma.de", "Max", hash_password("Sehr-Geheim-2026"), "mitarbeiter", now()))
    for key, value in {"telegram_bot_token": "TEST-TOKEN", "telegram_enabled": "1", "llm_provider": "demo",
                       "embed_provider": "lokal", "embed_model": "hash-384",
                       "mistral_api_key": "mistral-test-key"}.items():
        core.set(key, value)
    link(core, "max@firma.de", 444)
    yield core, fake_tg, fake_mistral, voices
    core.close()


def test_telegram_voice_message_is_understood_and_answered_by_voice(telegram):
    core, fake_tg, fake_mistral, voices = telegram
    fake_tg.files["V1"] = b"OggS-sprachnachricht"

    async def scenario():
        await core.telegram.start(poll=False)
        await core.telegram.handle_update(update(chat_id=444, voice={"file_id": "V1", "duration": 3,
                                                                     "mime_type": "audio/ogg"}))

    asyncio.run(scenario())
    assert fake_tg.texts[0] == "🎙 „Wie spät ist es?“"
    stored = core.db.one("SELECT content, meta FROM messages WHERE role = 'user'")
    assert stored["content"] == "Wie spät ist es?" and json.loads(stored["meta"])["voice"] is True
    assert len(fake_tg.texts) == 2  # Bestätigung + Textantwort
    stt = next(c for c in fake_mistral.calls if c["kind"] == "stt")
    assert stt["filename"] == "sprachnachricht.ogg"
    tts = next(c for c in fake_mistral.calls if c["kind"] == "tts")
    assert tts["response_format"] == "opus" and tts["voice_id"] == "voice_481"
    assert len(voices) == 1 and b'filename="antwort.ogg"' in voices[0] and FAKE_MP3 in voices[0]


def test_telegram_voice_reply_can_be_switched_off(telegram):
    core, fake_tg, _, voices = telegram
    core.set("telegram_voice_reply", "0")
    fake_tg.files["V2"] = b"OggS"

    async def scenario():
        await core.telegram.start(poll=False)
        await core.telegram.handle_update(update(chat_id=444, voice={"file_id": "V2"}))

    asyncio.run(scenario())
    assert len(fake_tg.texts) == 2 and voices == []


def test_telegram_audio_file_is_transcribed_as_attachment(telegram):
    core, fake_tg, fake_mistral, voices = telegram
    fake_mistral.transcript = "Protokoll: Wir liefern am Montag."
    fake_tg.files["A1"] = b"ID3-audio"

    async def scenario():
        await core.telegram.start(poll=False)
        await core.telegram.handle_update(update("Fasse zusammen", chat_id=444,
                                                 document={"file_id": "A1", "file_name": "besprechung.mp3",
                                                           "mime_type": "audio/mpeg"}))

    asyncio.run(scenario())
    stored = core.db.one("SELECT text FROM attachments")
    assert "Transkript der Aufnahme (Voxtral):\nProtokoll: Wir liefern am Montag." in stored["text"]
    assert voices == []  # geschrieben gefragt → geschrieben geantwortet


def test_telegram_explains_when_listening_fails(telegram):
    core, fake_tg, _, _ = telegram
    core.set("mistral_api_key", "")
    fake_tg.files["V3"] = b"OggS"

    async def scenario():
        await core.telegram.start(poll=False)
        await core.telegram.handle_update(update(chat_id=444, voice={"file_id": "V3"}))

    asyncio.run(scenario())
    assert fake_tg.texts == ["Ich konnte die Sprachnachricht nicht abhören: Für die Spracherkennung fehlt der "
                             "API-Key von Mistral AI. Ein Administrator kann ihn unter Einstellungen → Schlüssel & "
                             "Zugänge eintragen."]
    assert core.db.val("SELECT count(*) FROM messages") == 0


# --- Lokal-Modus: Telegram-Sprachnachrichten trotzdem über die API (2026-11-22) -----------------------------
def test_local_mode_blocks_voice_except_telegram_transcription(core, mistral):
    core.set("ai_mode", "lokal")
    with pytest.raises(voice.VoiceError, match="Im Lokal-Modus ist die Spracherkennung aus"):
        asyncio.run(voice.transcribe(core, "frage.mp3", FAKE_MP3))
    result = asyncio.run(voice.transcribe(core, "frage.ogg", b"OggS", cloud_in_local=True))
    assert result.text == "Wie viele Tage Urlaub habe ich?"
    assert [c["kind"] for c in mistral.calls] == ["stt"]  # direkt an Voxtral, nicht ans lokale Modell umgeleitet
    with pytest.raises(voice.VoiceError, match="Sprachausgabe aus"):  # Antworttexte bleiben im Haus
        asyncio.run(voice.synthesize(core, "Hallo"))
    status = voice.status(core)
    assert status["stt"] is False and status["telegram_stt"] is True
    core.set("telegram_stt_cloud", "0")
    with pytest.raises(voice.VoiceError, match="Im Lokal-Modus"):
        asyncio.run(voice.transcribe(core, "frage.ogg", b"OggS", cloud_in_local=True))
    assert voice.status(core)["telegram_stt"] is False


def test_cloud_transcription_is_only_for_local_mode_exception(core, mistral):
    core.set("ai_mode", "standard")
    core.set("telegram_stt_cloud", "0")  # im API-Modus ohne Bedeutung
    assert asyncio.run(voice.transcribe(core, "frage.ogg", b"OggS")).text
    core.set("stt_provider", "aus")  # ausgeschaltet bleibt ausgeschaltet, auch für Telegram
    core.set("ai_mode", "lokal")
    with pytest.raises(voice.VoiceError, match="ausgeschaltet"):
        asyncio.run(voice.transcribe(core, "frage.ogg", b"OggS", cloud_in_local=True))


def test_telegram_voice_message_in_local_mode_is_transcribed_by_mistral(telegram):
    core, fake_tg, fake_mistral, voices = telegram
    core.set("ai_mode", "lokal")
    fake_tg.files["V4"] = b"OggS-sprachnachricht"

    async def scenario():
        await core.telegram.start(poll=False)
        await core.telegram.handle_update(update(chat_id=444, voice={"file_id": "V4", "mime_type": "audio/ogg"}))

    asyncio.run(scenario())
    assert fake_tg.texts[0] == "🎙 „Wie spät ist es?“"
    assert [c["kind"] for c in fake_mistral.calls] == ["stt"]  # nur die Aufnahme ging an Mistral
    stored = core.db.one("SELECT content FROM messages WHERE role = 'user'")
    assert stored["content"] == "Wie spät ist es?"
    assert len(fake_tg.texts) == 2 and voices == []  # Antwort als Text, keine Sprachausgabe aus der Cloud


def test_telegram_audio_file_in_local_mode_is_transcribed_too(telegram):
    core, fake_tg, fake_mistral, _ = telegram
    core.set("ai_mode", "lokal")
    fake_mistral.transcript = "Protokoll: Wir liefern am Montag."
    fake_tg.files["A2"] = b"ID3-audio"

    async def scenario():
        await core.telegram.start(poll=False)
        await core.telegram.handle_update(update("Fasse zusammen", chat_id=444,
                                                 document={"file_id": "A2", "file_name": "besprechung.mp3",
                                                           "mime_type": "audio/mpeg"}))

    asyncio.run(scenario())
    assert "Protokoll: Wir liefern am Montag." in core.db.one("SELECT text FROM attachments")["text"]


def test_telegram_in_local_mode_without_cloud_permission_explains(telegram):
    core, fake_tg, fake_mistral, _ = telegram
    core.set("ai_mode", "lokal")
    core.set("telegram_stt_cloud", "0")
    fake_tg.files["V5"] = b"OggS"

    async def scenario():
        await core.telegram.start(poll=False)
        await core.telegram.handle_update(update(chat_id=444, voice={"file_id": "V5"}))

    asyncio.run(scenario())
    assert fake_tg.texts[0].startswith("Ich konnte die Sprachnachricht nicht abhören: Im Lokal-Modus")
    assert fake_mistral.calls == []
