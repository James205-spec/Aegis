"""Ægis for the UI test "Guided first start" (e2e/einrichten.mjs): a fresh installation with a setup code, as deploy/docker.sh
makes it. Mistral answers for the key "demo-key-1234". POST /e2e/ollama makes Ollama answer; its download takes four seconds."""
from __future__ import annotations

import asyncio
import json
import os
import sys
from pathlib import Path

import httpx
import uvicorn

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
os.environ["AEGIS_SETUP_CODE"] = "KM4T-9XWE-RH2C"

from aegis.app import create_app  # noqa: E402
from aegis.config import Config  # noqa: E402
from aegis.localai import hardware  # noqa: E402

GB = 1024**3
world = {"ollama": False, "models": []}
hardware.cached = lambda core: {"os": "linux", "cpu": "Ryzen 7", "cores": 8, "ram_gb": 32, "gpu": "RTX 4070", "vram_gb": 12, "gpus": []}


class Pull(httpx.AsyncByteStream):
    async def __aiter__(self):
        for i in range(1, 21):
            await asyncio.sleep(0.2)
            yield json.dumps({"status": "pulling", "digest": "x", "completed": int(i / 20 * 9.3 * GB), "total": int(9.3 * GB)}).encode() + b"\n"
        world["models"].append(world["wanted"])
        yield b'{"status":"success"}\n'


def answer(request: httpx.Request) -> httpx.Response:
    path = request.url.path
    if request.url.port == 11434:
        if not world["ollama"]:
            raise httpx.ConnectError("refused", request=request)
        if path == "/api/version":
            return httpx.Response(200, json={"version": "0.12.0"})
        if path == "/api/tags":
            return httpx.Response(200, json={"models": [{"name": m, "size": 9 * GB, "details": {}, "digest": m} for m in world["models"]]})
        if path == "/api/ps":
            return httpx.Response(200, json={"models": []})
        if path == "/api/pull":
            world["wanted"] = json.loads(request.content).get("model") or json.loads(request.content).get("name")
            return httpx.Response(200, stream=Pull())
        return httpx.Response(200, json={})
    if request.headers.get("authorization") != "Bearer demo-key-1234":
        return httpx.Response(401, json={"message": "Unauthorized"})
    return httpx.Response(200, json={"data": [{"id": "ministral-14b-2512"}]})


app = create_app(Config.from_env())
app.state.core.http_transport = httpx.MockTransport(answer)


@app.post("/e2e/ollama")
async def start_ollama():
    world["ollama"] = True
    return {"ok": True}


if __name__ == "__main__":
    config = Config.from_env()
    uvicorn.run(app, host="127.0.0.1", port=config.port, log_level="warning")
