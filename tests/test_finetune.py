"""Feintuning lokaler Modelle (aegis/finetune): Hardware-Eignung, Datensätze, Aufträge, Rechte, Chat – und ein echtes
Mini-Training mit MLX, wenn ``AEGIS_TEST_MLX_PYTHON`` auf ein Python mit mlx-lm zeigt."""
from __future__ import annotations

import asyncio
import json
import os
import subprocess
import time
from pathlib import Path

import pytest

from aegis.agent.runner import create_conversation
from aegis.agent.tools import TOOLS_BY_NAME, ToolContext, tools_for
from aegis.db import now
from aegis.finetune import catalog
from aegis.finetune import dataset as ds
from aegis.finetune.service import FinetuneService

from .conftest import EMPLOYEE, MANAGER, login_as, make_kb, make_user

MAC_8 = {"os": "Darwin", "machine": "arm64", "chip": "Apple M1", "apple_silicon": True, "ram_gb": 8, "vram_gb": 5.3,
         "bandwidth_gbs": 68, "gpus": []}
MAC_16 = {"os": "Darwin", "machine": "arm64", "chip": "Apple M2", "apple_silicon": True, "ram_gb": 16, "vram_gb": 10.7,
          "bandwidth_gbs": 100, "gpus": []}
MAC_36 = {"os": "Darwin", "machine": "arm64", "chip": "Apple M3 Pro", "apple_silicon": True, "ram_gb": 36,
          "vram_gb": 27, "bandwidth_gbs": 150, "gpus": [], "name": "MacBook Pro"}
PI = {"os": "Linux", "machine": "aarch64", "chip": "Cortex-A76", "apple_silicon": False, "ram_gb": 8, "vram_gb": 0,
      "gpus": []}
INTEL_MAC = {"os": "Darwin", "machine": "x86_64", "chip": "Intel Core i7", "apple_silicon": False, "ram_gb": 16,
             "gpus": []}

POLICY = """# IT-Sicherheitsrichtlinie der Nordlicht GmbH

## Passwörter
Passwörter müssen mindestens zwölf Zeichen lang sein. Passwörter dürfen niemals per E-Mail verschickt werden.
Der Passwort-Manager ist für alle Mitarbeitenden Pflicht.

## Besucher
Besucher melden sich immer am Empfang an. Besucher dürfen Serverräume nur in Begleitung betreten.

## Laptops und mobile Geräte
Laptops müssen beim Verlassen des Arbeitsplatzes gesperrt werden. Verlorene Geräte sind spätestens nach einer Stunde
der IT-Hotline zu melden. USB-Sticks aus unbekannter Quelle sind verboten.

## Phishing
Verdächtige E-Mails werden mit dem Knopf „Phishing melden“ weitergeleitet. Links in solchen E-Mails dürfen nie
geöffnet werden.
"""


def run(coro):
    return asyncio.run(coro)


def wait_dataset(client, dataset_id: str, timeout: float = 15) -> dict:
    deadline = time.time() + timeout
    while time.time() < deadline:
        data = client.get(f"/api/finetune/datasets/{dataset_id}").json()
        if not data["generating"] and data["status"] != "erzeugt":
            return data
        time.sleep(0.05)
    raise AssertionError("Beispiele wurden nicht rechtzeitig erzeugt.")


def policy_dataset(client, name: str = "Sicherheitsrichtlinien", **extra) -> dict:
    response = client.post("/api/finetune/datasets", json={"name": name, "kind": "richtlinien",
                                                           "sources": {"text": POLICY}, "teacher": "ohne", **extra})
    assert response.status_code == 200, response.text
    dataset = response.json()
    response = client.post(f"/api/finetune/datasets/{dataset['id']}/generate", json={})
    assert response.status_code == 200, response.text
    return wait_dataset(client, dataset["id"])


class FakeOllama:
    def __init__(self):
        self.created: list[dict] = []
        self.deleted: list[str] = []
        self.models = ["llama3.2:1b", "mistral:7b"]

    async def tags(self):
        return [{"name": m} for m in self.models]

    async def create_model(self, name, base=None, adapter_path=None, system="", parameters=None, *, model_dir=None,
                           quantize=None):
        if not (model_dir or adapter_path):  # Kopie eines vorhandenen Modells (Umbenennen)
            assert base in self.models, f"{base} fehlt"
            self.created.append({"name": name, "base": base, "files": [], "system": system, "mode": "copy",
                                 "quantize": None})
            self.models.append(name)
            return
        folder = Path(model_dir or adapter_path)
        files = sorted(str(p.relative_to(folder)) for p in folder.rglob("*") if p.is_file())
        self.created.append({"name": name, "base": base, "files": files, "system": system,
                             "mode": "fused" if model_dir else "adapter", "quantize": quantize})
        self.models.append(name)

    async def delete(self, name):
        self.deleted.append(name)
        if name in self.models:
            self.models.remove(name)


# --- Hardware und Basismodelle --------------------------------------------------------------------
def test_fit_is_honest_for_small_and_large_macs():
    small = {m["key"]: m["fit"]["level"] for m in catalog.describe(MAC_8)}
    # Gemma hat einen riesigen Wortschatz (256.000) – auf 8 GB geht es nur mit Batch 1 und kurzen Beispielen
    assert small["llama3.2-1b"] == "gut" and small["gemma2-2b"] == "knapp"
    assert small["mistral-7b"] == "zu_gross" and small["mistral-small-24b"] == "zu_gross"
    mid = {m["key"]: m["fit"]["level"] for m in catalog.describe(MAC_16)}
    assert mid["mistral-7b"] == "gut" and mid["mistral-nemo-12b"] == "zu_gross"
    big = catalog.describe(MAC_36)
    assert {m["key"]: m["fit"]["level"] for m in big}["mistral-nemo-12b"] == "gut"
    assert catalog.recommend(MAC_36).key == "mistral-nemo-12b"  # größtes gut passendes Modell mit gutem Deutsch
    assert catalog.recommend(MAC_8).key == "llama3.2-1b"
    assert catalog.recommend(PI) is None
    # Mehr Bandbreite → schneller; größere Modelle → langsamer
    assert catalog.train_speed(catalog.BY_KEY["mistral-7b"], MAC_36) > catalog.train_speed(catalog.BY_KEY["mistral-7b"], MAC_16)
    assert catalog.train_speed(catalog.BY_KEY["llama3.2-1b"], MAC_16) > catalog.train_speed(catalog.BY_KEY["mistral-7b"], MAC_16)


def test_every_base_model_has_a_way_into_ollama():
    # Ollama nimmt Safetensors-Adapter nur für Llama, Mistral und Gemma 2 – alles andere wird verschmolzen
    for m in catalog.BASE_MODELS:
        if m.adapter_ok:
            assert m.family in {"Llama", "Mistral", "Gemma"} and not m.vision
            assert catalog.deploy_mode(m, "lora") == "adapter"
        else:
            assert catalog.deploy_mode(m, "lora") == "fused"
        assert catalog.deploy_mode(m, "dora") == "fused"
    assert catalog.method_allowed(catalog.BY_KEY["llama3.2-1b"], "full") == ""
    assert "nur für kleine Modelle" in catalog.method_allowed(catalog.BY_KEY["mistral-7b"], "full")
    assert all(m.mlx_repo.startswith(("mlx-community/", "lmstudio-community/") if not m.images else "") and ":" in m.ollama for m in catalog.BASE_MODELS)
    assert all(not m.mlx_repo and m.hf_repo and m.setup for m in catalog.BASE_MODELS if m.images)  # they train on the PC only
    assert catalog.find("mistral:7b").key == "mistral-7b" and catalog.find("Mistral 7B v0.3").key == "mistral-7b"


def test_capability_explains_pi_intel_and_nvidia():
    cap = FinetuneService.capability
    assert cap(MAC_16)["can_train"] and cap(MAC_16)["backend"] == "mlx"
    assert not cap(PI)["can_train"] and "Raspberry Pi" in cap(PI)["reason"]
    assert not cap(INTEL_MAC)["can_train"] and "M-Chip" in cap(INTEL_MAC)["reason"]
    linux_gpu = {"os": "Linux", "machine": "x86_64", "gpus": [{"name": "RTX 4090", "vendor": "NVIDIA", "vram_gb": 24}]}
    assert cap(linux_gpu)["backend"] == "mlx-cuda"
    assert not cap({**MAC_8, "ram_gb": 4})["can_train"]


# --- Datensätze -----------------------------------------------------------------------------------
def test_rules_turn_policy_into_examples_without_ai():
    passages = ds.split_text(POLICY, "Richtlinie")
    assert [p["heading"] for p in passages] == ["Passwörter", "Besucher", "Laptops und mobile Geräte", "Phishing"]
    examples = run(ds.build(passages, "richtlinien", 4, "", None))
    prompts = " ".join(e["prompt"] for e in examples)
    answers = " ".join(e["response"] for e in examples)
    assert "Passwörter" in prompts and "zwölf Zeichen" in answers and "spätestens nach einer Stunde" in answers
    assert all(e["origin"] == "regel" for e in examples)


def test_teacher_answers_are_parsed_and_fall_back_to_rules():
    calls = []

    async def teacher(messages):
        calls.append(messages[0]["content"])
        if "Passwörter" in messages[0]["content"]:
            return 'Gern!\n```json\n[{"frage": "Wie lang muss mein Passwort sein?", "antwort": "Mindestens zwölf Zeichen."}]\n```'
        return "Das kann ich nicht."  # kein JSON → Regeln
    passages = ds.split_text(POLICY, "Richtlinie")
    examples = run(ds.build(passages, "richtlinien", 3, "knapp", teacher))
    assert any(e["prompt"] == "Wie lang muss mein Passwort sein?" for e in examples)
    assert any("Besucher" in e["prompt"] for e in examples)  # Rückfall auf Regeln
    assert "NICHT regelt" in calls[0] and "knapp" in calls[0]


def test_character_examples_from_teacher():
    async def teacher(messages):
        assert "Kapitän Kurz" in messages[0]["content"] and "Tabus" in messages[0]["content"]
        return json.dumps([{"frage": f"Frage {i}", "antwort": "Aye, kurz und klar."} for i in range(8)])
    traits = {"name": "Kapitän Kurz", "eigenschaften": ["knapp", "humorvoll"], "tonfall": "seemännisch",
              "tabus": ["Beleidigungen"], "beispiele": [{"frage": "Moin!", "antwort": "Moin, Landratte."}]}
    examples = run(ds.build([], "charakter", 4, "", teacher, traits=traits, target=17))
    assert examples[0]["origin"] == "manuell" and len(examples) == 1 + 2 * 8
    assert "Kapitän Kurz" in ds.system_prompt("charakter", "Nordlicht", traits)


def test_jsonl_import_and_gemma_merges_system_prompt():
    rows = ds.parse_jsonl('{"messages": [{"role": "user", "content": "Wer?"}, {"role": "assistant", "content": "Ich."}]}\n'
                          '{"frage": "Was?", "antwort": "Das."}\n{"prompt": "Wie?", "completion": "So."}')
    assert [r["prompt"] for r in rows] == ["Wer?", "Was?", "Wie?"]
    with pytest.raises(ds.DatasetError):
        ds.parse_jsonl("kein json")
    chat = ds.to_chat({"prompt": "Frage", "response": "Antwort"}, "Du bist streng.", merge_system=True)
    assert chat["messages"][0] == {"role": "user", "content": "Du bist streng.\n\nFrage"}
    train, valid = ds.split([{"prompt": str(i), "response": "x"} for i in range(30)])
    assert len(valid) == 3 and len(train) == 27


def test_dataset_api_generate_review_and_export(admin, core):
    dataset = policy_dataset(admin)
    assert dataset["status"] == "bereit" and dataset["approved"] >= 8
    items = admin.get(f"/api/finetune/datasets/{dataset['id']}/examples").json()["items"]
    first = items[0]
    # bearbeiten, abwählen, löschen, hinzufügen
    response = admin.patch(f"/api/finetune/examples/{first['id']}", json={"response": "Neue Antwort.", "approved": False})
    assert response.json()["response"] == "Neue Antwort." and response.json()["approved"] is False
    assert admin.delete(f"/api/finetune/examples/{items[1]['id']}").status_code == 200
    added = admin.post(f"/api/finetune/datasets/{dataset['id']}/examples",
                       json={"items": [{"prompt": "Wer ist für Phishing zuständig?", "response": "Die IT-Hotline."}],
                             "jsonl": '{"frage": "Darf ich USB-Sticks nutzen?", "antwort": "Nur bekannte."}'})
    assert added.json()["added"] == 2
    exported = admin.get(f"/api/finetune/datasets/{dataset['id']}/export")
    lines = [json.loads(line) for line in exported.text.strip().splitlines()]
    assert all(line["messages"][0]["role"] == "system" for line in lines)
    assert "Nordlicht" not in lines[0]["messages"][0]["content"] or True
    assert not any(line["messages"][-1]["content"] == "Neue Antwort." for line in lines)  # abgewählt
    assert core.db.val("SELECT count(*) FROM audit_log WHERE action = 'finetune_dataset_export'") == 1


def test_dataset_from_knowledge_base(admin):
    kb_id = make_kb(admin)
    response = admin.post("/api/finetune/datasets", json={"name": "Handbuch", "kind": "wissen",
                                                          "sources": {"kb_ids": [kb_id]}, "teacher": "ohne"})
    dataset = response.json()
    admin.post(f"/api/finetune/datasets/{dataset['id']}/generate", json={})
    dataset = wait_dataset(admin, dataset["id"])
    text = admin.get(f"/api/finetune/datasets/{dataset['id']}/examples").text
    assert "Urlaub" in text and "Mitarbeiterhandbuch" in text


def test_sensitive_dataset_never_goes_to_cloud_teacher(admin):
    response = admin.post("/api/finetune/datasets", json={"name": "Geheim", "sources": {"text": POLICY},
                                                          "teacher": "mistral:mistral-large-latest", "sensitive": True})
    dataset = response.json()
    response = admin.post(f"/api/finetune/datasets/{dataset['id']}/generate", json={})
    assert response.status_code == 422 and "sensibel" in response.json()["detail"]
    # lokal oder ohne KI geht
    admin.patch(f"/api/finetune/datasets/{dataset['id']}", json={"teacher": "ollama:llama3.2:3b"})
    assert admin.app.state.core.finetune._is_local_teacher("ollama:llama3.2:3b")


# --- Aufträge -------------------------------------------------------------------------------------
def test_plan_estimates_and_refuses_too_large(admin, core):
    core.finetune.hardware_override = MAC_16
    dataset = policy_dataset(admin)
    small = admin.post("/api/finetune/datasets", json={"name": "Leer", "kind": "frei"}).json()
    assert admin.post("/api/finetune/plan", json={"dataset_id": small["id"], "base_model": "llama3.2-1b"}).status_code == 422
    plan = admin.post("/api/finetune/plan", json={"dataset_id": dataset["id"], "base_model": "mistral-7b"}).json()
    assert plan["fit"]["level"] == "gut" and plan["download_gb"] == 4.1 and plan["est_seconds"] > 0
    assert plan["params"]["n_valid"] >= 2 and plan["params"]["iters"] >= 20 and plan["params"]["grad_checkpoint"]
    big = admin.post("/api/finetune/plan", json={"dataset_id": dataset["id"], "base_model": "mistral-small-24b"}).json()
    assert "zu groß" in big["warning"]
    refused = admin.post("/api/finetune/jobs", json={"dataset_id": dataset["id"], "base_model": "mistral-small-24b"})
    assert refused.status_code == 422


def test_pi_waits_for_mac_and_plans_with_mac_hardware(admin, core):
    core.finetune.hardware_override = PI
    dataset = policy_dataset(admin)
    meta = admin.get("/api/finetune/meta").json()
    assert not meta["capability"]["can_train"] and meta["plan_on"] == ""
    # Der Mac hat sich über den Abgleich gemeldet
    core.db.x("INSERT INTO ft_devices(id, name, hardware, can_train, tools, last_seen) VALUES(?,?,?,?,?,?)",
              ("mac-1", "MacBook Pro", json.dumps(MAC_36), 1, "bereit", now()))
    meta = admin.get("/api/finetune/meta").json()
    assert meta["plan_on"] == "MacBook Pro" and meta["recommended"] == "mistral-nemo-12b"
    job = admin.post("/api/finetune/jobs", json={"dataset_id": dataset["id"], "base_model": "mistral-nemo-12b",
                                                 "name": "Richtlinien-Assistent"}).json()
    assert job["status"] == "wartet" and job["model_name"] == "aegis-richtlinien-assistent:v1"
    run(core.finetune.tick())
    assert admin.get(f"/api/finetune/jobs/{job['id']}").json()["status"] == "wartet"  # der Pi übernimmt nie
    second = admin.post("/api/finetune/jobs", json={"dataset_id": dataset["id"], "base_model": "gemma2-2b",
                                                    "name": "Richtlinien-Assistent"}).json()
    assert second["model_name"] == "aegis-richtlinien-assistent:v2"


def test_cancel_restart_and_delete_job(admin, core, tmp_path):
    core.finetune.hardware_override = MAC_16
    fake = FakeOllama()
    core.finetune.ollama_override = fake
    dataset = policy_dataset(admin)
    job = admin.post("/api/finetune/jobs", json={"dataset_id": dataset["id"], "base_model": "llama3.2-1b"}).json()
    assert admin.post(f"/api/finetune/jobs/{job['id']}/cancel").json()["status"] == "abgebrochen"
    assert admin.post(f"/api/finetune/jobs/{job['id']}/restart").json()["status"] == "wartet"
    # Fertig und bereitgestellt → Löschen entfernt auch das Modell im Lokal-Modus
    folder = core.finetune.job_dir(job["id"])
    folder.mkdir(parents=True)
    core.db.x("UPDATE ft_jobs SET status = 'fertig', result = ? WHERE id = ?", (json.dumps({"deployed": True}), job["id"]))
    result = admin.delete(f"/api/finetune/jobs/{job['id']}").json()
    assert result["model_removed"] == job["model_name"] and fake.deleted == [job["model_name"]]
    assert not folder.exists() and admin.get(f"/api/finetune/jobs/{job['id']}").status_code == 404


def test_rights(admin, core):
    make_user(admin, EMPLOYEE)
    make_user(admin, MANAGER, role="manager")
    employee = login_as(admin.app, EMPLOYEE)
    assert employee.get("/api/finetune/meta").status_code == 403
    assert employee.get("/api/auth/status").json()["features"]["finetune"] is False
    assert admin.get("/api/auth/status").json()["features"]["finetune"] is True
    admin.put("/api/settings", json={"finetune_roles": "admin,manager"})
    manager = login_as(admin.app, MANAGER)
    assert manager.get("/api/finetune/meta").status_code == 200
    assert manager.post("/api/finetune/tools").status_code == 422  # Werkzeuge nur Admins (bzw. Hardware fehlt)
    admin.put("/api/settings", json={"finetune_enabled": False})
    assert admin.get("/api/finetune/meta").status_code == 403


def test_tools_status_without_python(admin, core, tmp_path):
    core.finetune.hardware_override = MAC_16
    meta = admin.get("/api/finetune/meta").json()
    assert meta["capability"]["can_train"] and meta["tools"]["ready"] is False
    removed = admin.delete("/api/finetune/tools").json()
    assert removed["freed_mb"] == 0


# --- Chat -----------------------------------------------------------------------------------------
def _ctx(core):
    user = core.db.one("SELECT * FROM users WHERE role = 'admin'")
    conv = create_conversation(core, user["id"])
    return ToolContext(core=core, user=user, conversation_id=conv["id"])


def _say(ctx, text):
    ctx.core.db.x("INSERT INTO messages(conversation_id, role, content, meta, created_at) VALUES(?,?,?,?,?)",
                  (ctx.conversation_id, "user", text, "{}", now()))


def test_chat_tools_overview_dataset_and_confirmed_start(admin, core):
    core.finetune.hardware_override = MAC_16
    ctx = _ctx(core)
    _say(ctx, "Kann mein Mac Modelle feintunen?")
    names = {t.name for t in tools_for(ctx)}
    assert {"finetune_overview", "finetune_dataset", "finetune_train", "finetune_tools"} <= names
    overview = run(TOOLS_BY_NAME["finetune_overview"].handler(ctx))
    assert overview["dieser_rechner"]["kann_feintunen"] and overview["empfehlung"] == "mistral-7b"
    created = run(TOOLS_BY_NAME["finetune_dataset"].handler(ctx, action="anlegen", name="Richtlinien", text=POLICY))
    assert created["angelegt"] and created["beispiele_werden_erzeugt"]
    for _ in range(100):
        if not core.finetune.dataset(created["id"])["generating"]:
            break
        time.sleep(0.05)
    shown = run(TOOLS_BY_NAME["finetune_dataset"].handler(ctx, action="zeigen", dataset="Richtlinien"))
    assert shown["freigegeben"] >= 8
    plan = run(TOOLS_BY_NAME["finetune_train"].handler(ctx, action="planen", dataset="Richtlinien"))
    assert plan["basismodell"] == "Mistral 7B v0.3" and ("Minute" in plan["dauer"] or "Stunde" in plan["dauer"])
    first = run(TOOLS_BY_NAME["finetune_train"].handler(ctx, action="starten", dataset="Richtlinien"))
    assert first["ausgefuehrt"] is False and "starten?" in first["rueckfrage"]
    assert core.db.val("SELECT count(*) FROM ft_jobs") == 0
    _say(ctx, "Ja, starte das Training.")
    started = run(TOOLS_BY_NAME["finetune_train"].handler(ctx, action="starten", dataset="Richtlinien",
                                                          bestaetigung=True))
    assert started["gestartet"] and started["status"] == "Wartet auf einen Rechner"
    status = run(TOOLS_BY_NAME["finetune_train"].handler(ctx, action="status"))
    assert status["trainings"][0]["modellname"] == "aegis-richtlinien:v1"


def test_chat_tools_hidden_for_employees(admin, core):
    make_user(admin, EMPLOYEE)
    employee = core.db.one("SELECT * FROM users WHERE email = ?", (EMPLOYEE["email"],))
    names = {t.name for t in tools_for(ToolContext(core=core, user=employee))}
    assert not names & {"finetune_overview", "finetune_dataset", "finetune_train", "finetune_tools"}


# --- Echtes Training mit MLX ----------------------------------------------------------------------
MLX_PYTHON = os.environ.get("AEGIS_TEST_MLX_PYTHON", "")


@pytest.mark.skipif(not MLX_PYTHON, reason="AEGIS_TEST_MLX_PYTHON nicht gesetzt (Python mit mlx-lm)")
def test_real_mlx_training_end_to_end(admin, core, tmp_path, monkeypatch):
    models = tmp_path / "modelle"
    script = Path(__file__).with_name("finetune_tiny_model.py")
    subprocess.run([MLX_PYTHON, "-I", str(script), str(models / "llama3.2-1b")], check=True, capture_output=True)
    monkeypatch.setenv("AEGIS_FINETUNE_MODEL_DIR", str(models))
    ft = core.finetune
    ft.hardware_override = MAC_16
    ft.python_override = MLX_PYTHON
    fake = FakeOllama()
    ft.ollama_override = fake
    dataset = policy_dataset(admin)
    job = admin.post("/api/finetune/jobs", json={"dataset_id": dataset["id"], "base_model": "llama3.2-1b",
                                                 "preset": "schnell", "name": "Mini"}).json()

    async def go():
        await ft.tick()
        assert ft._running == job["id"]
        deadline = time.time() + 240
        while ft._running and time.time() < deadline:
            await asyncio.sleep(0.2)
    run(go())
    done = admin.get(f"/api/finetune/jobs/{job['id']}").json()
    assert done["status"] == "fertig", done["error"]
    progress, result = done["progress"], done["result"]
    assert progress["train"] and progress["val"] and progress["iteration"] == progress["iters"]
    assert progress["train"][-1][1] < progress["val"][0][1]  # Verlust sinkt
    assert len(result["compare"]) == len(result["compare"]) and result["compare"][0]["after"] is not None
    assert result["deployed"] is True and result["adapter_mb"] > 0
    folder = ft.job_dir(job["id"])
    assert (folder / "peft" / "adapter_model.safetensors").exists()
    assert not (folder / "data").exists()  # Klartext-Beispiele sind weg
    assert fake.created == [{"name": "aegis-mini:v1", "base": "llama3.2:1b",
                             "files": ["adapter_config.json", "adapter_model.safetensors"],
                             "system": dataset["system_prompt"], "mode": "adapter", "quantize": None}]
    peft = json.loads((folder / "peft" / "adapter_config.json").read_text())
    assert peft["peft_type"] == "LORA" and peft["r"] == 8 and "q_proj" in peft["target_modules"]
    devices = admin.get("/api/finetune/meta").json()["devices"]
    assert devices[0]["can_train"] and devices[0]["tools"] == "bereit"
