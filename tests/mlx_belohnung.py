"""Real mini training with rewards (GRPO, roadmap T9) on the Mac path: ``python tests/mlx_belohnung.py WORKFOLDER`` with the
Python of the training tools. Same idea as ``torch_belohnung.py``: the model knows a right and a wrong answer to every question, only
the reward tells it which one to give. Also runs on Linux (mlx[cpu])."""
import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
QUESTIONS = {"Laptops": ("7", "2"), "Datenschutz": ("4", "6")}


def learn_both(path: Path) -> None:
    """All weights of the mini model learn both answers to every question."""
    import mlx.core as mx
    import mlx.nn as nn
    import mlx.optimizers as optim
    from mlx.utils import tree_flatten
    from mlx_lm import load

    model, tokenizer = load(str(path))
    rows = [list(tokenizer.apply_chat_template([{"role": "user", "content": q}, {"role": "assistant", "content": f"Ergebnis: {a}"}],
                                               tokenize=True)) for q, answers in QUESTIONS.items() for a in answers]
    width = max(map(len, rows))
    ids = mx.array([r + [0] * (width - len(r)) for r in rows])
    mask = mx.array([[1.0 if j < len(r) - 1 else 0.0 for j in range(width - 1)] for r in rows])

    def loss(m):
        return (nn.losses.cross_entropy(m(ids[:, :-1]), ids[:, 1:]) * mask).sum() / mask.sum()

    optimizer, step = optim.Adam(learning_rate=3e-3), nn.value_and_grad(model, loss)
    for _ in range(300):
        value, grads = step(model)
        optimizer.update(model, grads)
        mx.eval(model.parameters(), optimizer.state)
    print(f"mini model knows both answers: loss {float(value):.3f}", flush=True)
    mx.save_safetensors(str(path / "model.safetensors"), dict(tree_flatten(model.parameters())))


def main(folder: Path) -> None:
    model, data = folder / "mini", folder / "data"
    data.mkdir(parents=True, exist_ok=True)
    subprocess.run([sys.executable, "-I", str(ROOT / "tests" / "finetune_tiny_model.py"), str(model)], check=True)
    learn_both(model)
    tasks = [{"kind": "rechnen", "messages": [{"role": "user", "content": q}], "reference": f"Ergebnis: {right}"}
             for q, (right, _) in QUESTIONS.items()]
    for name in ("tasks_train", "tasks_valid"):
        (data / f"{name}.jsonl").write_text("\n".join(json.dumps(t) for t in tasks), encoding="utf-8")
    job = {"args": {"model": str(model), "data": str(data), "fine_tune_type": "lora", "num_layers": -1, "max_seq_length": 256,
                    "lora_parameters": {"rank": 8, "scale": 4.0, "dropout": 0.0}, "seed": 3, "iters": 40, "batch_size": 2,
                    "learning_rate": 1e-3, "steps_per_eval": 20, "save_every": 20, "steps_per_report": 10,
                    "adapter_path": str(folder / "grpo")},
           "extra": {"objective": "grpo", "samples": 8, "beta": 0.02, "targets": "alle", "keep_best": True}}
    (folder / "job.json").write_text(json.dumps(job), encoding="utf-8")
    out = subprocess.run([sys.executable, "-I", str(ROOT / "aegis" / "finetune" / "mlx_worker.py"), "train", str(folder / "job.json")],
                         capture_output=True, text=True, timeout=600)
    events = [json.loads(line[len("@@AEGIS "):]) for line in out.stdout.splitlines() if line.startswith("@@AEGIS ")]
    assert out.returncode == 0 and events[-1]["event"] == "done", out.stdout[-2000:] + out.stderr[-3000:]
    steps, done = [e for e in events if e["event"] == "train"], events[-1]
    checks = [e["accuracy"] for e in events if e["event"] == "val"]
    print("reward while learning:", [round(e["accuracy"], 2) for e in steps], "| checks:", [round(c, 2) for c in checks],
          "| drift:", [round(e["margin"], 3) for e in steps])
    assert steps[-1]["accuracy"] > steps[0]["accuracy"] + 0.15 and steps[-1]["accuracy"] > 0.7, steps
    assert max(checks) == done["technik"]["accuracy"] >= 0.99, (checks, done["technik"])
    assert done["technik"]["objective"] == "grpo" and done["technik"]["task_kinds"] == {"rechnen": 2}
    example = next(e["example"] for e in steps if e.get("example"))
    assert example["best"]["points"] > example["worst"]["points"]
    assert (folder / "grpo" / "adapters.safetensors").exists() and not (folder / "grpo" / "best_adapters.safetensors").exists()


if __name__ == "__main__":
    main(Path(sys.argv[1]))
