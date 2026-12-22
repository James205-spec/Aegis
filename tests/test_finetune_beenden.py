"""Trainings vorzeitig beenden, Hänger überstehen, Ablage zeigen (0.64.0).

Trainings lassen sich vorzeitig beenden und trotzdem verschmelzen, überstehen Hänger und zeigen, wo das Modell liegt. Und: OSINT-Datensätze sollen bei den
Trainingsdaten eines Modells zu sehen sein.

Gerechnet wird mit den nachgestellten Workern (e2e/fake_mlx.py, e2e/fake_cuda.py); ``AEGIS_FAKE_MLX_HANG`` lässt sie
bei einem Schritt hängen, ``AEGIS_FT_WATCH_SCALE`` verkürzt die Wartezeiten der Wache."""
from __future__ import annotations

import asyncio
import json
import os
import shutil
import time
from pathlib import Path

import pytest

from aegis.agent.tools import ToolContext
from aegis.localai import models as lmodels
from aegis.rechner import wache

from .test_finetune import MAC_36, FakeOllama, policy_dataset, run
from .test_rechner_training import (  # noqa: F401 – Fixtures
    PI, drive, fake, fake_tools, local, mac_hw, pc, pc_ollama, status_of, wired_pc)

ROOT = Path(__file__).resolve().parents[1]
FAKE_MLX = str(ROOT / "e2e" / "fake_mlx.py")


@pytest.fixture
def fast_watch(monkeypatch):
    monkeypatch.setenv("AEGIS_FT_WATCH_SCALE", "0.002")  # Hänger nach ~2 s, Beenden-Frist ~0,5 s


def _mac(core, monkeypatch, delay="0.02", hang=""):
    ft = core.finetune
    base_env = ft._env
    extra = {"AEGIS_FAKE_MLX_DELAY": delay, **({"AEGIS_FAKE_MLX_HANG": hang} if hang else {})}
    monkeypatch.setattr(ft, "_env", lambda: {**base_env(), **extra})
    ft.hardware_override = MAC_36
    ft.python_override = FAKE_MLX
    ft.ollama_override = FakeOllama()
    return ft


def _job(admin, dataset, **extra):
    body = {"dataset_id": dataset["id"], "base_model": "llama3.2-1b", "preset": "schnell", "name": "Richtlinien",
            **extra}
    response = admin.post("/api/finetune/jobs", json=body)
    assert response.status_code == 200, response.text
    return response.json()


def _drive_mac(core, until, timeout=40.0, during=None):
    """Feintuning-Takt auf dem Mac laufen lassen, bis ``until()`` wahr ist; ``during()`` wird zwischendurch gerufen."""
    async def go():
        deadline = time.time() + timeout
        while time.time() < deadline:
            if not core.finetune._running:
                await core.finetune.tick()
            if during:
                during()
            if until():
                return
            await asyncio.sleep(0.03)
        raise AssertionError("Zeit abgelaufen")
    run(go())


def _status(core, job_id):
    return core.db.one("SELECT status FROM ft_jobs WHERE id = ?", (job_id,))["status"]


# --- Wache ---------------------------------------------------------------------------------------------------------
def test_watch_is_generous_before_training_and_adapts_afterwards(monkeypatch):
    monkeypatch.delenv("AEGIS_FT_WATCH_SCALE", raising=False)
    w = wache.Watch(now=0)
    assert w.limit() == wache.START_LIMIT and not w.stalled(now=40 * 60)  # Modell laden darf dauern
    assert w.stalled(now=46 * 60)
    w.step(now=100)
    w.step(now=400)  # fünf Minuten zwischen zwei Meldungen (großes Modell, lange Beispiele)
    assert w.limit() == 6 * 300  # nie strenger als das Sechsfache des längsten Abstands
    assert not w.stalled(now=400 + 25 * 60) and w.stalled(now=400 + 31 * 60)
    w.phase = "download"  # der Download wacht selbst
    assert not w.stalled(now=10 ** 9)


def test_best_checkpoint_becomes_the_result(tmp_path):
    mlx = tmp_path / "mlx"
    mlx.mkdir()
    assert not wache.has_checkpoint(str(mlx))
    (mlx / "best_adapters.safetensors").write_bytes(b"best")
    (mlx / "adapters.safetensors").write_bytes(b"last")
    assert wache.has_checkpoint(str(mlx)) and wache.use_best(str(mlx))
    assert (mlx / "adapters.safetensors").read_bytes() == b"best" and not (mlx / "best_adapters.safetensors").exists()
    pt = tmp_path / "peft"
    (pt / "best").mkdir(parents=True)
    (pt / "best" / "adapter_model.safetensors").write_bytes(b"best")
    (pt / "best" / "adapter_config.json").write_text("{}")
    assert wache.has_checkpoint(str(pt)) and wache.use_best(str(pt))
    assert (pt / "adapter_model.safetensors").read_bytes() == b"best" and not (pt / "best").exists()


def test_workers_know_the_finish_file():
    for name in ("mlx_worker.py", "cuda_worker.py"):
        source = (ROOT / "aegis" / "finetune" / name).read_text(encoding="utf-8")
        assert f'FINISH_FILE = "{wache.FINISH_FILE}"' in source and "raise Finished()" in source
        assert 'emit("checkpoint"' in source and "finished_by_user=by_user" in source


# --- Mac: vorzeitig beenden ----------------------------------------------------------------------------------------
def test_finish_early_on_the_mac_still_merges_and_deploys(admin, core, monkeypatch):
    ft = _mac(core, monkeypatch, delay="0.06")
    dataset = policy_dataset(admin)
    job = _job(admin, dataset)
    asked = {}

    def finish_soon():
        if not asked and ft._last_iteration.get(job["id"], 0) >= 40:
            asked["r"] = admin.post(f"/api/finetune/jobs/{job['id']}/beenden").json()

    _drive_mac(core, lambda: _status(core, job["id"]) not in ("wartet", "laeuft"), during=finish_soon)
    assert asked["r"]["finish_mode"] == "beenden" and not asked["r"]["can_finish"]
    done = admin.get(f"/api/finetune/jobs/{job['id']}").json()
    assert done["status"] == "fertig", done["error"]
    r = done["result"]
    assert r["finished_by_user"] and not r["forced"] and r["stopped_early"]
    assert 40 <= r["finished_at_iteration"] < r["iters"] and done["progress"]["iteration"] < r["iters"]
    assert r["deployed"] and r["eval"]["count"] > 0  # verglichen und bereitgestellt wie bei einem normalen Ende
    assert not (ft.job_dir(job["id"]) / wache.FINISH_FILE).exists()
    again = admin.post(f"/api/finetune/jobs/{job['id']}/beenden")
    assert again.status_code == 422 and "schon fertig" in again.json()["detail"]
    texts = [r["text"] for r in core.db.q("SELECT text FROM notifications")]
    assert any("vorzeitig beendet bei Schritt" in t and "verschmolzen" in t for t in texts), texts


def test_a_hanging_training_resumes_from_its_checkpoint_by_itself(admin, core, monkeypatch, fast_watch):
    ft = _mac(core, monkeypatch, hang="60")  # bleibt beim ersten Lauf bei Schritt 60 stehen (Zwischenstand bei 50)
    dataset = policy_dataset(admin)
    job = _job(admin, dataset)
    _drive_mac(core, lambda: _status(core, job["id"]) not in ("wartet", "laeuft"), timeout=60)
    done = admin.get(f"/api/finetune/jobs/{job['id']}").json()
    assert done["status"] == "fertig", done["error"]
    restarts = done["progress"]["restarts"]
    assert len(restarts) == 1 and restarts[0]["from"] == 50 and "hing" in restarts[0]["reason"]
    assert done["params"]["auto_resumes"] == 1 and done["params"]["resume_from"] == 50
    assert done["progress"]["iteration"] == done["progress"]["iters"]
    xs = [pt[0] for pt in done["progress"]["train"]]
    assert xs == sorted(xs)  # die Kurve läuft nach dem Neuansetzen ohne Sprung zurück weiter
    assert done["result"]["deployed"]
    assert done["progress"]["resumed"]["iteration"] == 50 and done["progress"]["resumed"]["exact"]  # nicht von vorn
    texts = [r["text"] for r in core.db.q("SELECT text FROM notifications")]  # Glocke + Telegram wissen Bescheid
    assert any("hing bei Schritt" in t and "ab Schritt 50 fort" in t for t in texts), texts


def test_finish_while_hanging_takes_the_last_checkpoint(admin, core, monkeypatch, fast_watch):
    ft = _mac(core, monkeypatch, hang="60,stur")  # hängt und reagiert auch auf „Beenden“ nicht
    dataset = policy_dataset(admin)
    job = _job(admin, dataset)
    asked = {}

    def finish_when_stuck():
        if not asked and ft._last_iteration.get(job["id"], 0) >= 58:
            time.sleep(0.15)
            asked["r"] = admin.post(f"/api/finetune/jobs/{job['id']}/beenden").json()

    _drive_mac(core, lambda: _status(core, job["id"]) not in ("wartet", "laeuft"), during=finish_when_stuck)
    done = admin.get(f"/api/finetune/jobs/{job['id']}").json()
    assert done["status"] == "fertig", done["error"]
    r = done["result"]
    assert r["finished_by_user"] and r["forced"] and r["finished_at_iteration"] == 50
    assert "übersprungen" in r["compare_error"] and r["deployed"]
    assert not done["progress"].get("restarts")  # beendet, nicht neu angesetzt


def test_stopped_training_can_be_finished_from_its_checkpoint(admin, core, monkeypatch):
    ft = _mac(core, monkeypatch, delay="0.05")
    dataset = policy_dataset(admin)
    job = _job(admin, dataset)
    cancelled = {}

    def cancel_after_checkpoint():
        if not cancelled and (ft.job_dir(job["id"]) / "adapters" / "adapters.safetensors").exists() and \
                ft._last_iteration.get(job["id"], 0) >= 56:
            cancelled["r"] = admin.post(f"/api/finetune/jobs/{job['id']}/cancel").json()

    _drive_mac(core, lambda: bool(cancelled) and not ft._running, during=cancel_after_checkpoint)
    stopped = admin.get(f"/api/finetune/jobs/{job['id']}").json()
    assert stopped["status"] == "abgebrochen" and stopped["has_checkpoint"] and stopped["can_finish"]
    assert stopped["checkpoint"] == 50
    queued = admin.post(f"/api/finetune/jobs/{job['id']}/beenden").json()
    assert queued["status"] == "wartet" and queued["params"]["finish_only"] and queued["params"]["resume_from"] == 50
    _drive_mac(core, lambda: _status(core, job["id"]) not in ("wartet", "laeuft"))
    done = admin.get(f"/api/finetune/jobs/{job['id']}").json()
    assert done["status"] == "fertig", done["error"]
    assert done["result"]["finished_by_user"] and not done["result"]["forced"]
    assert done["result"]["finished_at_iteration"] == 50 and done["result"]["deployed"]


def test_without_a_checkpoint_there_is_nothing_to_finish(admin, core, monkeypatch):
    ft = _mac(core, monkeypatch)
    dataset = policy_dataset(admin)
    job = _job(admin, dataset)
    admin.post(f"/api/finetune/jobs/{job['id']}/cancel")
    response = admin.post(f"/api/finetune/jobs/{job['id']}/beenden")
    assert response.status_code == 422 and "Zwischenstand" in response.json()["detail"]
    waiting = _job(admin, dataset, name="Zweites", preset="gruendlich")
    response = admin.post(f"/api/finetune/jobs/{waiting['id']}/beenden")
    assert response.status_code == 422 and "noch nicht begonnen" in response.json()["detail"]
    assert ft.job(job["id"])["can_finish"] is False


def test_restart_after_a_crash_resumes_by_itself(admin, core, monkeypatch):
    ft = _mac(core, monkeypatch)
    dataset = policy_dataset(admin)
    job = _job(admin, dataset)
    folder = ft.job_dir(job["id"]) / "adapters"
    folder.mkdir(parents=True)
    (folder / "adapters.safetensors").write_bytes(b"x" * 64)
    progress = {"iteration": 77, "iters": 150, "checkpoint": 75, "train": [[70, 1.2], [76, 1.1]], "val": [[50, 1.4]]}
    core.db.x("UPDATE ft_jobs SET status = 'laeuft', device = ?, progress = ? WHERE id = ?",
              (ft.node(), json.dumps(progress), job["id"]))
    ft.recover()  # Ægis wurde während des Trainings beendet und neu gestartet
    again = ft.job(job["id"])
    assert again["status"] == "wartet" and again["params"]["resume"] and again["params"]["resume_from"] == 75
    assert again["params"]["target"] == ft.node() and again["progress"]["restarts"][0]["from"] == 75


def test_auto_resume_gives_up_after_three_times(admin, core, monkeypatch):
    ft = _mac(core, monkeypatch)
    dataset = policy_dataset(admin)
    job = _job(admin, dataset)
    for _ in range(wache.AUTO_RESUMES):
        core.db.x("UPDATE ft_jobs SET status = 'laeuft' WHERE id = ?", (job["id"],))
        assert ft._auto_resume(job["id"], "hing")
    core.db.x("UPDATE ft_jobs SET status = 'laeuft' WHERE id = ?", (job["id"],))
    assert not ft._auto_resume(job["id"], "hing")  # dann bleibt es unterbrochen, mit Knöpfen


# --- PC (KI-Rechner): beenden, hängen, Ablage ------------------------------------------------------------------------
def _pc_job(client, dataset, **extra):
    client.get("/api/finetune/meta")  # Geräteliste wie beim Öffnen der Seite
    response = client.post("/api/finetune/jobs", json={"dataset_id": dataset["id"], "base_model": "llama3.2-3b",
                                                   "preset": "schnell", "name": "IT-Richtlinien",
                                                   "device": "KI-PC Büro", **extra})
    assert response.status_code == 200, response.text
    return response.json()


def test_finish_early_on_the_pc(wired_pc, core, pc, monkeypatch):
    client = wired_pc
    monkeypatch.setenv("AEGIS_FAKE_CUDA_DELAY", "0.03")
    core.finetune.hardware_override = PI  # vom iPhone über den Pi gedrückt
    dataset = policy_dataset(client)
    job = _pc_job(client, dataset)
    asked = {}

    def until():
        state = pc.rechner.training.jobs.get(job["id"]) or {}
        if not asked and int((state.get("progress") or {}).get("iteration") or 0) >= 40:
            asked["r"] = client.post(f"/api/finetune/jobs/{job['id']}/beenden").json()
        return status_of(core, job["id"])["status"] not in ("wartet", "laeuft")

    drive(core, until)
    done = client.get(f"/api/finetune/jobs/{job['id']}").json()
    assert done["status"] == "fertig", done["error"]
    r = done["result"]
    assert r["finished_by_user"] and r["finished_at_iteration"] < r["iters"] and r["deployed"]
    assert r["paths"]["adapter"].endswith(os.path.join(job["id"], "adapter"))


def test_hanging_pc_training_resumes_from_its_checkpoint(wired_pc, core, pc, monkeypatch, fast_watch):
    client = wired_pc
    monkeypatch.setenv("AEGIS_FAKE_CUDA_DELAY", "0.01")
    monkeypatch.setenv("AEGIS_FAKE_CUDA_HANG", "60")
    core.finetune.hardware_override = PI
    dataset = policy_dataset(client)
    job = _pc_job(client, dataset)
    drive(core, lambda: status_of(core, job["id"])["status"] not in ("wartet", "laeuft"), timeout=60)
    done = client.get(f"/api/finetune/jobs/{job['id']}").json()
    assert done["status"] == "fertig", done["error"]
    assert done["progress"]["restarts"][0]["from"] == 50 and done["params"]["resume_from"] == 50
    assert done["progress"]["resumed"]["iteration"] == 50  # ab dem Zwischenstand auf dem PC


def test_finish_while_the_pc_hangs_takes_its_checkpoint(wired_pc, core, pc, monkeypatch, fast_watch):
    client = wired_pc
    monkeypatch.setenv("AEGIS_FAKE_CUDA_DELAY", "0.01")
    monkeypatch.setenv("AEGIS_FAKE_CUDA_HANG", "60,stur")
    core.finetune.hardware_override = PI
    dataset = policy_dataset(client)
    job = _pc_job(client, dataset)
    asked = {}

    def until():
        state = pc.rechner.training.jobs.get(job["id"]) or {}
        if not asked and int((state.get("progress") or {}).get("iteration") or 0) >= 58:
            asked["r"] = client.post(f"/api/finetune/jobs/{job['id']}/beenden").json()
        return status_of(core, job["id"])["status"] not in ("wartet", "laeuft")

    drive(core, until)
    done = client.get(f"/api/finetune/jobs/{job['id']}").json()
    assert done["status"] == "fertig", done["error"]
    r = done["result"]
    assert r["forced"] and r["finished_at_iteration"] == 50 and r["deployed"] and not done["progress"].get("restarts")


def test_storage_shows_where_the_model_lies_on_the_pc(wired_pc, core, pc, monkeypatch):
    client = wired_pc
    core.finetune.hardware_override = PI
    dataset = policy_dataset(client)
    job = _pc_job(client, dataset)
    drive(core, lambda: status_of(core, job["id"])["status"] not in ("wartet", "laeuft"))
    info = client.get(f"/api/finetune/jobs/{job['id']}/ablage").json()
    assert info["device_name"] == "KI-PC Büro" and info["reachable"] and info["base_repo"]
    places = {p["key"]: p for p in info["places"]}
    adapter = places["adapter"]
    assert adapter["exchange"] and adapter["path"] == str((pc.rechner.training.job_dir(job["id"]) / "adapter").resolve())
    assert {f["name"] for f in adapter["files"]} >= {"adapter_model.safetensors", "adapter_config.json"}
    assert places["ollama"]["path"].endswith(os.path.join(".ollama", "models")) or os.environ.get("OLLAMA_MODELS")
    # Woanders weitertrainiert und zurückkopiert → „Aus dem Ordner übernehmen“ stellt auf dem PC neu bereit
    back = client.post(f"/api/finetune/jobs/{job['id']}/aus-ordner").json()
    assert back["result"]["deployed"] and "PC" in back["result"]["from_folder"]


# --- Mac: Ablage, PEFT-Fassung, Zurückkopieren --------------------------------------------------------------------
def test_storage_and_copy_back_on_the_mac(admin, core, monkeypatch):
    ft = _mac(core, monkeypatch)
    dataset = policy_dataset(admin)
    job = _job(admin, dataset, base_model="qwen3-4b")  # Qwen wird verschmolzen: Adapter bleibt im MLX-Format
    _drive_mac(core, lambda: _status(core, job["id"]) not in ("wartet", "laeuft"))
    info = admin.get(f"/api/finetune/jobs/{job['id']}/ablage").json()
    places = {p["key"]: p for p in info["places"]}
    folder = ft.job_dir(job["id"])
    assert places["mlx"]["path"] == str(folder / "adapters") and places["peft"]["exchange"]
    assert places["peft"]["path"] == str(folder / "peft") and places["peft"]["convertible"]
    assert places["hf"]["path"] == str(ft.root / "hf") and info["base_repo"].startswith("Qwen/")
    made = admin.post(f"/api/finetune/jobs/{job['id']}/ablage/peft").json()
    peft = {p["key"]: p for p in made["places"]}["peft"]
    assert {f["name"] for f in peft["files"]} == {"adapter_model.safetensors", "adapter_config.json"}
    # Woanders weitertrainiert: neue PEFT-Dateien in den Ordner kopiert (später als der MLX-Adapter)
    time.sleep(0.02)
    shutil.copy2(folder / "peft" / "adapter_model.safetensors", folder / "peft" / "neu.tmp")
    os.replace(folder / "peft" / "neu.tmp", folder / "peft" / "adapter_model.safetensors")
    os.utime(folder / "peft" / "adapter_model.safetensors", None)
    created = len(ft.ollama_override.created)
    back = admin.post(f"/api/finetune/jobs/{job['id']}/aus-ordner")
    assert back.status_code == 200, back.text
    assert "PEFT" in back.json()["result"]["from_folder"] and back.json()["result"]["deployed"]
    assert (folder / "adapters" / "adapters.vorher.safetensors").exists()  # der alte Stand ist gesichert
    assert len(ft.ollama_override.created) == created + 1


# --- Trainingsdaten eines Modells: auch die der Vorgänger (OSINT) -------------------------------------------------
def test_model_shows_all_datasets_of_its_training_chain(admin, core, monkeypatch):
    ft = _mac(core, monkeypatch)
    first = policy_dataset(admin)
    osint = admin.post("/api/finetune/presets/osint-recherche", json={"size": "kompakt"}).json()
    base = _job(admin, first, name="Analyst")
    core.db.x("UPDATE ft_jobs SET status = 'fertig', result = ? WHERE id = ?",
              (json.dumps({"deployed": True}), base["id"]))
    follow = admin.post("/api/finetune/jobs", json={"dataset_id": osint["id"], "base_model": "llama3.2-1b",
                                                    "preset": "schnell", "parent_id": base["id"], "name": "Analyst v2"})
    assert follow.status_code == 200, follow.text
    follow = follow.json()
    core.db.x("UPDATE ft_jobs SET status = 'fertig', result = ? WHERE id = ?",
              (json.dumps({"deployed": True}), follow["id"]))
    detail = admin.get(f"/api/finetune/jobs/{follow['id']}").json()
    names = [t["dataset"] for t in detail["trained_with"]]
    assert names == [first["name"], osint["name"]]
    assert detail["trained_with"][1]["preset"] == "osint-recherche" and detail["trained_with"][1]["own"]
    assert detail["trained_with"][1]["examples"] > 500
    assert lmodels._dataset_names(core, [follow["id"]]) == [first["name"], osint["name"]]
    assert ft.trained_with(ft.job(base["id"]))[0]["dataset"] == first["name"]


# --- Chat -----------------------------------------------------------------------------------------------------------
def test_chat_can_finish_and_show_the_storage(admin, core, monkeypatch):
    from aegis.agent.runner import create_conversation

    from .test_control import call, confirmed, say

    ft = _mac(core, monkeypatch)
    dataset = policy_dataset(admin)
    job = _job(admin, dataset)
    user = core.db.one("SELECT * FROM users WHERE role = 'admin'")
    ctx = ToolContext(core=core, user=user, conversation_id=create_conversation(core, user["id"])["id"])
    say(ctx, "Beende das Training bitte jetzt.")
    core.db.x("UPDATE ft_jobs SET status = 'laeuft', device = ?, phase = 'training' WHERE id = ?", (ft.node(), job["id"]))
    done = confirmed(ctx, "finetune_train", action="beenden", training=job["id"])
    assert "wird_beendet" in done, done
    core.db.x("UPDATE ft_jobs SET status = 'fertig' WHERE id = ?", (job["id"],))
    info = call(ctx, "finetune_train", action="ablage", training=job["id"])
    assert info["orte"][0]["pfad"].endswith(os.path.join(job["id"], "peft")) and "zurueckkopieren" in info
