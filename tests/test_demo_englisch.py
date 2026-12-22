"""English demo world (nightly list V1): the demo model follows the language note like a real model would – it
understands a few English prompts and answers through the server's English catalog."""
from __future__ import annotations

import asyncio
import json
import re

from aegis import servertext
from aegis.llm.local import DemoProvider

TOOLS = [{"name": n} for n in ("search_knowledge", "web_search", "create_todo", "list_todos", "remember",
                               "osint_company", "osint_dossier_create")]
GERMAN = re.compile(r"[äöüßÄÖÜ]|\b(?:Dazu|habe|gefunden|Unterlagen|Aufgabe|Erledigt|Gemerkt|Websuche|offen|fällig)\b")


def _messages(question: str, lang: str) -> list[dict]:
    return servertext.with_language_note([{"role": "system", "content": "Du bist Ægis."},
                                          {"role": "user", "content": question}], lang)


def _turn(question: str, lang: str = "en", result: dict | None = None):
    demo = DemoProvider()
    first = asyncio.run(demo.chat("aegis-demo", _messages(question, lang), TOOLS))
    if result is None:
        return first
    call = first.tool_calls[0]
    follow = [*_messages(question, lang), {"role": "assistant", "content": ""},
              {"role": "tool", "name": call.name, "content": json.dumps(result)}]
    return call, asyncio.run(demo.chat("aegis-demo", follow, TOOLS)).text


def test_the_demo_model_reads_the_language_note():
    assert servertext.noted_language(_messages("Hi", "en")) == "en"
    assert servertext.noted_language(_messages("Hallo", "de")) == "de"


def test_english_prompts_reach_the_same_tools_with_the_users_own_values():
    calls = {q: _turn(q).tool_calls[0] for q in (
        "Search online for trends in sustainable packaging", "Add a task: call the landlord",
        "Remember that our fiscal year starts in April", "Show my open tasks", "Check the company Polar Freight Ltd",
        "How many vacation days do I get?")}
    assert [(c.name, c.arguments) for c in calls.values()] == [
        ("web_search", {"query": "trends in sustainable packaging"}),
        ("create_todo", {"title": "Call the landlord"}),
        ("remember", {"fact": "our fiscal year starts in April"}),
        ("list_todos", {}),
        ("osint_company", {"name": "Polar Freight Ltd", "purpose": "lieferantenpruefung"}),
        ("search_knowledge", {"query": "How many vacation days do I get?"}),
    ]


def test_english_answers_have_no_german_left():
    hits = {"treffer": [{"text": "All employees are entitled to 30 days of vacation per calendar year. The office "
                                 "opens at 8. Unused vacation expires on March 31 of the following year.",
                         "quelle": "1"}]}
    _, knowledge = _turn("How many vacation days do I get and when does unused vacation expire?", result=hits)
    assert knowledge.startswith("Here is what I found in the documents:")
    assert "30 days of vacation" in knowledge and "March 31" in knowledge and "office opens" not in knowledge
    answers = [
        knowledge,
        _turn("Hello").text,
        _turn("Search online for packaging", result={"treffer": []})[1],
        _turn("Add a task: call the landlord", result={"titel": "Call the landlord", "id": 4})[1],
        _turn("Remember that X", result={"gemerkt": "X"})[1],
        _turn("Show my open tasks", result={"todos": [{"titel": "Call the landlord", "status": "offen",
                                                       "faellig": "2026-12-24"}]})[1],
        _turn("Show my open tasks", result={"todos": []})[1],
    ]
    for answer in answers:
        assert not GERMAN.search(answer), answer
    assert answers[5].endswith("- **Call the landlord** – open, due 2026-12-24")


def test_german_stays_german():
    assert _turn("Hallo", "de").text.startswith("Hallo! Ich bin Ægis im **Demo-Modus**")
    _, answer = _turn("Zeig meine Aufgaben", "de", {"todos": [{"titel": "Vermieter anrufen", "status": "in_arbeit"}]})
    assert answer.endswith("- **Vermieter anrufen** – in Arbeit")
    assert _turn("Add a task: call the landlord", "de").tool_calls[0].name != "create_todo"  # English only when chosen
