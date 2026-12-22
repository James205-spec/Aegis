"""Training auf dem Ægis KI-Rechner (seit 0.33.0): Werkzeuge, Aufträge, Bereitstellen in Ollama auf dem PC und die
Verteilung der Trainings durch Ægis auf Mac und PC.

Der KI-Rechner läuft echt; statt PyTorch rechnen nachgestellte Werkzeuge (e2e/fake_cuda.py). Den echten Worker
(aegis/finetune/cuda_worker.py) prüft ``test_real_torch_training`` mit einem Mini-Modell, wenn
``AEGIS_TEST_TORCH_PYTHON`` auf ein Python mit torch, transformers und peft zeigt."""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

import pytest

from aegis.finetune import cuda_worker
from aegis.rechner import training as tr

from .test_localai import RTX4090
from .test_rechner import Agent, Upstream, free_port  # noqa: F401
from .ollama_fake import FakeOllama

ROOT = Path(__file__).resolve().parents[1]
FAKE = str(ROOT / "e2e" / "fake_cuda.py")


@pytest.fixture
def fake_tools(monkeypatch):
    monkeypatch.setenv("AEGIS_RECHNER_TRAIN_PYTHON", FAKE)
    monkeypatch.setenv("AEGIS_FAKE_CUDA_DELAY", "0.001")
    monkeypatch.delenv("AEGIS_FAKE_CUDA_FAIL", raising=False)


@pytest.fixture
def pc_ollama():
    up = Upstream(FakeOllama({"qwen3:32b": 19.0, "llama3.2:3b": 2.0}, tps=58.0))
    yield up
    up.stop()


@pytest.fixture
def pc(tmp_path, pc_ollama, fake_tools):
    a = Agent(tmp_path / "rechner", pc_ollama.port)
    yield a
    a.stop()


def token(pc) -> str:
    status, ok = pc.call("POST", "/aegis/koppeln", {"code": pc.rechner.code, "client": "Test"})
    assert status == 200
    return ok["token"]


CHAT = [{"role": "system", "content": "Du bist der Assistent der Nordlicht GmbH."},
        {"role": "user", "content": "Darf ich USB-Sticks benutzen?"},
        {"role": "assistant", "content": "Nein. USB-Sticks aus unbekannter Quelle sind verboten."}]


def spec(job_id="a1b2c3d4e5f6", **over):
    base = {"id": job_id, "name": "IT-Richtlinien", "driver": "Mac von Robin",
            "args": {"model": "unsloth/Llama-3.2-3B-Instruct", "iters": 40, "fine_tune_type": "lora",
                     "batch_size": 2, "num_layers": 16, "learning_rate": 1e-4, "steps_per_report": 5,
                     "steps_per_eval": 10, "lora_parameters": {"rank": 8, "scale": 20.0, "dropout": 0.0}},
            "extra": {"patience": 3, "keep_best": True, "quantize": ""},
            "data": {"train": [CHAT] * 12, "valid": [CHAT] * 3, "test": [CHAT] * 3},
            "compare": {"prompts": [CHAT[:-1]] * 2, "max_tokens": 120},
            "deploy": {"mode": "adapter", "model_name": "aegis-it-richtlinien:v1", "base": "llama3.2:3b",
                       "system": "Du bist der Assistent der Nordlicht GmbH.", "parameters": {"temperature": 0.3}}}
    base.update(over)
    return base


def wait(pc, key, job_id, until=("fertig", "fehler", "abgebrochen"), timeout=30):
    deadline = time.time() + timeout
    while time.time() < deadline:
        status, job = pc.call("GET", f"/aegis/training/auftrag/{job_id}", token=key)
        assert status == 200, job
        if job["status"] in until:
            return job
        time.sleep(0.05)
    raise AssertionError(f"Auftrag blieb bei {job}")


# --- Reine Hilfsfunktionen des Workers ---------------------------------------------------------------------------
def test_worker_targets_only_the_last_text_layers():
    import re

    pattern = re.compile(cuda_worker.target_pattern(28, 4, "standard"))
    assert pattern.match("base_model.model.model.layers.27.self_attn.q_proj")
    assert pattern.match("model.layers.24.self_attn.v_proj")
    assert not pattern.match("model.layers.23.self_attn.q_proj")  # nur die letzten vier Schichten
    assert not pattern.match("model.layers.27.self_attn.k_proj")  # „standard“ = q und v wie bei mlx-lm
    assert not pattern.match("model.vision_tower.encoder.layers.27.self_attn.q_proj")  # Gemma 3: Bildteil bleibt
    everything = re.compile(cuda_worker.target_pattern(28, -1, "alle"))
    assert everything.match("model.language_model.layers.0.mlp.down_proj")


def test_worker_schedule_warms_up_and_decays():
    sched = {"name": "cosine_decay", "arguments": [1e-4, 90, 1e-5], "warmup": 10, "warmup_init": 1e-6}
    assert cuda_worker.lr_factor(0, 100, sched, 1e-4) == pytest.approx(0.01)
    assert cuda_worker.lr_factor(10, 100, sched, 1e-4) == pytest.approx(1.0)
    assert cuda_worker.lr_factor(100, 100, sched, 1e-4) == pytest.approx(0.1)
    assert cuda_worker.lr_factor(55, 100, None, 1e-4) == 1.0
    stream = cuda_worker.batches(5, 2, 7)
    seen = [i for _ in range(5) for i in next(stream)]
    assert sorted(seen) == [0, 0, 1, 1, 2, 2, 3, 3, 4, 4]  # jede Runde jedes Beispiel genau einmal


def test_capability_and_torch_build():
    assert tr.capability(RTX4090)["can_train"] and tr.capability(RTX4090)["backend"] == "cuda"
    small = {"gpus": [{"name": "NVIDIA GeForce GTX 1650", "vendor": "nvidia", "vram_gb": 4.0}]}
    assert not tr.capability(small)["can_train"] and "zu wenig Grafikspeicher" in tr.capability(small)["reason"]
    assert "MLX" in tr.capability({"apple_silicon": True, "os": "macos"})["reason"]
    assert tr.torch_flavor({"gpus": [{"name": "NVIDIA GeForce RTX 5090"}]}) == "cu128"
    assert tr.torch_flavor(RTX4090) == "cu126"
    assert "Grafikspeicher" in tr.explain("RuntimeError", ["torch.OutOfMemoryError: CUDA out of memory."])


# --- Der KI-Rechner trainiert -------------------------------------------------------------------------------------
def test_training_needs_a_key(pc):
    assert pc.call("GET", "/aegis/training")[0] == 401
    assert pc.call("POST", "/aegis/training/auftrag", spec())[0] == 401


def test_train_compare_and_deploy_on_the_pc(pc, pc_ollama):
    key = token(pc)
    status, info = pc.call("GET", "/aegis/info", token=key)
    assert info["training"]["can_train"] and info["training"]["gpu"] == "NVIDIA GeForce RTX 4090"
    pc.rechner.training.tools_status(wait=True)
    status, job = pc.call("POST", "/aegis/training/auftrag", spec(), token=key)
    assert status == 200 and job["status"] == "laeuft"
    done = wait(pc, key, "a1b2c3d4e5f6")
    assert done["status"] == "fertig", done
    kinds = {e["event"] for e in done["events"]}
    assert {"phase", "train", "val", "best"} <= kinds
    assert done["result"]["deployed"] and done["result"]["deploy_mode"] == "adapter"
    assert len(done["result"]["compare"]["after"]) == 2 and done["result"]["trained"]["device"] == "cuda"
    assert "aegis-it-richtlinien:v1" in pc_ollama.fake.models  # liegt jetzt im Ollama des PCs
    folder = pc.rechner.training.job_dir("a1b2c3d4e5f6")
    assert not (folder / "data").exists()  # Beispiele sind gelöscht
    assert (folder / "adapter" / "adapter_model.safetensors").exists()
    # Fortsetzen ab Cursor: keine Ereignisse doppelt
    status, again = pc.call("GET", f"/aegis/training/auftrag/a1b2c3d4e5f6?seit={done['cursor']}", token=key)
    assert again["events"] == [] and again["cursor"] == done["cursor"]
    # Derselbe Auftrag noch einmal (z. B. vom Pi): nichts Neues, nur der Stand
    status, same = pc.call("POST", "/aegis/training/auftrag", spec(), token=key)
    assert status == 200 and same["status"] == "fertig"


def test_merged_models_arrive_as_one_file(pc, pc_ollama):
    key = token(pc)
    pc.rechner.training.tools_status(wait=True)
    s = spec(deploy={"mode": "fused", "model_name": "aegis-qwen:v1", "base": "qwen3:4b", "system": "", "params_b": 4.0,
                     "quant": "q5_K_M"}, sample="Die Rückgabe ist innerhalb von 30 Tagen möglich. " * 200)
    pc.call("POST", "/aegis/training/auftrag", s, token=key)
    done = wait(pc, key, "a1b2c3d4e5f6")
    assert done["result"]["deploy_mode"] == "fused" and "aegis-qwen:v1" in pc_ollama.fake.models
    assert list(pc_ollama.fake.created[-1]["files"]) == ["model.gguf"] and "quantize" not in pc_ollama.fake.created[-1]
    assert any(b"Q5_K_M matrix" in blob for blob in pc_ollama.fake.blobs.values())
    assert done["result"]["gguf"]["quant"] == "q5_K_M" and done["result"]["gguf"]["imatrix"]
    left = {p.name for p in pc.rechner.training.job_dir("a1b2c3d4e5f6").iterdir()}
    assert not left & {"fused", "gguf", "probetext.txt"}  # Ollama hat eine eigene Kopie, der Klartext ist weg
    assert "Rückgabe" not in (pc.rechner.training.job_dir("a1b2c3d4e5f6") / "auftrag.json").read_text(encoding="utf-8")


def test_current_ollama_gets_a_model_file_instead_of_an_adapter(pc, pc_ollama, monkeypatch):
    """From 0.34.1 on Ollama takes neither adapters nor safetensors – before T14 every training failed there."""
    pc_ollama.fake.version = "0.40.21"
    key = token(pc)
    pc.rechner.training.tools_status(wait=True)
    pc.call("POST", "/aegis/training/auftrag", spec(), token=key)
    result = wait(pc, key, "a1b2c3d4e5f6")["result"]
    assert result["deployed"] and result["deploy_mode"] == "fused" and not result["deploy_fallback"]
    # and again on request; without the tools there is a clear message instead of a half-finished model
    pc.call("POST", "/aegis/training/auftrag/a1b2c3d4e5f6/bereitstellen", {"quant": "q8_0"}, token=key)
    again = wait(pc, key, "a1b2c3d4e5f6")["result"]
    assert again["deployed"] and again["gguf"]["quant"] == "q8_0"
    monkeypatch.setenv("AEGIS_LLAMA_CPP", "/gibt/es/nicht")
    pc.call("POST", "/aegis/training/auftrag/a1b2c3d4e5f6/bereitstellen", {}, token=key)
    failed = wait(pc, key, "a1b2c3d4e5f6")["result"]
    assert not failed["deployed"] and "Modelldatei" in failed["deploy_error"]


def test_one_training_at_a_time_and_cancel(pc, monkeypatch):
    monkeypatch.setenv("AEGIS_FAKE_CUDA_DELAY", "0.05")
    key = token(pc)
    pc.rechner.training.tools_status(wait=True)
    pc.call("POST", "/aegis/training/auftrag", spec(args={**spec()["args"], "iters": 400}), token=key)
    status, busy = pc.call("POST", "/aegis/training/auftrag", spec("0123456789ab"), token=key)
    assert status == 409 and busy["running"] == "a1b2c3d4e5f6" and busy["driver"] == "Mac von Robin"
    assert pc.call("GET", "/aegis/last", token=key)[1]["busy"] >= 2  # Training belegt die Grafikkarte
    pc.call("POST", "/aegis/training/auftrag/a1b2c3d4e5f6/abbrechen", token=key)
    assert wait(pc, key, "a1b2c3d4e5f6")["status"] == "abgebrochen"
    assert pc.call("DELETE", "/aegis/training/auftrag/a1b2c3d4e5f6", token=key)[0] == 200
    assert not pc.rechner.training.job_dir("a1b2c3d4e5f6").exists()


def test_out_of_memory_is_explained(pc, monkeypatch):
    monkeypatch.setenv("AEGIS_FAKE_CUDA_FAIL", "oom")
    key = token(pc)
    pc.rechner.training.tools_status(wait=True)
    pc.call("POST", "/aegis/training/auftrag", spec(), token=key)
    done = wait(pc, key, "a1b2c3d4e5f6")
    assert done["status"] == "fehler" and "Grafikspeicher" in done["error"]


def test_missing_tools_and_bad_input(pc, monkeypatch):
    key = token(pc)
    monkeypatch.setenv("AEGIS_RECHNER_TRAIN_PYTHON", "")
    pc.rechner.training._ready = None
    status, err = pc.call("POST", "/aegis/training/auftrag", spec(), token=key)
    assert status == 409 and "Trainingswerkzeuge" in err["error"]
    assert pc.call("POST", "/aegis/training/auftrag", spec("../../etc"), token=key)[0] == 400
    bad = spec(deploy={"mode": "adapter", "model_name": "Böser Name; rm -rf"})
    assert pc.call("POST", "/aegis/training/auftrag", bad, token=key)[0] == 400


def test_interrupted_training_is_remembered(tmp_path, pc_ollama, fake_tools):
    folder = tmp_path / "pc"
    job_dir = folder / "training" / "auftraege" / "a1b2c3d4e5f6"
    job_dir.mkdir(parents=True)
    (job_dir / "auftrag.json").write_text(json.dumps({"id": "a1b2c3d4e5f6", "name": "X", "status": "laeuft",
                                                      "spec": {}, "result": {}, "progress": {}, "event_count": 40}))
    t = tr.Training(folder, f"http://127.0.0.1:{pc_ollama.port}", lambda: RTX4090)
    job = t.get("a1b2c3d4e5f6", 0)
    assert job["status"] == "unterbrochen" and job["cursor"] == 40


def test_status_page_shows_training(pc):
    pc.rechner.training.tools_status(wait=True)
    status, data = pc.call("GET", "/status", headers={"Host": f"127.0.0.1:{pc.port}"})
    assert status == 200 and data["training"]["tools"]["ready"] and data["training_jobs"] == []
    headers = {"Host": f"127.0.0.1:{pc.port}", "X-Aegis-Rechner": "1"}
    assert pc.call("POST", "/aktion/training-abbrechen", {}, headers={"Host": f"127.0.0.1:{pc.port}"})[0] == 403
    assert pc.call("POST", "/aktion/training-abbrechen", {"id": "a1b2c3d4e5f6"}, headers=headers)[0] == 404


@pytest.mark.skipif(not shutil.which("node"), reason="node fehlt")
def test_status_page_script_is_valid_javascript(tmp_path):
    import re

    from aegis.rechner.page import PAGE

    script = tmp_path / "seite.js"
    script.write_text(re.search(r"<script>(.*)</script>", PAGE, re.S).group(1), encoding="utf-8")
    proc = subprocess.run(["node", "--check", str(script)], capture_output=True, text=True)
    assert proc.returncode == 0, proc.stderr


@pytest.mark.skipif(not os.environ.get("AEGIS_TEST_TORCH_PYTHON"), reason="AEGIS_TEST_TORCH_PYTHON nicht gesetzt")
def test_real_torch_training(tmp_path):
    """Echtes Training mit dem CUDA-Worker auf einem Mini-Llama (auf dem Prozessor, ohne Download) – dasselbe Skript
    läuft im Windows-Workflow."""
    proc = subprocess.run([os.environ["AEGIS_TEST_TORCH_PYTHON"], str(ROOT / "tests" / "torch_smoke.py"),
                           str(tmp_path)], capture_output=True, text=True, timeout=1800)
    assert proc.returncode == 0, proc.stdout[-3000:] + proc.stderr[-3000:]


# --- Ægis verteilt Trainings auf Mac und KI-Rechner ---------------------------------------------------------------
from aegis.agent.tools import TOOLS_BY_NAME  # noqa: E402
from aegis.localai import models as local_models  # noqa: E402
from aegis.localai.service import local_ai  # noqa: E402

from .test_finetune import MAC_36, PI, _ctx, _say, policy_dataset  # noqa: E402
from .test_finetune import FakeOllama as MacOllama  # noqa: E402
from .test_localai import fake, local, mac_hw  # noqa: E402,F401 – Fixtures
from .test_rechner import Routing, pair  # noqa: E402

FAKE_MLX = str(ROOT / "e2e" / "fake_mlx.py")


@pytest.fixture
def wired_pc(local, core, fake, pc, monkeypatch):  # noqa: F811
    core.http_transport = Routing(fake.transport(), {pc.port})
    local_ai(core).forget_nodes()
    core.finetune.remote_poll = 0.02
    monkeypatch.setenv("AEGIS_FAKE_MLX_DELAY", "0.001")
    pair(local, pc, "KI-PC Büro")
    pc.rechner.training.tools_status(wait=True)
    local_ai(core).forget_nodes()
    return local


def drive(core, until, timeout=40.0):
    """Hintergrund-Takt des Feintunings laufen lassen, bis ``until()`` wahr ist."""
    async def go():
        deadline = time.time() + timeout
        while time.time() < deadline:
            core.finetune._last_remote = 0
            core.finetune._remote_cache = None  # im Betrieb: alle paar Sekunden neu
            local_ai(core).forget_nodes()
            await core.finetune.tick()
            if until():
                return
            await asyncio.sleep(0.05)
        raise AssertionError("Zeit abgelaufen")
    import asyncio
    asyncio.run(go())


def status_of(core, job_id):
    return core.db.one("SELECT status, device, error FROM ft_jobs WHERE id = ?", (job_id,))


def test_pi_sends_the_training_to_the_pc(wired_pc, core, pc, pc_ollama):
    client = wired_pc
    core.finetune.hardware_override = PI  # der Pi kann selbst nicht trainieren – der PC schon
    meta = client.get("/api/finetune/meta").json()
    pcdev = next(d for d in meta["devices"] if d["remote"])
    assert pcdev["name"] == "KI-PC Büro" and pcdev["tools"] == "bereit" and pcdev["gpu"] == "NVIDIA GeForce RTX 4090"
    assert meta["plan_on"] == "KI-PC Büro"  # Empfehlungen jetzt für die Grafikkarte des PCs
    dataset = policy_dataset(client)
    plan = client.post("/api/finetune/plan", json={"dataset_id": dataset["id"], "base_model": "gemma2-9b",
                                                   "device": "ki-rechner"}).json()
    assert plan["backend"] == "cuda" and plan["plan_on"] == "KI-PC Büro" and plan["params"]["quantize"] == "4bit"
    assert any("NVIDIA" in n for n in plan["notes"]) and plan["download_gb"] > 18  # unquantisiert von Hugging Face
    job = client.post("/api/finetune/jobs", json={"dataset_id": dataset["id"], "base_model": "llama3.2-3b",
                                                  "preset": "schnell", "name": "IT-Richtlinien", "device": "KI-PC Büro"}
                      ).json()
    assert job["params"]["target"].startswith("rechner:") and job["target_name"] == "KI-PC Büro"
    drive(core, lambda: status_of(core, job["id"])["status"] not in ("wartet", "laeuft"))
    done = client.get(f"/api/finetune/jobs/{job['id']}").json()
    assert done["status"] == "fertig", done["error"]
    assert done["device_name"] == "KI-PC Büro" and done["remote"]
    assert done["result"]["deployed"] and done["result"]["device_name"] == "KI-PC Büro"
    assert done["result"]["eval"]["after"] >= done["result"]["eval"]["before"]
    assert done["progress"]["train"] and done["progress"]["val"] and done["progress"]["iteration"] == done["progress"]["iters"]
    assert "aegis-it-richtlinien:v1" in pc_ollama.fake.models  # das Modell liegt im Ollama des PCs …
    entry = local_models.get(core, "aegis-it-richtlinien:v1")
    assert entry and entry["meta"]["device_name"] == "KI-PC Büro"  # … und Ægis kennt es
    remote = pc.rechner.training.jobs[job["id"]]
    assert remote["driver"] and not (pc.rechner.training.job_dir(job["id"]) / "data").exists()
    # Löschen räumt auf dem PC auf und entfernt das Modell aus Ollama
    client.delete(f"/api/finetune/jobs/{job['id']}")
    assert job["id"] not in pc.rechner.training.jobs and "aegis-it-richtlinien:v1" not in pc_ollama.fake.models


def test_mac_and_pc_train_at_the_same_time(wired_pc, core, pc, monkeypatch):
    client = wired_pc
    monkeypatch.setenv("AEGIS_FAKE_CUDA_DELAY", "0.01")
    ft = core.finetune
    ft.hardware_override = MAC_36
    ft.python_override = FAKE_MLX
    ft.ollama_override = MacOllama()
    client.get("/api/finetune/meta")
    dataset = policy_dataset(client)
    first = client.post("/api/finetune/jobs", json={"dataset_id": dataset["id"], "base_model": "llama3.2-3b",
                                                    "preset": "schnell", "name": "Variante A"}).json()
    second = client.post("/api/finetune/jobs", json={"dataset_id": dataset["id"], "base_model": "llama3.2-1b",
                                                     "preset": "schnell", "name": "Variante B"}).json()
    assert set(first["params"]["fits_on"]) >= {ft.node(), next(d["id"] for d in ft.devices() if d["remote"])}
    seen = set()

    def both():
        rows = {r["id"]: r for r in core.db.q("SELECT id, status, device FROM ft_jobs")}
        if all(r["status"] == "laeuft" for r in rows.values()):
            seen.add("gleichzeitig")
        return all(r["status"] not in ("wartet", "laeuft") for r in rows.values())

    drive(core, both)
    a, b = (client.get(f"/api/finetune/jobs/{j['id']}").json() for j in (first, second))
    assert a["status"] == b["status"] == "fertig", (a["error"], b["error"])
    assert "gleichzeitig" in seen  # beide liefen zur selben Zeit
    assert {a["remote"], b["remote"]} == {True, False}  # einer auf dem PC, einer auf dem Mac


def test_cancel_on_the_pc_and_waiting_for_tools(wired_pc, core, pc, monkeypatch):
    client = wired_pc
    monkeypatch.setenv("AEGIS_FAKE_CUDA_DELAY", "0.05")
    core.finetune.hardware_override = PI
    client.get("/api/finetune/meta")
    dataset = policy_dataset(client)
    job = client.post("/api/finetune/jobs", json={"dataset_id": dataset["id"], "base_model": "mistral-7b",
                                                  "device": "ki-rechner", "preset": "gruendlich"}).json()
    drive(core, lambda: job["id"] in pc.rechner.training.jobs)
    assert pc.rechner.training.current == job["id"]
    client.post(f"/api/finetune/jobs/{job['id']}/cancel")
    drive(core, lambda: pc.rechner.training.jobs[job["id"]]["status"] == "abgebrochen")
    assert status_of(core, job["id"])["status"] == "abgebrochen"
    # Ohne Werkzeuge auf dem PC wartet ein Training dort – mit Hinweis
    monkeypatch.setenv("AEGIS_RECHNER_TRAIN_PYTHON", "")
    pc.rechner.training._ready = (time.time(), {"ready": False, "versions": ""})
    core.finetune._remote_cache = None
    local_ai(core).forget_nodes()
    setups = []
    monkeypatch.setattr(pc.rechner.training, "setup_tools", lambda: setups.append(time.time()) or {"state": "laeuft"})
    client.get("/api/finetune/meta")
    other = client.post("/api/finetune/jobs", json={"dataset_id": dataset["id"], "base_model": "llama3.2-1b",
                                                    "device": "ki-rechner"}).json()
    drive(core, lambda: bool(setups))
    shown = client.get(f"/api/finetune/jobs/{other['id']}").json()
    # Seit 0.42: niemand muss „Einrichten“ drücken – Ægis richtet die Werkzeuge selbst ein, sobald ein Training wartet
    assert shown["status"] == "wartet" and "richtet dort das Training ein" in shown["waiting"]
    assert len(setups) == 1
    core.finetune._last_remote = 0
    drive(core, lambda: True)
    assert len(setups) == 1  # nicht bei jedem Durchlauf erneut


def test_chat_trains_on_the_pc(wired_pc, core, pc):
    core.finetune.hardware_override = MAC_36
    core.finetune.python_override = FAKE_MLX
    ctx = _ctx(core)
    _say(ctx, "Richte auf dem KI-PC das Training ein und trainiere dort.")
    tools = run_tool("finetune_tools", ctx, action="status")
    assert tools["ki_rechner"][0]["name"] == "KI-PC Büro" and tools["ki_rechner"][0]["werkzeuge_bereit"]
    overview = run_tool("finetune_overview", ctx)
    assert any(r["art"].startswith("Ægis KI-Rechner") for r in overview["rechner_mit_training"])
    dataset = policy_dataset(wired_pc)
    plan = run_tool("finetune_train", ctx, action="planen", dataset=dataset["id"], base_model="llama3.2-3b",
                    rechner="KI-PC Büro")
    assert plan["trainiert_auf"] == "KI-PC Büro" and any("NVIDIA" in h for h in plan["hinweise"])
    ask = run_tool("finetune_train", ctx, action="starten", dataset=dataset["id"], base_model="llama3.2-3b",
                   rechner="ki-rechner")
    assert ask["ausgefuehrt"] is False and "der Mac darf zu" in ask["rueckfrage"]
    _say(ctx, "Ja, starte das Training auf dem PC.")
    started = run_tool("finetune_train", ctx, action="starten", dataset=dataset["id"], base_model="llama3.2-3b",
                       rechner="ki-rechner", bestaetigung=True)
    assert started["gestartet"] and started["rechner"] == "KI-PC Büro"


def run_tool(name, ctx, **kwargs):
    import asyncio
    return asyncio.run(TOOLS_BY_NAME[name].handler(ctx, **kwargs))


# --- Dasselbe Modell auf Mac und PC (seit 0.36.0) ---------------------------------------------------------------
def _mac(core):
    ft = core.finetune
    ft.hardware_override = MAC_36
    ft.python_override = FAKE_MLX
    ft.ollama_override = MacOllama()
    ft.spread_every = 0
    return ft


def _copy(core, job_id, key):
    row = core.db.one("SELECT result FROM ft_jobs WHERE id = ?", (job_id,))
    return (json.loads(row["result"] or "{}").get("copies") or {}).get(key) or {}


def _finish(core, job_id):
    drive(core, lambda: status_of(core, job_id)["status"] not in ("wartet", "laeuft"))
    assert status_of(core, job_id)["status"] == "fertig", status_of(core, job_id)["error"]


def test_mac_model_lands_on_the_pc_and_trains_on_there(wired_pc, core, pc, pc_ollama):
    client = wired_pc
    ft = _mac(core)
    client.get("/api/finetune/meta")
    pc_id = next(d["id"] for d in ft.devices() if d["remote"])
    dataset = policy_dataset(client)
    mac_job = client.post("/api/finetune/jobs", json={"dataset_id": dataset["id"], "base_model": "llama3.2-3b",
                                                      "preset": "schnell", "name": "Richtlinien", "device": "mac"}).json()
    ft.spread_every, ft._last_spread = 3600, time.time()  # hold the copy back, it can be done as soon as the training is
    _finish(core, mac_job["id"])
    name = client.get(f"/api/finetune/jobs/{mac_job['id']}").json()["model_name"]
    assert name not in pc_ollama.fake.models
    ft.spread_every = 0
    # Von selbst: dasselbe Modell kommt ins Ollama des PCs (Adapter umgewandelt, Auftrag „import“)
    drive(core, lambda: _copy(core, mac_job["id"], pc_id).get("status") in ("ok", "fehler"))
    assert _copy(core, mac_job["id"], pc_id)["status"] == "ok", _copy(core, mac_job["id"], pc_id)
    assert name in pc_ollama.fake.models
    imported = pc.rechner.training.jobs[mac_job["id"]]
    assert imported["kind"] == "import" and imported["status"] == "fertig"
    shown = client.get(f"/api/finetune/jobs/{mac_job['id']}").json()
    assert shown["copies"] == [{"device": pc_id, "name": "KI-PC Büro", "status": "ok", "error": ""}]
    # … und der PC trainiert genau dieses Modell weiter
    plan = client.post("/api/finetune/plan", json={"dataset_id": dataset["id"], "base_model": "llama3.2-3b",
                                                   "parent_id": mac_job["id"], "device": "KI-PC Büro"}).json()
    assert plan["device"] == pc_id and any("umgewandelt" in n for n in plan["notes"])
    child = client.post("/api/finetune/jobs", json={"dataset_id": dataset["id"], "base_model": "llama3.2-3b",
                                                    "preset": "schnell", "name": "Richtlinien 2", "device": "KI-PC Büro",
                                                    "parent_id": mac_job["id"]}).json()
    _finish(core, child["id"])
    folder = pc.rechner.training.job_dir(child["id"])
    assert (folder / "parent" / "adapter_model.safetensors").exists()
    cfg = json.loads((folder / "adapter" / "adapter_config.json").read_text())
    assert cfg["resumed_from"] == str(folder / "parent")  # mit dem Stand vom Mac weitertrainiert
    assert json.loads((folder / "parent" / "adapter_config.json").read_text())["aegis_portable"]


def test_pc_model_lands_on_the_mac_and_trains_on_there(wired_pc, core, pc, pc_ollama):
    client = wired_pc
    ft = _mac(core)
    client.get("/api/finetune/meta")
    dataset = policy_dataset(client)
    pc_job = client.post("/api/finetune/jobs", json={"dataset_id": dataset["id"], "base_model": "llama3.2-3b",
                                                     "preset": "schnell", "name": "Vom PC", "device": "KI-PC Büro"}).json()
    _finish(core, pc_job["id"])
    name = client.get(f"/api/finetune/jobs/{pc_job['id']}").json()["model_name"]
    drive(core, lambda: _copy(core, pc_job["id"], ft.node()).get("status") in ("ok", "fehler"))
    assert _copy(core, pc_job["id"], ft.node())["status"] == "ok", _copy(core, pc_job["id"], ft.node())
    created = next(c for c in ft.ollama_override.created if c["name"] == name)
    assert created["mode"] == "adapter" and "adapter_model.safetensors" in created["files"]  # im Ollama des Macs
    # Weitertrainieren auf dem Mac: der PEFT-Adapter vom PC wird ins MLX-Format gebracht
    child = client.post("/api/finetune/jobs", json={"dataset_id": dataset["id"], "base_model": "llama3.2-3b",
                                                    "preset": "schnell", "name": "Vom PC 2", "device": "mac",
                                                    "parent_id": pc_job["id"]}).json()
    assert child["params"]["target"] == ft.node()
    _finish(core, child["id"])
    folder = ft.job_dir(child["id"])
    cfg = json.loads((folder / "adapters" / "adapter_config.json").read_text())
    assert cfg["resumed_from"] == str(folder / "parent" / "adapters.safetensors")
    assert json.loads((folder / "parent" / "adapter_config.json").read_text())["aegis_portable"]
    # Abschaltbar: dann bleibt jedes Modell auf dem Rechner, der es trainiert hat
    core.set("finetune_spread", "0")
    before = len(pc.rechner.training.jobs)
    ft._last_spread = 0
    import asyncio
    asyncio.run(ft._spread_models())
    assert len(pc.rechner.training.jobs) == before


# --- Windows: Python-Umgebung ohne uv-Verknüpfung --------------------------------------------------------------------
class _WindowsOs:
    """os für training.py, das „nt“ meldet – pathlib bleibt unberührt (das echte os.name zu ändern bricht Path)."""
    name = "nt"

    def __getattr__(self, attr):
        return getattr(os, attr)


def _setup_with(monkeypatch, tmp_path, windows: bool, env_works=True):
    """_setup mit nachgestellten Befehlen: Wer die Umgebung anlegt, legt ihr python an."""
    if windows:
        monkeypatch.setattr(tr, "os", _WindowsOs())
    training = tr.Training(tmp_path / "rechner", "http://127.0.0.1:1", lambda: RTX4090)
    calls: list[tuple[str, ...]] = []

    def run(*cmd):
        calls.append(cmd)
        if "venv" in cmd:
            training.env_python().parent.mkdir(parents=True, exist_ok=True)
            training.env_python().write_text("")

    def check():
        training._ready = (time.time(), {"ready": True, "versions": "2.7 4.51 0.15", "cuda": True})

    monkeypatch.setattr(training, "_run_tool", run)
    monkeypatch.setattr(training, "_uv", lambda: "uv")
    monkeypatch.setattr(training, "_check", check)
    monkeypatch.setattr(training, "_env_runs", lambda: env_works)
    return training, calls


def test_windows_setup_makes_the_env_without_uv_venv(monkeypatch, tmp_path):
    """Befund auf dem neuen PC (Windows 11): ``uv venv --python 3.12`` legt eine Junction
    ``cpython-3.12-windows-x86_64-none`` an, durch die Windows den KI-Rechner nicht lässt („Der Pfad kann nicht
    durchlaufen werden“). Unter Windows kommt die Umgebung jetzt von ``python -m venv``, Pakete weiter von uv."""
    training, calls = _setup_with(monkeypatch, tmp_path, windows=True)
    training._setup()
    assert training.tools["state"] == "fertig", training.tools
    first = calls[0]
    assert first[1:] == ("-I", "-m", "venv", "--without-pip", str(training.tools_dir / "env"))
    assert Path(first[0]).name.lower() in ("python.exe", Path(sys.executable).name.lower())
    assert not any(c[0] == "uv" and c[1] == "venv" for c in calls)
    assert not any("--python" in c and "3.12" in c for c in calls)
    python = str(training.env_python())
    installs = [c for c in calls if c[:2] == ("uv", "pip")]
    assert len(installs) == 2 and all(c[2:4] == ("install", "--python") and c[4] == python for c in installs)
    assert python.endswith(str(Path("Scripts") / "python.exe"))


def test_other_systems_keep_uv_venv(monkeypatch, tmp_path):
    training, calls = _setup_with(monkeypatch, tmp_path, windows=False)
    training._setup()
    assert calls[0] == ("uv", "venv", "--python", "3.12", "--seed", str(training.tools_dir / "env"))


def test_broken_env_is_made_again(monkeypatch, tmp_path):
    training, calls = _setup_with(monkeypatch, tmp_path, windows=True, env_works=False)
    training.env_python().parent.mkdir(parents=True)
    training.env_python().write_text("kaputt")
    (training.tools_dir / "env" / "alt.txt").write_text("x")
    training._setup()
    assert any("venv" in c for c in calls)
    assert not (training.tools_dir / "env" / "alt.txt").exists()
    assert any("neu angelegt" in line for line in training.tools["lines"])


def test_windows_venv_command_really_makes_an_env(monkeypatch, tmp_path):
    """Der Befehl selbst (Python dieser Tests statt der App): legt ohne pip eine lauffähige Umgebung an."""
    monkeypatch.setattr(tr, "os", _WindowsOs())
    training = tr.Training(tmp_path / "rechner", "http://127.0.0.1:1", lambda: RTX4090)
    cmd = training._venv_command("uv", tmp_path / "env")
    monkeypatch.undo()
    subprocess.run(cmd, check=True, timeout=120)
    python = tmp_path / "env" / "bin" / "python"
    out = subprocess.run([str(python), "-c", "import sys; print(sys.prefix != sys.base_prefix)"], capture_output=True,
                         text=True, check=True)
    assert out.stdout.strip() == "True"


def test_console_python_prefers_python_exe(monkeypatch, tmp_path):
    (tmp_path / "pythonw.exe").write_text("")
    (tmp_path / "python.exe").write_text("")
    monkeypatch.setattr(tr.sys, "executable", str(tmp_path / "pythonw.exe"))
    assert tr._console_python() == str(tmp_path / "python.exe")
    (tmp_path / "python.exe").unlink()
    assert tr._console_python() == str(tmp_path / "pythonw.exe")


def test_tool_env_keeps_the_user_name(monkeypatch, tmp_path):
    """Befund auf dem PC: ohne USERNAME fällt getpass.getuser() unter Windows auf ``import pwd`` zurück, und
    ``import transformers`` scheitert („No module named 'pwd'“) – Einrichten meldete „starten aber nicht“."""
    for key, value in {"USERNAME": "winuser", "USER": "robin", "LOGNAME": "robin", "PROCESSOR_ARCHITECTURE": "AMD64",
                       "NUMBER_OF_PROCESSORS": "16", "GEHEIM_TOKEN": "x"}.items():
        monkeypatch.setenv(key, value)
    training = tr.Training(tmp_path / "rechner", "http://127.0.0.1:1", lambda: RTX4090)
    env = training._env()
    assert env["USERNAME"] == "winuser" and env["USER"] == "robin" and env["LOGNAME"] == "robin"
    assert env["PROCESSOR_ARCHITECTURE"] == "AMD64" and env["NUMBER_OF_PROCESSORS"] == "16"
    assert "GEHEIM_TOKEN" not in env  # weiterhin nur, was die Werkzeuge brauchen
    # getpass.getuser() klappt mit genau dieser Umgebung, ohne pwd zu brauchen
    out = subprocess.run([sys.executable, "-I", "-c", "import sys, getpass; sys.modules['pwd'] = None; "
                          "print(getpass.getuser())"], env={**env, "PATH": os.environ.get("PATH", "")},
                         capture_output=True, text=True, timeout=60)
    assert out.returncode == 0 and out.stdout.strip() == "robin", out.stderr


# --- 4 Bit (QLoRA): Verlust muss einen Gradienten haben --------------------------------------------------------------
class _FakeModel:
    def __init__(self):
        self.calls = []

    def gradient_checkpointing_enable(self, **kwargs):
        self.calls.append(("ckpt", kwargs))

    def enable_input_require_grads(self):
        self.calls.append(("inputs", {}))


class _Param:
    def __init__(self, ndim, dtype):
        self.ndim, self.dtype, self.requires_grad, self.data = ndim, dtype, True, self

    def float(self):
        return "32 Bit"


@pytest.mark.parametrize("quantized", [True, False])
def test_checkpointing_gives_inputs_gradients(quantized):
    """Befund auf dem PC (RTX 5080, peft 0.22): „element 0 of tensors does not require grad“ nur im 4-Bit-Weg."""
    model = _FakeModel()
    model.parameters = lambda: []
    assert cuda_worker.prepare_for_training(model, quantized=quantized, grad_ckpt=True) is model
    assert model.calls == [("ckpt", {"gradient_checkpointing_kwargs": {"use_reentrant": False}}), ("inputs", {})]


def test_4bit_freezes_the_model_and_keeps_big_tables_small():
    """Nur Normschichten gehen auf 32 Bit – peft hob auch Einbettung und Ausgabekopf an (Qwen3 32B: +3 GB)."""
    norm, table, weight = _Param(1, "torch.bfloat16"), _Param(2, "torch.bfloat16"), _Param(2, "torch.uint8")
    model = _FakeModel()
    model.parameters = lambda: [norm, table, weight]
    cuda_worker.prepare_for_training(model, quantized=True, grad_ckpt=False)
    assert model.calls == [] and not any(p.requires_grad for p in (norm, table, weight))
    assert norm.data == "32 Bit" and table.data is table and weight.data is weight


def test_swapped_layers_always_use_reentrant_checkpointing():
    model = _FakeModel()
    model.parameters = lambda: []
    model.aegis_swapper = object()
    cuda_worker.prepare_for_training(model, quantized=True, grad_ckpt=False)
    assert model.calls == [("ckpt", {"gradient_checkpointing_kwargs": {"use_reentrant": True}}), ("inputs", {})]


def test_loss_without_gradient_stops_with_a_clear_message():
    import types
    with pytest.raises(SystemExit, match="kein Gradient"):
        cuda_worker.check_loss(types.SimpleNamespace(requires_grad=False, grad_fn=None))
    cuda_worker.check_loss(types.SimpleNamespace(requires_grad=True, grad_fn=object()))


def test_train_uses_the_shared_preparation():
    """train() bereitet LoRA/DoRA nur über prepare_for_training vor und prüft den Verlust vor dem ersten backward()."""
    import inspect
    source = inspect.getsource(cuda_worker.train)
    setup = inspect.getsource(cuda_worker.setup_model)  # seit 0.55 gemeinsam mit dem Präferenztraining
    assert "setup_model(args, extra, method)" in source and "train_preference" in source
    assert "prepare_for_training(model, quantized, grad_ckpt)" in setup and "prepare_model_for_kbit_training" not in setup
    assert "prepare_model_for_kbit_training" not in source
    assert "gradient_checkpointing_enable()" not in source
    assert source.index("check_loss(loss)") < source.index("loss.backward()")
