"""Starts Ægis for the browser test of the knowledge search (e2e/wissenssuche.mjs).

The invented company of the measured test set (aegis/rag/messset.py) is loaded into three knowledge bases. Ollama is
simulated (tests/ollama_fake.py): Qwen 3 for chatting, Qwen3-Embedding and a reranker that can be downloaded.
"""
from __future__ import annotations

import json
import os
import sys
import tempfile
from pathlib import Path

import uvicorn

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

M3_PRO = {"os": "macos", "os_version": "macOS 15.4", "machine": "arm64", "hostname": "MacBook-Pro",
          "cpu": "Apple M3 Pro", "chip": "M3 Pro", "cores": 12, "ram_gb": 36.0, "apple_silicon": True,
          "unified_memory": True, "gpu_cores": 18, "bandwidth_gbs": 150.0, "disk_free_gb": 412.0,
          "gpus": [{"name": "Apple M3 Pro (18 GPU-Kerne)", "vendor": "apple", "vram_gb": 24.1}]}
fixture = Path(tempfile.mkdtemp(prefix="aegis-hw-")) / "hw.json"
fixture.write_text(json.dumps(M3_PRO))
os.environ["AEGIS_HARDWARE_FIXTURE"] = str(fixture)

from fastapi.responses import JSONResponse  # noqa: E402

from aegis.app import create_app  # noqa: E402
from aegis.config import Config  # noqa: E402
from aegis.rag import messen, messset  # noqa: E402
from tests.ollama_fake import FakeOllama  # noqa: E402


def main() -> None:
    config = Config.from_env()
    app = create_app(config)
    core = app.state.core
    fake = FakeOllama({"qwen3:8b": 5.2, "qwen3-embedding:0.6b": 0.64}, pull_delay=0.02)
    core.http_transport = fake.transport()

    @app.post("/test/daten")
    async def daten():  # only in the test: load the documents of the test set
        core.set("embed_provider", "lokal")
        core.set("embed_model", "hash-384")
        core.set("llm_provider", "demo")
        ids = {name: core.kb.create(name, "", ["admin", "manager", "mitarbeiter"], None, indexing="api")["id"]
               for name in messen.SPLIT}
        for title, text in messset.DOCUMENTS.items():
            kb_id = ids[next(kb for kb, starts in messen.SPLIT.items() if title.startswith(starts))]
            core.kb.schedule(kb_id, core.kb.add_document(kb_id, title, "text/plain", text.encode(), None))
        await core.kb.wait_idle()
        return ids

    @app.get("/test/ollama")
    def ollama(mag: str = ""):  # which passages the simulated reranker likes, and what it was asked
        if mag:
            fake.rerank_likes = mag
        return JSONResponse({"reranks": len(fake.reranks), "models": sorted(fake.models)})

    for _ in range(2):
        app.router.routes.insert(0, app.router.routes.pop())  # before the web app, which would catch the address
    uvicorn.run(app, host=config.host, port=config.port, log_level="warning")


if __name__ == "__main__":
    main()
