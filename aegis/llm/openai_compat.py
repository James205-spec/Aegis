"""OpenAI-kompatible Chat-Completions-API: Mistral, OpenAI und eigene Endpunkte."""
from __future__ import annotations

import base64
import json

import httpx

from .base import ChatResult, LLMError, OnDelta, Provider, ToolCall, http_error


def _short_id(value: str) -> str:
    """Mistral nimmt nur Tool-Kennungen aus genau neun Buchstaben/Ziffern an. Kennungen anderer Anbieter (etwa nach
    einem Modellwechsel mitten im Gespräch) werden deshalb stabil umgerechnet."""
    import hashlib
    import re

    if re.fullmatch(r"[A-Za-z0-9]{9}", value or ""):
        return value
    return hashlib.sha1((value or "").encode()).hexdigest()[:9]


def _to_wire(messages: list[dict], tool_id=lambda value: value) -> list[dict]:
    out = []
    for m in messages:
        if m["role"] == "assistant" and m.get("tool_calls"):
            out.append({
                "role": "assistant",
                "content": m.get("content") or "",
                "tool_calls": [
                    {"id": tool_id(c.id), "type": "function",
                     "function": {"name": c.name, "arguments": json.dumps(c.arguments, ensure_ascii=False)}}
                    for c in m["tool_calls"]
                ],
            })
        elif m["role"] == "tool":
            out.append({"role": "tool", "tool_call_id": tool_id(m["tool_call_id"]), "name": m.get("name", ""),
                        "content": m["content"]})
        else:
            out.append({"role": m["role"], "content": m["content"]})
    return out


def _text_of(content) -> str:
    """Mistral liefert Inhalte teils als Liste von Blöcken."""
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return "".join(part.get("text", "") for part in content if isinstance(part, dict))
    return ""


def _parse_args(raw) -> dict:
    if isinstance(raw, dict):
        return raw
    try:
        value = json.loads(raw or "{}")
        return value if isinstance(value, dict) else {}
    except ValueError:
        return {}


class OpenAICompatProvider(Provider):
    id = "custom"
    label = "Eigener Anbieter"
    supports_embeddings = True
    default_base_url = ""
    send_stream_options = False
    embed_batch = 32
    tool_id = staticmethod(lambda value: value)

    def __init__(self, api_key: str = "", base_url: str = "", transport=None, label: str | None = None):
        super().__init__(api_key, base_url or self.default_base_url, transport)
        if label:
            self.label = label

    @property
    def configured(self) -> bool:
        return bool(self.base_url) and (bool(self.api_key) or self.id == "custom")

    def _headers(self) -> dict:
        headers = {"Content-Type": "application/json", "Accept": "application/json"}
        if self.api_key:
            headers["Authorization"] = f"Bearer {self.api_key}"
        return headers

    def _check(self) -> None:
        if not self.configured:
            raise LLMError(
                f"Für {self.label} ist noch kein API-Key hinterlegt. "
                "Ein Administrator kann ihn unter Einstellungen → Schlüssel & Zugänge eintragen."
            )

    async def chat(self, model: str, messages: list[dict], tools: list[dict] | None = None,
                   on_delta: OnDelta = None, temperature: float = 0.3) -> ChatResult:
        self._check()
        payload: dict = {"model": model, "messages": _to_wire(messages, self.tool_id), "temperature": temperature, "stream": True}
        if tools:
            payload["tools"] = [{"type": "function", "function": t} for t in tools]
            payload["tool_choice"] = "auto"
        if self.send_stream_options:
            payload["stream_options"] = {"include_usage": True}
        result = ChatResult()
        calls: dict[int, dict] = {}
        try:
            async with self.client() as client:
                async with client.stream("POST", f"{self.base_url}/chat/completions",
                                         headers=self._headers(), json=payload) as response:
                    if response.status_code >= 400:
                        await response.aread()
                        raise http_error(self.label, response)
                    async for line in response.aiter_lines():
                        if not line.startswith("data:"):
                            continue
                        data = line[5:].strip()
                        if not data or data == "[DONE]":
                            continue
                        try:
                            chunk = json.loads(data)
                        except ValueError:
                            continue
                        usage = chunk.get("usage")
                        if usage:
                            result.prompt_tokens = usage.get("prompt_tokens")
                            result.completion_tokens = usage.get("completion_tokens")
                        for choice in chunk.get("choices") or []:
                            delta = choice.get("delta") or choice.get("message") or {}
                            text = _text_of(delta.get("content"))
                            if text:
                                result.text += text
                                if on_delta:
                                    await on_delta(text)
                            for pos, call in enumerate(delta.get("tool_calls") or []):
                                index = call.get("index", pos)
                                slot = calls.setdefault(index, {"id": "", "name": "", "arguments": ""})
                                if call.get("id"):
                                    slot["id"] = call["id"]
                                fn = call.get("function") or {}
                                if fn.get("name"):
                                    slot["name"] = fn["name"]
                                args = fn.get("arguments")
                                if isinstance(args, dict):
                                    slot["arguments"] = json.dumps(args)
                                elif args:
                                    slot["arguments"] += args
        except httpx.HTTPError as exc:
            raise LLMError(f"{self.label} ist nicht erreichbar: {exc.__class__.__name__}") from exc
        for index in sorted(calls):
            slot = calls[index]
            if slot["name"]:
                result.tool_calls.append(
                    ToolCall(slot["id"] or f"call{index:05d}", slot["name"], _parse_args(slot["arguments"]))
                )
        return result

    async def embed(self, model: str, texts: list[str]) -> list[list[float]]:
        self._check()
        vectors: list[list[float]] = []
        try:
            async with self.client() as client:
                for start in range(0, len(texts), self.embed_batch):
                    batch = texts[start:start + self.embed_batch]
                    response = await client.post(f"{self.base_url}/embeddings", headers=self._headers(),
                                                 json={"model": model, "input": batch})
                    if response.status_code >= 400:
                        raise http_error(self.label, response)
                    data = sorted(response.json()["data"], key=lambda d: d.get("index", 0))
                    vectors.extend(d["embedding"] for d in data)
        except httpx.HTTPError as exc:
            raise LLMError(f"{self.label} ist nicht erreichbar: {exc.__class__.__name__}") from exc
        if len(vectors) != len(texts):
            raise LLMError(f"{self.label}: Unerwartete Anzahl an Embeddings.")
        return vectors

    async def list_models(self) -> list[str]:
        self._check()
        try:
            async with self.client(30) as client:
                response = await client.get(f"{self.base_url}/models", headers=self._headers())
        except httpx.HTTPError as exc:
            raise LLMError(f"{self.label} ist nicht erreichbar: {exc.__class__.__name__}") from exc
        if response.status_code >= 400:
            raise http_error(self.label, response)
        body = response.json()
        items = body.get("data", body) if isinstance(body, dict) else body
        return sorted({m["id"] for m in items if isinstance(m, dict) and m.get("id")})


class MistralProvider(OpenAICompatProvider):
    id = "mistral"
    label = "Mistral AI"
    default_base_url = "https://api.mistral.ai/v1"
    tool_id = staticmethod(_short_id)

    async def chat(self, model, messages, tools=None, on_delta=None, temperature=0.3):
        from . import normalize_model

        return await super().chat(normalize_model("mistral", model), messages, tools, on_delta, temperature)

    async def ocr(self, model: str, data: bytes, mime: str) -> list[str]:
        """Texterkennung über die Mistral-OCR-API. Liefert Markdown je Seite."""
        self._check()
        uri = f"data:{mime};base64,{base64.b64encode(data).decode()}"
        if mime.startswith("image/"):
            document = {"type": "image_url", "image_url": uri}
        else:
            document = {"type": "document_url", "document_url": uri}
        try:
            async with self.client(300) as client:
                response = await client.post(f"{self.base_url}/ocr", headers=self._headers(),
                                             json={"model": model, "document": document})
        except httpx.HTTPError as exc:
            raise LLMError(f"Mistral OCR ist nicht erreichbar: {exc.__class__.__name__}") from exc
        if response.status_code >= 400:
            raise http_error("Mistral OCR", response)
        pages = sorted(response.json().get("pages", []), key=lambda p: p.get("index", 0))
        return [p.get("markdown", "") for p in pages]


class OpenAIProvider(OpenAICompatProvider):
    id = "openai"
    label = "OpenAI"
    default_base_url = "https://api.openai.com/v1"
    send_stream_options = True

    async def chat(self, model, messages, tools=None, on_delta=None, temperature=0.3):
        # Neuere Reasoning-Modelle akzeptieren nur die Standard-Temperatur.
        if model.startswith(("gpt-5", "o1", "o3", "o4")):
            temperature = 1
        return await super().chat(model, messages, tools, on_delta, temperature)
