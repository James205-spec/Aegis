"""Echtes Mini-Training mit dem CUDA-Worker des KI-Rechners – LoRA, DoRA, Voll-Training, Vergleich, Verschmelzen,
dazu Weitertrainieren mit einem Adapter, der den Weg PC → Mac-Format → PC hinter sich hat (aegis/finetune/adapters.py).

    python tests/torch_smoke.py ARBEITSORDNER

Braucht nur ein Python mit torch, transformers, peft und tokenizers (keine Ægis-Abhängigkeiten), damit es auch im
Windows-Workflow läuft. Ohne Grafikkarte rechnet es auf dem Prozessor (ein paar Sekunden). Exit-Code 0 = alles gut.
"""
import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
WORKER = ROOT / "aegis" / "finetune" / "cuda_worker.py"
MARK = "@@AEGIS "
CHAT = [{"role": "system", "content": "Du bist der Assistent der Nordlicht GmbH – für Größe, Maß und Übersicht."},
        {"role": "user", "content": "Darf ich USB-Sticks benutzen?"},
        {"role": "assistant", "content": "Nein. USB-Sticks aus unbekannter Quelle sind verboten."}]


def worker(folder: Path, command: str, job: dict) -> dict:
    path = folder / f"{command}.json"
    path.write_text(json.dumps(job), encoding="utf-8")
    proc = subprocess.run([sys.executable, "-I", str(WORKER), command, str(path)], capture_output=True, text=True,
                          encoding="utf-8", errors="replace", timeout=900)
    events = [json.loads(line[len(MARK):]) for line in proc.stdout.splitlines() if line.startswith(MARK)]
    final = next((e for e in reversed(events) if e["event"] in ("done", "error")), None)
    if not final or final["event"] != "done":
        raise SystemExit(f"{command}: {final}\n{proc.stdout[-3000:]}\n{proc.stderr[-3000:]}")
    final["events"] = events
    return final


def _adapters():
    """aegis/finetune/adapters.py direkt laden – braucht nur numpy, nicht die übrigen Ægis-Pakete."""
    import importlib.util

    spec = importlib.util.spec_from_file_location("aegis_adapters", ROOT / "aegis" / "finetune" / "adapters.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def main(folder: Path) -> None:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")  # Windows-Konsole: cp1252 kennt „→“ nicht
    folder.mkdir(parents=True, exist_ok=True)
    model = folder / "mini"
    subprocess.run([sys.executable, str(ROOT / "tests" / "make_tiny_llama.py"), str(model)], check=True)
    data = folder / "data"
    data.mkdir(exist_ok=True)
    for name, n in (("train", 16), ("valid", 4)):
        (data / f"{name}.jsonl").write_text("\n".join(json.dumps({"messages": CHAT}) for _ in range(n)), encoding="utf-8")
    first_loss, last_loss = {}, {}
    for method in ("lora", "dora", "full"):
        adapter = folder / f"adapter-{method}"
        done = worker(folder, "train", {
            "args": {"model": str(model), "data": str(data), "iters": 12, "fine_tune_type": method, "batch_size": 2,
                     "num_layers": 2, "learning_rate": 5e-3 if method != "full" else 1e-3, "steps_per_report": 2,
                     "steps_per_eval": 4, "save_every": 6, "max_seq_length": 128, "adapter_path": str(adapter),
                     "grad_checkpoint": method == "full", "lora_parameters": {"rank": 4, "scale": 2.0},
                     "lr_schedule": {"name": "cosine_decay", "arguments": [5e-3, 10, 5e-4], "warmup": 2}},
            "extra": {"patience": 0, "keep_best": True}})
        kinds = {e["event"] for e in done["events"]}
        assert {"train", "val", "phase"} <= kinds, kinds
        train = [e["loss"] for e in done["events"] if e["event"] == "train"]
        first_loss[method] = train[0]
        last_loss[method] = train[-1]
        if method != "full":
            assert (adapter / "adapter_model.safetensors").exists() and (adapter / "adapter_config.json").exists()
            cfg = json.loads((adapter / "adapter_config.json").read_text(encoding="utf-8"))
            assert cfg["r"] == 4 and cfg["lora_alpha"] == 8.0 and cfg["use_dora"] == (method == "dora"), cfg
        else:
            assert (adapter / "config.json").exists() and list(adapter.glob("*.safetensors"))
        print(f"{method}: Verlust {train[0]:.3f} → {train[-1]:.3f} auf {done.get('device')}")
    out = worker(folder, "compare", {"model": str(model), "adapter_path": str(folder / "adapter-lora"),
                                     "prompts": [CHAT[:-1]], "max_tokens": 8})
    assert len(out["before"]) == 1 and len(out["after"]) == 1
    fused = folder / "fused"
    worker(folder, "fuse", {"model": str(model), "adapter_path": str(folder / "adapter-dora"), "out_path": str(fused)})
    assert (fused / "config.json").exists() and list(fused.glob("*.safetensors")) and not list(fused.glob("adapter_*"))
    # Dasselbe Modell auf dem anderen Rechner weitertrainieren: PEFT → MLX → PEFT, dann mit diesem Stand weiter
    ad = _adapters()
    ad.peft_to_mlx(folder / "adapter-lora", folder / "mlx-format")
    ad.mlx_to_peft(folder / "mlx-format", folder / "portable", base_model="mini")
    before, _ = ad.read_safetensors(folder / "adapter-lora" / "adapter_model.safetensors")
    after, _ = ad.read_safetensors(folder / "portable" / "adapter_model.safetensors")
    assert sorted(before) == sorted(after) and all((before[k] == after[k]).all() for k in before), "Umwandlung verlustbehaftet"
    resumed = worker(folder, "train", {
        "args": {"model": str(model), "data": str(data), "iters": 4, "fine_tune_type": "lora", "batch_size": 2,
                 "num_layers": 2, "learning_rate": 5e-3, "steps_per_report": 2, "steps_per_eval": 4, "save_every": 4,
                 "max_seq_length": 128, "adapter_path": str(folder / "adapter-weiter"),
                 "resume_adapter": str(folder / "portable"), "lora_parameters": {"rank": 4, "scale": 2.0}},
        "extra": {"patience": 0, "keep_best": True}})
    loss = [e["loss"] for e in resumed["events"] if e["event"] == "train"][0]
    # Mit dem übertragenen Stand beginnt der Verlust dort, wo das erste Training aufhörte – nicht wieder vorn
    learned = first_loss["lora"] - last_loss["lora"]
    assert loss < first_loss["lora"] - learned * 0.5, (loss, first_loss["lora"], last_loss["lora"])
    print(f"weitertrainiert (übertragener Adapter): Verlust beginnt bei {loss:.3f} statt {first_loss['lora']:.3f}")
    # Vom Mac übernommenes Modell auf dem PC verschmelzen (Bereitstellen „fused“ eines übertragenen Adapters)
    worker(folder, "fuse", {"model": str(model), "adapter_path": str(folder / "portable"),
                            "out_path": str(folder / "fused-portable")})
    assert (folder / "fused-portable" / "config.json").exists()
    print("Echtes Training (LoRA, DoRA, Voll), Vergleich, Verschmelzen und Weitertrainieren in Ordnung.")
    profi(folder, model)
    dpo(folder, model)
    more_preferences(folder, model)


WORDS = "Nein . USB-Sticks aus unbekannter Quelle sind verboten – für Größe , Maß und Übersicht".split()


def _varied(n: int, seed: int) -> list[dict]:
    """Beispiele mit sehr unterschiedlich langen Antworten – da lohnt Packing."""
    import random

    rng = random.Random(seed)
    rows = []
    for i in range(n):
        answer = " ".join(rng.choice(WORDS) for _ in range(rng.choice([3, 5, 9, 20, 40])))
        rows.append({"messages": CHAT[:2] + [{"role": "assistant", "content": answer}]})
    return rows


def _cuda_worker():
    import importlib.util

    spec = importlib.util.spec_from_file_location("aegis_cuda_worker", WORKER)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def equal_gradients(model_dir: Path) -> None:
    """Gestückelte Verlustberechnung und Packing rechnen dasselbe wie der klassische Weg – Verlust UND Gradienten."""
    import torch
    from peft import LoraConfig, get_peft_model

    cw = _cuda_worker()
    torch.manual_seed(0)
    base, tok, device, _ = cw.load_base(str(model_dir), "")
    model = get_peft_model(base, LoraConfig(r=4, lora_alpha=8, target_modules=cw.target_pattern(4, -1, "alle"),
                                            task_type="CAUSAL_LM"))
    for name, p in model.named_parameters():  # B ≠ 0, sonst wären die Gradienten der A-Matrizen trivial null
        if "lora_B" in name:
            torch.nn.init.normal_(p, std=0.05)
    model.eval()  # ohne Dropout – beide Wege sollen exakt vergleichbar sein
    items = [cw.encode(tok, r, 256, True) for r in _varied(5, 3)]
    ids, labels, mask = cw.collate(items, tok.pad_token_id, device)

    def grads(fn):
        model.zero_grad()
        total, count = fn()
        (total / count).backward()
        return float(total), {n: p.grad.clone() for n, p in model.named_parameters() if p.grad is not None}

    plain = cw.LossComputer(model, 0)
    ref, g_ref = grads(lambda: plain(model, ids, labels, mask=mask))
    chunked = cw.LossComputer(model, 5)
    assert chunked.chunked, "Ausgabekopf nicht gefunden"
    got, g_got = grads(lambda: chunked(model, ids, labels, mask=mask))
    p_ids, p_labels, p_pos, _ = cw.collate_packed(items, 256, tok.pad_token_id, device)
    packed, g_packed = grads(lambda: chunked(model, p_ids, p_labels, pos=p_pos))
    chunked.restore()
    for label, value, g in (("gestückelt", got, g_got), ("gepackt", packed, g_packed)):
        assert abs(value - ref) < 1e-3 * max(1.0, abs(ref)), (label, value, ref)
        worst = max(float((g[n] - g_ref[n]).abs().max() / (g_ref[n].abs().max() + 1e-12)) for n in g_ref)
        assert sorted(g) == sorted(g_ref) and worst < 1e-3, (label, worst)
    print(f"Gestückelter Verlust und Packing: gleicher Verlust ({ref:.4f}) und gleiche Gradienten "
          f"({model_dir.name})")


def profi(folder: Path, model: Path) -> None:
    """0.54: Packing, gestückelte Verlustberechnung, Token-Mittel beim Sammeln, NEFTune, LoRA+ und EOS-Prüfung."""
    data = folder / "data-profi"
    data.mkdir(exist_ok=True)
    for name, n, seed in (("train", 24, 1), ("valid", 6, 2)):
        (data / f"{name}.jsonl").write_text("\n".join(json.dumps(r) for r in _varied(n, seed)), encoding="utf-8")
    equal_gradients(model)
    gemma = folder / "mini-gemma2"
    subprocess.run([sys.executable, str(ROOT / "tests" / "make_tiny_llama.py"), str(gemma), "gemma2"], check=True)
    equal_gradients(gemma)
    for name, path in (("llama", model), ("gemma2", gemma)):
        done = worker(folder, "train", {
            "args": {"model": str(path), "data": str(data), "iters": 16, "fine_tune_type": "lora", "batch_size": 4,
                     "grad_accumulation_steps": 2, "num_layers": -1, "learning_rate": 5e-3, "steps_per_report": 4,
                     "steps_per_eval": 8, "save_every": 8, "max_seq_length": 128,
                     "adapter_path": str(folder / f"adapter-profi-{name}"), "lora_parameters": {"rank": 4, "scale": 2.0}},
            "extra": {"patience": 0, "keep_best": True, "targets": "alle", "packing": True, "loss_chunk": 7,
                      "neftune": 5.0, "loraplus": 16.0}})
        tech = next(e for e in done["events"] if e["event"] == "technik")
        assert tech["chunked_loss"] and tech["token_norm"] and tech["neftune"] == 5.0 and tech["loraplus"] == 16.0, tech
        if name == "llama":
            assert tech["packing"], tech
        final = done["technik"]
        assert final["fill"] >= final["fill_plain"], final
        train = [e["loss"] for e in done["events"] if e["event"] == "train"]
        assert train[-1] < train[0], train
        assert all("fill" in e for e in done["events"] if e["event"] == "train")
        print(f"Profi-Technik {name}: Verlust {train[0]:.3f} → {train[-1]:.3f}, Packing {'an' if final['packing'] else 'aus'}"
              f", Auslastung {final['fill']:.0%} statt {final['fill_plain']:.0%}")


def dpo(folder: Path, model: Path) -> None:
    """0.55: Präferenztraining auf dem Ergebnis eines Trainings – Selbstprüfung, Referenz, Paare richtig vorziehen."""
    data = folder / "data-dpo"
    data.mkdir(exist_ok=True)
    rows = _varied(12, 5)
    (data / "train.jsonl").write_text("\n".join(json.dumps(r) for r in rows), encoding="utf-8")
    pairs = [{"messages": r["messages"][:-1], "chosen": r["messages"][-1]["content"],
              "rejected": "Dazu kann ich leider nichts Genaues sagen .", "kind": "ausweichend"} for r in rows]
    (data / "pairs_train.jsonl").write_text("\n".join(json.dumps(p) for p in pairs[:9]), encoding="utf-8")
    (data / "pairs_valid.jsonl").write_text("\n".join(json.dumps(p) for p in pairs[9:]), encoding="utf-8")
    done = worker(folder, "train", {
        "args": {"model": str(model), "data": str(data), "iters": 30, "fine_tune_type": "lora", "batch_size": 2,
                 "num_layers": -1, "learning_rate": 5e-3, "steps_per_report": 5, "steps_per_eval": 10, "save_every": 10,
                 "max_seq_length": 128, "adapter_path": str(folder / "adapter-dpo"),
                 "resume_adapter": str(folder / "adapter-lora"), "lora_parameters": {"rank": 4, "scale": 2.0}},
        "extra": {"objective": "dpo", "beta": 0.5, "self_play": True, "self_play_max": 6, "loss_chunk": 7,
                  "targets": "standard", "keep_best": True}})
    events = done["events"]
    val = [e for e in events if e["event"] == "val"]
    sp = [e for e in events if e["event"] == "selbstpruefung"]
    assert sp and sp[-1]["asked"] == 6, sp
    tech = done["technik"]
    assert tech["objective"] == "dpo" and tech["pairs"] >= 9 and tech["chunked_loss"], tech
    assert val[0]["accuracy"] is not None and val[-1]["accuracy"] >= val[0]["accuracy"], val
    assert min(v["loss"] for v in val[1:]) < val[0]["loss"], val
    assert (folder / "adapter-dpo" / "adapter_model.safetensors").exists()
    print(f"DPO: Prüfverlust {val[0]['loss']:.3f} → {min(v['loss'] for v in val[1:]):.3f}, richtig vorgezogen "
          f"{val[0]['accuracy']:.0%} → {val[-1]['accuracy']:.0%}, {tech['self_play_wrong']} eigene Fehler gefunden")


def more_preferences(folder: Path, model: Path) -> None:
    """Roadmap T8: ORPO (from the base model), SimPO and KTO (single answers) – each has to learn the preference.
    The mini model knows nothing at first, so the preference only turns after about 100 steps (ORPO: up to 200)."""
    data = folder / "data-dpo"
    for objective, beta in (("orpo", 0.5), ("simpo", 2.0), ("kto", 1.0)):
        if objective == "kto":
            for name in ("train", "valid"):
                pairs = [json.loads(line) for line in (data / f"pairs_{name}.jsonl").read_text(encoding="utf-8").splitlines()]
                other = [p["chosen"] for p in pairs[1:] + pairs[:1]]
                thumbs = [{"messages": p["messages"], "chosen": p[side], "rejected": o, "up": side == "chosen", "kind": "gut"}
                          for p, o in zip(pairs, other) for side in ("chosen", "rejected")]
                (data / f"pairs_{name}.jsonl").write_text("\n".join(json.dumps(t) for t in thumbs), encoding="utf-8")
        parent = {} if objective == "orpo" else {"resume_adapter": str(folder / "adapter-lora")}
        done = worker(folder, "train", {
            "args": {"model": str(model), "data": str(data), "iters": 260 if objective == "orpo" else 160, "fine_tune_type": "lora", "batch_size": 2,
                     "num_layers": -1, "learning_rate": 5e-3, "steps_per_report": 5, "steps_per_eval": 40, "save_every": 80,
                     "max_seq_length": 128, "adapter_path": str(folder / f"adapter-{objective}"), **parent,
                     "lora_parameters": {"rank": 4, "scale": 2.0}},
            "extra": {"objective": objective, "beta": beta, "self_play": True, "self_play_max": 4, "loss_chunk": 7,
                      "targets": "standard", "keep_best": True}})
        val = [e for e in done["events"] if e["event"] == "val"]
        phases = [e["phase"] for e in done["events"] if e["event"] == "phase"]
        assert ("referenz" in phases) == (objective == "kto"), phases
        assert done["technik"]["objective"] == objective, done["technik"]
        assert min(v["loss"] for v in val[1:]) < val[0]["loss"], (objective, val)
        assert val[-1]["accuracy"] >= 0.8, (objective, val)
        print(f"{objective}: check loss {val[0]['loss']:.3f} → {min(v['loss'] for v in val[1:]):.3f}, right "
              f"{val[0]['accuracy']:.0%} → {val[-1]['accuracy']:.0%}")


if __name__ == "__main__":
    main(Path(sys.argv[1]))
