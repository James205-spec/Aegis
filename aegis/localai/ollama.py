"""Client für die Laufzeit Ollama (https://ollama.com) – sie führt die lokalen Modelle aus.

Ollama läuft auf dem Mac (Metal), unter Linux (auch Raspberry Pi) und Windows (CUDA/ROCm) und lädt Modelle als
GGUF. Ægis spricht nur die HTTP-Schnittstelle an: Modelle laden (``pull``), löschen, anlegen (für feingetunte
Adapter) und Tempo messen. Gerechnet wird über die OpenAI-kompatible Schnittstelle ``/v1`` (aegis/llm/ollama.py).

Sicherheit: Ollama hat keine Anmeldung. Ægis spricht darum nur Adressen im eigenen Netz an (``check_url``) –
Loopback, Heimnetz, Tailscale. Eine Adresse im Internet wäre kein „lokales“ Modell mehr.
"""
from __future__ import annotations

import hashlib
import ipaddress
import json
import math
import re
from pathlib import Path
from typing import Any, Awaitable, Callable
from urllib.parse import urlparse

import httpx

DEFAULT_URL = "http://127.0.0.1:11434"
_LOCAL_SUFFIXES = (".local", ".lan", ".home", ".internal", ".ts.net", ".fritz.box", ".localdomain", ".home.arpa")
Progress = Callable[[dict], Awaitable[None]] | None


class OllamaError(Exception):
    """Fehler mit einer verständlichen Meldung."""

    def __init__(self, message: str, status: int = 502):
        super().__init__(message)
        self.status = status


def auth_headers(token: str | None) -> dict:
    return {"Authorization": f"Bearer {token}"} if token else {}


def check_url(url: str, default_port: int = 11434) -> str:
    """Normalisiert eine Ollama-Adresse und lässt nur Rechner im eigenen Netz zu."""
    text = (url or "").strip().rstrip("/")
    if not text:
        return DEFAULT_URL
    if "://" not in text:
        text = "http://" + text
    parsed = urlparse(text)
    host = (parsed.hostname or "").lower()
    if parsed.scheme not in ("http", "https") or not host or parsed.username or parsed.password:
        raise OllamaError("Bitte eine Adresse wie http://192.168.1.20:11434 angeben.", 400)
    if parsed.path not in ("", "/"):
        raise OllamaError("Bitte nur Rechner und Port angeben (ohne Pfad), z. B. http://mac-studio.local:11434.", 400)
    try:
        ip = ipaddress.ip_address(host)
        local = ip.is_loopback or ip.is_private or ip.is_link_local or ip in ipaddress.ip_network("100.64.0.0/10")
    except ValueError:
        local = host == "localhost" or "." not in host or host.endswith(_LOCAL_SUFFIXES)
    if not local:
        raise OllamaError("Lokale Modelle laufen nur auf Rechnern im eigenen Netz (Heimnetz oder Tailscale). "
                          f"„{host}“ liegt im Internet.", 400)
    port = f":{parsed.port}" if parsed.port else (f":{default_port}" if parsed.scheme == "http" else "")
    return f"{parsed.scheme}://{host if ':' not in host else f'[{host}]'}{port}"


RERANK_TASK = "Given a question, retrieve passages that answer it"
RERANK_SYSTEM = ('Judge whether the Document meets the requirements based on the Query and the Instruct provided. '
                 'Note that the answer can only be "yes" or "no".')


def _plain(text: str) -> str:
    """Control words of the chat format inside a document must not end the prompt early."""
    return re.sub(r"<\|[^|>]{0,40}\|>", " ", text)


def _yes_share(data: dict) -> float:
    first = (data.get("logprobs") or [None])[0]
    if not isinstance(first, dict):
        raise OllamaError("Zum Nachsortieren muss Ollama aktualisiert werden (mindestens 0.12.11).", 502)
    share = {"yes": 0.0, "no": 0.0}
    for item in first.get("top_logprobs") or [first]:
        word = str(item.get("token") or "").strip().lower()
        if word in share:
            share[word] += math.exp(min(0.0, float(item.get("logprob") or 0.0)))
    total = share["yes"] + share["no"]
    return share["yes"] / total if total else 0.0


class OllamaClient:
    """``token``: Zugangsschlüssel eines Ægis KI-Rechners (aegis/rechner) – er steht vor Ollama und lässt nur
    gekoppelte Ægis-Installationen durch."""

    def __init__(self, base_url: str = DEFAULT_URL, transport: httpx.AsyncBaseTransport | None = None,
                 token: str | None = None):
        self.base_url = (base_url or DEFAULT_URL).rstrip("/")
        self._transport = transport
        self.token = token or ""

    def _client(self, timeout: float = 15.0, read: float | None = None) -> httpx.AsyncClient:
        return httpx.AsyncClient(base_url=self.base_url, transport=self._transport, headers=auth_headers(self.token),
                                 timeout=httpx.Timeout(timeout, connect=4.0, read=read or timeout))

    async def _json(self, method: str, path: str, body: dict | None = None, timeout: float = 15.0) -> Any:
        try:
            async with self._client(timeout) as client:
                response = await client.request(method, path, json=body)
        except httpx.HTTPError as exc:
            raise OllamaError(f"Ollama ist unter {self.base_url} nicht erreichbar ({exc.__class__.__name__}).", 503) from exc
        if response.status_code >= 400:
            raise OllamaError(_error_text(response), response.status_code)
        return response.json() if response.content else {}

    async def agent_info(self, path: str = "/aegis/info", timeout: float = 4.0) -> dict:
        """Nur Ægis KI-Rechner: Hardware, Ollama-Stand und Auslastung (``/aegis/last``: nur Auslastung)."""
        return await self._json("GET", path, timeout=timeout)

    async def agent_call(self, method: str, path: str, body: dict | None = None, timeout: float = 30.0) -> Any:
        """Nur Ægis KI-Rechner: eigene Schnittstellen wie ``/aegis/training`` (mit Zugangsschlüssel)."""
        if not path.startswith("/aegis/"):
            raise OllamaError("Nur Schnittstellen des KI-Rechners.", 400)
        try:
            return await self._json(method, path, body, timeout=timeout)
        except OllamaError as exc:  # Meldungen des KI-Rechners ohne „Ollama:“ davor
            raise OllamaError(str(exc).removeprefix("Ollama: "), exc.status) from exc

    async def version(self) -> str:
        return str((await self._json("GET", "/api/version", timeout=4.0)).get("version", ""))

    async def tags(self) -> list[dict]:
        models = (await self._json("GET", "/api/tags")).get("models") or []
        return [{"name": m.get("name") or m.get("model"), "size": int(m.get("size") or 0),
                 "digest": m.get("digest", ""), "modified_at": m.get("modified_at", ""),
                 "details": m.get("details") or {}} for m in models if m.get("name") or m.get("model")]

    async def ps(self) -> list[dict]:
        return (await self._json("GET", "/api/ps")).get("models") or []

    async def show(self, name: str) -> dict:
        return await self._json("POST", "/api/show", {"model": name})

    async def chat_once(self, name: str, messages: list[dict], tools: list[dict] | None = None,
                        max_tokens: int = 200, timeout: float = 300.0) -> dict:
        """Eine einzelne Antwort ohne Streaming (Probelauf nach dem Feintuning): {content, tool_calls, seconds}."""
        body: dict[str, Any] = {"model": name, "messages": messages, "stream": False, "think": False,
                                "options": {"temperature": 0.2, "num_predict": max_tokens}}
        if tools:
            body["tools"] = tools
        data = await self._json("POST", "/api/chat", body, timeout=timeout)
        message = data.get("message") or {}
        return {"content": str(message.get("content") or ""), "tool_calls": message.get("tool_calls") or [],
                "seconds": round(int(data.get("total_duration") or 0) / 1e9, 1)}

    async def embed(self, name: str, texts: list[str], keep_alive: str | int | None = None,
                    timeout: float = 600.0) -> list[list[float]]:
        """Vektoren (Embeddings) für Texte – mit einem Embedding-Modell wie qwen3-embedding (``/api/embed``)."""
        body: dict[str, Any] = {"model": name, "input": list(texts), "truncate": True}
        if keep_alive is not None:
            body["keep_alive"] = keep_alive
        data = await self._json("POST", "/api/embed", body, timeout=timeout)
        vectors = data.get("embeddings") or []
        if len(vectors) != len(texts) or not all(isinstance(v, list) and v for v in vectors):
            raise OllamaError(f"„{name}“ liefert keine Vektoren – ist es ein Embedding-Modell?", 502)
        return vectors

    async def rerank(self, name: str, query: str, texts: list[str], keep_alive: str | int | None = None,
                     timeout: float = 60.0) -> list[float]:
        """How well does each text answer the question? Probability of "yes", 0…1 (aegis/rag/nachsortieren.py).

        Ollama has no interface for rerankers. Qwen3-Reranker is a language model that is asked "does this document
        answer the question?" and whose first word is "yes" or "no" – so its probability can be read from there. Any
        other chat model can be asked the same way, only less exactly."""
        import asyncio

        if not texts:
            return []
        extra = {"stream": False, "logprobs": True, "top_logprobs": 20, "options": {"num_predict": 1, "temperature": 0,
                                                                                     "num_ctx": 4096}}
        if keep_alive is not None:
            extra["keep_alive"] = keep_alive
        own_format = "rerank" in name.lower()
        gate = asyncio.Semaphore(4)

        async def one(text: str) -> float:
            user = f"<Instruct>: {RERANK_TASK}\n<Query>: {_plain(query)[:2000]}\n<Document>: {_plain(text)[:6000]}"
            async with gate:
                if own_format:
                    prompt = (f"<|im_start|>system\n{RERANK_SYSTEM}<|im_end|>\n<|im_start|>user\n{user}<|im_end|>\n"
                              "<|im_start|>assistant\n<think>\n\n</think>\n\n")
                    data = await self._json("POST", "/api/generate", {"model": name, "prompt": prompt, "raw": True,
                                                                       **extra}, timeout=timeout)
                else:
                    data = await self._json("POST", "/api/chat", {
                        "model": name, "think": False, **extra,
                        "messages": [{"role": "system", "content": RERANK_SYSTEM}, {"role": "user", "content": user}],
                    }, timeout=timeout)
            return _yes_share(data)

        return list(await asyncio.gather(*(one(text) for text in texts)))

    async def delete(self, name: str) -> None:
        """Löscht das Modell. Ollama entfernt dabei alle Dateien, die kein anderes Modell mehr braucht."""
        await self._json("DELETE", "/api/delete", {"model": name})

    async def unload(self, name: str) -> None:
        await self._json("POST", "/api/generate", {"model": name, "keep_alive": 0}, timeout=30)

    async def pull(self, name: str, on_progress: Progress = None) -> None:
        """Lädt ein Modell aus der Ollama-Bibliothek. ``on_progress`` bekommt {status, completed, total}."""
        layers: dict[str, tuple[int, int]] = {}
        try:
            async with self._client(30, read=600) as client:
                async with client.stream("POST", "/api/pull", json={"model": name, "stream": True}) as response:
                    if response.status_code >= 400:
                        await response.aread()
                        raise OllamaError(_error_text(response), response.status_code)
                    async for line in response.aiter_lines():
                        if not line.strip():
                            continue
                        try:
                            event = json.loads(line)
                        except ValueError:
                            continue
                        if event.get("error"):
                            raise OllamaError(_pull_error(name, str(event["error"])), 502)
                        if event.get("digest") and event.get("total"):
                            layers[event["digest"]] = (int(event.get("completed") or 0), int(event["total"]))
                        if on_progress:
                            await on_progress({"status": event.get("status", ""),
                                               "completed": sum(c for c, _ in layers.values()),
                                               "total": sum(t for _, t in layers.values())})
        except httpx.HTTPError as exc:
            raise OllamaError(f"Verbindung zu Ollama abgebrochen ({exc.__class__.__name__}).", 503) from exc

    async def preload(self, name: str, num_ctx: int, keep_alive: str | int = -1) -> float:
        """Holt das Modell in den (Grafik-)Speicher, ohne etwas zu schreiben (Ollama: Chat ohne Nachrichten). Mit
        demselben Kontextfenster wie der Chat – sonst lädt Ollama bei der ersten echten Frage noch einmal neu.
        Liefert die Ladezeit in Sekunden (0 = war schon geladen)."""
        data = await self._json("POST", "/api/chat", {"model": name, "messages": [], "stream": False,
                                                      "keep_alive": keep_alive, "options": {"num_ctx": num_ctx}},
                                timeout=600)
        return round(int(data.get("load_duration") or 0) / 1e9, 1)

    async def measure(self, name: str, num_ctx: int | None = None) -> dict:
        """Misst das Tempo: ein kurzer Text, danach Wörter (Token) je Sekunde und Ladezeit. ``num_ctx`` wie im Chat,
        damit die Messung das geladene Modell nicht mit anderem Kontextfenster neu lädt."""
        options: dict[str, Any] = {"num_predict": 96, "temperature": 0.2}
        if num_ctx:
            options["num_ctx"] = num_ctx
        data = await self._json("POST", "/api/generate", {
            "model": name, "stream": False, "think": False,
            "prompt": "Schreibe drei kurze Sätze über die Vorteile lokaler Sprachmodelle.",
            "options": options}, timeout=600)
        evals, duration = int(data.get("eval_count") or 0), int(data.get("eval_duration") or 0)
        prompt_n, prompt_d = int(data.get("prompt_eval_count") or 0), int(data.get("prompt_eval_duration") or 0)
        return {"tokens_per_second": round(evals / (duration / 1e9), 1) if duration else 0.0,
                "prompt_per_second": round(prompt_n / (prompt_d / 1e9), 1) if prompt_d else 0.0,
                "load_seconds": round(int(data.get("load_duration") or 0) / 1e9, 1), "tokens": evals}

    async def _upload_blob(self, client: httpx.AsyncClient, path: Path,
                           progress: Callable[[str, int], None] | None = None) -> str:
        """Datei als Blob an Ollama – gestreamt, damit auch ein 9-GB-Modell (Trainingspaket) nicht im Speicher landet.
        ``progress(phase, bytes)`` meldet, wie weit Prüfsumme („prueft“) und Übergabe („uebergibt“) sind."""
        import asyncio

        def _digest() -> str:
            match = re.fullmatch(r"sha256-([a-f0-9]{64})", path.name)  # Ollamas eigene Dateien tragen die Prüfsumme
            if match:
                return match.group(1)
            hasher = hashlib.sha256()
            with open(path, "rb") as handle:
                for block in iter(lambda: handle.read(4 * 1024 * 1024), b""):
                    hasher.update(block)
                    if progress:
                        progress("prueft", len(block))
            return hasher.hexdigest()

        digest = "sha256:" + await asyncio.to_thread(_digest)
        head = await client.head(f"/api/blobs/{digest}")
        if head.status_code == 200:
            return digest

        async def _chunks():
            with open(path, "rb") as handle:
                while block := await asyncio.to_thread(handle.read, 4 * 1024 * 1024):
                    if progress:
                        progress("uebergibt", len(block))
                    yield block

        size = path.stat().st_size
        content = path.read_bytes() if size <= 64 * 1024 * 1024 else _chunks()
        if progress and isinstance(content, bytes):
            progress("uebergibt", size)
        response = await client.post(f"/api/blobs/{digest}", content=content,
                                     headers={"Content-Length": str(size)} if size > 64 * 1024 * 1024 else None)
        if response.status_code >= 400:
            raise OllamaError(f"Ollama nimmt die Datei {path.name} nicht an: {_error_text(response)}",
                              response.status_code)
        return digest

    async def create_model(self, name: str, base: str | None = None, adapter_path: str | Path | None = None,
                           system: str = "", parameters: dict | None = None, *, model_dir: str | Path | None = None,
                           quantize: str | None = None, template: str = "", renderer: str = "",
                           parser: str = "") -> None:
        """Legt ein eigenes Modell an.

        - ``base`` + ``adapter_path``: Basismodell plus LoRA-Adapter (Datei oder Verzeichnis im PEFT-Format, z. B.
          adapter_model.safetensors + adapter_config.json). Ollama nimmt das für Llama-, Mistral- und Gemma-2-Modelle.
        - ``model_dir``: vollständige Gewichte (HF-Safetensors mit config.json und tokenizer*), z. B. nach DoRA,
          Voll-Training oder verschmolzenem LoRA; optional ``quantize`` (z. B. „q4_K_M“).
        Dazu Systemanweisung, Parameter und optional die Chat-Vorlage (``template``, z. B. die des Basismodells –
        sonst rät Ollama sie bei verschmolzenen Modellen aus der Tokenizer-Datei)."""
        if not base and not model_dir:
            raise OllamaError("Für ein eigenes Modell braucht Ollama ein Basismodell oder einen Ordner mit Gewichten.", 400)
        body: dict[str, Any] = {"model": name, "stream": False}
        if base and not model_dir:
            body["from"] = base
        if system:
            body["system"] = system
        if parameters:
            body["parameters"] = parameters
        if quantize:
            body["quantize"] = quantize
        # Newer families (Qwen3-VL …) talk through a renderer and parser built into Ollama instead of a template
        body.update({k: v for k, v in (("template", template), ("renderer", renderer), ("parser", parser)) if v})
        try:
            async with self._client(60, read=1800) as client:
                if adapter_path:
                    root = Path(adapter_path)
                    files = sorted(p for p in root.iterdir() if p.is_file() and p.suffix in (".safetensors", ".json", ".gguf")) \
                        if root.is_dir() else [root]
                    if not files:
                        raise OllamaError(f"Im Adapter-Verzeichnis {root} liegen keine Adapter-Dateien.", 400)
                    body["adapters"] = {p.name: await self._upload_blob(client, p) for p in files}
                if model_dir:
                    root = Path(model_dir)
                    files = sorted(p for p in root.rglob("*") if p.is_file() and not p.name.startswith(".")
                                   and p.suffix in (".safetensors", ".json", ".model", ".txt", ".gguf", ".tiktoken"))
                    if not any(p.suffix in (".safetensors", ".gguf") for p in files):
                        raise OllamaError(f"Im Ordner {root} liegen keine Modellgewichte (.safetensors).", 400)
                    body["files"] = {p.relative_to(root).as_posix(): await self._upload_blob(client, p) for p in files}
                response = await client.post("/api/create", json=body)
        except httpx.HTTPError as exc:
            raise OllamaError(f"Ollama ist nicht erreichbar ({exc.__class__.__name__}).", 503) from exc
        if response.status_code >= 400:
            raise OllamaError(_error_text(response), response.status_code)
        for line in response.text.splitlines():  # auch ohne stream=false antwortet Ollama zeilenweise
            try:
                event = json.loads(line)
            except ValueError:
                continue
            if isinstance(event, dict) and event.get("error"):
                raise OllamaError(str(event["error"]), 502)


    async def import_files(self, name: str, files: dict[str, Path],
                           progress: Callable[[str, int], None] | None = None) -> None:
        """Legt ein Modell aus Dateien an, die jemand in den Modellordner gelegt hat: eine GGUF-Datei oder die
        Safetensors-Dateien eines Hugging-Face-Ordners (``files``: Name im Modell → Datei). Die Dateien gehen als Blob
        an Ollama – das klappt auch, wenn Ollama auf einem anderen Rechner läuft."""
        if not files:
            raise OllamaError("Keine Modelldatei gefunden.", 400)
        try:
            async with self._client(60, read=3600) as client:
                body: dict[str, Any] = {"model": name, "stream": False,
                                        "files": {rel: await self._upload_blob(client, path, progress)
                                                  for rel, path in files.items()}}
                if progress:
                    progress("legt an", 0)
                response = await client.post("/api/create", json=body)
        except httpx.HTTPError as exc:
            raise OllamaError(f"Ollama ist nicht erreichbar ({exc.__class__.__name__}).", 503) from exc
        if response.status_code >= 400:
            raise OllamaError(_error_text(response), response.status_code)
        for line in response.text.splitlines():
            try:
                event = json.loads(line)
            except ValueError:
                continue
            if isinstance(event, dict) and event.get("error"):
                raise OllamaError(f"Ollama: {str(event['error'])[:300]}", 502)


def _error_text(response: httpx.Response) -> str:
    if response.status_code == 401 and response.headers.get("server", "").startswith("AegisKIRechner"):
        return "Der KI-Rechner kennt dieses Ægis nicht (mehr) – bitte unter Lokale KI neu koppeln."
    try:
        detail = response.json().get("error") or response.text
    except ValueError:
        detail = response.text
    return f"Ollama: {str(detail)[:300] or response.status_code}"


def _pull_error(name: str, error: str) -> str:
    if "file does not exist" in error or "not found" in error:
        return f"Das Modell „{name}“ gibt es in der Ollama-Bibliothek nicht (mehr)."
    if "no space" in error.lower():
        return "Auf dem Rechner ist nicht genug Speicherplatz frei."
    return f"Ollama: {error[:300]}"
