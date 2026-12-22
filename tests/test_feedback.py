"""Chat feedback → training data (nightly list T1, 0.92.0): thumbs up/down under answers become SFT examples and DPO
pairs in a sensitive dataset per model."""
from __future__ import annotations

import asyncio
import json

from aegis import feedback
from aegis.finetune import dataset as ds
from aegis.finetune import preference
from tests.conftest import login_as, make_user

OTHER = {"name": "Mia Muster", "email": "mia@nordlicht.example", "password": "Mitarbeiterin-2026!"}


def _chat(core, user_id: int, question: str, answer: str, model: str = "aegis-demo", channel: str = "web") -> int:
    conv = f"c{core.db.val('SELECT count(*) FROM conversations') + 1}x"
    core.db.x("INSERT INTO conversations(id, user_id, title, channel, created_at, updated_at) VALUES(?,?,?,?,1,1)",
              (conv, user_id, "Test", channel))
    core.db.x("INSERT INTO messages(conversation_id, role, content, meta, created_at) VALUES(?,?,?,?,1)",
              (conv, "user", question, "{}"))
    return core.db.x("INSERT INTO messages(conversation_id, role, content, meta, created_at) VALUES(?,?,?,?,2)",
                     (conv, "assistant", answer, json.dumps({"model": model})))


def _me(client) -> dict:
    return client.get("/api/me").json()


def test_thumbs_up_becomes_a_training_example(admin):
    core = admin.app.state.core
    msg = _chat(core, _me(admin)["id"], "Wie viele Urlaubstage gibt es?", "Es gibt 30 Urlaubstage im Jahr.")
    result = admin.post(f"/api/messages/{msg}/feedback", json={"rating": "gut"}).json()
    assert result["rating"] == "gut" and result["example"] and result["dataset"] == "Aus meinem Feedback – aegis-demo"
    data = core.db.one("SELECT * FROM ft_datasets WHERE id = ?", (result["dataset_id"],))
    assert data["sensitive"] == 1 and data["kind"] == "frei"
    rows = core.db.q("SELECT prompt, response, origin FROM ft_examples WHERE dataset_id = ?", (data["id"],))
    assert [dict(r) for r in rows] == [{"prompt": "Wie viele Urlaubstage gibt es?",
                                        "response": "Es gibt 30 Urlaubstage im Jahr.", "origin": "feedback"}]
    # the vote shows up with the conversation
    conv = core.db.val("SELECT conversation_id FROM messages WHERE id = ?", (msg,))
    answer = [m for m in admin.get(f"/api/conversations/{conv}").json()["messages"] if m["id"] == msg][0]
    assert answer["feedback"] == {"rating": "gut", "better": False}


def test_thumbs_down_with_a_better_answer_becomes_a_dpo_pair(admin):
    core = admin.app.state.core
    msg = _chat(core, _me(admin)["id"], "Bis wann muss die Reisekostenabrechnung rein?", "Bis Ende des Jahres.")
    result = admin.post(f"/api/messages/{msg}/feedback",
                        json={"rating": "schlecht", "better": "Spätestens sechs Monate nach der Reise."}).json()
    assert result["example"] and "Gegenbeispiel" in result["hinweis"]
    row = core.db.one("SELECT * FROM ft_examples WHERE id = (SELECT example_id FROM chat_feedback WHERE message_id = ?)",
                      (msg,))
    assert row["response"] == "Spätestens sechs Monate nach der Reise."
    assert ds.rejected_answer(row["extra"]) == "Bis Ende des Jahres."
    pairs = preference.build_pairs([dict(row)], "System", limit=3)
    assert pairs[0]["kind"] == "feedback" and pairs[0]["rejected"] == "Bis Ende des Jahres."
    assert pairs[0]["chosen"] == "Spätestens sechs Monate nach der Reise."
    assert "aus dem Chat-Feedback" in preference.describe(preference.summary(pairs))


def test_changing_and_taking_back_a_vote_keeps_the_dataset_in_step(admin):
    core = admin.app.state.core
    msg = _chat(core, _me(admin)["id"], "Frage?", "Antwort.")
    admin.post(f"/api/messages/{msg}/feedback", json={"rating": "gut"})
    assert core.db.val("SELECT count(*) FROM ft_examples WHERE origin = 'feedback'") == 1
    # thumbs down without a better answer: only the vote, no example (it would teach nothing)
    result = admin.post(f"/api/messages/{msg}/feedback", json={"rating": "schlecht"}).json()
    assert result["rating"] == "schlecht" and not result["example"]
    assert core.db.val("SELECT count(*) FROM ft_examples WHERE origin = 'feedback'") == 0
    assert core.db.val("SELECT count(*) FROM chat_feedback") == 1
    result = admin.post(f"/api/messages/{msg}/feedback", json={"rating": ""}).json()
    assert result["rating"] == "" and core.db.val("SELECT count(*) FROM chat_feedback") == 0
    # a second model gets its own dataset
    other = _chat(core, _me(admin)["id"], "Frage 2?", "Antwort 2.", model="qwen3:8b")
    assert admin.post(f"/api/messages/{other}/feedback", json={"rating": "gut"}).json()["dataset"] == \
        "Aus meinem Feedback – qwen3:8b"
    overview = admin.get("/api/feedback").json()
    assert overview["gut"] == 1 and [d["name"] for d in overview["datensaetze"]] == [
        "Aus meinem Feedback – aegis-demo", "Aus meinem Feedback – qwen3:8b"]


def test_only_own_answers_and_only_answers(admin):
    core = admin.app.state.core
    msg = _chat(core, _me(admin)["id"], "Frage?", "Antwort.")
    question = msg - 1
    assert admin.post(f"/api/messages/{question}/feedback", json={"rating": "gut"}).status_code == 400
    assert admin.post(f"/api/messages/{msg}/feedback", json={"rating": "super"}).status_code == 400
    assert admin.post(f"/api/messages/{msg}/feedback", json={"rating": "gut", "better": "x"}).status_code == 400
    make_user(admin, OTHER)
    mia = login_as(admin.app, OTHER)
    assert mia.post(f"/api/messages/{msg}/feedback", json={"rating": "gut"}).status_code == 400  # not hers


def test_without_fine_tuning_rights_only_the_vote_is_stored(admin):
    core = admin.app.state.core
    make_user(admin, OTHER)
    mia = login_as(admin.app, OTHER)
    msg = _chat(core, _me(mia)["id"], "Frage?", "Antwort.")
    result = mia.post(f"/api/messages/{msg}/feedback", json={"rating": "gut"}).json()
    assert result["rating"] == "gut" and not result["example"] and "Feintuning-Recht" in result["hinweis"]
    assert core.db.val("SELECT count(*) FROM ft_datasets") == 0


def test_chat_tool_rates_the_previous_answer(admin):
    from aegis.agent.overview_tools import chat_feedback
    from aegis.agent.tools import ToolContext

    core = admin.app.state.core
    me = core.user_by_id(_me(admin)["id"])
    msg = _chat(core, me["id"], "Wer ist zuständig?", "Frau Berg.")
    conv = core.db.val("SELECT conversation_id FROM messages WHERE id = ?", (msg,))
    ctx = ToolContext(core=core, user=me, conversation_id=conv)
    result = asyncio.run(chat_feedback(ctx, bewertung="schlecht", bessere_antwort="Herr Wald aus der IT."))
    assert result["ok"] and result["trainingsbeispiel"] and result["bewertung"] == "schlecht"
    assert "1× schlecht" in asyncio.run(chat_feedback(ctx, action="uebersicht"))["feedback"]


def test_telegram_commands_rate_the_last_telegram_answer(admin):
    core = admin.app.state.core
    me = core.user_by_id(_me(admin)["id"])
    _chat(core, me["id"], "Web-Frage?", "Web-Antwort.")
    msg = _chat(core, me["id"], "Telegram-Frage?", "Telegram-Antwort.", channel="telegram")
    assert feedback.last_answer(core, me, channel="telegram")["id"] == msg
    result = feedback.rate(core, me, msg, "schlecht", "Richtig wäre …", "telegram")
    assert core.db.val("SELECT channel FROM chat_feedback WHERE message_id = ?", (msg,)) == "telegram"
    assert result["example"]
