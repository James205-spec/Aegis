"""Large models on small graphics cards (roadmap T3): memory planning with swapped layers, the plan for a 16 GB PC, the
automatic second try and merging file by file. The computing itself is checked by ``tests/torch_gross.py`` with real
PyTorch and bitsandbytes (``AEGIS_TEST_TORCH_PYTHON``)."""
from __future__ import annotations

import os
import subprocess
from pathlib import Path

import pytest

from aegis.finetune import catalog, cuda_gross
from aegis.finetune.service import technik_short
from aegis.rechner import training as tr

from .test_finetune import MAC_16, MAC_36, policy_dataset
from .test_finetune_technik import RTX5080

WANT = {"batch_size": 4, "max_seq_length": 1024, "num_layers": -1, "rank": 16, "grad_checkpoint": True}
BIG = ("qwen3-14b", "mistral-small-24b", "gemma3-27b", "qwen3-32b")


# --- Memory planning ----------------------------------------------------------------------------------------------
@pytest.mark.parametrize("key", BIG)
def test_14b_to_32b_fit_on_a_16_gb_card_without_learning_less(key):
    model = catalog.BY_KEY[key]
    chosen = catalog.choose_settings(model, RTX5080, "lora", WANT)
    assert chosen["fits"] and chosen["need_gb"] <= 16 * 0.92
    assert chosen["swap"] >= 2 and chosen["grad_checkpoint"]
    # swapping costs a little time – shorter examples, fewer layers or a lower rank would cost quality
    assert (chosen["max_seq_length"], chosen["num_layers"], chosen["rank"]) == (1024, -1, 16)
    assert chosen["reduced"] == ["Batch 1", f"{chosen['swap']} von {catalog.arch(model)[0]} Schichten im Arbeitsspeicher"]
    assert catalog.fit(model, RTX5080)["level"] == "knapp"


def test_small_models_stay_completely_on_the_card():
    for key in ("qwen3-4b", "qwen3-8b", "llama3.1-8b"):
        assert catalog.choose_settings(catalog.BY_KEY[key], RTX5080, "lora", WANT)["swap"] == 0


def test_swapping_needs_main_memory_and_an_nvidia_card():
    model = catalog.BY_KEY["qwen3-32b"]
    little = {**RTX5080, "ram_gb": 16.0}
    assert catalog.max_swap(model, little) < catalog.max_swap(model, RTX5080) <= 62
    assert not catalog.choose_settings(model, little, "lora", WANT)["fits"]
    assert catalog.fit(model, little)["level"] == "zu_gross"
    for mac in (MAC_16, MAC_36):  # shared memory: there is nowhere else to put the layers
        assert catalog.choose_settings(model, mac, "lora", WANT)["swap"] == 0


def test_word_tables_stay_in_16_bit_and_are_counted():
    blocks, tables = catalog.cuda_weights(catalog.BY_KEY["qwen3-32b"])
    assert 15 < blocks < 17 and 3 < tables < 3.3  # two tables of 151,936 × 5,120 in 16 bit
    _, tied = catalog.cuda_weights(catalog.BY_KEY["gemma3-27b"])
    assert 2.7 < tied < 2.9  # Gemma shares one table
    model = catalog.BY_KEY["qwen3-14b"]
    full = catalog.train_memory(model, cuda=True)
    half = catalog.train_memory(model, cuda=True, swap=20)
    assert full - half == pytest.approx((catalog.swap_gb(model, 20) - blocks_per_layer(model)) * 1.1, abs=0.2)


def blocks_per_layer(model) -> float:
    return catalog.cuda_weights(model)[0] / catalog.arch(model)[0]


# --- Plan and second try --------------------------------------------------------------------------------------------
def test_plan_for_32b_explains_swapping_time_and_disk(admin, core):
    core.finetune.hardware_override = RTX5080
    dataset = policy_dataset(admin)
    body = {"dataset_id": dataset["id"], "base_model": "qwen3-32b"}
    plan = admin.post("/api/finetune/plan", json=body).json()
    p = plan["params"]
    assert plan["fit"]["level"] == "knapp" and not plan["warning"]
    assert p["quantize"] == "4bit" and p["swap"] >= 2 and p["layers_total"] == 64 and p["batch_size"] == 1
    note = next(n for n in plan["notes"] if "Arbeitsspeicher des PCs" in n)
    assert note.startswith(f"{p['swap']} von 64 Schichten")
    assert any("~138 GB" in n for n in plan["notes"])  # base model in 16 bit and the merged result
    # one step gathers four examples: the number of steps follows the examples actually seen
    assert p["grad_accumulation_steps"] == 4 and p["iters"] == 400
    assert p["repeats"] == pytest.approx(400 * 4 / p["n_train"], abs=0.1)
    without = catalog.estimate_seconds(catalog.BY_KEY["qwen3-32b"], RTX5080, p["tokens"], "lora")
    assert plan["est_seconds"] > without
    small = admin.post("/api/finetune/plan", json={**body, "base_model": "qwen3-4b"}).json()
    assert small["params"]["swap"] == 0 and not any("Arbeitsspeicher des PCs" in n for n in small["notes"])


def test_worker_gets_the_number_of_layers_and_retry_swaps_more(admin, core):
    core.finetune.hardware_override = RTX5080
    ft = core.finetune
    dataset = policy_dataset(admin)
    job = admin.post("/api/finetune/jobs", json={"dataset_id": dataset["id"], "base_model": "qwen3-32b"}).json()
    swap = job["params"]["swap"]
    assert ft._prepare(ft.job(job["id"]))["extra"]["swap"] == swap > 0  # noqa: SLF001
    core.db.x("UPDATE ft_jobs SET status = 'laeuft' WHERE id = ?", (job["id"],))
    assert ft._retry_smaller(job["id"], "CUDA out of memory")  # noqa: SLF001
    again = ft.job(job["id"])["params"]
    assert again["swap"] >= swap + 10 and again["num_layers"] == -1  # still learns in all layers
    assert technik_short({"swap": 20, "swap_total": 40}) == "20 von 40 Schichten im Arbeitsspeicher"


# --- Helpers of the worker ------------------------------------------------------------------------------------------
def test_swapped_layers_are_spread_and_two_stay_on_the_card():
    assert cuda_gross.swapped_layers(64, 0) == []
    assert cuda_gross.swapped_layers(8, 4) == [1, 3, 5, 7]
    many = cuda_gross.swapped_layers(64, 50)
    assert len(many) == 50 and max(many) < 64
    assert len(cuda_gross.swapped_layers(4, 99)) == 3


def test_only_text_layers_are_swapped():
    assert cuda_gross.layer_of("model.layers.12.mlp.down_proj.weight") == 12
    assert cuda_gross.layer_of("model.language_model.layers.3.self_attn.q_proj.weight") == 3
    assert cuda_gross.layer_of("model.vision_tower.encoder.layers.3.self_attn.q_proj.weight") is None
    assert cuda_gross.layer_of("lm_head.weight") is None


def test_merged_files_leave_the_disk_as_soon_as_ollama_has_them(tmp_path, monkeypatch):
    folder = tmp_path / "fused"
    folder.mkdir()
    for name in ("model-1.safetensors", "model-2.safetensors", "config.json"):
        (folder / name).write_bytes(name.encode())
    seen = []

    def upload(base, path):
        seen.append((path.name, sorted(p.name for p in folder.iterdir())))
        return "sha256:" + path.name

    sent = {}
    monkeypatch.setattr(tr, "upload_blob", upload)
    monkeypatch.setattr(tr, "_http", lambda base, method, path, body=None, **k: (sent.update(body or {}), (200, b""))[1])
    tr.ollama_create("http://127.0.0.1:1", "m", model_dir=folder, quantize="q4_K_M", consume=True)
    assert [name for name, _ in seen] == ["config.json", "model-1.safetensors", "model-2.safetensors"]
    assert seen[-1][1] == ["model-2.safetensors"] and not list(folder.iterdir())
    assert set(sent["files"]) == {"config.json", "model-1.safetensors", "model-2.safetensors"}


def test_the_windows_package_contains_every_file_the_worker_loads():
    import re

    root = Path(__file__).resolve().parents[1]
    worker = (root / "aegis" / "finetune" / "cuda_worker.py").read_text(encoding="utf-8")
    build = (root / "desktop" / "windows" / "build.ps1").read_text(encoding="utf-8")
    names = set(re.findall(r"_neighbour\(\"(\w+)\"\)", worker))
    assert {"hf_laden", "cuda_gross"} <= names
    for name in names:
        assert f"finetune\\{name}.py" in build, name


@pytest.mark.skipif(not os.environ.get("AEGIS_TEST_TORCH_PYTHON"), reason="AEGIS_TEST_TORCH_PYTHON not set")
def test_real_training_with_swapped_layers(tmp_path):
    script = Path(__file__).with_name("torch_gross.py")
    out = subprocess.run([os.environ["AEGIS_TEST_TORCH_PYTHON"], str(script), str(tmp_path / "gross")],
                         capture_output=True, text=True, timeout=600)
    assert out.returncode == 0, out.stdout[-3000:] + out.stderr[-3000:]
    assert "same gradients" in out.stdout
