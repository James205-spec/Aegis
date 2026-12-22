"""LoRA-Adapter zwischen Mac (MLX) und PC (PyTorch/PEFT) umwandeln – damit dasselbe Modell auf beiden Rechnern
weitertrainiert und bereitgestellt werden kann.

MLX speichert ``model.layers.N.self_attn.q_proj.lora_a`` (Eingang × Rang) und ``…lora_b`` (Rang × Ausgang) und rechnet
y = x·W + scale·(x·A)·B. PEFT speichert ``base_model.model.model.layers.N.self_attn.q_proj.lora_A.weight`` (Rang ×
Eingang) und ``…lora_B.weight`` (Ausgang × Rang) und skaliert mit lora_alpha / r – also alpha = scale · r.

Nur Python und numpy (keine MLX- oder PyTorch-Installation nötig): safetensors ist ein einfaches Format (8 Byte Länge,
JSON-Kopf, Rohdaten). Umgewandelt wird nur LoRA; DoRA und Voll-Training bleiben auf dem Rechner, der trainiert hat.
"""
from __future__ import annotations

import json
import re
import struct
from pathlib import Path

import numpy as np

_DTYPES = {"F32": np.float32, "F16": np.float16, "F64": np.float64, "I64": np.int64, "I32": np.int32}
_LAYER = re.compile(r"(?:^|\.)layers\.(\d+)\.(.+)$")
MAX_HEADER = 100 * 1024 * 1024


class AdapterError(ValueError):
    pass


# --- safetensors -------------------------------------------------------------------------------------------------
def read_safetensors(path: Path) -> tuple[dict[str, np.ndarray], dict]:
    """Alle Tensoren als float32 (bf16 wird umgerechnet) und die Metadaten."""
    data = Path(path).read_bytes()
    if len(data) < 8:
        raise AdapterError(f"{Path(path).name} ist keine safetensors-Datei.")
    (size,) = struct.unpack("<Q", data[:8])
    if size > min(MAX_HEADER, len(data) - 8):
        raise AdapterError(f"{Path(path).name} ist beschädigt.")
    header = json.loads(data[8:8 + size])
    meta = header.pop("__metadata__", {}) or {}
    body = memoryview(data)[8 + size:]
    out: dict[str, np.ndarray] = {}
    for name, info in header.items():
        start, end = info["data_offsets"]
        raw = body[start:end]
        dtype = info["dtype"]
        if dtype == "BF16":
            values = (np.frombuffer(raw, dtype=np.uint16).astype(np.uint32) << 16).view(np.float32)
        elif dtype in _DTYPES:
            values = np.frombuffer(raw, dtype=_DTYPES[dtype]).astype(np.float32)
        else:
            raise AdapterError(f"Datentyp {dtype} in {Path(path).name} wird nicht unterstützt.")
        out[name] = values.reshape(info["shape"])
    return out, meta


def write_safetensors(path: Path, tensors: dict[str, np.ndarray], metadata: dict | None = None, half: bool = False) -> None:
    header: dict = {"__metadata__": {k: str(v) for k, v in (metadata or {}).items()}} if metadata else {}
    blobs = []
    offset = 0
    for name in sorted(tensors):
        array = np.ascontiguousarray(tensors[name], dtype=np.float16 if half else np.float32)
        raw = array.tobytes()
        header[name] = {"dtype": "F16" if half else "F32", "shape": list(array.shape), "data_offsets": [offset, offset + len(raw)]}
        blobs.append(raw)
        offset += len(raw)
    encoded = json.dumps(header, separators=(",", ":")).encode()
    encoded += b" " * (-len(encoded) % 8)  # Kopf auf 8 Byte auffüllen (wie die Referenz)
    with open(path, "wb") as fh:
        fh.write(struct.pack("<Q", len(encoded)))
        fh.write(encoded)
        for raw in blobs:
            fh.write(raw)


# --- Umwandeln ---------------------------------------------------------------------------------------------------
def _stem(name: str, suffixes: tuple[str, ...]) -> tuple[str, str] | None:
    for suffix in suffixes:
        if name.endswith(suffix):
            match = _LAYER.search(name[: -len(suffix)])
            if match:
                return f"layers.{match.group(1)}.{match.group(2)}", suffix
    return None


def mlx_to_peft(src: Path, dest: Path, base_model: str = "") -> dict:
    """MLX-Adapter (``adapters.safetensors`` + ``adapter_config.json``) → PEFT-Ordner (für PyTorch und Ollama)."""
    src, dest = Path(src), Path(dest)
    cfg = json.loads((src / "adapter_config.json").read_text(encoding="utf-8"))
    kind = cfg.get("fine_tune_type", "lora")
    if kind != "lora":
        raise AdapterError(f"Nur LoRA-Adapter lassen sich zwischen Mac und PC übertragen (dieser: {kind}).")
    params = cfg.get("lora_parameters") or {}
    rank = int(params.get("rank", 8))
    scale = float(params.get("scale", 20.0))
    weights, _ = read_safetensors(src / "adapters.safetensors")
    out: dict[str, np.ndarray] = {}
    targets: set[str] = set()
    layers: set[int] = set()
    for name, value in weights.items():
        found = _stem(name, (".lora_a", ".lora_b"))
        if not found:
            continue
        stem, suffix = found
        targets.add(stem.rsplit(".", 1)[-1])
        layers.add(int(stem.split(".")[1]))
        kind_key = "lora_A" if suffix == ".lora_a" else "lora_B"
        out[f"base_model.model.model.{stem}.{kind_key}.weight"] = value.T
    if not out:
        raise AdapterError("Im Adapter wurden keine LoRA-Gewichte gefunden.")
    dest.mkdir(parents=True, exist_ok=True)
    write_safetensors(dest / "adapter_model.safetensors", out, {"format": "pt"})
    peft = {"peft_type": "LORA", "task_type": "CAUSAL_LM", "r": rank, "lora_alpha": scale * rank,
            "lora_dropout": float(params.get("dropout", 0.0)), "bias": "none", "target_modules": sorted(targets),
            "base_model_name_or_path": base_model, "fan_in_fan_out": False, "use_dora": False,
            "layers_to_transform": sorted(layers), "aegis_portable": True}
    (dest / "adapter_config.json").write_text(json.dumps(peft, indent=2), encoding="utf-8")
    return {"rank": rank, "scale": scale, "targets": sorted(targets), "layers": len(layers), "tensors": len(out)}


def peft_to_mlx(src: Path, dest: Path) -> dict:
    """PEFT-Ordner (vom PC) → MLX-Adapter, den mlx-lm weitertrainieren und verschmelzen kann."""
    src, dest = Path(src), Path(dest)
    cfg = json.loads((src / "adapter_config.json").read_text(encoding="utf-8"))
    if cfg.get("use_dora"):
        raise AdapterError("DoRA-Adapter lassen sich nicht zwischen PC und Mac übertragen – nur LoRA.")
    rank = int(cfg.get("r", 8))
    scale = float(cfg.get("lora_alpha", rank)) / rank
    weights, _ = read_safetensors(src / "adapter_model.safetensors")
    out: dict[str, np.ndarray] = {}
    targets: set[str] = set()
    layers: set[int] = set()
    for name, value in weights.items():
        found = _stem(name, (".lora_A.weight", ".lora_B.weight", ".lora_A.default.weight", ".lora_B.default.weight"))
        if not found:
            continue
        stem, suffix = found
        targets.add(stem.rsplit(".", 1)[-1])
        layers.add(int(stem.split(".")[1]))
        out[f"model.{stem}.{'lora_a' if '.lora_A' in suffix else 'lora_b'}"] = value.T
    if not out:
        raise AdapterError("Im Adapter wurden keine LoRA-Gewichte gefunden.")
    dest.mkdir(parents=True, exist_ok=True)
    write_safetensors(dest / "adapters.safetensors", out)
    total = max(layers) + 1 if layers else 0
    mlx = {"fine_tune_type": "lora", "num_layers": len(layers),
           "lora_parameters": {"rank": rank, "scale": scale, "dropout": float(cfg.get("lora_dropout", 0.0)),
                               "keys": sorted(f"self_attn.{t}" if t.endswith("_proj") and t[0] in "qkvo" else f"mlp.{t}"
                                              for t in targets)},
           "aegis_portable": True, "aegis_total_layers_seen": total}
    (dest / "adapter_config.json").write_text(json.dumps(mlx, indent=2), encoding="utf-8")
    return {"rank": rank, "scale": scale, "targets": sorted(targets), "layers": len(layers), "tensors": len(out)}


def pack(folder: Path, names: tuple[str, ...] = ("adapter_model.safetensors", "adapter_config.json")) -> dict:
    """Adapter-Dateien für den Versand (JSON, base64)."""
    import base64

    files = {}
    for name in names:
        path = Path(folder) / name
        if not path.exists():
            raise AdapterError(f"{name} fehlt im Adapter.")
        files[name] = base64.b64encode(path.read_bytes()).decode()
    return files


def unpack(files: dict, folder: Path, allowed: tuple[str, ...] = ("adapter_model.safetensors",
                                                                  "adapter_config.json")) -> Path:
    import base64

    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    for name, data in (files or {}).items():
        if name not in allowed:
            raise AdapterError(f"Unerwartete Datei im Adapter: {name}")
        (folder / name).write_bytes(base64.b64decode(data))
    for name in allowed:
        if not (folder / name).exists():
            raise AdapterError(f"{name} fehlt im Adapter.")
    return folder
