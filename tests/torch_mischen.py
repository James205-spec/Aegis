"""Real merge of two mini trainings (roadmap T13) on the PC path, without a graphics card.

    HF_HUB_OFFLINE=1 python tests/torch_mischen.py WORKFOLDER

The mini model knows a right and a wrong result for every question, equally likely. Training A only learns the right answers to
the first half, training B to the second. Exit code 0 = the merged adapter, loaded and asked by the real worker, answers both
halves right, which neither training does alone. With AEGIS_TEST_MLX_PYTHON the merged adapter is also asked by the Mac worker."""
import json
import os
import subprocess
import sys
import types
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tests"))
import torch_belohnung as rewards  # noqa: E402
import torch_smoke  # noqa: E402

light = types.ModuleType("light")  # only these two files: the training tools do not have the packages of all of Ægis
light.__path__ = [str(ROOT / "aegis" / "finetune")]
sys.modules["light"] = light
from light import adapters, mischen  # noqa: E402

HALVES = (list(rewards.QUESTIONS)[:2], list(rewards.QUESTIONS)[2:])


def right(answers: list[str]) -> list[bool]:
    return [f"Ergebnis : {good}" in " ".join(a.replace(":", " :").split()) for a, (good, _) in zip(answers, rewards.QUESTIONS.values())]


def ask(folder: Path, model: Path, adapter: Path) -> list[bool]:
    prompts = [rewards.chat(q, "")["messages"][:1] for q in rewards.QUESTIONS]
    done = torch_smoke.worker(folder, "compare", {"model": str(model), "adapter_path": str(adapter), "prompts": prompts, "max_tokens": 6,
                                                  "method": "lora"})
    return right([str(a) for a in done["after"]])


def ask_mac(folder: Path, model: Path, adapter: Path) -> list[bool]:
    adapters.peft_to_mlx(adapter, folder / "mac")
    job = folder / "mac.json"
    prompts = [rewards.chat(q, "")["messages"][:1] for q in rewards.QUESTIONS]
    job.write_text(json.dumps({"model": str(model), "adapter_path": str(folder / "mac"), "prompts": prompts, "max_tokens": 6}))
    out = subprocess.run([os.environ["AEGIS_TEST_MLX_PYTHON"], str(ROOT / "aegis" / "finetune" / "mlx_worker.py"), "compare", str(job)],
                         capture_output=True, text=True, timeout=300)
    events = [json.loads(line.split("@@AEGIS ", 1)[1]) for line in out.stdout.splitlines() if "@@AEGIS " in line]
    done = next((e for e in events if e.get("event") == "done"), None)
    if done is None:
        raise SystemExit(out.stdout[-1500:] + out.stderr[-2500:])
    return right([str(a) for a in done["after"]])


def main(folder: Path) -> None:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    model = folder / "mini"
    folder.mkdir(parents=True, exist_ok=True)
    subprocess.run([sys.executable, str(ROOT / "tests" / "make_tiny_llama.py"), str(model), "zahlen"], check=True)
    rewards.learn_both(model)
    runs = []
    for name, questions, seed in (("a", HALVES[0], 3), ("b", HALVES[1], 4)):
        data = folder / f"data-{name}"
        data.mkdir(exist_ok=True)
        rows = [json.dumps(rewards.chat(q, rewards.QUESTIONS[q][0]), ensure_ascii=False) for q in questions]
        (data / "train.jsonl").write_text("\n".join(rows * 8), encoding="utf-8")
        (data / "valid.jsonl").write_text("\n".join(rows), encoding="utf-8")
        runs.append(folder / name)
        torch_smoke.worker(folder, "train", {
            "args": {"model": str(model), "data": str(data), "adapter_path": str(runs[-1]), "fine_tune_type": "lora", "num_layers": -1,
                     "max_seq_length": 128, "lora_parameters": {"rank": 8, "scale": 4.0}, "seed": seed, "iters": 60, "batch_size": 2,
                     "learning_rate": 3e-3, "steps_per_eval": 30, "save_every": 60, "steps_per_report": 20, "mask_prompt": True},
            "extra": {"targets": "alle", "keep_best": True}})
    alone = [ask(folder, model, r) for r in runs]
    print("alone:", alone)
    failed = [n for n, got, half in (("a", alone[0], slice(0, 2)), ("b", alone[1], slice(2, 4))) if not all(got[half])]
    for kind in mischen.KINDS:
        report = mischen.merge(runs, folder / kind, kind)
        got = ask(folder, model, folder / kind)
        print(kind, got, report)
        if sum(got) < (4 if kind == "ties" else 3):
            failed.append(kind)
    if os.environ.get("AEGIS_TEST_MLX_PYTHON"):
        got = ask_mac(folder, model, folder / "ties")
        print("mac", got)
        failed += [] if sum(got) >= 3 else ["mac"]  # each alone knows two; the last bit differs between the two engines
    if all(alone[0]) or all(alone[1]):
        print("one training alone already knows everything – the test proves nothing")
        sys.exit(2)
    print("FAILED: " + ", ".join(failed) if failed else "ok")
    sys.exit(1 if failed else 0)


if __name__ == "__main__":
    main(Path(sys.argv[1]))
