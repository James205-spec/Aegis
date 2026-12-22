"""Neues Exemplar frisch ohne Training (2026-11-30).

„Erneut heruntergeladene KI-Modelle, auch wenn es die selben sind, müssen aber unterschiedliche Trainingsdaten haben.
Ich kopiere aktuell immer das selbe Modell, obwohl ich ein ganz neues haben will, um von vorne anzufangen.“

- „Noch ein Exemplar“ von einem feingetunten Modell (oder einer Kopie davon) legt standardmäßig ein FRISCHES Exemplar
  aus dem unberührten Basismodell an – ohne Adapter, ohne Trainingsdaten.
- Liegt das Basismodell nicht mehr auf dem Rechner, nimmt Ægis ein anderes untrainiertes Exemplar (dieselben Dateien)
  oder lädt das Basismodell frisch.
- Mit Training kopieren geht nur auf ausdrücklichen Wunsch (``with_training`` / ``mit_training``).
- Das Modell-Routing sieht beim frischen Exemplar keine fremden Trainingsdaten.
"""
from __future__ import annotations

import asyncio

from aegis.agent.runner import create_conversation
from aegis.agent.tools import TOOLS_BY_NAME, ToolContext
from aegis.db import now
from aegis.localai import models, routing

from .test_localai import fake, local, mac_hw, wait_download  # noqa: F401 – Fixtures
from .test_lokal_exemplare import installed


def run(coro):
    return asyncio.run(coro)


def trained_model(core, fake, name="aegis-vera:v1", base="llama3.2:3b", dataset="Vera – OSINT"):
    """So hinterlässt das Feintuning ein fertiges Modell: Ollama-Modell, Registereintrag, Training und Datensatz."""
    fake.models[name] = fake.models.get(base, 2 * 10 ** 9)
    core.db.x("INSERT INTO ft_datasets(id, name, created_at, updated_at) VALUES(?,?,?,?)",
              (f"ds-{name}", dataset, now(), now()))
    core.db.x("INSERT INTO ft_jobs(id, dataset_id, name, base_key, status, model_name, created_at) "
              "VALUES(?,?,?,?,?,?,?)", (f"job-{name}", f"ds-{name}", "Vera", "llama3.2-3b", "fertig", name, now()))
    models.register_model(core, name, "feintuning", label="Vera", base=base,
                          meta={"job_id": f"job-{name}", "base": "llama3.2-3b", "method": "lora"})
    return name


# --- Herkunft --------------------------------------------------------------------------------------------------
def test_lineage_knows_trained_models_and_their_clean_base(core, fake):
    name = trained_model(core, fake)
    info = models.lineage(core, name)
    assert info["trained"] and info["origin"] == "llama3.2:3b" and info["datasets"] == ["Vera – OSINT"]
    # eine Kopie des trainierten Modells ist ebenfalls trainiert
    models.register_model(core, "vera-kopie:v1", "kopie", label="Vera 2", base=name, meta={"copy_of": name})
    assert models.lineage(core, "vera-kopie:v1")["trained"]
    # Katalogmodell und frisches Exemplar sind es nicht
    models.register_model(core, "kai:3b", "kopie", label="Kai", base="llama3.2:3b", meta={"copy_of": "llama3.2:3b"})
    assert {"trained": False, "origin": "llama3.2:3b", "chain": ["kai:3b", "llama3.2:3b"],
            "datasets": []}.items() <= models.lineage(core, "kai:3b").items()
    assert not models.lineage(core, "llama3.2:3b")["trained"]
    # ohne Registereintrag reicht der Trainingsauftrag (z. B. Stand von einem anderen Gerät)
    core.db.x("INSERT INTO ft_jobs(id, name, base_key, status, model_name, created_at) VALUES(?,?,?,?,?,?)",
              ("job-x", "X", "llama3.2-3b", "fertig", "aegis-x:v1", now()))
    assert models.lineage(core, "aegis-x:v1")["trained"] and models.lineage(core, "aegis-x:v1")["origin"] == "llama3.2:3b"


# --- Frisch ist Standard -------------------------------------------------------------------------------------------
def test_copy_of_a_trained_model_starts_fresh_from_the_base(local, core, fake):
    name = trained_model(core, fake)
    result = local.post("/api/lokal/kopie", json={"model": name, "label": "Neu-Vera"}).json()
    assert result["fresh"] and result["model"] == "neu-vera:3b" and result["copy_of"] == "llama3.2:3b"
    assert fake.created[-1]["from"] == "llama3.2:3b"  # aus dem unberührten Basismodell, nicht aus dem Training
    assert not [r for r in fake.requests if r[1] == "/api/pull"]  # Basismodell lag schon da: kein Download
    item = installed(local)["neu-vera:3b"]
    assert item["trained"] is False and item["datasets"] == [] and item["copy_of"] == "llama3.2:3b"
    assert item["fresh_from_label"] == "Vera" and item["source"] == "kopie"
    assert installed(local)[name]["trained"] and installed(local)[name]["datasets"] == ["Vera – OSINT"]
    # das Routing sieht beim frischen Exemplar keine Trainingsdaten von Vera
    assert routing.build_profile(core, "neu-vera:3b").datasets == []
    assert routing.build_profile(core, name).datasets
    assert "frisch ohne Training" in core.db.val("SELECT detail FROM audit_log WHERE action = 'lokal_kopie' "
                                                 "ORDER BY id DESC LIMIT 1")


def test_copy_with_training_only_on_request(local, core, fake):
    name = trained_model(core, fake)
    result = local.post("/api/lokal/kopie", json={"model": name, "label": "Vera-Zwilling", "with_training": True}).json()
    assert not result["fresh"] and result["with_training"] and result["datasets"] == ["Vera – OSINT"]
    assert fake.created[-1]["from"] == name
    item = installed(local)[result["model"]]
    assert item["trained"] and item["copy_of"] == name
    assert routing.build_profile(core, result["model"]).datasets  # erbt die Trainingsdaten – sie stecken ja drin


def test_untrained_models_copy_as_before(local, fake):
    result = local.post("/api/lokal/kopie", json={"model": "llama3.2:3b", "label": "Kai"}).json()
    assert not result["fresh"] and not result["with_training"] and fake.created[-1]["from"] == "llama3.2:3b"


def test_fresh_copy_uses_an_untrained_sibling_when_the_base_is_gone(local, core, fake):
    name = trained_model(core, fake)
    local.post("/api/lokal/kopie", json={"model": "llama3.2:3b", "label": "Kai"})
    del fake.models["llama3.2:3b"]  # das Original ist weg, nur „Kai“ (frisch) und Vera (trainiert) liegen da
    result = local.post("/api/lokal/kopie", json={"model": name, "label": "Lea"}).json()
    assert result["fresh"] and fake.created[-1]["from"] == "kai:3b" and not result["downloading"]


def test_fresh_copy_downloads_the_base_when_nothing_clean_is_left(local, core, fake):
    name = trained_model(core, fake)
    del fake.models["llama3.2:3b"]
    result = local.post("/api/lokal/kopie", json={"model": name, "label": "Mia"}).json()
    assert result["fresh"] and result["downloading"] == ["Dieser Mac"] and result["model"] == "mia:3b"
    done = wait_download(local, "llama3.2:3b")
    assert done["status"] == "fertig", done
    assert "mia:3b" in fake.models and "llama3.2:3b" not in fake.models  # nur das benannte frische Exemplar bleibt
    assert [r for r in fake.requests if r[1] == "/api/pull"]
    assert fake.created[-1] == {**fake.created[-1], "model": "mia:3b", "from": "llama3.2:3b"}
    assert not installed(local)["mia:3b"]["trained"]


def test_chat_tool_copies_fresh_unless_training_is_wanted(local, core, fake):
    name = trained_model(core, fake)
    user = core.db.one("SELECT * FROM users WHERE role = 'admin'")
    ctx = ToolContext(core=core, user=user, conversation_id=create_conversation(core, user["id"])["id"])
    fresh = run(TOOLS_BY_NAME["local_ai_copy"].handler(ctx, modell="Vera", name="Vera neu"))
    assert fresh["frisch"] and "ohne das Training" in fresh["erledigt"] and fake.created[-1]["from"] == "llama3.2:3b"
    twin = run(TOOLS_BY_NAME["local_ai_copy"].handler(ctx, modell="Vera", name="Vera Kopie", mit_training=True))
    assert not twin["frisch"] and "Training des Originals ist mitkopiert" in twin["erledigt"]
    assert fake.created[-1]["from"] == name
    status = run(TOOLS_BY_NAME["local_ai_status"].handler(ctx))
    by_name = {i["modell"]: i for i in status["installiert"]}
    assert by_name["vera-neu:3b"]["training"] == "frisch (ohne Training)"
    assert by_name[name]["training"] == "trainiert mit Vera – OSINT"


# --- Die Dateien selbst zählen (Ollama-Digest) -----------------------------------------------------------------------
def test_digest_decides_fresh_or_trained_even_without_register(local, core, fake):
    local.post("/api/lokal/kopie", json={"model": "llama3.2:3b", "label": "Kai"})
    # unveränderte Kopie: gleicher Digest wie das Basismodell → frisch
    assert installed(local)["kai:3b"]["trained"] is False
    # Exemplar, das im Register als frische Kopie steht, dessen Dateien aber verändert sind (z. B. auf einem anderen
    # Gerät trainiert, ohne dass das Training hier bekannt ist) → trainiert, und eine neue Kopie entsteht frisch
    fake.models["lea:3b"] = fake.models["llama3.2:3b"]
    fake.digests["lea:3b"] = "verändert"
    models.register_model(core, "lea:3b", "kopie", label="Lea", base="llama3.2:3b", meta={"copy_of": "llama3.2:3b"})
    item = installed(local)["lea:3b"]
    assert item["trained"] and item["origin"] == "llama3.2:3b"
    result = local.post("/api/lokal/kopie", json={"model": "lea:3b", "label": "Lea neu"}).json()
    assert result["fresh"] and fake.created[-1]["from"] == "llama3.2:3b"
    # Basismodell gelöscht: der gemerkte Digest erkennt frische Exemplare weiter
    del fake.models["llama3.2:3b"]
    assert installed(local)["kai:3b"]["trained"] is False and installed(local)["lea:3b"]["trained"]
