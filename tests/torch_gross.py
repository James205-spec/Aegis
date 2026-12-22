"""Real mini training with 4-bit weights and swapped layers (roadmap T3) – no graphics card needed.

    AEGIS_QLORA_CPU=1 python tests/torch_gross.py FOLDER

Checks that training with layers in main memory computes exactly the same as with the whole model on the device (loss and
gradients), that only one swapped layer is on the device at a time, and that merging file by file equals peft's merge."""
import json
import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tests"))
os.environ.update(AEGIS_QLORA_CPU="1", HF_HUB_OFFLINE="1")


def main(folder: Path) -> None:
    import torch
    from peft import LoraConfig, PeftModel, get_peft_model
    from safetensors.torch import load_file
    from torch_smoke import CHAT, _cuda_worker, _varied, worker

    folder.mkdir(parents=True, exist_ok=True)
    cw = _cuda_worker()
    big = cw._neighbour("cuda_gross")
    model_dir = folder / "mini"
    subprocess.run([sys.executable, str(ROOT / "tests" / "make_tiny_llama.py"), str(model_dir)], check=True)

    def gradients(swap: int):
        torch.manual_seed(0)
        model, tok, device, quantized = cw.load_base(str(model_dir), "4bit", swap=swap)
        assert quantized
        swapper = getattr(model, "aegis_swapper", None)
        if swap:
            assert swapper and len(swapper.home) == swap and swapper.bytes > 0
            assert sum(p.numel() == 0 for p in model.parameters()) == swap * 7, "weights did not leave the device"
        model = cw.prepare_for_training(model, True, True)
        model = get_peft_model(model, LoraConfig(r=4, lora_alpha=8, target_modules=cw.target_pattern(4, -1, "alle"),
                                                 task_type="CAUSAL_LM"))
        torch.manual_seed(1)
        for name, p in model.named_parameters():
            if "lora_" in name:
                torch.nn.init.normal_(p, std=0.05)
        model.train()
        ids, labels, mask = cw.collate([cw.encode(tok, r, 128, True) for r in _varied(3, 3)], tok.pad_token_id, device)
        loss_fn = cw.LossComputer(model, 5)
        total, count = loss_fn(model, ids, labels, mask=mask)
        (total / count).backward()
        if swap:
            on_device = [i for i, items in swapper.home.items() if any(m.weight.numel() for m, _ in items)]
            assert len(on_device) == 1, on_device
            assert swapper.loads >= 2 * swap - 1, swapper.loads
        return float(total), {n: p.grad.clone() for n, p in model.named_parameters() if p.grad is not None}

    ref, g_ref = gradients(0)
    for swap in (1, 3):
        got, g_got = gradients(swap)
        worst = max(float((g_got[n] - g_ref[n]).abs().max() / (g_ref[n].abs().max() + 1e-12)) for n in g_ref)
        assert abs(got - ref) < 1e-4 * abs(ref) and sorted(g_got) == sorted(g_ref) and worst < 1e-3, (swap, got, ref, worst)
    print(f"swapped layers: same loss ({ref:.4f}) and same gradients")

    data = folder / "data"
    data.mkdir(exist_ok=True)
    for name, n, seed in (("train", 24, 1), ("valid", 4, 2)):
        (data / f"{name}.jsonl").write_text("\n".join(json.dumps(r) for r in _varied(n, seed)), encoding="utf-8")
    for method in ("lora", "dora"):
        done = worker(folder, "train", {
            "args": {"model": str(model_dir), "data": str(data), "iters": 12, "fine_tune_type": method, "batch_size": 2,
                     "num_layers": -1, "learning_rate": 5e-3, "steps_per_report": 2, "steps_per_eval": 6, "save_every": 6,
                     "max_seq_length": 128, "adapter_path": str(folder / f"adapter-{method}"), "grad_checkpoint": True,
                     "lora_parameters": {"rank": 4, "scale": 2.0}},
            "extra": {"patience": 0, "keep_best": True, "quantize": "4bit", "swap": 3, "loss_chunk": 7,
                      "targets": "alle", "packing": True}})
        assert done["quantized"]
        swap = next(e for e in done["events"] if e["event"] == "swap")
        assert swap["layers"] == 3 and swap["total"] == 4, swap
        loss = [e["loss"] for e in done["events"] if e["event"] == "train"]
        assert loss[-1] < loss[0], loss
        out = worker(folder, "compare", {"model": str(model_dir), "adapter_path": str(folder / f"adapter-{method}"),
                                         "prompts": [CHAT[:-1], CHAT[:-1][1:]], "max_tokens": 6, "quantize": "4bit",
                                         "swap": 3})
        assert len(out["before"]) == len(out["after"]) == 2
        fused = worker(folder, "fuse", {"model": str(model_dir), "adapter_path": str(folder / f"adapter-{method}"),
                                        "out_path": str(folder / f"fused-{method}")})
        assert fused["streamed"] and fused["matrices"] == 28, fused
        base, _, _, _ = cw.load_base(str(model_dir), "")
        classic = PeftModel.from_pretrained(base, str(folder / f"adapter-{method}")).merge_and_unload().state_dict()
        ours = load_file(folder / f"fused-{method}" / "model.safetensors")
        worst = max(float((ours[k] - classic[k]).abs().max()) for k in ours)
        assert worst < 1e-5, worst
        from transformers import AutoModelForCausalLM, AutoTokenizer
        AutoModelForCausalLM.from_pretrained(folder / f"fused-{method}")
        AutoTokenizer.from_pretrained(folder / f"fused-{method}")
        print(f"{method}: 4 bit with 3 of 4 layers swapped, loss {loss[0]:.3f} → {loss[-1]:.3f}, merged file by file")


if __name__ == "__main__":
    main(Path(sys.argv[1]))
