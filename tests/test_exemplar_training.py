"""Jedes Exemplar trainiert für sich (2026-11-30).

„Erneut heruntergeladene KI-Modelle, auch wenn es die selben sind, müssen aber unterschiedliche Trainingsdaten haben.“
Bis hierhin gehörten alle Trainings zum Basismodell (z. B. Qwen 3 4B): Jedes neue Exemplar sah dieselben Trainings, und
ein bestimmtes Exemplar ließ sich gar nicht trainieren.

- Im Feintuning lässt sich ein Exemplar aus „Lokale KI“ als Ziel wählen. Das Basismodell kommt vom Exemplar.
- Das Training gehört nur diesem Exemplar; das Ergebnis ersetzt in Ollama das Exemplar (gleiche Kennung, gleicher Name).
- Andere Exemplare desselben Basismodells bleiben frisch und haben keine Trainings.
- Weitertrainieren geht nur mit eigenen Trainings des Exemplars.
- Wird das letzte Training gelöscht, ist das Exemplar wieder frisch (aus dem Basismodell neu angelegt, nicht gelöscht).
"""
from __future__ import annotations

from aegis.db import now
from aegis.localai import models

from .test_finetune import MAC_36, _ctx, _say, run
from .test_finetune_beratung import FAKE_MLX, ProbeOllama


def _setup(admin, core, monkeypatch):
    ft = core.finetune
    base_env = ft._env
    monkeypatch.setattr(ft, "_env", lambda: {**base_env(), "AEGIS_FAKE_MLX_DELAY": "0", "AEGIS_FAKE_ADAPTER_BYTES": "2048"})
    ft.hardware_override = MAC_36
    ft.python_override = FAKE_MLX
    fake = ProbeOllama()
    fake.models += ["vera:3b", "kai:3b"]
    ft.ollama_override = fake
    for name, label in (("vera:3b", "Vera"), ("kai:3b", "Kai")):
        models.register_model(core, name, "kopie", label=label, base="llama3.2:3b",
                              meta={"copy_of": "llama3.2:3b", "copy_of_label": "Llama 3.2 3B"})
    dataset = admin.post("/api/finetune/presets/deutsch-werkzeuge", json={}).json()
    return ft, fake, dataset


def _exemplars(admin) -> dict[str, dict]:
    return {e["name"]: e for e in admin.get("/api/finetune/meta").json()["exemplars"]}


def _train(admin, core, dataset, **body):
    job = admin.post("/api/finetune/jobs", json={"dataset_id": dataset["id"], "base_model": "mistral-7b",
                                                 "overrides": {"iters": 120}, **body})
    assert job.status_code == 200, job.text
    job = job.json()
    core.db.x("UPDATE ft_jobs SET status = 'laeuft', device = ?, started_at = ? WHERE id = ?",
              (core.finetune.node(), now(), job["id"]))
    run(core.finetune._run(job["id"]))
    return admin.get(f"/api/finetune/jobs/{job['id']}").json()


def test_exemplars_are_listed_fresh_without_trainings(admin, core, monkeypatch):
    _setup(admin, core, monkeypatch)
    items = _exemplars(admin)
    assert set(items) == {"vera:3b", "kai:3b"}  # Basismodelle und andere Modelle sind keine Exemplare
    assert items["vera:3b"] | {} == {**items["vera:3b"], "label": "Vera", "base_key": "llama3.2-3b", "trained": False,
                                     "jobs": 0}


def test_training_belongs_only_to_its_exemplar(admin, core, monkeypatch):
    ft, fake, dataset = _setup(admin, core, monkeypatch)
    job = _train(admin, core, dataset, exemplar="vera:3b")
    assert job["status"] == "fertig", job["error"]
    # Basismodell kommt vom Exemplar (nicht das mitgeschickte mistral-7b), Ergebnis ersetzt das Exemplar
    assert job["base_key"] == "llama3.2-3b" and job["model_name"] == "vera:3b"
    assert job["params"]["exemplar"] == "vera:3b" and job["result"]["deployed"]
    assert fake.created[-1]["name"] == "vera:3b" and fake.created[-1]["mode"] in ("adapter", "fused")
    entry = models.get(core, "vera:3b")
    assert entry["label"] == "Vera" and entry["source"] == "kopie" and entry["meta"]["job_id"] == job["id"]
    vera, kai = models.lineage(core, "vera:3b"), models.lineage(core, "kai:3b")
    assert vera["trained"] and vera["origin"] == "llama3.2:3b" and vera["datasets"] == [job["dataset_name"]]
    assert not kai["trained"] and kai["datasets"] == []
    items = _exemplars(admin)
    assert items["vera:3b"]["trained"] and items["vera:3b"]["jobs"] == 1
    assert not items["kai:3b"]["trained"] and items["kai:3b"]["jobs"] == 0
    # Weitertrainieren nur mit eigenen Trainings
    refused = admin.post("/api/finetune/jobs", json={"dataset_id": dataset["id"], "base_model": "llama3.2-3b",
                                                     "exemplar": "kai:3b", "parent_id": job["id"]})
    assert refused.status_code in (400, 422) and "Kai" in refused.json()["detail"]
    follow = admin.post("/api/finetune/jobs", json={"dataset_id": dataset["id"], "base_model": "llama3.2-3b",
                                                    "exemplar": "Vera", "parent_id": job["id"]}).json()
    assert follow["model_name"] == "vera:3b" and follow["params"]["parent_id"] == job["id"]
    # ein geplantes Training macht Kai noch nicht „trainiert“
    planned = admin.post("/api/finetune/jobs", json={"dataset_id": dataset["id"], "base_model": "llama3.2-3b",
                                                     "exemplar": "kai:3b", "name": "Kai-Stil"}).json()
    assert planned["model_name"] == "kai:3b" and not models.lineage(core, "kai:3b")["trained"]


def test_deleting_the_last_training_makes_the_exemplar_fresh_again(admin, core, monkeypatch):
    ft, fake, dataset = _setup(admin, core, monkeypatch)
    job = _train(admin, core, dataset, exemplar="vera:3b")
    result = admin.delete(f"/api/finetune/jobs/{job['id']}").json()
    assert result["deleted"] == job["id"] and "vera:3b" not in fake.deleted  # Exemplar bleibt …
    assert fake.created[-1] == {**fake.created[-1], "name": "vera:3b", "base": "llama3.2:3b", "mode": "copy"}
    assert not models.lineage(core, "vera:3b")["trained"]  # … und ist wieder frisch
    assert models.display(core, "vera:3b") == "Vera"


def test_only_exemplars_can_be_targets(admin, core, monkeypatch):
    _, _, dataset = _setup(admin, core, monkeypatch)
    for name in ("llama3.2:3b", "gibts-nicht:1b"):
        response = admin.post("/api/finetune/jobs", json={"dataset_id": dataset["id"], "base_model": "llama3.2-3b",
                                                          "exemplar": name})
        assert response.status_code in (400, 422) and "kein eigenes Exemplar" in response.json()["detail"]


def test_chat_plans_and_starts_training_for_an_exemplar(admin, core, monkeypatch):
    _, _, dataset = _setup(admin, core, monkeypatch)
    from aegis.agent.tools import TOOLS_BY_NAME

    ctx = _ctx(core)
    handler = TOOLS_BY_NAME["finetune_train"].handler
    plan = run(handler(ctx, action="planen", dataset=dataset["id"], exemplar="Vera"))
    assert plan["exemplar"] == "Vera" and plan["basismodell"] == "Llama 3.2 3B" and "nur zu „Vera“" in plan["hinweis_exemplar"]
    _say(ctx, "Trainier Vera mit dem Datensatz")
    asked = run(handler(ctx, action="starten", dataset=dataset["id"], exemplar="Vera"))
    assert asked["ausgefuehrt"] is False and "für „Vera“" in asked["rueckfrage"]
    _say(ctx, "Ja")
    started = run(handler(ctx, action="starten", dataset=dataset["id"], exemplar="Vera", bestaetigung=True))
    assert started["gestartet"]
    job = core.db.one("SELECT model_name, params FROM ft_jobs ORDER BY created_at DESC LIMIT 1")
    assert job["model_name"] == "vera:3b" and '"exemplar": "vera:3b"' in job["params"]
    wrong = run(handler(ctx, action="planen", dataset=dataset["id"], exemplar="Gibts"))
    assert "kein eigenes Exemplar" in wrong["fehler"] and set(wrong["exemplare"]) == {"Vera", "Kai"}
