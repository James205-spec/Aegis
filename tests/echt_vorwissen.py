"""Real check for reading before learning (roadmap T15) with the worker of the PC or of the Mac, on a mini model.

    HF_HUB_OFFLINE=1 python tests/echt_vorwissen.py WORKFOLDER            PyTorch, also makes the mini model
    python-with-mlx tests/echt_vorwissen.py WORKFOLDER MODELFOLDER        MLX, with the mini model from the first run

Exit code 0 = after reading, held-back texts are clearly less surprising and stay so in the result; the examples are learned
afterwards; and a training that is killed while reading or while learning ends with the same weights as one that ran through."""
import json
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

FACTS = ["USB-Sticks aus unbekannter Quelle sind verboten .", "Der Assistent der Nordlicht GmbH ist der Assistent für Größe und Übersicht .",
         "Größe , Maß und Übersicht sind der Quelle .", "Was ist verboten ? USB-Sticks sind verboten ."]


def prepare(data: Path, chats: list) -> None:
    data.mkdir(parents=True, exist_ok=True)

    def write(name: str, rows: list) -> None:
        (data / f"{name}.jsonl").write_text("\n".join(json.dumps(r, ensure_ascii=False) for r in rows) + "\n", encoding="utf-8")

    write("train", chats * 4)
    write("valid", chats)
    texts = [" ".join(FACTS[(i * k + i // 3) % len(FACTS)] for k in range(1, 9)) for i in range(40)]
    write("texts_train", [{"text": t} for t in texts[:36]])
    write("texts_valid", [{"text": t} for t in texts[36:]])


def main(folder: Path, model: Path | None) -> None:
    if model:
        import mlx_weiter as tool
    else:
        import torch_belohnung as rewards
        import torch_smoke  # noqa: F401 – same folder
        import torch_weiter as tool
        import subprocess

        model = folder / "mini"
        folder.mkdir(parents=True, exist_ok=True)
        subprocess.run([sys.executable, str(tool.ROOT / "tests" / "make_tiny_llama.py"), str(model), "zahlen"], check=True)
        rewards.learn_both(model)
    data = folder / "data"
    prepare(data, [{"messages": [{"role": "user", "content": f"Was ist {i} + 1 ?"}, {"role": "assistant", "content": f"Ergebnis : {i + 1}"}]}
                   for i in range(1, 7)])
    mac = tool.__name__ == "mlx_weiter"

    def learns() -> str:
        steps, reading = 120, 60
        extra = {"vorwissen": {"steps": reading}, "keep_best": True, "weiter": {"iters": steps, "lr_schedule": None}}
        args = {"iters": steps, "steps_per_eval": 20, "save_every": 1000, "lr_schedule": None, "learning_rate": 5e-3, "grad_accumulation_steps": 1,
                "lora_parameters": {"rank": 8, "scale": 4.0, "dropout": 0.0}, "steps_per_report": 20}
        made = tool.job(model, data, folder / "learns", "lora", **args)
        made["extra"].update(extra)
        events = tool.run(folder / "run-learns", made)
        known = {e["at"]: round(e["loss"], 3) for e in events if e["event"] == "vorwissen"}
        phases = [e["phase"] for e in events if e["event"] == "phase"]
        val = [round(e["loss"], 3) for e in events if e["event"] == "val"]
        assert phases[-2:] == ["lesen", "training"], phases
        assert known["gelesen"] < 0.7 * known["start"] and known["ergebnis"] < 0.8 * known["start"], known
        # The mini model already half knows the examples and forgets them while reading, so the switch is the yardstick
        switch = val[reading // 20]
        assert min(val[reading // 20 + 1:]) < 0.6 * switch and events[-1]["best_abs"] > reading, (val, events[-1])
        return f"texts {known}, examples after reading {switch} -> {min(val[reading // 20 + 1:])}"

    def continues(name: str, reading: int) -> str:
        extra = {"vorwissen": {"steps": reading}}
        return tool.one(folder, model, data, name, "lora", extra, **({"args": {}} if mac else {}))

    with ThreadPoolExecutor(3) as pool:
        for done in [pool.submit(learns), pool.submit(continues, "reading", 10), pool.submit(continues, "learning", 5)]:
            print(done.result())


if __name__ == "__main__":
    main(Path(sys.argv[1]), Path(sys.argv[2]) if len(sys.argv) > 2 else None)
