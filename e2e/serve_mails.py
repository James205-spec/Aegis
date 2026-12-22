"""Startet Ægis für den Oberflächentest „E-Mails überblicken und vorformulieren“ (e2e/mails-entwurf.mjs).

- API-Modus: ein nachgestelltes Mistral (api.mistral.ai) schreibt die Entwürfe (``tests.mail_fixtures.draft_answer``).
- Lokal-Modus: ein nachgestelltes Ollama mit Qwen 3 8B schreibt sie – und beantwortet im Chat „Antworte Anna …“ mit
  dem Werkzeug ``mail_entwurf`` und zeigt den Entwurf, den das Werkzeug zurückgibt.
- Sonst gibt es kein Internet.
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

from aegis.app import create_app  # noqa: E402
from aegis.config import Config  # noqa: E402
from tests.mail_fixtures import draft_answer  # noqa: E402
from tests.ollama_fake import FakeOllama  # noqa: E402


def mistral(request: httpx.Request) -> httpx.Response:
    if request.url.host == "api.mistral.ai" and request.url.path.endswith("/chat/completions"):
        body = json.loads(request.content)
        answer = draft_answer(body["messages"]) or json.dumps(
            {"art": "info", "zusammenfassung": "", "rechnung": None, "aufgaben": []})
        if body.get("stream"):
            chunk = {"choices": [{"index": 0, "delta": {"content": answer}}]}
            return httpx.Response(200, content=f"data: {json.dumps(chunk)}\n\ndata: [DONE]\n\n".encode(),
                                  headers={"Content-Type": "text/event-stream"})
        return httpx.Response(200, json={"choices": [{"index": 0, "message": {"role": "assistant", "content": answer}}],
                                         "usage": {"prompt_tokens": 900, "completion_tokens": 160}})
    if request.url.host == "api.mistral.ai" and request.url.path.endswith("/models"):
        return httpx.Response(200, json={"data": [{"id": "mistral-large-latest"}]})
    return httpx.Response(599, json={"error": "Im Test kein Internet"})


class MailOllama(FakeOllama):
    """Lokales Modell, das im Chat das Werkzeug für E-Mail-Entwürfe benutzt."""

    async def _chat(self, data: dict):
        messages = data.get("messages") or []
        names = {t["function"]["name"] for t in data.get("tools") or []}
        last = messages[-1] if messages else {}
        question = next((m.get("content") or "" for m in reversed(messages) if m["role"] == "user"), "")
        if last.get("role") == "user" and "mail_entwurf" in names and "Anna" in question:
            yield json.dumps({"message": {"role": "assistant", "content": "", "tool_calls": [{"function": {
                "name": "mail_entwurf", "arguments": {"mail": "Rückfrage zum Vertrag", "art": "antwort",
                                                      "anweisung": "Seite kommt bis 12.12. zurück", "ton": "foermlich"}}}]},
                "done": True, "prompt_eval_count": 800, "eval_count": 30}).encode() + b"\n"
            return
        if last.get("role") == "tool" and (last.get("tool_name") or last.get("name")) == "mail_entwurf":
            out = json.loads(last.get("content") or "{}")
            text = (f"Hier ist der Entwurf – **noch nicht gesendet**:\n\n**An:** {', '.join(out.get('an') or [])}  \n"
                    f"**Betreff:** {out.get('betreff', '')}\n\n> " + "  \n> ".join((out.get("text") or "").splitlines())
                    + f"\n\nGeschrieben von {out.get('geschrieben_von', '')}. [Prüfen und freigeben]({out.get('link', '')}) "
                    "– danach öffnen Sie die Mail im Mailprogramm und senden sie dort selbst.")
            yield json.dumps({"message": {"role": "assistant", "content": text}, "done": True,
                              "prompt_eval_count": 1200, "eval_count": 120}).encode() + b"\n"
            return
        async for chunk in super()._chat(data):
            yield chunk


def main() -> None:
    config = Config.from_env()
    app = create_app(config)
    core = app.state.core
    fake = MailOllama({"qwen3:8b": 5.2})
    fake.chat_delay = float(os.environ.get("AEGIS_CHAT_DELAY", "0.3"))
    fake.web = mistral
    core.http_transport = fake.transport()
    uvicorn.run(app, host=config.host, port=config.port, log_level="warning")


if __name__ == "__main__":
    main()
