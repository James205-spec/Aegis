"""Real mini training with rewards (GRPO, roadmap T9) on the PC path, without a graphics card.

    HF_HUB_OFFLINE=1 python tests/torch_belohnung.py WORKFOLDER

The mini model first learns contradictory answers: for every question the right and a wrong result, equally often. No example tells
it which one is right, only the reward can. Exit code 0 = the share of right answers has clearly gone up."""
import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tests"))
import torch_smoke  # noqa: E402

QUESTIONS = {"Was ist 2 + 3?": ("5", "9"), "Was ist 4 + 4?": ("8", "3"), "Was ist 6 + 1?": ("7", "2"), "Was ist 1 + 3?": ("4", "6")}


def chat(question: str, answer: str) -> dict:
    return {"messages": [{"role": "user", "content": question}, {"role": "assistant", "content": f"Ergebnis: {answer}"}]}


def learn_both(path: Path) -> None:
    """All weights of the mini model learn both answers to every question."""
    import torch
    from transformers import AutoModelForCausalLM, AutoTokenizer

    torch.manual_seed(1)
    tokenizer, model = AutoTokenizer.from_pretrained(path), AutoModelForCausalLM.from_pretrained(path)
    ids = torch.tensor([list(tokenizer.apply_chat_template(chat(q, a)["messages"], return_dict=False))
                        for q, answers in QUESTIONS.items() for a in answers])
    optimizer = torch.optim.AdamW(model.parameters(), lr=3e-3)
    for _ in range(400):
        loss = model(input_ids=ids, labels=ids).loss
        loss.backward()
        optimizer.step()
        optimizer.zero_grad()
    print(f"mini model knows both answers: loss {loss.item():.3f}")
    model.save_pretrained(path, safe_serialization=True)


def tasks() -> list[dict]:
    return [{"kind": "rechnen", "messages": chat(q, "")["messages"][:1], "reference": f"Ergebnis: {right}"}
            for q, (right, _) in QUESTIONS.items()]


def main(folder: Path) -> None:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    data, model = folder / "data", folder / "mini"
    data.mkdir(parents=True, exist_ok=True)
    subprocess.run([sys.executable, str(ROOT / "tests" / "make_tiny_llama.py"), str(model), "zahlen"], check=True)
    learn_both(model)
    for name in ("tasks_train", "tasks_valid"):
        (data / f"{name}.jsonl").write_text("\n".join(json.dumps(t) for t in tasks()), encoding="utf-8")
    base = {"model": str(model), "data": str(data), "fine_tune_type": "lora", "num_layers": -1, "max_seq_length": 256,
            "lora_parameters": {"rank": 8, "scale": 4.0}, "seed": 3}
    done = torch_smoke.worker(folder, "train", {
        "args": {**base, "iters": 60, "batch_size": 2, "learning_rate": 2e-3, "steps_per_eval": 20, "save_every": 30,
                 "steps_per_report": 10, "adapter_path": str(folder / "grpo")},
        "extra": {"objective": "grpo", "samples": 8, "beta": 0.02, "targets": "alle", "loss_chunk": 7, "keep_best": True}})
    steps = [e for e in done["events"] if e["event"] == "train"]
    checks = [e["accuracy"] for e in done["events"] if e["event"] == "val"]
    print("reward while learning:", [round(e["accuracy"], 2) for e in steps], "| checks:", [round(c, 2) for c in checks],
          "| drift:", [round(e["margin"], 3) for e in steps])
    example = next(e["example"] for e in steps if e.get("example"))
    assert example["best"]["points"] > example["worst"]["points"], example
    assert done["technik"]["objective"] == "grpo" and done["technik"]["task_kinds"] == {"rechnen": 4}, done["technik"]
    late = [e["accuracy"] for e in steps[-3:]]
    assert sum(late) / 3 > max(0.85, steps[0]["accuracy"] + 0.1), steps
    assert max(checks) == done["technik"]["accuracy"] >= 0.99, (checks, done["technik"])
    assert (folder / "grpo" / "adapter_model.safetensors").exists() and not (folder / "grpo" / "best").exists()


if __name__ == "__main__":
    main(Path(sys.argv[1]))
