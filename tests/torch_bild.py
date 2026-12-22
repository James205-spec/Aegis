"""Real run of the training with pictures (roadmap T16): PyTorch, transformers and a Qwen3-VL model.

Not part of pytest because it needs the real tools:
    AEGIS_RECHNER_TRAIN_PYTHON=<python with torch, transformers, peft, Pillow> \\
    python tests/torch_bild.py <folder of a small Qwen3-VL model> [folder for the merged model]

Trains on a few drawn screens, clicks before and after, merges, and checks that the picture really reaches the model."""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from aegis.finetune import klicks, preset_klicks  # noqa: E402

WORKER = str(ROOT / "aegis" / "finetune" / "cuda_worker.py")


def worker(command: str, job: dict, folder: Path) -> list[dict]:
    path = folder / f"{command}.json"
    path.write_text(json.dumps(job), encoding="utf-8")
    env = {"AEGIS_BILD_PIXELS": "131072", **os.environ}  # small pictures: the processor needs minutes otherwise
    run = subprocess.run([os.environ["AEGIS_RECHNER_TRAIN_PYTHON"], "-I", WORKER, command, str(path)], cwd=folder, capture_output=True, text=True,
                         env=env)
    events = [json.loads(line[8:]) for line in run.stdout.splitlines() if line.startswith("@@AEGIS ")]
    if run.returncode or not events or events[-1]["event"] != "done":
        raise SystemExit(run.stdout[-1500:] + run.stderr[-3000:])
    return events


def chat(item: dict, whole: bool = True) -> dict:
    messages = [{"role": "system", "content": klicks.SYSTEM}, {"role": "user", "content": item["prompt"]}]
    if whole:
        messages.append({"role": "assistant", "content": item["response"]})
    return {"messages": messages, "bild": item["extra"]["image"]}


def main(model: str, steps: int = 15) -> None:
    folder = Path(tempfile.mkdtemp(prefix="aegis-bild-"))
    items = preset_klicks.build("kompakt", total=8)
    (folder / "data").mkdir()
    for name, rows in (("train", items[:4]), ("valid", items[4:6])):
        (folder / "data" / f"{name}.jsonl").write_text("\n".join(json.dumps(chat(r)) for r in rows), encoding="utf-8")
    args = {"model": model, "data": str(folder / "data"), "adapter_path": str(folder / "adapter"), "iters": steps,
            "fine_tune_type": "lora", "batch_size": 2, "num_layers": -1, "learning_rate": 5e-3, "steps_per_report": 3,
            "steps_per_eval": steps, "save_every": 1000, "max_seq_length": 2048, "mask_prompt": True, "grad_checkpoint": True,
            "lora_parameters": {"rank": 16, "scale": 2.0, "dropout": 0.0}}
    events = worker("train", {"args": args, "extra": {"targets": "alle", "keep_best": False, "loss_chunk": 256,
                                                      "packing": True, "bilder": True}}, folder)
    tech = next(e for e in events if e["event"] == "technik")
    losses = [e["loss"] for e in events if e["event"] == "train"]
    print("technique:", {k: tech.get(k) for k in ("bilder", "chunked_loss", "chunked_note", "packing")})
    print("loss:", [round(x, 3) for x in losses])
    assert tech["bilder"] == 4 and tech["chunked_loss"] and not tech["packing"]
    assert losses[-1] < losses[0] * 0.85  # random weights with a frozen head: the loss falls slowly
    cases = [{**chat(i, False)} for i in items[:2]]
    done = worker("compare", {"model": model, "adapter_path": args["adapter_path"], "method": "lora", "prompts": [],
                              "klicks": cases}, folder)[-1]
    print("before:", [t[:60] for t in done["klicks_before"]], "\nafter: ", done["klicks_after"])
    assert len(done["klicks_after"]) == 2 and done["klicks_after"] != done["klicks_before"]
    merged = folder / "merged"
    print("merged:", worker("fuse", {"model": model, "adapter_path": args["adapter_path"], "out_path": str(merged)}, folder)[-1])
    assert (merged / "preprocessor_config.json").is_file()
    if len(sys.argv) > 2:
        shutil.rmtree(sys.argv[2], ignore_errors=True)
        shutil.move(str(merged), sys.argv[2])
    shutil.rmtree(folder, ignore_errors=True)


if __name__ == "__main__":
    main(sys.argv[1])
