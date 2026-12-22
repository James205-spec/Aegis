"""Startet Ægis für den Oberflächentest „Feintuning“ – Hardware, Ollama und die Feintuning-Werkzeuge sind nachgestellt.

- Hardware: wie ein MacBook Pro mit M3 Pro und 36 GB (``POST /e2e/finetune`` mit ``{"hardware": "pi"}`` stellt auf
  einen Raspberry Pi um, ``"mac"`` zurück).
- Werkzeuge: ``e2e/fake_mlx.py`` statt mlx-lm (meldet eine typische Lernkurve, rechnet nichts).
- Ollama: merkt sich, welche Modelle Ægis bereitstellt.
- Internet: eine nachgestellte Hilfe-Website unter ``https://hilfe.nordlicht.example`` (für „Aus dem Web“), alles
  andere antwortet mit 404 – der Test geht nie ins echte Internet.
"""
from __future__ import annotations

import json
import os
import time
import sys
from pathlib import Path

import httpx
import uvicorn

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
os.environ.setdefault("AEGIS_LLAMA_CPP", str(ROOT / "e2e" / "fake_llama_cpp"))  # simulated model files (T14)

from aegis.app import create_app  # noqa: E402
from aegis.config import Config  # noqa: E402

MAC = {"os": "Darwin", "machine": "arm64", "chip": "Apple M3 Pro", "apple_silicon": True, "cores": 12, "ram_gb": 36,
       "unified_memory": True, "gpus": [{"name": "Apple M3 Pro (18 Kerne)", "vendor": "Apple", "vram_gb": 27}],
       "vram_gb": 27, "bandwidth_gbs": 150, "disk_free_gb": 412, "name": "MacBook Pro von Robin"}
PI = {"os": "Linux", "machine": "aarch64", "chip": "Raspberry Pi 5 (Cortex-A76)", "apple_silicon": False, "cores": 4,
      "ram_gb": 8, "unified_memory": False, "gpus": [], "vram_gb": 0, "bandwidth_gbs": 17, "disk_free_gb": 96,
      "name": "Raspberry Pi"}


HELP = {
    "/robots.txt": "User-agent: *\nDisallow: /hilfe/intern/\n",
    "/hilfe/": """<html><head><title>Hilfe-Center – Nordlicht GmbH</title></head><body>
<nav><a href="/hilfe/vpn">VPN</a> <a href="/hilfe/drucker">Drucker</a> <a href="/hilfe/intern/admin">Intern</a>
<a href="/login">Anmelden</a> <a href="https://www.instagram.com/nordlicht">Instagram</a></nav><main><h1>Hilfe-Center</h1>
<details><summary>Wie verbinde ich mich mit dem VPN?</summary><p>Die App „Nordlicht VPN“ öffnen, mit dem Firmenkonto
anmelden und auf „Verbinden“ tippen. Der Schlüssel wird automatisch erneuert.</p></details>
<details><summary>Was mache ich, wenn das WLAN im Büro nicht geht?</summary><p>Zuerst das Gerät neu verbinden, dann
die IT-Hotline unter Durchwahl 400 anrufen.</p></details>
<h2>Wo finde ich die Urlaubsplanung?</h2><p>Im Intranet unter Personal → Urlaub. Anträge bitte spätestens zwei
Wochen vorher stellen.</p>
<h2>Über das Hilfe-Center</h2><p>Hier sammelt die IT der Nordlicht GmbH Antworten auf häufige Fragen rund um
Arbeitsplatz, Geräte und Zugänge. Fehlt etwas, schreiben Sie an die IT.</p></main></body></html>""",
    "/hilfe/vpn": """<html><head><title>VPN einrichten</title></head><body><main><h1>VPN einrichten</h1>
<p>Das Firmen-VPN ist im Homeoffice und in öffentlichen Netzen Pflicht. Die App gibt es für macOS, Windows, iOS und
Android im Firmenportal. Nach der Anmeldung mit dem Firmenkonto bestätigen Sie den Zugriff einmal mit der
Authenticator-App. Die Verbindung trennt sich nach acht Stunden ohne Aktivität.</p></main></body></html>""",
    "/hilfe/drucker": """<html><head><title>Drucken im Büro</title></head><body><main><h1>Drucken im Büro</h1>
<p>Alle Drucker heißen „Nordlicht-Druck“. Aufträge bleiben bis zu 24 Stunden im Speicher und werden erst am Gerät
mit der Zutrittskarte freigegeben. Farbdruck ist auf Kundenunterlagen beschränkt.</p></main></body></html>""",
    "/hilfe/intern/admin": "<html><main><p>intern</p></main></html>",
}


HUB_SETS = [
    {"id": "mayflowergmbh/dolly-15k_de", "downloads": 4815, "likes": 38, "gated": False,
     "tags": ["language:de", "license:cc-by-sa-3.0", "size_categories:10K<n<100K", "task_categories:question-answering"],
     "description": "Deutsche Übersetzung von Dolly 15k: Anweisungen und Antworten aus Alltag, Wissen und Arbeit."},
    {"id": "mayflowergmbh/alpaca-gpt4_de", "downloads": 3120, "likes": 22, "gated": False,
     "tags": ["language:de", "license:cc-by-nc-4.0", "size_categories:10K<n<100K", "task_categories:text-generation"],
     "description": "Alpaca-Anweisungen mit Antworten, ins Deutsche übertragen."},
    {"id": "nordlicht/kundenservice-dialoge-de", "downloads": 640, "likes": 9, "gated": "auto",
     "tags": ["language:de", "license:apache-2.0", "size_categories:1K<n<10K"],
     "description": "Kundenservice-Gespräche als Chat-Verläufe (gesperrt, Zugang auf Anfrage)."},
    {"id": "beispiel/wikipedia-de-absaetze", "downloads": 410, "likes": 3, "gated": False,
     "tags": ["language:de", "license:cc-by-sa-4.0", "size_categories:100K<n<1M"],
     "description": "Reine Wikipedia-Absätze ohne Fragen – passt nicht zu Frage-Antwort-Training."},
]
HUB_QA = [
    ("Erkläre kurz, was eine Firewall macht.", "", "Eine Firewall prüft den Datenverkehr zwischen Netzen und lässt nur "
     "erlaubte Verbindungen durch – sie trennt zum Beispiel das Firmennetz vom Internet."),
    ("Schreibe eine freundliche Absage für ein Meeting.", "Termin: Donnerstag 10 Uhr, Grund: Kundentermin",
     "Hallo zusammen, leider kann ich am Donnerstag um 10 Uhr nicht teilnehmen, da ich einen Kundentermin habe. "
     "Ich schaue mir das Protokoll gern danach an. Viele Grüße"),
    ("Was ist der Unterschied zwischen Wetter und Klima?", "", "Wetter beschreibt den Zustand der Atmosphäre an einem "
     "Ort zu einem Zeitpunkt, Klima den Durchschnitt über viele Jahre."),
    ("Nenne drei Tipps für sichere Passwörter.", "", "1. Mindestens 12 Zeichen. 2. Für jeden Dienst ein eigenes. "
     "3. Einen Passwort-Manager nutzen."),
    ("Fasse den Text in einem Satz zusammen.", "Die Stadt baut bis 2027 zwölf neue Radwege und erweitert das "
     "Busnetz in die Vororte.", "Die Stadt verbessert bis 2027 Rad- und Busverkehr."),
]


# Werkzeug-Abläufe im Hermes-Format (wie NousResearch/hermes-function-calling-v1, Teil func_calling) – erfunden,
# Aufbau wie im echten Datensatz: system mit <tools>, Aufrufe in <tool_call>, Ergebnisse in <tool_response>.
def _fn(name: str, desc: str, **params: str) -> dict:
    return {"type": "function", "function": {"name": name, "description": desc, "parameters": {
        "type": "object", "properties": {k: {"type": "string", "description": v} for k, v in params.items()},
        "required": list(params)[:1]}}}


TOOL_FNS = {"search_web": _fn("search_web", "Search the web.", q="Search query"),
            "crawl_page": _fn("crawl_page", "Read a web page.", link="URL"),
            "whois_lookup": _fn("whois_lookup", "WHOIS data for a domain.", domain_name="Domain"),
            "ip_geolocation": _fn("ip_geolocation", "Location of an IP address.", ip_address="IPv4 or IPv6"),
            "get_stock_price": _fn("get_stock_price", "Current stock price.", symbol="Ticker")}


def _hermes(question: str, calls: list[tuple[str, dict, object]], answer: str) -> dict:
    tools = [TOOL_FNS[n] for n in dict.fromkeys(c[0] for c in calls)]
    tc = "\n".join(f"<tool_call>\n{json.dumps({'name': n, 'arguments': a})}\n</tool_call>" for n, a, _ in calls)
    tr = "\n".join(f"<tool_response>\n{json.dumps({'name': n, 'content': r})}\n</tool_response>" for n, _, r in calls)
    return {"id": question[:12], "category": "Research", "task": question, "tools": json.dumps(tools), "conversations": [
        {"from": "system", "value": "You are a function calling AI model. You are provided with function signatures "
                                    f"within <tools> </tools> XML tags.\n<tools>\n{json.dumps(tools)}\n</tools>"},
        {"from": "human", "value": question}, {"from": "gpt", "value": tc}, {"from": "tool", "value": tr},
        {"from": "gpt", "value": answer}]}


HUB_TOOL_ROWS = [
    _hermes("Who founded Polarstern Logistik and where is the company based?",
            [("search_web", {"q": "Polarstern Logistik founder"}, {"results": ["Polarstern Logistik was founded in 2014 by Tove Brandt"]}),
             ("crawl_page", {"link": "https://polarstern.example/impressum"}, "Polarstern Logistik GmbH, Hafenstraße 4, 24103 Kiel")],
            "Polarstern Logistik was founded in 2014 by Tove Brandt and is based in Kiel (Hafenstraße 4)."),
    _hermes("Who registered nordlicht-energie.example and where is its server located?",
            [("whois_lookup", {"domain_name": "nordlicht-energie.example"}, {"registrar": "Example Registrar", "created": "2019-03-02"}),
             ("ip_geolocation", {"ip_address": "203.0.113.7"}, {"country": "DE", "city": "Frankfurt am Main"})],
            "The domain was registered in March 2019 via Example Registrar; its server is hosted in Frankfurt am Main."),
    _hermes("What is the current stock price of Möwe Bau?",
            [("get_stock_price", {"symbol": "MOEWE"}, {"price": 41.2, "currency": "EUR"})],
            "Möwe Bau currently trades at 41.20 EUR."),
]
HUB_TOOL_SETS = {"NousResearch/hermes-function-calling-v1": ["func_calling", "func_calling_singleturn"]}


def _hub_row(i: int) -> dict:
    q, ctx, a = HUB_QA[i % len(HUB_QA)]
    return {"row_idx": i, "row": {"instruction": q if i < len(HUB_QA) else f"{q} (Variante {i})", "context": ctx,
                                  "response": a, "category": "open_qa"}}


def fake_hub(request: httpx.Request) -> httpx.Response:
    url, q = request.url, request.url.params
    if url.path == "/api/datasets":
        return httpx.Response(200, json=HUB_SETS)
    name = q.get("dataset", "")
    if name.startswith("nordlicht/") and "authorization" not in request.headers:
        return httpx.Response(401, json={"error": "gated"})
    if name in HUB_TOOL_SETS:
        if url.path == "/splits":
            return httpx.Response(200, json={"splits": [{"dataset": name, "config": c, "split": "train"}
                                                        for c in HUB_TOOL_SETS[name]]})
        total, offset, length = 1893, int(q["offset"]), int(q["length"])
        return httpx.Response(200, json={
            "features": [{"name": n} for n in HUB_TOOL_ROWS[0]], "num_rows_total": total,
            "rows": [{"row_idx": i, "row": HUB_TOOL_ROWS[i % 3] | ({"id": f"r{i}"} if i < 3 else {
                "conversations": [*HUB_TOOL_ROWS[i % 3]["conversations"][:1],
                                  {"from": "human", "value": f"{HUB_TOOL_ROWS[i % 3]['task']} (variant {i})"},
                                  *HUB_TOOL_ROWS[i % 3]["conversations"][2:]]})}
                     for i in range(offset, min(total, offset + length))]})
    if url.path == "/splits":
        return httpx.Response(200, json={"splits": [{"dataset": name, "config": "default", "split": "train"}]})
    if url.path == "/rows":
        if name == "beispiel/wikipedia-de-absaetze":
            return httpx.Response(200, json={"features": [{"name": "title"}, {"name": "text"}], "num_rows_total": 250000,
                                             "rows": [{"row": {"title": "Kiel", "text": "Kiel ist die Landeshauptstadt."}}]})
        total = 15011
        offset, length = int(q["offset"]), int(q["length"])
        return httpx.Response(200, json={
            "features": [{"name": n} for n in ("instruction", "context", "response", "category")],
            "num_rows_total": total, "rows": [_hub_row(i) for i in range(offset, min(total, offset + length))]})
    return httpx.Response(404)


def fake_internet(request: httpx.Request) -> httpx.Response:
    if request.url.host in ("huggingface.co", "datasets-server.huggingface.co"):
        return fake_hub(request)
    if request.url.host == "hilfe.nordlicht.example" and request.url.path in HELP:
        kind = "text/plain" if request.url.path.endswith(".txt") else "text/html; charset=utf-8"
        return httpx.Response(200, text=HELP[request.url.path], headers={"content-type": kind})
    return httpx.Response(404, text="nicht vorhanden")


class FakeOllama:
    def __init__(self):
        self.models = ["mistral-nemo:12b", "llama3.2:3b"]
        self.reject_adapter = False  # wie ein Ollama, das den Adapter nicht annimmt (Rückfall: verschmelzen)
        self.templates: dict[str, str] = {}

    async def tags(self):
        return [{"name": m} for m in self.models]

    async def show(self, name):
        if name not in self.models:
            raise RuntimeError(f"model '{name}' not found")
        return {"template": "{{- if .Tools }}<tools>{{ .Tools }}</tools>{{ end }}{{ .Prompt }}",
                "parameters": 'stop "<|eot_id|>"'}

    async def create_model(self, name, base=None, adapter_path=None, system="", parameters=None, *, model_dir=None,
                           quantize=None, template=""):
        if model_dir is None and base not in self.models:
            raise RuntimeError(f"model '{base}' not found, try pulling it first")
        if model_dir is None and self.reject_adapter:
            raise RuntimeError("unsupported adapter architecture")
        self.templates[name] = template
        self.models.append(name)

    async def chat_once(self, name, messages, tools=None, max_tokens=200, timeout=300.0):
        """Das feingetunte Modell „kann“ den Datensatz: Werkzeug-Fragen der Vorlage bekommen ihren Aufruf."""
        if name not in self.models:
            raise RuntimeError(f"model '{name}' not found")
        question = next((m["content"] for m in reversed(messages) if m["role"] == "user"), "")
        if tools:
            from aegis.finetune.preset_deutsch import flows

            for flow in flows():
                if flow["prompt"] == question:
                    step = next((st for st in flow["extra"]["steps"] if st.get("role") == "assistant"), None)
                    if step and step.get("calls"):
                        call = step["calls"][0]
                        return {"content": "", "seconds": 1.4, "tool_calls": [
                            {"function": {"name": call["name"], "arguments": call.get("arguments") or {}}}]}
                    return {"content": flow["response"], "tool_calls": [], "seconds": 1.1}
            return {"content": "Das beantworte ich direkt.", "tool_calls": [], "seconds": 0.9}
        return {"content": "Richtig heißt es: „Weil ich keine Zeit hatte, bin ich nicht gekommen.“ Im Nebensatz steht "
                           "das Verb am Ende.", "tool_calls": [], "seconds": 2.3}

    async def delete(self, name):
        if name in self.models:
            self.models.remove(name)


def main() -> None:
    config = Config.from_env()
    os.environ["AEGIS_FINETUNE_PYTHON"] = str(ROOT / "e2e" / "fake_mlx.py")
    app = create_app(config)
    ft = app.state.core.finetune
    ft.hardware_override = MAC
    ft.ollama_override = FakeOllama()
    app.state.core.http_transport = httpx.MockTransport(fake_internet)
    ft.web_delay = 0.3  # sichtbarer Fortschritt, aber kein Warten auf echte Pausen

    delay = {"value": "0.12", "curve": "", "download": "", "quality": "", "hang": ""}  # wie bisher; per /e2e/finetune {"delay": …, "curve": …} änderbar
    base_env = ft._env

    def env_with_delay() -> dict:  # Tempo und Verlauf des nachgestellten Trainings steuerbar
        return {**base_env(), "AEGIS_FAKE_MLX_DELAY": delay["value"], "AEGIS_FAKE_MLX_CURVE": delay["curve"],
                "AEGIS_FAKE_MLX_DOWNLOAD": delay["download"], "AEGIS_FAKE_MLX_QUALITY": delay["quality"],
                "AEGIS_FAKE_MLX_HANG": delay["hang"]}
    ft._env = env_with_delay  # type: ignore[method-assign]

    @app.post("/e2e/whatsapp")
    async def seed_whatsapp():
        """Eigene WhatsApp-Einzelchats für den Datensatz „Mein Schreibstil“."""
        core = app.state.core
        user = core.db.one("SELECT id FROM users WHERE role = 'admin'")
        t = time.time() - 30 * 86400
        chats = {"Lukas": [("Lukas", "Kommst du heute noch zum Training?"), ("me", "Jo klar 💪 bin um 7 da"),
                           ("Lukas", "Bringst du den Ball mit?"), ("me", "Mach ich 👍")],
                 "Mama": [("Mama", "Schatz, kommst du Sonntag zum Essen?"), ("me", "Na klar, freu mich! Soll ich was mitbringen?"),
                          ("Mama", "Vielleicht einen Nachtisch"), ("me", "Ok, ich bring Tiramisu mit 😋")],
                 "Sophie": [("Sophie", "Hast du die Folien für morgen?"), ("me", "Fast fertig, schick sie dir heute Abend"),
                            ("Sophie", "Super, danke dir!"), ("me", "Gerne ✌️")]}
        for i, (name, rows) in enumerate(chats.items()):
            cid, chat = f"k{i}", f"c{i}"
            core.db.x("INSERT OR IGNORE INTO social_contacts(id, user_id, name, created_at, updated_at) VALUES(?,?,?,?,?)",
                      (cid, user["id"], name, t, t))
            core.db.x("INSERT OR IGNORE INTO social_chats(id, user_id, contact_id, title, kind, imported_at, updated_at) "
                      "VALUES(?,?,?,?,'einzel',?,?)", (chat, user["id"], cid, name, t, t))
            for round_ in range(6):
                for j, (sender, text) in enumerate(rows):
                    core.db.x("INSERT OR IGNORE INTO social_messages(chat_id, ts, sender, is_me, text, digest) "
                              "VALUES(?,?,?,?,?,?)", (chat, t + round_ * 86400 + j * 60, "Robin" if sender == "me" else sender,
                                                     int(sender == "me"), text, f"{chat}-{round_}-{j}"))
        return {"ok": True}

    @app.post("/e2e/finetune")
    async def control(body: dict):
        if body.get("delay"):
            delay["value"] = str(body["delay"])
        if "quality" in body:
            delay["quality"] = str(body["quality"] or "")
        if "curve" in body:  # „auswendig“ (Prüfkurve steigt wieder), „lernt_noch“ (fällt bis zum Schluss) oder ""
            delay["curve"] = str(body["curve"] or "")
        if "download" in body:  # Basismodell-Download wie Qwen3-4B nachstellen: "0.5" oder "0.5,haengt"
            delay["download"] = str(body["download"] or "")
        if "hang" in body:  # Hänger nachstellen (seit 0.64): "60" bzw. "60,stur"
            delay["hang"] = str(body["hang"] or "")
        if body.get("beat_ago"):  # „seit … keine Rückmeldung“: letztes Lebenszeichen zurückdatieren
            job_id = body["beat_ago"]["job"]
            row = app.state.core.db.one("SELECT progress FROM ft_jobs WHERE id = ?", (job_id,))
            progress = json.loads(row["progress"] or "{}")
            progress["beat"] = time.time() - float(body["beat_ago"].get("seconds") or 420)
            app.state.core.db.x("UPDATE ft_jobs SET progress = ? WHERE id = ?", (json.dumps(progress), job_id))
        if "reject_adapter" in body:
            ft.ollama_override.reject_adapter = bool(body["reject_adapter"])
        if body.get("node"):  # zuerst die Gerätekennung, sonst meldet sich der Pi unter der Kennung des Macs
            node = body["node"]
            ft.node = lambda: node  # type: ignore[method-assign]
        if body.get("hardware"):
            ft.hardware_override = PI if body["hardware"] == "pi" else MAC
            ft.heartbeat(force=True)
        if body.get("stop_from"):  # Abbruch auf einem anderen Gerät: die Abbruch-Zeile kommt über den Abgleich an …
            stop = body["stop_from"]
            app.state.core.db.x("INSERT INTO ft_stops(job_id, at, node) VALUES(?,?,?) ON CONFLICT(job_id) DO NOTHING",
                                (stop["job"], time.time(), stop.get("node", "iphone-ueber-pi")))
        return {"ok": True}

    uvicorn.run(app, host=config.host, port=config.port, log_level="warning")


if __name__ == "__main__":
    main()
