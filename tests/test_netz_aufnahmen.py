"""Knowledge graph from recordings (aegis/netz/aufnahmen.py): reading, evidence, folders as topics, forgetting, the picture."""
from __future__ import annotations

import json
import time

import pytest

from aegis import servertext
from aegis.agent.tools import TOOLS_BY_NAME, ToolContext
from aegis.core import Core
from aegis.netz import aufnahmen, erinnern, graph, merken, store
from aegis.netz import telegram as netz_telegram
from aegis.osint import ai
from aegis.plaud import auswerten, themen
from aegis.plaud import store as plaud

from .conftest import EMPLOYEE, login_as, make_user
from .test_plaud import ready, run  # noqa: F401 (ready is a fixture)

DAY = 86400
CALL = [("Speaker 1", "Hausverwaltung Nordhafen, Behrens am Apparat."), ("Speaker 2", "Hier ist {me}. Es geht um ein Café in unserer Halle."),
        ("Speaker 1", "Sie brauchen dafür eine Nutzungsänderung vom Bauamt, das dauert drei Monate."),
        ("Speaker 2", "Meine Nummer ist 0171 2345678, dann kümmere ich mich im Januar darum.")]
ANSWER = {"eintraege": [
    {"name": "Behrens", "art": "person", "kurz": "Arbeitet bei der Hausverwaltung", "fakten": ["Behrens sagt, die Nutzungsänderung dauert drei Monate.", "Weitere Angaben fehlen."]},
    {"name": "Hausverwaltung Nordhafen", "art": "firma", "fakten": []},
    {"name": "Speaker 1", "art": "person", "fakten": ["Speaker 1 telefoniert."]},
    {"name": "Café", "art": "thema", "fakten": ["Das Café braucht eine Nutzungsänderung vom Bauamt."]},
    {"name": "Hamburg", "art": "ort", "fakten": ["Hamburg hat einen Hafen."]}],
    "verbindungen": [{"von": "Behrens", "zu": "Hausverwaltung Nordhafen", "was": "arbeitet bei"}]}


class Model:
    def __init__(self):
        self.answer, self.asked = ANSWER, []

    async def ask(self, core, target, messages, temperature=0.1):
        self.asked.append((target, messages))
        answer = self.answer(messages[-1]["content"]) if callable(self.answer) else self.answer
        if isinstance(answer, Exception):
            raise answer
        return answer if isinstance(answer, str) else json.dumps(answer, ensure_ascii=False), "Test"


@pytest.fixture
def net(ready, monkeypatch):  # noqa: F811
    core, user = ready
    core.set("plaud_ai_enabled", "1")
    model = Model()
    monkeypatch.setattr(ai, "ask", model.ask)
    monkeypatch.setattr(auswerten, "target", lambda core: ("mistral", "test-model"))
    monkeypatch.setattr(merken, "_wait", {})
    return core, user, model


def record(core, user, rec_id, title, lines, *, days=1, kind="anruf", topic="", report=None):
    segments = [{"s": i * 6000, "e": i * 6000 + 5000, "w": who, "t": text.replace("{me}", user["name"])} for i, (who, text) in enumerate(lines)]
    at = time.time() - days * DAY
    core.db.x("INSERT INTO recordings(id, user_id, plaud_id, title, started_at, seconds, status, segments, body, kind, topic_id, report, created_at, updated_at) "
              "VALUES(?,?,?,?,?,60,'fertig',?,?,?,?,?,?,?)", (rec_id, user["id"], rec_id, title, at, json.dumps(segments), plaud.plain(segments), kind,
                                                            topic, json.dumps(report or {}), at, at))
    return rec_id


def named(core, user):
    return {n["name"]: n for n in store.nodes(core, user["id"]) if n["kind"] != "ich"}


def links(core, user):
    names = {n["id"]: n["name"] for n in store.nodes(core, user["id"])}
    return {(names[e["a"]], e["label"], names[e["b"]]) for e in store.edges(core, user["id"])}


# --- Reading ---------------------------------------------------------------------------------------------------------------
def test_a_recording_fills_the_net_by_itself(net):
    core, user, model = net
    record(core, user, "r1", "Anruf Hausverwaltung", CALL)
    assert aufnahmen.status(core, user) == {"on": True, "total": 1, "left": 1, "older": 0, "read": 0, "model": True}
    assert run(merken.run_due(core)) == 1
    # A speaker's label is not a name, and nobody said "Hamburg"
    assert set(named(core, user)) == {"Behrens", "Hausverwaltung Nordhafen", "Café"}
    assert ("Behrens", "arbeitet bei", "Hausverwaltung Nordhafen") in links(core, user)
    fact, = store.facts(core, user["id"], named(core, user)["Behrens"]["id"])  # what nobody has said is left out
    assert fact["conversation_id"] == "rec:r1:12000" and abs(fact["created_at"] - (time.time() - DAY)) < 60  # the place and the day it was said
    question = model.asked[0][1]
    assert "2345678" not in question[1]["content"] and "Speaker 1: Hausverwaltung Nordhafen" in question[1]["content"]
    # read once
    assert run(merken.run_due(core)) == 0 and len(model.asked) == 1 and aufnahmen.status(core, user)["left"] == 0


def test_the_users_own_name_is_the_user(net):
    core, user, model = net
    last = user["name"].split()[-1]
    model.answer = {"eintraege": [{"name": last, "art": "person", "fakten": [f"{last} kümmert sich im Januar um den Antrag."]}, {"name": "Café", "art": "thema"}],
                    "verbindungen": [{"von": last, "zu": "Café", "was": "plant"}]}
    record(core, user, "r1", "Anruf", CALL)
    run(merken.run_due(core))
    assert set(named(core, user)) == {"Café"} and (user["name"], "plant", "Café") in links(core, user)
    assert len(store.facts(core, user["id"], store.myself(core, user["id"])["id"])) == 1


def test_older_recordings_only_on_request(net):
    core, user, model = net
    record(core, user, "old", "Alt", CALL, days=90, kind="")
    record(core, user, "looked", "Alt, aber schon ausgewertet", CALL, days=80)
    assert (aufnahmen.status(core, user)["left"], aufnahmen.status(core, user)["older"]) == (1, 1)
    assert run(merken.run_due(core)) == 1 and run(merken.run_due(core)) == 0
    aufnahmen.read_older(core, user)
    assert run(merken.run_due(core)) == 1 and aufnahmen.status(core, user) | {"on": 1} == {"on": 1, "total": 2, "left": 0, "older": 0, "read": 2, "model": True}


def test_a_new_recording_waits_for_its_kind_and_folder(net):
    core, user, model = net
    record(core, user, "new", "Eben", CALL, days=0, kind="")
    assert run(merken.run_due(core)) == 0
    core.db.x("UPDATE recordings SET updated_at = ? WHERE id = 'new'", (time.time() - 1000,))  # nobody has looked at it: read anyway
    assert run(merken.run_due(core)) == 1


@pytest.mark.parametrize("off", ["auto", "aufnahmen", "plaud_ai_enabled", "plaud_enabled"])
def test_switches(net, off):
    core, user, model = net
    record(core, user, "r1", "Anruf", CALL)
    store.prefs(core, user["id"])
    if off.startswith("plaud"):
        core.set(off, "0")
    else:
        core.db.x(f"UPDATE netz_prefs SET {off} = 0")
    assert run(merken.run_due(core)) == 0 and not model.asked


def test_a_long_recording_is_read_in_portions(net):
    core, user, model = net
    lines = [("Speaker 1", f"Punkt {i}: Beim Umbau der Halle fehlt noch etwas Wichtiges, darüber sprechen wir ausführlich.") for i in range(300)]
    record(core, user, "long", "Lang", lines, kind="besprechung")
    rounds = 0
    while run(merken.run_due(core)):
        rounds += 1
    asked = [q[1][1]["content"] for q in model.asked]
    assert rounds == len(asked) == 3 and "Punkt 0:" in asked[0] and "Punkt 299:" in asked[-1]
    assert all(sum(f"Punkt {i}:" in text for text in asked) == 1 for i in range(300))  # nothing twice, nothing left out


def test_useless_answers_and_a_model_that_is_down(net):
    from aegis.llm import LLMError

    core, user, model = net
    record(core, user, "r1", "Anruf", CALL)
    model.answer = LLMError("Kein Guthaben")
    assert run(merken.run_due(core)) == 0 and merken.waiting(core) == "Kein Guthaben" and aufnahmen.status(core, user)["left"] == 1
    merken._wait.clear()
    model.answer = "Dazu fällt mir nichts ein."
    for _ in range(merken.TRIES):
        run(merken.run_due(core))
    assert aufnahmen.status(core, user)["left"] == 0 and not named(core, user)


def test_what_a_local_model_heard_stays_with_local_models(net, monkeypatch):
    core, user, model = net
    monkeypatch.setattr(auswerten, "target", lambda core: ("ollama", "ministral"))
    record(core, user, "r1", "Anruf", CALL)
    run(merken.run_due(core))
    assert all(n["privat"] for n in named(core, user).values())
    assert erinnern.find(core, user, "Wer ist Behrens?") and not erinnern.find(core, user, "Wer ist Behrens?", private=False)


def test_sensitive_things_and_secrets_stay_out(net):
    core, user, model = net
    model.answer = {"eintraege": [{"name": "Behrens", "art": "person", "fakten": ["Behrens hat Depressionen.", "Das Passwort lautet Hafen123.", "Behrens arbeitet in der Hausverwaltung."]}]}
    record(core, user, "r1", "Anruf", CALL)
    run(merken.run_due(core))
    assert [f["text"] for f in store.facts(core, user["id"], named(core, user)["Behrens"]["id"])] == ["Behrens arbeitet in der Hausverwaltung."]


def test_the_place_is_where_it_was_said_not_where_the_name_was(net):
    lines = [{"s": 1000, "w": "Behrens", "t": "Hausverwaltung Nordhafen, Behrens am Apparat."}, {"s": 7000, "w": "Behrens", "t": "Rechnen Sie mit drei Monaten."}]
    said = aufnahmen._Said(lines, "Anruf")
    assert said.place("Behrens rechnet mit drei Monaten für die Genehmigung.") == 7000
    assert said.place("Behrens nimmt ab.") == 1000 and said.place("Es regnet.") is None


def test_a_known_fact_repeated_with_its_number_is_not_a_new_one(net):
    core, user, model = net
    record(core, user, "r1", "Anruf", CALL)
    record(core, user, "r2", "Noch ein Anruf", CALL)
    run(merken.run_due(core))
    before = [f["text"] for f in store.facts(core, user["id"])]
    model.answer = {"eintraege": [{"name": "Behrens", "art": "person", "fakten": ["Behrens sagt, die Nutzungsänderung dauert drei Monate (1)"]}]}
    core.db.x("DELETE FROM netz_rec_stand WHERE recording_id = 'r2'")
    aufnahmen.text_changed(core, "r2")
    run(merken.run_due(core))
    assert [f["text"] for f in store.facts(core, user["id"])] == before


def test_a_topic_nobody_mentions_is_not_connected(net):
    core, user, model = net
    store.upsert(core, user["id"], "Café in der Halle", "thema")
    store.upsert(core, user["id"], "Norwegenreise", "ereignis")
    record(core, user, "r1", "Schichten", [("", "Im Januar fehlen uns zwei Leute an der Kasse, Greta fragt die Aushilfen, ob sie samstags können.")], kind="besprechung")
    record(core, user, "r2", "Memo", [("", "Für Norwegen bräuchten wir noch gute Wanderschuhe, Greta kennt einen Laden mit großer Auswahl und Beratung.")], kind="notiz")
    model.answer = {"eintraege": [{"name": "Greta", "art": "person", "kurz": "Kollegin im Café", "fakten": ["Greta fragt im Café die Aushilfen."]},
                                  {"name": "Café in der Halle", "art": "thema", "fakten": ["Greta fragt für das Café die Aushilfen."]}],
                    "verbindungen": [{"von": "Greta", "zu": "Café in der Halle", "was": "arbeitet dort"}, {"von": "Greta", "zu": "Norwegenreise", "was": "hilft bei"}]}
    run(merken.run_due(core))
    assert links(core, user) == {("Greta", "hilft bei", "Norwegenreise")} and not store.facts(core, user["id"])
    assert named(core, user)["Greta"]["summary"] == ""


# --- Folders are topics ------------------------------------------------------------------------------------------------------
def test_a_folder_is_the_same_topic_in_the_net(net):
    core, user, model = net
    folder = themen.create(core, user, "Café in der Halle", "Ein kleines Café.")
    record(core, user, "r1", "Anruf Hausverwaltung", CALL, topic=folder)
    model.answer = {**ANSWER, "eintraege": ANSWER["eintraege"][:2]}
    run(merken.run_due(core))
    assert "Café in der Halle" in model.asked[0][1][0]["content"]  # the model is told what the topic is called
    known = named(core, user)
    assert set(known) == {"Behrens", "Hausverwaltung Nordhafen", "Café in der Halle"} and known["Café in der Halle"]["kind"] == "thema"
    assert {("Behrens", "", "Café in der Halle"), ("Hausverwaltung Nordhafen", "", "Café in der Halle")} <= links(core, user)
    data = graph.build(core, user)
    topics = [n for n in data["nodes"] if n["kind"] == "thema"]
    assert len(topics) == 1 and topics[0]["folder"] == f"#/aufnahmen/thema/{folder}"
    linked = {tuple(sorted((e["a"], e["b"]))) for e in data["edges"]}
    assert tuple(sorted(("rec:r1", topics[0]["id"]))) in linked and tuple(sorted(("rec:r1", "k:" + known["Behrens"]["id"]))) in linked


def test_moving_and_renaming_folders_changes_the_topic(net):
    core, user, model = net
    model.answer = {"eintraege": [{"name": "Behrens", "art": "person", "fakten": []}]}
    record(core, user, "r1", "Anruf", CALL)
    record(core, user, "r2", "Noch ein Anruf", CALL)
    run(merken.run_due(core))
    cafe, hall = themen.create(core, user, "Café"), themen.create(core, user, "Umbau")
    themen.put(core, user, "r1", cafe)
    assert ("Behrens", "", "Café") in links(core, user)
    themen.put(core, user, "r1", hall)
    assert links(core, user) == {("Behrens", "", "Umbau")} and set(named(core, user)) == {"Behrens", "Umbau"}
    themen.rename(core, user, hall, "Umbau Lagerhalle")
    assert set(named(core, user)) == {"Behrens", "Umbau Lagerhalle"}
    themen.dissolve(core, user, hall)
    assert set(named(core, user)) == {"Behrens"} and not links(core, user)


def test_names_from_the_net_are_offered_for_new_folders(net):
    core, user, model = net
    store.upsert(core, user["id"], "Hafencafé", "thema")
    store.upsert(core, user["id"], "Geheimsache", "thema", private=True)
    record(core, user, "a", "Eins", CALL)
    record(core, user, "b", "Zwei", CALL)
    run(themen.sort_in(core, user, ("mistral", "test-model")))
    asked = model.asked[0][1][0]["content"]
    assert "Hafencafé" in asked and "Geheimsache" not in asked


# --- Forgetting --------------------------------------------------------------------------------------------------------------
def test_with_the_recording_goes_what_only_it_has_taught(net):
    core, user, model = net
    record(core, user, "r1", "Anruf", CALL)
    record(core, user, "r2", "Zweiter Anruf", CALL)
    run(merken.run_due(core))
    store.add_fact(core, user["id"], named(core, user)["Café"]["id"], "Das Café soll Hafenlicht heißen.", origin="nutzer")
    plaud.delete(core, user, "r1")
    assert set(named(core, user)) == {"Behrens", "Hausverwaltung Nordhafen", "Café"}  # the second one knows them too
    plaud.disconnect(core, user, with_recordings=True)
    assert set(named(core, user)) == {"Café"}
    assert [f["text"] for f in store.facts(core, user["id"])] == ["Das Café soll Hafenlicht heißen."]


def test_a_new_transcript_is_read_again(net):
    core, user, model = net
    record(core, user, "r1", "Anruf", CALL)
    run(merken.run_due(core))
    text = {"summary": "", "marks": [], "title": "Anruf"}
    plaud.keep_text(core, "r1", text | {"segments": json.loads(core.db.val("SELECT segments FROM recordings"))})
    assert aufnahmen.status(core, user)["left"] == 0  # nothing new in it
    plaud.keep_text(core, "r1", text | {"segments": [{"s": 0, "e": 0, "w": "", "t": "Lindner backt den Kuchen für das Café in der Halle, das ist jetzt endlich abgemacht worden."}]})
    model.answer = {"eintraege": [{"name": "Lindner", "art": "person", "fakten": []}]}
    assert run(merken.run_due(core)) == 1 and set(named(core, user)) == {"Lindner"}


def test_forget_everything_from_recordings(net, admin):
    core, user, model = net
    record(core, user, "r1", "Anruf", CALL)
    run(merken.run_due(core))
    state = admin.delete("/api/netz/aufnahmen").json()
    assert not state["aufnahmen"]["on"] and not named(core, user) and plaud.row(core, user, "r1")
    assert run(merken.run_due(core)) == 0
    assert admin.put("/api/netz/einstellungen", json={"aufnahmen": True}).json()["aufnahmen"]["left"] == 1


# --- Pages, chat, Telegram, rights ---------------------------------------------------------------------------------------------
def test_pages(net, admin):
    core, user, model = net
    folder = themen.create(core, user, "Café in der Halle")
    record(core, user, "r1", "Anruf Hausverwaltung", CALL, topic=folder)
    assert admin.get("/api/aufnahmen/r1").json()["netz"] == {"items": [], "left": 1}
    run(merken.run_due(core))
    found = admin.get("/api/aufnahmen/r1").json()["netz"]
    assert found["left"] == 0 and [e["name"] for e in found["items"]][-2:] == ["Behrens", "Hausverwaltung Nordhafen"]
    assert admin.get(f"/api/aufnahmen/themen/{folder}").json()["netz"]["items"] == found["items"]
    person = next(e for e in found["items"] if e["name"] == "Behrens")
    fact = admin.get(f"/api/netz/knoten/{person['id']}").json()["facts"][0]
    assert fact["aufnahme"] == {"name": "Anruf Hausverwaltung", "href": "#/aufnahmen/r1?t=12000"}
    assert admin.get("/api/netz").json()["status"]["aufnahmen"]["read"] == 1


def test_a_recording_nobody_has_read_is_in_the_picture_too(net, admin):
    core, user, model = net
    record(core, user, "r1", "Einkaufen", [("", "Milch und Brot.")], kind="todo")
    edges = [e for e in graph.build(core, user)["edges"] if "rec:r1" in (e["a"], e["b"])]
    assert [{e["a"], e["b"]} for e in edges] == [{"rec:r1", "ich"}]
    make_user(admin, EMPLOYEE)
    other = login_as(admin.app, EMPLOYEE)
    assert not [n for n in other.get("/api/netz").json()["nodes"] if n["kind"] == "aufnahme"]
    core.set("plaud_enabled", "0")
    graph.touch(core, user["id"])
    assert not [n for n in graph.build(core, user)["nodes"] if n["kind"] == "aufnahme"]


def test_chat_and_telegram(net):
    core, user, model = net
    record(core, user, "r1", "Anruf Hausverwaltung", CALL)
    record(core, user, "old", "Alt", CALL, days=90, kind="")
    run(merken.run_due(core))
    ctx = ToolContext(core=core, user=user, conversation_id="")
    tool = TOOLS_BY_NAME["wissensnetz"].handler
    assert run(tool(ctx, aktion="aufnahmen")) == {"aufnahmen_fuers_netz_lesen": True, "aufnahmen": 2, "gelesen": 1, "noch_zu_lesen": 0, "aeltere_ungelesen": 1}
    assert run(tool(ctx, aktion="zeigen", name="Behrens"))["verbunden_mit"]["aufnahme"] == ["Anruf Hausverwaltung"]
    assert run(tool(ctx, aktion="aufnahmen", an=False))["aufnahmen_fuers_netz_lesen"] is False
    assert "keine Aufnahmen" in run(netz_telegram.answer(core, user, "aufnahmen"))
    assert "noch 1 von 2" in run(netz_telegram.answer(core, user, "aufnahmen alle"))
    with servertext.using("en"):
        assert "recordings" in servertext.translate_message(run(netz_telegram.answer(core, user, "aufnahmen aus")))


def test_the_switch_appears_in_an_older_database(net):
    core, user, model = net
    core.db.x("ALTER TABLE netz_prefs DROP COLUMN aufnahmen")
    core.db.x("ALTER TABLE netz_prefs DROP COLUMN rec_alle")
    config = core.config
    again = Core(config)
    assert store.prefs(again, user["id"])["aufnahmen"] is True and store.prefs(again, user["id"])["rec_alle"] is False
