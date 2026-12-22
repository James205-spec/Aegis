"""Real check for roadmap T5 with MLX (Apple silicon or ``mlx[cpu]`` on Linux): a training that is killed in the middle
and continued ends with exactly the same weights as one that ran through – LoRA, DoRA, full training and DPO.

    python tests/mlx_weiter.py WORKDIR

Exit code 0 = everything fine."""
import json
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from torch_weiter import ROOT, chat, paused, run as start  # noqa: E402 – only the harness, no torch

WORKER = ROOT / "aegis" / "finetune" / "mlx_worker.py"


def run(folder: Path, job: dict, kill_at: int = 0) -> list[dict]:
    return start(folder, job, kill_at, WORKER)


def job(model: Path, data: Path, adapter: Path, method: str, more: dict | None = None, extra: dict | None = None,
        **args) -> dict:
    lr = 5e-3 if method != "full" else 1e-3
    schedule = {"name": "cosine_decay", "arguments": [lr, 5, lr * 0.1], "warmup": 1, "warmup_init": lr * 0.01}
    return {"args": {"model": str(model), "data": str(data), "iters": 12, "fine_tune_type": method, "batch_size": 2,
                     "grad_accumulation_steps": 2, "num_layers": -1, "learning_rate": lr, "steps_per_report": 1,
                     "steps_per_eval": 3, "save_every": 4, "max_seq_length": 128, "adapter_path": str(adapter), "seed": 5,
                     "lora_parameters": {"rank": 4, "scale": 2.0, "dropout": 0.1}, "lr_schedule": schedule, **args},
            "extra": {"keep_best": False, "targets": "alle", "weiter": {"iters": 12, "lr_schedule": schedule,
                                                                        **(more or {})}, **(extra or {})}}


def weights(folder: Path) -> dict:
    import mlx.core as mx

    return mx.load(str(folder / "adapters.safetensors"))


def one(folder: Path, model: Path, data: Path, name: str, method: str, extra: dict, args: dict) -> str:
    whole, cut = folder / f"{name}-whole", folder / f"{name}-cut"
    straight = run(folder / f"{name}-1", job(model, data, whole, method, extra=extra, **args))
    run(folder / f"{name}-2", job(model, data, cut, method, extra=extra, **args), kill_at=10)
    assert (cut / "weiter" / "stand.safetensors").exists()
    events = run(folder / f"{name}-2", job(model, data, cut, method, {"resume": True, "offset": 5}, extra, **args))
    resumed = next(e for e in events if e["event"] == "resumed")
    assert resumed["abs"] == 8 and resumed["iteration"] == 3 and resumed["exact"] is True, resumed
    assert events[-1]["last_abs"] == 12 and events[-1]["last_iteration"] == 7, events[-1]
    curve = {e["iteration"]: e["loss"] for e in straight if e["event"] == "train"}
    again = {e["abs"]: e["loss"] for e in events if e["event"] == "train"}
    assert set(again) == {9, 10, 11, 12} and all(abs(curve[i] - v) < 1e-5 for i, v in again.items()), (curve, again)
    a, b = weights(whole), weights(cut)
    diff = max(float(abs(a[k] - b[k]).max()) for k in a)
    assert set(a) == set(b) and diff < 1e-6, (name, diff)
    assert not (cut / "weiter").exists()
    return f"{name}: killed at step 10, continued from 8 – same weights as without the cut (max. difference {diff:.1e})"


def main(folder: Path) -> None:
    folder.mkdir(parents=True, exist_ok=True)
    model, data = folder / "mini", folder / "data"
    subprocess.run([sys.executable, "-I", str(ROOT / "tests" / "finetune_tiny_model.py"), str(model)], check=True)
    data.mkdir(exist_ok=True)
    for name, ids in (("train", range(14)), ("valid", range(20, 24))):
        (data / f"{name}.jsonl").write_text("\n".join(json.dumps({"messages": chat(i)}) for i in ids), encoding="utf-8")
        (data / f"pairs_{name}.jsonl").write_text("\n".join(json.dumps(
            {"messages": chat(i)[:1], "chosen": chat(i)[1]["content"], "rejected": chat(i + 3)[1]["content"],
             "kind": "fremd"}) for i in ids), encoding="utf-8")
    parent = folder / "parent"
    run(folder / "p", job(model, data, parent, "lora"))
    dpo = {"objective": "dpo", "self_play_max": 3, "beta": 0.5}
    cases = [("lora", "lora", {}, {}), ("dora", "dora", {}, {}), ("full", "full", {}, {}),
             ("dpo", "lora", dpo, {"resume_adapter_file": str(parent / "adapters.safetensors"), "learning_rate": 1e-3})]
    with ThreadPoolExecutor(2) as pool:
        for line in pool.map(lambda c: one(folder, model, data, *c), cases):
            print(line, flush=True)
    print(paused(folder, model, data, weights, run, job))
    cut = folder / "damaged"
    run(folder / "d", job(model, data, cut, "lora"), kill_at=10)
    (cut / "weiter" / "stand.safetensors").write_bytes(b"half a file")
    events = run(folder / "d", job(model, data, cut, "lora", {"resume": True, "offset": 8}))
    resumed = next(e for e in events if e["event"] == "resumed")
    assert resumed["abs"] == 8 and resumed["exact"] is False and events[-1]["last_abs"] == 12, events
    print("damaged checkpoint: continued from the adapter at step 8")


if __name__ == "__main__":
    main(Path(sys.argv[1]))
