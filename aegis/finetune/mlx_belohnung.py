"""Training with rewards (GRPO, roadmap T9) on the Mac – the same procedure as ``cuda_belohnung.py``, written for MLX.

The rewards are in ``belohnung.py``, the loop is ``learn`` of the worker. The starting state is the first copy of the LoRA
matrices; MLX arrays never change in place, so putting it in and out again costs nothing."""
from __future__ import annotations

import importlib
import json
import os
import time


def write(model, tokenizer, prompts: list, limit: int, temperature: float) -> list[tuple]:
    """One answer per prompt: ``(tokens with end mark, text, ended by itself)``. All at once where mlx-lm can do that."""
    from mlx_lm import stream_generate
    from mlx_lm.sample_utils import make_sampler

    sampler = make_sampler(temp=temperature, top_p=0.95 if temperature > 0 else 0.0)
    stops = set(getattr(tokenizer, "eos_token_ids", None) or [tokenizer.eos_token_id])
    rows: list[list[int]] = [[] for _ in prompts]
    ended = [False] * len(prompts)
    model.eval()
    try:
        generator = importlib.import_module("mlx_lm.generate").BatchGenerator(model, stop_tokens=stops, sampler=sampler)
        places = {uid: i for i, uid in enumerate(generator.insert([list(p) for p in prompts], limit))}
        while answers := generator.next():
            for a in answers:
                rows[places[a.uid]].append(int(a.token))
                ended[places[a.uid]] |= a.finish_reason == "stop"
        if hasattr(generator, "close"):
            generator.close()
    except Exception:  # noqa: BLE001 – not in every version, not for every architecture: one after the other
        rows, ended = [[] for _ in prompts], [False] * len(prompts)
        for i, prompt in enumerate(prompts):
            for a in stream_generate(model, tokenizer, prompt=list(prompt), max_tokens=limit, sampler=sampler):
                if a.finish_reason and rows[i] and len(rows[i]) >= a.generation_tokens:
                    break  # the last message only repeats the last token
                rows[i].append(int(a.token))
                ended[i] |= a.finish_reason == "stop"
    out = []
    for tokens, done in zip(rows, ended):
        end = next((i for i, t in enumerate(tokens) if t in stops), None)
        tokens = tokens if end is None else tokens[:end + 1]
        words = tokens if end is None else tokens[:end]
        out.append((tokens, tokenizer.decode(words).strip(), done or end is not None))
    return out


def _read(path: str) -> list[dict]:
    with open(path, encoding="utf-8") as fh:
        return [json.loads(line) for line in fh if line.strip()]


def train(worker, job: dict) -> None:
    import mlx.core as mx
    import mlx.nn as nn
    from mlx.utils import tree_map
    from mlx_lm import lora

    extra = dict(job.get("extra") or {})
    args = dict(lora.CONFIG_DEFAULTS)
    args.update(job["args"])
    if args.get("fine_tune_type") == "full":
        raise SystemExit("Belohnungstraining gibt es für LoRA und DoRA, nicht für Voll-Training.")
    rules = worker._neighbour("belohnung")
    if rules is None:
        raise SystemExit("Auf diesem Rechner fehlt ein Teil von Ægis (belohnung.py). Bitte aktualisieren.")
    started = time.time()
    cfg = rules.settings(extra)
    seed = int(args.get("seed") or 7)
    mx.random.seed(seed)
    os.makedirs(args["adapter_path"], exist_ok=True)
    again = worker.Resume(args["adapter_path"], args, extra)
    model, tokenizer, num_layers, lora_params = worker.load_lora(args, extra)
    max_len = int(args.get("max_seq_length") or 2048)

    worker.emit("phase", phase="daten")

    def encode(task: dict) -> list[int]:
        for more in ({"tools": task["tools"]} if task.get("tools") else {}, {}):
            try:
                return list(tokenizer.apply_chat_template(task["messages"], add_generation_prompt=True, tokenize=True,
                                                          enable_thinking=False, **more))
            except Exception:  # noqa: BLE001 – template without tools: as a plain question
                if not more:
                    raise
        return []

    def prepared(name: str) -> list[dict]:
        out = []
        for task in _read(os.path.join(args["data"], f"{name}.jsonl")):
            prompt = encode(task)
            limit = rules.answer_limit(task, lambda text: len(tokenizer.encode(text)))
            if len(prompt) + limit <= max(max_len, 512):
                out.append({**task, "ids": prompt, "limit": limit})
        return out

    tasks, checks = prepared("tasks_train"), prepared("tasks_valid")[:rules.MAX_CHECK]
    if not tasks:
        raise SystemExit("Keine prüfbare Aufgabe passt in die eingestellte Länge.")
    checks.sort(key=lambda t: t["limit"])
    rows_at_once = max(1, int(extra.get("rows_at_once") or 4))
    start = model.trainable_parameters() if cfg["beta"] > 0 else None
    diary = rules.Diary()

    def validate():
        total = 0.0
        for i in range(0, len(checks), 8):
            chunk = checks[i:i + 8]
            answers = write(model, tokenizer, [t["ids"] for t in chunk], max(t["limit"] for t in chunk), 0.0)
            total += sum(rules.reward(t, a[1], a[2])["points"] for t, a in zip(chunk, answers))
        model.train()
        return 1 - total / len(checks), total / len(checks)

    def arrays(part: list):
        width = max(len(ids) for ids, _, _ in part)
        inp, tgt, msk = [], [], []
        for ids, cut, _ in part:
            full = ids + [0] * (width - len(ids))
            inp.append(full[:-1])
            tgt.append(full[1:])
            msk.append([1.0 if cut - 1 <= j < len(ids) - 1 else 0.0 for j in range(width - 1)])
        return mx.array(inp), mx.array(tgt), mx.array(msk)

    def logps(mdl, inp, tgt):
        return -nn.losses.cross_entropy(mdl(inp).astype(mx.float32), tgt, reduction="none")

    def terms(mdl, inp, tgt, msk, weight, before, rows: int):
        logp = logps(mdl, inp, tgt)
        each = -weight[:, None] * logp
        drift = mx.zeros_like(logp)
        if start is not None:
            gap = mx.clip(before - logp, -8, 8)
            drift = mx.exp(gap) - gap - 1
            each = each + cfg["beta"] * drift
        count = mx.maximum(msk.sum(axis=1), 1)
        return ((each * msk).sum(axis=1) / count).sum() / rows, mx.stop_gradient(((drift * msk).sum(axis=1) / count).sum()) / rows

    gradient = nn.value_and_grad(model, terms)

    def step(idx):
        rows, scored = [], []
        for i in idx:
            task = tasks[i]
            answers = write(model, tokenizer, [task["ids"]] * cfg["samples"], task["limit"], cfg["temperature"])
            rewards = [rules.reward(task, a[1], a[2]) for a in answers]
            points = [r["points"] for r in rewards]
            scored += points
            diary.add(task, [a[1] for a in answers], rewards)
            rows += [(task["ids"] + a[0], len(task["ids"]), adv) for a, adv in zip(answers, rules.advantages(points))]
        model.train()
        mean = sum(scored) / len(scored)
        # A group in which all attempts are equally good teaches nothing; only the pull to the starting state remains
        todo = rows if start is not None else [r for r in rows if r[2]] or rows[:1]
        grads, drift = None, 0.0
        for i in range(0, len(todo), rows_at_once):
            part = todo[i:i + rows_at_once]
            inp, tgt, msk = arrays(part)
            before = mx.zeros(msk.shape)
            if start is not None:
                now = model.trainable_parameters()
                model.update(start)
                before = mx.stop_gradient(logps(model, inp, tgt))
                mx.eval(before)
                model.update(now)
            (_, pull), new = gradient(model, inp, tgt, msk, mx.array([r[2] for r in part]), before, len(rows))
            grads = new if grads is None else tree_map(lambda a, b: a + b, grads, new)
            mx.eval(grads, pull)
            drift += float(pull)
        return grads, 1 - mean, mean, drift, sum(len(r[0]) for r in rows)

    worker.learn(args, extra, again, model, started=started, num_layers=num_layers, lora_params=lora_params, count=len(tasks),
                 batch=max(1, min(int(args.get("batch_size") or 1), 4)), step=step, validate=validate if checks else None,
                 data=worker.fingerprint([t["ids"] for t in tasks], seed), news=diary.report, keep_start=True,
                 technik={"objective": "grpo", "beta": cfg["beta"], "samples": cfg["samples"], "tasks": len(tasks),
                          "task_kinds": rules.summary(tasks)})
