"""Merging finished trainings (roadmap T13): choosing, queueing, building the adapter, and measuring it on the questions of
every training that went in.

A merge is an entry in ``ft_jobs`` like any training, with ``params.merge``. Instead of training, the device builds the merged
adapter (``mischen.py``) and then takes the ordinary way of "finish from a checkpoint": compare before/after, fuse, compress,
deploy, trial run. So everything that works for a training works for a merge – arena, judge, model tests, continuing to train.
"""
from __future__ import annotations

import asyncio
import json
import logging
import secrets
import shutil
import threading
from pathlib import Path
from typing import TYPE_CHECKING, Any

from ..db import now
from . import adapters as adapterfmt
from . import catalog, mischen
from . import dataset as ds

if TYPE_CHECKING:  # pragma: no cover
    from .service import FinetuneService

log = logging.getLogger("aegis.finetune.merge")

MAX_QUESTIONS = 12
# What belongs to one particular run and not to the settings of a training
RUN_ONLY = ("parent_id", "claim", "resume", "resume_from", "group_id", "variant", "autopilot", "stage", "focus_ids", "no_deploy",
            "objective", "beta", "gamma", "samples", "tasks", "task_kinds", "pairs", "finish_only", "start_after", "request_id",
            "auto_smaller", "auto_resumes", "auto_from", "minutes", "merge", "target", "deploy", "memory_reduced", "exemplar",
            "exemplar_label", "only_on_power", "neftune", "loraplus", "texts", "text_passes")


class Merging:
    def __init__(self, ft: "FinetuneService"):
        self.ft = ft

    # --- Choosing -----------------------------------------------------------------------------------------------------
    def usable(self, job: dict) -> bool:
        return job["status"] == "fertig" and job["params"].get("method", "lora") == "lora" and bool(job["dataset_id"]) and \
            job["base_key"] in catalog.BY_KEY

    def partners(self, job: dict) -> int:
        """How many other trainings this one could be merged with."""
        if not self.usable(job):
            return 0
        rows = self.ft.db.q("SELECT params FROM ft_jobs WHERE base_key = ? AND status = 'fertig' AND id != ? AND dataset_id != ''",
                            (job["base_key"], job["id"]))
        return sum(_loads(r["params"]).get("method", "lora") == "lora" for r in rows)

    def candidates(self) -> list[dict]:
        """Finished LoRA trainings, grouped by base model – only groups in which there is something to merge."""
        groups: dict[str, dict] = {}
        for job in self.ft.jobs():
            if not self.usable(job):
                continue
            score = (job["result"].get("eval") or {}).get("after")
            group = groups.setdefault(job["base_key"], {"base": job["base_key"], "label": job["base_label"], "jobs": []})
            group["jobs"].append({"id": job["id"], "name": job["name"], "dataset": job["dataset_name"], "dataset_id": job["dataset_id"],
                                  "score": score, "device": job["device_name"], "group_id": job["params"].get("group_id") or "",
                                  "merged": bool(job["params"].get("merge")), "at": job["finished_at"]})
        return [g for g in groups.values() if len(g["jobs"]) > 1]

    def _sources(self, ids: list[str]) -> list[dict]:
        from .service import FinetuneError

        jobs = [self.ft.job(i) for i in dict.fromkeys(ids or [])]
        if not 2 <= len(jobs) <= mischen.MAX_SOURCES:
            raise FinetuneError(f"Bitte 2 bis {mischen.MAX_SOURCES} fertige Trainings zum Zusammenführen wählen.")
        for job in jobs:
            if job["status"] != "fertig":
                raise FinetuneError(f"„{job['name']}“ ist noch nicht fertig.")
            if job["params"].get("method", "lora") != "lora":
                raise FinetuneError(f"„{job['name']}“ ist kein LoRA-Training. Nur LoRA-Trainings lassen sich zusammenführen.")
            if not job["dataset_id"]:
                raise FinetuneError(f"Der Datensatz von „{job['name']}“ wurde gelöscht. Damit fehlen die Fragen zum Prüfen.")
        if len({j["base_key"] for j in jobs}) > 1:
            raise FinetuneError("Zusammenführen geht nur mit Trainings desselben Basismodells.")
        return jobs

    @staticmethod
    def _best(jobs: list[dict]) -> dict:
        return max(jobs, key=lambda j: ((j["result"].get("eval") or {}).get("after") or 0, j["finished_at"] or 0))

    def plan(self, ids: list[str]) -> dict:
        jobs = self._sources(ids)
        same = len({j["dataset_id"] for j in jobs}) == 1
        kind = mischen.suggest(len(jobs), same)
        why = "Die Trainings behandeln verschiedene Themen. Die Abstimmung verhindert, dass sie sich gegenseitig abschwächen." if not same \
            else "Zwei Läufe mit denselben Daten ziehen fast in dieselbe Richtung." if kind == "slerp" \
            else "Läufe mit denselben Daten ziehen fast in dieselbe Richtung. Der Durchschnitt glättet ihre Eigenheiten."
        return {"suggested": kind, "why": why, "same_data": same, "best": self._best(jobs)["id"],
                "sources": [{"id": j["id"], "name": j["name"], "dataset": j["dataset_name"]} for j in jobs],
                "kinds": [{"key": k, **v, "possible": k != "slerp" or len(jobs) == 2} for k, v in mischen.KINDS.items()]}

    # --- Queueing -----------------------------------------------------------------------------------------------------
    def create(self, user: dict, ids: list[str], kinds: list[str] | None = None, weights: list[float] | None = None, name: str = "",
               density: float | None = None, strength: float | None = None, device: str = "") -> dict:
        """One merge per recipe in ``kinds`` (default: the suggested one). Several recipes become a group to compare."""
        from .service import FinetuneError

        self.ft.require(user)
        jobs = self._sources(ids)
        kinds = list(dict.fromkeys(kinds or [])) or [mischen.suggest(len(jobs), len({j["dataset_id"] for j in jobs}) == 1)]
        try:
            parts = mischen.shares(weights, len(jobs))
        except (adapterfmt.AdapterError, TypeError, ValueError) as exc:
            raise FinetuneError(str(exc)) from exc
        if any(p < 0.02 for p in parts):
            raise FinetuneError("Ein Training mit so kleinem Anteil lassen Sie besser gleich weg.")
        for kind in kinds:
            if kind not in mischen.KINDS:
                raise FinetuneError(f"Verfahren „{kind}“ gibt es nicht. Möglich: {', '.join(mischen.KINDS)}.")
            if kind == "slerp" and len(jobs) != 2:
                raise FinetuneError("SLERP geht nur mit genau zwei Trainings.")
        best = self._best(jobs)
        base = (name or " + ".join(j["name"] for j in jobs)).strip()[:60]
        group = secrets.token_hex(4) if len(kinds) > 1 else ""
        created = []
        for kind in kinds:
            label = mischen.KINDS[kind]["label"]
            params = {k: v for k, v in best["params"].items() if k not in RUN_ONLY}
            params.update(objective="sft", iters=1, merge={
                "kind": kind, "weights": parts, "sources": [j["id"] for j in jobs],
                "density": min(1.0, max(0.05, float(density or mischen.DENSITY))),
                "strength": min(2.0, max(0.1, float(strength or 1.0)))}, finish_only=True)
            if group:
                params.update(group_id=group, variant=label)
            target = device or self._where(best)
            if target:
                params["target"] = target
            title = f"{base} – {label}" if group else base
            job_id = secrets.token_hex(6)
            self.ft.db.x("INSERT INTO ft_jobs(id, dataset_id, name, base_key, params, status, model_name, created_by, created_at) "
                         "VALUES(?,?,?,?,?,?,?,?,?)", (job_id, best["dataset_id"], title, best["base_key"], json.dumps(params), "wartet",
                                                       self.ft._model_name(title), user["id"], now()))
            self.ft.core.audit("finetune_merge", f"{title} ({label}: {', '.join(j['name'] for j in jobs)})", user)
            created.append(self.ft.job(job_id))
        return {"group_id": group, "jobs": created}

    def _where(self, best: dict) -> str:
        """Device that finishes the merge: where the best training ran, if it is still there."""
        known = {a for d in self.ft.devices() for a in (*d.get("aliases", ()), d["id"])}
        return best["device"] if best["device"] in known else ""

    def ready(self, params: dict) -> bool:
        """Can this Ægis get hold of all adapters right now?"""
        cache = self.ft._remote_cache
        for job_id in params["merge"]["sources"]:
            if self.ft._adapter_here(job_id):
                continue
            row = self.ft.db.one("SELECT device FROM ft_jobs WHERE id = ?", (job_id,))
            if not row:
                return True  # deleted: start, so that the page says what is wrong
            dev = self.ft._same(cache[1] if cache else [], row["device"]) if self.ft.is_remote(row["device"]) else None
            if not dev or not dev["online"]:
                return False
        return True

    # --- Building -----------------------------------------------------------------------------------------------------
    async def build(self, job: dict) -> tuple[Path, dict]:
        """Fetch the adapters and merge them. Returns the folder (PEFT) and the report for the page."""
        from .service import FinetuneError

        spec = job["params"]["merge"]
        folders = []
        for job_id in spec["sources"]:
            try:
                source = self.ft.job(job_id)
            except FinetuneError as exc:
                raise FinetuneError("Eines der Trainings zum Zusammenführen wurde gelöscht.") from exc
            folders.append(await self.ft.portable_adapter(source))
        dest = self.ft.job_dir(job["id"]) / "gemischt"
        shutil.rmtree(dest, ignore_errors=True)
        state, stop = [0, 1], threading.Event()

        def step(done: int, total: int) -> None:
            state[:] = [done, total]
            if stop.is_set():
                raise _Stop

        task = asyncio.create_task(asyncio.to_thread(
            mischen.merge, folders, dest, spec["kind"], spec["weights"], spec["density"], spec["strength"], on_step=step))
        try:
            while not (await asyncio.wait({task}, timeout=1.0))[0]:
                if not self.ft._still_running(job["id"]):
                    stop.set()
                self.ft._set(job["id"], progress={"iteration": 0, "iters": 1, "beat": now(), "merging": list(state)})
            report = task.result()
        except _Stop:
            raise asyncio.CancelledError from None
        except asyncio.CancelledError:
            stop.set()
            raise
        except adapterfmt.AdapterError as exc:
            raise FinetuneError(f"Zusammenführen nicht möglich: {exc}") from exc
        return dest, report

    @staticmethod
    def travel(folder: Path) -> dict:
        """The merged adapter for the way to the KI-Rechner: half precision, as it can be several times a normal one."""
        weights, meta = adapterfmt.read_safetensors(folder / "adapter_model.safetensors")
        small = folder / "unterwegs"
        small.mkdir(exist_ok=True)
        try:
            adapterfmt.write_safetensors(small / "adapter_model.safetensors", weights, meta, half=True)
            shutil.copyfile(folder / "adapter_config.json", small / "adapter_config.json")
            return adapterfmt.pack(small)
        finally:
            shutil.rmtree(small, ignore_errors=True)

    # --- Measuring ----------------------------------------------------------------------------------------------------
    def questions(self, job: dict, own: list[dict], limit: int) -> list[dict]:
        """Questions no training has seen, taken in turns from the datasets of all sources – each with its system prompt."""
        ids: list[tuple[str, str]] = []
        for job_id in job["params"]["merge"]["sources"]:
            row = self.ft.db.one("SELECT dataset_id, params FROM ft_jobs WHERE id = ?", (job_id,))
            if row and row["dataset_id"] and row["dataset_id"] not in [i for i, _ in ids]:
                ids.append((row["dataset_id"], str(_loads(row["params"]).get("version_id") or "")))
        pools = []
        for dataset_id, version in ids:
            if dataset_id == job["dataset_id"]:
                pools.append([{**p, "dataset": dataset_id} for p in own])
                continue
            current = self.ft.dataset(dataset_id)
            current, data, _ = self.ft._training_data(current, version)
            system = current["system_prompt"]
            plain = [{"prompt": r["prompt"], "response": r["response"], "extra": r["extra"], "split": r["split"]} for r in data]
            tests, _ = ds.prepare([{"prompt": r["prompt"], "response": r["response"]} for r in plain
                                   if r["split"] == "test" and not r["extra"]][:MAX_QUESTIONS], system, limit)
            if len(tests) < 3:  # without test questions: the examples every training of this dataset kept back
                rows, _ = ds.prepare([r for r in plain if r["split"] != "test"], system, limit)
                tests = [v for v in ds.split(rows)[1] if not v.get("extra")][:6]
            pools.append([{"prompt": t["prompt"], "response": t["response"], "system": system, "dataset": dataset_id} for t in tests])
        out = []
        for i in range(MAX_QUESTIONS):
            out += [pool[i] for pool in pools if i < len(pool)]
        return out[:MAX_QUESTIONS]

    def attach(self, result: dict, job: dict, report: dict) -> None:
        """What the page shows: every source with its own score, and what the merge reaches on the same subject."""
        rows = []
        for job_id, weight in zip(job["params"]["merge"]["sources"], report["weights"]):
            try:
                source = self.ft.job(job_id)
            except Exception:  # noqa: BLE001 – deleted while merging
                continue
            rows.append({"id": job_id, "name": source["name"], "dataset_id": source["dataset_id"], "dataset": source["dataset_name"],
                         "weight": weight, "score": (source["result"].get("eval") or {}).get("after")})
        result["merge"] = {**report, "label": mischen.KINDS[report["kind"]]["label"], "sources": rows}

    @staticmethod
    def score(result: dict) -> None:
        """After comparing: points of the merged model per dataset."""
        by: dict[str, list[float]] = {}
        for item in result.get("compare") or []:
            if item.get("dataset") and item.get("score_after") is not None:
                by.setdefault(item["dataset"], []).append(item["score_after"])
        for row in (result.get("merge") or {}).get("sources") or []:
            found = by.get(row["dataset_id"])
            row["merged_score"] = round(sum(found) / len(found)) if found else None


class _Stop(Exception):
    pass


def _loads(value: Any) -> dict:
    try:
        out = json.loads(value or "{}")
    except ValueError:
        return {}
    return out if isinstance(out, dict) else {}


def step_text(progress: dict) -> str:
    """„Baustein 12 von 224“ for chat, Telegram and the page."""
    done, total = (progress.get("merging") or [0, 0])[:2]
    return f"Baustein {done} von {total}" if total else ""

