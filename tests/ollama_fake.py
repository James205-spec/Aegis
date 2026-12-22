"""Nachgestelltes Ollama für Tests und Bildschirmfotos (kein echtes Modell nötig).

- ``FakeOllama.transport()``: httpx-Transport für pytest.
- ``FakeOllama.asgi()``: kleine ASGI-App für den Browser-Test (e2e/fake_ollama.py startet sie auf einem Port).

Geantwortet wird wie im Demo-Modus von Ægis (aegis/llm/local.py) – mit Werkzeugaufrufen. So lässt sich der ganze
Ablauf im Lokal-Modus prüfen: Chat, Werkzeuge, Weiterleitung über den Pi.
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import re
from typing import AsyncIterator

import httpx

from aegis.llm.base import ToolCall
from aegis.llm.local import DemoProvider

GB = 1024 ** 3
_GREETING = re.compile(r"^\s*(hallo|hi|hey|moin|servus|guten (?:morgen|tag|abend))\b", re.I)
# Bitten, für die das Modell erst einen Bereich nachlädt (wie ein echtes Modell mit werkzeuge_laden)
_LOADABLE = {"Büro": (r"\b(grafik|diagramm|schaubild)\b", "create_chart"),
             "Aufgaben": (r"\b(aufgabe|to-?do)\b", "create_todo"),
             "Gedächtnis": (r"\bmerk\w*\s+dir\b", "remember")}


class FakeOllama:
    def __init__(self, models: dict[str, float] | None = None, version: str = "0.12.6", pull_delay: float = 0.0,
                 tps: float = 41.3, tools: bool = True):
        self.models: dict[str, int] = {name: int(size * GB) for name, size in (models or {}).items()}
        self.version = version
        self.pull_delay = pull_delay
        self.tps = tps
        self.tools = tools
        self.requests: list[tuple[str, str, dict]] = []
        self.hosts: list[str] = []  # alle angefragten Rechner (im Lokal-Modus nur Ollama)
        self.blobs: dict[str, bytes] = {}
        self.created: list[dict] = []
        # Wie Ollama: eine unveränderte Kopie (create mit „from“, sonst nichts) hat denselben Digest wie das Original,
        # jede Änderung (Adapter, Gewichte, Systemprompt, Parameter) einen neuen.
        self.digests: dict[str, str] = {}
        self.online = True
        self.demo = DemoProvider(0.0)
        self.web = None  # optional: Handler für Internet-Adressen (Tiefenrecherche), sonst 599
        self.chat_delay = 0.0
        self.script: list[dict] = []  # optional: feste Antworten der Reihe nach
        self.thinks: list = []  # Feld „think“ jeder Chat-Anfrage
        self.leak_thinking = ""  # „tags“, „orphan“ oder „trailing“: Nachdenken landet im Antworttext
        self.no_think: set[str] = set()  # Modelle ohne Denkmodus (antworten auf think=true mit Fehler)
        # optional: (messages, data) -> Text (statt der vorbereiteten Antwort), None (wie vorbereitet) oder ein
        # HTTP-Status (Fehler) – so verhält sich der Fake wie ein kleines Modell oder ein Rechner, der ausfällt
        self.hook = None
        # Grafikspeicher wie bei Ollama: Modell → Kontextfenster, mit dem es geladen ist. Ein anderes num_ctx (oder ein
        # Modell, das noch nicht geladen ist) kostet Ladezeit – so lässt sich prüfen, dass Ægis nicht ständig neu lädt.
        self.loaded: dict[str, int] = {}
        self.loads: list[tuple[str, int]] = []  # jedes (Neu-)Laden: (Modell, num_ctx)
        self.preloads: list[dict] = []          # Chat ohne Nachrichten = Vorladen
        self.keep_alives: list = []
        self.load_seconds = 2.4
        self.reranks: list[dict] = []  # jede Anfrage zum Nachsortieren
        self.rerank_likes = ""         # Stellen mit diesem Text gelten als passende Antwort
        self.no_logprobs = False
        self.embeds: list[dict] = []  # jede Embedding-Anfrage: Modell, Anzahl, Texte

    # --- Kern ------------------------------------------------------------------------------------------------
    async def lines(self, method: str, path: str, body: bytes) -> tuple[int, str, AsyncIterator[bytes] | bytes]:
        try:
            data = json.loads(body or b"{}") if not path.startswith("/api/blobs") else {}
        except ValueError:
            data = {}
        if path == "/api/chat" and data.get("model") in self.models:
            self.keep_alives.append(data.get("keep_alive"))
            load = self._load(str(data["model"]), int((data.get("options") or {}).get("num_ctx") or 2048))
            data["_load"] = load
            if not data.get("messages"):  # Vorladen: nur laden, nichts schreiben
                self.preloads.append(data)
                return 200, "application/json", json.dumps({"model": data["model"], "done": True, "done_reason": "load",
                                                            "load_duration": int(load * 1e9)}).encode()
        self.requests.append((method, path, data))
        if path == "/api/version":
            return 200, "application/json", json.dumps({"version": self.version}).encode()
        if path == "/api/tags":
            return 200, "application/json", json.dumps({"models": [
                {"name": n, "model": n, "size": s, "digest": self.digests.get(n) or hashlib.sha256(n.encode()).hexdigest(),
                 "modified_at": "2026-11-13T10:00:00Z", "details": {"family": n.split(":")[0], "quantization_level": "Q4_K_M"}}
                for n, s in sorted(self.models.items())]}).encode()
        if path == "/api/ps":
            return 200, "application/json", json.dumps({"models": [{"name": n, "model": n, "context_length": c}
                                                                    for n, c in self.loaded.items()]}).encode()
        if path == "/api/show":
            if data.get("model") not in self.models:
                return 404, "application/json", json.dumps({"error": f"model '{data.get('model')}' not found"}).encode()
            return 200, "application/json", json.dumps({"details": {"parameter_size": "8B"}}).encode()
        if path == "/api/delete":
            self.digests.pop(str(data.get("model")), None)
            if self.models.pop(data.get("model"), None) is None:
                return 404, "application/json", json.dumps({"error": f"model '{data.get('model')}' not found"}).encode()
            return 200, "application/json", b""
        if path == "/api/pull":
            return 200, "application/x-ndjson", self._pull(str(data.get("model")))
        if path == "/api/generate":
            if data.get("keep_alive") == 0:
                return 200, "application/json", b"{}"
            if data.get("model") not in self.models:
                return 404, "application/json", json.dumps({"error": f"model '{data.get('model')}' not found"}).encode()
            if data.get("logprobs"):  # Reranker: „beantwortet der Text die Frage?“ – Wahrscheinlichkeit von yes/no
                self.reranks.append(data)
                if self.no_logprobs:  # altes Ollama kennt das Feld nicht
                    return 200, "application/json", json.dumps({"response": "yes", "done": True}).encode()
                import math

                text = str(data.get("prompt")).split("<Document>:", 1)[1].split("<|im_end|>")[0]
                yes = 0.97 if self.rerank_likes and self.rerank_likes in text else 0.02
                return 200, "application/json", json.dumps({"response": "yes" if yes > 0.5 else "no", "done": True, "logprobs": [
                    {"token": "yes", "logprob": math.log(yes), "top_logprobs": [
                        {"token": "yes", "logprob": math.log(yes)}, {"token": " No", "logprob": math.log(1 - yes)}]}]}).encode()
            return 200, "application/json", json.dumps({
                "response": "Lokal ist schnell.", "eval_count": 96, "eval_duration": int(96 / self.tps * 1e9),
                "prompt_eval_count": 40, "prompt_eval_duration": int(40 / 380 * 1e9), "load_duration": int(1.8e9),
                "done": True}).encode()
        if path.startswith("/api/blobs/"):
            digest = path.rsplit("/", 1)[1]
            if method == "HEAD":
                return (200 if digest in self.blobs else 404), "text/plain", b""
            self.blobs[digest] = body
            return 201, "text/plain", b""
        if path == "/api/create":
            if tuple(int(x) for x in self.version.split(".")[:3]) > (0, 34, 0):  # wording of the real 0.40.21
                error = "LoRA adapters are no longer supported" if data.get("adapters") else \
                    "MLX runtime is not available" if any(f.endswith(".safetensors") for f in data.get("files") or {}) else ""
                if error:
                    return 400, "application/json", json.dumps({"error": error}).encode()
            self.created.append(data)
            base = str(data.get("from") or "")
            if base and not data.get("files") and not data.get("adapters") and base not in self.models:
                return 404, "application/json", json.dumps({"error": f"model '{base}' not found"}).encode()
            name = str(data.get("model"))
            self.models[name] = self.models.get(base, int(5 * GB))
            plain = base and not any(data.get(k) for k in ("files", "adapters", "system", "parameters", "template",
                                                            "quantize", "messages", "license"))
            self.digests[name] = (self.digests.get(base) or hashlib.sha256(base.encode()).hexdigest()) if plain \
                else hashlib.sha256(json.dumps(data, sort_keys=True, default=str).encode()).hexdigest()
            return 200, "application/json", json.dumps({"status": "success"}).encode()
        if path == "/api/embed":  # Embedding-Modell (z. B. qwen3-embedding): Vektoren wie die lokalen Hash-Vektoren
            if data.get("model") not in self.models:
                return 404, "application/json", json.dumps({"error": f"model '{data.get('model')}' not found"}).encode()
            texts = data.get("input") if isinstance(data.get("input"), list) else [data.get("input") or ""]
            self.embeds.append({"model": data.get("model"), "count": len(texts), "texts": texts})
            from aegis.llm.local import local_embedding

            return 200, "application/json", json.dumps({"model": data["model"],
                                                        "embeddings": [local_embedding(str(t)) for t in texts]}).encode()
        if path == "/api/chat":
            if data.get("model") not in self.models:
                return 404, "application/json", json.dumps({"error": f"model '{data.get('model')}' not found"}).encode()
            if data.get("tools") and not self.tools:
                return 400, "application/json", json.dumps({"error": f"{data['model']} does not support tools"}).encode()
            if data.get("think") is True and data.get("model") in self.no_think:
                return 400, "application/json", json.dumps({"error": f"\"{data['model']}\" does not support thinking"}).encode()
            if self.hook:
                answer = self.hook([{"role": m["role"], "content": m.get("content") or ""}
                                    for m in data.get("messages") or []], data)
                if isinstance(answer, int):
                    return answer, "application/json", json.dumps({"error": "Zeitüberschreitung im Modell"}).encode()
                if answer is not None:
                    data["_answer"] = answer
            body = self._with_load(self._chat(data), float(data.get("_load") or 0.0))
            if data.get("stream") is False:  # wie Ollama: eine einzige Antwort statt Zeilen (Probelauf, chat_once)
                return 200, "application/json", self._single(body)
            return 200, "application/x-ndjson", body
        return 404, "application/json", json.dumps({"error": "not found"}).encode()

    @staticmethod
    async def _single(chunks: AsyncIterator[bytes]) -> AsyncIterator[bytes]:
        """Gestreamte Zeilen zu einer Antwort zusammenfassen (``stream: false``)."""
        lines = []
        async for chunk in chunks:
            lines += [json.loads(line) for line in chunk.decode().splitlines() if line.strip()]
        final = dict(lines[-1]) if lines else {"done": True}
        message = dict(final.get("message") or {"role": "assistant"})
        message["content"] = "".join((x.get("message") or {}).get("content") or "" for x in lines)
        calls = [c for x in lines for c in (x.get("message") or {}).get("tool_calls") or []]
        if calls:
            message["tool_calls"] = calls
        final["message"] = message
        yield json.dumps(final).encode()

    @staticmethod
    async def _with_load(chunks: AsyncIterator[bytes], load: float) -> AsyncIterator[bytes]:
        """Letzter Teil der Antwort mit ``load_duration`` – wie bei Ollama."""
        async for chunk in chunks:
            if b'"done": true' in chunk:
                item = json.loads(chunk)
                item["load_duration"] = int(load * 1e9)
                chunk = json.dumps(item).encode() + b"\n"
            yield chunk

    def _load(self, model: str, num_ctx: int) -> float:
        if self.loaded.get(model) == num_ctx:
            return 0.0
        self.loaded[model] = num_ctx
        self.loads.append((model, num_ctx))
        return self.load_seconds

    async def _pull(self, name: str) -> AsyncIterator[bytes]:
        from aegis.localai.catalog import BY_TAG, EMBED_BY_TAG

        if name.startswith("gibtsnicht"):
            yield json.dumps({"error": "pull model manifest: file does not exist"}).encode() + b"\n"
            return
        spec = BY_TAG.get(name) or EMBED_BY_TAG.get(name)
        total = int((spec.size_gb if spec else 2.0) * GB)
        yield json.dumps({"status": "pulling manifest"}).encode() + b"\n"
        steps = 40
        for i in range(steps + 1):
            yield json.dumps({"status": f"pulling {hashlib.sha256(name.encode()).hexdigest()[:12]}",
                              "digest": "sha256:" + hashlib.sha256(name.encode()).hexdigest(), "total": total,
                              "completed": total * i // steps}).encode() + b"\n"
            if self.pull_delay:
                await asyncio.sleep(self.pull_delay)
        self.models[name] = total
        yield json.dumps({"status": "success"}).encode() + b"\n"

    async def _chat(self, data: dict) -> AsyncIterator[bytes]:
        messages = []
        for m in data.get("messages") or []:
            item = {"role": m["role"], "content": m.get("content") or ""}
            if m.get("tool_calls"):
                item["tool_calls"] = [ToolCall(f"c{i}", c["function"]["name"], c["function"].get("arguments") or {})
                                      for i, c in enumerate(m["tool_calls"])]
            if m["role"] == "tool":
                item["name"] = m.get("tool_name", "")
                item["tool_call_id"] = "c0"
            messages.append(item)
        tools = [t["function"] for t in data.get("tools") or []]
        from .research_fake import reply as research_reply

        canned = data["_answer"] if "_answer" in data else research_reply(messages)
        if canned is not None:
            if self.chat_delay:
                await asyncio.sleep(self.chat_delay)
            yield json.dumps({"message": {"role": "assistant", "content": canned}, "done": True,
                              "prompt_eval_count": 1200, "eval_count": 200}).encode() + b"\n"
            return
        self.thinks.append(data.get("think"))
        if self.script:  # fest vorgegebene Antworten (Tests): {"tool": Name, "args": {...}} oder {"text": "..."}
            step = self.script.pop(0)
            if self.chat_delay:
                await asyncio.sleep(self.chat_delay)
            for chunk in step.get("chunks") or []:  # Antwort Stück für Stück (wie beim echten Streaming)
                yield json.dumps({"message": {"role": "assistant", "content": chunk}, "done": False}).encode() + b"\n"
            final = {"message": {"role": "assistant", "content": step.get("text", "")}, "done": True,
                     "prompt_eval_count": 300, "eval_count": 20}
            if step.get("tool"):
                final["message"]["tool_calls"] = [{"function": {"name": step["tool"], "arguments": step.get("args", {})}}]
            yield json.dumps(final).encode() + b"\n"
            return
        names = {t["name"] for t in tools}
        system = messages[0]["content"] if messages and messages[0]["role"] == "system" else ""
        question = next((m["content"] for m in reversed(messages) if m["role"] == "user"), "")
        last = messages[-1] if messages else {}
        text = None
        if last.get("role") == "user" and not tools and _GREETING.search(question) and "Antworte kurz" in system:
            who = re.search(r"Du sprichst mit ([^.(]+?)[.(]", system)
            text = (f"Hallo {who.group(1).split()[0]}! " if who else "Hallo! ") + "Schön, dass du da bist – wobei " \
                   "kann ich helfen?"
        elif last.get("role") == "user" and "## Gefundene Stellen im Firmenwissen" in system:
            hit = re.search(r"^\[(\d+)\] (.+?) \((.+?)\): (.+)$", system, re.M)
            if hit:
                sentence = re.split(r"(?<=[.!?])\s", hit.group(4).strip())[0].rstrip(" …")
                text = f"Laut {hit.group(2)}: {sentence} [{hit.group(1)}]"
        elif last.get("role") == "user" and "werkzeuge_laden" in names:
            wanted = [cat for cat, (pattern, tool) in _LOADABLE.items()
                      if re.search(pattern, question, re.I) and tool not in names]
            if wanted:
                yield json.dumps({"message": {"role": "assistant", "content": "", "tool_calls": [
                    {"function": {"name": "werkzeuge_laden", "arguments": {"bereiche": wanted}}}]},
                    "done": True, "prompt_eval_count": 400, "eval_count": 12}).encode() + b"\n"
                return
        elif last.get("role") == "tool" and last.get("name") == "werkzeuge_laden":  # jetzt mit den neuen Werkzeugen
            cut = max(i for i, m in enumerate(messages) if m["role"] == "user")
            messages = messages[:cut + 1]
        if text is not None and self.leak_thinking:  # Modell schreibt sein Nachdenken in den Text
            raw = {"tags": f"<think>\nOkay, the user wrote: {question}. I should answer briefly in German.\n</think>\n\n{text}",
                   "orphan": f"Okay, the user wrote: {question}. I should answer briefly.\n</think>\n\n{text}",
                   "trailing": f"{text}\n\n...done thinking."}[self.leak_thinking]
            words = re.findall(r"\S+\s*|\s+", raw)
            for word in words:
                yield json.dumps({"message": {"role": "assistant", "content": word}, "done": False}).encode() + b"\n"
                if self.chat_delay:
                    await asyncio.sleep(self.chat_delay / max(1, len(words)))
            yield json.dumps({"message": {"role": "assistant", "content": ""}, "done": True, "prompt_eval_count": 120,
                              "eval_count": len(words)}).encode() + b"\n"
            return
        if text is not None:
            if self.chat_delay:
                await asyncio.sleep(self.chat_delay)
            yield json.dumps({"message": {"role": "assistant", "content": text}, "done": True,
                              "prompt_eval_count": sum(len(m["content"]) for m in messages) // 4,
                              "eval_count": len(text.split())}).encode() + b"\n"
            return
        result = await self.demo.chat(data["model"], messages, tools or None, None)
        text = result.text.replace("im **Demo-Modus** – ohne angebundenes Sprachmodell",
                                   f"lokal auf diesem Rechner ({data['model']})")
        words = text.split(" ")
        for i, word in enumerate(words):
            yield json.dumps({"message": {"role": "assistant", "content": word + (" " if i < len(words) - 1 else "")},
                              "done": False}).encode() + b"\n"
            if self.pull_delay:
                await asyncio.sleep(0.01)
        final = {"message": {"role": "assistant", "content": ""}, "done": True, "prompt_eval_count": 900,
                 "eval_count": max(1, len(words))}
        if result.tool_calls:
            final["message"]["tool_calls"] = [{"function": {"name": c.name, "arguments": c.arguments}}
                                              for c in result.tool_calls]
        yield json.dumps(final).encode() + b"\n"

    # --- Anschlüsse -------------------------------------------------------------------------------------------
    def transport(self) -> httpx.MockTransport:
        async def handler(request: httpx.Request) -> httpx.Response:
            self.hosts.append(request.url.host)
            if request.url.port != 11434 and request.url.host not in ("127.0.0.1", "localhost", "pc.local"):
                if self.web is not None:
                    return self.web(request)
                return httpx.Response(599, json={"error": "Im Test kein Internet"})
            if not self.online:
                raise httpx.ConnectError("Verbindung abgelehnt", request=request)
            status, kind, body = await self.lines(request.method, request.url.path, await request.aread())
            # Gestreamte Antworten (Download, Chat) kommen Stück für Stück an – wie beim echten Ollama
            return httpx.Response(status, content=body, headers={"content-type": kind})

        return httpx.MockTransport(handler)

    def asgi(self):
        async def app(scope, receive, send):
            if scope["type"] != "http":
                return
            body = b""
            while True:
                message = await receive()
                body += message.get("body", b"")
                if not message.get("more_body"):
                    break
            status, kind, content = await self.lines(scope["method"], scope["path"], body)
            await send({"type": "http.response.start", "status": status,
                        "headers": [(b"content-type", kind.encode())]})
            if isinstance(content, bytes):
                await send({"type": "http.response.body", "body": content})
                return
            async for chunk in content:
                await send({"type": "http.response.body", "body": chunk, "more_body": True})
            await send({"type": "http.response.body", "body": b""})

        return app
