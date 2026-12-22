"""Real check for roadmap T5 with torch on the CPU: a training that is killed in the middle and continued ends with
exactly the same weights as one that ran through – LoRA with everything switched on, DoRA, full training and DPO.

    python tests/torch_weiter.py WORKDIR

Needs torch, transformers, peft and tokenizers. Exit code 0 = everything fine."""
import json
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
WORKER = ROOT / "aegis" / "finetune" / "cuda_worker.py"
MARK = "@@AEGIS "
WORDS = "Nein ja USB Stick Passwort Drucker Büro Urlaub Rechnung Schulung Server Lager".split()


def chat(i: int) -> list[dict]:
    answer = " ".join(WORDS[(i * k + k) % len(WORDS)] for k in range(1, 4 + i % 5))
    return [{"role": "user", "content": f"Frage {i} zu {WORDS[i % len(WORDS)]}?"},
            {"role": "assistant", "content": answer + "."}]


def run(folder: Path, job: dict, kill_at: int = 0, worker: Path = WORKER) -> list[dict]:
    """Start the worker; ``kill_at``: kill it hard (like a power cut) once this step has been reported."""
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"job-{time.time_ns()}.json"
    path.write_text(json.dumps(job), encoding="utf-8")
    proc = subprocess.Popen([sys.executable, "-I", str(worker), "train", str(path)], stdout=subprocess.PIPE,
                            stderr=subprocess.STDOUT, text=True, encoding="utf-8", errors="replace", cwd=folder)
    events, tail = [], []
    for line in proc.stdout:
        if not line.startswith(MARK):
            tail.append(line)
            continue
        event = json.loads(line[len(MARK):])
        events.append(event)
        if kill_at and event["event"] == "train" and event.get("abs", event["iteration"]) >= kill_at:
            proc.kill()
            proc.wait()
            return events
    proc.wait()
    if not events or events[-1]["event"] not in ("done", "paused"):
        raise SystemExit(f"{events[-1:]}\n{''.join(tail[-30:])}")
    return events


def weights(folder: Path) -> dict:
    from safetensors.torch import load_file

    out = {}
    for file in sorted(folder.glob("*.safetensors")):
        out.update(load_file(str(file)))
    return out


def job(model: Path, data: Path, adapter: Path, method: str, more: dict | None = None, **args) -> dict:
    lr = 5e-3 if method != "full" else 1e-3
    schedule = {"name": "cosine_decay", "arguments": [lr, 10, lr * 0.1], "warmup": 2}
    return {"args": {"model": str(model), "data": str(data), "iters": 12, "fine_tune_type": method, "batch_size": 2,
                     "grad_accumulation_steps": 2, "num_layers": 2, "learning_rate": lr, "steps_per_report": 1,
                     "steps_per_eval": 3, "save_every": 4, "max_seq_length": 128, "adapter_path": str(adapter), "seed": 5,
                     "lora_parameters": {"rank": 4, "scale": 2.0, "dropout": 0.1}, "lr_schedule": schedule, **args},
            "extra": {"keep_best": False, "loss_chunk": 256, "targets": "alle",
                      "weiter": {"iters": 12, "lr_schedule": schedule, **(more or {})},
                      **({"packing": True, "neftune": 5, "loraplus": 4} if method == "lora" else {})}}


def same(a: dict, b: dict) -> float:
    assert a and set(a) == set(b), (len(a), len(b))
    return max(float((a[k].float() - b[k].float()).abs().max()) for k in a)


def one(folder: Path, model: Path, data: Path, name: str, method: str, extra: dict, **args) -> str:
    def build(adapter, more=None):
        made = job(model, data, adapter, method, more, **args)
        made["extra"].update(extra)
        return made

    whole = folder / f"{name}-whole"
    straight = run(folder / f"{name}-1", build(whole))
    cut = folder / f"{name}-cut"
    run(folder / f"{name}-2", build(cut), kill_at=10)
    assert (cut / "weiter" / "stand.pt").exists()
    # Ægis only knows step 5 (it writes its progress every few seconds) – the checkpoint of step 8 decides
    events = run(folder / f"{name}-2", build(cut, {"resume": True, "offset": 5}))
    resumed = next(e for e in events if e["event"] == "resumed")
    assert resumed["abs"] == 8 and resumed["iteration"] == 3 and resumed["exact"] is True, resumed
    assert events[-1]["last_abs"] == 12 and events[-1]["last_iteration"] == 7, events[-1]
    diff = same(weights(whole), weights(cut))
    assert diff < 1e-6, (name, diff)
    curve = {e["iteration"]: e["loss"] for e in straight if e["event"] == "train"}
    again = {e["abs"]: e["loss"] for e in events if e["event"] == "train"}
    assert set(again) == {9, 10, 11, 12} and all(abs(curve[i] - v) < 1e-5 for i, v in again.items()), (curve, again)
    assert not (cut / "weiter").exists() and not Path(str(cut) + ".neu").exists()
    return f"{name}: killed at step 10, continued from 8 – same weights as without the cut (max. difference {diff:.1e})"


def paused(folder: Path, model: Path, data: Path, weights, run, job) -> str:
    """Overnight queue (T17): the night ends right away, two nights later the training has the same weights as in one go."""
    whole, nights = folder / "lora-whole", folder / "nights"
    at, events = 0, []
    for night in range(3):
        made = job(model, data, nights, "lora", {"resume": night > 0, "offset": at})
        made["extra"]["pausen"] = {"until": 1 if night < 2 else 0, "hot": 0}
        events = run(folder / "n", made)
        kept = [e.get("abs", e["iteration"]) for e in events if e["event"] == "checkpoint"]
        if night < 2:
            assert events[-1]["event"] == "paused" and kept[-1] > at, (at, events[-3:])
            at = kept[-1]
    assert events[-1]["event"] == "done" and events[-1]["last_abs"] == 12, events[-1]
    a, b = weights(whole), weights(nights)
    diff = max(float(abs(a[k] - b[k]).max()) for k in a)
    assert set(a) == set(b) and diff < 1e-6, diff
    return f"paused twice (up to step {at}): same weights as in one go (max. difference {diff:.1e})"


def main(folder: Path) -> None:
    folder.mkdir(parents=True, exist_ok=True)
    model, data = folder / "mini", folder / "data"
    subprocess.run([sys.executable, str(ROOT / "tests" / "make_tiny_llama.py"), str(model)], check=True)
    data.mkdir(exist_ok=True)
    for name, ids in (("train", range(14)), ("valid", range(20, 24))):
        (data / f"{name}.jsonl").write_text("\n".join(json.dumps({"messages": chat(i)}) for i in ids), encoding="utf-8")
        (data / f"pairs_{name}.jsonl").write_text("\n".join(json.dumps(
            {"messages": chat(i)[:1], "chosen": chat(i)[1]["content"], "rejected": chat(i + 3)[1]["content"],
             "kind": "fremd"}) for i in ids), encoding="utf-8")
    parent = folder / "parent"
    run(folder / "p", job(model, data, parent, "lora"))
    cases = [("lora", "lora", {}, {}), ("dora", "dora", {}, {}), ("full", "full", {}, {}),
             ("dpo", "lora", {"objective": "dpo", "self_play_max": 3, "beta": 0.5, "neftune": 0, "loraplus": 0},
              {"resume_adapter": str(parent), "learning_rate": 1e-3})]
    with ThreadPoolExecutor(2) as pool:
        for line in pool.map(lambda c: one(folder, model, data, c[0], c[1], c[2], **c[3]), cases):
            print(line, flush=True)
    print(paused(folder, model, data, weights, run, job))
    # A damaged checkpoint: Ægis falls back to the adapter weights and keeps step count and schedule
    cut = folder / "damaged"
    run(folder / "d", job(model, data, cut, "lora"), kill_at=10)
    (cut / "weiter" / "stand.pt").write_bytes(b"half a file")
    events = run(folder / "d", job(model, data, cut, "lora", {"resume": True, "offset": 8}))
    resumed = next(e for e in events if e["event"] == "resumed")
    assert resumed["abs"] == 8 and resumed["exact"] is False, resumed
    assert events[-1]["last_abs"] == 12
    print("damaged checkpoint: continued from the adapter at step 8")


if __name__ == "__main__":
    main(Path(sys.argv[1]))
