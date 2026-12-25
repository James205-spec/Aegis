"""Topics (aegis/plaud/themen.py): recordings about the same thing in one folder, thoughts in order, next steps."""
from __future__ import annotations

import json

import pytest

from aegis import search, servertext
from aegis.llm import LLMError
from aegis.osint import ai
from aegis.plaud import PlaudError, abruf, auswerten, store, themen
from aegis.plaud import telegram as ptelegram

from .conftest import EMPLOYEE, login_as, make_user
from .plaud_server import PlaudServer
from .test_plaud import _tool, connect, ready, run, talk  # noqa: F401 (ready is a fixture)

BAKERY = [(0, "Speaker 1", "Ich will im Sommer ein kleines Café in der Halle aufmachen."), (6000, "Speaker 1", "Die Röstung soll man vom Tresen aus sehen.")]
RENT = [(0, "Speaker 1", "Noch mal zum Café. Die Miete für die Fläche ist die große Frage."), (7000, "Speaker 1", "Ich sollte bald mit der Verwaltung reden.")]
CAR = [(0, "Speaker 1", "Das Auto macht seit gestern komische Geräusche beim Bremsen.")]
ORDERED = {"stand": "Im Sommer soll ein Café in der Halle entstehen.", "aeste": [
    {"titel": "Konzept", "punkte": [{"text": "Die Röstung ist vom Tresen aus zu sehen.", "aufnahme": "A1", "zitat": "Die Röstung soll man vom Tresen aus sehen"},
                                    {"text": "Es gibt auch Kuchen.", "aufnahme": "A1", "zitat": "Kuchen wäre auch schön"}]},
    {"titel": "Erfunden", "punkte": [{"text": "Alles neu.", "aufnahme": "A1", "zitat": "das hat niemand gesagt"}]}],
    "offen": [{"text": "Wie hoch ist die Miete?", "aufnahme": "A1", "zitat": "Die Miete für die Fläche ist die große Frage"},  # really said in A2
              {"text": "Wie viele Sorten Kaffee gibt es?", "aufnahme": "A1", "zitat": "Die Röstung soll man vom Tresen aus sehen"}],  # nobody asks that
    "schritte": [{"text": "Mit der Verwaltung über die Fläche sprechen", "aufnahme": "A2", "zitat": "Ich sollte bald mit der Verwaltung reden"}]}


def answers(monkeypatch, groups=None, ordered=ORDERED, seen=None):
    """A scripted model. ``groups`` gets {title: mark} and returns the answer to "which belong together"."""
    monkeypatch.setattr(auswerten, "target", lambda core: ("mistral", "test-model"))

    async def ask(core, target, messages, temperature=0.1):
        text = messages[0]["content"]
        if seen is not None:
            seen.append(text)
        if text.startswith("Ordne eine Tonaufnahme"):
            return '{"art": "notiz", "grund": "Gedanken"}', "Test"
        if "<aufnahmen>" in text:
            marks = {line.split("„")[1].split("“")[0]: line.split(":")[0] for line in text.split("<aufnahmen>")[1].split("</aufnahmen>")[0].splitlines() if line.startswith("A")}
            return json.dumps((groups or same)(marks)), "Test"
        if "<aufnahme nummer" in text:
            return json.dumps(ordered), "Test"
        return json.dumps({"worum": "Ein Gedanke."}), "Test"
    monkeypatch.setattr(ai, "ask", ask)


def same(marks):
    found = [marks[t] for t in ("Café Idee", "Café Miete") if t in marks]
    return {"themen": [{"thema": "Café in der Halle", "worum": "Ein Café im Sommer.", "aufnahmen": found}]}


def plaud():
    return PlaudServer([talk("a", "Café Idee", 3, 3, lines=BAKERY, summary=""), talk("b", "Café Miete", 2, 1, lines=RENT, summary=""),
                        talk("c", "Auto", 1, lines=CAR, summary="")])


@pytest.fixture
def cafe(ready, monkeypatch):  # noqa: F811
    core, user = ready
    answers(monkeypatch)
    core.set("plaud_ai_enabled", "1")
    server = plaud()
    connect(core, user, server)
    return core, user, server


def topic(core, user):
    return themen.detail(core, user, themen.listing(core, user)[0]["id"])


def ids(core, user):
    return {r["title"]: r["id"] for r in store.listing(core, user)["items"]}


def test_same_subject_comes_together_and_in_order(cafe):
    core, user, _ = cafe
    listed = themen.listing(core, user)
    assert [(t["name"], t["recordings"], t["steps"], t["branches"]) for t in listed] == [("Café in der Halle", 2, 1, ["Konzept"])]
    found, rec = topic(core, user), ids(core, user)
    assert [r["title"] for r in found["recordings"]] == ["Café Miete", "Café Idee"] and found["fresh"]
    # Only what was really said, with its place; a mixed-up number is put right by the quote
    assert found["aeste"] == [{"titel": "Konzept", "punkte": [{"t": "Die Röstung ist vom Tresen aus zu sehen.", "r": rec["Café Idee"], "s": 6000,
                                                              "q": "Die Röstung soll man vom Tresen aus sehen"}]}]
    assert [(p["r"], p["s"]) for p in found["offen"]] == [(rec["Café Miete"], 0)]
    assert {r["title"]: r["topic"] for r in store.listing(core, user)["items"]} == {"Auto": "", "Café Miete": "Café in der Halle", "Café Idee": "Café in der Halle"}
    assert core.db.val("SELECT count(*) FROM notifications WHERE text = 'Neues Thema: Café in der Halle (2 Aufnahmen)'") == 1


def test_a_new_recording_joins_and_nothing_is_asked_twice(cafe, monkeypatch):
    core, user, server = cafe
    seen = []
    answers(monkeypatch, lambda marks: {"themen": [{"thema": "T1", "aufnahmen": [marks["Café Name"], "A99"]}]}, seen=seen)
    run(abruf.run(core, user))
    assert not seen  # no news, no questions
    server.recordings.append(talk("d", "Café Name", 1, -1, lines=[(0, "Speaker 1", "Das Café könnte Hafenröstung heißen.")], summary=""))
    run(abruf.run(core, user))
    assert topic(core, user)["recordings"][0]["title"] == "Café Name" and topic(core, user)["fresh"]
    assert "T1: Café in der Halle: Im Sommer soll" in next(q for q in seen if "<aufnahmen>" in q)
    assert "Hafenröstung" in next(q for q in seen if "<aufnahme nummer" in q)
    # The step from before is not lost once somebody has decided about it, and the model hears of it
    themen.set_step(core, user, topic(core, user)["id"], topic(core, user)["schritte"][0]["id"], "verworfen")
    seen.clear()
    again = run(themen.order(core, user, topic(core, user)["id"]))
    assert [s["status"] for s in again["schritte"]] == ["verworfen"] and "Mit der Verwaltung über die Fläche sprechen" in seen[0]


@pytest.mark.parametrize("new", [
    {"thema": "Allein", "aufnahmen": ["A1"]}, {"thema": "Telefonate", "aufnahmen": ["A1", "A2"]}, {"thema": "", "aufnahmen": ["A1", "A2"]},
    {"thema": "Falsch", "aufnahmen": ["A1", "A77"]}, {"thema": "Falsch", "aufnahmen": "A1"}, {"thema": "T7", "aufnahmen": ["A1", "A2"]}, "Unsinn"])
def test_no_topic_out_of_nothing(ready, monkeypatch, new):  # noqa: F811
    core, user = ready
    answers(monkeypatch, lambda marks: {"themen": [new]})
    core.set("plaud_ai_enabled", "1")
    connect(core, user, plaud())
    assert themen.listing(core, user) == [] and core.db.val("SELECT count(*) FROM recordings WHERE sorted = 1") == 3


@pytest.mark.parametrize("answer", [
    lambda a, b: {"themen": [{"thema": "Café", "aufnahmen": f"{a}, {b}"}]},
    lambda a, b: {"themen": [{"thema": "Café", "aufnahmen": [f"{a}: Café Idee", b]}]},
    lambda a, b: {"themen": [{"thema": "Café", "aufnahme": a}, {"thema": "café", "aufnahme": b}]}])
def test_models_are_not_strict(ready, monkeypatch, answer):  # noqa: F811
    core, user = ready
    answers(monkeypatch, lambda marks: answer(marks["Café Idee"], marks["Café Miete"]))
    core.set("plaud_ai_enabled", "1")
    connect(core, user, plaud())
    assert [(t["name"], t["recordings"]) for t in themen.listing(core, user)] == [("Café", 2)]


def test_the_user_decides(admin, cafe, monkeypatch):
    core, user, _ = cafe
    rec, found = ids(core, user), topic(core, user)
    base = f"/api/aufnahmen/themen/{found['id']}"
    # Out of the topic: stays out, although the model would put it back
    assert admin.post(f"/api/aufnahmen/{rec['Café Miete']}/thema", json={"thema": ""}).json()["topic"] == ""
    view = admin.get(base).json()
    assert not view["fresh"] and not view["offen"] and [r["title"] for r in view["recordings"]] == ["Café Idee"]
    core.db.x("UPDATE recordings SET sorted = 0")
    run(abruf.run(core, user))
    assert ids(core, user) and store.detail(core, user, rec["Café Miete"])["topic"] == ""
    # A topic of their own
    made = admin.post(f"/api/aufnahmen/{rec['Auto']}/thema", json={"neu": " Mein  Auto "}).json()
    assert made["topic"] == "Mein Auto"
    assert admin.post("/api/aufnahmen/themen", json={"name": "mein auto"}).json()["id"] == made["topic_id"]  # no second one of that name
    assert admin.patch(base, json={"name": "Hafencafé"}).status_code == 200 and admin.get(base).json()["name"] == "Hafencafé"
    assert admin.patch(base, json={"name": "  "}).status_code == 422
    # Dissolved: the recordings stay, the topic does not come back
    assert admin.delete(base).status_code == 200 and admin.get(base).status_code == 404
    core.db.x("UPDATE recordings SET sorted = 0")
    run(abruf.run(core, user))
    assert [t["name"] for t in themen.listing(core, user)] == ["Mein Auto"] and store.stats(core, user)["total"] == 3


def test_an_empty_topic_of_aegis_goes(cafe):
    core, user, _ = cafe
    for title, rec_id in ids(core, user).items():
        if title.startswith("Café"):
            store.delete(core, user, rec_id)
    assert themen.listing(core, user) == []


def test_steps_to_the_board(admin, cafe):
    core, user, _ = cafe
    found = topic(core, user)
    base, step = f"/api/aufnahmen/themen/{found['id']}", found["schritte"][0]
    assert admin.post(f"{base}/board", json={"schritt": step["id"]}).json() == {"anzahl": 1}
    todo = core.db.one("SELECT title, description FROM todos")
    assert todo["title"] == step["t"] and f"#/aufnahmen/thema/{found['id']}" in todo["description"]
    assert admin.post(f"{base}/board", json={}).json() == {"anzahl": 0} and core.db.val("SELECT count(*) FROM todos") == 1
    assert admin.post(f"{base}/board", json={"schritt": "nope"}).status_code == 404
    assert admin.patch(f"{base}/schritte/{step['id']}", json={"status": "quatsch"}).status_code == 422
    assert run(themen.order(core, user, found["id"]))["schritte"][0]["todo_id"]  # ordered again: still on the board, not suggested twice
    assert len(topic(core, user)["schritte"]) == 1


def test_switched_off_or_model_away(ready, monkeypatch):  # noqa: F811
    core, user = ready
    core.set("plaud_topics", "0")
    core.set("plaud_ai_enabled", "1")
    answers(monkeypatch)
    connect(core, user, plaud())
    assert themen.listing(core, user) == []
    core.set("plaud_topics", "1")
    works = ai.ask

    async def down(*args, **kwargs):
        raise LLMError("Der Anbieter antwortet nicht.")
    monkeypatch.setattr(ai, "ask", down)
    run(abruf.run(core, user))
    assert themen.listing(core, user) == []
    monkeypatch.setattr(ai, "ask", works)
    run(abruf.run(core, user))
    assert len(themen.listing(core, user)) == 1  # asked again
    answers(monkeypatch, ordered={"stand": "Nichts."})
    with pytest.raises(PlaudError, match="brauchbare"):
        run(themen.order(core, user, topic(core, user)["id"]))
    assert topic(core, user)["aeste"]  # the good result from before stays


def test_much_text_fits_into_one_question(ready, monkeypatch):  # noqa: F811
    core, user = ready
    seen = []
    answers(monkeypatch, lambda marks: {"themen": [{"thema": "Lang", "aufnahmen": list(marks.values())}]}, seen=seen)
    core.set("plaud_ai_enabled", "1")
    long = [(i * 1000, "Speaker 1", f"Satz {i} " + "über den Umbau der Halle " * 8) for i in range(300)]
    connect(core, user, PlaudServer([talk("a", "Café Idee", 3, 3, lines=BAKERY, summary=""), talk("b", "Lang 1", 60, 2, lines=long), talk("c", "Lang 2", 60, 1, lines=long)]))
    question = next(q for q in seen if "<aufnahme nummer" in q)
    assert len(question) < themen.BUDGET + 4000 and "Die Röstung soll man vom Tresen aus sehen." in question  # the short one is there completely


def test_belongs_to_one_person(admin, cafe):
    core, user, _ = cafe
    make_user(admin, EMPLOYEE, "admin")
    other, found = login_as(admin.app, EMPLOYEE), topic(core, user)
    base = f"/api/aufnahmen/themen/{found['id']}"
    assert other.get("/api/aufnahmen/themen").json() == []
    for method, path, body in (("GET", "", None), ("DELETE", "", None), ("PATCH", "", {"name": "x"}), ("POST", "/ordnen", None), ("POST", "/board", {}), ("GET", "/pdf", None)):
        assert other.request(method, base + path, json=body).status_code == 404, path
    connect(core, dict(core.find_user(EMPLOYEE["email"])), PlaudServer([talk()]))
    theirs = other.get("/api/aufnahmen").json()["items"][0]["id"]
    assert other.post(f"/api/aufnahmen/{theirs}/thema", json={"thema": found["id"]}).status_code == 404


def test_topics_in_chat_telegram_search_and_pdf(admin, cafe):
    core, user, _ = cafe
    found = topic(core, user)
    assert admin.get(f"/api/aufnahmen/themen/{found['id']}/pdf").content.startswith(b"%PDF")
    assert _tool(core, user, "aufnahmen", aktion="themen")["themen"][0]["thema"] == "Café in der Halle"
    read = _tool(core, user, "aufnahmen", aktion="thema", thema="café")
    assert "## Konzept\n\n- Die Röstung ist vom Tresen aus zu sehen. (Café Idee, 00:06)" in read["gedanken"] and len(read["aufnahmen"]) == 2
    assert "gibt es nicht" in _tool(core, user, "aufnahmen", aktion="thema", thema="Mondflug")["fehler"]
    assert _tool(core, user, "aufnahme_bearbeiten", aktion="thema_zuordnen", aufnahme="Auto", thema="Werkstatt")["erledigt"] == "Auto: Werkstatt"
    assert _tool(core, user, "aufnahme_bearbeiten", aktion="thema_zuordnen", aufnahme="Auto")["erledigt"] == "Auto: kein Thema"
    assert _tool(core, user, "aufnahme_bearbeiten", aktion="schritte_ins_board", thema="Café")["erledigt"].startswith("1 Aufgaben")
    say = lambda text="", lang="de": servertext.translate_message(run(ptelegram.answer(core, user, text)), lang)  # noqa: E731
    assert "Café in der Halle (2 Aufnahmen)" in say("themen")
    number = next(line.split(".")[0] for line in say("themen").splitlines() if "Café in" in line)
    assert "Konzept:\n• Die Röstung ist" in say(f"thema {number}") and "Offene Fragen:\n• Wie hoch ist die Miete?" in say("thema café")
    assert "Your topics:" in say("topics", "en") and "Café in der Halle (2 recordings)" in say("topics", "en") and "Open questions:" in say("topic café", "en")
    assert any(i["link"] == f"#/aufnahmen/thema/{found['id']}" for i in search.search(core, user, "Halle", ["aufnahmen"])["groups"][0]["items"])
