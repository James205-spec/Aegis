"""Feintuning: Vorlage „Deutsch und Werkzeuge“ und Werkzeug-Abläufe (Tool Calling) im Training."""
from __future__ import annotations

import json
import re

from aegis.agent.tools import TOOLS_BY_NAME
from aegis.finetune import catalog, cuda_worker, preset_deutsch, presets
from aegis.finetune import dataset as ds

from .test_finetune import MAC_36, _ctx, run

KEY = "deutsch-werkzeuge"
DATE_RE = re.compile(r"\b(Montag|Dienstag|Mittwoch|Donnerstag|Freitag|Samstag|Sonntag), (?:dem |der )?"
                     r"(\d{2})\.(\d{2})\.(\d{4})")


def _material() -> dict:
    return presets.materialize(KEY, "Nordlicht GmbH", "Ægis")


def _flows() -> list[dict]:
    return [e for e in _material()["examples"] if e.get("extra")]


def _check_value(value, schema: dict, where: str) -> None:
    kind = schema.get("type")
    if kind == "string":
        assert isinstance(value, str) and value.strip(), where
        if "enum" in schema:
            assert value in schema["enum"], f"{where}: {value!r} nicht in {schema['enum']}"
    elif kind == "integer":
        assert isinstance(value, int) and not isinstance(value, bool), where
    elif kind == "number":
        assert isinstance(value, (int, float)) and not isinstance(value, bool), where
    elif kind == "boolean":
        assert isinstance(value, bool), where
    elif kind == "array":
        assert isinstance(value, list) and value, where
        for item in value:
            _check_value(item, schema.get("items") or {}, where + "[]")
    elif kind == "object":
        assert isinstance(value, dict), where
        for key in schema.get("required") or []:
            assert key in value, f"{where}: Pflichtangabe {key} fehlt"
        for key, item in value.items():
            assert key in (schema.get("properties") or {}), f"{where}: unbekannte Angabe {key}"
            _check_value(item, schema["properties"][key], f"{where}.{key}")


# --- Inhalt der Vorlage ---------------------------------------------------------------------------------------------
def test_preset_is_listed_and_large_enough():
    listed = {p["key"]: p for p in presets.overview("Nordlicht GmbH", "Ægis")}
    item = listed[KEY]
    assert item["flows"] >= 55 and item["examples"] >= 180 and item["tests"] >= 5
    data = _material()
    german = [e for e in data["examples"] if not e.get("extra")]
    assert len(german) >= 120
    assert "Ægis" in data["system"] and "Nordlicht GmbH" in data["system"]
    prompts = [e["prompt"] for e in data["examples"]] + [t["prompt"] for t in data["tests"]]
    assert len(prompts) == len(set(prompts)), "doppelte Fragen"
    assert not any("{name}" in json.dumps(e, ensure_ascii=False) or "{firma}" in json.dumps(e, ensure_ascii=False)
                   for e in data["examples"])


def test_every_tool_call_is_valid_for_the_real_tool():
    for example in _flows():
        extra = example["extra"]
        offered = {t["name"]: t for t in extra["tools"]}
        assert offered and len(offered) == len(extra["tools"]), example["prompt"]
        assert extra["system"].startswith("Heute ist ")
        pending: list[str] = []
        for step in extra["steps"]:
            if step["role"] == "assistant" and step.get("calls"):
                assert len(step["calls"]) == 1, "Llama kann nur einen Aufruf je Nachricht"
                for c in step["calls"]:
                    assert c["name"] in TOOLS_BY_NAME, c["name"]
                    assert c["name"] in offered, f"{example['prompt']}: {c['name']} nicht angeboten"
                    assert offered[c["name"]] == TOOLS_BY_NAME[c["name"]].schema()
                    _check_value(c["arguments"], TOOLS_BY_NAME[c["name"]].parameters, f"{example['prompt']} → {c['name']}")
                    pending.append(c["name"])
            elif step["role"] == "tool":
                assert pending and pending.pop(0) == step["name"], f"{example['prompt']}: Ergebnis ohne Aufruf"
        assert not pending, f"{example['prompt']}: Aufruf ohne Ergebnis"
        assert example["response"].strip()
        # Unbeteiligte Werkzeuge zur Auswahl: das Modell soll wählen, nicht nur nehmen, was da ist
        assert len(offered) >= 3, example["prompt"]


def test_some_flows_need_no_tool_ask_back_or_handle_errors():
    flows = _flows()
    none = [f for f in flows if not f["extra"]["steps"]]
    asks = [f for f in flows if any(s["role"] == "user" for s in f["extra"]["steps"])]
    errors = [f for f in flows if any(s["role"] == "tool" and "fehler" in s["content"] for s in f["extra"]["steps"])]
    multi = [f for f in flows if sum(1 for s in f["extra"]["steps"] if s.get("calls")) >= 2]
    assert len(none) >= 6 and len(asks) >= 3 and len(errors) >= 4 and len(multi) >= 5


def test_weekdays_and_dates_are_right():
    import datetime as dt

    texts = [e["response"] for e in _material()["examples"]] + [f["extra"]["system"] for f in _flows()]
    checked = 0
    for text in texts:
        for weekday, d, m, y in DATE_RE.findall(text):
            day = dt.date(int(y), int(m), int(d))
            assert preset_deutsch.WEEKDAYS[day.weekday()] == weekday, f"{weekday}, {d}.{m}.{y} in: {text[:80]}"
            checked += 1
    assert checked >= 25


def test_tool_results_match_what_the_real_tools_return(admin, core):
    ctx = _ctx(core)
    seen = set()
    for example in _flows():
        steps = example["extra"]["steps"]
        for call_step, result_step in zip(steps, steps[1:]):
            if not call_step.get("calls") or result_step["role"] != "tool":
                continue
            c = call_step["calls"][0]
            if c["name"] == "calculate":
                real = run(TOOLS_BY_NAME["calculate"].handler(ctx, **c["arguments"]))
                assert real == result_step["content"], example["prompt"]
                seen.add("calculate")
            elif c["name"] == "date_calculate":
                args = dict(c["arguments"])
                args.setdefault("start", result_step["content"]["start"])  # „heute“ des Beispiels
                real = run(TOOLS_BY_NAME["date_calculate"].handler(ctx, **args))
                for key, value in result_step["content"].items():
                    assert real[key] == value, f"{example['prompt']}: {key}"
                seen.add("date_calculate")
    assert seen == {"calculate", "date_calculate"}


def test_no_real_personal_data_in_the_preset():
    text = json.dumps(_material(), ensure_ascii=False)
    assert "Jamie" not in text
    for address in re.findall(r"[\w.+-]+@[\w-]+\.[\w.]+", text):
        assert address.endswith("@example.org"), address


# --- Chat-Format und Training ---------------------------------------------------------------------------------------
def test_flow_becomes_openai_style_chat_with_tools():
    example = next(f for f in _flows() if f["prompt"].startswith("Gib Anna"))
    chat = ds.to_chat(example, "System")
    roles = [m["role"] for m in chat["messages"]]
    assert roles == ["system", "user", "assistant", "tool", "assistant", "tool", "assistant"]
    assert chat["messages"][0]["content"].startswith("System\n\nHeute ist Mittwoch, der 18.11.2026")
    calls = [m for m in chat["messages"] if m.get("tool_calls")]
    for m in calls:
        ident = m["tool_calls"][0]["id"]
        assert re.fullmatch(r"[A-Za-z0-9]{9}", ident), "Mistral verlangt 9 Zeichen"
        assert m["tool_calls"][0]["type"] == "function" and isinstance(m["tool_calls"][0]["function"]["arguments"], dict)
    tool_ids = [m["tool_call_id"] for m in chat["messages"] if m["role"] == "tool"]
    assert tool_ids == [m["tool_calls"][0]["id"] for m in calls]
    assert json.loads(chat["messages"][3]["content"])["fehler"].startswith("„Anna“")  # wie der Runner: JSON, Umlaute
    assert "\\u" not in chat["messages"][3]["content"]
    assert all(t["type"] == "function" and t["function"]["name"] for t in chat["tools"])
    assert "final" not in chat and chat["messages"][-1]["content"] == example["response"]
    # Gemma: Systemanweisung vor die Frage
    merged = ds.to_chat(example, "System", merge_system=True)
    assert merged["messages"][0]["role"] == "user" and merged["messages"][0]["content"].startswith("System")


def test_flow_is_split_so_each_tool_call_is_learned():
    example = next(f for f in _flows() if f["prompt"].startswith("Schreib Frau Weber"))
    rows = ds.to_chats(example, "S", expand=True)
    # Rückfrage, Entwurf, Aufruf, Schlussantwort → je eine Zeile, jede endet mit einer Nachricht des Modells
    assert len(rows) == 4 and all(r["messages"][-1]["role"] == "assistant" for r in rows)
    assert rows[2]["messages"][-1]["tool_calls"][0]["function"]["name"] == "send_email"
    assert all(r["tools"] == rows[0]["tools"] for r in rows)
    assert len(ds.to_chats(example, "S", expand=False)) == 1
    plain = {"prompt": "Frage?", "response": "Antwort."}
    assert ds.to_chats(plain, "S", expand=True) == [ds.to_chat(plain, "S")]


def test_prepare_never_cuts_flows():
    flows = _flows()
    short = next(f for f in flows if f["prompt"].startswith("Wie viel ist 7"))  # „7 mal 8 ist 56.“ – kurz, aber richtig
    kept, report = ds.prepare(flows, "System", 2048)
    assert len(kept) == len(flows) and report["shortened"] == 0
    assert short["prompt"] in {k["prompt"] for k in kept}
    kept, report = ds.prepare(flows, "System", 600)  # passt ein Ablauf nicht, fliegt er raus – gekürzt wird nie
    assert report["too_long"] > 0 and report["shortened"] == 0
    assert all(k["extra"] == next(f for f in flows if f["prompt"] == k["prompt"])["extra"] for k in kept)
    issues = {i["kind"] for i in ds.quality([{**f, "id": i} for i, f in enumerate(flows)], system="System")["issues"]}
    assert not issues & {"kurz", "lang", "doppelt", "widerspruch"}


def test_tool_support_by_model_family():
    assert catalog.supports_tools(catalog.BY_KEY["qwen3-8b"])
    assert catalog.supports_tools(catalog.BY_KEY["llama3.2-3b"])
    assert catalog.supports_tools(catalog.BY_KEY["mistral-7b"])
    assert not catalog.supports_tools(catalog.BY_KEY["gemma2-2b"])
    assert not catalog.supports_tools(catalog.BY_KEY["gemma3-4b"])


def test_preset_end_to_end_in_aegis(admin, core):
    core.finetune.hardware_override = MAC_36
    created = admin.post(f"/api/finetune/presets/{KEY}", json={}).json()
    data = _material()
    assert created["examples"] == len(data["examples"]) + len(data["tests"])
    # Testfragen: die der Vorlage plus jeder zehnte Werkzeug-Ablauf (für die Werkzeug-Bewertung, seit 0.45)
    test_flows = len(_flows()[4::10])
    assert created["flows"] == len(_flows()) and created["tests"] == len(data["tests"]) + test_flows == 12
    items = admin.get(f"/api/finetune/datasets/{created['id']}/examples?limit=500").json()["items"]
    flow = next(i for i in items if i["prompt"].startswith("Gib Anna"))
    assert [s["kind"] for s in flow["flow"]] == ["call", "result", "call", "result"]
    assert flow["flow"][0]["name"] == "create_todo" and "Messeunterlagen" in flow["flow"][0]["text"]
    assert "extra" not in flow
    assert "flow" not in next(i for i in items if i["prompt"] == "Wo steht im deutschen Hauptsatz das Verb?")
    # Llama: Werkzeug-Abläufe gehen ins Training, zerlegt je Antwort, mit Werkzeugen
    plan = admin.post("/api/finetune/plan", json={"dataset_id": created["id"], "base_model": "llama3.2-3b"}).json()
    assert any("Werkzeug-Abläufe" in n for n in plan["notes"])
    job = admin.post("/api/finetune/jobs", json={"dataset_id": created["id"], "base_model": "llama3.2-3b"}).json()
    prep = core.finetune._prepare(core.finetune.job(job["id"]))
    with_tools = [c for c in prep["chats"]["train"] + prep["chats"]["valid"] if c.get("tools")]
    assert len(with_tools) > len(_flows())  # zerlegt: mehr Zeilen als Abläufe
    assert any(c["messages"][-1].get("tool_calls") for c in with_tools)
    assert not any(c.get("tools") for c in prep["chats"]["test"])  # Testfragen ohne Werkzeuge
    # Werkzeug-Bewertung: die beiseitegelegten Abläufe, nie im Training
    cases = prep["tool_cases"]
    assert len(cases) == test_flows and all(c["tools"] and c["messages"][-1]["role"] == "user" for c in cases)
    trained = {c["messages"][1]["content"] if c["messages"][0]["role"] == "system" else c["messages"][0]["content"]
               for c in prep["chats"]["train"] + prep["chats"]["valid"]}
    assert not any(c["prompt"] in trained for c in cases)
    assert any(c["expected"] for c in cases) and \
        len(prep["tool_prompts"]) == len(cases) + len(prep["checks"]["tools"])  # plus the fixed tool benchmark (T4)
    assert prep["args"]["max_seq_length"] >= 1024
    # Gemma: kennt keine Werkzeuge → Abläufe übersprungen, Hinweis im Plan
    plan = admin.post("/api/finetune/plan", json={"dataset_id": created["id"], "base_model": "gemma2-2b"}).json()
    assert any("kennt keine Werkzeugaufrufe" in n for n in plan["notes"])
    job = admin.post("/api/finetune/jobs", json={"dataset_id": created["id"], "base_model": "gemma2-2b"}).json()
    prep = core.finetune._prepare(core.finetune.job(job["id"]))
    assert not any(c.get("tools") for c in prep["chats"]["train"] + prep["chats"]["valid"])
    assert prep["tool_cases"] == []  # Gemma: keine Werkzeug-Bewertung
    assert len(prep["rows"]) == len(data["examples"]) - len(_flows())


def test_export_and_import_keep_tool_flows(admin, core):
    created = admin.post(f"/api/finetune/presets/{KEY}", json={}).json()
    text = core.finetune.export_jsonl(created["id"])
    lines = [json.loads(line) for line in text.splitlines()]
    assert sum(1 for line in lines if line.get("tools")) == len(_flows()) - sum(
        1 for f in _flows() if not f["extra"]["tools"])
    target = admin.post("/api/finetune/datasets", json={"name": "Wieder eingelesen", "kind": "frei",
                                                        "system_prompt": created["system_prompt"]}).json()
    result = admin.post(f"/api/finetune/datasets/{target['id']}/import",
                        json={"text": text, "filename": "export.jsonl"}).json()
    assert result["added"] == len(lines)
    rows = core.db.q("SELECT prompt, extra FROM ft_examples WHERE dataset_id = ? AND extra != ''", (target["id"],))
    assert len(rows) == len(_flows())
    extra = json.loads(next(r["extra"] for r in rows if r["prompt"].startswith("Gib Anna")))
    assert extra["system"] == "Heute ist Mittwoch, der 18.11.2026, 09:30 Uhr."  # Systemanweisung nicht doppelt
    assert [s["role"] for s in extra["steps"]] == ["assistant", "tool", "assistant", "tool"]
    assert extra["steps"][0]["calls"][0] == {"name": "create_todo",
                                             "arguments": {"title": "Messeunterlagen bestellen", "assignee": "Anna"}}


def test_import_openai_tool_format_with_string_arguments():
    line = json.dumps({"messages": [
        {"role": "system", "content": "Du hilfst beim Wetter."},
        {"role": "user", "content": "Wie warm ist es in Kiel?"},
        {"role": "assistant", "content": None, "tool_calls": [
            {"id": "x1", "type": "function", "function": {"name": "wetter", "arguments": "{\"ort\": \"Kiel\"}"}}]},
        {"role": "tool", "tool_call_id": "x1", "content": "{\"grad\": 7}"},
        {"role": "assistant", "content": "In Kiel sind es gerade 7 °C."}],
        "tools": [{"type": "function", "function": {"name": "wetter", "description": "Wetter",
                                                     "parameters": {"type": "object", "properties": {"ort": {"type": "string"}}}}}]},
        ensure_ascii=False)
    plain = json.dumps({"messages": [{"role": "user", "content": "Hallo?"}, {"role": "assistant", "content": "Hallo!"}]})
    items = ds.parse_jsonl(line + "\n" + plain)
    assert items[1] == {"prompt": "Hallo?", "response": "Hallo!"}
    flow = items[0]
    assert flow["prompt"] == "Wie warm ist es in Kiel?" and flow["response"] == "In Kiel sind es gerade 7 °C."
    assert flow["extra"]["system"] == "Du hilfst beim Wetter."
    assert flow["extra"]["steps"][0]["calls"] == [{"name": "wetter", "arguments": {"ort": "Kiel"}}]
    assert flow["extra"]["steps"][1] == {"role": "tool", "name": "wetter", "content": {"grad": 7}}  # seit 0.58 als JSON gelesen
    assert flow["extra"]["tools"][0]["name"] == "wetter"
    # endet mit einem Aufruf statt einer Antwort → kein brauchbarer Ablauf
    broken = json.loads(line)
    broken["messages"] = broken["messages"][:3]
    assert ds.flow_from_messages(broken["messages"], broken["tools"]) is None


# --- KI-Rechner (CUDA) ---------------------------------------------------------------------------------------------
class FakeTokenizer:
    def __init__(self):
        self.calls = []

    def apply_chat_template(self, messages, tokenize=True, add_generation_prompt=False, tools=None):
        self.calls.append(tools)
        text = json.dumps(tools or [], ensure_ascii=False) + "".join(
            f"<{m['role']}>{m.get('content') or json.dumps(m.get('tool_calls'), ensure_ascii=False)}" for m in messages)
        if add_generation_prompt:
            text += "<assistant>"
        return list(range(len(text)))


def test_cuda_worker_reads_and_encodes_tools(tmp_path):
    example = next(f for f in _flows() if f["prompt"].startswith("Gib Anna"))
    rows = ds.to_chats(example, "S", expand=True)
    path = tmp_path / "train.jsonl"
    path.write_text("\n".join(json.dumps(r, ensure_ascii=False) for r in rows) + "\n" +
                    json.dumps({"messages": [{"role": "user", "content": "a"}, {"role": "assistant", "content": "b"}]})
                    + "\n", encoding="utf-8")
    read = cuda_worker.read_jsonl(str(path))
    assert read[0]["tools"] and read[-1]["tools"] is None
    tok = FakeTokenizer()
    ids, labels = cuda_worker.encode(tok, read[0], 99999, True)
    assert tok.calls == [read[0]["tools"], read[0]["tools"]]  # voller Text und Prompt mit denselben Werkzeugen
    learned = [i for i, label in zip(ids, labels) if label != -100]
    assert 0 < len(learned) < len(ids)  # nur der Werkzeugaufruf zählt
    tok = FakeTokenizer()
    cuda_worker.encode(tok, read[-1], 99999, True)
    assert tok.calls == [None, None]
    cuda_worker.encode(tok, read[-1]["messages"], 99999, False)  # alte Form: nur der Verlauf


def test_chat_tool_takes_over_the_preset(admin, core):
    out = run(TOOLS_BY_NAME["finetune_dataset"].handler(_ctx(core), action="vorlage", vorlage=KEY))
    assert out["angelegt"] and out["werkzeug_ablaeufe"] == len(_flows())
    assert "Gemma" in out["hinweis"]
    listing = run(TOOLS_BY_NAME["finetune_dataset"].handler(_ctx(core), action="vorlagen"))
    assert next(v for v in listing["vorlagen"] if v["key"] == KEY)["werkzeug_ablaeufe"] == len(_flows())
    assert KEY in TOOLS_BY_NAME["finetune_dataset"].parameters["properties"]["vorlage"]["enum"]
