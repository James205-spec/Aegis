"""Large models on a small graphics card (roadmap T3) – loaded by ``cuda_worker.py``, not by Ægis itself.

Three things a 14B–32B model needs on a 16 GB card:

- **Swapping layers** (``Swapper``): the frozen 4-bit weights of some layers stay in the PC's main memory and travel to
  the card only while their layer is being computed. The weights never change, so nothing has to be copied back. The
  trainable LoRA matrices, their gradients and the optimiser always stay on the card. Same idea as layer-streamed QLoRA
  (arXiv 2612.03585) or "block swap" in image trainers.
- **Frugal preparation** (``freeze_for_lora``): peft's ``prepare_model_for_kbit_training`` casts the embeddings and the
  output head to 32 bit – 6 GB for a model with 152,000 words and width 5,120. Only the tiny norm layers need that.
- **Streaming merge** (``fuse``): base weights and adapter are merged file by file, one matrix at a time, instead of
  loading the whole model (30 GB for 14B, 65 GB for 32B) into the graphics card.

Only the standard library plus torch, transformers, bitsandbytes and safetensors; no import from Ægis.
"""
from __future__ import annotations

import contextlib
import json
import os
import re
import shutil

_LAYER = re.compile(r"(?:^|\.)layers\.(\d+)\.")
_NOT_TEXT = re.compile(r"vision|visual|multi_modal|image")


def swapped_layers(total: int, count: int) -> list[int]:
    """Which layers live in main memory: spread evenly, so a transfer always overlaps with computing on the card."""
    count = max(0, min(int(count), total - 1))
    return sorted({int((i + 0.5) * total / count) for i in range(count)}) if count else []


def layer_of(name: str) -> int | None:
    """Text layer a parameter belongs to (never the image part)."""
    if _NOT_TEXT.search(name):
        return None
    match = _LAYER.search(name)
    return int(match.group(1)) if match else None


class Swapper:
    """Keeps the frozen weights of the chosen layers in main memory and lends them to the card layer by layer.

    Needs gradient checkpointing in the *reentrant* variant: the first pass then keeps no references to the weights,
    and the backward pass recomputes one layer at a time – which loads exactly that layer again. (The other variant
    keeps a view of every 4-bit weight alive in bitsandbytes ≥ 0.50, so nothing would ever be freed.)"""

    def __init__(self, layers: list[int], device: str):
        self.wanted = set(layers)
        self.device = device
        self.home: dict[int, list] = {}   # layer → [(module, its weight in main memory)]
        self.loaded: list[int] = []
        self.loads = 0
        self.bytes = 0
        self.handles: list = []

    def stash(self, layer: int, module) -> None:
        """Move one freshly loaded weight to main memory (pinned, so the way back to the card is fast)."""
        import torch

        data = module.weight.data
        host = data.to("cpu", copy=True)
        if self.device == "cuda":
            with contextlib.suppress(RuntimeError):  # not enough pinnable memory: works unpinned, only slower
                host = host.pin_memory()
        self.home.setdefault(layer, []).append((module, host))
        self.bytes += host.numel() * host.element_size()
        module.weight.data = torch.empty(0, dtype=data.dtype, device=data.device)

    def load(self, layer: int) -> None:
        import torch

        if layer in self.loaded:
            return
        for old in self.loaded:
            for module, host in self.home[old]:
                module.weight.data = torch.empty(0, dtype=host.dtype, device=self.device)
        for module, host in self.home[layer]:
            module.weight.data = host.to(self.device, non_blocking=True, copy=True)
        self.loaded = [layer]
        self.loads += 1

    def attach(self, model) -> int:
        """Hook every swapped layer: its weights arrive right before it is computed. Returns the number of layers."""
        for name, module in model.named_modules():
            match = re.search(r"(?:^|\.)layers\.(\d+)$", name)
            if match and not _NOT_TEXT.search(name) and int(match.group(1)) in self.home:
                index = int(match.group(1))
                self.handles.append(module.register_forward_pre_hook(lambda _m, _a, i=index: self.load(i)))
            if self.device == "cpu" and hasattr(module, "support_avx512bf16_for_cpu"):
                module.support_avx512bf16_for_cpu = False  # tests only: would repack the lent weights in place
        return len(self.home)

    @contextlib.contextmanager
    def lending(self):
        """While peft adds the adapter: DoRA measures the length of every weight row, so the weight has to be there."""
        from peft.tuners.lora import dora

        original = getattr(dora, "dequantize_module_weight", None)
        if original is None:
            yield
            return
        for layer, items in self.home.items():
            for index, (module, _) in enumerate(items):
                module.aegis_home = (layer, index)  # peft works on a copy of the module – the mark is copied with it

        def dequantize(module):
            where = getattr(module, "aegis_home", None)
            if where is None or module.weight.numel():
                return original(module)
            module.weight.data = self.home[where[0]][where[1]][1].to(self.device, copy=True)
            try:
                return original(module)
            finally:
                module.weight.data = module.weight.data[:0]

        dora.dequantize_module_weight = dequantize
        try:
            yield
        finally:
            dora.dequantize_module_weight = original


@contextlib.contextmanager
def stashing(swapper: Swapper):
    """While transformers loads the model: every 4-bit weight of a swapped layer goes to main memory at once, so the
    whole model never has to fit into the graphics card."""
    from transformers import modeling_utils
    from transformers.quantizers.quantizer_bnb_4bit import Bnb4BitHfQuantizer

    original = Bnb4BitHfQuantizer.create_quantized_param
    warmup = getattr(modeling_utils, "caching_allocator_warmup", None)

    def create(self, model, *args, **kwargs):
        result = original(self, model, *args, **kwargs)
        name = kwargs.get("param_name") or next((a for a in args if isinstance(a, str)), "")
        layer = layer_of(name)
        if layer in swapper.wanted and name.endswith(".weight"):
            module = model.get_submodule(name.rsplit(".", 1)[0])
            if getattr(module.weight, "bnb_quantized", False):
                swapper.stash(layer, module)
        return result

    Bnb4BitHfQuantizer.create_quantized_param = create
    if warmup is not None:  # reserves room for the whole model in advance – exactly what does not fit here
        modeling_utils.caching_allocator_warmup = lambda *a, **k: None
    try:
        yield swapper
    finally:
        Bnb4BitHfQuantizer.create_quantized_param = original
        if warmup is not None:
            modeling_utils.caching_allocator_warmup = warmup


def freeze_for_lora(model) -> None:
    """Freeze the base model for LoRA on 4-bit weights. Only norm layers go to 32 bit (they are tiny and sensitive);
    embeddings and output head stay in 16 bit."""
    for param in model.parameters():
        param.requires_grad = False
        if param.ndim == 1 and str(param.dtype) in ("torch.float16", "torch.bfloat16"):
            param.data = param.data.float()


# --- Merge without loading the model -------------------------------------------------------------------------------
_ADAPTER = re.compile(r"layers\.(\d+)\.(.+)\.(lora_A|lora_B|lora_magnitude_vector)(?:\.default)?(?:\.weight)?$")


def adapter_matrices(folder: str) -> tuple[dict, float]:
    """Adapter as {(layer, module): {"lora_A": …, "lora_B": …, "lora_magnitude_vector": …}} and its scale."""
    from safetensors.torch import load_file

    with open(os.path.join(folder, "adapter_config.json"), encoding="utf-8") as fh:
        cfg = json.load(fh)
    rank = float(cfg.get("r") or 8)
    alpha = float(cfg.get("lora_alpha") or rank)
    scale = alpha / (rank ** 0.5 if cfg.get("use_rslora") else rank)
    out: dict = {}
    for name, tensor in load_file(os.path.join(folder, "adapter_model.safetensors")).items():
        match = _ADAPTER.search(name)
        if not match:
            raise ValueError(f"unknown adapter weight {name}")
        out.setdefault((int(match.group(1)), match.group(2)), {})[match.group(3)] = tensor
    if not out or any("lora_A" not in part or "lora_B" not in part for part in out.values()):
        raise ValueError("adapter is incomplete")
    return out, scale


def merged(weight, part: dict, scale: float, device: str = "cpu"):
    """W + s·B·A – for DoRA additionally rescaled to the learned length of every row."""
    import torch

    dtype = weight.dtype
    full = weight.to(device, torch.float32)
    full = full + scale * (part["lora_B"].to(device, torch.float32) @ part["lora_A"].to(device, torch.float32))
    magnitude = part.get("lora_magnitude_vector")
    if magnitude is not None:
        norm = torch.linalg.norm(full, dim=1).clamp_min(1e-12)
        full = full * (magnitude.to(device, torch.float32).reshape(-1) / norm).unsqueeze(1)
    return full.to("cpu", dtype)


def weight_files(path: str) -> list[str]:
    names = sorted(n for n in os.listdir(path) if n.endswith(".safetensors") and not n.startswith("adapter"))
    index = os.path.join(path, "model.safetensors.index.json")
    if os.path.exists(index):  # some repositories also carry a second copy of the weights
        with open(index, encoding="utf-8") as fh:
            used = set((json.load(fh).get("weight_map") or {}).values())
        names = [n for n in names if n in used]
    return names


def fuse(base: str, adapter: str, dest: str, progress=None) -> dict:
    """Merge an adapter into the base model, one weight file after the other. Peak memory: one weight file.

    Raises ``ValueError`` when base and adapter do not match – the worker then falls back to loading the model."""
    import torch
    from safetensors import safe_open
    from safetensors.torch import save_file

    parts, scale = adapter_matrices(adapter)
    files = weight_files(base)
    if not files:
        raise ValueError("no safetensors in the base model")
    open_parts = set(parts)
    targets: dict[str, tuple] = {}
    for name in files:
        with safe_open(os.path.join(base, name), framework="pt") as fh:
            for key in fh.keys():
                layer = layer_of(key)
                if layer is None or not key.endswith(".weight"):
                    continue
                module = key[:-len(".weight")].split(f"layers.{layer}.", 1)[1]
                if (layer, module) in parts:
                    targets[key] = (layer, module)
                    open_parts.discard((layer, module))
    if open_parts:
        raise ValueError(f"{len(open_parts)} adapter matrices have no counterpart in the base model")
    os.makedirs(dest, exist_ok=True)
    device = "cuda" if torch.cuda.is_available() else "cpu"
    done = 0
    for index, name in enumerate(files, 1):
        out = {}
        with safe_open(os.path.join(base, name), framework="pt") as fh:
            meta = fh.metadata() or {"format": "pt"}
            for key in fh.keys():
                tensor = fh.get_tensor(key)
                if key in targets:
                    tensor = merged(tensor, parts[targets[key]], scale, device)
                    done += 1
                out[key] = tensor.contiguous()
        save_file(out, os.path.join(dest, name), metadata=meta)
        if progress:
            progress(index, len(files))
    for name in os.listdir(base):
        path = os.path.join(base, name)
        if os.path.isfile(path) and not name.endswith((".safetensors", ".bin", ".pth", ".gguf", ".md")) \
                and not name.startswith(("adapter", ".")):
            shutil.copyfile(path, os.path.join(dest, name))  # follows the links of the Hugging Face cache
    return {"matrices": done, "files": len(files)}
