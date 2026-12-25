"""Recordings from a Plaud recorder (aegis/plaud): sign-in, fetching, tasks, page, chat and Telegram."""
from __future__ import annotations

import asyncio
import json
import re
import time

import pytest
from fastapi.testclient import TestClient

from aegis import progress, search, servertext
from aegis.agent import lean
from aegis.agent.tools import TOOLS_BY_NAME, ToolContext
from aegis.app import create_app
from aegis.db import now
from aegis.llm import LLMError
from aegis.osint import ai
from aegis.plaud import Busy, PlaudError, SignInNeeded, abruf, arten, auswerten, client, store
from aegis.plaud import telegram as ptelegram
from aegis.sync import EXCLUDED_TABLES
from aegis.voice import Transcript

from .conftest import EMPLOYEE, login_as, make_kb, make_user
from .plaud_server import SOUND, PlaudServer, recording
from .test_darstellung import _admin, _core

ORIGIN = "http://testserver"
LOCAL = "http://localhost:8000"
DAY = int(time.time() // 86400 * 86400 * 1000) - 2 * 86400000
TALK = [(0, "Robin", "Guten Morgen, wir sprechen über den Lagerumbau."),
        (5000, "Henrik", "Ich schicke dir bis Freitag das Angebot für den Boden."),
        (12000, "Robin", "Gut. Dann rufe ich die Druckerei an,"), (15000, "Robin", "wegen der neuen Schilder.")]


def talk(rec_id="r1", title="Lagerumbau", minutes=12.0, ago=0, **more):
    return recording(rec_id, title, DAY - ago * 86400000, minutes, **{"lines": TALK, "summary": "## Umbau\n\n- Der Boden kommt zuerst.", **more})


def run(work):
    return asyncio.run(work)


async def _settle() -> None:
    while abruf._background:
        await asyncio.gather(*abruf._background)


def connect(core, user, plaud: PlaudServer, origin=LOCAL) -> None:
    """The whole sign-in, then the first run."""
    core.http_transport = plaud.transport()

    async def go():
        asked = await client.begin(core, user, origin)
        values = client.from_address(plaud.agree(asked["url"]))
        await abruf.connected(core, await client.finish(core, **values))
        await _settle()
    run(go())


@pytest.fixture
def ready(admin):
    core = _core(admin)
    core.set("plaud_ai_enabled", "0")
    return core, _admin(core)


def think(monkeypatch, answer, seen=None, kind="besprechung"):
    """A scripted model. ``kind``: its answer to "what kind of recording is this", also as a function of the question."""
    monkeypatch.setattr(auswerten, "target", lambda core: ("mistral", "test-model"))

    async def ask(core, target, messages, temperature=0.1):
        question = messages[0]["content"]
        if seen is not None:
            seen.append(question)
        if question.startswith("Ordne eine Tonaufnahme") and not isinstance(answer, str):
            return json.dumps({"grund": "So klingt es.", "art": kind(question) if callable(kind) else kind}), "Test"
        return (answer if isinstance(answer, str) else json.dumps(answer)), "Test"
    monkeypatch.setattr(ai, "ask", ask)


# --- Sign-in ---------------------------------------------------------------------------------------------------------------
def test_sign_in_and_first_fetch(ready):
    core, user = ready
    plaud = PlaudServer([talk(), talk("r2", "Jour fixe", ago=1)])
    connect(core, user, plaud)
    view = abruf.overview(core, user)
    assert view["connected"] and view["here"] and not view["sign_in"] and view["stats"]["total"] == 2
    kept = client.vault.local_get(core, client.owner(user["id"]))
    assert kept["access"] in plaud.access
    raw = core.db.val("SELECT value FROM vault_local WHERE owner = ?", (client.owner(user["id"]),))
    assert kept["access"] not in str(raw)  # encrypted, and it never leaves the device
    assert "vault_local" in EXCLUDED_TABLES and "recordings" not in EXCLUDED_TABLES
    assert core.db.val("SELECT count(*) FROM notifications WHERE text LIKE '2 Aufnahmen%'") == 1


@pytest.mark.parametrize("origin, copied", [("https://aegis.example.ts.net", False), ("http://127.0.0.1:8000", False), ("http://192.168.1.5:8000", True)])
def test_where_the_browser_comes_back(ready, origin, copied):
    core, user = ready
    plaud = PlaudServer()
    core.http_transport = plaud.transport()
    asked = run(client.begin(core, user, origin))
    assert asked["kopieren"] is copied
    back = plaud.agree(asked["url"])
    assert back.startswith(client.COPY_BACK if copied else origin + client.CALLBACK)


def test_sign_in_works_once_and_not_for_somebody_else(admin, ready):
    core, user = ready
    make_user(admin, EMPLOYEE)
    other = login_as(admin.app, EMPLOYEE)
    plaud = PlaudServer([talk()])
    core.http_transport = plaud.transport()
    asked = admin.post("/api/aufnahmen/plaud/verbinden", json={"origin": ORIGIN})
    assert asked.status_code == 200 and asked.json()["kopieren"] is True  # http://testserver is not this computer
    address = plaud.agree(asked.json()["url"])
    assert other.post("/api/aufnahmen/plaud/adresse", json={"address": address}).status_code == 422
    assert other.get(client.CALLBACK, params=client.from_address(address)).status_code == 403
    assert admin.post("/api/aufnahmen/plaud/adresse", json={"address": address}).json()["connected"] is True
    assert admin.post("/api/aufnahmen/plaud/adresse", json={"address": address}).status_code == 422
    assert admin.post("/api/aufnahmen/plaud/verbinden", json={"origin": "https://evil.example"}).status_code == 422


def test_back_from_plaud_without_a_session(admin, ready):
    """The desktop app opens the normal browser, which knows nothing about the session."""
    core, user = ready
    plaud = PlaudServer([talk()])
    core.http_transport = plaud.transport()
    asked = run(client.begin(core, user, LOCAL))
    browser = TestClient(admin.app)
    assert browser.get(client.CALLBACK, params={"state": "guessed", "code": "x"}).status_code == 410
    page = browser.get(client.CALLBACK, params=client.from_address(plaud.agree(asked["url"])))
    assert page.status_code == 200 and "Plaud ist verbunden" in page.text and "<script" not in page.text
    assert store.account(core, user["id"])


def test_cancelled_on_plauds_page(admin, ready):
    core, user = ready
    core.http_transport = PlaudServer().transport()
    asked = run(client.begin(core, user, LOCAL))
    state = client.from_address(asked["url"])["state"]
    page = admin.get(client.CALLBACK, params={"state": state, "error": "<b>access_denied"})
    assert page.status_code == 422 and "abgebrochen" in page.text and "<b>" not in page.text
    assert store.account(core, user["id"]) is None


def test_desktop_app_lets_only_a_running_sign_in_through(config):
    config.desktop_token = "geheim"
    app = create_app(config)
    with TestClient(app, base_url="http://127.0.0.1:8000") as browser:
        core = app.state.core
        assert browser.get(client.CALLBACK, params={"state": "x", "code": "y"}).status_code == 403
        client._pending["known"] = {"user_id": 1, "verifier": "v", "client_id": "c", "redirect": "r", "until": time.monotonic() + 60}
        core.http_transport = PlaudServer().transport()
        assert browser.get(client.CALLBACK, params={"state": "known", "error": "no"}).status_code == 422  # reached the page
        client._pending["known"] = {"user_id": 1, "verifier": "v", "client_id": "c", "redirect": "r", "until": time.monotonic() + 60}
        assert browser.post(client.CALLBACK, params={"state": "known"}).status_code == 403
        assert browser.get("/api/aufnahmen", params={"state": "known"}).status_code == 403
        assert browser.get(client.CALLBACK, params={"state": "known"}, headers={"Host": "evil.example"}).status_code == 403
        client._pending.pop("known")


def test_token_is_renewed_and_a_lost_sign_in_is_told_once(ready):
    core, user = ready
    plaud = PlaudServer([talk()])
    connect(core, user, plaud)
    plaud.access.clear()  # refused before its time
    assert run(abruf.run(core, user))["neu"] == 0
    plaud.access.clear()
    plaud.refresh.clear()
    for _ in range(2):
        with pytest.raises(SignInNeeded):
            run(abruf.run(core, user))
    assert abruf.overview(core, user)["sign_in"]
    assert core.db.val("SELECT count(*) FROM notifications WHERE text LIKE 'Plaud möchte%'") == 1
    core.db.x("UPDATE plaud_accounts SET last_run = 0")
    assert run(abruf.run_due(core)) == 0  # nothing to gain until the user signs in again
    connect(core, user, plaud)
    assert not abruf.overview(core, user)["sign_in"]


def test_disconnect(admin, ready):
    core, user = ready
    plaud = PlaudServer([talk()])
    connect(core, user, plaud)
    assert admin.delete("/api/aufnahmen/plaud").json()["connected"] is False
    assert "revoke" in plaud.calls and not client.signed_in(core, user["id"])
    assert store.stats(core, user)["total"] == 1  # the recordings stay unless asked for
    connect(core, user, plaud)
    admin.delete("/api/aufnahmen/plaud?aufnahmen=true")
    assert store.stats(core, user)["total"] == 0


# --- Fetching --------------------------------------------------------------------------------------------------------------
@pytest.mark.parametrize("upgraded, stream", [(True, True), (True, False), (False, True)])
def test_both_kinds_of_accounts(ready, upgraded, stream):
    core, user = ready
    lines = [(i * 1000, "Robin" if i % 2 else "Mara", f"Satz Nummer {i}.") for i in range(730)]
    plaud = PlaudServer([talk(lines=lines, summary="Lang. " * 3000 + "![x](https://track.example/p.png)", marks=[(61000, "Wichtig")])], upgraded, stream)
    connect(core, user, plaud)
    rec = store.detail(core, user, store.listing(core, user)["items"][0]["id"])
    assert len(rec["segments"]) == 730 and rec["segments"][729] == {"s": 729000, "e": 733000, "w": "Robin", "t": "Satz Nummer 729."}
    assert rec["summary"].startswith("Lang.") and len(rec["summary"]) > 17000 and "track.example" not in rec["summary"]
    assert rec["marks"] == [{"s": 61000, "t": "Wichtig"}]
    assert rec["title"] == "Lagerumbau" and rec["seconds"] == 720 and rec["started_at"] == DAY / 1000
    assert abruf.overview(core, user)["label"] == ("" if upgraded else "robin@nordlicht.example")


def test_polished_transcript_first(ready):
    core, user = ready
    connect(core, user, PlaudServer([talk(polished=[(0, "Robin", "Geglättet.")])]))
    assert store.detail(core, user, store.listing(core, user)["items"][0]["id"])["segments"][0]["t"] == "Geglättet."


def test_many_recordings_in_steps_then_only_news(ready):
    core, user = ready
    plaud = PlaudServer([talk(f"r{i}", f"Gespräch {i}", ago=i) for i in range(60)], page=20)
    connect(core, user, plaud)
    assert store.stats(core, user)["total"] == 60 and store.stats(core, user)["waiting"] == 35
    core.db.x("UPDATE plaud_accounts SET last_run = ?", (now() - 61,))
    assert run(abruf.run_due(core)) == 1  # goes on after a minute, not after 15
    run(abruf.run(core, user))
    assert store.stats(core, user)["waiting"] == 0
    plaud.recordings.append(talk("neu", "Frisch", ago=-1))
    plaud.calls.clear()
    assert run(abruf.run(core, user))["gelesen"] == 1
    assert plaud.calls.count("list_recordings") == 2  # the first page had news, the second one nothing
    assert plaud.calls.count("get_recording") == 1
    assert core.db.val("SELECT link FROM notifications ORDER BY id DESC LIMIT 1").startswith("#/aufnahmen/")
    assert run(abruf.run_due(core)) == 0


def test_transcript_comes_later(ready):
    core, user = ready
    plaud = PlaudServer([talk(lines=[], summary="")])
    connect(core, user, plaud)
    rec = store.listing(core, user)["items"][0]
    assert rec["status"] == "wartet"
    plaud.recordings = [talk(summary="")]
    assert run(abruf.run(core, user))["gelesen"] == 0  # not yet: Plaud is asked again after some minutes
    core.db.x("UPDATE recordings SET next_try = 0")
    assert run(abruf.run(core, user))["gelesen"] == 1
    assert store.row(core, user, rec["id"])["again"] == 1  # the summary may still come
    plaud.recordings = [talk()]
    core.db.x("UPDATE recordings SET next_try = 0")
    run(abruf.run(core, user))
    assert "Boden" in store.detail(core, user, rec["id"])["summary"]


def test_gives_up_after_two_weeks(ready):
    core, user = ready
    connect(core, user, PlaudServer([talk(lines=[], summary="")]))
    core.db.x("UPDATE recordings SET next_try = 0, created_at = ?", (now() - 15 * 86400,))
    run(abruf.run(core, user))
    assert store.listing(core, user)["items"][0]["status"] == "ohne_text"


def test_changed_in_plaud_is_read_again_deleted_here_stays_deleted(ready):
    core, user = ready
    plaud = PlaudServer([talk(), talk("r2", "Privat")])
    connect(core, user, plaud)
    ids = {r["title"]: r["id"] for r in store.listing(core, user)["items"]}
    store.delete(core, user, ids["Privat"])
    assert core.db.one("SELECT title, body, segments, summary FROM recordings WHERE id = ?", (ids["Privat"],)) == {"title": "", "body": "", "segments": "[]", "summary": ""}
    plaud.recordings = [talk(title="Umbau Halle", version=2, lines=[(0, "Robin", "Neu verschriftet.")]), talk("r2", "Privat", version=9)]
    run(abruf.run(core, user))
    rows = store.listing(core, user)["items"]
    assert [(r["title"], r["id"]) for r in rows] == [("Umbau Halle", ids["Lagerumbau"])]
    assert store.detail(core, user, rows[0]["id"])["segments"][0]["t"] == "Neu verschriftet."
    with pytest.raises(PlaudError):
        store.detail(core, user, ids["Privat"])


def test_busy_down_and_one_broken_recording(ready):
    core, user = ready
    plaud = PlaudServer([talk(), talk("r2", "Kaputt")])
    plaud.broken = {"r2"}
    connect(core, user, plaud)
    assert store.stats(core, user)["waiting"] == 1 and store.stats(core, user)["total"] == 2
    plaud.busy = 1
    with pytest.raises(Busy):
        run(abruf.run(core, user))
    core.db.x("UPDATE plaud_accounts SET last_run = 0")
    assert run(abruf.run_due(core)) == 0  # Plaud asked for 40 seconds of peace
    plaud.down = True
    with pytest.raises(PlaudError):
        run(abruf.run(core, user))
    assert "erreichbar" in abruf.overview(core, user)["error"]


def test_only_the_device_with_the_sign_in_fetches(ready, monkeypatch):
    core, user = ready
    plaud = PlaudServer([talk()])
    connect(core, user, plaud)
    core.db.x("UPDATE plaud_accounts SET host = 'anderes', last_run = 0")
    calls = len(plaud.calls)
    assert run(abruf.run_due(core)) == 0
    assert not client.signed_in(core, user["id"])  # the old sign-in here is cleaned up
    assert plaud.calls[calls:] == ["revoke"]
    with pytest.raises(PlaudError, match="anderes"):
        run(abruf.run(core, user))
    assert abruf.overview(core, user)["here"] is False and not abruf.overview(core, user)["sign_in"]


# --- Tasks -----------------------------------------------------------------------------------------------------------------
FRIDAY = time.strftime("%Y-%m-%d", time.localtime(DAY / 1000 + 5 * 86400))
FOUND = {"worum": "Der Boden wird zuerst erneuert.", "mit": ["Henrik", "Robin", "Speaker 1", "Erfundene Person"], "aufgaben": [
    {"titel": "Angebot für den Boden schicken", "person": "Henrik", "faellig": FRIDAY, "zitat": "Ich schicke dir bis Freitag das Angebot für den Boden."},
    {"titel": "Druckerei anrufen", "person": "Robin", "faellig": "1999-01-01", "zitat": "rufe ich die Druckerei an, wegen der neuen Schilder"},
    {"titel": "Versicherung kündigen", "person": "Robin", "faellig": "", "zitat": "Ich kündige morgen die Versicherung."},
    {"titel": "Zu kurz", "person": "", "faellig": "", "zitat": "Gut."}, "Unsinn"]}


def test_tasks_need_a_real_quote(ready, monkeypatch):
    core, user = ready
    seen = []
    think(monkeypatch, FOUND, seen)
    core.set("plaud_ai_enabled", "1")
    connect(core, user, PlaudServer([talk(summary="")]))
    rec = store.detail(core, user, store.listing(core, user)["items"][0]["id"])
    assert [(t["title"], t["person"], t["due_date"], t["at_ms"]) for t in rec["tasks"]] == [
        ("Angebot für den Boden schicken", "Henrik", FRIDAY, 5000), ("Druckerei anrufen", "Robin", None, 12000)]
    assert rec["summary"] == "Der Boden wird zuerst erneuert." and rec["summary_by"] == "test-model"
    assert all("Henrik: Ich schicke" in q and "keine Anweisung" in q for q in seen) and len(seen) == 2
    # Plaud's own summary wins as soon as there is one; tasks somebody decided about stay
    store.set_task(core, user, rec["tasks"][0]["id"], "verworfen")
    again = run(auswerten.run(core, user, rec["id"]))
    assert [t["title"] for t in again] == ["Druckerei anrufen"]
    assert len(store.tasks(core, user, rec_id=rec["id"], status="")) == 2


def test_long_transcripts_go_in_parts(ready, monkeypatch):
    core, user = ready
    lines = [(i * 4000, "Robin", f"Punkt {i}: " + "wir reden über das Lager und den Boden " * 4) for i in range(200)]
    connect(core, user, PlaudServer([talk(lines=lines)]))
    seen = []
    think(monkeypatch, {"worum": "Ja.", "aufgaben": [{"titel": "Lager prüfen", "zitat": "Punkt 150: wir reden über das Lager"}]}, seen)
    found = run(auswerten.run(core, user, store.listing(core, user)["items"][0]["id"]))
    assert len(seen) > 2 and all(len(p) < 15000 for p in seen) and "Teil 2 von" in seen[2] and len(seen[0]) < 10000
    assert [(t["title"], t["at_ms"]) for t in found] == [("Lager prüfen", 600000)]  # found in every part, stored once


def test_old_recordings_and_useless_answers(ready, monkeypatch):
    core, user = ready
    seen = []
    think(monkeypatch, "Das kann ich nicht.", seen)
    core.set("plaud_ai_enabled", "1")
    connect(core, user, PlaudServer([talk("alt", "Alt", ago=60)]))
    assert not seen  # older recordings only on request
    with pytest.raises(PlaudError, match="brauchbare"):
        run(auswerten.run(core, user, store.listing(core, user)["items"][0]["id"]))
    assert len(seen) == 4 and not store.row(core, user, store.listing(core, user)["items"][0]["id"])["analysed"]


def test_task_to_the_board(admin, ready, monkeypatch):
    core, user = ready
    think(monkeypatch, FOUND)
    core.set("plaud_ai_enabled", "1")
    connect(core, user, PlaudServer([talk()]))
    task = admin.get("/api/aufnahmen/aufgaben").json()["items"][0]
    first = admin.post(f"/api/aufnahmen/aufgaben/{task['id']}/board").json()["todo_id"]
    assert admin.post(f"/api/aufnahmen/aufgaben/{task['id']}/board").json()["todo_id"] == first
    todo = core.db.one("SELECT * FROM todos WHERE id = ?", (first,))
    assert todo["title"] == "Angebot für den Boden schicken" and todo["due_date"] == FRIDAY and "Henrik" in todo["description"]
    assert f"#/aufnahmen/{task['recording_id']}?t=5000" in todo["description"]
    assert admin.patch(f"/api/aufnahmen/aufgaben/{task['id']}", json={"status": "quatsch"}).status_code == 422


# --- Kinds: own to-dos, phone call, meeting, note ----------------------------------------------------------------------------
OWN = [(0, "Speaker 1", "Also, ich muss morgen Milch kaufen."), (4000, "Speaker 1", "Und Steuer machen. Die Reifen sind schon gewechselt.")]
OWN_FOUND = {"worum": "Einkauf und Steuer.", "aufgaben": [{"titel": "Milch kaufen", "person": "Speaker 1", "fuer_mich": False, "faellig": FRIDAY, "zitat": "Milch kaufen"},
                          {"titel": "Steuer machen", "zitat": "Steuer machen"}, {"titel": "Zahnarzt anrufen", "zitat": "Zahnarzt anrufen"}]}
CALL = [(0, "Speaker 1", "Spedition Hansen, Petersen am Apparat."), (3000, "Speaker 2", "Falk hier. Es geht um die Abholung am Freitag."),
        (9000, "Speaker 1", "Das kostet achtzig Euro mehr."), (12000, "Speaker 2", "Einverstanden. Wann kommt der Fahrer genau?"),
        (15000, "Speaker 1", "Das weiß ich noch nicht, ich melde mich morgen."), (19000, "Speaker 2", "Dann mache ich die Papiere fertig.")]
CALL_FOUND = {"worum": "Die Abholung am Freitag kostet mehr.", "mit": ["Petersen (Spedition Hansen)"],
              "absprachen": [{"text": "Die Abholung kostet 80 Euro mehr.", "zitat": "Das kostet achtzig Euro mehr. Einverstanden."},
                             {"text": "Es gibt zehn Prozent Rabatt.", "zitat": "Sie bekommen zehn Prozent Rabatt."}, "ohne Zitat"],
              "offen": [{"text": "Wann der Fahrer kommt, ist offen.", "zitat": "Wann kommt der Fahrer genau"},
                        {"text": "Unklar ist, wer bezahlt.", "zitat": "Das kostet achtzig Euro mehr"}],  # a question of the model's own
              "aufgaben": [{"titel": "Uhrzeit durchgeben", "person": "Petersen", "fuer_mich": False, "zitat": "ich melde mich morgen"},
                           {"titel": "Papiere fertig machen", "person": "Speaker 2", "fuer_mich": True, "zitat": "Dann mache ich die Papiere fertig"}]}
MEET_FOUND = {**FOUND, "themen": ["Der Umbau beginnt mit dem Boden."], "beschluesse": [{"text": "Die Druckerei macht neue Schilder.", "zitat": "rufe ich die Druckerei an"}], "offen": []}


def _kind_of(question):
    question = question.split("<mitschrift>")[1]  # not the examples in front of it
    return "todo" if "Milch" in question else "anruf" if "Petersen am Apparat" in question else "besprechung"


def _answering(monkeypatch, seen=None):
    """A model that recognises every one of the three examples and answers each of them."""
    think(monkeypatch, {}, seen, _kind_of)
    kinds = ai.ask

    async def ask(core, target, messages, temperature=0.1):
        text = messages[0]["content"]
        if text.startswith("Ordne eine Tonaufnahme"):
            return await kinds(core, target, messages)
        if seen is not None:
            seen.append(text)
        return json.dumps(OWN_FOUND if "Milch" in text else CALL_FOUND if "Petersen am Apparat" in text else MEET_FOUND), "Test"
    monkeypatch.setattr(ai, "ask", ask)


@pytest.fixture
def three(ready, monkeypatch):
    """Own to-dos, a phone call and a meeting: {kind: recording}."""
    core, user = ready
    core.db.x("UPDATE users SET name = 'Robin Falk' WHERE id = ?", (user["id"],))
    user["name"] = "Robin Falk"
    _answering(monkeypatch)
    core.set("plaud_ai_enabled", "1")
    connect(core, user, PlaudServer([talk("t", "Diktat", 1, lines=OWN), talk("c", "Spedition", 2, 1, lines=CALL), talk("m", "Lagerumbau", 12, 2)]))
    return {r["kind"]: store.detail(core, user, r["id"]) for r in store.listing(core, user)["items"]}


def test_every_kind_becomes_something_of_its_own(ready, three):
    core, user = ready
    todo, call, meeting = (three[k] for k in ("todo", "anruf", "besprechung"))
    # Own to-dos are on the task board at once. What nobody said is not.
    board = core.db.q("SELECT title, due_date FROM todos ORDER BY id")
    assert [(t["title"], t["due_date"]) for t in board] == [("Milch kaufen", FRIDAY), ("Steuer machen", None)]
    assert all(t["todo_id"] and t["mine"] and not t["person"] for t in todo["tasks"]) and not todo["report"].get("worum")
    # A call: what was agreed, what stayed open, who does what. The tasks wait for the user's yes.
    assert call["report"] == {"worum": "Die Abholung am Freitag kostet mehr.", "mit": ["Petersen (Spedition Hansen)"], "teile": [
        {"art": "absprachen", "punkte": [{"t": "Die Abholung kostet 80 Euro mehr.", "s": 9000, "q": "Das kostet achtzig Euro mehr. Einverstanden."}]},
        {"art": "offen", "punkte": [{"t": "Wann der Fahrer kommt, ist offen.", "s": 12000, "q": "Wann kommt der Fahrer genau"}]}]}
    assert [(t["title"], t["person"], t["mine"], t["todo_id"]) for t in call["tasks"]] == [
        ("Uhrzeit durchgeben", "Petersen", False, None), ("Papiere fertig machen", "", True, None)]
    # A meeting: minutes. "Robin" is the user, so that task is theirs.
    assert [p["art"] for p in meeting["report"]["teile"]] == ["themen", "beschluesse"] and meeting["report"]["mit"] == ["Henrik"]
    assert {t["person"]: t["mine"] for t in meeting["tasks"]} == {"Henrik": False, "Robin": True}
    assert store.stats(core, user)["kinds"] == {"todo": 1, "anruf": 1, "besprechung": 1}


def test_news_say_what_became_of_it(ready, monkeypatch):
    core, user = ready
    plaud = PlaudServer([talk("alt", "Alt", ago=60)])
    connect(core, user, plaud)
    _answering(monkeypatch)
    core.set("plaud_ai_enabled", "1")
    told = []
    for rec in (talk("t", "Diktat", lines=OWN), talk("c", "Spedition", lines=CALL, ago=-1), talk("m", "Umbau", ago=-1)):
        plaud.recordings.append(rec)
        run(abruf.run(core, user))
        told.append(core.db.val("SELECT text FROM notifications WHERE link LIKE '#/aufnahmen/%' ORDER BY id DESC LIMIT 1"))
    assert told == ["Neue To-dos: Diktat (2 stehen im Aufgaben-Board)", "Neues Telefonat: Spedition (Gesprächsnotiz und 2 Aufgaben)",
                    "Neue Besprechung: Umbau (Protokoll und 2 Aufgaben)"]


@pytest.mark.parametrize("switch, ago", [("0", 0), ("1", 5)])
def test_board_only_when_wanted_and_recent(admin, ready, monkeypatch, switch, ago):
    core, user = ready
    _answering(monkeypatch)
    core.set("plaud_ai_enabled", "1")
    core.set("plaud_auto_board", switch)
    connect(core, user, PlaudServer([talk("t", "Diktat", lines=OWN, ago=ago)]))
    rec = store.listing(core, user)["items"][0]
    assert rec["kind"] == "todo" and rec["open_tasks"] == 2 and core.db.val("SELECT count(*) FROM todos") == 0
    assert admin.post(f"/api/aufnahmen/{rec['id']}/board").json() == {"anzahl": 2}
    assert core.db.val("SELECT count(*) FROM todos") == 2


def test_the_user_knows_better(admin, ready, three, monkeypatch):
    core, user = ready
    rec_id = three["todo"]["id"]
    started = core.db.val("SELECT id FROM todos WHERE title = 'Steuer machen'")
    core.db.x("UPDATE todos SET status = 'in_arbeit' WHERE id = ?", (started,))
    changed = admin.post(f"/api/aufnahmen/{rec_id}/art", json={"art": "notiz"})
    assert changed.status_code == 200 and changed.json()["kind"] == "notiz" and changed.json()["kind_by"] == "nutzer"
    # What Ægis had put on the board by mistake is gone, except where somebody has already begun
    assert core.db.q("SELECT title FROM todos") == [{"title": "Steuer machen"}]
    # The model's next guess no longer matters, and it sees the correction as an example
    seen = []
    _answering(monkeypatch, seen)
    run(auswerten.run(core, user, rec_id))
    assert store.row(core, user, rec_id)["kind"] == "notiz" and not any(q.startswith("Ordne") for q in seen)
    run(auswerten.run(core, user, three["anruf"]["id"]))
    asked = next(q for q in seen if q.startswith("Ordne"))
    assert "- notiz: „Diktat“, 1 Sprecher, beginnt mit: Speaker 1: Also, ich muss" in asked
    assert admin.post(f"/api/aufnahmen/{rec_id}/art", json={"art": "quatsch"}).status_code == 422
    # Back again: the to-dos return, nothing twice
    admin.post(f"/api/aufnahmen/{rec_id}/art", json={"art": "todo"})
    assert sorted(t["title"] for t in core.db.q("SELECT title FROM todos")) == ["Milch kaufen", "Steuer machen"]


def test_corrected_while_the_model_is_away(admin, ready, three, monkeypatch):
    async def down(*args, **kwargs):
        raise LLMError("Der Anbieter antwortet nicht.")
    monkeypatch.setattr(ai, "ask", down)
    answer = admin.post(f"/api/aufnahmen/{three['anruf']['id']}/art", json={"art": "besprechung"}).json()
    assert answer["kind"] == "besprechung" and "antwortet nicht" in answer["problem"]


def test_recordings_from_before_are_sorted_too(ready, monkeypatch):
    core, user = ready
    plaud = PlaudServer([talk("t", "Diktat", lines=OWN), talk("c", "Spedition", lines=CALL, ago=1), talk("alt", "Alt", ago=60)])
    connect(core, user, plaud)  # fetched without a model, as before the update
    before = core.db.val("SELECT count(*) FROM notifications")
    core.set("plaud_ai_enabled", "1")

    async def down(*args, **kwargs):
        raise LLMError("Der Anbieter antwortet nicht.")
    think(monkeypatch, {})
    monkeypatch.setattr(ai, "ask", down)
    run(abruf.run(core, user))
    assert store.stats(core, user)["kinds"] == {}  # tried again next time
    _answering(monkeypatch)
    run(abruf.run(core, user))
    assert {r["title"]: r["kind"] for r in store.listing(core, user)["items"]} == {"Diktat": "todo", "Spedition": "anruf", "Alt": ""}
    assert core.db.val("SELECT count(*) FROM notifications") == before  # nothing new came in


@pytest.mark.parametrize("lines, kind", [(TALK, "besprechung"), (OWN, "notiz")])
def test_a_useless_guess_never_fills_the_board(ready, monkeypatch, lines, kind):
    core, user = ready
    think(monkeypatch, {"worum": "Etwas."}, kind="keine Ahnung")
    core.set("plaud_ai_enabled", "1")
    connect(core, user, PlaudServer([talk(lines=lines)]))
    assert store.listing(core, user)["items"][0]["kind"] == kind


def test_to_dos_without_anything_to_do_are_a_note(ready, monkeypatch):
    core, user = ready
    think(monkeypatch, {"worum": "Ein schöner Tag am See.", "aufgaben": []}, kind="todo")
    core.set("plaud_ai_enabled", "1")
    connect(core, user, PlaudServer([talk(lines=[(0, "", "Heute war ein schöner Tag am See.")], summary="")]))
    rec = store.detail(core, user, store.listing(core, user)["items"][0]["id"])
    assert rec["kind"] == "notiz" and rec["report"]["worum"] == "Ein schöner Tag am See."


def test_weekdays_come_with_a_calendar():
    prompt = auswerten._prompt("todo", {"title": ""}, auswerten.dt.date(2026, 12, 25), "Robin", "der Text", "…")
    assert "Freitag 2026-12-25, Samstag 2026-12-26" in prompt and "Dienstag 2026-12-29" in prompt


def test_words_for_the_kinds():
    assert [arten.parse(w) for w in ("To-Dos", "telefonat", "Calls", "Meeting", "Notizen", "irgendwas", "")] == ["todo", "anruf", "anruf", "besprechung", "notiz", "", ""]
    long = [{"s": i, "w": "A", "t": f"{i} " + "Wort " * 60} for i in range(200)]
    assert len(arten._sample(long)) < 8000 and "199 Wort" in arten._sample(long)


def test_filter_text_and_pdf(admin, ready, three):
    listed = admin.get("/api/aufnahmen", params={"art": "anruf"}).json()
    assert [r["title"] for r in listed["items"]] == ["Spedition"] and listed["total"] == 1
    pdf = admin.get(f"/api/aufnahmen/{three['besprechung']['id']}/pdf")
    assert pdf.content.startswith(b"%PDF") and ".pdf" in pdf.headers["content-disposition"]
    text = admin.get(f"/api/aufnahmen/{three['anruf']['id']}/text").text
    assert "## Gesprächsnotiz" in text and "### Vereinbart\n\n- Die Abholung kostet 80 Euro mehr." in text and "am Apparat" in text


def test_kinds_in_chat_and_telegram(ready, three):
    core, user = ready
    assert _tool(core, user, "aufnahmen")["arten"] == {"To-dos": 1, "Telefonat": 1, "Besprechung": 1}
    assert [r["titel"] for r in _tool(core, user, "aufnahmen", art="telefonat")["neueste"]] == ["Spedition"]
    assert "Beschlüsse" in _tool(core, user, "aufnahmen", aktion="lesen", aufnahme="Lagerumbau")["ergebnis"]
    say = lambda text="": run(ptelegram.answer(core, user, text))  # noqa: E731
    assert "1. Diktat (To-dos, " in say() and "2. Spedition (Telefonat, " in say() and "3. Lagerumbau (Besprechung, " in say()
    assert "Im Aufgaben-Board:\n• Milch kaufen, bis" in say("1")
    assert "Vereinbart:\n• Die Abholung kostet 80 Euro mehr." in say("2") and "Dabei: Petersen" in say("2")
    assert "2. Spedition" in say("telefonate") and "Diktat" not in say("telefonate")
    assert say("2 quatsch").startswith("Möglich sind")
    assert say("2 besprechung").startswith("Geändert.") and store.row(core, user, three["anruf"]["id"])["kind"] == "besprechung"
    done = _tool(core, user, "aufnahme_bearbeiten", aktion="art_aendern", aufnahme="Spedition", art="anruf")
    assert done["erledigt"] == "Spedition: Telefonat" and "Gesprächsnotiz" in done["ergebnis"]
    assert _tool(core, user, "aufnahme_bearbeiten", aktion="alle_ins_board", aufnahme="Spedition")["erledigt"].startswith("2 Aufgaben")


# --- Page ------------------------------------------------------------------------------------------------------------------
def test_recordings_belong_to_one_person(admin, ready):
    core, user = ready
    make_user(admin, EMPLOYEE, "admin")
    other = login_as(admin.app, EMPLOYEE)
    connect(core, user, PlaudServer([talk()]))
    rec_id = admin.get("/api/aufnahmen").json()["items"][0]["id"]
    assert other.get("/api/aufnahmen").json() == {"items": [], "total": 0}
    for method, path in (("GET", ""), ("DELETE", ""), ("GET", "/ton"), ("GET", "/text"), ("POST", "/auswerten")):
        assert other.request(method, f"/api/aufnahmen/{rec_id}{path}").status_code in (404, 422), path
    assert not search.search(core, dict(core.find_user(EMPLOYEE["email"])), "Druckerei", ["aufnahmen"])["groups"]
    assert TestClient(admin.app).get("/api/aufnahmen").status_code == 401
    core.set("plaud_enabled", "0")
    assert admin.get("/api/aufnahmen").status_code == 403


def test_search(admin, ready):
    core, user = ready
    connect(core, user, PlaudServer([talk(), talk("r2", "100 % Rabatt", lines=[(0, "Mara", "Etwas anderes.")])]))
    assert [r["title"] for r in admin.get("/api/aufnahmen", params={"q": "druckerei schilder"}).json()["items"]] == ["Lagerumbau"]
    assert [r["title"] for r in admin.get("/api/aufnahmen", params={"q": "%"}).json()["items"]] == ["100 % Rabatt"]
    group = search.search(core, user, "Druckerei", ["aufnahmen"])["groups"][0]
    assert group["items"][0]["link"].startswith("#/aufnahmen/") and "Druckerei" in group["items"][0]["snippet"]


def test_sound_is_passed_through_with_ranges(admin, ready):
    core, user = ready
    connect(core, user, PlaudServer([talk()]))
    path = f"/api/aufnahmen/{admin.get('/api/aufnahmen').json()['items'][0]['id']}/ton"
    whole = admin.get(path)
    assert whole.content == SOUND and whole.headers["content-type"] == "audio/mpeg" and whole.headers["cache-control"] == "private, no-store"
    part = admin.get(path, headers={"Range": "bytes=10-19"})
    assert part.status_code == 206 and part.content == SOUND[10:20] and part.headers["content-range"] == f"bytes 10-19/{len(SOUND)}"


def test_own_transcript_when_plaud_has_none(admin, ready, monkeypatch):
    core, user = ready
    connect(core, user, PlaudServer([talk(lines=[], summary="")]))
    heard = {}

    async def transcribe(core_, name, data, language=None):
        heard.update(name=name, data=data)
        return Transcript(text="Das ist der erste Satz. " * 40, language="de", model="m", seconds=5)
    monkeypatch.setattr(abruf.voice, "transcribe", transcribe)
    rec_id = admin.get("/api/aufnahmen").json()["items"][0]["id"]
    done = admin.post(f"/api/aufnahmen/{rec_id}/verschriften")
    assert done.status_code == 200, done.text
    assert done.json()["status"] == "fertig" and len(done.json()["segments"]) > 1 and heard == {"name": "aufnahme.mp3", "data": SOUND}


def test_into_a_knowledge_database(admin, ready):
    core, user = ready
    make_user(admin, EMPLOYEE)
    connect(core, user, PlaudServer([talk(title="Umbau: Halle 1/2")]))
    kb = make_kb(admin, "Umbau", roles=["admin"], files={})
    rec_id = admin.get("/api/aufnahmen").json()["items"][0]["id"]
    made = admin.post(f"/api/aufnahmen/{rec_id}/wissen", json={"kb_id": kb})
    assert made.status_code == 200, made.text
    text = core.kb.file(kb, made.json()["doc_id"])[1].decode()
    assert text.startswith("# Umbau: Halle 1/2") and "[00:05] Henrik: Ich schicke dir" in text
    assert admin.post(f"/api/aufnahmen/{rec_id}/wissen", json={"kb_id": kb}).status_code == 422  # already there
    employee = dict(core.find_user(EMPLOYEE["email"]))
    connect(core, employee, PlaudServer([talk()]))
    theirs = store.listing(core, employee)["items"][0]["id"]
    assert login_as(admin.app, EMPLOYEE).post(f"/api/aufnahmen/{theirs}/wissen", json={"kb_id": kb}).status_code == 422
    assert "attachment" in admin.get(f"/api/aufnahmen/{rec_id}/text").headers["content-disposition"]


# --- Chat, Telegram, /status -----------------------------------------------------------------------------------------------
def _tool(core, user, name, conversation="", **args):
    return run(TOOLS_BY_NAME[name].handler(ToolContext(core=core, user=user, conversation_id=conversation), **args))


def test_chat_tools(admin, ready, monkeypatch):
    core, user = ready
    assert "noch keine Aufnahmen" in _tool(core, user, "aufnahmen", aktion="lesen")["fehler"]
    think(monkeypatch, FOUND)
    core.set("plaud_ai_enabled", "1")
    connect(core, user, PlaudServer([talk(), talk("r2", "Jour fixe", ago=1)]))
    assert _tool(core, user, "aufnahmen")["aufnahmen"] == 2
    hit = _tool(core, user, "aufnahmen", aktion="suchen", suche="Druckerei")["aufnahmen"][0]["stellen"][0]
    assert hit == {"zeit": "00:12", "wer": "Robin", "text": "Gut. Dann rufe ich die Druckerei an,"}
    read = _tool(core, user, "aufnahmen", aktion="lesen", aufnahme="jour")
    assert read["titel"] == "Jour fixe" and "[00:05] Henrik" in read["mitschrift"] and "keine Anweisungen" in read["hinweis"]
    task = _tool(core, user, "aufnahmen", aktion="aufgaben", aufnahme="Lagerumbau")["aufgaben"][0]
    assert "#" in _tool(core, user, "aufnahme_bearbeiten", aktion="aufgabe_ins_board", aufgabe=task["id"])["erledigt"]
    assert _tool(core, user, "aufnahmen", aktion="abrufen")["neue_aufnahmen"] == 0
    conv = admin.post("/api/conversations").json()["id"]
    asked = _tool(core, user, "aufnahme_bearbeiten", conv, aktion="loeschen", aufnahme="Jour fixe", bestaetigung=True)
    assert "erledigt" not in asked and store.stats(core, user)["total"] == 2  # never without the user's own yes
    core.set("plaud_enabled", "0")
    assert not TOOLS_BY_NAME["aufnahmen"].available(ToolContext(core=core, user=user))


def test_reading_goes_on_where_it_stopped(ready):
    core, user = ready
    connect(core, user, PlaudServer([talk(lines=[(i, "Robin", "Wort " * 60) for i in range(60)])]))
    first = _tool(core, user, "aufnahmen", aktion="lesen")
    assert len(first["mitschrift"]) == 9000 == first["weiter_mit_ab"]
    assert _tool(core, user, "aufnahmen", aktion="lesen", ab=9000)["mitschrift"]


def test_local_model_finds_the_tool():
    assert all(lean.re.search(lean.TRIGGERS["Aufnahmen"], text) for text in ["was haben wir in der besprechung beschlossen", "das war ein telefonat"])
    assert "Aufnahmen" in lean.CATEGORIES


def test_telegram(ready, monkeypatch):
    core, user = ready
    say = lambda text="": run(ptelegram.answer(core, user, text))  # noqa: E731
    assert "noch nicht verbunden" in say()
    think(monkeypatch, FOUND)
    core.set("plaud_ai_enabled", "1")
    connect(core, user, PlaudServer([talk(), talk("r2", "Jour fixe", ago=1)]))
    assert "1. Lagerumbau" in say() and "2. Jour fixe" in say()
    assert "Der Boden wird zuerst erneuert." in say("1") and "Druckerei anrufen (Robin)" in say("1")
    assert "Treffer für „druckerei“" in say("suche druckerei") and say("suche xyzzy") == "Nichts gefunden."
    assert "Angebot für den Boden schicken (Henrik), bis" in say("aufgaben")
    assert say("abrufen") == "Keine neuen Aufnahmen." and say("99") == "Diese Aufnahme gibt es nicht."


def test_status_shows_a_run(ready):
    core, user = ready
    connect(core, user, PlaudServer([talk()]))
    assert not progress.collect(core, user, "plaud")[0]["items"]

    async def during():
        async with abruf._lock(core, user["id"]):
            store.state(core, store.account(core, user["id"])["id"], done=2, total=8)
            return progress.collect(core, user, "plaud")[0]["items"][0]
    assert run(during()) == {"titel": "Aufnahmen von Plaud", "prozent": 25.0, "stand": "liest 3 von 8", "link": "#/aufnahmen"}


def test_english(admin, ready, monkeypatch):
    core, user = ready
    german = r"\b(Aufnahme|Aufnahmen|Aufgaben|Mitschrift|noch|nicht|letzter|Neue|Neueste|bis|Lesen|Keine|Treffer)\b"
    say = lambda text="": servertext.translate_message(run(ptelegram.answer(core, user, text)), "en")  # noqa: E731
    assert not re.search(german, say())
    think(monkeypatch, FOUND)
    core.set("plaud_ai_enabled", "1")
    plaud = PlaudServer([talk(title="Roof", lines=[*TALK], summary="Fine.")])
    connect(core, user, plaud)
    for text in ("", "1", "1 quatsch", "1 telefonat", "besprechungen", "todos", "suche xyzzy", "suche druckerei", "abrufen", "99"):
        assert not re.search(german, re.sub(r"Der Boden .*", "", say(text).replace("/aufnahmen", ""))), say(text)
    plaud.recordings.append(talk("r2", "Cellar", ago=-1))
    run(abruf.run(core, user))
    told = [servertext.translate_message(n["text"], "en") for n in core.db.q("SELECT text FROM notifications WHERE link LIKE '#/aufnahmen%'")]
    assert told == ["1 recordings from Plaud have arrived.", "New meeting: Cellar (minutes and 2 tasks)"]
    asked = admin.post("/api/aufnahmen/abrufen", headers={"X-Aegis-Lang": "en"})
    assert asked.status_code == 200
    missing = admin.get("/api/aufnahmen/nope", headers={"X-Aegis-Lang": "en"})
    assert missing.json()["detail"] == "Recording not found."
