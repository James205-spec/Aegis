"""Startet Ægis für den Oberflächentest des KI-Radars – alle Quellen sind nachgestellt (``tests/radar_fixtures.py``).

Der Test ändert die nachgestellte Welt über ``POST /e2e/radar`` (neues Modell, neuer Blogbeitrag …) und sieht dann
zu, wie das Radar es findet und meldet. Alle Modell- und Beitragsnamen sind erfunden („Demo“).
"""
from __future__ import annotations

import os
import sys
import time
from pathlib import Path

import httpx
import uvicorn

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from aegis import push  # noqa: E402
from aegis.app import create_app  # noqa: E402
from aegis.config import Config  # noqa: E402
from aegis.radar.catalog import DEFAULTS  # noqa: E402
from tests import radar_fixtures as fx  # noqa: E402

GEMINI_LOG = "https://ai.google.dev/gemini-api/docs/changelog"
ANTHROPIC_NEWS = "https://www.anthropic.com/news"
FEEDS = {d.target for d in DEFAULTS if d.kind == "feed"}
LINK_PAGES = {d.target for d in DEFAULTS if d.kind == "page" and d.config.get("mode") != "text"}
TEXT_PAGES = {d.target for d in DEFAULTS if d.kind == "page" and d.config.get("mode") == "text"}
HEADLINE = ("- OpenAI stellt GPT Demo 7 vor: größeres Kontextfenster, schnellere Antworten, ab heute in ChatGPT und der API.\n"
            "- Laut OpenAI liegt GPT Demo 7 bei Terminal-Bench 4.0 und Humanity's Last Exam vor den bisherigen Modellen.\n"
            "- Anthropic kündigt Claude Demo 5 an, zunächst für Entwickler über die API.\n"
            "- Google schaltet gemini-demo-3-flash für alle Entwickler frei; Mistral legt Devstral-Demo-2 auf Hugging Face.")
SHORT = {"gpt": "OpenAI stellt GPT Demo 7 vor: größeres Kontextfenster, schnellere Antworten, ab heute in der API.",
         "claude": "Anthropic kündigt Claude Demo 5 an – zunächst für Entwickler über die API.",
         "gemini": "Google schaltet gemini-demo-3-flash für alle Entwickler frei."}
if os.environ.get("AEGIS_E2E_ENGLISH"):  # the example report in docs/examples is written for an English reader
    HEADLINE = ("- OpenAI introduces GPT Demo 7: larger context window, faster answers, available today in ChatGPT and the API.\n"
                "- According to OpenAI, GPT Demo 7 is ahead of the previous models on Terminal-Bench 4.0 and Humanity's Last Exam.\n"
                "- Anthropic announces Claude Demo 5, first for developers via the API.\n"
                "- Google opens gemini-demo-3-flash to all developers; Mistral puts Devstral-Demo-2 on Hugging Face.")
    SHORT = {"gpt": "OpenAI introduces GPT Demo 7: larger context window, faster answers, available in the API today.",
             "claude": "Anthropic announces Claude Demo 5 – first for developers via the API.",
             "gemini": "Google opens gemini-demo-3-flash to all developers."}
# Blogbeiträge mit Vorschaubild (og:image) und Benchmark-Tabelle – daraus baut der Abendbericht seine Bilder und Vergleiche
ARTICLES = {
    "https://openai.com/news/introducing-gpt-demo-7": (
        "Introducing GPT Demo 7", "https://images.openai.com/demo/gpt-demo-7.png", (37, 99, 235),
        "<p>GPT Demo 7 is our most capable model yet, with a larger context window and faster responses.</p>"
        "<table><tr><th>Benchmark</th><th>GPT Demo 7</th><th>GPT Demo 6</th></tr>"
        "<tr><td>Terminal-Bench 4.0</td><td>71.0%</td><td>60.2%</td></tr>"
        "<tr><td>Humanity's Last Exam</td><td>69.4%</td><td>51.0%</td></tr>"
        "<tr><td>OSWorld 2.1</td><td>78.9%</td><td>70.3%</td></tr>"
        "<tr><td>Chartography</td><td>90.2%</td><td>84.0%</td></tr>"
        "<tr><td>SWE-bench Verified</td><td>84.2%</td><td>80.1%</td></tr></table>"),
    "https://www.anthropic.com/news/claude-demo-5": (
        "Introducing Claude Demo 5", "https://www.anthropic.com/images/demo/claude-demo-5.png", (204, 120, 92),
        "<p>Claude Demo 5 is available to developers in the API starting today.</p>"),
}


class Stage:
    """Die nachgestellte Welt plus alles, was der Katalog sonst noch abfragt (leer, aber gültig)."""

    def __init__(self):
        self.world = fx.World()
        w = self.world
        w.x_users.update({"openaidevs": "1003", "claudeai": "1004", "googledeepmind": "1005", "googleai": "1006",
                          "mistralai": "1007", "xai": "1008", "deepseek_ai": "1010", "aiatmeta": "1011",
                          "huggingface": "1012"})
        w.instagram["googledeepmind"] = [{"id": "1790100", "caption": "Demo: A look inside the robotics lab.",
                                          "permalink": "https://www.instagram.com/p/DEMO9/",
                                          "timestamp": fx._iso(time.time() - 70 * 3600), "media_type": "IMAGE"}]
        w.fail["x.ai"] = 403  # eine Quelle mit Fehler – so sieht das in der Oberfläche aus
        for url, (title, image, color, body) in ARTICLES.items():
            w.pages[url] = fx.article(title, image, body)
            w.binary[image] = (fx.demo_image(color=color), "image/png")
        self.mistral = [{"id": "mistral-demo-large", "created": time.time() - 5 * 86400},
                        {"id": "mistral-demo-small", "created": time.time() - 30 * 86400}]

    def __call__(self, request: httpx.Request) -> httpx.Response:
        if push.allowed_endpoint(str(request.url)):
            return httpx.Response(201)
        host, path = request.url.host, request.url.path
        if host == "api.mistral.ai" and path == "/v1/models":
            return httpx.Response(200, json={"data": self.mistral})
        if host == "api.mistral.ai" and path == "/v1/chat/completions":
            text = request.content.decode()
            if "Stichpunkte" in text:  # „Das Wichtigste in Kürze“ im Abendbericht
                sentence = HEADLINE
            elif "Benchmark-Ergebnisse" in text:  # der Abendbericht liest Werte aus Beiträgen
                sentence = "[]"
            else:
                sentence = SHORT["gpt" if "GPT Demo 7" in text else "claude" if "Claude Demo 5" in text else "gemini"]
            import json

            chunk = json.dumps({"choices": [{"index": 0, "delta": {"role": "assistant", "content": sentence}}]})
            return httpx.Response(200, text=f"data: {chunk}\n\ndata: [DONE]\n\n",
                                  headers={"content-type": "text/event-stream"})
        response = self.world(request)
        if response.status_code != 404 or host in self.world.fail:
            return response
        url = f"https://{host}{path}"
        if url in FEEDS:
            return fx._xml(fx._rss([{"id": f"{url}#demo", "title": "Demo: Aus dem Archiv", "at": time.time() - 40 * 86400}]))
        if url in LINK_PAGES:
            base = path.rstrip("/")
            return httpx.Response(200, text=fx._news_page([(f"{base}/demo-{n}", f"Demo: Beitrag {n}") for n in (1, 2, 3)]))
        if url in TEXT_PAGES:
            return httpx.Response(200, text=fx._text_page("Changelog", [("Demo", [
                "Demo: Kleinere Verbesserungen an der Dokumentation und den Beispielen.",
                "Demo: Fehlerkorrekturen bei der Verarbeitung sehr langer Eingaben.",
                "Demo: Neue Region für die Stapelverarbeitung in Europa verfügbar."])]))
        return response

    def act(self, action: str) -> None:
        w = self.world
        if action == "launch":  # ein neues Modell geht live – erst in der Modell-Liste, dann überall
            w.new_model("openai/gpt-demo-7", "OpenAI: GPT Demo 7")
        elif action == "echo":
            w.post_feed("https://openai.com/news/rss.xml", "Introducing GPT Demo 7",
                        "Our most capable model yet: a larger context window, faster responses, available today in the API.",
                        "introducing-gpt-demo-7")
            w.post_x("openai", "Introducing GPT Demo 7 – rolling out today in ChatGPT and the API.")
            w.hf.setdefault("mistralai", []).insert(0, {"id": "mistralai/Devstral-Demo-2", "createdAt": fx._iso(time.time()),
                                                        "pipeline_tag": "text-generation", "likes": 12})
            fx.add_news(w, ANTHROPIC_NEWS, "/news/claude-demo-5", "Introducing Claude Demo 5")
            fx.add_changelog(w, GEMINI_LOG, "November 12", [
                "Demo: Released gemini-demo-3-flash, our fastest model, to all developers.",
                "Demo: Raised rate limits for the batch endpoint in every region."])
            w.trending.insert(0, fx._repo("demo-labs/voice-agent-kit", "Realtime voice agents with any LLM, fully local",
                                          1840, time.time() - 30 * 3600))
            w.releases["ollama/ollama"].insert(0, {
                "id": "tag:github.com,2008:Repository/1/v0.100.0", "title": "v0.100.0", "at": time.time(),
                "url": "https://github.com/ollama/ollama/releases/tag/v0.100.0",
                "text": "Adds support for new model families and faster downloads."})
            w.instagram["openai"].insert(0, {"id": "1790002", "caption": "Demo: Meet GPT Demo 7 – rolling out today.",
                                             "permalink": "https://www.instagram.com/p/DEMO2/",
                                             "timestamp": fx._iso(time.time()), "media_type": "VIDEO"})
            w.hn.insert(0, {"objectID": "4300", "title": "GPT Demo 7", "points": 950, "num_comments": 610,
                            "url": "https://openai.com/news/introducing-gpt-demo-7", "created_at_i": int(time.time())})
        else:
            raise ValueError(action)


def main() -> None:
    config = Config.from_env()
    app = create_app(config)
    stage = Stage()
    app.state.core.http_transport = httpx.MockTransport(stage)

    @app.post("/e2e/radar")
    async def control(body: dict):
        stage.act(body["action"])
        return {"ok": True}

    uvicorn.run(app, host=config.host, port=config.port, log_level="warning")


if __name__ == "__main__":
    main()
