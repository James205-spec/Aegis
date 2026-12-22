#!/usr/bin/env python3
"""Nachgestellte Feintuning-Werkzeuge für den Oberflächentest (``AEGIS_FINETUNE_PYTHON``).

Verhält sich nach außen wie ``python -I aegis/finetune/mlx_worker.py …`` mit installiertem mlx-lm, rechnet aber nichts:
Es meldet eine typische Lernkurve eines 12B-Modells auf einem M3 Pro, Vorher/Nachher-Antworten und legt einen
Adapter ab. So zeigt der Test die Oberfläche in jedem Zustand, ohne Mac und ohne Download. Dass das echte Training
funktioniert, prüft ``tests/test_finetune.py::test_real_mlx_training_end_to_end`` mit MLX und einem Mini-Modell.
"""
import json
import math
import os
import random
import shutil
import sys
import time
import zlib

MARK = "@@AEGIS "
STEP_DELAY = float(os.environ.get("AEGIS_FAKE_MLX_DELAY", "0.12"))
HOT = os.environ.get("AEGIS_FAKE_HOT", "")  # seconds per look while the graphics card is "too hot"
CURVE = os.environ.get("AEGIS_FAKE_MLX_CURVE", "")
DOWNLOAD = os.environ.get("AEGIS_FAKE_MLX_DOWNLOAD", "")
QUALITY = os.environ.get("AEGIS_FAKE_MLX_QUALITY", "")  # „lernrate“: Ergebnis hängt von Lernrate und DPO ab
# Hänger nachstellen (seit 0.64): „120“ = bei Schritt 120 stehen bleiben (nur beim ersten Lauf dieses Trainings),
# „120,stur“ = und auch auf „Beenden“ nicht mehr reagieren (Ægis muss den Worker beenden und den Zwischenstand nehmen)
HANG = os.environ.get("AEGIS_FAKE_MLX_HANG", "")
FINISH_FILE = "beenden"  # wie der echte Worker: liegt die Datei im Arbeitsordner, wird nach dem Schritt beendet


def finish_requested():
    return os.path.exists(FINISH_FILE)


def hang_here(args, it):
    """Bleibt bei Schritt ``it`` stehen, wenn ``AEGIS_FAKE_MLX_HANG`` das will – einmal je Training (Marker im
    Adapter-Ordner), damit das fortgesetzte Training durchläuft."""
    if not HANG or int(HANG.split(",")[0] or 0) != it:
        return
    marker = os.path.join(args["adapter_path"], "fake_hung")
    if os.path.exists(marker):
        return
    with open(marker, "w", encoding="utf-8") as fh:
        fh.write(str(it))
    stubborn = "stur" in HANG
    while True:  # hängt – nur „Beenden“ hilft (außer „stur“)
        time.sleep(0.05)
        if finish_requested() and not stubborn:
            return


def emit(event, **data):
    sys.stdout.write(MARK + json.dumps({"event": event, **data}, ensure_ascii=False) + "\n")
    sys.stdout.flush()


def subject(args):
    """Number standing for the dataset, so that trainings on different data change different weights (merging, roadmap T13)."""
    try:
        with open(os.path.join(args["data"], "train.jsonl"), "rb") as fh:
            return zlib.crc32(fh.readline())
    except (OSError, KeyError, TypeError):
        return 0


def write_tensors(path, shapes, value=0.01, seed=0):
    """Kleine, echte safetensors-Datei (float32) – damit Ægis Adapter zwischen Mac und PC umwandeln kann."""
    import struct

    header, blobs, offset = {}, [], 0
    draw = random.Random(seed)
    for name in sorted(shapes):
        count = 1
        for n in shapes[name]:
            count *= n
        raw = struct.pack(f"<{count}f", *[value * (0.25 + draw.gauss(0, 1)) if seed else value for _ in range(count)])
        header[name] = {"dtype": "F32", "shape": list(shapes[name]), "data_offsets": [offset, offset + len(raw)]}
        blobs.append(raw)
        offset += len(raw)
    encoded = json.dumps(header).encode()
    encoded += b" " * (-len(encoded) % 8)
    with open(path, "wb") as fh:
        fh.write(struct.pack("<Q", len(encoded)) + encoded + b"".join(blobs))


def lora_shapes(rank, layers=2, width=8, mlx=True):
    shapes = {}
    for layer in range(layers):
        for module in ("q_proj", "v_proj"):
            if mlx:
                stem = f"model.layers.{layer}.self_attn.{module}"
                shapes[f"{stem}.lora_a"] = (width, rank)
                shapes[f"{stem}.lora_b"] = (rank, width)
            else:
                stem = f"base_model.model.model.layers.{layer}.self_attn.{module}"
                shapes[f"{stem}.lora_A.weight"] = (rank, width)
                shapes[f"{stem}.lora_B.weight"] = (width, rank)
    return shapes


def download_like_qwen():
    """Wie ``hf_laden.py`` beim Basismodell Qwen3-4B: sieben kleine Dateien sofort, dann zwei große Teile mit ~16 MB/s.
    ``AEGIS_FAKE_MLX_DOWNLOAD`` = Sekunden je Meldung; mit Zusatz „,haengt“ bleibt der Download zwischendurch stehen
    und wird neu angesetzt."""
    every = float(DOWNLOAD.split(",")[0] or 0.5)
    stuck = "haengt" in DOWNLOAD
    small = 11_400_000
    parts = [("model-00001-of-00003.safetensors", 3_957_900_000), ("model-00002-of-00003.safetensors", 3_987_700_000),
             ("model-00003-of-00003.safetensors", 99_600_000)]
    total = small + sum(size for _, size in parts)
    got = {name: 0 for name, _ in parts}
    speed = {name: 0 for name, _ in parts}
    rate = 16_800_000 * 25  # zeitlich gerafft: jede Meldung steht für 25 s Download
    step, stalled, restarts, note = 0, 0, 0, ""
    while any(got[n] < s for n, s in parts):
        step += 1
        if stuck and 6 <= step < 10:
            stalled += 60
            for n in speed:
                speed[n] = 0
        else:
            if stuck and step == 10:
                restarts, note, stalled = 1, "Neu angesetzt (1. Mal): seit 5 Min. kam nichts mehr an – geht dort weiter, wo es stand.", 0
            open_parts = [(n, s) for n, s in parts[:2] if got[n] < s] or [(n, s) for n, s in parts if got[n] < s]
            for n, s in open_parts:
                add = min(s - got[n], rate // len(open_parts))
                got[n] += add
                speed[n] = add // 25
        done_files = 7 + sum(1 for n, s in parts if got[n] >= s)
        have = small + sum(got.values())
        current = sum(speed.values())
        files = [{"name": n, "bytes": got[n], "total": s, "speed": speed[n]} for n, s in parts if got[n] < s][:4]
        emit("download", done=min(done_files, 10), total=10, bytes=have, total_bytes=total, speed=current,
             eta=round((total - have) / current) if current else 0, files=files, repo="Qwen/Qwen3-4B",
             stalled=stalled if stalled >= 90 else 0, restarts=restarts, note=note)
        time.sleep(every)


def _lines(path):
    try:
        with open(path, encoding="utf-8") as fh:
            return sum(1 for line in fh if line.strip())
    except OSError:
        return 0


def write_adapter(args, value=0.01, extra=None):
    os.makedirs(args["adapter_path"], exist_ok=True)
    with open(os.path.join(args["adapter_path"], "fake_quality.json"), "w", encoding="utf-8") as fh:
        json.dump({"learning_rate": args.get("learning_rate"), "rank": int((args.get("lora_parameters") or {}).get("rank", 8)), "objective": (extra or {}).get("objective", "")}, fh)
    lora = args.get("lora_parameters") or {}
    rank = int(lora.get("rank", 8))
    resumed = args.get("resume_adapter_file") or ""
    write_tensors(os.path.join(args["adapter_path"], "adapters.safetensors"), lora_shapes(rank),
                  0.02 if resumed else value, seed=subject(args))
    with open(os.path.join(args["adapter_path"], "adapter_config.json"), "w", encoding="utf-8") as fh:
        json.dump({"fine_tune_type": args.get("fine_tune_type", "lora"), "num_layers": args.get("num_layers", 16),
                   "lora_parameters": {"rank": rank, "scale": float(lora.get("scale", 20.0)),
                                       "dropout": float(lora.get("dropout", 0.0))},
                   "resumed_from": resumed}, fh)


def train_dpo(job):
    """Präferenztraining wie der echte Worker (seit 0.55): Selbstprüfung, Referenz, Verlust und „richtig vorgezogen“."""
    args, extra = job["args"], job.get("extra") or {}
    iters = int(args["iters"])
    emit("phase", phase="laden")
    time.sleep(STEP_DELAY)
    emit("phase", phase="daten")
    pairs = _lines(os.path.join(args["data"], "pairs_train.jsonl"))
    wrong = 0
    if extra.get("self_play", True):
        emit("phase", phase="selbstpruefung")
        total = min(int(extra.get("self_play_max") or 40), _lines(os.path.join(args["data"], "train.jsonl")))
        for i in range(total):
            wrong += 1 if i % 3 == 0 else 0  # etwa jede dritte eigene Antwort verfehlt die Kernaussagen
            emit("selbstpruefung", asked=i + 1, wrong=wrong, total=total)
            time.sleep(STEP_DELAY / 3)
    objective = extra.get("objective") or "dpo"
    if objective in ("dpo", "kto"):
        emit("phase", phase="referenz")
    time.sleep(STEP_DELAY * 2)
    emit("phase", phase="training", examples=pairs + wrong)
    kinds = dict(extra.get("pair_kinds") or {})
    if wrong:
        kinds["eigener_fehler"] = wrong
    tech = {"chunked_loss": bool(extra.get("loss_chunk")), "packing": False, "token_norm": False, "neftune": 0.0,
            "loraplus": 0.0, "objective": objective, "beta": float(extra.get("beta") or 0.1), "pairs": pairs + wrong,
            "thumbs_up": int(kinds.get("gut") or 0),
            "pair_kinds": kinds, "self_play_wrong": wrong}
    emit("technik", **tech)
    report = max(1, int(args.get("steps_per_report", 10)))
    every = max(1, int(args.get("steps_per_eval", 50)))
    start = time.time()
    emit("val", iteration=0, loss=0.82, accuracy=0.31, elapsed=0)
    best, acc = None, 0.31
    for it in range(1, iters + 1):
        if it % report == 0 or it == iters:
            loss = 0.3 + 0.52 * math.exp(-it / (iters * 0.3)) + 0.03 * math.sin(it)
            emit("train", iteration=it, loss=round(loss, 4), lr=5e-6, tokens_per_sec=160.0, trained_tokens=0,
                 peak_memory=10.4, elapsed=time.time() - start, accuracy=round(min(1, 0.98 - 0.6 * math.exp(-it / (iters * 0.25))), 3),
                 margin=round(3.2 * (1 - math.exp(-it / (iters * 0.3))), 3))
            time.sleep(STEP_DELAY)
        if it % every == 0 or it == iters:
            val = round(0.36 + 0.46 * math.exp(-it / (iters * 0.3)), 4)
            acc = round(0.94 - 0.63 * math.exp(-it / (iters * 0.25)), 3)
            emit("val", iteration=it, loss=val, accuracy=acc, elapsed=time.time() - start)
            if best is None or val < best[1]:
                best = (it, val)
                emit("best", iteration=it, loss=val)
    write_adapter(args, 0.03, extra)
    emit("done", adapter_path=args["adapter_path"], elapsed=time.time() - start, stopped_early=False,
         best_iteration=best[0] if best else 0, best_loss=best[1] if best else None, technik={**tech, "accuracy": acc})


def train_grpo(job):
    """Training with rewards like the real worker (roadmap T9): points rise, attempts are scored with the real rules."""
    import importlib.util
    from pathlib import Path

    spec = importlib.util.spec_from_file_location("belohnung", Path(__file__).resolve().parents[1] / "aegis/finetune/belohnung.py")
    rules = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(rules)
    args, extra = job["args"], job.get("extra") or {}
    with open(os.path.join(args["data"], "tasks_train.jsonl"), encoding="utf-8") as fh:
        tasks = [json.loads(line) for line in fh if line.strip()]
    iters, samples = int(args["iters"]), int(extra.get("samples") or 6)
    emit("phase", phase="laden")
    time.sleep(STEP_DELAY)
    emit("phase", phase="training", examples=len(tasks))
    tech = {"chunked_loss": bool(extra.get("loss_chunk")), "packing": False, "token_norm": False, "neftune": 0.0, "loraplus": 0.0,
            "objective": "grpo", "beta": float(extra.get("beta") or 0.04), "samples": samples, "tasks": len(tasks),
            "task_kinds": rules.summary(tasks)}
    emit("technik", **tech)
    diary, start, best, acc = rules.Diary(), time.time(), None, 0.46
    emit("val", iteration=0, loss=0.54, accuracy=acc, elapsed=0)
    order = sorted(tasks, key=lambda t: t["kind"] != "quelle")  # the page shows a fact with its source
    report, every = max(1, int(args.get("steps_per_report", 10))), max(1, int(args.get("steps_per_eval", 50)))
    for it in range(1, iters + 1):
        task = order[it % max(1, min(len(order), 40))]
        right = task["reference"] or json.dumps((task.get("expected") or [{}])[0], ensure_ascii=False)
        wrong = right.split(" [")[0] + "." if " [" in right else "Das weiß ich leider nicht genau."
        texts = [right if (it + n) % 6 < 2 + 3 * it / iters else wrong for n in range(samples)]
        diary.add(task, texts, [rules.reward(task, t) for t in texts])
        if it % report == 0 or it == iters:
            mean = 0.88 - 0.44 * math.exp(-it / (iters * 0.35)) + 0.02 * math.sin(it)
            emit("train", iteration=it, loss=round(1 - mean, 4), lr=5e-5, tokens_per_sec=210.0, trained_tokens=0, peak_memory=9.1,
                 elapsed=time.time() - start, accuracy=round(mean, 3), margin=0.02, **diary.report())
            time.sleep(STEP_DELAY)
        if it % every == 0 or it == iters:
            acc = round(0.93 - 0.47 * math.exp(-it / (iters * 0.3)), 3)
            emit("val", iteration=it, loss=round(1 - acc, 4), accuracy=acc, elapsed=time.time() - start)
            if best is None or 1 - acc < best[1]:
                best = (it, round(1 - acc, 4))
                emit("best", iteration=it, loss=best[1])
    write_adapter(args, 0.03, extra)
    emit("done", adapter_path=args["adapter_path"], elapsed=time.time() - start, stopped_early=False, best_iteration=best[0],
         best_loss=best[1], technik={**tech, "accuracy": acc})


def train(job):
    args = job["args"]
    if (job.get("extra") or {}).get("objective") == "grpo":
        return train_grpo(job)
    if (job.get("extra") or {}).get("objective", "sft") != "sft":
        return train_dpo(job)
    iters = int(args["iters"])
    emit("phase", phase="download")
    if DOWNLOAD:
        download_like_qwen()
    else:
        for i in range(1, 8):
            emit("download", done=i, total=7)
            time.sleep(STEP_DELAY)
    emit("phase", phase="laden")
    time.sleep(STEP_DELAY * 2)
    emit("phase", phase="daten")
    # Reading before learning (T15): held-back texts surprise the model less and less
    reading = int(((job.get("extra") or {}).get("vorwissen") or {}).get("steps") or 0)
    blocks = _lines(os.path.join(args["data"], "texts_train.jsonl")) if reading else 0

    def knows(where, loss):
        if reading:
            emit("vorwissen", at=where, loss=loss, steps=reading, blocks=blocks)

    emit("phase", phase="lesen" if reading else "training", examples=0)
    knows("start", 3.52)
    report = max(1, int(args.get("steps_per_report", 10)))
    every = max(1, int(args.get("steps_per_eval", 50)))
    start = time.time()
    plan = (job.get("extra") or {}).get("weiter") or {}  # continue exactly, like the real workers since T5
    first, offset = resume_point(args, plan)
    iters = int(plan.get("iters") or iters)

    def at(step):
        return {"iteration": step - offset, "abs": step} if plan.get("resume") else {"iteration": step}

    if plan.get("resume"):
        emit("resumed", **at(first), exact=first > 0, data=True)
    if not first:
        emit("val", iteration=0, loss=2.91, elapsed=0)
    trained = 0
    best = None
    save_every = max(1, int(args.get("save_every", 100)))
    by_user = False
    done_it = 0
    for it in range(first + 1, iters + 1):
        hang_here(args, it)
        done_it = it
        if HOT and not first and it == max(2, iters // 3):  # the card is too hot for a moment (T17)
            for degrees in (87, 83, 79):
                emit("kuehlen", on=True, kind="grad", value=degrees)
                emit("alive")
                time.sleep(float(HOT))
            emit("kuehlen", on=False, seconds=140, kind="grad", value=75)
        until = float(((job.get("extra") or {}).get("pausen") or {}).get("until") or 0)
        if it > first + 1 and (os.path.exists("pause") or until and time.time() >= until):  # end of the night, or unplugged
            checkpoint(args, job.get("extra"))
            save_state(args, it - 1, iters)
            emit("checkpoint", **at(it - 1))
            emit("paused")
            sys.exit(0)
        if reading and it == reading + 1:
            knows("gelesen", 2.31)
            emit("phase", phase="training", examples=0)
        if it % save_every == 0 and it != iters:
            checkpoint(args, job.get("extra"))
            save_state(args, it, iters)
            emit("checkpoint", **at(it))
        if finish_requested():
            by_user = True
            break
        if it % report == 0 or it == iters:
            loss = 0.62 + 2.2 * math.exp(-it / (iters * 0.22)) + 0.07 * math.sin(it * 0.9)
            trained += report * 430
            if it <= reading:
                loss = 2.3 + 1.2 * math.exp(-it / (reading * 0.4)) + 0.05 * math.sin(it * 0.9)
            emit("train", **at(it), loss=round(loss, 4), lr=1e-5, tokens_per_sec=182.0 + 6 * math.sin(it),
                 trained_tokens=trained, peak_memory=9.8, elapsed=time.time() - start)
            time.sleep(STEP_DELAY)
        if it % every == 0 or it == iters:
            val = round(0.78 + 2.0 * math.exp(-it / (iters * 0.25)) + (0.004 * it / iters if it > iters * 0.8 else 0), 4)
            if CURVE == "auswendig" and it > iters * 0.4:  # lernt ab 40 % auswendig: Prüfkurve steigt wieder
                val = round(val + 0.9 * ((it / iters) - 0.4), 4)
            elif CURVE == "lernt_noch":  # fällt bis zum letzten Schritt deutlich
                val = round(0.6 + 2.2 * math.exp(-it / (iters * 0.7)), 4)
            emit("val", **at(it - 1), loss=val, elapsed=time.time() - start)
            if it <= reading:
                continue
            if best is None or val < best[1]:
                best = (it - 1, val)
                emit("best", **at(it - 1), loss=val)
    write_adapter(args, extra=job.get("extra"))
    knows("ergebnis", 2.44)
    shutil.rmtree(os.path.join(args["adapter_path"], "weiter"), ignore_errors=True)
    emit("done", adapter_path=args["adapter_path"], elapsed=time.time() - start, stopped_early=by_user,
         best_iteration=at(best[0])["iteration"] if best else 0, best_loss=best[1] if best else None,
         finished_by_user=by_user, last_iteration=at(done_it)["iteration"], last_abs=done_it,
         best_abs=best[0] if best else 0)


def state_file(args):
    return os.path.join(args["adapter_path"], "weiter", "stand.safetensors")


def save_state(args, it, iters):
    os.makedirs(os.path.dirname(state_file(args)), exist_ok=True)
    with open(state_file(args), "w", encoding="utf-8") as fh:
        json.dump({"iteration": it, "iters": iters}, fh)


def resume_point(args, plan):
    """(step to continue from, step Ægis believed in)"""
    if not plan.get("resume"):
        shutil.rmtree(os.path.join(args["adapter_path"], "weiter"), ignore_errors=True)
        return 0, 0
    try:
        with open(state_file(args), encoding="utf-8") as fh:
            return int(json.load(fh)["iteration"]), int(plan.get("offset") or 0)
    except (OSError, ValueError, KeyError):
        return int(plan.get("offset") or 0), int(plan.get("offset") or 0)


def checkpoint(args, extra=None):
    """Zwischenstand ablegen (der PC-Ersatz überschreibt das mit dem PEFT-Format)."""
    write_adapter(args, extra=extra)


BEFORE = {
    "Passw": "Ein sicheres Passwort sollte lang sein und Sonderzeichen enthalten. Viele Unternehmen empfehlen "
             "acht oder mehr Zeichen.",
    "USB": "USB-Sticks sind praktisch, können aber Schadsoftware enthalten. Scannen Sie sie am besten mit einem "
           "Virenscanner.",
    "Besuch": "Besucher sollten sich in der Regel anmelden. Fragen Sie am besten Ihre Vorgesetzten, wie das bei "
              "Ihnen geregelt ist.",
    "Laptop": "Wenden Sie sich an Ihre IT-Abteilung oder die Polizei, wenn ein Gerät verloren geht.",
}
AFTER = {
    "Passw": "Bei uns müssen Passwörter mindestens zwölf Zeichen lang sein – und der Passwort-Manager ist Pflicht. "
             "Verschick Passwörter nie per E-Mail. (Richtlinie „Passwörter“)",
    "USB": "Nein. USB-Sticks aus unbekannter Quelle sind bei uns verboten. Gib den Stick bei der IT-Hotline ab. "
           "(Richtlinie „Laptops und mobile Geräte“)",
    "Besuch": "Besucher melden sich immer am Empfang an. In Serverräume dürfen sie nur in Begleitung. "
              "(Richtlinie „Besucher“)",
    "Laptop": "Melde das Gerät spätestens nach einer Stunde der IT-Hotline. (Richtlinie „Laptops und mobile Geräte“)",
}


GENERIC = ("Das ist von Unternehmen zu Unternehmen verschieden. Üblich ist, sich an die IT-Abteilung zu wenden "
           "und die internen Vorgaben zu beachten.")


def answer(table, prompt):
    for key, text in table.items():
        if key.lower() in prompt.lower():
            return text
    return GENERIC if table is BEFORE else next(iter(table.values()))


def drop_rate(adapter_path="") -> float:
    """Wie gut das nachgestellte Modell gelernt hat, hängt von den Einstellungen des Trainings ab (beim Adapter
    vermerkt): Lernrate nahe 2e-5 am besten, Präferenztraining ohne Aussetzer. So findet die Einstellungssuche des
    Autopiloten im Oberflächentest einen echten Gewinner."""
    try:
        with open(os.path.join(adapter_path, "fake_quality.json"), encoding="utf-8") as fh:
            info = json.load(fh)
    except (OSError, ValueError, TypeError):
        return 0.34
    if (info.get("objective") or "sft") != "sft":
        return 0.0
    away = abs(math.log2(float(info.get("learning_rate") or 1e-5) / 2e-5))
    return min(0.6, 0.12 + 0.13 * away + 0.04 * abs(math.log2((info.get("rank") or 32) / 32)))


def reference(adapter_path="") -> dict:
    """Erwartete Antworten aus den Prüfbeispielen – das nachgestellte Modell „hat gut gelernt“."""
    out = {}
    rate = drop_rate(adapter_path)
    for name in ("valid.jsonl", "test.jsonl"):
        try:
            with open(os.path.join("data", name), encoding="utf-8") as fh:
                for i, line in enumerate(fh):
                    messages = json.loads(line)["messages"]
                    answer_text = messages[-1]["content"]
                    if QUALITY == "lernrate":  # Autopilot-Test: je nach Einstellung fehlt ein Teil jeder Antwort
                        words = answer_text.split()
                        keep = max(3, math.ceil(len(words) * (1 - rate)))
                        if rate and keep < len(words):
                            answer_text = " ".join(words[:keep]) + " …"
                    elif i % 3 == 1:  # nicht perfekt: manchmal fehlt der letzte Satz
                        answer_text = answer_text.rsplit(". ", 1)[0] + "."
                    out[messages[-2]["content"]] = answer_text
        except (OSError, ValueError, KeyError, IndexError):
            pass
    return out


def compare(job):
    before, after = [], []
    learned = reference(job.get("adapter_path") or "")
    for i, messages in enumerate(job["prompts"]):
        prompt = messages[-1]["content"]
        before.append(answer(BEFORE, prompt))
        emit("compare", which="vorher", index=i)
        time.sleep(STEP_DELAY)
    for i, messages in enumerate(job["prompts"]):
        prompt = messages[-1]["content"]
        after.append(learned.get(prompt) or answer(AFTER, prompt))
        emit("compare", which="nachher", index=i)
        time.sleep(STEP_DELAY)
    tools_before, tools_after = [], []
    cases = job.get("tool_prompts") or []
    for i, case in enumerate(cases):  # Werkzeug-Prüffälle: vorher oft daneben, nachher fast immer richtig
        expected = case.get("expected") or []
        tools_before.append(fake_call(expected, "vorher", i))
        tools_after.append(fake_call(expected, "nachher", i, last=i == len(cases) - 1))
        emit("compare", which="werkzeuge", index=i)
        time.sleep(STEP_DELAY / 2)
    emit("done", before=before, after=after, tools_before=tools_before, tools_after=tools_after)


def fake_call(expected, which, i, last=False):
    """Roher Text wie von Qwen: <tool_call>{…}</tool_call> – oder eine Antwort ohne Aufruf."""
    if not expected:
        return "Gern – das beantworte ich direkt." if which == "nachher" or i % 2 else \
            '<tool_call>\n{"name": "web_search", "arguments": {"query": "Antwort"}}\n</tool_call>'
    call = dict(expected[0])
    args = dict(call.get("arguments") or {})
    if which == "vorher":
        if i % 3 == 1:
            return "Das kann ich leider nicht nachsehen. Bitte prüfen Sie das selbst."
        if i % 3 == 0 and args:
            key = next(iter(args))
            args[key] = "?"
    elif last and args:
        key = next(iter(args))
        args[key] = "ungefähr"
    return "<tool_call>\n" + json.dumps({"name": call["name"], "arguments": args}, ensure_ascii=False) + "\n</tool_call>"


def export(job):
    out = job["out_path"]
    os.makedirs(out, exist_ok=True)
    with open(os.path.join(out, "adapter_model.safetensors"), "wb") as fh:
        fh.write(b"\0" * (int(os.environ.get("AEGIS_FAKE_ADAPTER_BYTES", str(57 * 1024 * 1024)))))
    with open(os.path.join(out, "adapter_config.json"), "w", encoding="utf-8") as fh:
        json.dump({"peft_type": "LORA", "r": 16, "lora_alpha": 320, "target_modules": ["q_proj", "v_proj"]}, fh)
    emit("done", out_path=out, tensors=320, targets=["q_proj", "v_proj"])


def fuse(job):
    emit("phase", phase="verschmelzen")
    out = job["out_path"]
    os.makedirs(out, exist_ok=True)
    for name in ("config.json", "tokenizer.json", "tokenizer_config.json"):
        with open(os.path.join(out, name), "w", encoding="utf-8") as fh:
            fh.write("{}")
    with open(os.path.join(out, "model.safetensors"), "wb") as fh:
        fh.write(b"\0" * 4096)
    time.sleep(STEP_DELAY * 3)
    emit("done", out_path=out, bytes=4096, layers=112)


def main():
    argv = [a for a in sys.argv[1:] if a != "-I"]
    if argv and argv[0] == "-c" and "runpy" in argv[1]:  # conversion script (llama.cpp): any Python will do
        os.execv("/usr/bin/env", ["env", "python3", "-I", *argv])
    if argv and argv[0] == "-c":  # Prüfung „ist mlx-lm installiert?“
        print("0.32.2 0.32.4")
        return
    command, path = argv[1], argv[2]
    with open(path, encoding="utf-8") as fh:
        job = json.load(fh)
    {"train": train, "compare": compare, "export": export, "fuse": fuse}[command](job)


if __name__ == "__main__":
    main()
