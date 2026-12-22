"""Hyper-parameter search of the autopilot (roadmap T18): the model behind it, budget, stopping early, taking over the winner."""
import math
import random
import time

from aegis.finetune import suche

from .test_finetune_autopilot import _big_dataset, _drive, _setup

RANKS = [8, 16, 32, 64]


def landscape(seed: int):
    """A made-up training: best learning rate, rank and length are different every time."""
    rng = random.Random(seed)
    best, width, rank, length = rng.uniform(-1.6, 1.6), rng.uniform(0.6, 1.2), rng.choice(RANKS), rng.choice([0.3, 1.0])

    def score(x: dict) -> float:
        return 85 - 11 * min(4, ((math.log(x["factor"]) - best) / width) ** 2) - 2 * abs(math.log2(x["rank"] / rank)) \
            - 6 * abs(math.log(x["length"] / length))
    return score, rng


def search(score, rng, count=8, noise=2.0):
    trials = []
    for _ in range(count):
        x, _ = suche.Search(RANKS, 16, 1.0, trials, 8).suggest()
        trials.append({"x": x, "y": score(x) + rng.gauss(0, noise)})
    return suche.Search(RANKS, 16, 1.0, trials, 8), trials


def test_search_beats_three_fixed_learning_rates():
    new, old = 0.0, 0.0
    for seed in range(16):
        score, rng = landscape(seed)
        engine, trials = search(score, rng)
        assert all(1 / 8 <= t["x"]["factor"] <= 8 and t["x"]["rank"] in RANKS and suche.SHORTEST <= t["x"]["length"] <= 1 for t in trials)
        new += score(engine.winner()["x"])
        fixed = [{"factor": f, "rank": 16, "length": 0.25} for f in (1.0, 0.5, 2.0)]
        old += score({**max(fixed, key=lambda x: score(x) + rng.gauss(0, 2.0)), "length": 1.0})
    assert new / 16 > old / 16 + 2


def test_influence_names_the_setting_that_matters():
    score, rng = landscape(3)
    engine, _ = search(score, rng)
    worth = engine.influence(engine.winner()["x"])
    assert worth["factor"] > worth["rank"] and worth["factor"] > 8


def test_running_trials_are_not_suggested_twice():
    trials = [{"x": suche.Search(RANKS, 16, 1.0, []).first(n), "y": 60.0 + n} for n in range(3)]
    seen = []
    for _ in range(3):  # three computers at once
        engine = suche.Search(RANKS, 16, 1.0, trials, 8)
        x, gain = engine.suggest()
        assert gain > 0 and not any(engine.close(x, t["x"]) for t in trials)
        trials.append({"x": x, "y": None})
        seen.append(x)
    assert len({(round(x["factor"], 3), x["rank"], round(x["length"], 3)) for x in seen}) == 3


def test_equal_scores_keep_the_planned_settings():
    trials = [{"x": {"factor": f, "rank": 16, "length": 1.0}, "y": 80.0} for f in (0.3, 1.0, 3.0, 6.0)]
    assert suche.Search(RANKS, 16, 1.0, trials, 8).winner()["x"]["factor"] == 1.0


def test_points_and_validation_loss():
    assert suche.value(70, 1.0, 1.0) == 70 and suche.value(70, 0.8, 1.0) == 72 and suche.value(70, 9.0, 1.0) == 65
    assert suche.value(None, 0.8, 1.0) == 20 or math.isclose(suche.value(None, 0.8, 1.0), 20)
    assert suche.value(None, None, 1.0) is None


def test_hopeless_trials_end_early():
    good = [([[0, 3.0], [50, 1.5], [100, 1.0]], 100)] * 3
    assert suche.hopeless([[0, 3.0], [25, 2.9], [50, 2.6]], 100, good)
    assert not suche.hopeless([[0, 3.0], [25, 2.9]], 100, good)       # too early to say
    assert not suche.hopeless([[0, 3.0], [50, 1.6]], 100, good)       # nearly as good
    assert not suche.hopeless([[0, 3.0], [50, 2.9]], 100, good[:2])   # nothing to compare with
    assert not suche.hopeless([], 100, good)


# --- In the autopilot --------------------------------------------------------------------------------------------------
def start(admin, core, monkeypatch, **more):
    ft = _setup(core, monkeypatch)
    dataset = _big_dataset(admin, core)
    body = {"dataset_id": dataset["id"], "base_model": "llama3.2-1b", "preference": False, **more}
    return ft, admin.post("/api/finetune/autopilot", json=body).json()["id"]


def test_winner_of_full_length_is_the_main_training(admin, core, monkeypatch):
    ft, run_id = start(admin, core, monkeypatch)
    space = ft.autopilot._search_space

    def small(row, state):  # a small dataset: the budget allows trials as long as the main training
        return {**space(row, state), "est": 30.0, "longest": 1.0, "budget": 36000, "max": 4}
    monkeypatch.setattr(ft.autopilot, "_search_space", small)
    monkeypatch.setattr(suche.Search, "winner", lambda self: self.trials[0])
    out = _drive(ft, run_id)
    assert out["status"] == "fertig", out["error"]
    assert not [j for j in out["jobs"] if j["stage"] == "haupt"] and out["search"]["trials"][0]["won"]
    note = next(t["note"] for t in out["timeline"] if t["key"] == "haupt")
    assert "wird übernommen" in note and out["search"]["over"] in ("genug", "kaum")


def test_time_limit_ends_the_search(admin, core, monkeypatch):
    ft, run_id = start(admin, core, monkeypatch, minutes=60)
    monkeypatch.setattr(ft.autopilot, "_spent", lambda search: 400.0 * len(search["trials"]))
    out = _drive(ft, run_id)
    assert out["status"] == "fertig", out["error"]
    assert out["search"]["over"] == "zeit" and len(out["search"]["trials"]) == suche.FIRST
    assert out["search"]["budget"] == round(60 * 60 * 0.28)
    assert any("Zeit für die Suche ist aufgebraucht" in e["text"] for e in out["log"])


def test_a_trial_far_behind_is_stopped(admin, core, monkeypatch):
    ft, run_id = start(admin, core, monkeypatch)
    calls = []

    def judge(curve, iters, others):  # the second trial is hopeless as soon as it runs
        calls.append(len(others))
        return len(ft.autopilot.get(run_id)["search"]["trials"]) == 2
    monkeypatch.setattr(suche, "hopeless", judge)
    out = _drive(ft, run_id)
    assert out["status"] == "fertig", out["error"]
    second = out["search"]["trials"][1]
    assert calls and second["cut"] and second["status"] == "abgebrochen" and not second["won"]
    assert any("vorzeitig beendet" in e["text"] for e in out["log"])


def test_suggesting_is_quick():
    score, rng = landscape(1)
    began = time.time()
    search(score, rng, 16)
    assert time.time() - began < 8
