"""Fixed checks before and after every training: they ride along with the worker's comparison run.

The worker (Mac or PC) already answers the test questions with the base model and with the trained one. ``attach`` adds
our fixed cases to that list, ``split`` takes their answers out again before the normal evaluation sees them. So neither
worker needs to know about them, and an answer list without them (older PC, interrupted run) still evaluates as before.
"""
from __future__ import annotations

from . import catalog, toolbench


def attach(prep: dict) -> dict:
    """Extend ``prep`` (``FinetuneService._prepare``) in place. Probe runs of the autopilot search skip it: three
    extra comparisons only for the learning rate would cost more than they say."""
    prep["checks"] = {"tools": [], "own_tools": len(prep["tool_prompts"])}
    params = prep["params"]
    if params.get("stage") == "suche" or not params.get("checks", True):
        return prep
    if catalog.supports_tools(prep["model"]):
        bench = toolbench.cases(core_only=True)
        prep["checks"]["tools"] = bench
        prep["tool_prompts"] = prep["tool_prompts"] + [
            {"messages": c["messages"], "tools": c["tools"], "expected": c["expected"]} for c in bench]
    return prep


def split(result: dict, prep: dict, out: dict) -> dict:
    """Move the answers to our cases from ``out`` ({before, after, tools_before, tools_after}) into ``result``."""
    checks = prep.get("checks") or {}
    out = dict(out)
    bench, own = checks.get("tools") or [], checks.get("own_tools", 0)
    before, after = out.get("tools_before"), out.get("tools_after")
    if bench and isinstance(before, list) and isinstance(after, list) and len(before) == len(after) == own + len(bench):
        result["tool_bench"] = toolbench.evaluate_pair(bench, [str(t) for t in before[own:]], [str(t) for t in after[own:]])
        out["tools_before"], out["tools_after"] = before[:own], after[:own]
    return out
