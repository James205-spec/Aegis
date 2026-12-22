"""Lokale Modelle als Anbieter „ollama“.

- ``OllamaChat``: spricht eine Ollama-Instanz über ihre OpenAI-kompatible Schnittstelle an (Streaming, Werkzeuge).
- ``LocalProvider``: der Anbieter, den der Rest von Ægis sieht. Er sucht bei jedem Aufruf den Rechner, auf dem das
  Modell liegt (dieser Rechner, der gekoppelte Mac über den Pi, ein weiterer Rechner im Netz) – siehe
  aegis/localai/service.py.
- ``redirect``: Im Lokal-Modus bekommen alle, die einen Cloud-Anbieter verlangen (OSINT-Analyse, KI-Radar,
  WhatsApp-Einschätzung …), stattdessen das lokale Modell. Embeddings, OCR und Sprache gibt es lokal nicht – diese
  Aufrufe scheitern mit einer klaren Meldung, statt in die Cloud zu gehen.
"""
from __future__ import annotations

from typing import TYPE_CHECKING

from .base import ChatResult, LLMError, OnDelta, Provider
from .thinking import strip as strip_thinking

if TYPE_CHECKING:  # pragma: no cover
    from ..core import Core

LABEL = "Lokal"
KEEP_ALIVE = "30m"  # Vorgabe ohne Einstellung: Modell bleibt nach einer Antwort 30 Minuten geladen
# Einstellung „local_keep_alive“ (2026-11-27): wie lange Ollama ein Modell nach der letzten Anfrage im (Grafik-)Speicher behält. -1 = bis Ollama endet.
KEEP_ALIVE_CHOICES: dict[str, str | int] = {"30m": "30m", "2h": "2h", "24h": "24h", "immer": -1}
LOAD_THRESHOLD = 0.5  # Sekunden Ladezeit, ab denen eine Antwort als „Modell neu geladen“ gilt


def keep_alive_value(core) -> str | int:
    """Wert für Ollamas ``keep_alive`` aus der Einstellung (Standard: immer geladen lassen)."""
    try:
        raw = (core.get("local_keep_alive") or "immer").strip().lower()
    except Exception:  # noqa: BLE001 – Datenbank (noch) nicht offen
        raw = "immer"
    return KEEP_ALIVE_CHOICES.get(raw, -1)
BLOCKED = ("Im Lokal-Modus gehen keine Daten an {label}. {what} ist darum gerade nicht verfügbar – im Standard-Modus "
           "wieder.")


class OllamaChat(Provider):
    """Eine Ollama-Instanz über ihre eigene Schnittstelle ``/api/chat`` (Streaming, Werkzeuge, Bilder).

    Die eigene statt der OpenAI-kompatiblen Schnittstelle, weil nur sie die Größe des Kontextfensters (``num_ctx``)
    annimmt und das Nachdenken von Reasoning-Modellen getrennt vom Antworttext liefert."""

    id = "ollama"
    label = "Lokal (Ollama)"

    def __init__(self, base_url: str, transport=None, label: str | None = None, num_ctx: int = 16384,
                 think: bool | None = None, keep_alive: str | int | None = KEEP_ALIVE, token: str | None = None):
        super().__init__("", base_url, transport)
        self.token = token or ""  # Zugangsschlüssel eines Ægis KI-Rechners (aegis/rechner)
        self.num_ctx = num_ctx
        self.think = think  # None: wie das Modell es von sich aus macht; False: ohne Denkphase antworten
        self.keep_alive = keep_alive
        if label:
            self.label = label

    @property
    def configured(self) -> bool:
        return bool(self.base_url)

    @staticmethod
    def wire(messages: list[dict]) -> list[dict]:
        out = []
        for m in messages:
            content = m.get("content")
            item: dict = {"role": m["role"], "content": content if isinstance(content, str) else ""}
            if isinstance(content, list):  # OpenAI-Form mit Bildern → Text + Bilder (base64)
                item["content"] = "".join(p.get("text", "") for p in content if isinstance(p, dict) and p.get("type") == "text")
                images = []
                for part in content:
                    url = (part.get("image_url") or {}) if isinstance(part, dict) else {}
                    url = url.get("url", "") if isinstance(url, dict) else str(url or "")
                    if url.startswith("data:") and "," in url:
                        images.append(url.split(",", 1)[1])
                if images:
                    item["images"] = images
            if m["role"] == "assistant" and m.get("tool_calls"):
                item["tool_calls"] = [{"function": {"name": c.name, "arguments": c.arguments}} for c in m["tool_calls"]]
            if m["role"] == "tool":
                item["tool_name"] = m.get("name", "")
            out.append(item)
        return out

    async def chat(self, model, messages, tools=None, on_delta=None, temperature=0.3) -> ChatResult:
        try:
            return await self._chat(model, messages, tools, on_delta, temperature)
        except LLMError as exc:
            text = str(exc).lower()
            if tools and "does not support tools" in text:  # z. B. Gemma: dann eben ohne Werkzeuge antworten
                return await self.chat(model, messages, None, on_delta, temperature)
            if self.think is not None and "does not support thinking" in text:  # Modell ohne Denkmodus
                self.think = None
                return await self.chat(model, messages, tools, on_delta, temperature)
            if "not found" in text and "model" in text:
                raise LLMError(f"Das lokale Modell „{model}“ liegt auf diesem Rechner nicht (mehr). Unter Lokale KI "
                               "lässt es sich herunterladen.") from exc
            raise

    async def _chat(self, model, messages, tools, on_delta, temperature) -> ChatResult:
        import json

        import httpx

        from .base import ToolCall, http_error

        payload: dict = {"model": model, "messages": self.wire(messages), "stream": True,
                         "options": {"temperature": temperature, "num_ctx": self.num_ctx}}
        if tools:
            payload["tools"] = [{"type": "function", "function": t} for t in tools]
        think = think_value(model, self.think)
        if think is not None:
            payload["think"] = think
        if self.keep_alive is not None and self.keep_alive != "":
            payload["keep_alive"] = self.keep_alive
        result = ChatResult()
        try:
            headers = {"Authorization": f"Bearer {self.token}"} if self.token else {}
            async with httpx.AsyncClient(timeout=httpx.Timeout(900.0, connect=5.0), transport=self._transport,
                                         headers=headers) as client:
                async with client.stream("POST", f"{self.base_url}/api/chat", json=payload) as response:
                    if response.status_code >= 400:
                        await response.aread()
                        if response.status_code == 401 and self.token:
                            raise LLMError(f"{self.label}: Der KI-Rechner kennt dieses Ægis nicht (mehr) – bitte unter "
                                           "Lokale KI neu koppeln. Im Lokal-Modus schickt Ægis nichts in die Cloud.")
                        raise http_error(self.label, response)
                    async for line in response.aiter_lines():
                        if not line.strip():
                            continue
                        try:
                            chunk = json.loads(line)
                        except ValueError:
                            continue
                        if chunk.get("error"):
                            raise LLMError(f"{self.label}: {str(chunk['error'])[:300]}")
                        message = chunk.get("message") or {}
                        text = message.get("content") or ""
                        if text:
                            result.text += text
                            if on_delta:
                                await on_delta(text)
                        for call in message.get("tool_calls") or []:
                            fn = call.get("function") or {}
                            args = fn.get("arguments")
                            if isinstance(args, str):
                                try:
                                    args = json.loads(args or "{}")
                                except ValueError:
                                    args = {}
                            if fn.get("name"):
                                result.tool_calls.append(ToolCall(call.get("id") or f"lokal{len(result.tool_calls):04d}",
                                                                  fn["name"], args if isinstance(args, dict) else {}))
                        if chunk.get("done"):
                            result.prompt_tokens = chunk.get("prompt_eval_count")
                            result.completion_tokens = chunk.get("eval_count")
                            if chunk.get("load_duration") is not None:  # Nanosekunden; fast 0 = war schon geladen
                                result.load_seconds = round(int(chunk.get("load_duration") or 0) / 1e9, 1)
        except httpx.HTTPError as exc:
            raise LLMError(f"{self.label} ist nicht erreichbar: {exc.__class__.__name__}") from exc
        result.text = strip_thinking(result.text)  # Nachdenken im Antworttext (je nach Modell/Ollama-Version)
        return result


def think_value(model: str, think: bool | None) -> bool | str | None:
    """Wert für Ollamas Feld ``think``. gpt-oss kennt kein Aus, nur Stufen – dort heißt „aus“ „low“."""
    if think is None:
        return None
    if "gpt-oss" in (model or "").lower():
        return "medium" if think else "low"
    return bool(think)


class LocalProvider(Provider):
    """Das lokale Modell – egal, auf welchem Rechner es gerade läuft."""

    id = "ollama"
    label = LABEL

    def __init__(self, core: "Core", forced_model: str | None = None):
        super().__init__()
        self.core = core
        self.forced_model = forced_model  # Umleitung: immer das Modell des Lokal-Modus, egal was verlangt wurde

    @property
    def configured(self) -> bool:
        return bool(self.forced_model or self.core.get("local_model"))

    def _model(self, model: str) -> str:
        chosen = self.forced_model or model or self.core.get("local_model")
        if not chosen:
            raise LLMError("Für den Lokal-Modus ist noch kein Modell gewählt. Unter Lokale KI ein Modell herunterladen "
                           "und auswählen.")
        return chosen

    async def chat(self, model: str, messages: list[dict], tools: list[dict] | None = None,
                   on_delta: OnDelta = None, temperature: float = 0.3, think: bool | None = None) -> ChatResult:
        """``think``: False = ohne Denkphase antworten (schnell), True = nachdenken, None = wie das Modell will."""
        from ..localai.service import local_ai

        return await local_ai(self.core).chat(self._model(model), messages, tools, on_delta, temperature, think=think)

    supports_embeddings = True
    redirected = False  # True: steht im Lokal-Modus für einen Cloud-Anbieter (dessen Embeddings gibt es lokal nicht)

    async def embed(self, model: str, texts: list[str]) -> list[list[float]]:
        """Lokale Wissensdatenbanken: Vektoren mit einem Embedding-Modell auf dem eigenen Rechner (z. B.
        qwen3-embedding). Als Ersatz für einen Cloud-Anbieter gesperrt – dessen Vektoren passen nicht zu lokalen."""
        if self.redirected or not model:
            raise LLMError(BLOCKED.format(label="Cloud-Anbieter", what="Die Bedeutungssuche (Embeddings)")
                           + " Ægis sucht dann nach Stichwörtern.")
        from ..localai.service import local_ai

        return await local_ai(self.core).embed(model, texts)

    async def ocr(self, model: str, data: bytes, mime: str) -> list[str]:
        raise LLMError(BLOCKED.format(label="Mistral", what="Die Texterkennung"))

    async def list_models(self) -> list[str]:
        from ..localai.service import local_ai

        return await local_ai(self.core).installed_names()


def redirect(core: "Core", provider: Provider) -> Provider:
    """Lokal-Modus: statt des Cloud-Anbieters das lokale Modell (gleiche Schnittstelle)."""
    local = LocalProvider(core, forced_model=core.get("local_model") or None)
    local.redirected = True
    local.label = f"{LABEL} statt {provider.label}"
    return local
