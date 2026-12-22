"""Local voice (aegis/stimme_lokal.py). A small stand-in speaks Piper's command line; the real one runs with

    AEGIS_TEST_PIPER=/folder/with/env-and-voices .venv/bin/python -m pytest tests/test_stimme_lokal.py -k real
"""
from __future__ import annotations

import asyncio
import hashlib
import io
import os
import shutil
import sys
import time
import wave
from pathlib import Path

import httpx
import pytest

from aegis import stimme_lokal, voice
from aegis.stimme_lokal import DEFAULT, PIPER, VOICE_BASE, LocalVoiceError, clean_env, language_of, local_voice
from tests.conftest import EMPLOYEE, login_as, make_user

pytestmark = pytest.mark.skipif(os.name == "nt", reason="the stand-in is a POSIX script")
ALBA = "en_GB-alba-medium"
FAKE = r'''#!{python}
import os, sys, time, wave
args = sys.argv
if "pip" in args or "venv" in args:
    sys.exit(0)
out, model = args[args.index("-d") + 1], args[args.index("-m", 3) + 1]
open(os.path.join({log!r}), "a").write(f"start {{os.path.basename(model)}} {{args[args.index('--length-scale') + 1]}} {{sorted(k for k in os.environ if 'KEY' in k)}}\n")
for n, line in enumerate(sys.stdin):
    if "crash" in line:
        print("ValueError: broken model", file=sys.stderr); sys.exit(1)
    path = os.path.join(out, f"{{n}}.wav")
    with wave.open(path, "wb") as w:
        w.setnchannels(1); w.setsampwidth(2); w.setframerate(22050); w.writeframes(b"\0\0" * 2205 * len(line.split()))
    open({log!r}, "a").write(line)
    print("INFO:__main__:Wrote " + path, file=sys.stderr, flush=True)
'''


@pytest.fixture
def piper(core, tmp_path):
    """The program and the German voice are there."""
    service = local_voice(core)
    service.python.parent.mkdir(parents=True)
    log = tmp_path / "piper.log"
    log.write_text("")
    service.python.write_text(FAKE.format(python=sys.executable, log=str(log)))
    service.python.chmod(0o755)
    (service.root / "programm").write_text(PIPER)
    put_voice(service, DEFAULT)
    service.log = log
    return service


def put_voice(service, name: str) -> None:
    (service.root / "voices").mkdir(exist_ok=True)
    (service.root / "voices" / f"{name}.onnx").write_bytes(b"model")
    (service.root / "voices" / f"{name}.onnx.json").write_text("{}")


def seconds(audio: bytes) -> float:
    with wave.open(io.BytesIO(audio)) as sound:
        return sound.getnframes() / sound.getframerate()


# --- Speaking -----------------------------------------------------------------------------------------------------------
def test_speaks_and_keeps_the_program_running(piper, monkeypatch):
    monkeypatch.setenv("AEGIS_MASTER_KEY", "secret")

    async def scenario():
        first = await piper.speak("Guten Morgen.\n\nDas ist der zweite Absatz.")
        second = await piper.speak("Noch ein Satz.")
        await piper.close()
        return first, second

    first, second = asyncio.run(scenario())
    assert seconds(first) == pytest.approx(0.7) and seconds(second) == pytest.approx(0.3)
    lines = piper.log.read_text().splitlines()
    assert lines == [f"start {DEFAULT}.onnx 1.000 []", "Guten Morgen. Das ist der zweite Absatz.", "Noch ein Satz."]  # started once, no keys


def test_speed_and_english_voice(piper, core):
    put_voice(piper, ALBA)
    core.set("local_voice_speed", "1.25")

    async def scenario():
        await piper.speak("Das ist ein deutscher Satz und er ist nicht lang.")
        await piper.speak("This is an English sentence and it is not long.")
        await piper.close()

    asyncio.run(scenario())
    starts = [line for line in piper.log.read_text().splitlines() if line.startswith("start")]
    assert starts == [f"start {DEFAULT}.onnx 0.800 []", f"start {ALBA}.onnx 0.800 []"]


def test_a_crash_is_reported_and_the_next_sentence_works(piper):
    async def scenario():
        with pytest.raises(LocalVoiceError, match="broken model"):
            await piper.speak("crash")
        audio = await piper.speak("Weiter geht es.")
        await piper.close()
        return audio

    assert seconds(asyncio.run(scenario())) > 0


def test_the_program_goes_to_sleep(piper, monkeypatch):
    monkeypatch.setattr(stimme_lokal, "IDLE_SECONDS", 0.05)

    async def scenario():
        await piper.speak("Kurz.")
        assert piper._proc is not None
        await asyncio.sleep(0.5)
        return piper._proc, piper._out

    assert asyncio.run(scenario()) == (None, None)


@pytest.mark.parametrize(("text", "lang"), [("Der Termin ist am Montag und du bist dabei.", "de"), ("The meeting is on Monday and you are in.", "en"), ("OK.", "de")])
def test_language_of_a_text(text, lang):
    assert language_of(text) == lang


def test_nothing_secret_reaches_the_other_program(monkeypatch, tmp_path):
    for name in ("AEGIS_MASTER_KEY", "AEGIS_SETUP_CODE", "CREDENTIALS_DIRECTORY", "OPENAI_API_KEY"):
        monkeypatch.setenv(name, "secret")
    assert "secret" not in clean_env(tmp_path).values()


# --- Together with the rest of Ægis -------------------------------------------------------------------------------------
def test_read_aloud_with_the_local_voice(admin, core, piper, monkeypatch):
    monkeypatch.setattr(voice, "ffmpeg", lambda: None)
    core.set("tts_provider", "lokal")
    state = admin.get("/api/voice/status").json()
    assert state["tts"] and state["tts_label"] == "Piper" and state["tts_model"] == "Thorsten"
    answer = admin.post("/api/voice/speak", json={"text": "**Hallo** Robin [1]"})
    assert answer.status_code == 200 and answer.headers["content-type"] == "audio/wav"
    assert "Hallo Robin" in piper.log.read_text()


@pytest.mark.skipif(not shutil.which("ffmpeg"), reason="needs ffmpeg")
def test_small_files_for_phone_and_telegram(piper, core):
    core.set("tts_provider", "lokal")

    async def scenario():
        out = [await voice.synthesize(core, "Guten Tag.", fmt) for fmt in ("mp3", "opus", "wav")]
        await piper.close()
        return out

    (mp3, mp3_type), (opus, opus_type), (wav, _) = asyncio.run(scenario())
    assert mp3_type == "audio/mpeg" and opus_type == "audio/ogg" and opus.startswith(b"OggS") and wav.startswith(b"RIFF")


def test_local_mode_speaks_without_the_cloud(core, piper):
    core.set("ai_mode", "lokal")
    core.set("local_model", "qwen3:8b")
    assert core.get("tts_provider") == "mistral"
    assert voice.status(core)["tts"] is True  # the voice is there, so it is used
    core.set("tts_provider", "aus")
    assert voice.status(core)["tts"] is False
    core.set("tts_provider", "mistral")
    (piper.root / "programm").unlink()
    assert "Lokal-Modus" in voice.status(core)["tts_error"]


def test_telegram_gets_a_file_without_ffmpeg(core, piper, monkeypatch):
    from aegis.telegram import TelegramBot

    monkeypatch.setattr(voice, "ffmpeg", lambda: None)
    core.set("tts_provider", "lokal")
    bot, sent = TelegramBot(core), []

    async def api(method, **params):
        sent.append((method, params.get("files")))

    monkeypatch.setattr(bot, "api", api)

    async def scenario():
        done = await bot.send_voice_reply(7, "Alles erledigt.")
        await piper.close()
        return done

    assert asyncio.run(scenario()) is True
    assert sent[-1][0] == "sendDocument" and sent[-1][1]["document"][0] == "antwort.wav"


def test_only_administrators_choose(admin, core):
    make_user(admin, EMPLOYEE)
    employee = login_as(admin.app, EMPLOYEE)
    assert employee.get("/api/voice/lokal").status_code == 403
    assert employee.post("/api/voice/lokal", json={"verwenden": True}).status_code == 403
    assert admin.post("/api/voice/lokal", json={"stimme": "../../etc/passwd"}).status_code == 422
    assert admin.post("/api/voice/lokal", json={"tempo": 9}).status_code == 422


def test_removing_switches_reading_aloud_off(admin, core, piper):
    core.set("tts_provider", "lokal")
    state = admin.post("/api/voice/lokal/entfernen").json()
    assert state["bereit"] is False and state["aktiv"] is False and core.get("tts_provider") == "aus"
    assert not piper.root.exists()


# --- Loading ------------------------------------------------------------------------------------------------------------
def shop(files: dict[str, bytes], index: dict | None = None) -> httpx.MockTransport:
    known = {name: {"size_bytes": len(data), "md5_digest": hashlib.md5(data).hexdigest()} for name, data in files.items()}

    def answer(request: httpx.Request) -> httpx.Response:
        name = str(request.url).removeprefix(VOICE_BASE + "/")
        if name == "voices.json":
            return httpx.Response(200, json=index if index is not None else {DEFAULT: {"files": known}})
        return httpx.Response(200, content=files[name]) if name in files else httpx.Response(404)

    return httpx.MockTransport(answer)


FILES = {f"de/de_DE/thorsten/medium/{DEFAULT}.onnx": b"m" * 700_000, f"de/de_DE/thorsten/medium/{DEFAULT}.onnx.json": b"{}"}


@pytest.fixture
def empty(piper, monkeypatch):
    """The program can be installed, the voice still has to be downloaded."""
    script = piper.python.read_text()
    shutil.rmtree(piper.root)

    async def run(*cmd):
        if "venv" in cmd:
            piper.python.parent.mkdir(parents=True)
            piper.python.write_text(script)
            piper.python.chmod(0o755)
        return 0, ""

    monkeypatch.setattr(piper, "_run", run)
    return piper


def finish(service) -> dict:
    async def scenario():
        service.start_install()
        await service._task
        await service.close()

    asyncio.run(scenario())
    return service.job


def test_loading_everything(empty, core):
    core.http_transport = shop(FILES)
    assert finish(empty)["state"] == "fertig" and empty.ready()
    assert "Test." in empty.log.read_text()  # it has really spoken once


def test_a_damaged_download_is_thrown_away(empty, core):
    good = {name: {"size_bytes": len(data), "md5_digest": hashlib.md5(data).hexdigest()} for name, data in FILES.items()}
    core.http_transport = shop({**FILES, f"de/de_DE/thorsten/medium/{DEFAULT}.onnx": b"x" * 700_000}, {DEFAULT: {"files": good}})
    job = finish(empty)
    assert job["state"] == "fehler" and "beschädigt" in job["fehler"]
    assert empty.installed() == [] and not list(empty.root.rglob("*.part"))
    assert empty.has_program()  # the next try only needs the voice


def test_a_device_without_the_voice_loads_it_when_asked_to_speak(empty, core):
    core.http_transport = shop(FILES)

    async def scenario():
        with pytest.raises(LocalVoiceError, match="gerade geladen"):
            await empty.speak("Hallo.")
        await empty._task
        audio = await empty.speak("Hallo.")
        await empty.close()
        return audio

    assert seconds(asyncio.run(scenario())) > 0


def test_after_an_error_it_does_not_try_all_the_time(empty, core):
    core.http_transport = shop({}, {})
    finish(empty)
    empty.ensure()
    assert empty.job["state"] == "fehler" and "nicht mehr angeboten" in empty.job["fehler"]
    empty.job["am"] = time.time() - stimme_lokal.RETRY_AFTER - 1

    async def scenario():
        empty.ensure()
        assert empty.loading()
        await empty._task

    asyncio.run(scenario())


def test_choosing_it_in_the_chat(admin, core, piper):
    from aegis.agent.betrieb_tools import voice_tool

    class Context:
        user = {"id": 1, "role": "admin", "name": "Ada", "email": "ada@firma.de"}

    Context.core = core
    answer = asyncio.run(voice_tool(Context, "verwenden", "thorsten", 3))
    assert answer["bereit"] and answer["wird_benutzt"] and answer["stimme"] == DEFAULT and answer["tempo"] == 1.6
    assert "Zur Wahl" in asyncio.run(voice_tool(Context, "verwenden", "Darth Vader"))["fehler"]


# --- The real program ---------------------------------------------------------------------------------------------------
@pytest.mark.skipif(not os.environ.get("AEGIS_TEST_PIPER"), reason="needs a real Piper (AEGIS_TEST_PIPER)")
def test_the_real_piper_speaks(core):
    source = Path(os.environ["AEGIS_TEST_PIPER"])
    service = local_voice(core)
    service.root.mkdir(parents=True)
    (service.root / "env").symlink_to(source / "env")
    (service.root / "voices").symlink_to(source / "voices")
    (service.root / "programm").write_text(PIPER)

    async def scenario():
        audio = await service.speak("Guten Morgen. Heute stehen drei Termine an, der erste beginnt um neun Uhr.")
        begun = time.monotonic()
        await service.speak("Der zweite Satz kommt schnell.")
        took = time.monotonic() - begun
        await service.close()
        return audio, took

    audio, took = asyncio.run(scenario())
    assert 3 < seconds(audio) < 9 and took < 3
