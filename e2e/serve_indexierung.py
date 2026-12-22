"""Startet Ægis für den Oberflächentest „Lokal oder per API indexieren“ (e2e/indexierung.mjs).

Nachgestellt: Ollama auf dem MacBook Pro M3 Pro (Qwen 3 8B zum Chatten, noch ohne Embedding-Modell) und die Mistral-API
(Chat und Embeddings). Die Mistral-Attrappe merkt sich alles, was hinausgeht – ``GET /test/cloud`` zeigt es dem Test.
"""
from __future__ import annotations

import json
import os
import sys
import tempfile
from pathlib import Path

import httpx
import uvicorn

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

M3_PRO = {"os": "macos", "os_version": "macOS 15.4", "machine": "arm64", "hostname": "Robins-MacBook-Pro",
          "cpu": "Apple M3 Pro", "chip": "M3 Pro", "cores": 12, "ram_gb": 36.0, "apple_silicon": True,
          "unified_memory": True, "gpu_cores": 18, "bandwidth_gbs": 150.0, "disk_free_gb": 412.0,
          "gpus": [{"name": "Apple M3 Pro (18 GPU-Kerne)", "vendor": "apple", "vram_gb": 24.1}]}

fixture = Path(tempfile.mkdtemp(prefix="aegis-hw-")) / "hw.json"
fixture.write_text(json.dumps(M3_PRO))
os.environ["AEGIS_HARDWARE_FIXTURE"] = str(fixture)

from fastapi.responses import JSONResponse  # noqa: E402

from aegis import push  # noqa: E402
from aegis.app import create_app  # noqa: E402
from aegis.config import Config  # noqa: E402
from tests.ollama_fake import FakeOllama  # noqa: E402

CLOUD: list[dict] = []


def _sse(text: str) -> httpx.Response:
    words = text.split(" ")
    chunks = [{"choices": [{"delta": {"content": word + (" " if i < len(words) - 1 else "")}}]}
              for i, word in enumerate(words)]
    chunks[-1]["usage"] = {"prompt_tokens": 820, "completion_tokens": 60}
    body = "".join(f"data: {json.dumps(c)}\n\n" for c in chunks) + "data: [DONE]\n\n"
    return httpx.Response(200, content=body.encode(), headers={"content-type": "text/event-stream"})


def internet(request: httpx.Request) -> httpx.Response:
    if push.allowed_endpoint(str(request.url)):
        return httpx.Response(201)
    if request.url.host == "api.mistral.ai":
        body = json.loads(request.content or b"{}")
        CLOUD.append({"path": request.url.path, "body": body})
        if request.url.path.endswith("/embeddings"):
            return httpx.Response(200, json={"data": [{"embedding": [0.1] * 16} for _ in body.get("input", [])]})
        return _sse("Gern! Hier ein Vorschlag:\n\n**Liebes Team,** danke für die starke Woche – genießt das "
                    "Wochenende und kommt gut erholt zurück. Viele Grüße, Robin")
    return httpx.Response(599, json={"error": "Im Test kein Internet"})


def main() -> None:
    config = Config.from_env()
    app = create_app(config)
    core = app.state.core
    fake = FakeOllama({"qwen3:8b": 5.2}, pull_delay=0.04)
    fake.chat_delay = float(os.environ.get("AEGIS_CHAT_DELAY", "0.2"))
    fake.web = internet
    core.http_transport = fake.transport()

    @app.get("/test/cloud")
    def cloud():  # nur im Test: was ging an Mistral, was an das lokale Embedding-Modell?
        return JSONResponse({"cloud": CLOUD, "embeds": [{"model": e["model"], "count": e["count"]} for e in fake.embeds]})

    app.router.routes.insert(0, app.router.routes.pop())  # vor die Oberfläche (sonst fängt sie die Adresse ab)
    uvicorn.run(app, host=config.host, port=config.port, log_level="warning")


if __name__ == "__main__":
    main()
