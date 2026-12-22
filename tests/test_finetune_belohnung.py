"""Training with rewards (GRPO, roadmap T9): the checks, the template, planning, transfer to the KI-Rechner and the advice."""
import json
import os
import subprocess
from pathlib import Path

import pytest

from aegis.finetune import advice, belohnung, dataset, preset_osint, preset_pruefbar, toolcalls

ROOT = Path(__file__).resolve().parents[1]


def task(question: str, answer: str) -> dict:
    return belohnung.task_of({"messages": [{"role": "user", "content": question}, {"role": "assistant", "content": answer}]})


def points(t: dict, text: str, finished: bool = True) -> float:
    return belohnung.reward(t, text, finished)["points"]


# --- Reading -------------------------------------------------------------------------------------------------------
def test_german_numbers_and_dates():
    text = "1. Erstens 1.234,50 € bis 04.11.2026, 12 % und zwölf Monate, 3.5 und 1.250, siehe [2]"
    assert belohnung.numbers(text) == [1234.5, "2026-11-04", 12.0, 12.0, 3.5, 1250.0]
    assert belohnung.result_of("3 × 4 = 12\nErgebnis: 12,00 €") == 12 and belohnung.result_of("Das sind 12") is None
    assert belohnung.sources("Siehe [1, 3] und Fundstück 5 und 2") == {"1", "2", "3", "5"}


def test_calculator_counts_the_value_not_the_spelling():
    assert toolcalls.same_argument("expression", "1250*1.19", "1.19 * 1250")
    assert not toolcalls.same_argument("expression", "1250*1.19", "1250*1.9")
    assert not toolcalls.same_argument("expression", "1", "__import__('os').system('x')")  # nothing but arithmetic is evaluated
    assert not toolcalls.same_argument("expression", "2", "9**9**9**9")


# --- Rewards -------------------------------------------------------------------------------------------------------
def test_calculation():
    t = task("Was kosten 3 Stühle zu 40 Euro?", "3 × 40 = 120\nErgebnis: 120,00 €")
    assert t["kind"] == "rechnen"
    assert points(t, "Ergebnis: 120 €") == 1 and points(t, "Ergebnis: 130 €") == 0.1
    assert points(t, "Das macht 120 €") == 0.5 and points(t, "Keine Ahnung") == 0 and points(t, "") == 0
    assert points(t, "Ergebnis: 120 €", finished=False) == 0.5


def test_fact_with_source():
    question = "Wer führt die Talblick Bau GmbH?\n\n[1] Register: Talblick Bau GmbH, Geschäftsführung: Mara Grauwig.\n[2] Zeitung: Umbau."
    t = task(question, "Geschäftsführung ist Mara Grauwig [1].")
    assert t["kind"] == "quelle"
    right, no_source, wrong_name = (points(t, x) for x in ("Mara Grauwig [1].", "Mara Grauwig.", "Otto Falsch [1]."))
    assert right > 0.8 and points(t, t["reference"]) == 1 and no_source < 0.5 and wrong_name == 0.5
    assert points(t, "Mara Grauwig [7].") == 0  # an invented source costs everything


def test_limits_and_numbers():
    t = task("Wie hoch ist der Umsatz?", "Das steht nicht in den Quellen.")
    assert t["kind"] == "grenze" and points(t, "Das steht nicht in den Quellen.") == 1 and points(t, "Es sind 5 Millionen.") == 0
    t = task("Wie lange ist die Kündigungsfrist?", "Die Kündigungsfrist beträgt drei Monate zum Quartalsende.")
    assert t["kind"] == "zahlen"
    good, padded = points(t, "Die Kündigungsfrist beträgt 3 Monate zum Quartalsende."), points(t, "1 oder 2 oder 3 oder 4 oder 6 Monate")
    assert good == 1 and padded < 0.3  # listing all numbers does not help


def test_tool_calls():
    flow = next(i for i in preset_pruefbar.build("kompakt") if "\"add_days\": " in json.dumps((i.get("extra") or {}).get("steps") or []))
    t = belohnung.task_of(dataset.to_chat(flow, "System"))
    call = t["expected"][0]
    text = json.dumps(call, ensure_ascii=False)
    assert t["kind"] == "werkzeug" and points(t, f"<tool_call>{text}</tool_call>") == 1
    half = json.dumps({**call, "arguments": {**call["arguments"], "add_days": 999}})
    assert points(t, half) == 0.7 and points(t, json.dumps({"name": "calculate", "arguments": {"expression": "1"}})) == 0.1
    assert points(t, "Am Freitag.") == 0


def test_what_cannot_be_checked_is_left_out():
    assert task("Schreib eine nette Absage.", "Vielen Dank für Ihr Interesse, leider passt es diesmal nicht.") is None
    assert task("Erzähl.", "Es waren 3 Leute. " * 90) is None


@pytest.mark.parametrize("items", [preset_pruefbar.build("gross"), preset_osint.build("kompakt")], ids=["pruefbar", "osint"])
def test_reference_answers_get_full_points(items):
    found = belohnung.tasks([dataset.to_chat(i, "System") for i in items], 10 ** 6)
    assert len(found) > 100
    assert not [t["reference"] for t in found if t["kind"] != "werkzeug" and points(t, t["reference"]) < 0.99]


def test_groups_without_a_difference_teach_nothing():
    assert belohnung.advantages([0.5, 0.5, 0.5]) == [0, 0, 0]
    better = belohnung.advantages([1, 0, 0, 0])
    assert better[0] > 1.5 and abs(sum(better)) < 1e-6 and better[1] < 0


def test_large_sets_keep_all_kinds():
    chats = [dataset.to_chat(i, "") for i in preset_pruefbar.build("gross")]
    few = belohnung.tasks(chats, 60)
    assert len(few) == 60 and set(belohnung.summary(few)) == {"werkzeug", "rechnen", "quelle", "grenze"}


def test_diary_shows_the_largest_difference():
    diary = belohnung.Diary()
    t = task("Was ist 2 + 3?", "Ergebnis: 5")
    for texts in (["Ergebnis: 5", "Ergebnis: 5"], ["Ergebnis: 5", "Ergebnis: 6"]):
        diary.add(t, texts, [belohnung.reward(t, x) for x in texts])
    report = diary.report()
    assert (report["groups"], report["useful"]) == (2, 1) and report["example"]["worst"]["text"] == "Ergebnis: 6"
    assert diary.report() == {"groups": 0, "useful": 0, "example": None}


# --- Template ------------------------------------------------------------------------------------------------------
def test_template_is_varied_and_repeatable():
    items = preset_pruefbar.build("mittel")
    assert len(items) == sum(preset_pruefbar.counts("mittel").values()) and items == preset_pruefbar.build("mittel")
    assert {i["source"] for i in items} == set(preset_pruefbar.PARTS.values())
    known = {i["prompt"] for i in preset_pruefbar.build("gross")}
    assert len(preset_pruefbar.tests()) >= 20 and not known & {i["prompt"] for i in preset_pruefbar.tests()}


# --- Planning ------------------------------------------------------------------------------------------------------
@pytest.fixture()
def tasks_set(admin):
    return admin.post("/api/finetune/presets/pruefbare-aufgaben", json={"name": "Aufgaben", "size": "kompakt"}).json()["id"]


def plan(admin, dataset_id: str, model: str, **more):
    return admin.post("/api/finetune/plan", json={"dataset_id": dataset_id, "base_model": model, "overrides": {"objective": "grpo", **more}})


def test_plan(admin, tasks_set):
    got = plan(admin, tasks_set, "llama3.2-3b").json()
    p = got["params"]
    assert p["tasks"] > 100 and p["samples"] == 6 and p["beta"] == 0.04 and p["batch_size"] == 2 and not p["packing"]
    assert {"rechnen", "quelle", "grenze"} <= set(p["task_kinds"]) and got["notes"][0].startswith("Belohnungstraining (GRPO)")
    plain = admin.post("/api/finetune/plan", json={"dataset_id": tasks_set, "base_model": "llama3.2-3b", "overrides": {"iters": p["iters"]}}).json()
    assert got["est_seconds"] > 3 * plain["est_seconds"]  # the plan does not hide that writing the attempts takes time


def test_plan_refuses_what_makes_no_sense(admin, tasks_set):
    too_big = plan(admin, tasks_set, "qwen3-8b")
    assert too_big.status_code >= 400 and "nur mit kleinen Modellen" in too_big.text
    free = admin.post("/api/finetune/datasets", json={"name": "Stil", "kind": "frei"}).json()["id"]
    admin.post(f"/api/finetune/datasets/{free}/examples", json={"items": [
        {"prompt": f"Schreib etwas Nettes, Fall {'abcdefghijklmnopqrst'[i]}", "response": f"Gern, liebe Grüße {'abcdefghijklmnopqrst'[i]}"} for i in range(20)]})
    refused = plan(admin, free, "llama3.2-3b")
    assert refused.status_code >= 400 and "Prüfbare Aufgaben" in refused.text


# --- Advice --------------------------------------------------------------------------------------------------------
def test_advice_offers_rewards_only_where_they_help():
    job = {"id": "j", "status": "fertig", "params": {"method": "lora", "n_train": 200, "iters": 300}, "dataset_id": "d", "model_name": "m",
           "progress": {"train": [[1, 2.0], [100, 1.0], [300, 0.5]], "val": [[1, 2.0], [100, 1.1], [300, 0.7]], "iters": 300},
           "result": {"tool_eval": {"count": 10, "before": 20, "after": 70, "right_after": 6}, "deployed": True}}

    def tip(checkable: int, after: int = 70):
        job["result"]["tool_eval"]["after"] = after
        return next((t for t in advice.analyze(job, {"checkable": checkable})["tips"] if t["key"] == "belohnung"), None)

    assert tip(80)["action"] == {"kind": "weiter", "overrides": {"objective": "grpo"}}
    assert tip(5) is None and tip(80, after=97) is None


# --- Real MLX ------------------------------------------------------------------------------------------------------
@pytest.mark.skipif(not os.environ.get("AEGIS_TEST_MLX_PYTHON"), reason="AEGIS_TEST_MLX_PYTHON not set (Python with mlx-lm)")
def test_real_mlx_learns_from_rewards(tmp_path):
    out = subprocess.run([os.environ["AEGIS_TEST_MLX_PYTHON"], str(ROOT / "tests" / "mlx_belohnung.py"), str(tmp_path)],
                         capture_output=True, text=True, timeout=600)
    assert out.returncode == 0, out.stdout[-2000:] + out.stderr[-3000:]
