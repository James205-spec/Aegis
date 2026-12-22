"""Starts Ægis for the browser test of the citation check (e2e/belege.mjs).

The invented company of the measured test set is one knowledge base. The Mistral API is simulated: it searches, answers with
two mistakes in it (one invented amount, one statement the document does not make) and judges unclear sentences.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import httpx
import uvicorn

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from aegis.app import create_app  # noqa: E402
from aegis.config import Config  # noqa: E402
from aegis.rag import messset  # noqa: E402

DOCS = ("Mietvertrag Hafenstraße.md", "Mietvertrag Lindenallee.md", "Garantie und Rückgabe.md", "Warranty terms.md")
VERDICTS = {  # part of the sentence → what the model says when it reads the source again
    "zusammen": ("ja", ""), "Untervermiet": ("nein", "Zur Untervermietung steht dort nichts"),
    "international": ("ja", ""), "Kaltmiete": ("ja", ""), "Vertrag": ("ja", ""), "Kaution": ("nein", "dort steht ein anderer Betrag"),
}


def answer(sources: dict[str, int]) -> str:
    rent = sources.get("Mietvertrag Hafenstraße.md", 1)
    return ("**Büro Hafenstraße im Überblick**\n\n"
            f"- Die Kaltmiete beträgt 6.400 Euro im Monat [{rent}].\n"
            f"- Mit den Nebenkosten sind das zusammen 7.550 Euro [{rent}].\n"
            f"- Die Kaution beträgt 24.000 Euro [{rent}].\n"
            f"- Eine Untervermietung an Partnerfirmen ist möglich [{rent}].\n")


class Mistral:
    def __call__(self, request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content or b"{}")
        messages = body.get("messages") or []
        last = messages[-1]
        if messages[0]["content"].startswith("Du prüfst Belege."):
            rows = []
            for line in last["content"].splitlines():
                if line.startswith("Satz "):
                    verdict, why = next((v for k, v in VERDICTS.items() if k in line), ("ja", ""))
                    rows.append({"satz": int(line.split()[1]), "belegt": verdict, "grund": why})
            delta: dict = {"content": json.dumps({"urteile": rows}, ensure_ascii=False)}
        elif last["role"] == "user":
            delta = {"tool_calls": [{"id": "Ab3dE9xYz", "function": {
                "name": "search_knowledge", "arguments": json.dumps({"query": "Mietvertrag Hafenstraße Kaltmiete"})}}]}
        else:
            hits = json.loads(last["content"].split(" …(gekürzt)")[0])["treffer"]
            delta = {"content": answer({h["dokument"]: h["quelle"] for h in reversed(hits)})}
        chunk = {"choices": [{"delta": delta, "message": delta}], "usage": {"prompt_tokens": 900, "completion_tokens": 80}}
        if body.get("stream"):
            return httpx.Response(200, content=f"data: {json.dumps(chunk)}\n\ndata: [DONE]\n\n".encode(),
                                  headers={"content-type": "text/event-stream"})
        return httpx.Response(200, json=chunk)


def main() -> None:
    config = Config.from_env()
    app = create_app(config)
    core = app.state.core
    core.http_transport = httpx.MockTransport(Mistral())

    @app.post("/test/daten")
    async def daten():  # only in the test
        for key, value in {"embed_provider": "lokal", "embed_model": "hash-384", "llm_provider": "mistral",
                           "llm_model": "mistral-large-latest", "mistral_api_key": "test", "citation_check": "regeln"}.items():
            core.set(key, value)
        kb_id = core.kb.create("Verträge", "", ["admin", "manager", "mitarbeiter"], None, indexing="api")["id"]
        for title in DOCS:
            core.kb.schedule(kb_id, core.kb.add_document(kb_id, title, "text/plain", messset.DOCUMENTS[title].encode(), None))
        await core.kb.wait_idle()
        return {"kb": kb_id}

    app.router.routes.insert(0, app.router.routes.pop())  # before the web app, which would catch the address
    uvicorn.run(app, host=config.host, port=config.port, log_level="warning")


if __name__ == "__main__":
    main()
