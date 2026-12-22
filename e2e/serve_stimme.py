"""Ægis for the UI test "Local voice" (e2e/stimme.mjs). A stand-in with Piper's command line plays a quiet tone; loading the
program and the voice takes a few seconds. With AEGIS_TEST_PIPER=/folder (env/ and voices/) the real Piper speaks."""
from __future__ import annotations

import asyncio
import hashlib
import os
import sys
from pathlib import Path

import httpx
import uvicorn

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from aegis import stimme_lokal  # noqa: E402
from aegis.app import create_app  # noqa: E402
from aegis.config import Config  # noqa: E402

FAKE = f"""#!{sys.executable}
import math, os, struct, sys, wave
out = sys.argv[sys.argv.index("-d") + 1]
for n, line in enumerate(sys.stdin):
    path = os.path.join(out, f"{{n}}.wav")
    frames = b"".join(struct.pack("<h", int(300 * math.sin(i / 16))) for i in range(22050 * 2))
    with wave.open(path, "wb") as w:
        w.setnchannels(1); w.setsampwidth(2); w.setframerate(22050); w.writeframes(frames)
    print("INFO:__main__:Wrote " + path, file=sys.stderr, flush=True)
"""
files = {f"{stimme_lokal.VOICES[v][3]}/{v}{end}": (b"{}" if end.endswith("json") else os.urandom(4_000_000))
         for v in stimme_lokal.VOICES for end in (".onnx", ".onnx.json")}
index = {v: {"files": {n: {"size_bytes": len(d), "md5_digest": hashlib.md5(d).hexdigest()} for n, d in files.items() if f"/{v}." in n}}
         for v in stimme_lokal.VOICES}


class Slow(httpx.AsyncByteStream):
    def __init__(self, data: bytes):
        self.data = data

    async def __aiter__(self):
        for i in range(0, len(self.data), 400_000):
            await asyncio.sleep(0.25)
            yield self.data[i:i + 400_000]


def answer(request: httpx.Request) -> httpx.Response:
    name = str(request.url).removeprefix(stimme_lokal.VOICE_BASE + "/")
    if name == "voices.json":
        return httpx.Response(200, json=index)
    return httpx.Response(200, stream=Slow(files[name])) if name in files else httpx.Response(404)


app = create_app(Config.from_env())
core = app.state.core
core.http_transport = httpx.MockTransport(answer)
service = stimme_lokal.local_voice(core)


async def run(*cmd: str) -> tuple[int, str]:
    await asyncio.sleep(1.5)
    if "venv" in cmd:
        service.python.parent.mkdir(parents=True)
        service.python.write_text(FAKE)
        service.python.chmod(0o755)
    return 0, ""


service._run = run

if __name__ == "__main__":
    uvicorn.run(app, host="127.0.0.1", port=Config.from_env().port, log_level="warning")
