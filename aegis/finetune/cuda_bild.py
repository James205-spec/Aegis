"""Pictures in the training on the PC (roadmap T16), a neighbour of ``cuda_worker.py`` for the Qwen-VL family.

A training row may carry ``bild``: the small description of a drawn screen. The picture itself is drawn right before the
step that needs it (``desktop_malen.py``) – 4,000 screens would be 5 GB in memory and 300 MB in the transfer otherwise.
Drawing and scaling takes about 0.1 s per picture and happens in a side thread while the card computes.

A picture stands in the text as one ``<|image_pad|>`` per 32 × 32 points. Pixels come from the family's own image processor
of ``transformers`` in its variant without torchvision."""
from __future__ import annotations

import importlib.util
import json
import os
from concurrent.futures import ThreadPoolExecutor

# Same as in klicks.py: 1,280 image tokens. AEGIS_BILD_PIXELS: only for tests without a graphics card
MAX_PIXELS = int(os.environ.get("AEGIS_BILD_PIXELS") or 1_310_720)
PAD = "<|image_pad|>"
PLACE = "<|vision_start|>" + PAD + "<|vision_end|>"


class Tokens(list):
    """Token ids of a row that belong to a picture."""

    bild: dict | None = None


def _painter():
    path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "desktop_malen.py")
    spec = importlib.util.spec_from_file_location("aegis_desktop_malen", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class Pictures:
    def __init__(self, path: str, tokenizer):
        from transformers.models.qwen2_vl.image_processing_qwen2_vl import Qwen2VLImageProcessor

        with open(os.path.join(path, "preprocessor_config.json"), encoding="utf-8") as fh:
            config = json.load(fh)
        self.patch, self.merge = int(config.get("patch_size") or 16), int(config.get("merge_size") or 2)
        self.processor = Qwen2VLImageProcessor(
            patch_size=self.patch, merge_size=self.merge, temporal_patch_size=int(config.get("temporal_patch_size") or 2),
            image_mean=config.get("image_mean") or [0.5] * 3, image_std=config.get("image_std") or [0.5] * 3,
            min_pixels=65_536, max_pixels=MAX_PIXELS)  # not ``size``: some 4.x versions quietly replace it with a default
        self.pad = tokenizer.convert_tokens_to_ids(PAD)
        if self.pad is None or self.pad == tokenizer.unk_token_id:
            raise SystemExit("Dieses Basismodell sieht keine Bilder.")
        self.painter = _painter()
        self.pool = ThreadPoolExecutor(1)
        self.ahead: dict[int, object] = {}

    # --- Text side ---------------------------------------------------------------------------------------------------
    def grid(self, bild: dict) -> tuple[int, int]:
        from transformers.models.qwen2_vl.image_processing_qwen2_vl import smart_resize

        height, width = smart_resize(int(bild["hoehe"]), int(bild["breite"]), factor=self.patch * self.merge,
                                     min_pixels=65_536, max_pixels=MAX_PIXELS)
        return height // self.patch, width // self.patch

    def tokens(self, bild: dict) -> int:
        rows, columns = self.grid(bild)
        return rows * columns // self.merge ** 2

    def place(self, messages: list[dict]) -> list[dict]:
        """The picture goes in front of the first question. As text, so every chat template can handle it."""
        out, done = [], False
        for message in messages:
            if message["role"] == "user" and not done:
                message, done = {**message, "content": PLACE + str(message["content"])}, True
            out.append(message)
        return out

    def expand(self, ids: list[int], labels: list[int] | None, bild: dict):
        """One placeholder becomes as many tokens as the picture has."""
        at, n = ids.index(self.pad), self.tokens(bild)
        new = Tokens(ids[:at] + [self.pad] * n + ids[at + 1:])
        new.bild = bild
        return new, None if labels is None else labels[:at] + [-100] * n + labels[at + 1:]

    # --- Picture side ------------------------------------------------------------------------------------------------
    def _pixels(self, bild: dict):
        out = self.processor(self.painter.picture(bild), return_tensors="pt")
        return out["pixel_values"], out["image_grid_thw"]

    def prepare(self, items: list) -> None:
        """Start drawing the pictures of the next step in the side thread."""
        for ids, _ in items:
            bild = getattr(ids, "bild", None)
            if bild is not None and id(bild) not in self.ahead:
                self.ahead[id(bild)] = self.pool.submit(self._pixels, bild)

    def inputs(self, items: list, device: str) -> dict:
        """``pixel_values`` and ``image_grid_thw`` for the rows of one step; empty if none has a picture."""
        import torch

        found = [ids.bild for ids, _ in items if getattr(ids, "bild", None) is not None]
        if not found:
            return {}
        parts = [self.ahead.pop(id(b)).result() if id(b) in self.ahead else self._pixels(b) for b in found]
        return {"pixel_values": torch.cat([p for p, _ in parts]).to(device),
                "image_grid_thw": torch.cat([g for _, g in parts]).to(device)}
