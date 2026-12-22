"""LLM-Adapter: Mistral/OpenAI-kompatibel, Anthropic, eigene Endpunkte. Alle HTTP-Aufrufe sind nachgestellt."""
from __future__ import annotations

import asyncio
import json

import httpx
import pytest

from aegis.llm import LLMError, ToolCall, context_window, get_provider
from aegis.llm.anthropic import AnthropicProvider
from aegis.llm.local import DemoProvider, local_embedding
from aegis.llm.openai_compat import MistralProvider, OpenAICompatProvider, OpenAIProvider

TOOLS = [{"name": "calculate", "description": "Rechnet", "parameters": {
    "type": "object", "properties": {"expression": {"type": "string"}}, "required": ["expression"]}}]


def _sse(chunks: list[dict]) -> httpx.Response:
    body = "".join(f"data: {json.dumps(c)}\n\n" for c in chunks) + "data: [DONE]\n\n"
    return httpx.Response(200, content=body.encode(), headers={"content-type": "text/event-stream"})


def test_openai_stream_with_fragmented_tool_arguments():
    seen = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["body"] = json.loads(request.content)
        seen["auth"] = request.headers["authorization"]
        return _sse([
            {"choices": [{"delta": {"content": "Ich rechne "}}]},
            {"choices": [{"delta": {"content": "kurz."}}]},
            {"choices": [{"delta": {"tool_calls": [{"index": 0, "id": "call_1", "function": {
                "name": "calculate", "arguments": "{\"expr"}}]}}]},
            {"choices": [{"delta": {"tool_calls": [{"index": 0, "function": {"arguments": "ession\": \"2*21\"}"}}]}}]},
            {"choices": [], "usage": {"prompt_tokens": 50, "completion_tokens": 9}},
        ])

    deltas: list[str] = []

    async def on_delta(text: str) -> None:
        deltas.append(text)

    provider = OpenAIProvider("sk-test", transport=httpx.MockTransport(handler))
    result = asyncio.run(provider.chat("gpt-4o", [{"role": "user", "content": "2*21?"}], TOOLS, on_delta))
    assert result.text == "Ich rechne kurz." and deltas == ["Ich rechne ", "kurz."]
    assert result.tool_calls == [ToolCall("call_1", "calculate", {"expression": "2*21"})]
    assert (result.prompt_tokens, result.completion_tokens) == (50, 9)
    assert seen["auth"] == "Bearer sk-test"
    assert seen["body"]["stream_options"] == {"include_usage": True}
    assert seen["body"]["tools"][0] == {"type": "function", "function": TOOLS[0]}


def test_mistral_request_format_and_history_conversion():
    seen = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["url"] = str(request.url)
        seen["body"] = json.loads(request.content)
        return _sse([{"choices": [{"delta": {"content": [{"type": "text", "text": "42"}]}}]}])

    provider = MistralProvider("key", transport=httpx.MockTransport(handler))
    messages = [
        {"role": "system", "content": "System"},
        {"role": "user", "content": "2*21?"},
        {"role": "assistant", "content": "", "tool_calls": [ToolCall("abc123XYZ", "calculate", {"expression": "2*21"})]},
        {"role": "tool", "tool_call_id": "abc123XYZ", "name": "calculate", "content": "{\"ergebnis\": 42}"},
    ]
    result = asyncio.run(provider.chat("mistral-large-latest", messages, TOOLS))
    assert result.text == "42"
    assert seen["url"] == "https://api.mistral.ai/v1/chat/completions"
    assert "stream_options" not in seen["body"]
    wire = seen["body"]["messages"]
    assert wire[2]["tool_calls"][0] == {"id": "abc123XYZ", "type": "function", "function": {
        "name": "calculate", "arguments": "{\"expression\": \"2*21\"}"}}
    assert wire[3] == {"role": "tool", "tool_call_id": "abc123XYZ", "name": "calculate",
                       "content": "{\"ergebnis\": 42}"}


def test_embeddings_are_batched_and_ordered():
    batches = []

    def handler(request: httpx.Request) -> httpx.Response:
        texts = json.loads(request.content)["input"]
        batches.append(len(texts))
        data = [{"index": i, "embedding": [float(len(t))]} for i, t in enumerate(texts)]
        return httpx.Response(200, json={"data": list(reversed(data))})

    provider = MistralProvider("key", transport=httpx.MockTransport(handler))
    texts = ["x" * (i + 1) for i in range(70)]
    vectors = asyncio.run(provider.embed("mistral-embed", texts))
    assert batches == [32, 32, 6]
    assert [v[0] for v in vectors] == [float(i + 1) for i in range(70)]


@pytest.mark.parametrize("status, expected", [(401, "API-Key wurde abgelehnt"), (429, "Anfragelimit"),
                                              (500, "Fehler 500")])
def test_http_errors_become_readable_messages(status, expected):
    transport = httpx.MockTransport(lambda r: httpx.Response(status, json={"message": "kaputt"}))
    provider = MistralProvider("key", transport=transport)
    with pytest.raises(LLMError, match=expected):
        asyncio.run(provider.chat("mistral-large-latest", [{"role": "user", "content": "Hi"}]))


def test_network_failure_becomes_llm_error():
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("offline")

    provider = MistralProvider("key", transport=httpx.MockTransport(handler))
    with pytest.raises(LLMError, match="nicht erreichbar"):
        asyncio.run(provider.chat("mistral-large-latest", [{"role": "user", "content": "Hi"}]))


def test_provider_without_key_refuses_politely():
    with pytest.raises(LLMError, match="kein API-Key"):
        asyncio.run(MistralProvider("").chat("mistral-large-latest", [{"role": "user", "content": "Hi"}]))
    with pytest.raises(LLMError, match="kein API-Key"):
        asyncio.run(AnthropicProvider("").chat("claude-sonnet-5-5", [{"role": "user", "content": "Hi"}]))


def test_anthropic_request_and_response_conversion():
    seen = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["headers"] = request.headers
        seen["body"] = json.loads(request.content)
        return httpx.Response(200, json={
            "content": [{"type": "text", "text": "Ich prüfe das."},
                        {"type": "tool_use", "id": "toolu_2", "name": "calculate", "input": {"expression": "3+3"}}],
            "usage": {"input_tokens": 120, "output_tokens": 30},
        })

    provider = AnthropicProvider("sk-ant-test", transport=httpx.MockTransport(handler))
    messages = [
        {"role": "system", "content": "Du bist Ægis."},
        {"role": "user", "content": "Rechne"},
        {"role": "assistant", "content": "Moment", "tool_calls": [
            ToolCall("toolu_0", "calculate", {"expression": "1+1"}),
            ToolCall("toolu_1", "calculate", {"expression": "2+2"})]},
        {"role": "tool", "tool_call_id": "toolu_0", "name": "calculate", "content": "2"},
        {"role": "tool", "tool_call_id": "toolu_1", "name": "calculate", "content": "4"},
    ]
    result = asyncio.run(provider.chat("claude-sonnet-5-5", messages, TOOLS))
    assert result.text == "Ich prüfe das."
    assert result.tool_calls == [ToolCall("toolu_2", "calculate", {"expression": "3+3"})]
    assert (result.prompt_tokens, result.completion_tokens) == (120, 30)

    assert seen["headers"]["x-api-key"] == "sk-ant-test" and seen["headers"]["anthropic-version"] == "2023-06-01"
    body = seen["body"]
    assert body["system"] == "Du bist Ægis." and body["max_tokens"] == 4096
    assert body["tools"][0] == {"name": "calculate", "description": "Rechnet", "input_schema": TOOLS[0]["parameters"]}
    assert [m["role"] for m in body["messages"]] == ["user", "assistant", "user"]
    assert body["messages"][1]["content"][1] == {"type": "tool_use", "id": "toolu_0", "name": "calculate",
                                                 "input": {"expression": "1+1"}}
    # beide Tool-Ergebnisse stehen gemeinsam in einer user-Nachricht
    assert [b["tool_use_id"] for b in body["messages"][2]["content"]] == ["toolu_0", "toolu_1"]


def test_custom_openai_compatible_endpoint(admin, core):
    seen = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["url"] = str(request.url)
        if request.url.path.endswith("/models"):
            return httpx.Response(200, json={"data": [{"id": "llama3.3"}, {"id": "qwen3"}]})
        return _sse([{"choices": [{"delta": {"content": "lokal"}}]}])

    core.http_transport = httpx.MockTransport(handler)
    admin.put("/api/settings", json={"custom_base_url": "http://localhost:11434/v1", "custom_label": "Ollama",
                                     "custom_models": "llama3.3"})
    provider = get_provider(core, "custom")
    assert isinstance(provider, OpenAICompatProvider) and provider.label == "Ollama" and provider.configured
    test = admin.post("/api/settings/test-provider", json={"provider": "custom"}).json()
    assert test["ok"] and test["models"] == ["llama3.3", "qwen3"]
    assert seen["url"] == "http://localhost:11434/v1/models"
    assert {"provider": "custom", "model": "llama3.3"}.items() <= admin.get("/api/models").json()[0].items()
    assert admin.put("/api/settings", json={"custom_base_url": "ftp://x"}).status_code == 422


def test_provider_test_reports_rejected_key(admin, core):
    core.http_transport = httpx.MockTransport(lambda r: httpx.Response(401, json={"message": "Unauthorized"}))
    admin.put("/api/settings", json={"mistral_api_key": "falsch"})
    result = admin.post("/api/settings/test-provider", json={"provider": "mistral"}).json()
    assert result["ok"] is False and "abgelehnt" in result["message"]


def test_context_window_table_and_override(admin, core):
    assert context_window(core, "mistral-large-latest") == 128_000
    assert context_window(core, "unbekanntes-modell") == 128_000
    admin.put("/api/settings", json={"context_windows": "mistral-large-latest=256000\nfoo=1"})
    assert context_window(core, "mistral-large-latest") == 256_000


def test_local_embedding_is_normalized_and_meaningful():
    a = local_embedding("Urlaubsanspruch der Mitarbeitenden")
    b = local_embedding("Wie viel Urlaub haben Mitarbeitende?")
    c = local_embedding("Rechnung für Serverhardware")
    assert len(a) == 384 and abs(sum(x * x for x in a) - 1) < 1e-6

    def dot(x, y):
        return sum(i * j for i, j in zip(x, y))

    assert dot(a, b) > dot(a, c) + 0.1


def test_demo_provider_needs_no_network():
    result = asyncio.run(DemoProvider().chat("aegis-demo", [{"role": "user", "content": "Hallo"}], []))
    assert "Demo-Modus" in result.text and result.tool_calls == []
