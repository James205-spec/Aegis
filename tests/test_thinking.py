"""Denkprozesse der Modelle bleiben im Chat unsichtbar (aegis/llm/thinking.py) – in der fertigen Antwort und beim
Mitschreiben, egal wie das Modell sein Nachdenken markiert."""
from __future__ import annotations

import json

import pytest

from aegis.llm.thinking import StreamFilter, strip
from aegis.localai.service import local_ai

from .conftest import ask
from .ollama_fake import FakeOllama

CASES = [
    ("<think>hm, user says hi</think>\n\nHallo!", "Hallo!"),
    ("<think>\nOkay.\n</think>\n\n<think>\n\n</think>Hallo!", "Hallo!"),
    ("Okay, the user greets me. </think>\n\nHallo Robin!", "Hallo Robin!"),
    ("Hallo Robin! Wie kann ich helfen?\n\nthinking", "Hallo Robin! Wie kann ich helfen?"),
    ("Hallo!\n...done thinking.", "Hallo!"),
    ("Hallo Robin!</think>", "Hallo Robin!"),
    ("Okay, the user says hi. I should greet back.</think>", ""),
    ("Hallo! <think>noch am Überlegen", "Hallo!"),
    ("Thinking...\nThe user wants X.\n...done thinking.\n\nHier ist X.", "Hier ist X."),
    ("<|channel|>analysis<|message|>User says hi.<|end|><|start|>assistant<|channel|>final<|message|>Hallo!", "Hallo!"),
    ("analysisUser says hi.assistantfinalHallo!", "Hallo!"),
    ("[THINK]kurz überlegen[/THINK]Antwort", "Antwort"),
    ("<Thinking>x</Thinking>Ja.", "Ja."),
    ("<reasoning type='x'>y</reasoning>Nein.", "Nein."),
    ("Die Formel a < b gilt [1].", "Die Formel a < b gilt [1]."),
    ("Ich denke über thinking nach.", "Ich denke über thinking nach."),
    ("**Wichtig:** Code `<div>` bleibt.", "**Wichtig:** Code `<div>` bleibt."),
]


@pytest.mark.parametrize(("raw", "want"), CASES)
def test_strip(raw, want):
    assert strip(raw) == want


def feed(chunks: list[str]) -> tuple[str, list[str]]:
    flt, shown, resets = StreamFilter(), "", []
    for chunk in chunks:
        visible = flt.feed(chunk)
        if flt.reset is not None:
            shown = flt.reset
            resets.append(flt.reset)
        shown += visible
    return shown, resets


def test_stream_never_shows_tagged_thinking():
    flt, seen = StreamFilter(), []
    for chunk in ["<thi", "nk>Der Nutzer ", "grüßt.</th", "ink>\n\nHal", "lo!"]:
        seen.append(flt.feed(chunk))
        assert flt.reset is None
    assert "".join(seen) == "Hallo!" and not any("Nutzer" in s for s in seen)


def test_stream_holds_back_what_looks_like_thinking():
    flt, seen = StreamFilter(), []
    for chunk in ["Okay, the user ", "says hi. ", "</think>", "\n\nHallo ", "Robin!"]:
        seen.append(flt.feed(chunk))
    assert "".join(seen) == "Hallo Robin!" and seen[:3] == ["", "", ""]


def test_stream_takes_back_unrecognised_thinking():
    shown, resets = feed(["Kurz gesagt: ", "Gruß erwidern. ", "</think>", "\n\nHallo ", "Robin!"])
    assert shown == "Hallo Robin!" and resets == [""]


def test_stream_hides_open_block_at_the_end_and_partial_markers():
    shown, _ = feed(["Hallo! ", "<", "think>noch nicht fertig"])
    assert shown.strip() == "Hallo!"
    shown, _ = feed(["a ", "<", " b"])
    assert shown == "a < b"


@pytest.fixture
def lokal(admin, core, tmp_path, monkeypatch):
    from aegis.localai import hardware

    path = tmp_path / "hw.json"
    path.write_text(json.dumps({"chip": "M3 Pro", "ram_gb": 36.0, "bandwidth_gbs": 150.0, "apple_silicon": True}))
    monkeypatch.setenv("AEGIS_HARDWARE_FIXTURE", str(path))
    hardware._CACHE.clear()
    fake = FakeOllama({"qwen3:8b": 5.2})
    core.http_transport = fake.transport()
    local_ai(core).forget_nodes()
    assert admin.post("/api/lokal/modus", json={"mode": "lokal", "model": "qwen3:8b"}).status_code == 200
    return admin, fake


def visible_text(events: list[dict]) -> list[str]:
    """Was der Nutzer während des Schreibens nacheinander zu sehen bekommt."""
    shown, states = "", []
    for event in events:
        if event["type"] == "delta":
            shown += event["text"]
        elif event["type"] == "reset":
            shown = event["text"]
        else:
            continue
        states.append(shown)
    return states


@pytest.mark.parametrize("mode", ["tags", "trailing"])
def test_chat_never_shows_thinking(lokal, mode):
    client, fake = lokal
    fake.leak_thinking = mode
    message, events = ask(client, "Hallo")
    assert message["content"] == "Hallo Ada! Schön, dass du da bist – wobei kann ich helfen?"
    for state in visible_text(events):
        assert "the user" not in state and "think" not in state.lower()


def test_chat_takes_back_thinking_without_opening_tag(lokal):
    client, fake = lokal
    fake.leak_thinking = "orphan"
    message, events = ask(client, "Hallo")
    assert message["content"].startswith("Hallo Ada!") and "user" not in message["content"]
    states = visible_text(events)
    assert states[-1] == message["content"] and not any("user" in state for state in states)


def test_only_thinking_asks_once_more_without_thinking(lokal):
    client, fake = lokal
    fake.script = [{"chunks": ["Okay, the user asks about the weather. ", "I should say I can't know."], "text": "</think>"},
                   {"text": "Das Wetter kann ich lokal nicht abrufen."}]
    message, _ = ask(client, "Wie wird das Wetter morgen in Kiel?")
    assert message["content"] == "Das Wetter kann ich lokal nicht abrufen."
    chats = [b for _, p, b in fake.requests if p == "/api/chat"]
    assert len(chats) == 2 and chats[1]["think"] is False
    assert message["meta"]["usage"]["calls"] == 2


def test_note_before_tools_without_thinking(lokal, core):
    client, fake = lokal
    fake.script = [{"text": "<think>Ich brauche die Aufgabenliste.</think>Ich schaue nach.", "tool": "list_todos"},
                   {"text": "Du hast keine offenen Aufgaben."}]
    message, events = ask(client, "Zeig meine Aufgaben")
    notes = [e["text"] for e in events if e["type"] == "note"]
    assert notes == ["Ich schaue nach."] and message["content"] == "Du hast keine offenen Aufgaben."
