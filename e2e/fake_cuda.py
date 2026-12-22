#!/usr/bin/env python3
"""Nachgestellte Trainingswerkzeuge des KI-Rechners (``AEGIS_RECHNER_TRAIN_PYTHON``) für Tests und Screenshots.

Verhält sich nach außen wie ``python -I cuda_worker.py …`` mit PyTorch auf einer RTX 4090: Lernkurve,
Vorher/Nachher-Antworten, ein Adapter im PEFT-Format bzw. ein verschmolzenes Modell. Gerechnet wird nichts. Dass der
echte Worker trainiert, prüft ``tests/test_rechner_training.py::test_real_torch_training`` mit einem Mini-Modell
(wenn ``AEGIS_TEST_TORCH_PYTHON`` gesetzt ist) und der Windows-Workflow auf dem Prozessor.
"""
import json
import os
import sys

import fake_mlx  # gleiche Lernkurve und Antworten wie auf dem Mac, nur schneller

fake_mlx.STEP_DELAY = float(os.environ.get("AEGIS_FAKE_CUDA_DELAY", os.environ.get("AEGIS_FAKE_MLX_DELAY", "0.05")))
fake_mlx.HANG = os.environ.get("AEGIS_FAKE_CUDA_HANG", fake_mlx.HANG)


def train(job):
    args = job["args"]
    if os.environ.get("AEGIS_FAKE_CUDA_FAIL") == "oom":
        print("torch.OutOfMemoryError: CUDA out of memory. Tried to allocate 2.00 GiB")
        fake_mlx.emit("error", message="OutOfMemoryError: CUDA out of memory.")
        sys.exit(1)
    events = []
    real_emit = fake_mlx.emit
    extra = job.get("extra") or {}
    # Profi-Technik wie der echte Worker (seit 0.54): was eingeschaltet ist, und die Auslastung der Zeilen
    tech = {"chunked_loss": bool(extra.get("loss_chunk")), "packing": bool(extra.get("packing")), "token_norm": True,
            "neftune": float(extra.get("neftune") or 0), "loraplus": float(extra.get("loraplus") or 0),
            "eos_added": 0, "truncated": 2, "skipped": 0}
    if extra.get("swap"):  # layers in main memory (T3)
        tech.update(swap=int(extra["swap"]), swap_total=int(os.environ.get("AEGIS_FAKE_CUDA_LAYERS", "64")))
    fill = 0.94 if tech["packing"] else 0.71

    def emit(event, **data):
        if event == "technik":  # Präferenztraining meldet seine Technik selbst
            tech.update(data)
            real_emit(event, **tech)
            return
        if event == "phase" and data.get("phase") == "training" and extra.get("objective", "sft") == "sft":
            real_emit(event, **data)
            real_emit("technik", **tech)
            return
        if event == "train":  # eine 4090 ist schneller als der M3 Pro aus dem Mac-Test
            data["tokens_per_sec"] = round(data.get("tokens_per_sec", 0) * 4.6 * (1.3 if tech["packing"] else 1), 1)
            data["peak_memory"] = 14.2 if not tech["chunked_loss"] else 9.8
            if extra.get("objective", "sft") == "sft":
                data["fill"] = fill
        if event == "done":
            if isinstance(data.get("technik"), dict):
                tech.update(data["technik"])
            events.append(data)
            return
        real_emit(event, **data)

    fake_mlx.emit = emit
    fake_mlx.checkpoint = lambda a, extra=None: write_peft(a)
    try:
        fake_mlx.train(job)
    finally:
        fake_mlx.emit = real_emit
    write_peft(args)
    done = events[-1] if events else {}
    real_emit("done", **{**done, "device": "cuda", "quantized": (job.get("extra") or {}).get("quantize") == "4bit",
                         "technik": {**tech, "fill": fill, "fill_plain": 0.71} if not tech.get("objective") else tech})


def write_peft(args):
    """Adapter im PEFT-Format wie der echte PC-Worker (auch für Zwischenstände)."""
    out = args["adapter_path"]
    os.makedirs(out, exist_ok=True)
    try:
        os.remove(os.path.join(out, "adapters.safetensors"))
    except OSError:
        pass
    rank = int((args.get("lora_parameters") or {}).get("rank", 8))
    resumed = args.get("resume_adapter") or ""
    fake_mlx.write_tensors(os.path.join(out, "adapter_model.safetensors"), fake_mlx.lora_shapes(rank, mlx=False),
                           0.03 if resumed else 0.01, seed=fake_mlx.subject(args))
    with open(os.path.join(out, "adapter_config.json"), "w", encoding="utf-8") as fh:
        json.dump({"peft_type": "LORA", "r": rank, "lora_alpha": 20.0 * rank, "target_modules": "q_proj|v_proj",
                   "use_dora": args.get("fine_tune_type") == "dora", "resumed_from": resumed}, fh)


def compare(job):
    os.chdir(os.path.dirname(job["adapter_path"]))  # Prüfbeispiele liegen in data/ neben dem Adapter
    clicks = job.get("klicks") or []
    if not clicks:
        return fake_mlx.compare(job)

    real_emit = fake_mlx.emit

    def answer(i, case, share):
        """Click model (T16): the first ``share`` of ten hit, the others click somewhere else."""
        spec, box = case["bild"], case.get("box")
        good = i * 7 % 10 < share
        if not box:
            return json.dumps({"point_2d": None, "reason": "fehlt"} if good else {"point_2d": [500, 500], "label": "?"})
        x, y = (box[0] + box[2] / 2) / spec["breite"], (box[1] + box[3] / 2) / spec["hoehe"]
        return json.dumps({"point_2d": [round(1000 * (x if good else (x + 0.3) % 1)), round(1000 * y)], "label": "Ziel"})

    def emit(event, **data):
        if event == "done":
            data.update(klicks_before=[answer(i, c, 3) for i, c in enumerate(clicks)],
                        klicks_after=[answer(i, c, 9) for i, c in enumerate(clicks)])
        real_emit(event, **data)

    fake_mlx.emit = emit
    fake_mlx.compare(job)


def main():
    argv = [a for a in sys.argv[1:] if a != "-I"]
    if argv and argv[0] == "-c" and "runpy" in argv[1]:  # conversion script (llama.cpp): any Python will do
        os.execv("/usr/bin/env", ["env", "python3", "-I", *argv])
    if argv and argv[0] == "-c":  # Prüfung „sind torch, transformers, peft installiert?“
        print("2.9.0+cu128 4.57.1 0.17.1 True")
        return
    command, path = argv[1], argv[2]
    with open(path, encoding="utf-8") as fh:
        job = json.load(fh)
    {"train": train, "compare": compare, "fuse": fake_mlx.fuse}[command](job)


if __name__ == "__main__":
    main()
