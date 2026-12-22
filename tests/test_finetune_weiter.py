"""Roadmap T5: a training continues exactly after a crash, a reboot or a power cut.

That the numbers are really the same as without the interruption is checked with real libraries: ``torch_weiter.py``
(``AEGIS_TEST_TORCH_PYTHON``) and ``mlx_weiter.py`` (``AEGIS_TEST_MLX_PYTHON``). Everything around it – what Ægis asks for,
what it shows, when it continues by itself – runs here with the simulated workers."""
from __future__ import annotations

import json
import os
import subprocess
import time
from pathlib import Path

import pytest

from aegis.rechner import wache

from .test_finetune import policy_dataset
from .test_finetune_beenden import _drive_mac, _job, _mac, _pc_job, _status
from .test_rechner_training import (  # noqa: F401 – fixtures
    PI, drive, fake, fake_tools, local, mac_hw, pc, pc_ollama, status_of, wired_pc)

ROOT = Path(__file__).resolve().parents[1]


@pytest.mark.parametrize("script, variable", [("torch_weiter.py", "AEGIS_TEST_TORCH_PYTHON"),
                                              ("mlx_weiter.py", "AEGIS_TEST_MLX_PYTHON")])
def test_same_weights_as_without_the_interruption(tmp_path, script, variable):
    python = os.environ.get(variable)
    if not python:
        pytest.skip(f"{variable} is not set")
    out = subprocess.run([python, str(ROOT / "tests" / script), str(tmp_path / "w")], capture_output=True, text=True,
                         timeout=900)
    assert out.returncode == 0, out.stdout[-3000:] + out.stderr[-3000:]


def test_checkpoint_helpers(tmp_path):
    assert not wache.can_resume(str(tmp_path))
    folder = tmp_path / wache.STATE_FOLDER
    folder.mkdir()
    (folder / "stand.pt").write_bytes(b"x")
    assert wache.has_state(str(tmp_path)) and wache.can_resume(str(tmp_path)) and not wache.has_checkpoint(str(tmp_path))
    (tmp_path / "adapter_model.safetensors").write_bytes(b"x")
    wache.use_best(str(tmp_path))  # the training is over
    assert not wache.has_state(str(tmp_path)) and wache.has_checkpoint(str(tmp_path))


def test_folder_name_is_the_same_everywhere():
    for name in ("cuda_weiter.py", "mlx_worker.py"):
        text = (ROOT / "aegis" / "finetune" / name).read_text(encoding="utf-8")
        assert f'FOLDER = "{wache.STATE_FOLDER}"' in text


@pytest.mark.parametrize("code, final, text, goes_on", [
    (-9, {}, "", True), (3221226505, {}, "Loading weights", True),                      # killed, Windows crash
    (1, {"event": "error"}, "RuntimeError: CUDA error: device lost", True),
    (1, {"event": "error"}, "[METAL] Command buffer execution failed: Caused GPU Hang Error", True),
    (1, {"event": "error"}, "CUDA error: out of memory", False), (1, {"event": "error"}, "ValueError: shapes", False),
    (1, {}, "ModuleNotFoundError: No module named 'torch'", False), (0, {"event": "done"}, "", False)])
def test_what_counts_as_a_crash(code, final, text, goes_on):
    assert bool(wache.crashed(code, final, text)) is goes_on


def test_mac_training_continues_exactly_after_ægis_was_closed(admin, core, monkeypatch):
    ft = _mac(core, monkeypatch, delay="0.01")
    job = _job(admin, policy_dataset(admin))
    folder = ft.job_dir(job["id"])
    (folder / "adapters" / "weiter").mkdir(parents=True)
    (folder / "adapters" / "weiter" / "stand.safetensors").write_text(json.dumps({"iteration": 100, "iters": 150}))
    (folder / "data").mkdir()
    (folder / "data" / "train.jsonl").write_text("{}")
    # The last progress Ægis had written is older than the checkpoint on the disk
    progress = {"iteration": 77, "iters": 150, "checkpoint": 75, "train": [[70, 1.2], [76, 1.1]], "val": [[50, 1.4]]}
    core.db.x("UPDATE ft_jobs SET status = 'laeuft', device = ?, progress = ? WHERE id = ?",
              (ft.node(), json.dumps(progress), job["id"]))
    ft.recover()
    assert not (folder / "data").exists()  # examples don't stay on the disk in clear text
    prep = ft._prepare(ft.job(job["id"]))
    assert prep["extra"]["weiter"]["resume"] is True and prep["extra"]["weiter"]["offset"] == 75
    assert prep["extra"]["weiter"]["iters"] == 150 and prep["args"]["iters"] == 75  # the latter for older workers
    _drive_mac(core, lambda: _status(core, job["id"]) == "fertig")
    done = ft.job(job["id"])
    assert done["progress"]["resumed"]["iteration"] == 100 and done["progress"]["resumed"]["exact"] is True
    steps = [pt[0] for pt in done["progress"]["train"]]
    assert steps == sorted(steps) and steps[-1] == 150 and 70 in steps
    assert 100 < done["result"]["best_iteration"] <= 150
    assert not (folder / "adapters" / "weiter").exists()


def test_killed_worker_on_the_pc_goes_on_by_itself(wired_pc, core, pc, monkeypatch):
    client = wired_pc
    monkeypatch.setenv("AEGIS_FAKE_CUDA_DELAY", "0.02")
    core.finetune.hardware_override = PI
    job = _pc_job(client, policy_dataset(client))
    training = pc.rechner.training
    killed = []

    def until():
        state = training.jobs.get(job["id"]) or {}
        if not killed and int((state.get("progress") or {}).get("checkpoint") or 0) >= 50:
            for proc in list(training._procs.values()):
                killed.append(proc.pid)
                proc.kill()
        return status_of(core, job["id"])["status"] not in ("wartet", "laeuft")

    drive(core, until)
    done = core.finetune.job(job["id"])
    assert killed and done["status"] == "fertig", done["error"]
    assert done["progress"]["resumed"]["exact"] and done["progress"]["resumed"]["iteration"] >= 50
    assert "abgestürzt" in done["progress"]["restarts"][0]["reason"]


def test_progress_resets_the_limit_for_automatic_restarts(admin, core, monkeypatch):
    ft = _mac(core, monkeypatch)
    job = _job(admin, policy_dataset(admin))
    folder = ft.job_dir(job["id"]) / "adapters"
    folder.mkdir(parents=True)
    (folder / "adapters.safetensors").write_bytes(b"x" * 64)
    for step in range(10, 70, 10):  # six power cuts, each time a bit further: never gives up
        core.db.x("UPDATE ft_jobs SET status = 'laeuft', progress = ? WHERE id = ?",
                  (json.dumps({"checkpoint": step, "iters": 150}), job["id"]))
        assert ft._auto_resume(job["id"], "Stromausfall")
    for expected in (True, True, False):  # always at the same step: that is a real problem
        core.db.x("UPDATE ft_jobs SET status = 'laeuft' WHERE id = ?", (job["id"],))
        assert ft._auto_resume(job["id"], "hing") is expected


def test_pc_away_for_a_long_time_is_picked_up_again(wired_pc, core, pc, monkeypatch):
    """Power cut at the PC over night: more than 30 minutes without an answer, then it is back."""
    client = wired_pc
    monkeypatch.setenv("AEGIS_FAKE_CUDA_DELAY", "0.02")
    ft = core.finetune
    ft.hardware_override = PI
    job = _pc_job(client, policy_dataset(client))
    training = pc.rechner.training
    drive(core, lambda: int(((training.jobs.get(job["id"]) or {}).get("progress") or {}).get("checkpoint") or 0) >= 50)
    for proc in list(training._procs.values()):
        proc.kill()
    deadline = time.time() + 10
    while training.current and time.time() < deadline:
        time.sleep(0.05)
    assert training.jobs[job["id"]]["status"] == "unterbrochen"
    row = ft.job(job["id"])
    core.db.x("UPDATE ft_jobs SET status = 'unterbrochen', device = ?, params = ?, progress = ? WHERE id = ?",
              (row["device"], json.dumps({**row["params"], "driver": ft.node()}),
               json.dumps({**row["progress"], "offline": 1.0}), job["id"]))
    ft._remote.clear()
    drive(core, lambda: status_of(core, job["id"])["status"] == "fertig")
    done = ft.job(job["id"])
    assert done["progress"]["resumed"]["iteration"] >= 50 and "offline" not in done["progress"]
