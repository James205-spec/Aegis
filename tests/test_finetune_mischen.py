"""Merging trainings (roadmap T13): the arithmetic, the queue on Mac and KI-Rechner, the questions of all datasets, chat tool."""
import json
import os
import subprocess
from pathlib import Path

import numpy as np
import pytest

from aegis.agent.tools import ToolContext
from aegis.finetune import adapters, mischen
from aegis.localai import models as lmodels
from aegis.progress import _training

from .test_finetune import policy_dataset
from .test_finetune_beenden import _drive_mac, _job, _mac, _pc_job, _status
from .test_rechner_training import (  # noqa: F401 – fixtures
    PI, _finish, drive, fake, fake_tools, local, mac_hw, pc, pc_ollama, status_of, wired_pc)

ROOT = Path(__file__).resolve().parents[1]
Q, UP = "self_attn.q_proj", "mlp.up_proj"


def adapter(folder: Path, parts: dict, rank: int, alpha: float, prefix: str = "base_model.model.model.") -> Path:
    folder.mkdir(parents=True)
    tensors = {}
    for stem, (down, up) in parts.items():
        tensors[f"{prefix}{stem}.lora_A.weight"], tensors[f"{prefix}{stem}.lora_B.weight"] = down, up
    adapters.write_safetensors(folder / "adapter_model.safetensors", tensors)
    (folder / "adapter_config.json").write_text(json.dumps({"r": rank, "lora_alpha": alpha, "base_model_name_or_path": "x/base"}))
    return folder


def random_adapter(folder: Path, seed: int, rank: int = 4, layers: tuple = (0, 1), modules: tuple = (Q, UP), alpha: float = 8.0) -> Path:
    rng = np.random.default_rng(seed)
    size = {Q: (24, 24), UP: (24, 40)}
    return adapter(folder, {f"layers.{n}.{m}": (rng.standard_normal((rank, size[m][0]), dtype=np.float32),
                                                rng.standard_normal((size[m][1], rank), dtype=np.float32))
                            for n in layers for m in modules}, rank, alpha)


def delta(folder: Path, stem: str) -> np.ndarray:
    """The change an adapter makes to one module, as PEFT computes it."""
    cfg = json.loads((folder / "adapter_config.json").read_text())
    weights, _ = adapters.read_safetensors(folder / "adapter_model.safetensors")
    name = next(k for k in weights if f"{stem}.lora_A" in k)
    return cfg["lora_alpha"] / cfg["r"] * weights[name.replace("lora_A", "lora_B")] @ weights[name]


# --- Arithmetic ----------------------------------------------------------------------------------------------------
def test_average_is_exact_with_different_ranks_and_scales(tmp_path):
    a, b = random_adapter(tmp_path / "a", 1, rank=4, alpha=8), random_adapter(tmp_path / "b", 2, rank=6, alpha=3)
    report = mischen.merge([a, b], tmp_path / "m", "linear", [3, 1])
    for stem in ("layers.0." + Q, "layers.1." + UP):
        assert np.allclose(delta(tmp_path / "m", stem), 0.75 * delta(a, stem) + 0.25 * delta(b, stem), atol=1e-4)
    assert report["rank"] == 10 and report["kept"] == 1 and report["weights"] == [0.75, 0.25] and report["modules"] == 4
    cfg = json.loads((tmp_path / "m" / "adapter_config.json").read_text())
    assert cfg["target_modules"] == ["q_proj", "up_proj"] and cfg["layers_to_transform"] == [0, 1] and cfg["base_model_name_or_path"] == "x/base"


def test_strength_scales_the_whole_change(tmp_path):
    a, b = random_adapter(tmp_path / "a", 1), random_adapter(tmp_path / "b", 2)
    mischen.merge([a, b], tmp_path / "one", "linear")
    mischen.merge([a, b], tmp_path / "more", "linear", strength=1.5)
    assert np.allclose(delta(tmp_path / "more", Q), 1.5 * delta(tmp_path / "one", Q), atol=1e-4)


def test_slerp_keeps_the_size(tmp_path):
    a, b = random_adapter(tmp_path / "a", 1), random_adapter(tmp_path / "b", 2)
    mischen.merge([a, b], tmp_path / "arc", "slerp")
    mischen.merge([a, b], tmp_path / "avg", "linear")
    size = {k: np.linalg.norm(delta(tmp_path / k, UP)) for k in ("a", "b", "arc", "avg")}
    assert min(size["a"], size["b"]) * 0.97 < size["arc"] < max(size["a"], size["b"]) * 1.03
    assert size["avg"] < 0.8 * size["arc"]  # the average of two different directions is weaker
    mischen.merge([a, a], tmp_path / "same", "slerp")
    assert np.allclose(delta(tmp_path / "same", Q), delta(a, Q), atol=1e-4)


def ties(deltas: list[np.ndarray], density: float) -> np.ndarray:
    """The recipe from the paper, written down plainly."""
    kept = [np.where(np.abs(d) >= np.quantile(np.abs(d), 1 - density), d, 0) for d in deltas]
    sign = np.sign(sum(kept))
    agree = [(np.sign(d) == sign) & (d != 0) for d in kept]
    return sum(np.where(m, d, 0) for m, d in zip(agree, kept)) / np.maximum(sum(m.astype(float) for m in agree), 1)


def test_ties_matches_the_recipe(tmp_path):
    folders = [random_adapter(tmp_path / str(i), i) for i in range(3)]
    report = mischen.merge(folders, tmp_path / "m", "ties", density=0.4, rank=24)  # full rank: nothing gets lost
    want = ties([delta(f, "layers.0." + Q) for f in folders], 0.4)
    got = delta(tmp_path / "m", "layers.0." + Q)
    assert np.linalg.norm(got - want) < 0.05 * np.linalg.norm(want)  # the limit comes from a sample
    assert report["kept"] > 0.999 and report["density"] == 0.4


def test_ties_keeps_what_only_one_training_knows(tmp_path):
    """Two trainings that change different places: the average halves both, TIES leaves them whole."""
    def one(name: str, place: int) -> Path:
        down, up = np.zeros((2, 24), np.float32), np.zeros((24, 2), np.float32)
        down[0, place], up[place, 0] = 1, 1
        return adapter(tmp_path / name, {"layers.0." + Q: (down, up)}, 2, 2)

    a, b = one("a", 3), one("b", 9)
    mischen.merge([a, b], tmp_path / "ties", "ties")
    mischen.merge([a, b], tmp_path / "avg", "linear")
    whole, half = delta(tmp_path / "ties", Q), delta(tmp_path / "avg", Q)
    assert whole[3, 3] == pytest.approx(1, abs=1e-3) and whole[9, 9] == pytest.approx(1, abs=1e-3) and half[3, 3] == pytest.approx(0.5, abs=1e-3)


def test_dare_is_right_on_average_and_repeatable(tmp_path):
    a, b = random_adapter(tmp_path / "a", 1), random_adapter(tmp_path / "b", 2)
    stem = "layers.0." + UP
    want = (delta(a, stem) + delta(b, stem)) / 2
    runs = []
    for seed in range(40):
        mischen.merge([a, b], tmp_path / "m", "dare", density=0.7, rank=24, seed=seed)
        runs.append(delta(tmp_path / "m", stem))
    assert np.linalg.norm(np.mean(runs, axis=0) - want) < 0.15 * np.linalg.norm(want)
    mischen.merge([a, b], tmp_path / "again", "dare", density=0.7, rank=24, seed=0)
    assert np.allclose(delta(tmp_path / "again", stem), runs[0], atol=1e-4)


def test_shortening_keeps_the_strongest_part(tmp_path):
    rng = np.random.default_rng(0)
    down, up = rng.standard_normal((30, 60), dtype=np.float32), rng.standard_normal((80, 30), dtype=np.float32)
    full = up @ down
    u, s, vt = np.linalg.svd(full, full_matrices=False)
    best = (u[:, :8] * s[:8]) @ vt[:8]
    d1, u1, kept, energy = mischen._shorten(down, up, 8)
    d2, u2, kept2, energy2 = mischen._low_rank(lambda a, b: full[a:b], full.shape, np.linalg.qr(down.T)[0], 8, rng)
    assert np.allclose(u1 @ d1, best, atol=1e-2) and np.allclose(u2 @ d2, best, atol=1e-2)
    assert kept / energy == pytest.approx(float(np.sum(s[:8] ** 2) / np.sum(s ** 2)), abs=1e-4) and kept2 / energy2 == pytest.approx(kept / energy, abs=1e-4)


def test_trainings_of_different_depth(tmp_path):
    a, b = random_adapter(tmp_path / "a", 1, layers=(0, 1, 2)), random_adapter(tmp_path / "b", 2, layers=(1, 2), modules=(Q,))
    mischen.merge([a, b], tmp_path / "m", "ties")
    weights, _ = adapters.read_safetensors(tmp_path / "m" / "adapter_model.safetensors")
    assert len(weights) == 3 * 2 * 2 and len({v.shape[0] for k, v in weights.items() if "lora_A" in k}) == 1
    c = random_adapter(tmp_path / "c", 3, layers=(3,), modules=(Q,))
    mischen.merge([b, c], tmp_path / "n", "linear")  # layer 3 has no counterpart in b
    assert np.allclose(delta(tmp_path / "n", "layers.3." + Q), 0.5 * delta(c, Q), atol=1e-4)
    d = random_adapter(tmp_path / "d", 4, layers=(0,), modules=(UP,))
    mischen.merge([b, d], tmp_path / "o", "linear")
    assert not delta(tmp_path / "o", "layers.0." + Q).any()  # filled up without effect


def test_names_from_mac_and_pc_belong_together(tmp_path):
    a = random_adapter(tmp_path / "a", 1)
    parts, _ = adapters.read_safetensors(a / "adapter_model.safetensors")
    b = tmp_path / "b"
    b.mkdir()
    adapters.write_safetensors(b / "adapter_model.safetensors", {k.replace("model.layers", "model.language_model.layers").replace(".weight", ".default.weight"): v for k, v in parts.items()})
    (b / "adapter_config.json").write_text((a / "adapter_config.json").read_text())
    report = mischen.merge([a, b], tmp_path / "m", "linear")
    assert report["modules"] == 4 and report["alike"] == 1 and np.allclose(delta(tmp_path / "m", Q), delta(a, Q), atol=1e-4)


def test_refuses_what_does_not_fit(tmp_path):
    a, b = random_adapter(tmp_path / "a", 1), random_adapter(tmp_path / "b", 2)
    other = adapter(tmp_path / "c", {"layers.0." + Q: (np.ones((2, 8), np.float32), np.ones((8, 2), np.float32))}, 2, 2)
    for folders, kind, text in (([a, b, a], "slerp", "genau zwei"), ([a], "linear", "2 bis 6"), ([a, other], "linear", "verschiedenen Basismodellen"),
                                ([a, b], "zauber", "gibt es nicht")):
        with pytest.raises(adapters.AdapterError, match=text):
            mischen.merge(folders, tmp_path / "x", kind)
    for weights in ([0, 0], [1], [float("nan"), 1]):
        with pytest.raises(adapters.AdapterError):
            mischen.shares(weights, 2)


def test_half_precision_travels_well(tmp_path):
    from aegis.finetune.zusammenfuehren import Merging

    a = random_adapter(tmp_path / "a", 1)
    small = Merging.travel(a)
    adapters.unpack(small, tmp_path / "b")
    assert np.allclose(delta(tmp_path / "b", Q), delta(a, Q), atol=2e-2)
    assert (tmp_path / "b" / "adapter_model.safetensors").stat().st_size < 0.7 * (a / "adapter_model.safetensors").stat().st_size


# --- On the Mac ----------------------------------------------------------------------------------------------------
def second_dataset(client) -> dict:
    made = client.post("/api/finetune/datasets", json={"name": "Reisen", "kind": "frei", "system_prompt": "Du planst Reisen."}).json()
    items = [{"prompt": f"Welches Hotel in Stadt {i}?", "response": f"In Stadt {i} buchen wir das Hotel Lindenhof {i}."} for i in range(24)]
    client.post(f"/api/finetune/datasets/{made['id']}/examples", json={"items": items})
    return client.get(f"/api/finetune/datasets/{made['id']}").json()


@pytest.fixture()
def two(admin, core, monkeypatch):
    """Two finished trainings on the Mac, about different subjects."""
    _mac(core, monkeypatch, delay="0.001")
    jobs = [_job(admin, policy_dataset(admin), name="Richtlinien"), _job(admin, second_dataset(admin), name="Reisen")]
    _drive_mac(core, lambda: all(_status(core, j["id"]) not in ("wartet", "laeuft") for j in jobs))
    jobs = [admin.get(f"/api/finetune/jobs/{j['id']}").json() for j in jobs]
    assert [j["status"] for j in jobs] == ["fertig", "fertig"], [j["error"] for j in jobs]
    return jobs


def test_merge_on_the_mac(admin, core, two):
    groups = admin.get("/api/finetune/merge").json()["groups"]
    assert len(groups) == 1 and {j["name"] for j in groups[0]["jobs"]} == {"Richtlinien", "Reisen"}
    ids = [j["id"] for j in two]
    assert two[0]["merge_with"] == 1
    plan = admin.post("/api/finetune/merge/plan", json={"trainings": ids}).json()
    assert plan["suggested"] == "ties" and not plan["same_data"]
    made = admin.post("/api/finetune/merge", json={"trainings": ids, "shares": [30, 10], "name": "Büro komplett"}).json()
    job = made["jobs"][0]
    assert made["group_id"] == "" and job["name"] == "Büro komplett" and job["params"]["merge"]["kind"] == "ties"
    phases, texts = set(), []

    def look():
        now = core.finetune.job(job["id"])
        phases.add(now["phase"])
        texts.extend(t["stand"] for t in _training(core, core.db.one("SELECT * FROM users")) if "Büro komplett" in t["titel"])

    _drive_mac(core, lambda: _status(core, job["id"]) not in ("wartet", "laeuft"), during=look)
    done = admin.get(f"/api/finetune/jobs/{job['id']}").json()
    assert done["status"] == "fertig", done["error"]
    r = done["result"]
    assert "training" not in phases and not any("Schritt" in t for t in texts)
    assert r["deployed"] and not r["finished_by_user"] and not r["stopped_early"]
    merged = r["merge"]
    assert [s["weight"] for s in merged["sources"]] == [0.75, 0.25] and merged["rank"] == 32 or merged["rank"] == 64
    assert all(s["score"] is not None and s["merged_score"] is not None for s in merged["sources"])
    asked = {c["dataset"] for c in r["compare"]}
    assert asked == {j["dataset_id"] for j in two}  # questions about both subjects
    assert {t["dataset"] for t in done["trained_with"]} == {j["dataset_name"] for j in two}
    assert set(lmodels._dataset_names(core, [job["id"]])) == {j["dataset_name"] for j in two}
    folder = core.finetune.job_dir(job["id"])
    assert not (folder / "gemischt").exists() and not (folder / "data").exists() and "advice" not in done
    # a merge is a training like any other: continue from it, merge it again
    more = admin.post("/api/finetune/jobs", json={"dataset_id": two[0]["dataset_id"], "base_model": "llama3.2-1b", "preset": "schnell", "parent_id": job["id"]})
    assert more.status_code == 200, more.text


def test_system_prompt_of_each_dataset(admin, core, two):
    job = admin.post("/api/finetune/merge", json={"trainings": [j["id"] for j in two]}).json()["jobs"][0]
    prep = core.finetune._prepare(core.finetune.job(job["id"]))
    systems = {m[0]["content"] for m in prep["messages"] if m[0]["role"] == "system"}
    assert "Du planst Reisen." in systems and len(systems) == 2 and len(prep["chats"]["train"]) == 1


def test_several_recipes_become_a_comparison(admin, core, two):
    ids = [j["id"] for j in two]
    made = admin.post("/api/finetune/merge", json={"trainings": ids, "kinds": ["linear", "slerp", "ties"]}).json()
    assert len(made["jobs"]) == 3
    data = admin.get(f"/api/finetune/compare?group={made['group_id']}").json()
    assert [j["variant"] for j in data["jobs"]] == ["Durchschnitt", "SLERP", "TIES"]


def test_failed_merge_starts_again_as_a_merge(admin, core, two):
    job = admin.post("/api/finetune/merge", json={"trainings": [j["id"] for j in two]}).json()["jobs"][0]
    hidden = core.finetune.job_dir(two[1]["id"]) / "adapters" / "adapters.safetensors"
    keep = hidden.read_bytes()
    hidden.write_bytes(b"kaputt!!!")
    (core.finetune.job_dir(two[1]["id"]) / "portable" / "adapter_model.safetensors").unlink(missing_ok=True)
    _drive_mac(core, lambda: _status(core, job["id"]) not in ("wartet", "laeuft"))
    assert _status(core, job["id"]) == "fehler"
    hidden.write_bytes(keep)
    again = admin.post(f"/api/finetune/jobs/{job['id']}/restart").json()
    assert again["params"]["finish_only"] and not again["params"]["resume"]
    _drive_mac(core, lambda: _status(core, job["id"]) not in ("wartet", "laeuft"))
    assert _status(core, job["id"]) == "fertig"


def test_refusals(admin, core, two):
    ids = [j["id"] for j in two]

    def refused(**body) -> str:
        response = admin.post("/api/finetune/merge", json={"trainings": ids, **body})
        assert response.status_code >= 400
        return response.text

    assert "2 bis 6" in refused(trainings=ids[:1]) and "2 bis 6" in refused(trainings=[ids[0], ids[0]])
    assert "Anteil" in refused(shares=[100, 1]) and "Anteil" in refused(shares=[1])
    core.db.x("UPDATE ft_jobs SET params = ? WHERE id = ?", (json.dumps({**two[1]["params"], "method": "dora"}), ids[1]))
    assert "kein LoRA" in refused()
    core.db.x("UPDATE ft_jobs SET params = ?, base_key = 'qwen3-4b' WHERE id = ?", (json.dumps(two[1]["params"]), ids[1]))
    assert "desselben Basismodells" in refused()
    assert admin.get("/api/finetune/merge").json()["groups"] == []


def test_chat_tool(admin, core, two):
    from aegis.agent.runner import create_conversation

    from .test_control import call, confirmed, say

    user = core.db.one("SELECT * FROM users WHERE role = 'admin'")
    ctx = ToolContext(core=core, user=user, conversation_id=create_conversation(core, user["id"])["id"])
    say(ctx, "Führe meine beiden Trainings zusammen.")
    offer = call(ctx, "finetune_train", action="zusammenfuehren")
    assert {t["name"] for t in offer["moeglich"][0]["trainings"]} == {"Richtlinien", "Reisen"}
    done = confirmed(ctx, "finetune_train", action="zusammenfuehren", trainings=["Richtlinien", "Reisen"], verfahren=["linear", "ties"], anteile=[2, 1])
    assert done["gestartet"] and len(done["trainings"]) == 2 and "/vergleich/" in done["link"]


# --- With the KI-Rechner -------------------------------------------------------------------------------------------
def test_merge_on_the_pc(wired_pc, core, pc, monkeypatch):  # noqa: F811
    monkeypatch.setenv("AEGIS_FAKE_CUDA_DELAY", "0.001")
    core.finetune.hardware_override = PI
    dataset = policy_dataset(wired_pc)
    jobs = [_pc_job(wired_pc, dataset, name=n, overrides={"seed": s}) for n, s in (("Lauf A", 1), ("Lauf B", 2))]
    for job in jobs:
        _finish(core, job["id"])
    made = wired_pc.post("/api/finetune/merge", json={"trainings": [j["id"] for j in jobs]}).json()["jobs"][0]
    assert made["params"]["merge"]["kind"] == "slerp" and made["params"]["target"] == core.finetune.job(jobs[0]["id"])["device"]
    _finish(core, made["id"])
    done = wired_pc.get(f"/api/finetune/jobs/{made['id']}").json()
    assert done["status"] == "fertig", done["error"]
    folder = pc.rechner.training.job_dir(made["id"])
    cfg = json.loads((folder / "adapter" / "adapter_config.json").read_text())
    assert cfg["aegis_merged"] == "slerp" and cfg["r"] == done["result"]["merge"]["rank"] and not (folder / "data").exists()
    assert done["result"]["deployed"] and done["result"]["merge"]["alike"] == 1 and not done["result"]["finished_by_user"]
    assert "adapter_files" not in json.dumps(pc.rechner.training.jobs[made["id"]]["spec"])
    # an older KI-Rechner says so instead of training something else
    monkeypatch.setattr(core.finetune, "_remote_cache", None)
    real = pc.rechner.training.summary
    monkeypatch.setattr(pc.rechner.training, "summary", lambda *a, **k: {k2: v for k2, v in real(*a, **k).items() if k2 != "merges"})
    second = wired_pc.post("/api/finetune/merge", json={"trainings": [j["id"] for j in jobs], "name": "Alt"}).json()["jobs"][0]
    drive(core, lambda: status_of(core, second["id"])["status"] not in ("wartet", "laeuft"))
    old = core.finetune.job(second["id"])
    assert old["status"] == "fehler" and "ältere Fassung" in old["error"]


# --- Real models ---------------------------------------------------------------------------------------------------
@pytest.mark.skipif(not os.environ.get("AEGIS_TEST_TORCH_PYTHON"), reason="AEGIS_TEST_TORCH_PYTHON not set (Python with PyTorch and PEFT)")
def test_real_merge_knows_both_subjects(tmp_path):
    out = subprocess.run([os.environ["AEGIS_TEST_TORCH_PYTHON"], str(ROOT / "tests" / "torch_mischen.py"), str(tmp_path)],
                         capture_output=True, text=True, timeout=600)
    assert out.returncode == 0, out.stdout[-2000:] + out.stderr[-3000:]
