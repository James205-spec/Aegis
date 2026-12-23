"""Knowledge graph from WhatsApp chats: reading in portions, evidence, privacy, forgetting, the picture."""
from __future__ import annotations

import asyncio
import json
import secrets
import time

import pytest

from aegis.agent.tools import TOOLS_BY_NAME, ToolContext
from aegis.netz import graph, merken, store, whatsapp
from aegis.netz import telegram as netz_telegram
from aegis.social import store as social

DAY = 86400


def run(coro):
    return asyncio.run(coro)


@pytest.fixture()
def core(admin):
    return admin.app.state.core


@pytest.fixture()
def user(core):
    return core.db.one("SELECT * FROM users WHERE role = 'admin'")


@pytest.fixture()
def model(core, monkeypatch):
    """A scripted model: the answer is a function of the prompt or the next one of a list."""
    from aegis.osint import ai

    class Model:
        def __init__(self):
            self.answers, self.asked = [], []

    m = Model()

    async def ask(_core, target, messages, temperature=0.1):
        m.asked.append((target, messages))
        answer = m.answers.pop(0) if len(m.answers) > 1 else m.answers[0]
        if isinstance(answer, Exception):
            raise answer
        return (answer if isinstance(answer, str) else json.dumps(answer, ensure_ascii=False)), "Test"

    monkeypatch.setattr(ai, "ask", ask)
    monkeypatch.setattr(whatsapp.social_ai, "text_model", lambda _core: ("mistral", "ministral-14b-latest"))
    monkeypatch.setattr(merken, "_wait", {})
    return m


def chat(core, user, name, lines, *, group=False, days=30, relation="freunde"):
    """A chat whose messages lie ``days`` days back, a minute apart. ``lines``: (sender or None for me, text)."""
    chat_id, contact_id = secrets.token_hex(6), None
    if not group:
        contact_id = social.create_contact(core, user, name, relation)["id"]
    core.db.x("INSERT INTO social_chats(id, user_id, contact_id, title, kind, imported_at, updated_at) VALUES(?,?,?,?,?,?,?)",
              (chat_id, user["id"], contact_id, name, "gruppe" if group else "einzel", time.time(), time.time()))
    more(core, chat_id, lines, days, name)
    return chat_id, contact_id


def more(core, chat_id, lines, days, name="Lukas Weber"):
    start = social.wall_now() - days * DAY
    core.db.many("INSERT INTO social_messages(chat_id, ts, sender, is_me, text, digest) VALUES(?,?,?,?,?,?)",
                 [(chat_id, start + i * 60, who or "Robin", int(who is None), text, secrets.token_hex(8)) for i, (who, text) in enumerate(lines)])
    social._refresh_chat(core, chat_id)


TALK = [("Lukas Weber", "Ich hab mir endlich das Motorrad gekauft, eine gebrauchte Triumph"), (None, "wow glückwunsch! fahren wir damit nach Meran?"),
        ("Lukas Weber", "Ja klar, im August fahre ich mit Svenja über den Brennerpass nach Meran"), (None, "👍"),
        ("Lukas Weber", "Ab März arbeite ich übrigens bei der Zimmerei Holzner in Rosenheim")]
ANSWER = {"eintraege": [
    {"name": "Lukas", "art": "person", "kurz": "Freund", "fakten": ["Lukas arbeitet ab März bei der Zimmerei Holzner."]},
    {"name": "Svenja", "art": "person", "fakten": []},
    {"name": "Motorrad", "art": "thema", "kurz": "Lukas fährt eine Triumph", "fakten": ["Lukas hat eine gebrauchte Triumph gekauft."]},
    {"name": "Fahrt nach Meran", "art": "ereignis", "fakten": ["Lukas fährt im August mit Svenja nach Meran."]},
    {"name": "Meran", "art": "ort", "fakten": []},
    {"name": "Zimmerei Holzner", "art": "firma", "fakten": []},
    {"name": "Paris", "art": "ort", "fakten": ["Paris ist schön."]}],
    "verbindungen": [{"von": "Lukas", "zu": "Motorrad", "was": "fährt"}, {"von": "ich", "zu": "Fahrt nach Meran", "was": "plant"},
                     {"von": "Lukas", "zu": "Zimmerei Holzner", "was": "arbeitet bei"}]}


def names(core, user, kind=None):
    return {n["name"] for n in store.nodes(core, user["id"]) if n["kind"] != "ich" and (kind is None or n["kind"] == kind)}


# --- Reading -----------------------------------------------------------------------------------------------------------
def test_nothing_is_read_before_it_is_switched_on(core, user, model):
    chat(core, user, "Lukas Weber", TALK)
    model.answers = [ANSWER]
    assert run(merken.run_due(core)) == 0 and not model.asked
    state = whatsapp.status(core, user)
    assert not state["on"] and state["messages"] == 5 and state["left"] == 5 and state["portions"] == 1 and state["cost"] >= 0


def test_a_chat_fills_the_net_with_people_places_topics_and_events(core, user, model):
    chat_id, _ = chat(core, user, "Lukas Weber", TALK)
    model.answers = [ANSWER]
    whatsapp.set_on(core, user, True)
    assert run(merken.run_due(core)) == 1
    # "Lukas" is the contact Lukas Weber; Paris was never written, so it is not believed
    assert names(core, user, "person") == {"Lukas Weber", "Svenja"} and names(core, user, "thema") == {"Motorrad"}
    assert names(core, user, "ereignis") == {"Fahrt nach Meran"} and names(core, user, "ort") == {"Meran"}
    prompt = model.asked[0][1][1]["content"]
    assert "Lukas Weber: Ich hab mir endlich" in prompt and "Ich: wow glückwunsch!" in prompt and "👍" not in prompt
    by_name = {n["name"]: n for n in store.nodes(core, user["id"])}
    fact = store.facts(core, user["id"], by_name["Motorrad"]["id"])[0]
    assert fact["conversation_id"] == f"wa:{chat_id}" and abs(fact["created_at"] - (time.time() - 30 * DAY)) < 600  # date of the message
    # read once, and the page knows that all is done
    assert run(merken.run_due(core)) == 0 and len(model.asked) == 1
    assert whatsapp.status(core, user)["left"] == 0 and whatsapp.status(core, user)["run"] is None


def test_the_habits_of_small_models_are_understood(core, user, model):
    """Names as identifiers, links inside the entries, a fenced block – seen with Ministral 3 8B."""
    chat(core, user, "Lennart Brix", [("Lennart Brix", "Ich habe die Zusage der Uni Kiel für Meeresbiologie, ab Oktober geht es dort los, eine Wohnung suchen wir schon"),
         (None, "Glückwunsch, den Transporter für den Umzug leihe ich beim Onkel, das Hochbett bauen wir zusammen ab")])
    model.answers = ["```json\n" + json.dumps({"eintraege": [
        {"name": "Uni_Kiel", "art": "firma", "verbindungen": [{"von": "Lennart_Brix", "zu": "Uni_Kiel", "was": "studiert an"}]},
        {"name": "Meeresbiologie", "art": "thema"}]}) + "\n```"]
    whatsapp.set_on(core, user, True)
    assert run(whatsapp.run_due(core)) == 1
    names = {n["id"]: n["name"] for n in store.nodes(core, user["id"])}
    assert "Uni Kiel" in names.values() and not any("_" in name for name in names.values())
    assert ("Lennart Brix", "studiert an", "Uni Kiel") in {(names[e["a"]], e["label"], names[e["b"]]) for e in store.edges(core, user["id"])}


def test_an_answer_that_was_cut_off_counts_up_to_its_last_entry():
    answer = '{"eintraege": [{"name": "Motorrad", "art": "thema"}, {"name": "Meran", "art": "ort"}, {"name": "Sven'
    assert [e["name"] for e in merken.data_from(answer)["eintraege"]] == ["Motorrad", "Meran"]
    with pytest.raises(ValueError):
        merken.data_from('{"eintraege": [{"name": "Moto')


def test_long_chats_are_read_in_portions_and_older_messages_that_arrive_later_too(core, user, model):
    line = "wir reden heute wieder ausführlich über den Garten und die neuen Hochbeete im Hof"
    chat_id, _ = chat(core, user, "Lukas Weber", [("Lukas Weber", f"{line} Nummer {i}") for i in range(500)], days=10)
    model.answers = [{"eintraege": [], "verbindungen": []}]
    whatsapp.set_on(core, user, True)
    run(merken.run_due(core))
    seen = "\n".join(m[1]["content"] for _, m in model.asked)
    assert len(model.asked) >= 5 and all(seen.count(f"Nummer {i}\n") == 1 for i in range(500))
    model.asked.clear()
    more(core, chat_id, [("Lukas Weber", f"{line} früher {i}") for i in range(20)], days=400)
    run(merken.run_due(core))
    assert len(model.asked) == 1 and "früher 19" in model.asked[0][1][1]["content"] and "Nummer" not in model.asked[0][1][1]["content"]


def test_a_running_talk_waits_and_small_talk_costs_nothing(core, user, model):
    model.answers = [ANSWER]
    chat(core, user, "Lukas Weber", TALK, days=0.01)
    chat(core, user, "Mara", [("Mara", "ok"), (None, "haha 😂"), ("Mara", "bis dann"), (None, "👍")])
    whatsapp.set_on(core, user, True)
    assert run(merken.run_due(core)) == 1 and not model.asked  # Mara: looked at, not sent; Lukas: still talking
    assert whatsapp.status(core, user)["left"] == 5


def test_provider_errors_wait_and_unreadable_answers_are_given_up(core, user, model):
    from aegis.llm import LLMError

    chat(core, user, "Lukas Weber", TALK)
    model.answers = [LLMError("Budget erreicht")]
    whatsapp.set_on(core, user, True)
    run(merken.run_due(core))
    assert merken.waiting(core) == "Budget erreicht" and whatsapp.status(core, user)["left"] == 5
    merken._wait.clear()
    model.answers = ["kein JSON"]
    run(merken.run_due(core))
    assert whatsapp.status(core, user)["left"] == 0 and len(model.asked) == 1 + merken.TRIES


# --- Privacy -----------------------------------------------------------------------------------------------------------
def test_sensitive_subjects_and_numbers_are_dropped(core, user, model):
    chat(core, user, "Lukas Weber", [*TALK, ("Lukas Weber", "Ruf mich an: 0171 2345678, IBAN DE89 3704 0044 0532 0130 00"),
                                     ("Lukas Weber", "Svenja war gestern beim Therapeuten")])
    model.answers = [{"eintraege": [
        {"name": "Svenja", "art": "person", "kurz": "in Therapie", "fakten": ["Svenja geht zum Therapeuten.", "Svenja fährt mit nach Meran."]},
        {"name": "Therapie", "art": "thema", "fakten": []}], "verbindungen": []}]
    whatsapp.set_on(core, user, True)
    run(merken.run_due(core))
    prompt = model.asked[0][1][1]["content"]
    assert "2345678" not in prompt and "3704" not in prompt and "[Nummer]" in prompt
    svenja = next(n for n in store.nodes(core, user["id"]) if n["name"] == "Svenja")
    assert svenja["summary"] == "" and [f["text"] for f in store.facts(core, user["id"], svenja["id"])] == ["Svenja fährt mit nach Meran."]
    assert "Therapie" not in names(core, user)


def test_a_contact_with_a_local_database_is_read_by_a_local_model_only(core, user, model, monkeypatch):
    from aegis.rag import privacy

    _, contact_id = chat(core, user, "Lukas Weber", TALK)
    kb = core.kb.create("Privat", "", ["admin"], user["id"])
    core.db.x("UPDATE knowledge_bases SET indexing = 'lokal' WHERE id = ?", (kb["id"],))
    core.db.x("INSERT INTO kb_contacts(id, kb_id, contact_id, user_id, created_at) VALUES('x',?,?,?,1)", (kb["id"], contact_id, user["id"]))
    model.answers = [ANSWER]
    whatsapp.set_on(core, user, True)
    monkeypatch.setattr(privacy, "local_chat_model", lambda _core: "qwen3:8b")
    run(merken.run_due(core))
    assert [target for target, _ in model.asked] == [("ollama", "qwen3:8b")]
    assert all(n["privat"] for n in store.nodes(core, user["id"]) if n["kind"] != "ich")


def test_no_access_to_whatsapp_no_reading(core, user, model):
    chat(core, user, "Lukas Weber", TALK)
    core.set("social_enabled", "0")
    assert whatsapp.status(core, user) is None
    with pytest.raises(store.NetzError):
        whatsapp.set_on(core, user, True)


def test_what_a_chat_taught_disappears_with_the_contact(core, user, model):
    _, contact_id = chat(core, user, "Lukas Weber", TALK)
    model.answers = [ANSWER]
    uid = user["id"]
    meran = store.upsert(core, uid, "Meran", "ort", origin="nutzer")
    store.add_fact(core, uid, meran["id"], "Dort gibt es gute Knödel.", origin="nutzer")
    whatsapp.set_on(core, user, True)
    run(merken.run_due(core))
    assert "Motorrad" in names(core, user)
    social.delete_contact(core, user, contact_id)
    assert names(core, user) == {"Meran"}
    assert [f["text"] for f in store.facts(core, uid)] == ["Dort gibt es gute Knödel."] and not store.edges(core, uid)


# --- Page, chat, Telegram ----------------------------------------------------------------------------------------------
def test_the_picture_hangs_topics_on_the_person_or_the_group(admin, core, user, model):
    _, contact_id = chat(core, user, "Lukas Weber", TALK)
    group_id, _ = chat(core, user, "Bergfreunde", [*TALK, ("Lukas Weber", "Die Hütte am Wendelstein ist gebucht für alle")], group=True)
    model.answers = [ANSWER]
    before = admin.get("/api/netz").json()
    assert any(n["id"] == f"wag:{group_id}" and n["kind"] == "gruppe" for n in before["nodes"])
    assert admin.put("/api/netz/einstellungen", json={"whatsapp": True}).json()["whatsapp"]["on"]
    run(merken.run_due(core))
    graph.touch(core, user["id"])
    data = admin.get("/api/netz").json()
    ids = {n["name"]: n["id"] for n in data["nodes"]}
    pairs = {frozenset((e["a"], e["b"])) for e in data["edges"]}
    lukas, group = ids["Lukas Weber"], f"wag:{group_id}"
    assert lukas.startswith("k:") and sum(n["name"] == "Lukas Weber" for n in data["nodes"]) == 1
    assert {frozenset((lukas, ids["Meran"])), frozenset((group, ids["Meran"])), frozenset((lukas, group)), frozenset(("ich", group))} <= pairs
    entry = admin.get(f"/api/netz/knoten/{ids['Motorrad']}").json()
    assert entry["facts"][0]["whatsapp"]["name"] in ("Lukas Weber", "Bergfreunde")
    assert admin.delete("/api/netz/whatsapp").json()["whatsapp"]["on"] is False
    assert not names(core, user)


def test_telegram_and_chat_tool_start_and_stop_it(core, user, model):
    tool = TOOLS_BY_NAME["wissensnetz"].handler
    ctx = ToolContext(core=core, user=user)
    assert "keine WhatsApp-Chats" in run(netz_telegram.answer(core, user, "whatsapp"))
    chat(core, user, "Lukas Weber", TALK)
    assert "/gedaechtnis whatsapp an" in run(netz_telegram.answer(core, user, "whatsapp"))
    assert "noch 5 von 5" in run(netz_telegram.answer(core, user, "WhatsApp an"))
    assert run(tool(ctx, aktion="whatsapp"))["chats_fuers_netz_lesen"] is True
    assert run(tool(ctx, aktion="whatsapp", an=False))["chats_fuers_netz_lesen"] is False
    assert not whatsapp.status(core, user)["on"]
