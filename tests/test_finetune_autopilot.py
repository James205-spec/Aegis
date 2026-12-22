"""Feintuning 0.55: Präferenztraining (DPO) mit selbst gebauten Paaren und der Autopilot von den Daten bis zum besten
Modell. Gerechnet wird mit dem nachgestellten Worker (e2e/fake_mlx.py) – dass der echte Worker DPO rechnet, prüfen
``tests/torch_smoke.py`` (PyTorch) und der MLX-Lauf in ``test_real_mlx_dpo`` (wenn ``AEGIS_TEST_MLX_PYTHON`` gesetzt ist)."""
from __future__ import annotations

import asyncio
import json
import random
import subprocess
import time
from pathlib import Path

import pytest

from aegis import progress as progress_mod
from aegis.agent.tools import TOOLS_BY_NAME
from aegis.db import now
from aegis.finetune import advice, autopilot, cuda_worker, mlx_worker, preference, vorzug
from aegis.finetune.service import technik_short

from .test_finetune import MAC_36, _ctx, _say, policy_dataset, run
from .test_finetune_beratung import ProbeOllama

ROOT = Path(__file__).resolve().parents[1]
FAKE_MLX = str(ROOT / "e2e" / "fake_mlx.py")


def _setup(core, monkeypatch, fake=None):
    ft = core.finetune
    base_env = ft._env
    monkeypatch.setattr(ft, "_env", lambda: {**base_env(), "AEGIS_FAKE_MLX_DELAY": "0", "AEGIS_FAKE_ADAPTER_BYTES": "2048",
                                             "AEGIS_FAKE_MLX_QUALITY": "lernrate"})
    ft.hardware_override = MAC_36
    ft.python_override = FAKE_MLX
    ft.ollama_override = fake or ProbeOllama()
    return ft


def _big_dataset(admin, core, n=60):
    """Richtlinien-Datensatz mit genug Beispielen für Suche und Testfragen (Zahlen und Fristen darin)."""
    dataset = policy_dataset(admin)
    topics = ["Passwörter", "VPN", "Besucher", "USB-Sticks", "Laptops", "Phishing", "Drucker", "Backups"]
    items = [{"prompt": f"Was gilt bei {topics[i % 8]} für Team {i}?",
              "response": f"Für Team {i} gilt bei {topics[i % 8]}: spätestens nach {i % 5 + 2} Tagen melden. "
                          f"Zuständig ist die IT-Hotline unter Durchwahl {1000 + i}."} for i in range(n)]
    core.finetune.add_examples(dict(core.db.one("SELECT * FROM users WHERE role = 'admin'")), dataset["id"], items)
    return core.finetune.dataset(dataset["id"])


def _drive(ft, run_id, timeout=120):
    """Den Takt des Feintunings laufen lassen, bis der Autopilot fertig ist (Trainings rechnen im Hintergrund)."""
    async def go():
        deadline = time.time() + timeout
        while time.time() < deadline:
            await ft.tick()
            state = ft.autopilot.get(run_id)
            if state["status"] != "laeuft":
                break
            await asyncio.sleep(0.05)
        while ft._running:  # noqa: SLF001
            await asyncio.sleep(0.05)
        for task in list(ft.autopilot._tasks.values()):  # noqa: SLF001
            if not task.done():
                await task
    run(go())
    return ft.autopilot.get(run_id)


# --- Paare ohne KI ------------------------------------------------------------------------------------------------
def test_rejected_answers_change_numbers_invent_and_dodge():
    rng = random.Random(1)
    assert preference.wrong_numbers("Mindestens zwölf Zeichen, alle 90 Tage, seit 2024.", rng) not in (
        None, "Mindestens zwölf Zeichen, alle 90 Tage, seit 2024.")
    assert preference.wrong_numbers("Ohne Zahlen.", rng) is None
    kinds = dict(preference.rejected_for("Wie lang?", "Passwörter brauchen 12 Zeichen. Der Manager ist Pflicht.", 7))
    assert "falsche_zahl" in kinds and "12" not in kinds["falsche_zahl"] and len(kinds) == 2
    refusal = preference.rejected_for("Wie hoch ist mein Gehalt?", "Das weiß ich nicht – bitte wenden Sie sich an HR.", 7)
    assert refusal[0][0] == "erfunden"  # Abgrenzung: Erfinden ist der Fehler


def test_build_pairs_skips_flows_and_never_returns_the_answer_itself():
    rows = [{"prompt": f"Frage {i}?", "response": f"Antwort mit {i + 3} Tagen. Zweiter Satz."} for i in range(12)]
    rows.append({"prompt": "Rechne", "response": "x", "extra": json.dumps({"tools": [{"type": "function"}], "steps": []})})
    pairs = preference.build_pairs(rows, "System", limit=100)
    assert pairs and all(p["chosen"] != p["rejected"] for p in pairs)
    assert all(p["messages"][0]["role"] == "system" and p["messages"][-1]["role"] == "user" for p in pairs)
    assert not any(p["messages"][-1]["content"] == "Rechne" for p in pairs)
    assert preference.describe(preference.summary(pairs))


def test_quick_score_is_the_same_on_mac_and_pc():
    ref = "Passwörter müssen mindestens zwölf Zeichen haben und alle 90 Tage wechseln."
    for answer in ("Mindestens 12 Zeichen, Wechsel alle 90 Tage.", "Acht Zeichen reichen.", ""):
        assert cuda_worker.quick_score(answer, ref) == pytest.approx(mlx_worker.quick_score(answer, ref))
    assert cuda_worker.quick_score("Mindestens 12 Zeichen, alle 90 Tage.", ref) > 0.5 > \
        cuda_worker.quick_score("Acht Zeichen reichen.", ref)


def test_dpo_terms_prefer_the_chosen_answer():
    torch = pytest.importorskip("torch")
    pc, pr = torch.tensor([-1.0, -3.0]), torch.tensor([-3.0, -1.0])
    zero = torch.zeros(2)
    cfg = {**vorzug.settings({"objective": "dpo", "beta": 0.5}), "sft_weight": 0.0}
    loss, right, margin = vorzug.pair_terms(cfg, vorzug.torch_ops(), pc, pr, zero + 1, zero + 1, zero, zero)
    assert right.tolist() == [1.0, 0.0] and margin.tolist() == pytest.approx([2.0, -2.0])


# --- DPO im Plan und im Ablauf --------------------------------------------------------------------------------------
def test_dpo_needs_a_finished_parent_and_plans_gently(admin, core, monkeypatch):
    ft = _setup(core, monkeypatch)
    dataset = policy_dataset(admin)
    response = admin.post("/api/finetune/plan", json={"dataset_id": dataset["id"], "base_model": "llama3.2-3b",
                                                      "overrides": {"objective": "dpo"}})
    assert response.status_code == 422 and "fertigen Training" in response.json()["detail"]
    parent = admin.post("/api/finetune/jobs", json={"dataset_id": dataset["id"], "base_model": "llama3.2-3b",
                                                    "overrides": {"iters": 60}}).json()
    core.db.x("UPDATE ft_jobs SET status = 'laeuft', device = ?, started_at = ? WHERE id = ?", (ft.node(), now(), parent["id"]))
    run(ft._run(parent["id"]))  # noqa: SLF001
    plan = admin.post("/api/finetune/plan", json={"dataset_id": dataset["id"], "base_model": "llama3.2-3b",
                                                  "parent_id": parent["id"], "overrides": {"objective": "dpo"}}).json()
    p = plan["params"]
    assert p["objective"] == "dpo" and p["pairs"] > 0 and p["packing"] is False
    assert p["learning_rate"] == pytest.approx(parent["params"]["learning_rate"] * 0.5)
    assert p["rank"] == parent["params"]["rank"] and p["beta"] == 0.1
    assert plan["notes"][0].startswith("Präferenztraining (DPO)") and "Testfrage" in plan["notes"][0]


def test_dpo_job_runs_reports_selfplay_and_preference(admin, core, monkeypatch):
    ft = _setup(core, monkeypatch)
    dataset = policy_dataset(admin)
    parent = admin.post("/api/finetune/jobs", json={"dataset_id": dataset["id"], "base_model": "llama3.2-3b",
                                                    "overrides": {"iters": 60}}).json()
    core.db.x("UPDATE ft_jobs SET status = 'laeuft', device = ?, started_at = ? WHERE id = ?", (ft.node(), now(), parent["id"]))
    run(ft._run(parent["id"]))  # noqa: SLF001
    done = admin.get(f"/api/finetune/jobs/{parent['id']}").json()
    tip = next(t for t in done["advice"]["tips"] if t["key"] == "praeferenz")
    created = admin.post(f"/api/finetune/jobs/{parent['id']}/advice", json={"key": "praeferenz"}).json()["job"]
    assert created["params"]["objective"] == "dpo" and created["params"]["parent_id"] == parent["id"]
    assert tip["action"]["overrides"] == {"objective": "dpo"}
    prep = ft._prepare(ft.job(created["id"]))  # noqa: SLF001
    assert prep["extra"]["objective"] == "dpo" and prep["extra"]["self_play"] is True
    assert prep["pairs"]["pairs_train"] and prep["pairs"]["pairs_valid"]
    tests = {r["prompt"] for r in core.db.q("SELECT prompt FROM ft_examples WHERE split = 'test'")}
    assert not tests & {p["messages"][-1]["content"] for p in prep["pairs"]["pairs_train"]}  # nie Testfragen
    core.db.x("UPDATE ft_jobs SET status = 'laeuft', device = ?, started_at = ? WHERE id = ?", (ft.node(), now(), created["id"]))
    run(ft._run(created["id"]))  # noqa: SLF001
    job = admin.get(f"/api/finetune/jobs/{created['id']}").json()
    assert job["status"] == "fertig", job["error"]
    tech = job["result"]["technik"]
    assert tech["objective"] == "dpo" and tech["self_play_wrong"] > 0 and tech["accuracy"] > 0.8
    assert tech["pair_kinds"]["eigener_fehler"] == tech["self_play_wrong"]
    assert job["progress"]["selfplay"]["asked"] == job["progress"]["selfplay"]["total"]
    assert job["progress"]["val_accuracy"] > 0.8 and job["progress"]["acc"]
    assert technik_short(tech).startswith("Präferenztraining (DPO) mit") and "richtig vorgezogen" in technik_short(tech)
    assert "praeferenz" not in {t["key"] for t in job["advice"]["tips"]}  # kein zweites Mal vorschlagen


def test_rechner_writes_pair_files():
    from aegis.rechner import training as rtraining

    assert '"pairs_train", "pairs_valid"' in Path(rtraining.__file__).read_text(encoding="utf-8")


# --- Autopilot -----------------------------------------------------------------------------------------------------
def test_similar_examples_finds_training_topics_not_tests():
    rows = [{"id": 1, "prompt": "Wie melde ich Phishing?", "response": "Phishing-Mails an die IT-Hotline weiterleiten."},
            {"id": 2, "prompt": "Wie lang muss ein Passwort sein?", "response": "Mindestens zwölf Zeichen."},
            {"id": 3, "prompt": "Wer reinigt die Küche?", "response": "Das Reinigungsteam am Freitag."}]
    weak = [{"prompt": "Was tun bei einer Phishing-Mail?", "expected": "An die IT-Hotline weiterleiten."}]
    similar_ids = autopilot.similar_examples(weak, rows)
    assert similar_ids[0] == 1 and 3 not in similar_ids


def test_better_prefers_score_then_loss():
    a = {"result": {"eval": {"count": 6, "after": 70}}}
    b = {"result": {"eval": {"count": 6, "after": 64}}}
    assert autopilot.better(a, b) and not autopilot.better(b, a) and autopilot.better(a, None)
    c, d = {"result": {"best_loss": 0.8}}, {"result": {"best_loss": 1.1}}
    assert autopilot.better(c, d) and not autopilot.better(d, c)
    mixed = {"result": {"eval": {"count": 4, "after": 50}, "tool_eval": {"count": 2, "after": 100}}}
    assert autopilot.score_of(mixed) == 65.0


def test_autopilot_runs_from_data_to_best_model(admin, core, monkeypatch):
    fake = ProbeOllama()
    ft = _setup(core, monkeypatch, fake)
    dataset = _big_dataset(admin, core)
    core.db.x("UPDATE ft_examples SET split = '' WHERE dataset_id = ?", (dataset["id"],))  # Testfragen legt er selbst an
    started = admin.post("/api/finetune/autopilot", json={"dataset_id": dataset["id"], "base_model": "llama3.2-3b"})
    assert started.status_code == 200, started.text
    run_id = started.json()["id"]
    again = admin.post("/api/finetune/autopilot", json={"dataset_id": dataset["id"]}).json()
    assert again["id"] == run_id  # derselbe Datensatz: kein zweiter Lauf
    out = _drive(ft, run_id)
    assert out["status"] == "fertig", (out["error"], out["log"][-3:])
    stages = [j["stage"] for j in out["jobs"]]
    assert 3 <= stages.count("suche") <= 8 and "praeferenz" in stages
    texts = " ".join(e["text"] for e in out["log"])
    assert "als Testfragen beiseitegelegt" in texts and "Gewinner: Lernrate" in texts
    assert 1.2e-5 <= out["lr"] <= 3.4e-5  # the simulated model learns best at 2e-5
    tests = core.db.val("SELECT count(*) FROM ft_examples WHERE dataset_id = ? AND split = 'test'", (dataset["id"],))
    assert 3 <= tests <= 12
    # Präferenztraining hat die Testfragen verbessert (der nachgestellte Worker antwortet danach ohne Aussetzer)
    best = core.finetune.job(out["best"]["job_id"])
    assert best["params"]["stage"] == "praeferenz" and best["params"]["objective"] == "dpo"
    assert all(t["state"] == "fertig" for t in out["timeline"]) and out["percent"] == 100
    # Nur der Gewinner kommt in Ollama – Probeläufe nicht
    created = [c["name"] for c in fake.created]
    assert created == [best["model_name"]], created
    for job in out["jobs"]:
        if job["id"] != best["id"]:
            assert core.finetune.job(job["id"])["result"].get("deploy_skipped")
    assert out["log"][-1]["kind"] == "fertig" and best["model_name"] in out["log"][-1]["text"]
    note = core.db.one("SELECT text, link FROM notifications ORDER BY id DESC LIMIT 1")
    assert note["text"].startswith("Autopilot") and note["link"].endswith(run_id)
    # einzelne Trainings des Autopiloten melden sich nicht selbst
    assert core.db.val("SELECT count(*) FROM notifications WHERE text LIKE 'Feintuning „%'") == 0


def test_autopilot_weak_spots_and_skips(admin, core, monkeypatch):
    ft = _setup(core, monkeypatch)
    dataset = _big_dataset(admin, core)
    run_id = admin.post("/api/finetune/autopilot", json={"dataset_id": dataset["id"], "base_model": "llama3.2-3b",
                                                          "search": False, "preference": False}).json()["id"]
    out = _drive(ft, run_id)
    assert out["status"] == "fertig", (out["error"], out["log"][-3:])
    skipped = {t["key"]: t["note"] for t in out["timeline"] if t["skipped"]}
    assert skipped["suche"] == "abgeschaltet" and skipped["praeferenz"] == "abgeschaltet"
    weak = [j for j in out["jobs"] if j["stage"] == "schwach"]
    if weak:  # Testfragen, die noch danebengingen: verstärkt nachtrainiert, Trainingsbeispiele dreifach
        job = core.finetune.job(weak[0]["id"])
        assert job["params"]["focus_ids"] and job["params"]["parent_id"]
        tests = {r["id"] for r in core.db.q("SELECT id FROM ft_examples WHERE split = 'test'")}
        assert not tests & set(job["params"]["focus_ids"])
    else:
        assert "schwach" in skipped


def test_autopilot_stop_cancels_its_trainings(admin, core, monkeypatch):
    ft = _setup(core, monkeypatch)
    dataset = _big_dataset(admin, core)
    run_id = admin.post("/api/finetune/autopilot", json={"dataset_id": dataset["id"], "base_model": "llama3.2-3b"}).json()["id"]

    async def until_search():
        for _ in range(40):
            await ft.autopilot.tick()
            if ft.autopilot.get(run_id)["stage"] == "suche" and ft.autopilot.get(run_id)["jobs"]:
                return
            await asyncio.sleep(0.02)
    run(until_search())
    out = admin.post(f"/api/finetune/autopilot/{run_id}/stop").json()
    assert out["status"] == "abgebrochen" and out["log"][-1]["kind"] == "stopp"
    assert {core.finetune.job(j["id"])["status"] for j in out["jobs"]} == {"abgebrochen"}
    assert admin.delete(f"/api/finetune/autopilot/{run_id}").json() == {"ok": True}
    assert admin.get(f"/api/finetune/autopilot/{run_id}").status_code == 404


def test_autopilot_other_device_takes_over_after_silence(admin, core, monkeypatch):
    ft = _setup(core, monkeypatch)
    dataset = _big_dataset(admin, core)
    run_id = admin.post("/api/finetune/autopilot", json={"dataset_id": dataset["id"], "base_model": "llama3.2-3b"}).json()["id"]
    core.db.x("UPDATE ft_autopilot SET driver = 'mac-anders', beat = ? WHERE id = ?", (now(), run_id))
    run(ft.autopilot.tick())
    assert len(ft.autopilot.get(run_id)["log"]) == 1  # das andere Gerät treibt ihn: hier passiert nichts
    core.db.x("UPDATE ft_autopilot SET beat = ? WHERE id = ?", (now() - autopilot.TAKEOVER - 5, run_id))
    run(ft.autopilot.tick())
    row = core.db.one("SELECT driver FROM ft_autopilot WHERE id = ?", (run_id,))
    assert row["driver"] == ft.node() and len(ft.autopilot.get(run_id)["log"]) > 1


def test_autopilot_chat_tool_and_telegram(admin, core, monkeypatch):
    ft = _setup(core, monkeypatch)
    dataset = _big_dataset(admin, core)
    tool = TOOLS_BY_NAME["finetune_autopilot"]
    ctx = _ctx(core)
    asked = run(tool.handler(ctx, action="start", dataset=dataset["name"], model="llama3.2-3b"))
    assert "Autopilot für" in json.dumps(asked, ensure_ascii=False) and not ft.autopilot.runs()
    _say(ctx, "ja, mach")
    started = run(tool.handler(ctx, action="start", dataset=dataset["name"], model="llama3.2-3b", bestaetigung=True))
    assert "Autopilot gestartet" in started["text"] and started["id"]
    status = run(tool.handler(ctx, action="status"))
    assert status["laeufe"][0]["id"] == started["id"] and status["laeufe"][0]["stufe"] == "Daten prüfen"
    items = progress_mod._training(core, {"id": ctx.user["id"], "role": "admin"})  # noqa: SLF001
    assert any(i.get("art") == "autopilot" for i in items)
    run(tool.handler(ctx, action="stop", id=started["id"]))
    _say(ctx, "ja")
    stopped = run(tool.handler(ctx, action="stop", id=started["id"], bestaetigung=True))
    assert stopped["status"] == "abgebrochen"


# --- Echtes MLX ----------------------------------------------------------------------------------------------------
@pytest.mark.skipif(not __import__("os").environ.get("AEGIS_TEST_MLX_PYTHON"),
                    reason="AEGIS_TEST_MLX_PYTHON nicht gesetzt (Python mit mlx-lm)")
def test_real_mlx_dpo(tmp_path):
    import os

    python = os.environ["AEGIS_TEST_MLX_PYTHON"]
    model = tmp_path / "mini"
    subprocess.run([python, "-I", str(ROOT / "tests" / "finetune_tiny_model.py"), str(model)], check=True,
                   capture_output=True)
    data = tmp_path / "data"
    data.mkdir()
    rows = [{"prompt": f"Wie lang muss Passwort {i} sein?", "response": f"Passwörter müssen mindestens {12 + i} Zeichen "
             "haben."} for i in range(10)]

    def chat(r):
        return {"messages": [{"role": "user", "content": r["prompt"]}, {"role": "assistant", "content": r["response"]}]}

    (data / "train.jsonl").write_text("\n".join(json.dumps(chat(r)) for r in rows[:8]))
    (data / "valid.jsonl").write_text("\n".join(json.dumps(chat(r)) for r in rows[8:]))
    pairs = preference.build_pairs(rows, "")
    (data / "pairs_train.jsonl").write_text("\n".join(json.dumps(p) for p in pairs[:12]))
    (data / "pairs_valid.jsonl").write_text("\n".join(json.dumps(p) for p in pairs[12:16]))
    base = {"model": str(model), "data": str(data), "fine_tune_type": "lora", "num_layers": -1, "batch_size": 2,
            "iters": 30, "learning_rate": 5e-3, "steps_per_report": 5, "steps_per_eval": 10, "max_seq_length": 128,
            "lora_parameters": {"rank": 8, "scale": 20.0, "dropout": 0.0}, "seed": 1}
    worker = str(ROOT / "aegis" / "finetune" / "mlx_worker.py")

    def go(name, args, extra):
        (tmp_path / f"{name}.json").write_text(json.dumps({"args": args, "extra": extra}))
        out = subprocess.run([python, "-I", worker, "train", str(tmp_path / f"{name}.json")], capture_output=True,
                             text=True, timeout=600)
        assert out.returncode == 0, out.stdout[-2000:] + out.stderr[-2000:]
        return [json.loads(line[len("@@AEGIS "):]) for line in out.stdout.splitlines() if line.startswith("@@AEGIS ")]

    go("sft", {**base, "adapter_path": str(tmp_path / "sft")}, {"targets": "alle"})
    events = go("dpo", {**base, "adapter_path": str(tmp_path / "dpo"), "iters": 20, "learning_rate": 2e-3,
                        "resume_adapter_file": str(tmp_path / "sft" / "adapters.safetensors")},
                {"targets": "alle", "objective": "dpo", "beta": 0.5, "self_play_max": 4})
    phases = [e["phase"] for e in events if e["event"] == "phase"]
    assert phases[:4] == ["laden", "daten", "selbstpruefung", "referenz"]
    vals = [e for e in events if e["event"] == "val"]
    assert vals[-1]["loss"] < vals[0]["loss"] and "accuracy" in vals[-1]
    done = events[-1]
    assert done["event"] == "done" and done["technik"]["objective"] == "dpo"
    assert (tmp_path / "dpo" / "adapters.safetensors").exists() and (tmp_path / "dpo" / "adapter_config.json").exists()

    # ORPO, SimPO, KTO (roadmap T8): no reference pass for the first two; ORPO starts from the plain base model
    for objective, beta in (("orpo", 0.5), ("simpo", 2.0), ("kto", 1.0)):
        if objective == "kto":
            thumbs = preference.build_thumbs(rows, "")
            (data / "pairs_train.jsonl").write_text("\n".join(json.dumps(p) for p in thumbs[:14]))
            (data / "pairs_valid.jsonl").write_text("\n".join(json.dumps(p) for p in thumbs[14:]))
        parent = {} if objective == "orpo" else {"resume_adapter_file": str(tmp_path / "sft" / "adapters.safetensors")}
        events = go(objective, {**base, **parent, "adapter_path": str(tmp_path / objective), "iters": 20, "learning_rate": 2e-3},
                    {"targets": "alle", "objective": objective, "beta": beta, "self_play_max": 2})
        assert ("referenz" in [e.get("phase") for e in events]) == (objective == "kto")
        vals = [e for e in events if e["event"] == "val"]
        assert min(v["loss"] for v in vals[1:]) < vals[0]["loss"], (objective, vals)
        assert events[-1]["technik"]["objective"] == objective and events[-1]["technik"]["accuracy"] is not None
