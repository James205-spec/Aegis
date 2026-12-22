"""Feintuning auf Profi-Niveau (0.54.0): die Technik von Unsloth, Axolotl und LLaMA-Factory in Ægis.

Reine Hilfsfunktionen des PC-Workers (ohne torch), Speicherplanung, Plan-Standards, Fortschritt und Telegram-Stand.
Dass der echte Worker mit Packing und gestückeltem Verlust dasselbe rechnet (Verlust UND Gradienten), prüft
``tests/torch_smoke.py`` mit echtem PyTorch (``AEGIS_TEST_TORCH_PYTHON``)."""
from __future__ import annotations

import itertools

import pytest

from aegis import progress as progress_mod
from aegis.agent.finetune_tools import _job_brief
from aegis.finetune import catalog, cuda_worker
from aegis.finetune.service import technik_short, technik_text

from .test_finetune import policy_dataset

RTX5080 = {"chip": "AMD Ryzen 7 9800X3D", "ram_gb": 64.0, "vram_gb": 16.0, "gpu_bandwidth_gbs": 960,
           "gpus": [{"name": "NVIDIA GeForce RTX 5080", "vendor": "nvidia", "vram_gb": 16.0, "bandwidth_gbs": 960}]}


# --- Worker-Hilfen ohne torch -------------------------------------------------------------------------------------
def test_pack_rows_fills_few_even_rows_within_capacity():
    lengths = [60, 30, 25, 20]
    rows = cuda_worker.pack_rows(lengths, 128)
    assert sorted(i for row in rows for i in row) == [0, 1, 2, 3]  # jedes Beispiel genau einmal
    loads = [sum(lengths[i] for i in row) for row in rows]
    assert len(rows) == 2 and max(loads) <= 128 and max(loads) == 75  # statt 115 + 20 beim einfachen Auffüllen
    assert cuda_worker.pack_rows([50, 50, 50], 64) == [[0], [1], [2]]
    assert cuda_worker.pack_rows([10, 10, 10, 10], 2048) == [[0, 1, 2, 3]]
    assert cuda_worker.pack_rows([300, 20], 128) == [[0], [1]]  # zu langes Beispiel: eigene Zeile
    assert cuda_worker.pack_rows([], 128) == []


def test_ensure_end_adds_eos_only_when_the_answer_has_no_end_mark():
    ends = {2, 9}
    ids, labels, added = cuda_worker.ensure_end([5, 6, 7], [-100, 6, 7], ends, 2, 16, truncated=False)
    assert added and ids == [5, 6, 7, 2] and labels == [-100, 6, 7, 2]
    ids, labels, added = cuda_worker.ensure_end([5, 6, 9, 4], [-100, 6, 9, 4], ends, 2, 16, truncated=False)
    assert not added and ids == [5, 6, 9, 4]  # Endmarke + Zeilenumbruch (z. B. <|im_end|>\n) reicht
    ids, labels, added = cuda_worker.ensure_end([5, 6, 7], [-100, 6, 7], ends, 2, 16, truncated=True)
    assert not added  # gekürzte Antwort ist nicht zu Ende
    ids, labels, added = cuda_worker.ensure_end([5, 6, 7], [-100, 6, 7], ends, 2, 3, truncated=False)
    assert added and len(ids) == 3 and ids[-1] == 2


def test_trainable_grouped_batches_and_neftune():
    assert cuda_worker.trainable([-100, -100, 4, 5]) == 2
    assert cuda_worker.trainable([7, -100]) == 0  # das erste Token sagt niemand voraus
    lengths = [5, 500, 7, 480, 6, 510, 8, 495]
    batches = list(itertools.islice(cuda_worker.grouped_batches(lengths, 2, 3), 4))
    assert sorted(i for b in batches for i in b) == list(range(8))
    assert all(abs(lengths[b[0]] - lengths[b[-1]]) < 100 for b in batches)  # kurz zu kurz, lang zu lang
    assert cuda_worker.neftune_scale(5.0, 100, 4096) == pytest.approx(5.0 / (100 * 4096) ** 0.5)


def test_end_ids_finds_template_end_marks():
    class Tok:
        eos_token_id = 1
        unk_token_id = 0

        def get_vocab(self):
            return {"<|im_end|>": 7, "<end_of_turn>": 0, "hallo": 3}

    assert cuda_worker.end_ids(Tok()) == {1, 7}


# --- Speicherplanung --------------------------------------------------------------------------------------------
def test_chunked_loss_shrinks_memory_for_big_vocabularies():
    gemma = catalog.BY_KEY["gemma3-4b"]
    chunk = catalog.loss_chunk(gemma)
    assert 128 <= chunk <= 600  # 262.144 Wörter: kleine Stücke
    assert catalog.loss_chunk(catalog.BY_KEY["llama3.2-1b"]) > chunk
    plain = catalog.train_memory(gemma, "lora", 4, 2048, -1, 16, True, cuda=True, bf16=True, chunked=False)
    chunked = catalog.train_memory(gemma, "lora", 4, 2048, -1, 16, True, cuda=True, bf16=True)
    assert plain - chunked > 15  # Logits 4 × 2048 × 262.144 × 8 Byte ≈ 17 GB entfallen fast ganz
    mac = catalog.train_memory(gemma, "lora", 2, 1024, 16, 16, True)
    assert mac == catalog.train_memory(gemma, "lora", 2, 1024, 16, 16, True, chunked=False)  # Mac unverändert


# --- Plan, Auftrag, Fortschritt ------------------------------------------------------------------------------------
def test_plan_on_pc_uses_all_modules_and_pro_technique(admin, core):
    core.finetune.hardware_override = RTX5080
    dataset = policy_dataset(admin)
    plan = admin.post("/api/finetune/plan", json={"dataset_id": dataset["id"], "base_model": "qwen3-4b"}).json()
    p = plan["params"]
    assert p["backend"] == "cuda" and p["targets"] == "alle" and p["num_layers"] == -1
    assert p["packing"] is True and p["neftune"] == 0 and p["loraplus"] == 0
    note = next(n for n in plan["notes"] if "Profi-Technik" in n)
    assert "Packing ohne Auffüllen" in note and "allen sieben Modulen in allen Schichten" in note
    tuned = admin.post("/api/finetune/plan", json={"dataset_id": dataset["id"], "base_model": "qwen3-4b",
                                                   "overrides": {"neftune": 5, "loraplus": 16, "packing": False}}).json()
    assert (tuned["params"]["neftune"], tuned["params"]["loraplus"], tuned["params"]["packing"]) == (5.0, 16.0, False)
    assert "NEFTune 5" in next(n for n in tuned["notes"] if "Profi-Technik" in n)
    bad = admin.post("/api/finetune/plan", json={"dataset_id": dataset["id"], "base_model": "qwen3-4b",
                                                 "overrides": {"neftune": 50}})
    assert bad.status_code == 422 and "neftune" in bad.json()["detail"]


def test_prepare_hands_the_technique_to_the_worker(admin, core):
    core.finetune.hardware_override = RTX5080
    dataset = policy_dataset(admin)
    job = admin.post("/api/finetune/jobs", json={"dataset_id": dataset["id"], "base_model": "gemma3-4b",
                                                 "overrides": {"neftune": 5, "loraplus": 16}}).json()
    prep = core.finetune._prepare(core.finetune.job(job["id"]))  # noqa: SLF001
    extra = prep["extra"]
    assert extra["targets"] == "alle" and extra["neftune"] == 5.0 and extra["loraplus"] == 16.0
    assert extra["loss_chunk"] == catalog.loss_chunk(catalog.BY_KEY["gemma3-4b"])
    assert extra["packing"] is False  # Gemma 3 hat einen Bildteil: kein Packing
    job2 = admin.post("/api/finetune/jobs", json={"dataset_id": dataset["id"], "base_model": "llama3.2-3b"}).json()
    assert core.finetune._prepare(core.finetune.job(job2["id"]))["extra"]["packing"] is True  # noqa: SLF001


def test_progress_keeps_technique_and_fill_for_chat_and_telegram(admin, core):
    ft = core.finetune
    progress = {"train": [], "val": [], "started": 0, "iters": 100}
    ft._last_write["x"] = 10 ** 12  # noqa: SLF001 – nicht in die Datenbank schreiben
    on_event = ft._progress_handler("x", progress, 0, 100)  # noqa: SLF001
    on_event({"event": "technik", "packing": True, "chunked_loss": True, "token_norm": True, "neftune": 5.0,
              "loraplus": 0.0})
    on_event({"event": "train", "iteration": 10, "loss": 1.5, "tokens_per_sec": 1840.0, "fill": 0.94})
    assert progress["technik"]["fill"] == 0.94 and progress["tokens_per_sec"] == 1840
    assert technik_short(progress["technik"]) == "Packing, Verlust in Stücken, NEFTune 5, Auslastung 94 %"
    assert technik_short(None) == ""
    brief = _job_brief({"id": "x", "name": "T", "status": "laeuft", "status_label": "Läuft", "base_label": "Qwen3 4B",
                        "dataset_name": "D", "model_name": "m", "progress": progress, "phase": "training",
                        "phase_label": "Training", "error": ""})
    assert brief["technik"].startswith("Packing") and brief["tempo"] == "1840 Tokens/s"


def test_telegram_status_names_speed_and_technique(core, monkeypatch):
    job = {"id": "j1", "name": "IT-Sicherheit", "status": "laeuft", "phase": "training", "phase_label": "Training",
           "params": {"iters": 400}, "device_name": "KI-PC Büro",
           "progress": {"iters": 400, "iteration": 100, "tokens_per_sec": 1840,
                        "technik": {"packing": True, "chunked_loss": True, "fill": 0.94}}}
    monkeypatch.setattr(core.finetune, "jobs", lambda user: [job])
    items = progress_mod._training(core, {"id": 1, "role": "admin"})  # noqa: SLF001
    assert items[0]["prozent"] == 25.0
    assert "1.840 Tokens/s" in items[0]["stand"] and "Packing, Verlust in Stücken, Auslastung 94 %" in items[0]["stand"]


def test_technik_text_for_mac_and_pc():
    mac = technik_text({"targets": "alle", "num_layers": 16}, cuda=False)
    assert mac == "Lernt an allen sieben Modulen in den letzten 16 Schichten."
    pc = technik_text({"targets": "alle", "num_layers": -1, "packing": False, "loraplus": 16}, cuda=True)
    assert "Packing" not in pc and "LoRA+ ×16" in pc and "Verlust" in pc


def test_advice_suggests_all_modules_for_old_trainings():
    from aegis.finetune import advice

    old = {"status": "fertig", "params": {"method": "lora", "targets": "standard", "iters": 200, "learning_rate": 1e-5},
           "progress": {}, "result": {}}
    tips = {t["key"]: t for t in advice.analyze(old)["tips"]}
    assert tips["alle_module"]["action"] == {"kind": "neu", "overrides": {"targets": "alle", "num_layers": -1}}
    new = {**old, "params": {**old["params"], "targets": "alle"}}
    assert "alle_module" not in {t["key"] for t in advice.analyze(new)["tips"]}
