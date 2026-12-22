"""Model files of finished trainings (roadmap T14): which quantization, which sample text, building on this computer.

The work itself sits in ``aegis/rechner/gguf.py`` – shared with the training PC. Here is what only Ægis knows: the sample
text for the importance matrix (half from the training data, half general German and English, so that rounding does not
favour the training topics alone) and the notes for plan and result."""
from __future__ import annotations

import asyncio
import random
from pathlib import Path
from typing import Any

from ..rechner import gguf
from . import catalog, preset_deutsch

QUANTS = gguf.CHOICES
GENERAL = """The meeting starts at nine in the main office. Please bring the signed contract and two copies of the invoice.
How do I reset my password? Open the settings, choose "Security" and follow the three steps shown there.
def total(items):
    return sum(item["price"] * item["count"] for item in items)
{"name": "create_todo", "arguments": {"title": "Call the supplier", "due": "2026-12-24", "priority": "high"}}
| Month | Revenue | Costs |
|---|---|---|
| October | 48,200 € | 31,750 € |
Water boils at 100 degrees Celsius at sea level; at 3,000 metres it boils at about 90 degrees.
"""


def sample_text(rows: list[dict], system: str = "", seed: int = 7, limit: int = gguf.MAX_SAMPLE) -> str:
    """Text the importance matrix reads. ``rows``: approved examples of the dataset."""
    rng = random.Random(seed)
    own = [f"{r.get('prompt', '')}\n{r.get('response', '')}" for r in rows]
    general = [f"{q}\n{a}" for q, a in preset_deutsch.GRAMMATIK + preset_deutsch.KORREKTUR + preset_deutsch.STIL]
    rng.shuffle(own)
    rng.shuffle(general)

    def take(items: list[str], size: int) -> list[str]:
        out, used = [], 0
        for item in items:
            if used >= size:
                break
            out.append(item[:4000])
            used += len(item[:4000]) + 2
        return out

    parts = take(own, limit // 2)
    parts += take(general, max(20_000, sum(map(len, parts)))) + [GENERAL]
    rng.shuffle(parts)  # both kinds everywhere: only the first part of the text is read
    return "\n\n".join(([system[:2000]] if system else []) + parts)[:limit]


def label(quant: str) -> str:
    return gguf.LABELS.get(quant, quant)


def describe(info: dict | None) -> str:
    """„Q5_K_M mit Wichtigkeitsmatrix, 5,7 GB“ for job page, chat and Telegram."""
    if not info or not info.get("quant"):
        return ""
    size = float(info.get("bytes") or 0)
    text = label(str(info["quant"]))
    if info.get("imatrix"):
        text += " mit Wichtigkeitsmatrix"
    if size >= 1e8:
        text += f", {size / 1e9:.1f} GB".replace(".", ",")
    elif size:
        text += f", {max(1, round(size / 1e6))} MB"
    return text


def plan_note(model: catalog.BaseModel, hw: dict, wish: str) -> str:
    quant = gguf.pick(model.params_b, catalog.usable_memory(hw), wish)
    size = f"{gguf.file_gb(model.params_b, quant):.1f}".replace(".", ",")
    chosen = "" if wish in gguf.BITS else ", passend zum Speicher dieses Rechners gewählt"
    matrix = "" if quant == "q8_0" else " Eine Wichtigkeitsmatrix schont dabei die Gewichte, auf die es ankommt."
    return f"Das fertige Modell wird auf {label(quant)} komprimiert (~{size} GB{chosen}).{matrix}"


def deploy_fields(model: catalog.BaseModel, params: dict) -> dict:
    """What the training PC needs to build the file itself."""
    return {"quant": params.get("quant") or "auto", "params_b": model.params_b, "vision": bool(model.images),
            "setup": dict(model.setup)}


async def _has(python: str, module: str) -> bool:
    proc = await asyncio.create_subprocess_exec(python, "-I", "-c", f"import {module}", stdout=asyncio.subprocess.DEVNULL,
                                                stderr=asyncio.subprocess.DEVNULL)
    return await proc.wait() == 0


async def build_here(root: Path, model: catalog.BaseModel, weights: Path, out: Path, *, python: str, hw: dict,
                     params: dict, sample: str, consume: bool, install: Any, phase: Any) -> dict:
    """Build the file on this Mac. The conversion scripts need PyTorch, which the MLX tools do not bring – it is added
    to their environment once (~80 MB)."""
    phase("werkzeuge")
    tools = await asyncio.to_thread(gguf.ensure_tools, root / "llama.cpp")
    if gguf.needs_torch(tools) and not await _has(python, "torch"):
        if await install(python, "-m", "pip", "install", "--disable-pip-version-check", "--only-binary=:all:", "torch",
                         "sentencepiece", "protobuf") != 0:
            raise gguf.GgufError("PyTorch für die Umwandlung ließ sich nicht installieren.")
    loop = asyncio.get_running_loop()
    return await asyncio.to_thread(
        gguf.build, weights, out, tools=tools, python=python,
        quant=gguf.pick(model.params_b, catalog.usable_memory(hw), str(params.get("quant") or "auto")), sample=sample,
        vision=bool(model.images), memory_gb=float(hw.get("ram_gb") or 0), consume=consume,
        step=lambda name, share: loop.call_soon_threadsafe(phase, name))

