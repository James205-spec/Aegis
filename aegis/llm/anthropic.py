"""Adapter für die Anthropic Messages API (Claude)."""
from __future__ import annotations

import httpx

from .base import ChatResult, LLMError, OnDelta, Provider, ToolCall, http_error


def _to_wire(messages: list[dict]) -> tuple[str, list[dict]]:
    system_parts: list[str] = []
    out: list[dict] = []
    for m in messages:
        role = m["role"]
        if role == "system":
            system_parts.append(m["content"])
        elif role == "assistant":
            blocks: list[dict] = []
            if m.get("content"):
                blocks.append({"type": "text", "text": m["content"]})
            for call in m.get("tool_calls") or []:
                blocks.append({"type": "tool_use", "id": call.id, "name": call.name, "input": call.arguments})
            out.append({"role": "assistant", "content": blocks or [{"type": "text", "text": "…"}]})
        elif role == "tool":
            block = {"type": "tool_result", "tool_use_id": m["tool_call_id"], "content": m["content"]}
            # Tool-Ergebnisse gehören gesammelt in eine einzige user-Nachricht.
            if out and out[-1]["role"] == "user" and isinstance(out[-1]["content"], list) \
                    and out[-1]["content"] and out[-1]["content"][0]["type"] == "tool_result":
                out[-1]["content"].append(block)
            else:
                out.append({"role": "user", "content": [block]})
        else:
            out.append({"role": "user", "content": m["content"]})
    return "\n\n".join(system_parts), out


class AnthropicProvider(Provider):
    id = "anthropic"
    label = "Anthropic (Claude)"
    default_base_url = "https://api.anthropic.com/v1"

    def __init__(self, api_key: str = "", base_url: str = "", transport=None):
        super().__init__(api_key, base_url or self.default_base_url, transport)

    def _headers(self) -> dict:
        return {"x-api-key": self.api_key, "anthropic-version": "2023-06-01", "content-type": "application/json"}

    def _check(self) -> None:
        if not self.configured:
            raise LLMError(
                "Für Anthropic ist noch kein API-Key hinterlegt. "
                "Ein Administrator kann ihn unter Einstellungen → Schlüssel & Zugänge eintragen."
            )

    async def chat(self, model: str, messages: list[dict], tools: list[dict] | None = None,
                   on_delta: OnDelta = None, temperature: float = 0.3) -> ChatResult:
        self._check()
        system, wire = _to_wire(messages)
        payload: dict = {"model": model, "max_tokens": 4096, "messages": wire}
        if system:
            payload["system"] = system
        if tools:
            payload["tools"] = [
                {"name": t["name"], "description": t["description"], "input_schema": t["parameters"]} for t in tools
            ]
        try:
            async with self.client() as client:
                response = await client.post(f"{self.base_url}/messages", headers=self._headers(), json=payload)
        except httpx.HTTPError as exc:
            raise LLMError(f"Anthropic ist nicht erreichbar: {exc.__class__.__name__}") from exc
        if response.status_code >= 400:
            raise http_error(self.label, response)
        body = response.json()
        result = ChatResult()
        for block in body.get("content", []):
            if block.get("type") == "text":
                result.text += block.get("text", "")
            elif block.get("type") == "tool_use":
                result.tool_calls.append(ToolCall(block["id"], block["name"], block.get("input") or {}))
        usage = body.get("usage") or {}
        result.prompt_tokens = usage.get("input_tokens")
        result.completion_tokens = usage.get("output_tokens")
        if result.text and on_delta:
            await on_delta(result.text)
        return result

    async def list_models(self) -> list[str]:
        self._check()
        try:
            async with self.client(30) as client:
                response = await client.get(f"{self.base_url}/models", headers=self._headers())
        except httpx.HTTPError as exc:
            raise LLMError(f"Anthropic ist nicht erreichbar: {exc.__class__.__name__}") from exc
        if response.status_code >= 400:
            raise http_error(self.label, response)
        return sorted(m["id"] for m in response.json().get("data", []))
