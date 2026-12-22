"""Feintuning-Ausbau: Methoden, Expertenmodus, Zeitplan, Varianten, Bewertung, Import, Qualität, Erweitern, Quellen."""
from __future__ import annotations

import asyncio
import json
import subprocess
import time
from pathlib import Path

import pytest

from aegis.agent.tools import TOOLS_BY_NAME
from aegis.db import now
from aegis.finetune import catalog
from aegis.finetune import dataset as ds
from aegis.finetune import evaluate

from .test_finetune import (MAC_8, MAC_16, MAC_36, MLX_PYTHON, POLICY, FakeOllama, _ctx, _say, policy_dataset, run)


# --- Katalog und Methoden ---------------------------------------------------------------------------
def test_methods_change_memory_speed_and_deploy_path():
    small, mid = catalog.BY_KEY["llama3.2-1b"], catalog.BY_KEY["mistral-7b"]
    assert catalog.needed_memory(small, "full") > catalog.needed_memory(small, "dora") > catalog.needed_memory(small)
    assert catalog.fit(small, MAC_16, "full")["level"] == "zu_gross"  # 1B voll braucht ~11 GB
    assert catalog.fit(small, MAC_36, "full")["level"] == "gut"
    assert catalog.train_speed(mid, MAC_16, "dora") < catalog.train_speed(mid, MAC_16)
    assert catalog.deploy_mode(mid, "lora") == "adapter" and catalog.deploy_mode(mid, "dora") == "fused"
    assert catalog.deploy_mode(catalog.BY_KEY["qwen3-8b"], "lora") == "fused"
    # Empfehlung bleibt beim erprobten Adapter-Weg
    assert catalog.recommend(MAC_16).key == "mistral-7b" and catalog.recommend(MAC_8).key == "llama3.2-1b"
    described = {m["key"]: m for m in catalog.describe(MAC_36)}
    assert described["llama3.2-1b"]["methods"]["full"]["allowed"] and not described["mistral-7b"]["methods"]["full"]["allowed"]


def test_downloaded_models_come_first():
    """Schon heruntergeladene Modelle müssen beim Feintuning als Erstes auftauchen."""
    def match(name):
        found = catalog.match_ollama(name)
        return found.key if found else None
    assert match("mistral:7b") == "mistral-7b" and match("mistral:latest") == "mistral-7b" and match("mistral") == "mistral-7b"
    assert match("mistral:7b-instruct-q4_K_M") == "mistral-7b" and match("qwen3:8b") == "qwen3-8b"
    assert match("gemma3:12b") == "gemma3-12b" and match("library/llama3.2:3b") == "llama3.2-3b"
    assert match("mistral-nemo:12b") == "mistral-nemo-12b"  # nicht mit „mistral“ verwechseln
    assert match("phi4:14b") is None and match("qwen3:30b") is None and match("aegis-sicherheit") is None
    installed = {"qwen3-8b": {"text": "In Lokale KI"}, "gemma3-12b": {"text": "In Lokale KI"}}
    keys = [m["key"] for m in catalog.describe(MAC_36, installed)]
    assert keys[:2] == ["qwen3-8b", "gemma3-12b"]  # in Katalog-Reihenfolge, danach der Rest
    assert keys[2:] == [m.key for m in catalog.BASE_MODELS if m.key not in installed]
    # Empfehlung bevorzugt ein passendes heruntergeladenes Modell (kein Download) …
    assert catalog.recommend(MAC_36, installed).key == "gemma3-12b"  # besseres Deutsch als Qwen
    assert catalog.recommend(MAC_36).key == "mistral-nemo-12b"
    # … aber nie eines, das nicht gut passt
    assert catalog.recommend(MAC_8, {"gemma3-12b": {}}).key == "llama3.2-1b"  # das Einzige, was auf 8 GB gut passt


def test_meta_marks_models_from_ollama_and_training_weights(admin, core):
    core.finetune.hardware_override = MAC_16
    fake = FakeOllama()
    fake.tags = lambda: asyncio.sleep(0, [{"name": "qwen3:4b"}, {"name": "mistral:latest"}, {"name": "phi4:14b"}])
    core.finetune.ollama_override = fake
    hub = core.finetune.root / "hf" / "hub" / "models--mlx-community--gemma-2-2b-it-4bit"
    hub.mkdir(parents=True)
    (hub / "model.safetensors").write_bytes(b"0" * 1024)
    meta = admin.get("/api/finetune/meta").json()
    first = [m["key"] for m in meta["models"][:3]]
    assert first == ["gemma2-2b", "mistral-7b", "qwen3-4b"]
    have = {m["key"]: m["installed"] for m in meta["models"] if m["installed"]}
    assert have["gemma2-2b"]["weights"] and have["gemma2-2b"]["text"].startswith("Trainingsbereit")
    assert have["mistral-7b"]["ollama"] == ["mistral:latest"] and not have["mistral-7b"]["weights"]
    assert "MLX-Gewichte" in have["qwen3-4b"]["text"]
    assert meta["recommended"] == "mistral-7b"  # passt gut, schon da, Adapter-Weg
    assert not any(m["installed"] for m in meta["models"][3:])
    # im Chat: Überblick nennt es, Planen ohne Modell nimmt das heruntergeladene
    out = run(TOOLS_BY_NAME["finetune_overview"].handler(_ctx(core)))
    assert out["basismodelle"][0]["heruntergeladen"].startswith("Trainingsbereit")
    assert out["basismodelle"][-1]["heruntergeladen"] == "nein"
    # Ollama aus: Auswahl funktioniert trotzdem, nur ohne Markierung
    async def broken():
        raise ConnectionError("Ollama aus")
    fake.tags = broken
    meta = admin.get("/api/finetune/meta").json()
    assert [m["key"] for m in meta["models"][:1]] == ["gemma2-2b"] and len(meta["models"]) == len(catalog.BASE_MODELS)


def test_plan_with_method_advanced_settings_and_validation(admin, core):
    core.finetune.hardware_override = MAC_36
    dataset = policy_dataset(admin)
    body = {"dataset_id": dataset["id"], "base_model": "qwen3-4b", "method": "dora",
            "overrides": {"rank": 32, "dropout": 0.1, "schedule": "cosinus", "warmup": 5, "targets": "alle",
                          "optimizer": "adamw", "weight_decay": 0.02, "patience": 2, "only_on_power": True}}
    plan = admin.post("/api/finetune/plan", json=body).json()
    p = plan["params"]
    assert plan["method_label"] == "DoRA" and plan["deploy"] == "fused" and p["method"] == "dora"
    assert (p["rank"], p["dropout"], p["targets"], p["optimizer"], p["patience"]) == (32, 0.1, "alle", "adamw", 2)
    assert p["only_on_power"] is True and p["warmup"] == 5
    assert any("verschmolzen" in n for n in plan["notes"])
    bad = admin.post("/api/finetune/plan", json={**body, "overrides": {"rank": 999}})
    assert bad.status_code == 422 and "rank" in bad.json()["detail"]
    bad = admin.post("/api/finetune/plan", json={**body, "overrides": {"targets": "irgendwas"}})
    assert bad.status_code == 422
    full = admin.post("/api/finetune/plan", json={"dataset_id": dataset["id"], "base_model": "mistral-7b",
                                                  "method": "full"})
    assert full.status_code == 422 and "bis 3B" in full.json()["detail"]
    full = admin.post("/api/finetune/plan", json={"dataset_id": dataset["id"], "base_model": "llama3.2-1b",
                                                  "method": "full"}).json()
    assert full["params"]["learning_rate"] < 1e-5 and full["download_gb"] > 2  # bf16-Gewichte, kleinere Lernrate


def test_schedule_and_power_rule_hold_jobs_back(admin, core, monkeypatch):
    ft = core.finetune
    ft.hardware_override = MAC_16
    dataset = policy_dataset(admin)
    later = admin.post("/api/finetune/jobs", json={"dataset_id": dataset["id"], "base_model": "llama3.2-1b",
                                                   "preset": "schnell", "start_after": now() + 3600}).json()
    assert later["waiting"].startswith("geplant für")
    power = admin.post("/api/finetune/jobs", json={"dataset_id": dataset["id"], "base_model": "llama3.2-1b",
                                                   "overrides": {"only_on_power": True}}).json()
    monkeypatch.setattr(type(ft), "on_power", staticmethod(lambda: False))
    assert ft._next_job() is None
    assert admin.get(f"/api/finetune/jobs/{power['id']}").json()["waiting"] == "wartet aufs Netzteil"
    monkeypatch.setattr(type(ft), "on_power", staticmethod(lambda: True))
    assert ft._next_job()["id"] == power["id"]
    core.db.x("UPDATE ft_jobs SET params = json_set(params, '$.start_after', ?) WHERE id = ?", (now() - 1, later["id"]))
    assert ft._next_job()["id"] == later["id"]  # älterer Auftrag zuerst, sobald seine Zeit gekommen ist


def test_variants_and_compare(admin, core):
    core.finetune.hardware_override = MAC_16
    dataset = policy_dataset(admin)
    response = admin.post("/api/finetune/variants", json={
        "dataset_id": dataset["id"], "base_model": "llama3.2-1b", "name": "Vergleich",
        "variants": [{"preset": "schnell"}, {"preset": "ausgewogen", "method": "dora"}]})
    assert response.status_code == 200, response.text
    group = response.json()
    assert len(group["jobs"]) == 2 and group["jobs"][1]["method_label"] == "DoRA"
    assert group["jobs"][0]["name"] == "Vergleich – Schnell · LoRA"
    # Ergebnis nachstellen: der zweite Lauf ist besser
    for job, (before, after) in zip(group["jobs"], [(20, 45), (20, 71)]):
        core.db.x("UPDATE ft_jobs SET status = 'fertig', started_at = ?, finished_at = ?, result = ? WHERE id = ?",
                  (now() - 60, now(), json.dumps({"eval": {"before": before, "after": after, "delta": after - before}}),
                   job["id"]))
    compared = admin.get(f"/api/finetune/compare?group={group['group_id']}").json()
    assert [j["score_after"] for j in compared["jobs"]] == [45, 71] and compared["best"] == group["jobs"][1]["id"]
    assert admin.post("/api/finetune/variants", json={"dataset_id": dataset["id"], "base_model": "llama3.2-1b",
                                                      "variants": [{}]}).status_code == 422


def test_continue_training_needs_same_base_and_finished_parent(admin, core):
    core.finetune.hardware_override = MAC_16
    dataset = policy_dataset(admin)
    parent = admin.post("/api/finetune/jobs", json={"dataset_id": dataset["id"], "base_model": "llama3.2-1b"}).json()
    early = admin.post("/api/finetune/plan", json={"dataset_id": dataset["id"], "base_model": "llama3.2-1b",
                                                   "parent_id": parent["id"]})
    assert early.status_code == 422 and "fertigen" in early.json()["detail"]
    core.db.x("UPDATE ft_jobs SET status = 'fertig' WHERE id = ?", (parent["id"],))
    other = admin.post("/api/finetune/plan", json={"dataset_id": dataset["id"], "base_model": "gemma2-2b",
                                                   "parent_id": parent["id"]})
    assert other.status_code == 422 and "demselben Basismodell" in other.json()["detail"]
    ok = admin.post("/api/finetune/plan", json={"dataset_id": dataset["id"], "base_model": "llama3.2-1b",
                                                "parent_id": parent["id"]}).json()
    assert ok["params"]["parent_id"] == parent["id"] and any("weiter" in n for n in ok["notes"])


# --- Bewertung -------------------------------------------------------------------------------------
def test_scoring_rewards_key_facts_over_generic_answers():
    expected = "Passwörter müssen mindestens zwölf Zeichen lang sein. (Richtlinie „Passwörter“)"
    generic = evaluate.score(expected, "Ein sicheres Passwort sollte lang sein und Sonderzeichen enthalten.")
    learned = evaluate.score(expected, "Bei uns gilt: mindestens 12 Zeichen. Siehe Richtlinie „Passwörter“.")
    assert learned["score"] > generic["score"] + 40 and "12" in learned["hit"] and "12" in generic["missed"]
    summary = evaluate.summarize([{"expected": expected, "before": "Keine Ahnung.", "after": expected}] * 3)
    assert summary["after"] == 100 and summary["better"] == 3 and "Deutlich besser" in evaluate.verdict(summary)
    assert evaluate.summarize([])["count"] == 0


# --- Datensatz: Import, Qualität, Erweitern, Testfragen ----------------------------------------------
def test_import_csv_markdown_and_json(admin):
    dataset = admin.post("/api/finetune/datasets", json={"name": "Import", "kind": "frei"}).json()
    url = f"/api/finetune/datasets/{dataset['id']}/import"
    csv_text = "frage;antwort\nWie lang ist ein Passwort?;Mindestens zwölf Zeichen.\nDarf ich USB?;Nein, nie.\n"
    assert admin.post(url, json={"text": csv_text, "filename": "fragen.csv"}).json()["added"] == 2
    md = "## Wer meldet Phishing?\nAlle über den Knopf „Phishing melden“.\n\nFrage: Besucher?\nAntwort: Immer am Empfang.\n"
    assert admin.post(url, json={"text": md, "filename": "faq.md"}).json()["added"] == 2
    js = json.dumps([{"question": "Laptop weg?", "answer": "Binnen einer Stunde melden."}])
    assert admin.post(url, json={"text": js, "filename": "x.json"}).json()["added"] == 1
    bad = admin.post(url, json={"text": "nur ein satz ohne struktur", "filename": "x.txt"})
    assert bad.status_code == 422
    items = admin.get(f"/api/finetune/datasets/{dataset['id']}/examples?filter=import").json()["items"]
    assert len(items) == 5 and items[0]["source"] == "Import › fragen.csv"


def test_quality_finds_duplicates_and_secrets_and_fixes_them(admin):
    dataset = admin.post("/api/finetune/datasets", json={"name": "Qualität", "kind": "frei"}).json()
    items = [{"prompt": f"Frage Nummer {i} zur Richtlinie?", "response": f"Antwort {i} mit genug Inhalt hier."}
             for i in range(12)]
    items += [items[0], {"prompt": "Wie ist das WLAN-Passwort?", "response": "Das Passwort lautet Sommer2024! – geheim."},
              {"prompt": "Wer hat den Schlüssel?", "response": "Nutze sk-abcdefghijklmnopqrstuvwx1234 für die API."}]
    admin.post(f"/api/finetune/datasets/{dataset['id']}/examples", json={"items": items})
    report = admin.get(f"/api/finetune/datasets/{dataset['id']}/quality").json()
    kinds = {i["kind"]: i["count"] for i in report["issues"]}
    assert kinds["doppelt"] == 1 and kinds["geheimnis"] == 2 and report["score"] < 80
    assert any("Abgrenzung" in t for t in report["tips"])
    fixed = admin.post(f"/api/finetune/datasets/{dataset['id']}/quality/fix",
                       json={"kinds": ["doppelt", "geheimnis"]}).json()
    assert fixed["changed"] == {"doppelt": 1, "geheimnis": 2}
    assert not fixed["quality"]["issues"]
    data = admin.get(f"/api/finetune/datasets/{dataset['id']}").json()
    assert data["examples"] == 14 and data["approved"] == 12  # Doppel gelöscht, Geheimnisse nur gesperrt


def test_augment_without_ai_adds_paraphrases_and_refusals(admin):
    dataset = policy_dataset(admin, name="Erweitern")
    before = dataset["approved"]
    result = admin.post(f"/api/finetune/datasets/{dataset['id']}/augment",
                        json={"paraphrases": 2, "refusals": 5, "contact": "die IT-Hotline"}).json()
    assert result["teacher"] == "ohne" and result["refusals"] == 5 and result["paraphrased"] >= before
    refusals = admin.get(f"/api/finetune/datasets/{dataset['id']}/examples?filter=abgrenzung").json()["items"]
    assert all("IT-Hotline" in r["response"] for r in refusals)
    again = admin.post(f"/api/finetune/datasets/{dataset['id']}/augment", json={"paraphrases": 2, "refusals": 5}).json()
    assert again["refusals"] == 0  # keine doppelten Fragen


def test_augment_uses_teacher_for_paraphrases(admin, core, monkeypatch):
    dataset = policy_dataset(admin, name="Mit Lehrer", sensitive=False)
    admin.patch(f"/api/finetune/datasets/{dataset['id']}", json={"teacher": "demo:demo"})

    async def fake_teacher(messages):
        text = messages[0]["content"]
        if "anders" in text:
            count = text.count("\n") - 3
            return json.dumps([{"nr": i, "fragen": [f"Umformuliert {i}?"]} for i in range(1, max(count, 1) + 10)])
        return json.dumps([{"frage": "Was gibt es heute in der Kantine?", "antwort": "Dazu sagen die Richtlinien nichts."}])
    monkeypatch.setattr(type(core.finetune), "_teacher", lambda self, spec: fake_teacher)
    result = admin.post(f"/api/finetune/datasets/{dataset['id']}/augment", json={"paraphrases": 1, "refusals": 1}).json()
    assert result["teacher"] == "demo:demo" and result["refusals"] == 1
    items = admin.get(f"/api/finetune/datasets/{dataset['id']}/examples?filter=umformuliert").json()["items"]
    assert items and items[0]["prompt"].startswith("Umformuliert")


def test_test_questions_are_kept_out_of_training(admin, core):
    core.finetune.hardware_override = MAC_16
    dataset = policy_dataset(admin, name="Mit Testfragen")
    admin.post(f"/api/finetune/datasets/{dataset['id']}/augment", json={"paraphrases": 1, "refusals": 0})
    items = admin.get(f"/api/finetune/datasets/{dataset['id']}/examples").json()["items"]
    ids = [i["id"] for i in items[:3]]
    assert admin.post(f"/api/finetune/datasets/{dataset['id']}/bulk", json={"ids": ids, "action": "test"}).json()[
        "changed"] == 3
    data = admin.get(f"/api/finetune/datasets/{dataset['id']}").json()
    assert data["tests"] == 3
    plan = admin.post("/api/finetune/plan", json={"dataset_id": dataset["id"], "base_model": "llama3.2-1b"}).json()
    assert plan["params"]["n_test"] == 3 and plan["params"]["n_train"] + plan["params"]["n_valid"] == data["approved"] - 3
    tests = admin.get(f"/api/finetune/datasets/{dataset['id']}/examples?filter=test").json()["items"]
    assert [t["id"] for t in tests] == ids and all(t["split"] == "test" for t in tests)
    assert admin.post(f"/api/finetune/datasets/{dataset['id']}/bulk", json={"ids": ids, "action": "kaputt"}).status_code == 422


# --- Quellen: eigene Chats, eigener WhatsApp-Schreibstil ---------------------------------------------
def _whatsapp(core, user_id: int) -> str:
    core.db.x("INSERT INTO social_contacts(id, user_id, name, created_at, updated_at) VALUES('k1', ?, 'Lukas', ?, ?)",
              (user_id, now(), now()))
    core.db.x("INSERT INTO social_chats(id, user_id, contact_id, title, kind, imported_at, updated_at) "
              "VALUES('c1', ?, 'k1', 'Lukas', 'einzel', ?, ?)", (user_id, now(), now()))
    t = now() - 86400
    rows = [(0, "Lukas", 0, "Kommst du heute zum Sport?"), (60, "Ich", 1, "Jo klar 💪 bin um 7 da"),
            (120, "Lukas", 0, "Super"), (180, "Lukas", 0, "Bringst du den Ball mit?"), (240, "Ich", 1, "Mach ich 👍"),
            (90000, "Lukas", 0, "Und, wie wars?"), (190000, "Ich", 1, "Sorry, zu spät gesehen")]
    for i, (dt, sender, me, text) in enumerate(rows):
        core.db.x("INSERT INTO social_messages(chat_id, ts, sender, is_me, text, digest) VALUES('c1', ?, ?, ?, ?, ?)",
                  (t + dt, sender, me, text, f"d{i}"))
    return "k1"


def test_writing_style_from_own_whatsapp_answers(admin, core):
    user = core.db.one("SELECT * FROM users WHERE role = 'admin'")
    contact = _whatsapp(core, user["id"])
    options = admin.get("/api/finetune/source-options").json()
    assert [c["name"] for c in options["contacts"]] == ["Lukas"]
    dataset = admin.post("/api/finetune/datasets", json={"name": "Mein Stil", "kind": "schreibstil",
                                                         "sources": {"contact_ids": [contact]},
                                                         "sensitive": False}).json()
    data = admin.post(f"/api/finetune/datasets/{dataset['id']}/generate", json={}).json()
    items = admin.get(f"/api/finetune/datasets/{dataset['id']}/examples").json()["items"]
    pairs = [(i["prompt"], i["response"]) for i in items]
    assert pairs == [("Kommst du heute zum Sport?", "Jo klar 💪 bin um 7 da"),
                     ("Super\nBringst du den Ball mit?", "Mach ich 👍")]  # Antwort nach >6 h zählt nicht
    assert data["sensitive"] is True  # Schreibstil bleibt immer auf dem Gerät
    other = admin.post(f"/api/finetune/datasets/{dataset['id']}/sources", json={"contact_ids": ["fremd"]})
    assert other.status_code == 422


def test_pairs_from_own_chats_with_aegis(admin, core):
    ctx = _ctx(core)
    _say(ctx, "Was gilt für Besucher?")
    core.db.x("INSERT INTO messages(conversation_id, role, content, meta, created_at) VALUES(?,?,?,?,?)",
              (ctx.conversation_id, "assistant", "Besucher melden sich am Empfang an.", "{}", now()))
    options = admin.get("/api/finetune/source-options").json()
    assert options["conversations"][0]["id"] == ctx.conversation_id
    dataset = admin.post("/api/finetune/datasets", json={"name": "Aus Chats", "kind": "frei"}).json()
    added = admin.post(f"/api/finetune/datasets/{dataset['id']}/sources",
                       json={"conversation_ids": [ctx.conversation_id]}).json()
    assert added["added"] == 1
    item = admin.get(f"/api/finetune/datasets/{dataset['id']}/examples").json()["items"][0]
    assert item["origin"] == "chat" and item["response"] == "Besucher melden sich am Empfang an."


# --- Chat-Werkzeuge -------------------------------------------------------------------------------
def test_chat_tools_cover_new_functions(admin, core):
    core.finetune.hardware_override = MAC_36
    ctx = _ctx(core)
    _say(ctx, "Erweitere den Datensatz")
    dataset = policy_dataset(admin, name="Chat-Ausbau")
    dset = TOOLS_BY_NAME["finetune_dataset"].handler
    quality = run(dset(ctx, action="qualitaet", dataset="Chat-Ausbau"))
    assert "punkte" in quality
    grown = run(dset(ctx, action="erweitern", dataset="Chat-Ausbau", umformulierungen=1, abgrenzung=3))
    assert grown["hinzugefuegt"] >= 3
    imported = run(dset(ctx, action="importieren", dataset="Chat-Ausbau",
                        text="Frage: Wo ist der Feuerlöscher?\nAntwort: Neben dem Aufzug."))
    assert imported["hinzugefuegt"] == 1
    tests = run(dset(ctx, action="testfragen", dataset="Chat-Ausbau", anzahl=3))
    assert tests["testfragen"] == 3
    train = TOOLS_BY_NAME["finetune_train"].handler
    plan = run(train(ctx, action="planen", dataset="Chat-Ausbau", base_model="llama3.2-1b", methode="dora",
                     einstellungen={"rank": 16, "schedule": "cosinus"}))
    assert plan["methode"] == "DoRA" and plan["bereitstellung"].startswith("verschmolzen")
    asked = run(train(ctx, action="varianten", dataset="Chat-Ausbau", base_model="llama3.2-1b",
                      varianten=[{"preset": "schnell"}, {"preset": "gruendlich"}]))
    assert asked["ausgefuehrt"] is False
    _say(ctx, "Ja, vergleiche beide.")
    started = run(train(ctx, action="varianten", dataset="Chat-Ausbau", base_model="llama3.2-1b",
                        varianten=[{"preset": "schnell"}, {"preset": "gruendlich"}], bestaetigung=True))
    assert len(started["trainings"]) == 2
    compared = run(train(ctx, action="vergleichen", gruppe=started["gruppe"]))
    assert len(compared["laeufe"]) == 2


# --- Echtes MLX: DoRA mit Cosinus, Zielschichten, bestem Stand und Verschmelzen; Voll-Training --------
@pytest.mark.skipif(not MLX_PYTHON, reason="AEGIS_TEST_MLX_PYTHON nicht gesetzt (Python mit mlx-lm)")
@pytest.mark.parametrize("method", ["dora", "full"])
def test_real_mlx_dora_and_full_training_fused(admin, core, tmp_path, monkeypatch, method):
    models = tmp_path / "modelle"
    script = Path(__file__).with_name("finetune_tiny_model.py")
    subprocess.run([MLX_PYTHON, "-I", str(script), str(models / "llama3.2-1b")], check=True, capture_output=True)
    monkeypatch.setenv("AEGIS_FINETUNE_MODEL_DIR", str(models))
    ft = core.finetune
    ft.hardware_override = MAC_36
    ft.python_override = MLX_PYTHON
    fake = FakeOllama()
    ft.ollama_override = fake
    dataset = policy_dataset(admin, name=f"Echt {method}")
    admin.post(f"/api/finetune/datasets/{dataset['id']}/augment", json={"paraphrases": 1, "refusals": 3})
    items = admin.get(f"/api/finetune/datasets/{dataset['id']}/examples").json()["items"]
    admin.post(f"/api/finetune/datasets/{dataset['id']}/bulk", json={"ids": [i["id"] for i in items[:3]],
                                                                     "action": "test"})
    overrides = {"schedule": "cosinus", "warmup": 2, "targets": "alle", "dropout": 0.05, "patience": 0,
                 "eval_every": 5, "epochs": 3}
    response = admin.post("/api/finetune/jobs", json={"dataset_id": dataset["id"], "base_model": "llama3.2-1b",
                                                      "preset": "schnell", "method": method, "name": f"Mini {method}",
                                                      "overrides": overrides})
    assert response.status_code == 200, response.text
    job = response.json()

    async def go():
        await ft.tick()
        deadline = time.time() + 300
        while ft._running and time.time() < deadline:
            await asyncio.sleep(0.2)
    run(go())
    done = admin.get(f"/api/finetune/jobs/{job['id']}").json()
    assert done["status"] == "fertig", done["error"]
    result = done["result"]
    assert result["deploy_mode"] == "fused" and result["deployed"] is True, result.get("deploy_error")
    assert result["eval_on"] == "test" and len(result["compare"]) == 3 and "after" in result["eval"]
    assert result["best_iteration"] > 0 and done["progress"]["best"]
    created = fake.created[0]
    assert created["mode"] == "fused" and not created["quantize"]
    assert created["files"] == ["model.gguf"] and result["gguf"]["quant"] in ("q4_K_M", "q5_K_M", "q8_0")
    folder = ft.job_dir(job["id"])
    assert not (folder / "fused").exists() and not (folder / "gguf").exists()  # nach dem Import wieder gelöscht
    cfg = json.loads((folder / "adapters" / "adapter_config.json").read_text())
    assert cfg["fine_tune_type"] == method and cfg["lr_schedule"]["name"] == "cosine_decay"
    if method == "dora":
        assert set(cfg["lora_parameters"]["keys"]) >= {"mlp.gate_proj", "self_attn.q_proj"}
