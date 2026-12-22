"""AI answers in the user's language (nightly list L4f): every model call gets a closing note in its system message."""
from __future__ import annotations

import asyncio

from aegis import llm, servertext
from aegis.llm.base import ChatResult, Provider


class Recorder(Provider):
    id = "demo"

    def __init__(self):
        super().__init__()
        self.seen: list[list[dict]] = []

    async def chat(self, model, messages, tools=None, on_delta=None, temperature=0.3, **extra):
        self.seen.append(messages)
        return ChatResult(text="ok")


def test_the_note_closes_the_system_message_only_for_other_languages():
    messages = [{"role": "system", "content": "Du bist Ægis."}, {"role": "user", "content": "Hallo"}]
    assert servertext.with_language_note(messages) is messages  # German: nothing changes
    with servertext.using("en"):
        noted = servertext.with_language_note(messages)
        assert noted[0]["content"].startswith("Du bist Ægis.\n\nLanguage: the user has chosen English.")
        assert noted[1] == messages[1] and messages[0]["content"] == "Du bist Ægis."  # the original stays
        assert servertext.with_language_note(noted) == noted  # never twice
        bare = servertext.with_language_note([{"role": "user", "content": "Hi"}])
        assert bare[0]["role"] == "system" and "English" in bare[0]["content"] and bare[1]["content"] == "Hi"


def test_every_provider_from_get_provider_passes_the_language_on(core, monkeypatch):
    made: list[Recorder] = []
    monkeypatch.setattr(llm, "_provider", lambda core, pid: made.append(Recorder()) or made[-1])
    provider = llm.get_provider(core, "demo")
    raw = llm.get_provider(core, "demo", raw=True)  # checking a stored key: no note

    async def ask():
        await provider.chat("m", [{"role": "system", "content": "Regeln"}, {"role": "user", "content": "Frage"}])
        with servertext.using("en"):
            await provider.chat("m", [{"role": "system", "content": "Regeln"}, {"role": "user", "content": "Question"}])
            await raw.chat("m", [{"role": "system", "content": "Regeln"}])

    asyncio.run(ask())
    assert made[0].seen[0][0]["content"] == "Regeln"
    assert made[0].seen[1][0]["content"].startswith("Regeln\n\nLanguage: the user has chosen English.")
    assert made[1].seen[0][0]["content"] == "Regeln"


def test_a_task_started_in_english_keeps_english_for_its_model_calls():
    seen = []

    async def job():
        seen.append(servertext.with_language_note([{"role": "user", "content": "x"}]))

    async def request():
        with servertext.using("en"):
            task = asyncio.create_task(job())  # a background job copies the language of the request that started it
        await task

    asyncio.run(request())
    assert seen[0][0]["role"] == "system" and "English" in seen[0][0]["content"]
