"""Training with rewards (GRPO, roadmap T9) on the PC. The rewards are in ``belohnung.py``, the loop is ``learn`` of the worker.

One step: the model tries every task of the batch ``samples`` times (with chance), a program scores the attempts, and the attempts
above the average of their group become more likely, those below less likely. A second term holds the model near the state it
started from (its share is ``beta``); that state is simply a copy of the LoRA matrices, put in place for one pass without gradients.
Every batch of attempts is used once, so the usual clipping against old probabilities would never apply and is left out."""
from __future__ import annotations

import contextlib
import json
import os
import time


@contextlib.contextmanager
def _at_start(params: list, start: list):
    """The model as it was before the training."""
    now = [p.data for p in params]
    try:
        for p, s in zip(params, start):
            p.data = s
        yield
    finally:
        for p, n in zip(params, now):
            p.data = n


def write(worker, model, tokenizer, device: str, loss_fn, prompts: list, limit: int, temperature: float) -> list[tuple]:
    """One answer per prompt, all at the same time: ``(tokens with end mark, text, ended by itself)``. ``temperature`` 0: no chance."""
    import torch

    stops = worker.end_ids(tokenizer)
    width = max(len(p) for p in prompts)
    pad = tokenizer.pad_token_id if tokenizer.pad_token_id is not None else 0
    ids = torch.full((len(prompts), width), pad, dtype=torch.long)
    mask = torch.zeros_like(ids)
    for row, p in enumerate(prompts):  # filled up on the left: every answer starts at the same place
        ids[row, width - len(p):] = torch.tensor(p)
        mask[row, width - len(p):] = 1
    chance = {"do_sample": True, "temperature": temperature, "top_p": 0.95, "top_k": 0} if temperature > 0 else {"do_sample": False}
    learning = model.training
    model.eval()
    with torch.no_grad(), loss_fn.writing():
        result = model.generate(ids.to(device), attention_mask=mask.to(device), max_new_tokens=limit, use_cache=True,
                                repetition_penalty=1.0, pad_token_id=pad, eos_token_id=sorted(stops) or None, **chance)
    model.train(learning)
    out = []
    for row in result[:, width:].tolist():
        end = next((i for i, t in enumerate(row) if t in stops), None)
        tokens = row if end is None else row[:end + 1]
        out.append((tokens, tokenizer.decode(tokens, skip_special_tokens=True).strip(), end is not None))
    return out


def _read(path: str) -> list[dict]:
    with open(path, encoding="utf-8") as fh:
        return [json.loads(line) for line in fh if line.strip()]


def train(worker, job: dict) -> None:
    import random

    import torch

    args, extra = dict(job["args"]), dict(job.get("extra") or {})
    method = args.get("fine_tune_type") or "lora"
    if method == "full":
        raise SystemExit("Belohnungstraining gibt es für LoRA und DoRA, nicht für Voll-Training.")
    rules = worker._neighbour("belohnung")
    if rules is None:
        raise SystemExit("Auf diesem Rechner fehlt ein Teil von Ægis (belohnung.py). Bitte aktualisieren.")
    seed = int(args.get("seed", 7))
    random.seed(seed)
    torch.manual_seed(seed)
    os.makedirs(args["adapter_path"], exist_ok=True)
    started = time.time()
    cfg = rules.settings(extra)
    again = worker.Resume(args["adapter_path"], args, extra)
    model, tokenizer, device, quantized, _ = worker.setup_model(args, extra, method)
    max_len = int(args.get("max_seq_length", 2048))

    worker.emit("phase", phase="daten")

    def prepared(name: str) -> list[dict]:
        out = []
        for task in _read(os.path.join(args["data"], f"{name}.jsonl")):
            prompt = worker.encode_prompt(tokenizer, task["messages"], task.get("tools"), enable_thinking=False)[0].tolist()
            limit = rules.answer_limit(task, lambda text: len(tokenizer(text, add_special_tokens=False)["input_ids"]))
            if len(prompt) + limit <= max(max_len, 512):
                out.append({**task, "ids": prompt, "limit": limit})
        return out

    tasks, checks = prepared("tasks_train"), prepared("tasks_valid")[:rules.MAX_CHECK]
    if not tasks:
        raise SystemExit("Keine prüfbare Aufgabe passt in die eingestellte Länge.")
    checks.sort(key=lambda t: t["limit"])  # answered together: similar length saves time
    loss_fn = worker.LossComputer(model, int(extra.get("loss_chunk") or 0))
    pad = tokenizer.pad_token_id if tokenizer.pad_token_id is not None else 0
    rows_at_once = max(1, int(extra.get("rows_at_once") or 4))
    params = [p for p in model.parameters() if p.requires_grad]
    start = [p.detach().clone() for p in params] if cfg["beta"] > 0 else []
    diary = rules.Diary()

    def points(task: dict, answer: tuple) -> dict:
        return rules.reward(task, answer[1], answer[2])

    def validate():
        total = 0.0
        for i in range(0, len(checks), 8):
            chunk = checks[i:i + 8]
            answers = write(worker, model, tokenizer, device, loss_fn, [t["ids"] for t in chunk], max(t["limit"] for t in chunk), 0.0)
            total += sum(points(t, a)["points"] for t, a in zip(chunk, answers))
        return 1 - total / len(checks), total / len(checks)

    def step(idx, first: bool, share: int):
        rows, scored = [], []
        for i in idx:
            task = tasks[i]
            answers = write(worker, model, tokenizer, device, loss_fn, [task["ids"]] * cfg["samples"], task["limit"], cfg["temperature"])
            rewards = [points(task, a) for a in answers]
            scored += [r["points"] for r in rewards]
            diary.add(task, [a[1] for a in answers], rewards)
            better = rules.advantages([r["points"] for r in rewards])
            rows += [((task["ids"] + a[0], [-100] * len(task["ids"]) + a[0]), adv) for a, adv in zip(answers, better)]
        mean = sum(scored) / len(scored)
        useful = [r for r in rows if r[1]] or ([] if start else rows[:1])
        drift = 0.0
        # A group in which all attempts are equally good teaches nothing; only the pull to the starting state remains
        todo = rows if start else useful
        for i in range(0, len(todo), rows_at_once):
            part = todo[i:i + rows_at_once]
            ids, labels, mask = worker.collate([r[0] for r in part], pad, device)
            logp, owner = loss_fn.tokens(model, ids, labels, mask)
            count = torch.zeros(len(part), device=device).index_add(0, owner, torch.ones_like(logp)).clamp(min=1)
            weight = torch.tensor([r[1] for r in part], device=device, dtype=torch.float32)
            each = -weight[owner] * logp
            if start:
                with torch.no_grad(), _at_start(params, start):
                    before, _ = loss_fn.tokens(model, ids, labels, mask)
                gap = (before - logp).clamp(-8, 8)
                pull = torch.exp(gap) - gap - 1
                each = each + cfg["beta"] * pull
                drift += float((pull.detach() / count[owner]).sum())
            loss = (each / count[owner]).sum() / len(rows)
            if first and i == 0:
                worker.check_loss(loss)
            (loss / share).backward()
        return 1 - mean, mean, drift / len(rows), sum(len(r[0][0]) for r in rows)

    worker.learn(args, extra, again, model, loss_fn, started=started, device=device, quantized=quantized, count=len(tasks),
                 batch=max(1, min(int(args.get("batch_size", 1)), 4)), step=step, validate=validate if checks else None,
                 finger=lambda accum: again.tool.fingerprint([t["ids"] for t in tasks], accum, seed) if again.tool else "",
                 technik={"objective": "grpo", "beta": cfg["beta"], "samples": cfg["samples"], "tasks": len(tasks),
                          "task_kinds": rules.summary(tasks)}, news=diary.report, keep_start=True)
