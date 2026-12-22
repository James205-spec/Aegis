"""LoRA-Adapter zwischen Mac (MLX) und PC (PEFT) umwandeln – verlustfrei, mit bf16 und klaren Grenzen (seit 0.36.0)."""
from __future__ import annotations

import json
import struct

import numpy as np
import pytest

from aegis.finetune import adapters as ad


def _mlx_adapter(folder, rank=4, layers=(26, 27), width=8, dora=False):
    folder.mkdir(parents=True)
    rng = np.random.default_rng(7)
    tensors = {}
    for layer in layers:
        for module in ("self_attn.q_proj", "self_attn.v_proj", "mlp.down_proj"):
            tensors[f"model.layers.{layer}.{module}.lora_a"] = rng.standard_normal((width, rank)).astype(np.float32)
            tensors[f"model.layers.{layer}.{module}.lora_b"] = rng.standard_normal((rank, width + 4)).astype(np.float32)
    ad.write_safetensors(folder / "adapters.safetensors", tensors)
    (folder / "adapter_config.json").write_text(json.dumps({
        "fine_tune_type": "dora" if dora else "lora", "num_layers": len(layers),
        "lora_parameters": {"rank": rank, "scale": 16.0, "dropout": 0.05}}))
    return tensors


def test_mac_adapter_becomes_peft_and_back_without_loss(tmp_path):
    original = _mlx_adapter(tmp_path / "mac")
    info = ad.mlx_to_peft(tmp_path / "mac", tmp_path / "pc", base_model="meta-llama/Llama-3.2-3B-Instruct")
    assert info["targets"] == ["down_proj", "q_proj", "v_proj"] and info["layers"] == 2
    cfg = json.loads((tmp_path / "pc" / "adapter_config.json").read_text())
    assert cfg["r"] == 4 and cfg["lora_alpha"] == 64.0 and cfg["layers_to_transform"] == [26, 27]  # alpha = scale · r
    assert cfg["aegis_portable"] and cfg["base_model_name_or_path"] == "meta-llama/Llama-3.2-3B-Instruct"
    peft, meta = ad.read_safetensors(tmp_path / "pc" / "adapter_model.safetensors")
    assert meta == {"format": "pt"}
    key = "base_model.model.model.layers.27.self_attn.q_proj.lora_A.weight"
    assert peft[key].shape == (4, 8)  # PEFT: Rang × Eingang
    assert np.array_equal(peft[key], original["model.layers.27.self_attn.q_proj.lora_a"].T)
    back = ad.peft_to_mlx(tmp_path / "pc", tmp_path / "mac2")
    assert back["scale"] == 16.0 and back["rank"] == 4
    again, _ = ad.read_safetensors(tmp_path / "mac2" / "adapters.safetensors")
    assert sorted(again) == sorted(original) and all(np.array_equal(again[k], original[k]) for k in original)
    mlx = json.loads((tmp_path / "mac2" / "adapter_config.json").read_text())
    assert mlx["num_layers"] == 2 and mlx["lora_parameters"]["keys"] == ["mlp.down_proj", "self_attn.q_proj",
                                                                         "self_attn.v_proj"]


def test_pc_adapter_in_bf16_with_default_names(tmp_path):
    folder = tmp_path / "pc"
    folder.mkdir()
    values = np.array([[1.5, -2.0, 0.25]], dtype=np.float32)
    raw = (values.view(np.uint32) >> 16).astype(np.uint16).tobytes()  # bf16 = obere 16 Bit von float32
    name = "base_model.model.model.layers.3.self_attn.v_proj.lora_B.default.weight"
    header = json.dumps({name: {"dtype": "BF16", "shape": [1, 3], "data_offsets": [0, len(raw)]}}).encode()
    (folder / "adapter_model.safetensors").write_bytes(struct.pack("<Q", len(header)) + header + raw)
    (folder / "adapter_config.json").write_text(json.dumps({"r": 1, "lora_alpha": 2, "use_dora": False}))
    info = ad.peft_to_mlx(folder, tmp_path / "mac")
    assert info["scale"] == 2.0 and info["targets"] == ["v_proj"]
    mac, _ = ad.read_safetensors(tmp_path / "mac" / "adapters.safetensors")
    assert np.array_equal(mac["model.layers.3.self_attn.v_proj.lora_b"], values.T)


def test_only_lora_travels_and_broken_files_are_refused(tmp_path):
    _mlx_adapter(tmp_path / "dora", dora=True)
    with pytest.raises(ad.AdapterError, match="Nur LoRA"):
        ad.mlx_to_peft(tmp_path / "dora", tmp_path / "out")
    peft = tmp_path / "peft"
    peft.mkdir()
    (peft / "adapter_config.json").write_text(json.dumps({"r": 8, "use_dora": True}))
    with pytest.raises(ad.AdapterError, match="DoRA"):
        ad.peft_to_mlx(peft, tmp_path / "out2")
    bad = tmp_path / "bad.safetensors"
    bad.write_bytes(struct.pack("<Q", 10 ** 12) + b"{}")
    with pytest.raises(ad.AdapterError, match="beschädigt"):
        ad.read_safetensors(bad)
    with pytest.raises(ad.AdapterError, match="Unerwartete Datei"):
        ad.unpack({"../boese.py": "eA=="}, tmp_path / "x")
    files = ad.pack(_peft_folder(tmp_path))
    assert set(files) == {"adapter_model.safetensors", "adapter_config.json"}
    assert (ad.unpack(files, tmp_path / "copy") / "adapter_config.json").exists()


def _peft_folder(tmp_path):
    _mlx_adapter(tmp_path / "src")
    ad.mlx_to_peft(tmp_path / "src", tmp_path / "peftok")
    return tmp_path / "peftok"
