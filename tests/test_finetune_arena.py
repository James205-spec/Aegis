"""Blind A/B arena (roadmap T2): two local models answer the same question without names; picks become an Elo table and
preference pairs."""
from __future__ import annotations

import asyncio
import json
import random

import pytest

from aegis import progress
from aegis.agent.evaluation_tools import model_arena
from aegis.agent.tools import ToolContext
from aegis.finetune import arena as mod
from aegis.finetune import dataset as ds
from aegis.finetune import preference
from tests.conftest import login_as, make_user
from tests.ollama_fake import FakeOllama

MODELS = {"alpha:8b": 5.0, "beta:4b": 2.6, "gamma:1b": 1.0}
OTHER = {"name": "Mia Muster", "email": "mia@nordlicht.example", "password": "Mitarbeiterin-2026!"}


def _fake(core, models=MODELS) -> FakeOllama:
    fake = FakeOllama(dict(models))
    fake.hook = lambda messages, data: f"Antwort von {data['model'].split(':')[0]}: {messages[-1]['content']}"
    core.http_transport = fake.transport()
    return fake


def _round(client, **body) -> dict:
    core = client.app.state.core
    response = client.post("/api/finetune/arena", json={"models": list(MODELS), **body})
    assert response.status_code == 200, response.text
    duel = response.json()
    for _ in range(200):
        duel = client.get(f"/api/finetune/arena/{duel['id']}").json()
        if duel["status"] != "laeuft":
            break
    assert core.db.val("SELECT count(*) FROM ft_duels WHERE id = ?", (duel["id"],)) == 1
    return duel


def _dataset(client, **fields) -> dict:
    data = client.post("/api/finetune/datasets", json={"name": "Richtlinien", "kind": "frei", **fields}).json()
    client.app.state.core.finetune.add_examples(
        client.app.state.core.db.one("SELECT * FROM users LIMIT 1"), data["id"],
        [{"prompt": "Wie viele Urlaubstage?", "response": "30 Tage im Jahr."},
         {"prompt": "Was gilt am Freitag?", "response": "Homeoffice ist frei wählbar.", "split": "test"}])
    return data


# --- Elo and pairing ------------------------------------------------------------------------------------------------
def test_elo_moves_points_from_the_loser_to_the_winner():
    duels = [{"model_a": "x", "model_b": "y", "winner": "a"}, {"model_a": "y", "model_b": "x", "winner": "b"},
             {"model_a": "x", "model_b": "y", "winner": "gleich"},
             {"model_a": "x", "model_b": "y", "winner": "beide_schlecht"}]
    table = mod.elo(duels)
    assert table["x"]["elo"] > mod.START > table["y"]["elo"]
    assert table["x"]["elo"] + table["y"]["elo"] == pytest.approx(2 * mod.START)
    assert {k: table["x"][k] for k in ("games", "wins", "losses", "ties")} == {"games": 3, "wins": 2, "losses": 0,
                                                                               "ties": 1}
    # beating a stronger model earns more than beating an equal one
    assert mod.K * (1 - mod.expected(900, 1100)) > mod.K / 2


def test_the_pairing_that_met_least_often_goes_first_and_sides_are_random():
    rng = random.Random(3)
    history = [{"model_a": "x", "model_b": "y"}, {"model_a": "z", "model_b": "x"}]
    drawn = {mod.draw_pair(["x", "y", "z"], history, rng) for _ in range(40)}
    assert drawn == {("y", "z"), ("z", "y")}


# --- Blind until the pick --------------------------------------------------------------------------------------------
def test_names_and_times_stay_secret_until_the_pick(admin):
    _fake(admin.app.state.core)
    duel = _round(admin, question="Was ist ein Betriebsrat?")
    assert duel["status"] == "offen" and duel["answer_a"].startswith("Antwort von ")
    assert not {"a", "b", "winner", "model_a", "label_a", "seconds_a"} & set(duel)
    overview = admin.get("/api/finetune/arena").json()
    assert overview["current"]["id"] == duel["id"] and overview["history"] == []
    assert "seconds" not in json.dumps(overview["current"])
    done = admin.post(f"/api/finetune/arena/{duel['id']}/pick", json={"pick": "a"}).json()
    assert done["a"]["model"].split(":")[0] in done["answer_a"] and done["a"]["model"] != done["b"]["model"]
    assert done["winner"] == "a" and done["pair"] is True
    again = admin.post(f"/api/finetune/arena/{duel['id']}/pick", json={"pick": "b"})
    assert again.status_code == 422 and "schon entschieden" in again.json()["detail"]


def test_own_question_becomes_a_preference_pair_and_can_be_taken_back(admin):
    core = admin.app.state.core
    _fake(core)
    duel = _round(admin, question="Bis wann muss die Abrechnung rein?")
    admin.post(f"/api/finetune/arena/{duel['id']}/pick", json={"pick": "b"})
    data = core.db.one("SELECT * FROM ft_datasets WHERE name = ?", (mod.DATASET_NAME,))
    assert data["sensitive"] == 1
    row = dict(core.db.one("SELECT * FROM ft_examples WHERE dataset_id = ?", (data["id"],)))
    assert row["origin"] == "arena" and row["response"] == duel["answer_b"]
    assert ds.rejected_answer(row["extra"]) == duel["answer_a"]
    pairs = preference.build_pairs([row], "", limit=3)
    assert pairs[0]["kind"] == "arena" and "aus der Modell-Arena" in preference.describe(preference.summary(pairs))
    assert core.finetune.arena.real_pairs(data["id"]) == 1
    listed = admin.get(f"/api/finetune/datasets/{data['id']}/examples?filter=arena").json()
    assert listed["total"] == 1

    back = admin.post(f"/api/finetune/arena/{duel['id']}/undo").json()
    assert back["status"] == "offen" and "a" not in back
    assert core.db.val("SELECT count(*) FROM ft_examples WHERE dataset_id = ?", (data["id"],)) == 0
    assert admin.get("/api/finetune/arena").json()["ranking"] == []


def test_training_question_keeps_the_model_answer_and_only_adds_the_rejected_one(admin):
    core = admin.app.state.core
    _fake(core)
    data = _dataset(admin, system_prompt="Du bist Ægis der Nordlicht GmbH.")
    duel = _round(admin, dataset_id=data["id"], source="training")
    assert duel["question"] == "Wie viele Urlaubstage?"
    admin.post(f"/api/finetune/arena/{duel['id']}/pick", json={"pick": "a"})
    rows = core.db.q("SELECT * FROM ft_examples WHERE dataset_id = ? AND split = ''", (data["id"],))
    assert len(rows) == 1 and rows[0]["response"] == "30 Tage im Jahr."
    assert ds.rejected_answer(rows[0]["extra"]) == duel["answer_b"]
    # a second round doesn't overwrite the first rejected answer, undo of the first removes only that
    second = _round(admin, dataset_id=data["id"], source="training")
    assert admin.post(f"/api/finetune/arena/{second['id']}/pick", json={"pick": "b"}).json()["pair"] is False
    admin.post(f"/api/finetune/arena/{duel['id']}/undo")
    row = core.db.one("SELECT * FROM ft_examples WHERE id = ?", (rows[0]["id"],))
    assert row["response"] == "30 Tage im Jahr." and row["extra"] == ""


def test_both_models_get_the_system_prompt_of_the_dataset(admin):
    fake = _fake(admin.app.state.core)
    seen = []
    fake.hook = lambda messages, data: seen.append((data["model"], messages[0]["content"])) or "Ja."
    data = _dataset(admin, system_prompt="Du bist Ægis der Nordlicht GmbH.")
    _round(admin, dataset_id=data["id"], source="training")
    assert len({m for m, _ in seen}) == 2 and all(s == "Du bist Ægis der Nordlicht GmbH." for _, s in seen)


def test_test_questions_only_count_for_the_ranking(admin):
    core = admin.app.state.core
    _fake(core)
    data = _dataset(admin)
    duel = _round(admin, dataset_id=data["id"], source="test")
    assert duel["question"] == "Was gilt am Freitag?"
    done = admin.post(f"/api/finetune/arena/{duel['id']}/pick", json={"pick": "a"}).json()
    assert done["pair"] is False
    assert core.db.val("SELECT count(*) FROM ft_examples") == 2
    assert not core.db.one("SELECT 1 FROM ft_examples WHERE extra != ''")
    assert [r["games"] for r in admin.get("/api/finetune/arena").json()["ranking"]] == [1, 1]


def test_both_bad_without_and_with_a_better_answer(admin):
    core = admin.app.state.core
    _fake(core)
    first = _round(admin, question="Frage eins")
    assert admin.post(f"/api/finetune/arena/{first['id']}/pick", json={"pick": "beide_schlecht"}).json()["pair"] is False
    assert core.db.val("SELECT count(*) FROM ft_examples") == 0
    second = _round(admin, question="Frage zwei")
    done = admin.post(f"/api/finetune/arena/{second['id']}/pick", json={"pick": "beide_schlecht", "better": "So ist es."})
    assert done.json()["pair"] is True
    row = core.db.one("SELECT * FROM ft_examples")
    assert row["response"] == "So ist es." and ds.rejected_answer(row["extra"]) in (second["answer_a"], second["answer_b"])
    assert admin.get("/api/finetune/arena").json()["ranking"] == []


# --- Errors, access, housekeeping ------------------------------------------------------------------------------------
def test_needs_two_reachable_models_and_a_question(admin):
    _fake(admin.app.state.core, {"alpha:8b": 5.0, "nomic-embed-text": 0.3})
    assert [m["name"] for m in admin.get("/api/finetune/arena").json()["models"]] == ["alpha:8b"]
    assert "mindestens zwei" in admin.post("/api/finetune/arena", json={"models": ["alpha:8b"], "question": "x"}).json()["detail"]
    missing = admin.post("/api/finetune/arena", json={"models": ["alpha:8b", "weg:1b"], "question": "x"})
    assert missing.status_code == 422 and "keinem erreichbaren Rechner" in missing.json()["detail"]


def test_a_failing_model_ends_the_round_without_naming_it(admin):
    fake = _fake(admin.app.state.core, {"alpha:8b": 5.0, "beta:4b": 2.6})
    fake.hook = lambda messages, data: 500 if data["model"] == "beta:4b" else "Gut."
    response = admin.post("/api/finetune/arena", json={"models": ["alpha:8b", "beta:4b"], "question": "Hallo?"}).json()
    for _ in range(200):
        duel = admin.get(f"/api/finetune/arena/{response['id']}").json()
        if duel["status"] != "laeuft":
            break
    assert duel["status"] == "fehler" and duel["error"] and "beta:4b" not in duel["error"]
    assert admin.delete(f"/api/finetune/arena/{duel['id']}").json() == {"ok": True}
    assert admin.get(f"/api/finetune/arena/{duel['id']}").status_code == 404


def test_a_round_that_was_cut_off_by_a_restart_ends_as_failed(admin):
    core = admin.app.state.core
    _fake(core)
    uid = core.db.val("SELECT id FROM users LIMIT 1")
    core.db.x("INSERT INTO ft_duels(id, user_id, question, model_a, model_b, created_at) VALUES('alt',?,?,?,?,1)",
              (uid, "?", "alpha:8b", "beta:4b"))
    assert admin.get("/api/finetune/arena").json()["current"] is None
    assert admin.get("/api/finetune/arena/alt").json()["status"] == "fehler"


def test_rounds_belong_to_the_user(admin):
    _fake(admin.app.state.core)
    duel = _round(admin, question="Geheim?")
    make_user(admin, OTHER)
    other = login_as(admin.app, OTHER)
    assert other.get(f"/api/finetune/arena/{duel['id']}").status_code in (403, 404)


def test_renaming_a_model_keeps_its_rounds(admin):
    core = admin.app.state.core
    _fake(core)
    duel = _round(admin, question="Wer bist du?")
    done = admin.post(f"/api/finetune/arena/{duel['id']}/pick", json={"pick": "a"}).json()
    core.finetune.arena.rename(done["a"]["model"], "aegis:v1")
    assert admin.get("/api/finetune/arena").json()["ranking"][0]["model"] == "aegis:v1"


# --- Chat tool and progress -------------------------------------------------------------------------------------------
def test_arena_in_the_chat(admin):
    core = admin.app.state.core
    _fake(core)
    user = core.db.one("SELECT * FROM users LIMIT 1")
    ctx = ToolContext(core=core, user=dict(user), kb_ids=[], conversation_id="")

    async def flow():
        started = await model_arena(ctx, "start", ["alpha:8b", "beta:4b"], "Was ist Skonto?")
        waiting = progress.collect(core, dict(user)) if hasattr(progress, "collect") else mod.running(core, dict(user))
        picked = await model_arena(ctx, "entscheiden", wahl="b")
        table = await model_arena(ctx, "rangliste")
        undone = await model_arena(ctx, "zuruecknehmen")
        return started, waiting, picked, table, undone

    started, waiting, picked, table, undone = asyncio.run(flow())
    assert started["runde"] == "bereit" and "Skonto" in started["antwort_a"]
    assert "alpha" not in json.dumps({k: v for k, v in started.items() if not k.startswith("antwort")})
    assert "Arena" in json.dumps(waiting, ensure_ascii=False)
    assert picked["gewaehlt"] == "b" and picked["trainingspaar_gespeichert"] is True
    assert [r["platz"] for r in table["rangliste"]] == [1, 2] and undone["ok"] is True


def test_sensitive_dataset_questions_stay_out_of_the_chat(admin):
    core = admin.app.state.core
    _fake(core)
    data = _dataset(admin, sensitive=True)
    ctx = ToolContext(core=core, user=dict(core.db.one("SELECT * FROM users LIMIT 1")), kb_ids=[], conversation_id="")
    result = asyncio.run(model_arena(ctx, "start", ["alpha:8b", "beta:4b"], datensatz=data["id"], quelle="training"))
    assert result["runde"] == "bereit" and "antwort_a" not in result and "Urlaub" not in json.dumps(result)
