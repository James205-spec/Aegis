"""Ein Training läuft genau einmal und lässt sich abbrechen (0.48.0).

Ein Training startete doppelt und ließ sich nicht abbrechen. Ursache: Mac, PC (Windows-App) und Pi sehen denselben wartenden Auftrag und haben ihn
übernommen, bevor der Abgleich (alle 15 s) ihnen die Übernahme des anderen zeigen konnte. Und weil der Abgleich ganze
Zeilen überträgt (neueste gewinnt), überschrieb der nächste Fortschritt des trainierenden Geräts ein „Abgebrochen“, das
auf einem anderen Gerät gedrückt wurde."""
from __future__ import annotations

import asyncio
import json
import time
from pathlib import Path

from aegis.db import now

from .test_finetune import MAC_36, FakeOllama, policy_dataset, run
from .test_rechner_training import (  # noqa: F401 – Fixtures
    PI, drive, fake, fake_tools, local, mac_hw, pc, pc_ollama, status_of, wired_pc)

ROOT = Path(__file__).resolve().parents[1]
FAKE_MLX = str(ROOT / "e2e" / "fake_mlx.py")


def _mac(core, monkeypatch, delay="0.05"):
    ft = core.finetune
    base_env = ft._env
    monkeypatch.setattr(ft, "_env", lambda: {**base_env(), "AEGIS_FAKE_MLX_DELAY": delay})
    ft.hardware_override = MAC_36
    ft.python_override = FAKE_MLX
    ft.ollama_override = FakeOllama()
    return ft


def _job(admin, dataset, **extra):
    body = {"dataset_id": dataset["id"], "base_model": "llama3.2-1b", "preset": "schnell", **extra}
    response = admin.post("/api/finetune/jobs", json=body)
    assert response.status_code == 200, response.text
    return response.json()


def _row(core, job_id):
    row = core.db.one("SELECT * FROM ft_jobs WHERE id = ?", (job_id,))
    return {**row, "params": json.loads(row["params"])}


def _synced(core, job_id, **fields):
    """So kommt eine Änderung eines anderen Geräts über den Abgleich an: die ganze Zeile, neueste gewinnt."""
    row = _row(core, job_id)
    params = {**row["params"], **fields.pop("params", {})}
    core.db.x("UPDATE ft_jobs SET status = ?, device = ?, params = ? WHERE id = ?",
              (fields.get("status", row["status"]), fields.get("device", row["device"]), json.dumps(params), job_id))


# --- Doppelt gestartet ----------------------------------------------------------------------------------------------
def test_one_click_is_one_training(admin, core):
    core.finetune.hardware_override = MAC_36
    dataset = policy_dataset(admin)
    first = _job(admin, dataset, name="IT-Richtlinien", request_id="klick-1")
    again = _job(admin, dataset, name="IT-Richtlinien", request_id="klick-1")  # derselbe Klick kommt zweimal an
    assert again["id"] == first["id"]
    twice = _job(admin, dataset, name="IT-Richtlinien")  # zweiter Klick gleich danach, gleiche Einstellungen
    assert twice["id"] == first["id"]
    other = _job(admin, dataset, name="IT-Richtlinien", preset="gruendlich")  # bewusst anders: neues Training
    assert other["id"] != first["id"]
    jobs = admin.get("/api/finetune/meta").json()["jobs"]
    assert len(jobs) == 2
    # Nach dem Abbrechen darf derselbe Start sofort wieder ein neues Training anlegen
    admin.post(f"/api/finetune/jobs/{first['id']}/cancel")
    fresh = _job(admin, dataset, name="IT-Richtlinien")
    assert fresh["id"] != first["id"]
    # Varianten bleiben mehrere Trainings
    group = admin.post("/api/finetune/variants", json={"dataset_id": dataset["id"], "base_model": "llama3.2-1b",
                                                       "variants": [{"preset": "schnell"}, {"preset": "schnell",
                                                                                            "method": "dora"}]}).json()
    assert len({j["id"] for j in group["jobs"]}) == 2


def test_start_button_guards_against_a_second_click():
    source = (ROOT / "aegis" / "web" / "js" / "views" / "finetune.js").read_text(encoding="utf-8")
    assert "if (starting) return;" in source and "request_id: requestId" in source
    assert "disabled: starting ? true : null" in source  # auch nach dem Neuzeichnen gesperrt


# --- Zwei Geräte übernehmen denselben Auftrag -----------------------------------------------------------------------
def test_earlier_claim_elsewhere_stops_the_training_here(admin, core, monkeypatch):
    ft = _mac(core, monkeypatch)
    dataset = policy_dataset(admin)
    job = _job(admin, dataset, overrides={"iters": 2000})
    assert ft._claim(core.db.one("SELECT * FROM ft_jobs WHERE id = ?", (job["id"],)), ft.node())
    mine = ft._claims[job["id"]]
    ft._running = job["id"]

    async def go():
        task = asyncio.create_task(ft._run(job["id"]))
        await asyncio.sleep(1.5)
        assert job["id"] in ft._procs  # der Mac trainiert …
        # … und jetzt bringt der Abgleich die Übernahme des PCs, die zwei Sekunden früher war
        _synced(core, job["id"], device="rechner:pc", params={
            "claim": {"by": "pc-node", "device": "rechner:pc", "at": mine["at"] - 2}, "driver": "pc-node"})
        started = time.time()
        await asyncio.wait_for(task, 15)
        return time.time() - started

    took = run(go())
    assert took < 6  # der Worker wurde beendet, nicht zu Ende trainiert
    row = _row(core, job["id"])
    # Der Mac hat still aufgehört und nichts mehr geschrieben: Die Zeile gehört dem PC
    assert row["status"] == "laeuft" and row["device"] == "rechner:pc" and row["params"]["claim"]["by"] == "pc-node"
    assert not row["error"] and job["id"] not in ft._claims and not ft._running


def test_later_claim_elsewhere_gives_way(admin, core):
    ft = core.finetune
    ft.hardware_override = MAC_36
    dataset = policy_dataset(admin)
    job = _job(admin, dataset)
    assert ft._claim(core.db.one("SELECT * FROM ft_jobs WHERE id = ?", (job["id"],)), ft.node())
    mine = ft._claims[job["id"]]
    _synced(core, job["id"], device="rechner:pc", params={
        "claim": {"by": "pc-node", "device": "rechner:pc", "at": mine["at"] + 3}})
    assert ft._check_claim(job["id"]) == "ok"
    row = _row(core, job["id"])  # eigene Übernahme zurückgeschrieben – der PC sieht beim nächsten Abgleich: Mac war zuerst
    assert row["params"]["claim"] == mine and row["device"] == ft.node() and row["status"] == "laeuft"


# --- Abbrechen bleibt abgebrochen -----------------------------------------------------------------------------------
def test_cancel_from_another_device_stops_the_mac(admin, core, monkeypatch):
    ft = _mac(core, monkeypatch)
    dataset = policy_dataset(admin)
    job = _job(admin, dataset, overrides={"iters": 2000})
    assert ft._claim(core.db.one("SELECT * FROM ft_jobs WHERE id = ?", (job["id"],)), ft.node())
    ft._running = job["id"]

    async def go():
        task = asyncio.create_task(ft._run(job["id"]))
        await asyncio.sleep(1.5)
        # Auf dem iPhone (über den Pi) abgebrochen: Es kommt die Abbruch-Zeile an. Die Trainingszeile hat der Mac
        # inzwischen mit seinem Fortschritt wieder auf „läuft“ gesetzt – so ging der Abbruch bis 0.47 verloren.
        core.db.x("INSERT INTO ft_stops(job_id, at, node) VALUES(?,?,?)", (job["id"], now(), "pi-node"))
        assert admin.get(f"/api/finetune/jobs/{job['id']}").json()["status"] == "abgebrochen"  # sofort so angezeigt
        started = time.time()
        await asyncio.wait_for(task, 15)
        return time.time() - started

    assert run(go()) < 6
    shown = admin.get(f"/api/finetune/jobs/{job['id']}").json()
    assert shown["status"] == "abgebrochen" and not shown["error"]
    assert _row(core, job["id"])["status"] == "abgebrochen" and job["id"] not in ft._procs


def test_cancel_here_survives_a_stale_row_and_restart_clears_it(admin, core):
    ft = core.finetune
    ft.hardware_override = MAC_36
    dataset = policy_dataset(admin)
    job = _job(admin, dataset)
    _synced(core, job["id"], status="laeuft", device="mac-node")  # läuft auf dem Mac, abgebrochen auf dem PC
    assert admin.post(f"/api/finetune/jobs/{job['id']}/cancel").json()["status"] == "abgebrochen"
    # Der Mac kennt den Abbruch noch nicht und gleicht seinen Fortschritt ab: ganze Zeile, wieder „läuft“
    _synced(core, job["id"], status="laeuft", device="mac-node")
    shown = admin.get(f"/api/finetune/jobs/{job['id']}").json()
    assert shown["status"] == "abgebrochen" and shown["status_label"] == "Abgebrochen"
    meta_job = next(j for j in admin.get("/api/finetune/meta").json()["jobs"] if j["id"] == job["id"])
    assert meta_job["status"] == "abgebrochen"
    core.db.x("UPDATE ft_jobs SET status = 'wartet', device = '' WHERE id = ?", (job["id"],))
    assert ft._next_job(ft.node()) is None  # ein abgebrochener Auftrag wird nie wieder übernommen
    # Fortsetzen hebt den Abbruch auf
    core.db.x("UPDATE ft_jobs SET status = 'abgebrochen' WHERE id = ?", (job["id"],))
    assert admin.post(f"/api/finetune/jobs/{job['id']}/restart").json()["status"] == "wartet"
    assert not core.db.one("SELECT 1 AS x FROM ft_stops WHERE job_id = ?", (job["id"],))
    assert ft._next_job(ft.node())["id"] == job["id"]
    # Löschen räumt die Abbruch-Zeile mit auf
    admin.post(f"/api/finetune/jobs/{job['id']}/cancel")
    admin.delete(f"/api/finetune/jobs/{job['id']}")
    assert not core.db.one("SELECT 1 AS x FROM ft_stops WHERE job_id = ?", (job["id"],))


def test_stops_travel_with_the_sync(core):
    from aegis import sync

    infos = sync.describe(core.db, "main")
    assert "ft_stops" in infos and infos["ft_stops"].kind == "text"


# --- KI-Rechner (PC): zwei Ægis verfolgen denselben Auftrag ---------------------------------------------------------
def _remote_run(core, client, pc, monkeypatch, meanwhile, until):
    """Training auf den PC schicken; sobald es dort läuft, ``meanwhile(job)`` (z. B. eine Änderung, die über den
    Abgleich ankommt), dann weiterlaufen lassen, bis ``until(job)`` gilt – alles im selben Takt, wie im Betrieb."""
    monkeypatch.setenv("AEGIS_FAKE_CUDA_DELAY", "0.05")
    core.finetune.hardware_override = PI
    client.get("/api/finetune/meta")
    dataset = policy_dataset(client)
    job = _job(client, dataset, base_model="mistral-7b", device="ki-rechner", preset="gruendlich")
    done = []

    def step():
        if not done:
            if pc.rechner.training.current == job["id"] and job["id"] in core.finetune._remote:
                meanwhile(job)
                done.append(True)
            return False
        return until(job)

    drive(core, step)
    return job


def test_cancel_from_another_device_reaches_the_pc(wired_pc, core, pc, monkeypatch):
    def cancel_on_mac(job):  # nur die Abbruch-Zeile kommt an, die Trainingszeile steht hier weiter auf „läuft“
        core.db.x("INSERT INTO ft_stops(job_id, at, node) VALUES(?,?,?)", (job["id"], now(), "mac-node"))

    job = _remote_run(core, wired_pc, pc, monkeypatch, cancel_on_mac,
                      lambda j: pc.rechner.training.jobs[j["id"]]["status"] == "abgebrochen"
                      and j["id"] not in core.finetune._remote)
    assert status_of(core, job["id"])["status"] == "abgebrochen"


def test_earlier_claim_on_the_mac_cancels_the_pc_copy(wired_pc, core, pc, monkeypatch):
    def mac_was_first(job):
        mine = core.finetune._claims[job["id"]]
        _synced(core, job["id"], device="mac-node", params={"claim": {"by": "mac-node", "device": "mac-node",
                                                                      "at": mine["at"] - 1}})

    job = _remote_run(core, wired_pc, pc, monkeypatch, mac_was_first,
                      lambda j: pc.rechner.training.jobs[j["id"]]["status"] == "abgebrochen"  # zweiter Lauf beendet
                      and j["id"] not in core.finetune._remote)
    row = status_of(core, job["id"])
    assert row["status"] == "laeuft" and row["device"] == "mac-node" and not row["error"]  # der Mac trainiert weiter
    drive(core, lambda: True)
    assert job["id"] not in core.finetune._remote  # und wird hier auch nicht wieder aufgenommen


def test_earlier_claim_for_the_same_pc_just_stops_following(wired_pc, core, pc, monkeypatch):
    ft = core.finetune

    def app_on_the_pc_was_first(job):  # die Windows-App gab den Auftrag zuerst an ihren eingebauten Trainingsteil
        mine = ft._claims[job["id"]]
        own = json.loads(core.db.one("SELECT hardware FROM ft_devices WHERE id = ?", (mine["device"],))["hardware"])
        core.db.x("INSERT INTO ft_devices(id, name, hardware, can_train, tools, last_seen) VALUES(?,?,?,?,?,?)",
                  ("rechner:selbst", "Dieser PC", json.dumps(own), 1, "bereit", now()))
        ft._machines = None
        _synced(core, job["id"], device="rechner:selbst", params={
            "claim": {"by": "pc-app-node", "device": "rechner:selbst", "at": mine["at"] - 1}, "driver": "pc-app-node"})

    job = _remote_run(core, wired_pc, pc, monkeypatch, app_on_the_pc_was_first,
                      lambda j: j["id"] not in ft._remote)
    assert pc.rechner.training.jobs[job["id"]]["status"] == "laeuft"  # dasselbe Training – nicht abgebrochen
    row = status_of(core, job["id"])
    assert row["status"] == "laeuft" and row["device"] == "rechner:selbst"
    pc.rechner.training.cancel(job["id"])
