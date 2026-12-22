"""ORPO, SimPO and KTO next to DPO (roadmap T8): formulas, data from thumbs, plan and job."""
from __future__ import annotations

import json
import math

import pytest

from aegis import feedback
from aegis.db import now
from aegis.finetune import preference, vorzug
from tests.test_feedback import _chat, _me
from tests.test_finetune_autopilot import _setup, policy_dataset, run


class Plain:
    """The formulas with plain numbers – the same text the workers use, without a framework."""

    logsigmoid = staticmethod(lambda x: -math.log1p(math.exp(-x)))
    sigmoid = staticmethod(lambda x: 1 / (1 + math.exp(-x)))
    log, expm1 = staticmethod(math.log), staticmethod(math.expm1)
    atmost, atleast = staticmethod(min), staticmethod(max)
    where = staticmethod(lambda c, a, b: a if c else b)
    number = staticmethod(float)


def terms(objective, pc, pr, nc=10, nr=10, rc=0.0, rr=0.0, **extra):
    return vorzug.pair_terms(vorzug.settings({"objective": objective, **extra}), Plain, pc, pr, nc, nr, rc, rr)


def test_formulas_by_hand():
    loss, right, margin = terms("dpo", -10, -20, rc=-12, rr=-19)
    assert loss == pytest.approx(math.log1p(math.exp(-0.3)) + 0.2 * 1.0) and right == 1 and margin == 3
    odds = lambda a: a - math.log(1 - math.exp(a))  # noqa: E731
    assert terms("orpo", -10, -20)[0] == pytest.approx(1.0 + 0.1 * math.log1p(math.exp(-(odds(-1.0) - odds(-2.0)))))
    assert terms("simpo", -10, -20)[0] == pytest.approx(math.log1p(math.exp(-2.0 * (1.0 - 0.5))) + 0.2 * 1.0)


@pytest.mark.parametrize("objective", ["dpo", "orpo", "simpo"])
def test_a_better_preference_costs_less(objective):
    assert terms(objective, -5, -40)[0] < terms(objective, -5, -10)[0]
    assert terms(objective, -40, -5)[1] == 0


def test_simpo_ignores_the_length():
    """Twice as many tokens with the same average: no difference for SimPO, one for DPO."""
    assert terms("simpo", -10, -20)[0] == pytest.approx(terms("simpo", -10, -40, nr=20)[0])
    assert terms("dpo", -10, -20)[0] != pytest.approx(terms("dpo", -10, -40, nr=20)[0])


def test_orpo_survives_a_certain_answer():
    assert math.isfinite(terms("orpo", 0.0, -20)[0]) and math.isfinite(terms("orpo", -1e-9, -1e-9)[0])


def test_kto_moves_single_answers():
    cfg = vorzug.settings({"objective": "kto", "beta": 1.0})
    up = vorzug.thumb_terms(cfg, Plain, -10, -12, 1, 0.5)
    down = vorzug.thumb_terms(cfg, Plain, -10, -12, 0, 0.5)
    assert up[1] == 1 and down[1] == 0 and up[0] < 0.5 < down[0] and up[0] + down[0] == pytest.approx(1)
    assert vorzug.thumb_weights(10, 5) == (1.0, 2.0) and vorzug.thumb_weights(1, 100) == (4.0, 1.0)
    assert vorzug.thumb_weights(0, 5) == (1.0, 1.0)


def test_single_answers_from_examples_and_thumbs():
    rows = [{"prompt": f"Frage {i}?", "response": f"Die Frist beträgt {i + 10} Tage."} for i in range(6)]
    rows[0]["extra"] = json.dumps({"abgelehnt": "Die Frist beträgt 99 Jahre."})
    thumbs = preference.build_thumbs(rows, "Du bist Ægis.", [{"prompt": "Und jetzt?", "response": "Keine Ahnung, egal."}])
    good, bad = [t for t in thumbs if t["up"]], [t for t in thumbs if not t["up"]]
    assert {t["chosen"] for t in good} == {r["response"] for r in rows}
    assert {"feedback", "daumen_runter"} <= {t["kind"] for t in bad}
    assert all(t["rejected"] != t["chosen"] and t["messages"][-1]["role"] == "user" for t in thumbs)
    assert len(bad) <= len(good)


def test_thumbs_down_without_an_answer_reach_the_training(admin, core, monkeypatch):
    ft = _setup(core, monkeypatch)
    me = _me(admin)["id"]
    for i in range(12):
        msg = _chat(core, me, f"Wie lang ist Frist {i}?", f"Die Frist {i} beträgt {i + 3} Tage.")
        did = admin.post(f"/api/messages/{msg}/feedback", json={"rating": "gut"}).json()["dataset_id"]
    for i in range(4):
        msg = _chat(core, me, f"Wer ist zuständig für Fall {i}?", f"Das weiß niemand so genau {i}.")
        assert admin.post(f"/api/messages/{msg}/feedback", json={"rating": "schlecht"}).json()["example"] is False
    other = _chat(core, me, "Anderes Modell?", "Falsche Antwort.", model="anderes-modell")
    admin.post(f"/api/messages/{other}/feedback", json={"rating": "schlecht"})
    downs = feedback.thumbs_down(core, did)
    assert len(downs) == 4 and downs[0]["prompt"].startswith("Wer ist zuständig")
    assert core.db.val("SELECT count(*) FROM ft_examples WHERE dataset_id = ?", (did,)) == 12  # not stored as examples

    parent = admin.post("/api/finetune/jobs", json={"dataset_id": did, "base_model": "llama3.2-3b", "overrides": {"iters": 40}}).json()
    core.db.x("UPDATE ft_jobs SET status = 'laeuft', device = ?, started_at = ? WHERE id = ?", (ft.node(), now(), parent["id"]))
    run(ft._run(parent["id"]))  # noqa: SLF001
    done = admin.get(f"/api/finetune/jobs/{parent['id']}").json()
    tip = next(t for t in done["advice"]["tips"] if t["key"] == "praeferenz")
    assert tip["action"]["overrides"] == {"objective": "kto"} and "4 Daumen runter" in tip["title"]
    job = admin.post(f"/api/finetune/jobs/{parent['id']}/advice", json={"key": "praeferenz"}).json()["job"]
    prep = ft._prepare(ft.job(job["id"]))  # noqa: SLF001
    assert prep["extra"]["objective"] == "kto" and prep["extra"]["pair_kinds"]["daumen_runter"] == 4
    core.db.x("UPDATE ft_jobs SET status = 'laeuft', device = ?, started_at = ? WHERE id = ?", (ft.node(), now(), job["id"]))
    run(ft._run(job["id"]))  # noqa: SLF001
    job = admin.get(f"/api/finetune/jobs/{job['id']}").json()
    assert job["status"] == "fertig", job["error"]
    assert job["result"]["technik"]["objective"] == "kto" and job["result"]["technik"]["thumbs_up"] > 0
    assert not {t["key"] for t in job["advice"]["tips"]} & {"praeferenz"}


def test_plans_for_orpo_and_simpo(admin, core, monkeypatch):
    ft = _setup(core, monkeypatch)
    did = policy_dataset(admin)["id"]

    def plan(**body):
        return admin.post("/api/finetune/plan", json={"dataset_id": did, "base_model": "llama3.2-3b", **body})

    fresh = plan(overrides={"objective": "orpo"}).json()  # works from the base model, with the usual learning rate
    usual = plan().json()["params"]
    assert fresh["params"]["learning_rate"] == usual["learning_rate"] and fresh["params"]["pairs"] > 0
    assert "ORPO" in fresh["notes"][0]
    refused = plan(overrides={"objective": "simpo"})
    assert refused.status_code == 422 and "ORPO" in refused.json()["detail"]
    parent = admin.post("/api/finetune/jobs", json={"dataset_id": did, "base_model": "llama3.2-3b", "overrides": {"iters": 40}}).json()
    core.db.x("UPDATE ft_jobs SET status = 'fertig' WHERE id = ?", (parent["id"],))
    after = plan(parent_id=parent["id"], overrides={"objective": "simpo"}).json()
    assert after["params"]["beta"] == 2.0 and after["params"]["gamma"] == 0.5 and "SimPO" in after["notes"][0]
    assert ft.job(parent["id"])["status"] == "fertig"
    assert plan(overrides={"objective": "ppo"}).status_code == 422
