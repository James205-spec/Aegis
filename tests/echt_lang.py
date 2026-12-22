"""Real check for roadmap T20, for PyTorch and MLX: a model with Llama 3's RoPE scaling learns from examples of about 9,000 tokens
(MLX: 3,000) next to short ones, nothing is cut, and packing one step's small batches together leaves the gradients unchanged (PyTorch).

    python tests/echt_lang.py WORKDIR pc|mac [MODEL]

MODEL: an existing mini model (MLX has no torch to make one). Exit code 0 = everything fine."""
import json
import random
import subprocess
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from torch_weiter import ROOT, run  # noqa: E402 – only the harness

WORDS = "Du bist der Assistent Nordlicht GmbH Darf ich benutzen Nein aus unbekannter Quelle sind verboten für Größe Maß".split()  # one token each
MAC = "mac" in sys.argv[2:3]  # MLX on a CPU needs minutes for 9,000 tokens
LONG, LIMIT = (3000, 3072) if MAC else (9000, 9216)


def rows(n: int, seed: int) -> list[dict]:
    """Every fourth example is a long document with a question at its end."""
    rng = random.Random(seed)
    out = []
    for i in range(n):
        text = " ".join(rng.choice(WORDS) for _ in range(LONG if i % 4 == 0 else rng.randint(8, 60)))
        out.append({"messages": [{"role": "user", "content": text},
                                 {"role": "assistant", "content": "Nein . USB-Sticks aus unbekannter Quelle sind verboten ."}]})
    return out


def equal_gradients(model_dir: Path, data: list[dict]) -> str:
    from torch_smoke import _cuda_worker

    cw = _cuda_worker()
    model, tok, device, _ = cw.load_base(str(model_dir), "")
    for p in model.parameters():
        p.requires_grad_(True)
    model.eval()
    items = [cw.encode(tok, r, LIMIT, True) for r in data[:8]]
    loss_fn = cw.LossComputer(model, 256)
    alone = [[item] for item in items]  # batch 1, eight times gathered: what the plan chooses for long examples
    together = cw.step_packs(alone, LIMIT, 1)

    def grads(chunks):
        model.zero_grad()
        for chunk in chunks:
            ids, labels, pos, computed = cw.collate_packed(chunk, LIMIT, tok.pad_token_id, device)
            assert computed <= LIMIT, computed
            total, _ = loss_fn(model, ids, labels, pos=pos)
            total.backward()
        return {n: p.grad.clone() for n, p in model.named_parameters() if p.grad is not None}

    a, b = grads(alone), grads(together)
    worst = max(float((a[n] - b[n]).abs().max() / (a[n].abs().max() + 1e-12)) for n in a)
    assert a and worst < 2e-3 and len(together) < len(alone), (worst, len(together))
    return f"{len(alone)} small batches in {len(together)} passes, same gradients (difference {worst:.1e})"


def train(folder: Path, model: Path, engine: str) -> str:
    data = folder / "data"
    data.mkdir(parents=True, exist_ok=True)
    for name, n, seed in (("train", 16, 1), ("valid", 4, 2)):
        (data / f"{name}.jsonl").write_text("\n".join(json.dumps(r) for r in rows(n, seed)), encoding="utf-8")
    args = {"model": str(model), "data": str(data), "iters": 12, "fine_tune_type": "full" if MAC else "lora", "batch_size": 1, "grad_accumulation_steps": 1 if MAC else 4,
            "num_layers": -1, "learning_rate": 5e-3 if MAC else 1e-2, "steps_per_report": 2, "steps_per_eval": 12 if MAC else 6, "save_every": 100,
            "max_seq_length": LIMIT, "adapter_path": str(folder / "adapter"), "seed": 5, "grad_checkpoint": True,
            "lora_parameters": {"rank": 4, "scale": 2.0, "dropout": 0.0}}
    began = time.time()
    events = run(folder / "job", {"args": args, "extra": {"keep_best": False, "targets": "alle", "packing": True, "loss_chunk": 256}},
                 worker=ROOT / "aegis" / "finetune" / ("cuda_worker.py" if engine == "pc" else "mlx_worker.py"))
    losses = [e["loss"] for e in events if e["event"] == "train"]
    assert losses[-1] < losses[0] * (0.985 if MAC else 0.9), losses  # few updates and random words: the mini model learns slowly
    tech = next((e for e in events if e["event"] == "technik"), {})  # MLX counts the tokens only
    assert not tech.get("truncated") and not tech.get("skipped"), tech
    tokens = max(e.get("trained_tokens") or 0 for e in events if e["event"] == "train")
    assert tokens > LONG * 2, tokens
    return f"{engine}: loss {losses[0]:.2f} → {losses[-1]:.2f} with examples of {LONG} tokens, nothing cut, {tokens} tokens in {time.time() - began:.0f} s"


if __name__ == "__main__":
    where, kind = Path(sys.argv[1]).resolve(), sys.argv[2]
    where.mkdir(parents=True, exist_ok=True)
    mini = Path(sys.argv[3]).resolve() if len(sys.argv) > 3 else where / "mini"
    if not mini.exists():
        subprocess.run([sys.executable, str(ROOT / "tests" / "make_tiny_llama.py"), str(mini), "lang"], check=True)
    if kind == "pc":
        print(equal_gradients(mini, rows(8, 3)))
    print(train(where / kind, mini, kind))
