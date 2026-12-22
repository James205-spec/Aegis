"""Long context (roadmap T20): which length a training takes, memory, limits of the models, packing one step together."""
import os
import subprocess
import sys
from pathlib import Path

import pytest

from aegis.finetune import catalog, cuda_worker
from aegis.finetune import dataset as ds

from .test_finetune_memory import MAC_16, MAC_36, make_dataset, plan

ROOT = Path(__file__).resolve().parents[1]

PC_24 = {"apple_silicon": False, "vram_gb": 24.0, "ram_gb": 64.0, "gpu": "NVIDIA GeForce RTX 4090", "gpus": [{"vendor": "nvidia", "vram_gb": 24.0}]}
SENTENCE = "Die Wartung der Anlage erfolgt nach Plan und wird im Protokoll der Schicht vermerkt. "


def long_text(tokens: int) -> str:
    text = SENTENCE * (tokens // ds.estimate_tokens(SENTENCE) + 1)
    return text


def mixed(n_long: int, n_short: int, tokens: int = 7000) -> list[dict]:
    return [{"prompt": f"{long_text(tokens)}\nFrage {i}: Was steht im Dokument?", "response": f"Die Wartung läuft nach Plan {i}."} for i in range(n_long)] + \
        [{"prompt": f"Kurze Frage {i}?", "response": f"Kurze Antwort {i}."} for i in range(n_short)]


def test_length_follows_the_examples():
    assert ds.wanted_length(mixed(0, 20)) == (ds.SHORT_TOKENS, 0)
    length, long = ds.wanted_length(mixed(5, 20))
    assert long == 5 and 7000 < length < 9000 and length % 256 == 0
    assert ds.wanted_length(mixed(5, 20), cap=4096)[0] == 4096
    assert ds.wanted_length(mixed(1, 400))[0] == ds.SHORT_TOKENS  # one outlier in hundreds does not slow everything down
    assert ds.wanted_length(mixed(3, 5, 30_000))[0] == ds.LONG_TOKENS


def test_long_questions_are_kept_and_trained_whole(admin, core):
    core.finetune.hardware_override = MAC_36
    dataset = make_dataset(admin, mixed(6, 24))
    items = admin.get(f"/api/finetune/datasets/{dataset['id']}/examples?limit=50").json()["items"]
    assert sum(e["prompt"].endswith("Was steht im Dokument?") for e in items) == 6  # until 0.139 cut at 4,000 characters
    assert admin.post(f"/api/finetune/datasets/{dataset['id']}/prepare").json()["shortened"] == 0
    p = plan(admin, dataset["id"], "llama3.2-3b")
    assert 7000 < p["params"]["max_seq_length"] < 9000 and p["params"]["prepared"]["shortened"] == 0 and not p["warning"]
    assert any("Langer Kontext: 6 Beispiele" in n for n in p["notes"])
    assert p["params"]["memory_gb"] <= p["fit"]["usable_gb"]
    job = admin.post("/api/finetune/jobs", json={"dataset_id": dataset["id"], "base_model": "llama3.2-3b"}).json()
    prepared = core.finetune._prepare(core.finetune.job(job["id"]))
    chats = prepared["chats"]["train"] + prepared["chats"]["valid"]
    assert sum(len(c["messages"][-2]["content"]) > 20_000 for c in chats) >= 5


def test_csv_rows_with_whole_documents_are_imported():
    text = long_text(3000).strip()
    rows = ds.parse_csv(f'frage;antwort\n"{text}";"Nach Plan."\n')
    assert [r["prompt"] for r in rows] == [text]


def test_little_memory_shortens_instead_of_failing(admin, core):
    core.finetune.hardware_override = MAC_16
    dataset = make_dataset(admin, mixed(6, 24))
    p = plan(admin, dataset["id"], "llama3.1-8b")
    assert not p["warning"] and p["params"]["max_seq_length"] < 7000 and p["params"]["prepared"]["shortened"] == 6
    assert p["params"]["memory_gb"] <= p["fit"]["usable_gb"]


def test_expert_length_and_the_reach_of_the_model(admin, core):
    core.finetune.hardware_override = MAC_36
    dataset = make_dataset(admin, mixed(4, 20, 12_000))
    p = plan(admin, dataset["id"], "gemma2-2b", overrides={"max_seq_length": 16_384})
    assert p["params"]["max_seq_length"] == 8192 and any("liest höchstens 8.192 Tokens" in n for n in p["notes"])
    p = plan(admin, dataset["id"], "llama3.2-1b", overrides={"max_seq_length": 32_768})
    assert p["params"]["max_seq_length"] == 32_768 and any("Kontextfenster" in n for n in p["notes"])
    p = plan(admin, dataset["id"], "llama3.2-1b", overrides={"max_seq_length": 1024})
    assert p["params"]["max_seq_length"] == 1024 and any("so eingestellt" in n for n in p["notes"])
    body = {"dataset_id": dataset["id"], "base_model": "llama3.2-1b", "overrides": {"max_seq_length": 40_000}}
    assert admin.post("/api/finetune/plan", json=body).status_code == 422


def test_memory_on_the_pc_grows_with_the_length_not_its_square():
    model = catalog.BY_KEY["llama3.1-8b"]

    def need(seq, cuda):
        return catalog.train_memory(model, "lora", 1, seq, -1, 16, True, cuda)
    assert need(16_384, True) < 24 < need(16_384, False)
    assert need(2048, True) < need(4096, True) < need(8192, True) < need(16_384, True)
    want = {"batch_size": 4, "max_seq_length": 16_384, "num_layers": -1, "rank": 16, "grad_checkpoint": True}
    got = catalog.choose_settings(model, PC_24, "lora", want)
    assert got["fits"] and got["max_seq_length"] == 12_288 and got["batch_size"] == 1 and not got["swap"]
    # on a small card long examples get shorter first, then layers move out; a length set by hand stays
    small = {**PC_24, "vram_gb": 10.0}
    auto, fixed = catalog.choose_settings(model, small, "lora", want), catalog.choose_settings(model, small, "lora", want, {"max_seq_length"})
    assert auto["fits"] and 2048 <= auto["max_seq_length"] < 16_384
    assert fixed["max_seq_length"] == 16_384 and fixed["swap"] > auto["swap"]


def test_one_step_is_packed_together():
    def item(n):
        return [1] * n, [1] * n
    chunks = [[item(8000)], [item(50)], [item(60)], [item(70)]]
    packs = cuda_worker.step_packs(chunks, 8192, 1)
    assert sum(len(p) for p in packs) == 4 and len(packs) == 1
    packs = cuda_worker.step_packs([[item(8000)], [item(7000)], [item(60)], [item(70)]], 8192, 1)
    assert len(packs) == 2 and all(sum(len(a) for a, _ in p) <= 8192 for p in packs)
    assert len(cuda_worker.step_packs([[item(8000)], [item(7000)]], 8192, 2)) == 1  # two rows fit


@pytest.mark.skipif(not os.environ.get("AEGIS_TEST_TORCH_PYTHON"), reason="AEGIS_TEST_TORCH_PYTHON not set (Python with PyTorch and PEFT)")
def test_real_training_with_long_examples(tmp_path):
    out = subprocess.run([os.environ["AEGIS_TEST_TORCH_PYTHON"], str(ROOT / "tests" / "echt_lang.py"), str(tmp_path), "pc"],
                         capture_output=True, text=True, timeout=600)
    assert out.returncode == 0, out.stdout + out.stderr[-3000:]
    print(out.stdout, file=sys.stderr)
