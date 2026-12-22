"""Reading before learning (continued pre-training, roadmap T15) – the part both training workers share.

Before the examples, the model reads raw text from the knowledge bases: it predicts every next word, without question and
answer. That teaches the vocabulary and the way things are written in the company; afterwards the examples teach how to answer.
Both happen in one training with one optimizer, so finishing early, checkpoints and exact continuing work as always.

The workers load this file from next to them (``_neighbour``); only the standard library.
"""
from __future__ import annotations

import json
import os
import random

MAX_BLOCK = 1024     # longer blocks teach little more but need the memory of a long example
MIN_TAIL = 48        # a shorter remainder at the end is dropped
CHECK_BLOCKS = 16    # held-back blocks that show how well the model knows the texts


def read(folder: str, name: str) -> list[str]:
    path = os.path.join(folder, f"{name}.jsonl")
    if not os.path.exists(path):
        return []
    with open(path, encoding="utf-8") as fh:
        return [str(json.loads(line).get("text") or "") for line in fh if line.strip()]


def blocks(texts: list[list[int]], size: int, end: int | None) -> list[list[int]]:
    """Texts one after the other, separated by the end mark, cut into blocks of ``size`` tokens. No padding, nothing cut off."""
    stream: list[int] = []
    for tokens in texts:
        if tokens:
            stream += tokens
            if end is not None and tokens[-1] != end:
                stream.append(int(end))
    out = [stream[i:i + size] for i in range(0, len(stream), size)]
    if len(out) > 1 and len(out[-1]) < MIN_TAIL:
        out.pop()
    return [b for b in out if len(b) > 1]


class Reading:
    """What is read, in which order and until which step. ``encode``: text to token ids without a chat template."""

    def __init__(self, plan: dict, folder: str, encode, end: int | None, max_len: int, iters: int):
        size = min(MAX_BLOCK, max(64, int(max_len)))
        self.blocks = blocks([encode(t) for t in read(folder, "texts_train")], size, end)
        self.check = blocks([encode(t) for t in read(folder, "texts_valid")], size, end)[:CHECK_BLOCKS]
        self.steps = min(int(plan.get("steps") or 0), max(0, iters - 1)) if self.blocks else 0
        self.last: dict | None = None

    def order(self, seed: int):
        """Endless block numbers, every round shuffled anew – the same for the same seed."""
        number = 0
        while True:
            round_ = list(range(len(self.blocks)))
            random.Random(seed * 7919 + number).shuffle(round_)
            yield from round_
            number += 1

    def batches(self, size: int, seed: int, skip: int = 0):
        stream = self.order(seed)
        for _ in range(skip * size):
            next(stream)
        while True:
            yield [next(stream) for _ in range(size)]

    def before(self, lessons, offset: int, count: int, size: int, seed: int):
        """``count`` batches of reading, then the lessons. ``offset``: the blocks stand behind the examples."""
        for _, batch in zip(range(count), self.batches(min(size, len(self.blocks)), seed)):
            yield [offset + i for i in batch]
        yield from lessons

    def report(self, emit, at: str, loss: float, **more) -> None:
        """``start`` before the first step, ``gelesen`` after reading, ``ergebnis`` for the state that is kept."""
        self.last = {"at": at, "loss": float(loss)}
        emit("vorwissen", **self.last, steps=self.steps, blocks=len(self.blocks), **more)
