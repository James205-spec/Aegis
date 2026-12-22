"""Feintuning 0.45: Werkzeug-Bewertung vorher/nachher, Trainingsberatung mit Ein-Klick-Tipps, Probelauf nach dem
Bereitstellen, Chat-Vorlage des Basismodells und Rückfall auf „verschmolzen“, wenn Ollama den Adapter ablehnt."""
from __future__ import annotations

import asyncio
import json
from pathlib import Path

from aegis.agent.tools import TOOLS_BY_NAME
from aegis.db import now
from aegis.finetune import advice, probe, toolcalls
from aegis.rechner import training as rtraining

from .test_finetune import MAC_36, FakeOllama, _ctx, _say, run

ROOT = Path(__file__).resolve().parents[1]
FAKE_MLX = str(ROOT / "e2e" / "fake_mlx.py")


# --- Werkzeugaufrufe lesen und bewerten --------------------------------------------------------------
def test_parse_tool_calls_of_every_model_family():
    qwen = '<tool_call>\n{"name": "calculate", "arguments": {"expression": "19 * 0.19"}}\n</tool_call>'
    llama = '<|python_tag|>{"name": "date_calculate", "parameters": {"start": "2026-11-18", "days": 14}}'
    mistral = '[TOOL_CALLS] [{"name": "create_todo", "arguments": "{\\"title\\": \\"Angebot\\"}"}]'
    assert toolcalls.parse(qwen) == [{"name": "calculate", "arguments": {"expression": "19 * 0.19"}}]
    assert toolcalls.parse(llama)[0] == {"name": "date_calculate", "arguments": {"start": "2026-11-18", "days": 14}}
    assert toolcalls.parse(mistral) == [{"name": "create_todo", "arguments": {"title": "Angebot"}}]
    # kein Werkzeugaufruf: Text, ein Kontakt-JSON, ein Name, der nicht angeboten wurde
    assert toolcalls.parse("Das sind 3,61 €.") == []
    assert toolcalls.parse('{"name": "Alex Berger", "email": "alex@example.org"}') == []
    assert toolcalls.parse(qwen, known={"web_search"}) == []
    two = qwen + ' und dann <tool_call>{"name": "remember", "arguments": {}}</tool_call>'
    assert [c["name"] for c in toolcalls.parse(two)] == ["calculate", "remember"]


def test_score_right_partly_and_wrong():
    want = [{"name": "create_todo", "arguments": {"title": "Angebot Hansa überarbeiten", "due": "2026-11-20"}}]
    right = [{"name": "create_todo", "arguments": {"title": "Angebot für Hansa überarbeiten", "due": "2026-11-20",
                                                   "assignee": "Alex"}}]
    assert toolcalls.score(want, right)["verdict"] == "richtig"  # Titel ähnlich genügt, zusätzliche Angaben stören nicht
    partly = toolcalls.score(want, [{"name": "create_todo", "arguments": {"title": "Angebot", "due": "2026-11-21"}}])
    assert partly["verdict"] == "teilweise" and partly["points"] == 0.5 and "due" in partly["note"]
    assert toolcalls.score(want, [{"name": "save_note", "arguments": {}}])["note"] == "save_note statt create_todo"
    assert toolcalls.score(want, [])["verdict"] == "falsch"
    assert toolcalls.score([], [])["verdict"] == "richtig"  # Rückfrage oder direkte Antwort erwartet
    assert toolcalls.score([], right)["note"] == "unnötig create_todo aufgerufen"
    # Zahlen als Text zählen wie Zahlen
    assert toolcalls.score([{"name": "calculate", "arguments": {"x": 14}}],
                           [{"name": "calculate", "arguments": {"x": "14"}}])["verdict"] == "richtig"


def test_evaluate_summary():
    cases = [{"prompt": f"F{i}", "expected": [{"name": "calculate", "arguments": {"expression": "1+1"}}],
              "tools": [{"type": "function", "function": {"name": "calculate"}}]} for i in range(4)]
    good = '<tool_call>{"name": "calculate", "arguments": {"expression": "1+1"}}</tool_call>'
    out = toolcalls.evaluate(cases, ["weiß ich nicht"] * 3 + [good], [good] * 4)
    assert out["before"] == 25 and out["after"] == 100 and out["delta"] == 75
    assert out["right_after"] == 4 and out["verdict"].startswith("Ruft die Werkzeuge zuverlässig")
    assert out["rows"][0]["before"] == "kein Werkzeug" and out["rows"][0]["after"].startswith("calculate(")


# --- Trainingsberatung --------------------------------------------------------------------------------
def _job(train, val, iters=400, ev=None, **extra):
    result = {"eval": ev or {}, "train": 120, "deployed": True, **extra.pop("result", {})}
    return {"id": "j1", "status": "fertig", "name": "Sicherheit", "model_name": "aegis-sicherheit:v1",
            "dataset_id": "d1", "base_label": extra.pop("base_label", "Llama 3.2 3B"),
            "params": {"iters": iters, "learning_rate": 1e-5, "dropout": 0.05, "preset": "ausgewogen",
                       **extra.pop("params", {})},
            "progress": {"train": train, "val": val, **extra.pop("progress", {})}, "result": result}


def _curve(fn, iters=400, n=20):
    return [[round(iters * i / n), round(fn(i / n), 4)] for i in range(n + 1)]


def test_advice_overfitting_suggests_fewer_steps():
    train = _curve(lambda x: 2.5 - 2.3 * x)
    val = _curve(lambda x: 2.4 - 3 * x if x < 0.4 else 1.2 + 1.2 * (x - 0.4))
    out = advice.analyze(_job(train, val, ev={"count": 6, "before": 30, "after": 62, "delta": 32}))
    tip = next(t for t in out["tips"] if t["key"] == "auswendig")
    assert "Schritt 160" in tip["title"] and tip["action"]["kind"] == "neu"
    assert tip["action"]["overrides"]["iters"] == 200 and tip["action"]["overrides"]["dropout"] == 0.1
    assert out["level"] in ("gut", "mittel")


def test_advice_still_learning_continues_training():
    train = _curve(lambda x: 2.5 - 1.5 * x)
    val = _curve(lambda x: 2.6 - 1.6 * x)
    out = advice.analyze(_job(train, val, ev={"count": 6, "before": 30, "after": 55, "delta": 25}))
    tip = next(t for t in out["tips"] if t["key"] == "lernt_noch")
    assert tip["action"] == {"kind": "weiter", "overrides": {"iters": 200}} and "200" in tip["button"]


def test_advice_flat_curve_raises_learning_rate_or_explains():
    flat = _curve(lambda x: 1.80 - 0.05 * x)
    out = advice.analyze(_job(flat, flat, ev={"count": 6, "before": 35, "after": 37, "delta": 2}))
    tip = next(t for t in out["tips"] if t["key"] == "lernt_kaum")
    assert abs(tip["action"]["overrides"]["learning_rate"] - 3e-5) < 1e-12 and out["level"] == "mittel"
    knew = advice.analyze(_job(flat, flat, ev={"count": 6, "before": 82, "after": 83, "delta": 1}))
    assert [t["key"] for t in knew["tips"]][0] == "kaum_neues"
    assert knew["tips"][0]["action"] == {"kind": "link", "href": "#/feintuning/daten/d1"}


def test_advice_unstable_curve_and_nan_lower_learning_rate():
    spiky = _curve(lambda x: 2.0 - x if x < 0.5 else 4.5)
    out = advice.analyze(_job(spiky, spiky))
    assert out["tips"][0]["key"] == "instabil" and out["level"] == "schlecht"
    assert out["tips"][0]["action"]["overrides"]["schedule"] == "cosinus"
    bad = advice.analyze(_job(_curve(lambda x: 2 - x), [], progress={"bad_loss": 5}))
    assert any(t["key"] == "instabil" for t in bad["tips"])


def test_advice_good_run_and_tool_hints():
    train = _curve(lambda x: 2.5 - 1.8 * x ** 0.3)
    val = _curve(lambda x: 2.4 - 1.6 * min(x, 0.9) ** 0.3)
    good = advice.analyze(_job(train, val, ev={"count": 6, "before": 30, "after": 78, "delta": 48}))
    assert good["level"] == "gut" and good["headline"].startswith("Das Training hat gut funktioniert")
    assert good["tips"][0]["key"] == "ausprobieren"
    assert good["tips"][0]["action"]["href"] == "#/chat?modell=ollama:aegis-sicherheit:v1"
    # Gemma hat die Werkzeug-Abläufe übersprungen → Qwen vorschlagen
    gemma = advice.analyze(_job(train, val, base_label="Gemma 2 2B", ev={"count": 6, "before": 30, "after": 78, "delta": 48}),
                           {"flows": 60, "supports_tools": False, "tool_model": {"key": "qwen3-8b", "label": "Qwen3 8B"}})
    tip = next(t for t in gemma["tips"] if t["key"] == "werkzeuge_modell")
    assert tip["action"] == {"kind": "neu", "base_key": "qwen3-8b"} and "60 Werkzeug-Abläufe" in tip["text"]
    # Werkzeuge sitzen noch nicht, kleines Modell → größeres Modell vorschlagen
    small = advice.analyze(_job(train, val, result={"tool_eval": {"count": 6, "before": 20, "after": 40, "right_after": 2,
                                                                    "delta": 20}}),
                           {"flows": 60, "supports_tools": True, "params_b": 1.2,
                            "tool_model": {"key": "qwen3-8b", "label": "Qwen3 8B"}})
    tip = next(t for t in small["tips"] if t["key"] == "werkzeuge")
    assert tip["action"]["base_key"] == "qwen3-8b" and "2 von 6" in tip["text"]
    # Probelauf fehlgeschlagen → Problem zuerst, wiederholbar
    broken = advice.analyze(_job(train, val, result={"probe": {"status": "leer", "note": "leere Antwort"}}))
    assert broken["tips"][0]["key"] == "probe" and broken["tips"][0]["action"] == {"kind": "probe"}
    assert advice.analyze({"status": "laeuft"})["tips"] == []


# --- Probelauf ---------------------------------------------------------------------------------------
class ProbeClient:
    def __init__(self, answer="Passwörter brauchen mindestens zwölf Zeichen.", tool_error="", calls=None):
        self.answer, self.tool_error, self.calls = answer, tool_error, calls
        self.seen: list[dict] = []

    async def chat_once(self, name, messages, tools=None, max_tokens=200, timeout=300.0):
        self.seen.append({"name": name, "tools": tools, "messages": messages})
        if tools:
            if self.tool_error:
                raise RuntimeError(self.tool_error)
            return {"content": "", "tool_calls": self.calls or [], "seconds": 1.0}
        return {"content": self.answer, "tool_calls": [], "seconds": 2.5}

    async def show(self, name):
        return {"template": "{{ .Prompt }}", "parameters": 'stop "<|im_start|>"\nstop "<|im_end|>"\ntemperature 0.7'}


CASE = {"messages": [{"role": "user", "content": "Rechne 19 % von 240 aus."}],
        "tools": [{"type": "function", "function": {"name": "calculate"}}],
        "expected": [{"name": "calculate", "arguments": {"expression": "240 * 0.19"}}], "question": "Rechne …"}


def test_probe_detects_broken_answers_and_tool_support():
    assert probe.degenerate("") == "leere Antwort"
    assert probe.degenerate("aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa") == "dasselbe Zeichen in Endlosschleife"
    assert probe.degenerate("und und und und und und und und und und und und und und und und und") == \
        "wiederholt sich immer wieder"
    assert probe.degenerate("Passwörter brauchen zwölf Zeichen.") == ""
    msgs = [{"role": "user", "content": "Wie lang muss ein Passwort sein?"}]
    good = run(probe.run(ProbeClient(calls=[{"function": {"name": "calculate",
                                                          "arguments": {"expression": "240*0.19"}}}]), "m", msgs, CASE))
    assert good["status"] == "ok" and good["tools"]["status"] == "ok" and good["question"].startswith("Wie lang")
    nosupport = run(probe.run(ProbeClient(tool_error="Ollama: registry.ollama.ai/m does not support tools"), "m", msgs,
                              CASE))
    assert nosupport["tools"]["status"] == "nicht_unterstuetzt"
    missing = run(probe.run(ProbeClient(calls=[]), "m", msgs, CASE))
    assert missing["tools"]["status"] == "kein_aufruf"
    empty = run(probe.run(ProbeClient(answer="   "), "m", msgs))
    assert empty["status"] == "leer" and "tools" not in empty
    assert run(probe.run(object(), "m", msgs))["status"] == "nicht_geprueft"
    template, stops = run(probe.base_template(ProbeClient(), "qwen3:8b"))
    assert template == "{{ .Prompt }}" and stops == ["<|im_start|>", "<|im_end|>"]


# --- Im Dienst: echter Ablauf mit nachgestellten Werkzeugen -------------------------------------------
class ProbeOllama(FakeOllama):
    """Nachgestelltes Ollama mit Probelauf, Vorlage des Basismodells und wahlweise abgelehntem Adapter."""

    def __init__(self, reject_adapter=False, broken_adapter=False):
        super().__init__()
        self.models += ["llama3.2:3b", "qwen3:4b"]
        self.reject_adapter, self.broken_adapter = reject_adapter, broken_adapter
        self.templates: dict[str, str] = {}
        self.parameters: dict[str, dict] = {}
        self.chats: list[dict] = []

    async def show(self, name):
        if name not in self.models:
            raise RuntimeError("not found")
        return {"template": f"VORLAGE {name}", "parameters": 'stop "<|eot_id|>"'}

    async def create_model(self, name, base=None, adapter_path=None, system="", parameters=None, *, model_dir=None,
                           quantize=None, template=""):
        if adapter_path and self.reject_adapter:
            raise RuntimeError("unsupported architecture")
        await super().create_model(name, base, adapter_path, system, parameters, model_dir=model_dir, quantize=quantize)
        self.templates[name], self.parameters[name] = template, dict(parameters or {})

    async def chat_once(self, name, messages, tools=None, max_tokens=200, timeout=300.0):
        self.chats.append({"name": name, "tools": bool(tools)})
        mode = next(c["mode"] for c in reversed(self.created) if c["name"] == name)
        if mode == "adapter" and self.broken_adapter:
            return {"content": "!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!", "tool_calls": [], "seconds": 1.0}
        if tools:  # das feingetunte Modell „kann“ die Abläufe der Vorlage
            from aegis.finetune.preset_deutsch import flows  # noqa: PLC0415
            question = messages[-1]["content"]
            flow = next(f for f in flows() if f["prompt"] == question)
            step = next((st for st in flow["extra"]["steps"] if st.get("role") == "assistant"), {})
            calls = [{"function": {"name": c["name"], "arguments": c.get("arguments") or {}}}
                     for c in step.get("calls") or []]
            return {"content": "" if calls else flow["response"], "tool_calls": calls, "seconds": 1.0}
        return {"content": "Im Nebensatz steht das Verb am Ende.", "tool_calls": [], "seconds": 1.8}

    async def delete(self, name):
        await super().delete(name)


def _train(admin, core, monkeypatch, base="llama3.2-3b", fake=None, curve=""):
    ft = core.finetune
    base_env = ft._env
    monkeypatch.setattr(ft, "_env", lambda: {**base_env(), "AEGIS_FAKE_MLX_DELAY": "0", "AEGIS_FAKE_MLX_CURVE": curve,
                                             "AEGIS_FAKE_ADAPTER_BYTES": "2048"})
    ft.hardware_override = MAC_36
    ft.python_override = FAKE_MLX
    ft.ollama_override = fake or ProbeOllama()
    created = admin.post("/api/finetune/presets/deutsch-werkzeuge", json={}).json()
    job = admin.post("/api/finetune/jobs", json={"dataset_id": created["id"], "base_model": base,
                                                 "overrides": {"iters": 120}}).json()
    core.db.x("UPDATE ft_jobs SET status = 'laeuft', device = ?, started_at = ? WHERE id = ?",
              (ft.node(), now(), job["id"]))
    run(ft._run(job["id"]))
    return admin.get(f"/api/finetune/jobs/{job['id']}").json(), created


def test_training_measures_tools_probes_and_advises(admin, core, monkeypatch):
    job, dataset = _train(admin, core, monkeypatch, curve="lernt_noch")
    assert job["status"] == "fertig", job["error"]
    r = job["result"]
    # Werkzeug-Bewertung an den 6 beiseitegelegten Abläufen: vorher daneben, nachher fast alles richtig
    te = r["tool_eval"]
    assert te["count"] == 6 and te["after"] > te["before"] and te["right_after"] >= 5
    assert {row["verdict_before"] for row in te["rows"]} >= {"falsch"}
    # Bereitgestellt als Adapter, Probelauf mit Frage und Werkzeug-Frage
    assert r["deployed"] and r["deploy_mode"] == "adapter" and not r["deploy_fallback"]
    assert r["probe"]["status"] == "ok" and r["probe"]["tools"]["status"] == "ok"
    assert r["probe"]["question"]  # eine Testfrage des Datensatzes
    # Beratung: Prüfkurve fiel bis zum Schluss → weitertrainieren
    tips = {t["key"]: t for t in job["advice"]["tips"]}
    assert "lernt_noch" in tips and tips["lernt_noch"]["action"]["kind"] == "weiter"
    follow = admin.post(f"/api/finetune/jobs/{job['id']}/advice", json={"key": "lernt_noch"}).json()
    new = follow["job"]
    assert follow["done"] == "weitertrainieren" and new["params"]["parent_id"] == job["id"]
    assert new["params"]["iters"] == tips["lernt_noch"]["action"]["overrides"]["iters"]
    assert new["model_name"].endswith(":v2") and new["status"] == "wartet"
    assert admin.post(f"/api/finetune/jobs/{job['id']}/advice", json={"key": "gibt-es-nicht"}).status_code in (400, 404, 422)
    # Probelauf wiederholen
    again = admin.post(f"/api/finetune/jobs/{job['id']}/probe").json()
    assert again["result"]["probe"]["at"] >= r["probe"]["at"] and again["phase"] == ""


def test_overfitting_tip_trains_again_with_fewer_steps(admin, core, monkeypatch):
    job, _ = _train(admin, core, monkeypatch, curve="auswendig")
    assert any(t["key"] == "auswendig" for t in job["advice"]["tips"]), (job["advice"], job["progress"]["val"])
    tip = next(t for t in job["advice"]["tips"] if t["key"] == "auswendig")
    new = admin.post(f"/api/finetune/jobs/{job['id']}/advice", json={"key": "auswendig"}).json()["job"]
    assert new["params"]["iters"] == tip["action"]["overrides"]["iters"] < 120 and not new["params"]["parent_id"]


def test_rejected_adapter_falls_back_to_fused_with_base_template(admin, core, monkeypatch):
    fake = ProbeOllama(reject_adapter=True)
    job, _ = _train(admin, core, monkeypatch, fake=fake)
    r = job["result"]
    assert r["deployed"] and r["deploy_mode"] == "fused"
    assert "nicht angenommen" in r["deploy_fallback"] and "verschmolzen" in r["deploy_fallback"]
    created = fake.created[-1]
    assert created["mode"] == "fused" and created["files"] == ["model.gguf"] and not created["quantize"]
    assert fake.templates[job["model_name"]] == "VORLAGE llama3.2:3b"  # Vorlage des Basismodells übernommen
    assert fake.parameters[job["model_name"]]["stop"] == ["<|eot_id|>"]
    assert r["probe"]["status"] == "ok"


def test_garbled_adapter_answers_fall_back_to_fused(admin, core, monkeypatch):
    fake = ProbeOllama(broken_adapter=True)
    job, _ = _train(admin, core, monkeypatch, fake=fake)
    r = job["result"]
    assert r["deploy_mode"] == "fused" and "nicht brauchbar" in r["deploy_fallback"]
    assert job["model_name"] in fake.deleted  # erst den Adapter-Versuch entfernt
    assert r["probe"]["status"] == "ok" and [c["mode"] for c in fake.created][-2:] == ["adapter", "fused"]


def test_fused_models_get_the_base_template(admin, core, monkeypatch):
    fake = ProbeOllama()
    job, _ = _train(admin, core, monkeypatch, base="qwen3-4b", fake=fake)
    assert job["result"]["deploy_mode"] == "fused" and not job["result"]["deploy_fallback"]
    assert fake.templates[job["model_name"]] == "VORLAGE qwen3:4b"


def test_chat_shows_advice_and_applies_tip_after_confirmation(admin, core, monkeypatch):
    job, _ = _train(admin, core, monkeypatch, curve="lernt_noch")
    ctx = _ctx(core)
    handler = TOOLS_BY_NAME["finetune_train"].handler
    status = run(handler(ctx, action="status", training=job["id"]))
    assert status["werkzeuge"]["richtig"].endswith("von 6") and status["probelauf"]["stand"] == "ok"
    assert any(t["tipp"] == "lernt_noch" and t.get("umsetzen") for t in status["beratung"]["tipps"])
    _say(ctx, "Setz den Tipp um")
    asked = run(handler(ctx, action="tipp", training=job["id"]))
    assert asked["ausgefuehrt"] is False and "weitertrainieren" in asked["rueckfrage"]
    _say(ctx, "Ja, mach das")
    done = run(handler(ctx, action="tipp", training=job["id"], bestaetigung=True))
    assert done["umgesetzt"].endswith("weitertrainieren") and done["status"] == "Wartet auf einen Rechner"
    again = run(handler(ctx, action="probelauf", training=job["id"]))
    assert again["probelauf"]["stand"] == "ok"
    # Demo-Anbieter fasst den Status zusammen
    from aegis.llm.local import _control_answer  # noqa: PLC0415
    text = _control_answer("finetune_train", status)
    assert "Meine Einschätzung" in text and "Werkzeuge" in text


# --- KI-Rechner: Vorlage und Rückfall auch auf dem PC --------------------------------------------------
def test_rechner_deploy_falls_back_to_fused(tmp_path, monkeypatch):
    calls: list[dict] = []

    def fake_create(base, name, **kw):
        calls.append(kw)
        if kw.get("adapter_dir"):
            raise rtraining.TrainingError("Ollama: unsupported adapter", 502)

    monkeypatch.setattr(rtraining, "ollama_create", fake_create)
    monkeypatch.setattr(rtraining, "_http", lambda *a, **k: (200, json.dumps(
        {"version": "0.33.0", "models": [{"name": "llama3.2:3b"}], "template": "PC-VORLAGE", "parameters": 'stop "<|eot_id|>"'}).encode()))
    manager = rtraining.Training(tmp_path, "http://127.0.0.1:11434", lambda: {})
    fused: list[str] = []

    def fake_worker(job, command, payload, timeout=0):
        fused.append(command)
        Path(payload["out_path"]).mkdir(parents=True, exist_ok=True)
        return {}
    monkeypatch.setattr(manager, "_worker", fake_worker)
    job = {"id": "abc123abc123", "model_name": "aegis-test:v1", "result": {}, "phase": "",
           "spec": {"args": {"fine_tune_type": "lora", "model": "unsloth/Llama-3.2-3B-Instruct"},
                    "deploy": {"mode": "adapter", "base": "llama3.2:3b", "system": "S", "parameters": {"temperature": 0.3}}}}
    (manager.job_dir("abc123abc123") / "adapter").mkdir(parents=True, exist_ok=True)
    manager._deploy(job)
    assert fused == ["fuse"] and job["result"]["deploy_mode"] == "fused"
    assert "nicht angenommen" in job["result"]["deploy_fallback"]
    assert calls[-1]["setup"]["template"] == "PC-VORLAGE" and calls[-1]["parameters"]["stop"] == ["<|eot_id|>"]
    assert rtraining.base_template("http://x", "") == ("", [])
