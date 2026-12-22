"""Feintuning wieder benutzbar (0.42.0): kein „500 Internal Server Error“ durch NaN-Verlustwerte, jeder Rechner nur
einmal, „Dieser PC“ trainiert ohne separaten KI-Server, dasselbe Modell auf Mac und PC (auch unter anderer Kennung)."""
from __future__ import annotations

import json

from aegis.db import now
from aegis.jsonsafe import dumps, finite

from .test_finetune import MAC_16, policy_dataset

WIN_PC = {"os": "windows", "machine": "AMD64", "hostname": "RobinsPC", "chip": "AMD Ryzen 7", "ram_gb": 32, "vram_gb": 12,
          "gpus": [{"name": "NVIDIA GeForce RTX 4070", "vendor": "nvidia", "vram_gb": 12}]}


def _device(core, dev_id: str, name: str, hw: dict, can_train: bool = True, tools: str = "bereit") -> None:
    core.db.x("INSERT OR REPLACE INTO ft_devices(id, name, hardware, can_train, tools, last_seen) VALUES(?,?,?,?,?,?)",
              (dev_id, name, json.dumps(hw), int(can_train), tools, now()))
    core.finetune._machines = None


def test_json_never_contains_nan():
    data = {"a": float("nan"), "b": [1.0, float("inf"), {"c": float("-inf")}], "d": "NaN bleibt Text"}
    assert finite(data) == {"a": None, "b": [1.0, None, {"c": None}], "d": "NaN bleibt Text"}
    assert "NaN" not in dumps({"x": float("nan")}) and json.loads(dumps({"x": float("nan")})) == {"x": None}


def test_nan_loss_no_longer_breaks_the_page(admin, core):
    """Training lief, danach lieferte die Feintuning-Seite nur noch 500."""
    core.finetune.hardware_override = MAC_16
    dataset = policy_dataset(admin)
    job = admin.post("/api/finetune/jobs", json={"dataset_id": dataset["id"], "base_model": "llama3.2-1b"}).json()
    # So stand es vorher in der Datenbank: json.dumps schreibt NaN ungefragt als „NaN“
    broken = json.dumps({"val": [[0, float("nan")], [50, 1.2]], "train": [[10, float("inf")], [20, 1.5]],
                         "val_loss": float("nan"), "best": [50, 1.2]})
    core.db.x("UPDATE ft_jobs SET status = 'fertig', progress = ?, result = ? WHERE id = ?",
              (broken, json.dumps({"best_loss": float("nan"), "deployed": True}), job["id"]))
    meta = admin.get("/api/finetune/meta")
    assert meta.status_code == 200, meta.text
    shown = next(j for j in meta.json()["jobs"] if j["id"] == job["id"])
    assert shown["progress"]["val"] == [[50, 1.2]] and shown["progress"]["train"] == [[20, 1.5]]
    assert shown["progress"]["val_loss"] is None and shown["result"]["best_loss"] is None
    assert admin.get(f"/api/finetune/jobs/{job['id']}").status_code == 200
    assert admin.get(f"/api/finetune/compare?ids={job['id']}").status_code == 200
    # Beim Start repariert Ægis die gespeicherten Werte – auch für Pi und iPhone, die die Zeile abgleichen
    assert core.finetune.repair_values() == 1
    row = core.db.one("SELECT progress, result FROM ft_jobs WHERE id = ?", (job["id"],))
    assert "NaN" not in row["progress"] and "Infinity" not in row["progress"] and "NaN" not in row["result"]
    assert core.finetune.repair_values() == 0


def test_worker_events_with_nan_are_skipped(core):
    progress = {"iteration": 0, "iters": 100, "train": [], "val": [], "started": now()}
    on_event = core.finetune._progress_handler("abcdefabcdef", progress, 0, 100)
    on_event({"event": "val", "iteration": 0, "loss": None})          # Worker ab 0.42: NaN → null
    on_event({"event": "val", "iteration": 0, "loss": float("nan")})  # ältere Worker
    on_event({"event": "train", "iteration": 10, "loss": float("nan")})
    on_event({"event": "train", "iteration": 20, "loss": 1.25, "tokens_per_sec": 100})
    on_event({"event": "best", "iteration": 20, "loss": float("nan")})
    assert progress["val"] == [] and progress["train"] == [[20, 1.25]] and "best" not in progress
    assert progress["bad_loss"] == 1


def test_one_entry_per_machine(admin, core):
    """Der PC stand bis zu dreimal da: als Ægis-App, als KI-Rechner vom Mac und vom PC selbst gekoppelt."""
    core.finetune.hardware_override = MAC_16
    admin.get("/api/finetune/meta")
    _device(core, "pc-app-node", "RobinsPC", WIN_PC, can_train=False, tools="fehlt")
    _device(core, "rechner:aaa", "RobinsPC", {**WIN_PC, "agent_id": "agent-1"})
    _device(core, "rechner:bbb", "RobinsPC (Heimnetz)", {**WIN_PC, "agent_id": "agent-1", "hostname": ""})
    _device(core, "rechner:old", "RobinsPC", {**WIN_PC, "agent_id": "agent-0"}, tools="fehlt")
    devices = admin.get("/api/finetune/meta").json()["devices"]
    pcs = [d for d in devices if "RobinsPC" in d["name"]]
    assert len(pcs) == 1, devices
    assert set(pcs[0]["aliases"]) == {"pc-app-node", "rechner:aaa", "rechner:bbb", "rechner:old"}
    assert pcs[0]["remote"] and pcs[0]["can_train"] and pcs[0]["name"] == "RobinsPC"
    assert len([d for d in devices if d["here"]]) == 1
    assert core.finetune.aliases("rechner:bbb") == set(pcs[0]["aliases"])


def test_job_for_the_pc_under_another_id_is_taken(admin, core):
    """Auf dem Mac gestartet für rechner:aaa – der PC selbst kennt sich als rechner:bbb und übernimmt trotzdem."""
    core.finetune.hardware_override = MAC_16
    _device(core, "rechner:aaa", "RobinsPC", {**WIN_PC, "agent_id": "agent-1"})
    _device(core, "rechner:bbb", "RobinsPC", {**WIN_PC, "agent_id": "agent-1"})
    dataset = policy_dataset(admin)
    job = admin.post("/api/finetune/jobs", json={"dataset_id": dataset["id"], "base_model": "llama3.2-1b",
                                                 "device": "rechner:aaa"})
    assert job.status_code == 200, job.text
    job = job.json()
    target = job["params"]["target"]
    other = ({"rechner:aaa", "rechner:bbb"} - {target}).pop()
    assert target in ("rechner:aaa", "rechner:bbb")
    assert core.finetune._next_job(other)["id"] == job["id"]
    assert core.finetune._next_job(target)["id"] == job["id"]
    assert core.finetune._next_job(core.finetune.node()) is None  # der Mac nimmt es nicht
    # Weitertrainieren: das Ergebnis liegt „auf rechner:aaa“ – derselbe PC unter rechner:bbb hat es auch
    core.db.x("UPDATE ft_jobs SET status = 'fertig', device = ? WHERE id = ?", (target, job["id"]))
    assert core.finetune.parent_ready(job["id"], other)


def test_copies_shown_once_per_machine(admin, core):
    core.finetune.hardware_override = MAC_16
    _device(core, "rechner:aaa", "RobinsPC", {**WIN_PC, "agent_id": "agent-1"})
    _device(core, "rechner:bbb", "RobinsPC", {**WIN_PC, "agent_id": "agent-1"})
    dataset = policy_dataset(admin)
    job = admin.post("/api/finetune/jobs", json={"dataset_id": dataset["id"], "base_model": "llama3.2-1b"}).json()
    copies = {"rechner:aaa": {"name": "RobinsPC", "status": "ok", "at": now()},
              "rechner:bbb": {"name": "RobinsPC", "status": "fehler", "at": now(), "error": "PC aus"},
              core.finetune.node(): {"name": "Mac", "status": "ok", "at": now()}}
    core.db.x("UPDATE ft_jobs SET status = 'fertig', device = ?, result = ? WHERE id = ?",
              (core.finetune.node(), json.dumps({"deployed": True, "copies": copies}), job["id"]))
    shown = admin.get(f"/api/finetune/jobs/{job['id']}").json()["copies"]
    assert [(c["name"], c["status"]) for c in shown] == [("RobinsPC", "ok")]  # nicht doppelt, nicht der Mac selbst


def test_this_pc_trains_without_separate_server(admin, core):
    """Windows-App: kein „Kein Mac … gefunden“, kein KI-Rechner-Eintrag – „Dieser PC“ mit eigenem Trainingsstand."""
    core.finetune.hardware_override = WIN_PC
    meta = admin.get("/api/finetune/meta").json()
    assert meta["this_pc"]["name"] == "Dieser PC" and not meta["this_pc"]["device"]
    assert "RTX 4070" in meta["capability"]["reason"] and "Kein Mac" not in meta["capability"]["reason"]
    # Sobald der eingebaute Trainingsteil läuft und sich gekoppelt hat, ist er „Dieser PC“ – nicht ein zweites Gerät
    me = core.finetune.node()
    core.finetune._own_agent = "agent-1"
    core.finetune.heartbeat(force=True)
    _device(core, "rechner:self", "RobinsPC", {**WIN_PC, "agent_id": "agent-1"}, tools="fehlt")
    remote = {"rechner:self": {"id": "rechner:self", "online": True, "tools_ready": False, "tools_state": "",
                               "tools_error": "", "tools_lines": [], "reason": "", "gpu": "NVIDIA GeForce RTX 4070",
                               "vram_gb": 12, "running": ""}}
    devices = [core.finetune._device_out(d, remote.get(d["id"])) for d in core.finetune.devices(remote)]
    here = [d for d in devices if d["here"]]
    assert len(devices) == 1 and len(here) == 1 and here[0]["id"] == "rechner:self" and me in here[0]["aliases"]
    assert here[0]["name"] == "Dieser PC"
    import asyncio
    info = asyncio.run(core.finetune._this_pc(WIN_PC, devices))
    assert info["device"] == "rechner:self" and info["capability"]["can_train"] and info["tools"] == "fehlt"
    assert "direkt auf diesem PC" in info["capability"]["reason"]
    # Im Chat: „trainiere hier“ / „auf diesem PC“ meint den eigenen Trainingsteil, nicht den Mac
    core.finetune._remote_cache = (0, [{**remote["rechner:self"], "name": "RobinsPC"}])
    assert core.finetune.resolve_device("dieser PC") == "rechner:self"
    assert core.finetune.resolve_device("hier") == "rechner:self"
