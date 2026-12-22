"""Model tests on demand (roadmap T4): fixed question sets for any local model, results side by side.

A test runs in the background, one case after the other, on whichever computer holds the model (always local, never the
cloud). Table ``ft_tests`` keeps every run; the page shows the latest per model and kind, compared only within the same
version of the question set. Kinds register themselves in ``KINDS``.
"""
from __future__ import annotations

import asyncio
import json
import logging
import secrets
import time
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Callable

from ..db import now
from . import toolbench

if TYPE_CHECKING:  # pragma: no cover
    from .service import FinetuneService

log = logging.getLogger("aegis.finetune.modeltests")

STALE = 1200
WRITE_EVERY = 2.0  # progress goes to the other devices with the sync – not after every single answer


class TestError(ValueError):
    __test__ = False  # not a test class for pytest


@dataclass(frozen=True)
class Kind:
    key: str
    label: str
    version: int
    cases: Callable[[], list[dict]]
    judge: Callable[[dict, Any], dict]  # (case, ChatResult) → {got, verdict, points, note, …}
    summarize: Callable[[list[dict], list[dict]], dict]  # → {score, right, count, parts}
    verdict: Callable[[dict], str]


def _judge_tools(case: dict, result: Any) -> dict:
    return toolbench.judge(case, result.text, [{"name": c.name, "arguments": c.arguments} for c in result.tool_calls])


KINDS: dict[str, Kind] = {
    "werkzeuge": Kind("werkzeuge", "Werkzeug-Test", toolbench.VERSION, toolbench.cases, _judge_tools,
                      toolbench.summarize, toolbench.verdict),
}


class ModelTests:
    def __init__(self, ft: "FinetuneService"):
        self.ft = ft
        self._task: asyncio.Task | None = None
        self._stop: set[str] = set()

    @property
    def core(self) -> Any:
        return self.ft.core

    @property
    def db(self) -> Any:
        return self.ft.core.db

    # --- Start and run ------------------------------------------------------------------------------------------------
    async def start(self, user: dict, kind: str, models: list[str]) -> list[dict]:
        self.ft.require(user)
        if kind not in KINDS:
            raise TestError(f"Diesen Test gibt es nicht: {kind}.")
        available = {m["name"]: m for m in await self.ft.arena.models()}
        by_label = {m["label"].lower(): m["name"] for m in available.values()}
        chosen = []
        for wanted in models or []:
            name = wanted if wanted in available else by_label.get(str(wanted).strip().lower(), "")
            if not name:
                raise TestError(f"„{wanted}“ liegt auf keinem erreichbaren Rechner.")
            if name not in chosen:
                chosen.append(name)
        if not chosen:
            raise TestError("Bitte mindestens ein lokales Modell wählen.")
        ids = []
        for name in chosen[:12]:
            busy = self.db.one("SELECT id, beat FROM ft_tests WHERE model = ? AND kind = ? AND status IN ('wartet', "
                               "'laeuft')", (name, kind))
            if busy and now() - busy["beat"] < STALE:
                ids.append(busy["id"])
                continue
            test_id = secrets.token_hex(8)
            self.db.x("INSERT INTO ft_tests(id, user_id, kind, version, model, label, status, total, node, beat, "
                      "created_at) VALUES(?,?,?,?,?,?,'wartet',?,?,?,?)",
                      (test_id, user["id"], kind, KINDS[kind].version, name, available[name]["label"],
                       len(KINDS[kind].cases()), self.ft.node(), now(), now()))
            ids.append(test_id)
        self._ensure_running()
        return [self.get(i) for i in ids]

    def _ensure_running(self) -> None:
        if self._task is None or self._task.done():
            self._task = asyncio.get_running_loop().create_task(self._work())

    def resume(self) -> None:
        """After a restart: tests this device had not finished start over."""
        if (self._task is None or self._task.done()) and self.db.one(
                "SELECT 1 FROM ft_tests WHERE node = ? AND status IN ('wartet', 'laeuft')", (self.ft.node(),)):
            self.db.x("UPDATE ft_tests SET status = 'wartet', done = 0, beat = ? WHERE node = ? AND status IN ('wartet', "
                      "'laeuft')", (now(), self.ft.node()))
            self._ensure_running()

    async def _work(self) -> None:
        """One test after the other: two at once would only push each other's model out of the memory."""
        while row := self.db.one("SELECT * FROM ft_tests WHERE status = 'wartet' AND node = ? ORDER BY created_at, id "
                                 "LIMIT 1", (self.ft.node(),)):
            try:
                await self._run(row)
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # noqa: BLE001 – model gone, computer off
                log.info("Model test %s: %s", row["id"], exc)
                self.db.x("UPDATE ft_tests SET status = 'fehler', error = ?, finished_at = ? WHERE id = ?",
                          (str(exc)[:400] or "Der Test brach ab.", now(), row["id"]))

    async def _run(self, row: dict) -> None:
        from ..localai.service import local_ai

        kind = KINDS[row["kind"]]
        items, judged, rows = kind.cases(), [], []
        self.db.x("UPDATE ft_tests SET status = 'laeuft', total = ?, beat = ? WHERE id = ?", (len(items), now(), row["id"]))
        started = written = time.monotonic()
        for i, case in enumerate(items):
            if row["id"] in self._stop or not self.db.one("SELECT 1 FROM ft_tests WHERE id = ?", (row["id"],)):
                self._stop.discard(row["id"])
                self.db.x("UPDATE ft_tests SET status = 'abgebrochen', finished_at = ? WHERE id = ?", (now(), row["id"]))
                return
            tools = [t["function"] for t in case.get("tools") or []]
            result = await local_ai(self.core).chat(row["model"], case["messages"], tools or None, None, 0.0, think=False)
            verdict = kind.judge(case, result)
            judged.append(verdict)
            rows.append({"prompt": case["prompt"], "expected": case.get("expected_text") or
                         toolbench.toolcalls.describe(case.get("expected") or []), "got": verdict["got"],
                         "verdict": verdict["verdict"], "note": verdict["note"]})
            if time.monotonic() - written > WRITE_EVERY or i == 0:
                written = time.monotonic()
                self.db.x("UPDATE ft_tests SET done = ? WHERE id = ?", (i + 1, row["id"]))
                self.db.x("UPDATE ft_tests SET beat = ? WHERE node = ? AND status IN ('wartet', 'laeuft')",
                          (now(), self.ft.node()))  # the ones still in the queue are alive too
        total = kind.summarize(items, judged)
        result_json = {**total, "verdict": kind.verdict(total), "rows": rows,
                       "seconds": round(time.monotonic() - started, 1)}
        self.db.x("UPDATE ft_tests SET status = 'fertig', done = total, score = ?, result = ?, beat = ?, finished_at = ? "
                  "WHERE id = ?", (total["score"], json.dumps(result_json, ensure_ascii=False), now(), now(), row["id"]))

    async def wait(self, seconds: float = 60.0) -> None:
        if self._task and not self._task.done():
            await asyncio.wait({self._task}, timeout=seconds)

    # --- Read ---------------------------------------------------------------------------------------------------------
    def _out(self, row: dict, rows: bool = False) -> dict:
        if row["status"] in ("wartet", "laeuft") and now() - row["beat"] > STALE:
            self.db.x("UPDATE ft_tests SET status = 'fehler', error = ? WHERE id = ?",
                      ("Der Test wurde unterbrochen (Ægis neu gestartet oder Rechner aus).", row["id"]))
            row = self.db.one("SELECT * FROM ft_tests WHERE id = ?", (row["id"],))
        try:
            result = json.loads(row["result"] or "{}")
        except ValueError:
            result = {}
        if not rows:
            result.pop("rows", None)
        out = {k: row[k] for k in ("id", "kind", "model", "label", "status", "done", "total", "score", "error",
                                   "created_at", "finished_at")}
        kind = KINDS.get(row["kind"])
        return {**out, "result": result, "current": bool(kind and kind.version == row["version"])}

    def get(self, test_id: str) -> dict:
        row = self.db.one("SELECT * FROM ft_tests WHERE id = ?", (test_id,))
        if not row:
            raise TestError("Test nicht gefunden.")
        return self._out(row, rows=True)

    def latest(self) -> list[dict]:
        """Per model and kind: the newest finished run of the current question set, and a running or failed newer one."""
        seen: dict[tuple, dict] = {}
        for row in self.db.q("SELECT * FROM ft_tests ORDER BY created_at DESC LIMIT 400"):
            slot = seen.setdefault((row["model"], row["kind"]), {})
            item = self._out(row)
            if "newest" not in slot:
                slot["newest"] = item
            if "done" not in slot and item["status"] == "fertig" and item["current"]:
                slot["done"] = item
        out = []
        for slot in seen.values():
            done, newest = slot.get("done"), slot["newest"]
            if done and (newest["id"] == done["id"] or newest["status"] in ("abgebrochen", "fertig")):
                out.append(done)
            else:
                out.append({**newest, "previous": done["score"] if done else None})
        return out

    async def overview(self, user: dict) -> dict:
        return {"models": await self.ft.arena.models(), "tests": self.latest(),
                "kinds": [{"key": k.key, "count": len(k.cases())} for k in KINDS.values()]}

    # --- Stop and delete ----------------------------------------------------------------------------------------------
    def stop(self, user: dict, test_id: str) -> dict:
        self.ft.require(user)
        row = self.db.one("SELECT * FROM ft_tests WHERE id = ?", (test_id,))
        if not row:
            raise TestError("Test nicht gefunden.")
        if row["status"] == "wartet":
            self.db.x("UPDATE ft_tests SET status = 'abgebrochen', finished_at = ? WHERE id = ?", (now(), test_id))
        elif row["status"] == "laeuft":
            if row["node"] != self.ft.node():
                raise TestError("Der Test läuft auf einem anderen Gerät – bitte dort abbrechen.")
            self._stop.add(test_id)
        return self.get(test_id)

    def rename(self, old: str, new: str) -> None:
        self.db.x("UPDATE ft_tests SET model = ? WHERE model = ?", (new, old))


def running(core: Any, user: dict) -> list[dict]:
    """For /status and the control room (``progress.register``)."""
    ft = core.finetune
    if ft is None or not ft.allowed(user):
        return []
    return [{"titel": f"{KINDS[r['kind']].label if r['kind'] in KINDS else 'Modelltest'}: {r['label']}",
             "prozent": round(100 * r["done"] / r["total"], 1) if r["total"] else 0.0,
             "stand": f"{r['done']} von {r['total']} Fragen" if r["status"] == "laeuft" else "wartet",
             "link": "#/feintuning/tests"}
            for r in core.db.q("SELECT * FROM ft_tests WHERE status IN ('wartet', 'laeuft') AND beat > ? "
                               "ORDER BY created_at", (now() - STALE,))]
