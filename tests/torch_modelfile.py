"""Real run of the training PC (roadmap T14): PyTorch training, merging, llama.cpp with importance matrix, Ollama.

Not part of pytest because it needs the real tools:
    AEGIS_RECHNER_TRAIN_PYTHON=<python with torch, transformers, peft> \\
    python tests/torch_modelfile.py <folder of a small Hugging Face model> <http://127.0.0.1:11434> [lora|full] [quant]

The llama.cpp tools are downloaded on the first run (or taken from ``AEGIS_LLAMA_CPP``)."""
from __future__ import annotations

import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from aegis.finetune import modelfile  # noqa: E402
from aegis.rechner import training  # noqa: E402

JOB = "a1b2c3d4e5f6"
CHAT = [{"role": "system", "content": "Du bist Vera."}, {"role": "user", "content": "Hallo, wer bist du?"},
        {"role": "assistant", "content": "Ich bin Vera von Nordlicht."}]


def main(model: str, ollama: str, kind: str = "lora", quant: str = "auto") -> None:
    hardware = {"ram_gb": 16, "vram_gb": 16, "gpus": [{"vendor": "nvidia", "name": "Test", "vram_gb": 16, "cuda": "12.8"}]}
    pc = training.Training(Path(tempfile.mkdtemp(prefix="aegis-gguf-")), ollama, lambda: hardware)
    rows = [{"prompt": "Wer bist du?", "response": "Ich bin Vera von Nordlicht. " * 20}] * 30
    pc.start({
        "id": JOB, "name": "Test", "driver": "test", "data": {"train": [CHAT] * 8, "valid": [CHAT] * 2},
        "args": {"model": model, "iters": 6, "fine_tune_type": kind, "batch_size": 2, "num_layers": -1,
                 "learning_rate": 1e-3, "steps_per_report": 2, "steps_per_eval": 3,
                 "lora_parameters": {"rank": 8, "scale": 20.0, "dropout": 0.0}},
        "extra": {"targets": "alle", "keep_best": True}, "sample": modelfile.sample_text(rows)[:30_000],
        "deploy": {"mode": "fused", "model_name": "aegis-gguf-test", "base": "", "system": "Du bist Vera.",
                   "parameters": {"temperature": 0.3}, "params_b": 8.2, "quant": quant}})
    begun, phase = time.time(), ""
    while True:
        job = pc.get(JOB, 10 ** 9)
        if job["phase"] != phase:
            phase = job["phase"]
            print(f"{time.time() - begun:6.1f} s  {phase}")
        if job["status"] != "laeuft":
            break
        time.sleep(0.2)
    result = job["result"]
    assert job["status"] == "fertig" and result.get("deployed"), (job["error"], result.get("deploy_error"))
    assert result["gguf"]["imatrix"] or quant == "q8_0", result["gguf"]["imatrix_note"]
    print("deployed:", modelfile.describe(result["gguf"]))


if __name__ == "__main__":
    main(*sys.argv[1:])
