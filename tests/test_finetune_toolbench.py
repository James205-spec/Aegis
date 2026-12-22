"""Tool-calling benchmark (roadmap T4): fixed cases with the real tool schemas, run on demand and before/after training."""
from __future__ import annotations

import asyncio
import json

import pytest

from aegis.agent.evaluation_tools import model_test
from aegis.agent.tools import TOOLS_BY_NAME, ToolContext
from aegis.finetune import catalog, checks, modeltests, toolbench
from tests.ollama_fake import FakeOllama


def _raw(call: dict) -> str:
    return "<tool_call>\n" + json.dumps(call, ensure_ascii=False) + "\n</tool_call>"


def _case(key: str) -> dict:
    return next(c for c in toolbench.cases() if c["key"] == key)


# --- The cases themselves -----------------------------------------------------------------------------------------------
@pytest.mark.parametrize("case", toolbench.cases(), ids=lambda c: c["key"])
def test_reference_call_is_right_and_fits_the_real_schema(case):
    """Fails as soon as a tool is renamed or its parameters change – then the case needs an update (and VERSION + 1)."""
    offered = {t["function"]["name"] for t in case["tools"]}
    assert len(offered) >= 4 and offered <= set(TOOLS_BY_NAME)
    if not case["expected"]:
        assert toolbench.judge(case, "Gern.")["verdict"] == "richtig"
        return
    call = case["expected"][0]
    assert call["name"] in offered
    assert not toolbench.schema_errors(TOOLS_BY_NAME[call["name"]].parameters, call["arguments"])
    assert toolbench.judge(case, _raw(call))["verdict"] == "richtig"
    assert toolbench.judge(case, "", calls=[call])["verdict"] == "richtig"


def test_core_set_is_smaller_and_has_both_sorts():
    core = toolbench.cases(core_only=True)
    assert 10 <= len(core) < len(toolbench.cases())
    assert {bool(c["expected"]) for c in core} == {True, False}


# --- Scoring --------------------------------------------------------------------------------------------------------------
def test_scoring_right_half_and_wrong():
    case = _case("aufgabe")
    good = case["expected"][0]
    late = {"name": "create_todo", "arguments": {**good["arguments"], "due_date": "2027-02-08"}}
    assert toolbench.judge(case, _raw(late))["points"] == 0.5 and "due_date" in toolbench.judge(case, _raw(late))["note"]
    other = toolbench.judge(case, _raw({"name": "remember", "arguments": {"fact": "Angebot an Weber"}}))
    assert other["verdict"] == "falsch" and other["json"] is True and "statt create_todo" in other["note"]
    assert toolbench.judge(case, "Mache ich!")["note"] == "create_todo nicht aufgerufen"
    assert toolbench.judge(_case("danke"), _raw(good))["note"] == "unnötig create_todo aufgerufen"


def test_broken_json_and_arguments_outside_the_schema_are_invalid():
    case = _case("aufgabe")
    broken = toolbench.judge(case, '<tool_call>{"name": "create_todo", "arguments": {"title": "Weber", </tool_call>')
    assert broken["json"] is False and "kein gültiges JSON" in broken["note"]
    wrong = {"title": "Weber", "priority": "dringend", "due_date": "2027-01-08", "farbe": "rot"}
    judged = toolbench.judge(case, _raw({"name": "create_todo", "arguments": wrong}))
    assert judged["json"] is False and judged["points"] == 0.5
    assert "priority" in judged["note"] and "farbe" in judged["note"]


def test_different_ways_to_the_same_answer_count():
    mwst = _case("mwst")
    for expression, verdict in (("1250*19/100", "richtig"), ("1250 * 1.19", "richtig"), ("1250 * 0.16", "teilweise"),
                                ("eintausend mal neunzehn", "teilweise")):
        assert toolbench.judge(mwst, _raw({"name": "calculate", "arguments": {"expression": expression}}))["verdict"] == verdict
    # optional values may be left out, but not be something else
    todos = _case("offen")
    assert toolbench.judge(todos, _raw({"name": "list_todos", "arguments": {}}))["verdict"] == "richtig"
    assert toolbench.judge(todos, _raw({"name": "list_todos", "arguments": {"status": "erledigt"}}))["verdict"] == "teilweise"


def test_totals_name_the_weak_spot():
    items = toolbench.cases()
    silent = toolbench.summarize(items, [toolbench.judge(c, "Gern.") for c in items])
    assert silent["parts"] == {"werkzeug": 0, "angaben": 0, "json": None, "ohne": 100}
    assert "kann vermutlich keine Werkzeuge" in toolbench.verdict(silent)
    eager = [toolbench.judge(c, _raw((c["expected"] or [{"name": c["tools"][0]["function"]["name"], "arguments": {}}])[0]))
             for c in items]
    assert "obwohl keines nötig ist" in toolbench.verdict({**toolbench.summarize(items, eager), "score": 70})


# --- Before/after every training --------------------------------------------------------------------------------------
def _prep(**params) -> dict:
    model = next(m for m in catalog.BASE_MODELS if catalog.supports_tools(m))
    return {"model": model, "params": params, "tool_prompts": [{"messages": [], "tools": [], "expected": []}],
            "messages": [[]], "prompts": []}


def test_the_benchmark_rides_along_and_leaves_the_own_cases_alone():
    prep = checks.attach(_prep())
    core = toolbench.cases(core_only=True)
    assert len(prep["tool_prompts"]) == 1 + len(core)
    before = ["eigener Fall vorher"] + ["Weiß ich nicht."] * len(core)
    after = ["eigener Fall nachher"] + [_raw(c["expected"][0]) if c["expected"] else "Gern." for c in core]
    result: dict = {}
    out = checks.split(result, prep, {"before": ["a"], "after": ["b"], "tools_before": before, "tools_after": after})
    assert out == {"before": ["a"], "after": ["b"], "tools_before": ["eigener Fall vorher"],
                   "tools_after": ["eigener Fall nachher"]}
    bench = result["tool_bench"]
    assert bench["after"] == 100 and bench["before"] == 25 and bench["count"] == len(core)
    # an answer list without our cases (older PC): evaluated as before
    old: dict = {}
    assert checks.split(old, prep, {"tools_before": ["x"], "tools_after": ["y"]})["tools_before"] == ["x"] and old == {}


def test_probe_runs_and_models_without_tools_skip_it():
    assert len(checks.attach(_prep(stage="suche"))["tool_prompts"]) == 1
    prep = _prep()
    prep["model"] = next((m for m in catalog.BASE_MODELS if not catalog.supports_tools(m)), None)
    if prep["model"]:
        assert len(checks.attach(prep)["tool_prompts"]) == 1


# --- On demand for any local model -------------------------------------------------------------------------------------
def _fake(core) -> FakeOllama:
    fake = FakeOllama({"gut:8b": 5.0, "stumm:1b": 1.0})
    by_question = {c["prompt"]: c["expected"] for c in toolbench.cases()}

    async def chat(data):
        expected = by_question.get(data["messages"][-1]["content"]) or []
        message = {"role": "assistant", "content": "" if expected else "Gern."}
        if expected and data["model"] == "gut:8b":
            message["tool_calls"] = [{"function": e} for e in expected]
        yield json.dumps({"message": message, "done": True, "prompt_eval_count": 1, "eval_count": 1}).encode() + b"\n"

    fake._chat = chat
    core.http_transport = fake.transport()
    return fake


def _wait(client) -> list[dict]:
    for _ in range(2000):
        tests = client.get("/api/finetune/tests").json()["tests"]
        if tests and all(t["status"] not in ("wartet", "laeuft") for t in tests):
            return tests
    raise AssertionError("tests did not finish")


def test_run_ranks_the_models(admin):
    _fake(admin.app.state.core)
    started = admin.post("/api/finetune/tests", json={"models": ["gut:8b", "stumm:1b"]}).json()["tests"]
    assert [t["status"] for t in started] == ["wartet", "wartet"]
    scores = {t["model"]: t["score"] for t in _wait(admin)}
    assert scores["gut:8b"] == 100 and scores["stumm:1b"] == 25
    detail = admin.get(f"/api/finetune/tests/{started[0]['id']}").json()
    assert len(detail["result"]["rows"]) == len(toolbench.CASES)
    assert "rows" not in admin.get("/api/finetune/tests").json()["tests"][0]["result"]


def test_unknown_model_and_kind_are_refused(admin):
    _fake(admin.app.state.core)
    assert admin.post("/api/finetune/tests", json={"models": ["weg:1b"]}).status_code == 422
    assert admin.post("/api/finetune/tests", json={"kind": "x", "models": ["gut:8b"]}).status_code == 422
    assert admin.post("/api/finetune/tests", json={"models": []}).status_code == 422


def test_a_model_that_fails_ends_with_the_reason_and_the_next_one_still_runs(admin):
    fake = _fake(admin.app.state.core)
    fake.hook = lambda messages, data: 500 if data["model"] == "stumm:1b" else None
    admin.post("/api/finetune/tests", json={"models": ["stumm:1b", "gut:8b"]})
    tests = {t["model"]: t for t in _wait(admin)}
    assert tests["stumm:1b"]["status"] == "fehler" and tests["stumm:1b"]["error"]
    assert tests["gut:8b"]["status"] == "fertig"


def test_old_question_sets_are_not_compared(admin):
    core = admin.app.state.core
    _fake(core)
    admin.post("/api/finetune/tests", json={"models": ["gut:8b"]})
    _wait(admin)
    core.db.x("UPDATE ft_tests SET version = 0")
    only = admin.get("/api/finetune/tests").json()["tests"]
    assert only[0]["current"] is False


def test_stopping_and_the_chat_tool(admin):
    core = admin.app.state.core
    _fake(core)
    ctx = ToolContext(core=core, user=dict(core.db.one("SELECT * FROM users LIMIT 1")), kb_ids=[], conversation_id="")

    async def flow():
        started = await model_test(ctx, "start", modelle=["gut:8b", "stumm:1b"])
        busy = modeltests.running(core, ctx.user)
        waiting = core.db.one("SELECT id FROM ft_tests WHERE model = 'stumm:1b'")["id"]
        core.finetune.modeltests.stop(ctx.user, waiting)
        await core.finetune.modeltests.wait()
        return started, busy, await model_test(ctx, "ergebnisse")

    started, busy, results = asyncio.run(flow())
    assert started["fragen_je_modell"] == len(toolbench.CASES) and len(busy) == 2
    table = {r["modell"]: r for r in results["ergebnisse"]}
    assert table["gut:8b"]["punkte"] == 100 and table["stumm:1b"]["stand"] == "abgebrochen"
