"""Starts Ægis for the browser test of the page "Suchqualität" (e2e/suchqualitaet.mjs).

The invented company of the measured test set is one knowledge base. The Mistral API is simulated: it writes the questions of
that set, and its embeddings have a fault that can be learned – every question leans towards the same few documents.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import httpx
import numpy as np
import uvicorn

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from aegis.app import create_app  # noqa: E402
from aegis.config import Config  # noqa: E402
from aegis.rag import messset  # noqa: E402

RNG = np.random.default_rng(3)
TITLES = list(messset.DOCUMENTS)
TOPIC = {title: vector / np.linalg.norm(vector) for title, vector in zip(TITLES, RNG.normal(size=(len(TITLES), 64)))}
LEAN = RNG.normal(size=64)
LEAN /= np.linalg.norm(LEAN)
CASES = {question: title for question, title, *_ in messset.QUESTIONS + messset.CHECK_QUESTIONS}


def vector(text: str) -> list[float]:
    if title := CASES.get(text):
        return (TOPIC[title] + 1.5 * LEAN).tolist()
    title = next((t for t, content in messset.DOCUMENTS.items() if content[:60] in text or text[:60] in content), "")
    if title:
        return (TOPIC[title] + (1.2 * LEAN if TITLES.index(title) < 6 else 0)).tolist()
    return LEAN.tolist()


def mistral(request: httpx.Request) -> httpx.Response:
    body = json.loads(request.content or b"{}")
    if request.url.path.endswith("/embeddings"):
        return httpx.Response(200, json={"data": [{"index": i, "embedding": vector(t)} for i, t in enumerate(body["input"])],
                                         "usage": {"prompt_tokens": 10}})
    title = body["messages"][-1]["content"].splitlines()[0].removeprefix("Dokument: ")
    text = json.dumps({"fragen": [q for q, t in CASES.items() if t == title]}, ensure_ascii=False)
    chunk = {"choices": [{"delta": {"content": text}, "message": {"content": text}}],
             "usage": {"prompt_tokens": 900, "completion_tokens": 80}}
    if body.get("stream"):
        return httpx.Response(200, content=f"data: {json.dumps(chunk)}\n\ndata: [DONE]\n\n".encode(),
                              headers={"content-type": "text/event-stream"})
    return httpx.Response(200, json=chunk)


def main() -> None:
    config = Config.from_env()
    app = create_app(config)
    core = app.state.core
    core.http_transport = httpx.MockTransport(mistral)

    @app.post("/test/daten")
    async def daten():  # only in the test
        for key, value in {"embed_provider": "mistral", "embed_model": "mistral-embed", "llm_provider": "mistral",
                           "llm_model": "mistral-large-latest", "mistral_api_key": "test"}.items():
            core.set(key, value)
        kb_id = core.kb.create("Nordlicht Handbuch", "Regeln, Verträge und Technik", ["admin", "manager", "mitarbeiter"], None,
                               indexing="api")["id"]
        for title, text in messset.DOCUMENTS.items():
            core.kb.schedule(kb_id, core.kb.add_document(kb_id, title, "text/plain", text.encode(), None))
        await core.kb.wait_idle()
        return {"kb": kb_id}

    app.router.routes.insert(0, app.router.routes.pop())  # before the web app, which would catch the address
    uvicorn.run(app, host=config.host, port=config.port, log_level="warning")


if __name__ == "__main__":
    main()
