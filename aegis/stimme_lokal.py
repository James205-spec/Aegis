"""Local voice (nightly list A2): answers read aloud by Piper on this device, free and without the internet.

Piper is a program of its own (GPL-3.0) and not part of Ægis. ``install`` puts it into its own Python environment under
``$DATA/stimme`` on request, together with a voice from huggingface.co/rhasspy/piper-voices. Ægis talks to it only through its
command line: one line of text in, one WAV file out. The process stays for ten minutes after the last sentence, so only the
first one waits for the model to load. Phone and Telegram get their sound from the server they are connected to.

The choice of voice is synced between the devices, the files are not: a device that is asked to speak and has no voice yet
loads it by itself (``ensure``).
"""
from __future__ import annotations

import asyncio
import hashlib
import logging
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import TYPE_CHECKING, Any

import httpx

if TYPE_CHECKING:
    from .core import Core

log = logging.getLogger("aegis.stimme")

PIPER = "piper-tts==1.9.2"
VOICE_BASE = "https://huggingface.co/rhasspy/piper-voices/resolve/main"
# Only voices whose licence allows every use. id: (name, language, gender, path, licence)
VOICES: dict[str, tuple[str, str, str, str, str]] = {
    "de_DE-thorsten-medium": ("Thorsten", "de", "m", "de/de_DE/thorsten/medium", "CC0"),
    "de_DE-thorsten-high": ("Thorsten", "de", "m", "de/de_DE/thorsten/high", "CC0"),
    "de_DE-kerstin-low": ("Kerstin", "de", "w", "de/de_DE/kerstin/low", "CC0"),
    "en_GB-alba-medium": ("Alba", "en", "w", "en/en_GB/alba/medium", "CC BY 4.0"),
}
SIZES_MB = {"de_DE-thorsten-high": 114}  # the others are 63 MB
DEFAULT = "de_DE-thorsten-medium"
IDLE_SECONDS = 600
SENTENCE_TIMEOUT = 180
RETRY_AFTER = 600
_WROTE = re.compile(r"Wrote (.+\.wav)\s*$")
_ENGLISH = frozenset("the and is are you of to in that it for with this have not your will can what".split())
_GERMAN = frozenset("der die das und ist sind sie ich du nicht ein eine mit für auf zu den von es im wird".split())


class LocalVoiceError(Exception):
    """The text is meant for people."""


def clean_env(home: Path) -> dict[str, str]:
    """Nothing from the environment of Ægis reaches the other program – the master key can be in there."""
    keep = ("PATH", "SYSTEMROOT", "SystemRoot", "WINDIR", "TEMP", "TMP", "TMPDIR", "LANG", "HTTPS_PROXY", "https_proxy", "NO_PROXY",
            "no_proxy", "SSL_CERT_FILE", "PIP_CERT", "PIP_INDEX_URL")
    return {**{k: os.environ[k] for k in keep if k in os.environ}, "HOME": str(home), "USERPROFILE": str(home), "PYTHONUTF8": "1",
            "PYTHONUNBUFFERED": "1", "PIP_DISABLE_PIP_VERSION_CHECK": "1", "PIP_NO_INPUT": "1"}


def language_of(text: str) -> str:
    words = re.findall(r"[a-zäöüß]+", text.lower())[:200]
    english, german = sum(w in _ENGLISH for w in words), sum(w in _GERMAN for w in words)
    return "en" if english > german else "de"


class LocalVoice:
    def __init__(self, core: "Core"):
        self.core = core
        self.root = Path(core.config.data_dir) / "stimme"
        self.job: dict[str, Any] = {}
        self._task: asyncio.Task | None = None
        self._lock: asyncio.Lock | None = None
        self._loop: asyncio.AbstractEventLoop | None = None
        self._proc: asyncio.subprocess.Process | None = None
        self._speaks: tuple[str, float] | None = None
        self._out: Path | None = None
        self._idle: asyncio.TimerHandle | None = None

    # --- What is there ----------------------------------------------------------------------------------------------
    @property
    def python(self) -> Path:
        return self.root / "env" / ("Scripts/python.exe" if os.name == "nt" else "bin/python")

    def _model(self, voice: str) -> Path:
        return self.root / "voices" / f"{voice}.onnx"

    def has_program(self) -> bool:
        try:
            return self.python.exists() and (self.root / "programm").read_text().strip() == PIPER
        except OSError:
            return False

    def installed(self) -> list[str]:
        return [v for v in VOICES if self._model(v).exists() and self._model(v).with_suffix(".onnx.json").exists()]

    def chosen(self) -> str:
        voice = self.core.get("local_voice")
        return voice if voice in VOICES else DEFAULT

    def speed(self) -> float:
        try:
            return min(1.6, max(0.6, float(self.core.get("local_voice_speed") or 1)))
        except ValueError:
            return 1.0

    def ready(self) -> bool:
        return self.has_program() and self.chosen() in self.installed()

    def loading(self) -> bool:
        return self.job.get("state") == "laedt"

    def status(self) -> dict:
        here = self.installed()
        return {
            "bereit": self.ready(), "stimme": self.chosen(), "tempo": self.speed(), "auftrag": self.job or None,
            "stimmen": [{"id": vid, "name": name, "sprache": lang, "geschlecht": gender, "gut": vid.endswith("-high"), "lizenz": licence,
                         "mb": SIZES_MB.get(vid, 63), "da": vid in here} for vid, (name, lang, gender, _, licence) in VOICES.items()],
        }

    # --- Installing -------------------------------------------------------------------------------------------------
    def start_install(self, voice: str = "", user: dict | None = None) -> dict:
        voice = voice or self.chosen()
        if voice not in VOICES:
            raise LocalVoiceError("Diese Stimme gibt es nicht.")
        if self.loading():
            return self.job
        self.job = {"state": "laedt", "stimme": voice, "schritt": "programm", "prozent": None, "fehler": "", "am": time.time()}
        self._task = asyncio.create_task(self._install(voice), name="aegis-stimme")
        self.core.audit("stimme_laden", voice, user)
        return self.job

    def ensure(self) -> None:
        """Chosen on another device: load it here too, but not again and again after an error."""
        failed = self.job.get("state") == "fehler" and time.time() - self.job["am"] < RETRY_AFTER
        if not self.ready() and not self.loading() and not failed:
            self.start_install()

    async def _install(self, voice: str) -> None:
        try:
            self.root.mkdir(parents=True, exist_ok=True)
            if not self.has_program():
                await self._install_program()
            if voice not in self.installed():
                self.job.update(schritt="stimme", prozent=0)
                await self._download_voice(voice)
            self.job.update(schritt="probe", prozent=None)
            async with self._guard():
                await self._say("Test.", voice)
            self.job.update(state="fertig", am=time.time())
        except asyncio.CancelledError:
            self.job.update(state="fehler", fehler="Abgebrochen.", am=time.time())
            raise
        except (LocalVoiceError, OSError, httpx.HTTPError, ValueError) as exc:
            log.warning("Local voice: %s", exc)
            text = str(exc) if isinstance(exc, LocalVoiceError) else f"{type(exc).__name__}: {exc}"
            self.job.update(state="fehler", fehler=text[:300], am=time.time())

    async def _run(self, *cmd: str) -> tuple[int, str]:
        proc = await asyncio.create_subprocess_exec(*cmd, stdin=asyncio.subprocess.DEVNULL, stdout=asyncio.subprocess.PIPE,
                                                    stderr=asyncio.subprocess.STDOUT, env=clean_env(self.root), cwd=self.root, **_no_window())
        try:
            out, _ = await asyncio.wait_for(proc.communicate(), 900)
        except BaseException:
            _kill(proc)
            raise
        return proc.returncode or 0, out.decode(errors="replace").strip()

    async def _install_program(self) -> None:
        env = self.root / "env"
        await asyncio.to_thread(shutil.rmtree, env, True)  # half an installation, or an older version
        code, out = await self._run(sys.executable, "-m", "venv", str(env))
        if code:
            raise LocalVoiceError(f"Die Umgebung für die Stimme ließ sich nicht anlegen: {_last(out)}")
        code, out = await self._run(str(self.python), "-m", "pip", "install", "--only-binary=:all:", PIPER)
        if code:
            raise LocalVoiceError(f"Das Sprachprogramm Piper ließ sich nicht laden: {_last(out)}")
        (self.root / "programm").write_text(PIPER)

    async def _download_voice(self, voice: str) -> None:
        path = VOICES[voice][3]
        folder = self.root / "voices"
        folder.mkdir(exist_ok=True)
        async with httpx.AsyncClient(timeout=httpx.Timeout(30, read=120), transport=self.core.http_transport, follow_redirects=True) as http:
            index = await http.get(f"{VOICE_BASE}/voices.json")
            index.raise_for_status()
            files = (index.json().get(voice) or {}).get("files") or {}
            # The model comes last: a voice counts as installed only when it is complete
            for name in (f"{path}/{voice}.onnx.json", f"{path}/{voice}.onnx"):
                known = files.get(name)
                if not known:
                    raise LocalVoiceError("Diese Stimme wird nicht mehr angeboten.")
                part = folder / (Path(name).name + ".part")
                digest, got = hashlib.md5(usedforsecurity=False), 0
                async with http.stream("GET", f"{VOICE_BASE}/{name}") as response:
                    response.raise_for_status()
                    with part.open("wb") as target:
                        async for chunk in response.aiter_bytes(1 << 18):
                            target.write(chunk)
                            digest.update(chunk)
                            got += len(chunk)
                            if got > known["size_bytes"]:
                                break
                            if name.endswith(".onnx"):
                                self.job["prozent"] = int(got * 100 / known["size_bytes"])
                if got != known["size_bytes"] or digest.hexdigest() != known["md5_digest"]:
                    part.unlink(missing_ok=True)
                    raise LocalVoiceError("Der Download der Stimme ist beschädigt. Bitte noch einmal versuchen.")
                part.replace(folder / Path(name).name)

    async def remove(self) -> None:
        """Everything of the local voice away from this device (about 250 MB)."""
        if self.loading():
            raise LocalVoiceError("Die Stimme wird gerade geladen.")
        async with self._guard():
            await self._stop()
            await asyncio.to_thread(shutil.rmtree, self.root, True)
        self.job = {}

    # --- Speaking ---------------------------------------------------------------------------------------------------
    def _guard(self) -> asyncio.Lock:
        loop = asyncio.get_running_loop()
        if self._lock is None or self._loop is not loop:
            self._lock, self._loop, self._proc = asyncio.Lock(), loop, None
        return self._lock

    def voice_for(self, text: str) -> str:
        """The chosen voice, except for a text in the other language if a voice for it is installed."""
        chosen = self.chosen()
        lang = language_of(text)
        if VOICES[chosen][1] == lang:
            return chosen
        return next((v for v in self.installed() if VOICES[v][1] == lang), chosen)

    async def speak(self, text: str) -> bytes:
        """WAV."""
        if not self.ready():
            self.ensure()
            if self.loading():
                raise LocalVoiceError("Die lokale Stimme wird auf diesem Gerät gerade geladen. Bitte gleich noch einmal.")
            raise LocalVoiceError(f"Die lokale Stimme fehlt auf diesem Gerät. {self.job.get('fehler', '')}".strip())
        async with self._guard():
            return await self._say(text, self.voice_for(text))

    async def _start(self, voice: str) -> None:
        await self._stop()
        self._out = Path(tempfile.mkdtemp(prefix="aegis-stimme-"))
        self._proc = await asyncio.create_subprocess_exec(
            str(self.python), "-m", "piper", "-m", str(self._model(voice)), "-d", str(self._out), "--sentence-silence", "0.25",
            "--length-scale", f"{1 / self.speed():.3f}", stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.DEVNULL,
            stderr=asyncio.subprocess.PIPE, env=clean_env(self.root), cwd=self.root, **_no_window())
        self._speaks = (voice, self.speed())

    async def _say(self, text: str, voice: str) -> bytes:
        line = " ".join(text.split())  # one line = one file
        if self._proc is None or self._proc.returncode is not None or self._speaks != (voice, self.speed()):
            await self._start(voice)
        proc = self._proc
        assert proc and proc.stdin and proc.stderr
        last = ""
        try:
            proc.stdin.write(line.encode() + b"\n")
            await proc.stdin.drain()
            async with asyncio.timeout(SENTENCE_TIMEOUT):
                while raw := await proc.stderr.readline():
                    last = raw.decode(errors="replace").strip() or last
                    if match := _WROTE.search(last):
                        file = Path(match[1])
                        audio = await asyncio.to_thread(file.read_bytes)
                        file.unlink(missing_ok=True)
                        self._rest()
                        return audio
        except TimeoutError as exc:
            await self._stop()
            raise LocalVoiceError("Die lokale Stimme braucht auf diesem Gerät zu lange.") from exc
        except (OSError, ValueError) as exc:
            last = last or str(exc)
        except asyncio.CancelledError:  # the page was closed in the middle: the next sentence needs a clean start
            await self._stop()
            raise
        await self._stop()
        raise LocalVoiceError(f"Die lokale Stimme ist abgebrochen: {last[-200:] or 'ohne Meldung'}")

    def _rest(self) -> None:
        if self._idle:
            self._idle.cancel()
        loop = asyncio.get_running_loop()
        self._idle = loop.call_later(IDLE_SECONDS, lambda: loop.create_task(self._sleep()))

    async def _sleep(self) -> None:
        async with self._guard():
            await self._stop()

    async def _stop(self) -> None:
        proc, self._proc, self._speaks = self._proc, None, None
        if self._idle:
            self._idle.cancel()
            self._idle = None
        if proc and proc.returncode is None:
            _kill(proc)
            await proc.wait()
        if self._out:
            await asyncio.to_thread(shutil.rmtree, self._out, True)
            self._out = None

    async def close(self) -> None:
        if self._task and not self._task.done():
            self._task.cancel()
        await self._stop()


def _no_window() -> dict[str, int]:
    return {"creationflags": subprocess.CREATE_NO_WINDOW} if os.name == "nt" else {}  # type: ignore[attr-defined]


def _kill(proc: asyncio.subprocess.Process) -> None:
    try:
        proc.kill()
    except ProcessLookupError:
        pass


def _last(out: str) -> str:
    lines = [line for line in out.splitlines() if line.strip() and not line.startswith("[notice]")]
    return lines[-1][-200:] if lines else "keine Meldung"


def local_voice(core: "Core") -> LocalVoice:
    service = getattr(core, "_local_voice", None)
    if service is None:
        service = core._local_voice = LocalVoice(core)
    return service


def progress_items(core: "Core", user: dict) -> list[dict]:
    job = local_voice(core).job
    if user.get("role") != "admin" or job.get("state") != "laedt":
        return []
    step = {"programm": "Sprachprogramm wird geladen", "stimme": "Stimme wird geladen", "probe": "Probe"}[job["schritt"]]
    return [{"titel": f"Lokale Stimme {VOICES[job['stimme']][0]}", "prozent": job["prozent"], "stand": step, "link": "#/einstellungen?tab=sprache"}]
