"""Gemeinsame Schnittstelle aller LLM-Anbieter.

Intern verwendet Ægis ein einheitliches Nachrichtenformat::

    {"role": "system" | "user" | "assistant" | "tool", "content": str,
     "tool_calls": [ToolCall, ...],        # nur assistant
     "tool_call_id": str, "name": str}     # nur tool

Die Adapter übersetzen dieses Format in das des jeweiligen Anbieters.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Awaitable, Callable

import httpx

OnDelta = Callable[[str], Awaitable[None]] | None


class LLMError(Exception):
    """Fehler eines Anbieters mit einer für Nutzer verständlichen Meldung."""


@dataclass
class ToolCall:
    id: str
    name: str
    arguments: dict[str, Any]


@dataclass
class ChatResult:
    text: str = ""
    tool_calls: list[ToolCall] = field(default_factory=list)
    prompt_tokens: int | None = None
    completion_tokens: int | None = None
    node: str = ""  # lokale Modelle: Rechner, der geantwortet hat (aegis/localai/service.py)
    load_seconds: float | None = None  # lokale Modelle: so lange hat Ollama das Modell erst laden müssen (0 = war geladen)


def estimate_tokens(text: str) -> int:
    """Grobe Schätzung (deutsche Texte: etwa 3,6 Zeichen je Token)."""
    return 0 if not text else max(1, round(len(text) / 3.6))


class Provider:
    id = "base"
    label = "Basis"
    supports_embeddings = False

    def __init__(self, api_key: str = "", base_url: str = "", transport: httpx.AsyncBaseTransport | None = None):
        self.api_key = api_key
        self.base_url = base_url.rstrip("/")
        self._transport = transport

    def client(self, timeout: float = 120.0) -> httpx.AsyncClient:
        return httpx.AsyncClient(timeout=httpx.Timeout(timeout, connect=15.0), transport=self._transport)

    @property
    def configured(self) -> bool:
        return bool(self.api_key)

    async def chat(self, model: str, messages: list[dict], tools: list[dict] | None = None,
                   on_delta: OnDelta = None, temperature: float = 0.3) -> ChatResult:
        raise NotImplementedError

    async def embed(self, model: str, texts: list[str]) -> list[list[float]]:
        raise LLMError(f"{self.label} bietet keine Embeddings an.")

    async def list_models(self) -> list[str]:
        return []


def http_error(label: str, response: httpx.Response) -> LLMError:
    """Übersetzt HTTP-Fehler der Anbieter in verständliche Meldungen."""
    try:
        data = response.json()
        detail = data.get("message") or data.get("error") or data.get("detail") or ""
        if isinstance(detail, dict):
            detail = detail.get("message") or str(detail)
    except ValueError:
        detail = response.text[:300]
    code = response.status_code
    if code in (401, 403):
        return LLMError(f"{label}: Der API-Key wurde abgelehnt ({code}). Bitte in den Einstellungen prüfen.")
    if code in (400, 404, 422) and "model" in str(detail).lower():
        return LLMError(f"{label} hat das Modell nicht angenommen ({code}): {str(detail)[:200]} – bitte die "
                        "Modellkennung prüfen. Einstellungen → KI-Anbieter → „Verbindung testen“ zeigt die Modelle, "
                        "die Ihr Zugang umfasst.")
    if code == 429:
        return LLMError(f"{label}: Anfragelimit erreicht (429). Bitte kurz warten. {detail}".strip())
    return LLMError(f"{label}: Fehler {code}. {detail}".strip())
