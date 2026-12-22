"""Citation check (roadmap R2): every sentence with a source is compared with the text of that source."""
from __future__ import annotations

import asyncio
import json
from collections import Counter

import httpx
import pytest

from aegis.agent.tools import TOOLS_BY_NAME, ToolContext
from aegis.rag import belege
from aegis.rag.messset import CHECK_CLAIMS, CLAIMS, DOCUMENTS

from .conftest import EMPLOYEE, ask, login_as, make_kb, make_user

LEAVE = "Alle Mitarbeitenden haben Anspruch auf 30 Tage Urlaub pro Kalenderjahr. Resturlaub verfällt am 31. März."
RENT = "Die Kaltmiete beträgt 6.400 Euro im Monat, dazu kommen 1.150 Euro Nebenkosten."


def one(sentence: str, texts: dict[int, str], question: str = "") -> belege.Claim:
    found = belege.check(sentence, texts, question)
    assert len(found) == 1
    return found[0]


# --- Splitting -----------------------------------------------------------------------------------------------------------
def test_sentences_with_marks_are_found_with_their_position():
    answer = ("Hallo! Der Urlaub beträgt 30 Tage [1]. Er verfällt am 31. März, z. B. bei Krankheit nicht. [2][3] Ohne Quelle.\n"
              "- **Miete:** 6.400 Euro [4]\n| Umsatz | 7,8 Mio. Euro [5] |\n```\nliste[1]\n```\nUnd `feld[2]` ist Code.")
    found = belege.claims(answer)
    assert [(c.text, c.marks) for c in found] == [
        ("Der Urlaub beträgt 30 Tage.", [1]), ("Er verfällt am 31. März, z. B. bei Krankheit nicht.", [2, 3]),
        ("Miete: 6.400 Euro", [4]), ("Umsatz 7,8 Mio. Euro", [5])]
    assert all(answer[start:end] == f"[{n}]" for c in found for n, (start, end) in zip(c.marks, c.spans))


# --- Rules ---------------------------------------------------------------------------------------------------------------
@pytest.mark.parametrize(("sentence", "status", "reason"), [
    ("Ihnen stehen 30 Tage Urlaub pro Jahr zu [1].", "belegt", ""),
    ("Ihnen stehen 28 Tage Urlaub pro Jahr zu [1].", "fehlt", "zahl"),
    ("Ihnen stehen dreißig Tage Urlaub pro Jahr zu [1].", "belegt", ""),
    ("Resturlaub verfällt am 31.3. [1].", "belegt", ""),
    ("Resturlaub verfällt am 30. April [1].", "fehlt", "zahl"),
    ("Resturlaub verfällt nicht am 31. März [1].", "offen", "verneinung"),
    ("Die Kaltmiete beträgt 6400 € [2].", "belegt", ""),
    ("Die Nebenkosten betragen 6.400 Euro [2].", "offen", "zuordnung"),
    ("Zusammen sind das 7.550 Euro [2].", "offen", "gerechnet"),
    ("The holiday entitlement is 30 days [1].", "offen", "wortlaut"),
    ("Das steht im Tarifvertrag [7].", "fehlt", "quelle"),
    ("Das steht auf der Webseite [3].", "offen", "keintext"),
])
def test_rules(sentence, status, reason):
    claim = one(sentence, {1: LEAVE, 2: RENT, 3: ""})
    assert (claim.status, claim.reason) == (status, reason)


def test_numbers_of_the_question_are_no_invention():
    assert one("Bei 12 Personen reichen 30 Tage Urlaub [1].", {1: LEAVE}).status == "fehlt"
    assert one("Bei 12 Personen reichen 30 Tage Urlaub [1].", {1: LEAVE}, "Wir sind 12 Personen").status != "fehlt"


def test_a_right_statement_with_the_wrong_number_gets_the_right_source():
    answer = "Die Kaltmiete beträgt 6.400 Euro [1]. Ihnen stehen 30 Tage Urlaub zu [1]."
    found = belege.check(answer, {1: LEAVE, 2: RENT})
    assert [(c.status, c.reason, c.marks) for c in found] == [("belegt", "verschoben", [2]), ("belegt", "", [1])]
    assert belege.apply_moves(answer, found) == "Die Kaltmiete beträgt 6.400 Euro [2]. Ihnen stehen 30 Tage Urlaub zu [1]."


def test_measured_quality_of_the_rules():
    """The numbers in docs/citation-check.md. Important is the first line: nothing right is called wrong."""
    def count(rows):
        return Counter((right, one(f"{text[:-1]} [1].", {1: DOCUMENTS[doc]}).status) for text, doc, right in rows)

    tuned, control = count(CLAIMS), count(CHECK_CLAIMS)
    assert tuned[True, "fehlt"] == control[True, "fehlt"] == 0
    assert tuned[False, "belegt"] == 0 and control[False, "belegt"] <= 1
    assert tuned[True, "belegt"] >= 14 and control[True, "belegt"] >= 13


# --- Second look ---------------------------------------------------------------------------------------------------------
class Cloud:
    """Simulated Mistral API: searches once, answers with ``answer``, judges with ``verdicts``."""

    def __init__(self, answer: str, verdicts=(), broken: bool = False):
        self.answer, self.verdicts, self.broken = answer, list(verdicts), broken
        self.checks: list[str] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        if body["messages"][0]["content"].startswith("Du prüfst Belege."):
            self.checks.append(body["messages"][1]["content"])
            if self.broken:
                return httpx.Response(500, json={"message": "kaputt"})
            text = json.dumps({"urteile": self.verdicts}, ensure_ascii=False)
            delta: dict = {"content": f"```json\n{text}\n```"}
        elif body["messages"][-1]["role"] == "user":
            delta = {"tool_calls": [{"id": "Ab3dE9xYz", "function": {
                "name": "search_knowledge", "arguments": '{"query": "Urlaub Tage"}'}}]}
        else:
            delta = {"content": self.answer}
        chunk = {"choices": [{"delta": delta, "message": delta}], "usage": {"prompt_tokens": 100, "completion_tokens": 10}}
        if body.get("stream"):
            return httpx.Response(200, content=f"data: {json.dumps(chunk)}\n\ndata: [DONE]\n\n".encode(),
                                  headers={"content-type": "text/event-stream"})
        return httpx.Response(200, json=chunk)


def cloud(admin, core, *args, **kwargs) -> Cloud:
    make_kb(admin)
    fake = Cloud(*args, **kwargs)
    core.http_transport = httpx.MockTransport(fake)
    admin.put("/api/settings", json={"mistral_api_key": "k", "llm_provider": "mistral", "llm_model": "mistral-large-latest"})
    return fake


def test_a_confirmed_answer_costs_no_second_call(admin, core):
    fake = cloud(admin, core, "Ihnen stehen **30 Tage** Urlaub pro Jahr zu [1].")
    message, events = ask(admin, "Wie viel Urlaub habe ich?")
    found = message["meta"]["citations"]
    assert (found["total"], found["belegt"], found["model"]) == (1, 1, False) and not fake.checks
    assert "check" in [e["type"] for e in events]


def test_the_model_decides_what_the_rules_cannot(admin, core):
    fake = cloud(admin, core, "You are entitled to 30 days of holiday [1]. Unused days can be paid out [1]. Es sind 45 Tage [1].",
                 [{"satz": 1, "belegt": "ja"}, {"satz": 2, "belegt": "nein", "grund": "Auszahlung steht dort nicht"},
                  {"satz": 3, "belegt": "ja"}, {"satz": 9, "belegt": "ja"}])
    message, _ = ask(admin, "How much holiday do I have?")
    found = message["meta"]["citations"]
    assert [(c["status"], c["by"]) for c in found["claims"]] == [("belegt", "modell"), ("fehlt", "modell"), ("offen", "modell")]
    assert belege.reason_text(found["claims"][1]) == "Auszahlung steht dort nicht"
    assert found["claims"][2]["missing"] == ["45"], "the model cannot talk a number into the source"
    assert len(fake.checks) == 1 and "30 Tage Urlaub" in fake.checks[0]
    assert message["meta"]["usage"]["calls"] == 3


def test_a_failed_second_look_never_costs_the_answer(admin, core):
    fake = cloud(admin, core, "You are entitled to 30 days of holiday [1].", broken=True)
    message, _ = ask(admin, "How much holiday do I have?")
    assert message["content"].startswith("You are entitled") and not message["meta"].get("error")
    assert message["meta"]["citations"]["offen"] == 1 and message["meta"]["citations"]["model"] is False and fake.checks


def test_settings_rules_only_and_off(admin, core):
    fake = cloud(admin, core, "You are entitled to 30 days of holiday [1].", [{"satz": 1, "belegt": "ja"}])
    admin.put("/api/settings", json={"citation_check": "regeln"})
    assert ask(admin, "Urlaub?")[0]["meta"]["citations"]["offen"] == 1
    admin.put("/api/settings", json={"citation_check": "aus"})
    message, events = ask(admin, "Urlaub?")
    assert "citations" not in message["meta"] and "check" not in [e["type"] for e in events] and not fake.checks


def test_check_closely_below_an_answer_and_as_a_tool(admin, core):
    fake = cloud(admin, core, "Ihnen stehen 30 Tage Urlaub zu [1]. Man kann ihn auszahlen lassen [1].",
                 [{"satz": 1, "belegt": "ja"}, {"satz": 2, "belegt": "nein", "grund": "davon steht dort nichts"}])
    admin.put("/api/settings", json={"citation_check": "regeln"})
    message, _ = ask(admin, "Urlaub?")
    assert message["meta"]["citations"]["offen"] == 1
    result = admin.post(f"/api/messages/{message['id']}/citations")
    assert result.status_code == 200 and result.json()["meta"]["citations"]["fehlt"] == 1
    assert "Satz 1" in fake.checks[0] and "Satz 2" in fake.checks[0], "closely = every sentence"
    conv = core.db.val("SELECT conversation_id FROM messages WHERE id = ?", (message["id"],))
    assert admin.get(f"/api/conversations/{conv}").json()["messages"][-1]["meta"]["citations"]["mode"] == "genau"

    user = core.db.one("SELECT * FROM users LIMIT 1")
    out = asyncio.run(TOOLS_BY_NAME["check_citations"].handler(ToolContext(core, user, conversation_id=conv)))
    assert out["nicht_gedeckt"] == 1 and out["auffaellig"][0]["grund"] == "davon steht dort nichts"

    make_user(admin, EMPLOYEE)
    assert login_as(admin.app, EMPLOYEE).post(f"/api/messages/{message['id']}/citations").status_code == 400


def test_only_local_databases_stay_away_from_the_api(admin, core):
    """The database was switched to "only local" after the answer: "Check closely" must not send its text out."""
    fake = cloud(admin, core, "Ihnen stehen 30 Tage Urlaub zu [1].")
    message, _ = ask(admin, "Urlaub?")
    core.db.x("UPDATE knowledge_bases SET indexing = 'lokal'")
    response = admin.post(f"/api/messages/{message['id']}/citations")
    assert response.status_code == 400 and not fake.checks


def test_vault_values_never_reach_the_second_look(admin, core, monkeypatch):
    from aegis.agent import runner

    monkeypatch.setattr(runner.tresor_vault, "redact", lambda _core, text: text.replace("30 Tage", "[Tresor]"))
    fake = cloud(admin, core, "You are entitled to some holiday [1].")
    ask(admin, "Urlaub?")
    assert fake.checks and "30 Tage" not in fake.checks[0] and "[Tresor]" in fake.checks[0]


def test_telegram_names_what_is_not_covered():
    found = belege.check("Es sind 28 Tage Urlaub [1]. Es sind 30 Tage Urlaub [1].", {1: LEAVE})
    note = belege.as_text(belege.as_meta(found))
    assert "Nicht durch die Quelle gedeckt" in note and "28 steht nicht in der Quelle" in note and "30 Tage" not in note
    assert belege.as_text(None) == belege.as_text(belege.as_meta(found[1:])) == ""
