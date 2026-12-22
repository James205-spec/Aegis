"""Blind A/B arena (roadmap T2): two local models answer the same question side by side without names.

- **Round** (table ``ft_duels``): Ægis draws two of the chosen models (those that met least often first), puts them on
  side A and B at random and lets both answer the same question. Until the user has picked, the API never says which
  model is on which side – neither the names nor how long each one took.
- **Pick**: ``a``, ``b``, ``gleich`` (tie) or ``beide_schlecht`` (neither is any good, optionally with a better answer
  written by the user).
- **Training data**: a pick becomes a preference pair for DPO (``preference.build_pairs`` takes real pairs first).
  A question of one's own: the winner becomes the example, the loser its rejected answer, in the dataset
  „Aus der Modell-Arena“ or in the chosen one. A training question of a dataset already has its model answer, so the
  loser only becomes that example's rejected answer – otherwise the same question would have two different answers.
  Test questions give no training data at all; they only count for the ranking.
- **Ranking**: Elo per model, replayed from all picks in their order (nothing is stored, so every synced device shows
  the same table).

The answers are computed wherever the model lives (Mac, PC, behind the Pi) via ``localai.service.LocalAI.chat`` –
always local, never in the cloud.
"""
from __future__ import annotations

import asyncio
import json
import logging
import random
import secrets
import time
from typing import TYPE_CHECKING, Any

from ..db import now
from . import dataset as ds

if TYPE_CHECKING:  # pragma: no cover
    from .service import FinetuneService

log = logging.getLogger("aegis.finetune.arena")

PICKS = ("a", "b", "gleich", "beide_schlecht")
SOURCES = ("eigene", "training", "test")
ORIGIN = "arena"
DATASET_NAME = "Aus der Modell-Arena"
MAX_QUESTION = 4000
MAX_ANSWER = 8000
MAX_MODELS = 8
START, K = 1000.0, 32.0
STALE = 1800  # an answer that takes longer than this is not coming any more (Ægis was restarted, computer off)
TEMPERATURE = 0.4


class ArenaError(ValueError):
    pass


def expected(a: float, b: float) -> float:
    """Expected score of a player rated ``a`` against one rated ``b`` (Elo)."""
    return 1 / (1 + 10 ** ((b - a) / 400))


def elo(duels: list[dict]) -> dict[str, dict]:
    """Elo table from decided rounds (oldest first): {model: {elo, games, wins, losses, ties}}. „Beide schlecht“ says
    nothing about which model is better and does not count."""
    table: dict[str, dict] = {}
    for duel in duels:
        if duel["winner"] not in ("a", "b", "gleich"):
            continue
        a, b = (table.setdefault(m, {"elo": START, "games": 0, "wins": 0, "losses": 0, "ties": 0})
                for m in (duel["model_a"], duel["model_b"]))
        score = {"a": 1.0, "b": 0.0, "gleich": 0.5}[duel["winner"]]
        change = K * (score - expected(a["elo"], b["elo"]))
        a["elo"] += change
        b["elo"] -= change
        for side, points in ((a, score), (b, 1 - score)):
            side["games"] += 1
            side["wins" if points == 1 else "losses" if points == 0 else "ties"] += 1
    return table


def draw_pair(models: list[str], duels: list[dict], rng: random.Random) -> tuple[str, str]:
    """The two models for the next round: the pairing that met least often, ties at random, sides at random."""
    met: dict[frozenset, int] = {}
    for duel in duels:
        key = frozenset((duel["model_a"], duel["model_b"]))
        met[key] = met.get(key, 0) + 1
    pairs = [(a, b) for i, a in enumerate(models) for b in models[i + 1:]]
    rng.shuffle(pairs)
    pair = list(min(pairs, key=lambda p: met.get(frozenset(p), 0)))
    rng.shuffle(pair)
    return pair[0], pair[1]


class Arena:
    def __init__(self, ft: "FinetuneService"):
        self.ft = ft
        self.rng = random.SystemRandom()
        self._tasks: dict[str, asyncio.Task] = {}

    @property
    def core(self) -> Any:
        return self.ft.core

    @property
    def db(self) -> Any:
        return self.ft.core.db

    # --- Models ---------------------------------------------------------------------------------------------------
    async def models(self) -> list[dict]:
        """Chat models on a reachable computer, trained ones first."""
        from ..localai import catalog, models
        from ..localai.service import local_ai

        registry = models.all_models(self.core)
        found: dict[str, dict] = {}
        for node in await local_ai(self.core).nodes():
            if not node["online"]:
                continue
            for name in node["model_names"]:
                if catalog.is_embedding(name):
                    continue
                entry = found.setdefault(name, {"name": name, "label": models.display(self.core, name), "on": [],
                                                "trained": (registry.get(name) or {}).get("source") == "feintuning"
                                                or bool(((registry.get(name) or {}).get("meta") or {}).get("job_id"))})
                if node["name"] not in entry["on"]:
                    entry["on"].append(node["name"])
        return sorted(found.values(), key=lambda m: (not m["trained"], m["label"].lower()))

    # --- Start a round ----------------------------------------------------------------------------------------------
    def _dataset_question(self, user: dict, dataset: dict, source: str) -> str:
        """A question from the dataset that this user has seen least often in the arena."""
        rows = self.db.q("SELECT prompt FROM ft_examples WHERE dataset_id = ? AND approved = 1 AND split = ? AND "
                         "origin != ? AND extra NOT LIKE '%\"steps\"%' AND extra NOT LIKE '%\"image\"%'",
                         (dataset["id"], "test" if source == "test" else "", ORIGIN))
        if not rows:
            raise ArenaError("Der Datensatz hat keine Testfragen." if source == "test" else
                             "Der Datensatz hat keine einfachen Fragen (nur Werkzeug-Abläufe oder Bilder).")
        seen: dict[str, int] = {}
        for row in self.db.q("SELECT question, count(*) AS n FROM ft_duels WHERE user_id = ? AND dataset_id = ? "
                             "GROUP BY question", (user["id"], dataset["id"])):
            seen[row["question"]] = row["n"]
        prompts = [r["prompt"][:MAX_QUESTION] for r in rows]
        least = min(seen.get(p, 0) for p in prompts)
        return self.rng.choice([p for p in prompts if seen.get(p, 0) == least])

    async def start(self, user: dict, models: list[str], question: str = "", dataset_id: str = "",
                    source: str = "") -> dict:
        self.ft.require(user)
        available = {m["name"]: m for m in await self.models()}
        by_label = {m["label"].lower(): m["name"] for m in available.values()}
        chosen: list[str] = []
        for wanted in models or []:
            name = wanted if wanted in available else by_label.get(str(wanted).strip().lower(), "")
            if not name:
                raise ArenaError(f"„{wanted}“ liegt auf keinem erreichbaren Rechner.")
            if name not in chosen:
                chosen.append(name)
        if len(chosen) < 2:
            raise ArenaError("Für die Arena mindestens zwei verschiedene lokale Modelle wählen.")
        chosen = chosen[:MAX_MODELS]
        question = ds.clean_text(question or "")[:MAX_QUESTION]
        dataset = self.ft.dataset(dataset_id) if dataset_id else None
        source = source if source in SOURCES else ("eigene" if question or not dataset else "training")
        if source == "eigene":
            if not question:
                raise ArenaError("Bitte eine Frage eingeben oder eine aus einem Datensatz nehmen.")
        else:
            if not dataset:
                raise ArenaError("Für eine Frage aus einem Datensatz bitte den Datensatz wählen.")
            question = self._dataset_question(user, dataset, source)
        history = self.db.q("SELECT model_a, model_b FROM ft_duels WHERE status != 'fehler'")
        model_a, model_b = draw_pair(chosen, history, self.rng)
        duel_id = secrets.token_hex(8)
        self.db.x("INSERT INTO ft_duels(id, user_id, question, source, dataset_id, model_a, model_b, label_a, label_b, "
                  "status, created_at) VALUES(?,?,?,?,?,?,?,?,?,'laeuft',?)",
                  (duel_id, user["id"], question, source, dataset["id"] if dataset else None, model_a, model_b,
                   available[model_a]["label"], available[model_b]["label"], now()))
        system = dataset["system_prompt"] if dataset else ""
        self._tasks[duel_id] = asyncio.get_running_loop().create_task(self._answer(duel_id, system))
        return self.get(user, duel_id)

    async def _answer(self, duel_id: str, system: str) -> None:
        """Both answers one after the other: on one computer two models at once would only push each other out of the
        memory. Same settings for both, no thinking phase – otherwise the length alone would give a model away."""
        from ..localai.service import local_ai

        duel = self.db.one("SELECT * FROM ft_duels WHERE id = ?", (duel_id,))
        messages = ([{"role": "system", "content": system}] if system else []) + \
            [{"role": "user", "content": duel["question"]}]
        try:
            for side in self.rng.sample(("a", "b"), 2):
                started = time.monotonic()
                result = await local_ai(self.core).chat(duel[f"model_{side}"], messages, None, None, TEMPERATURE,
                                                        think=False)
                text = (result.text or "").strip()[:MAX_ANSWER]
                self.db.x(f"UPDATE ft_duels SET answer_{side} = ?, seconds_{side} = ? WHERE id = ?",
                          (text, round(time.monotonic() - started, 1), duel_id))
            row = self.db.one("SELECT answer_a, answer_b FROM ft_duels WHERE id = ?", (duel_id,))
            if row and not row["answer_a"] and not row["answer_b"]:
                raise ArenaError("Beide Modelle haben nichts geantwortet.")
            self.db.x("UPDATE ft_duels SET status = 'offen' WHERE id = ? AND status = 'laeuft'", (duel_id,))
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # noqa: BLE001 – model gone, computer off: say so, the user starts a new round
            log.info("Arena %s: %s", duel_id, exc)
            text = str(exc)  # the message may name the model – that would end the blind test
            for model, label in ((duel["model_a"], duel["label_a"]), (duel["model_b"], duel["label_b"])):
                for name in (model, label):
                    text = text.replace(name, "…") if name else text
            self.db.x("UPDATE ft_duels SET status = 'fehler', error = ? WHERE id = ?", (text[:400], duel_id))
        finally:
            self._tasks.pop(duel_id, None)

    async def wait(self, user: dict, duel_id: str, seconds: float = 120.0) -> dict:
        task = self._tasks.get(duel_id)
        if task:
            await asyncio.wait({task}, timeout=seconds)
        return self.get(user, duel_id)

    # --- Read ---------------------------------------------------------------------------------------------------------
    def _row(self, user: dict, duel_id: str) -> dict:
        row = self.db.one("SELECT * FROM ft_duels WHERE id = ? AND user_id = ?", (duel_id, user["id"]))
        if not row:
            raise ArenaError("Runde nicht gefunden.")
        if row["status"] == "laeuft" and duel_id not in self._tasks and now() - row["created_at"] > STALE:
            self.db.x("UPDATE ft_duels SET status = 'fehler', error = ? WHERE id = ?",
                      ("Die Antworten kamen nicht an (Ægis wurde neu gestartet oder der Rechner war aus).", duel_id))
            row = self.db.one("SELECT * FROM ft_duels WHERE id = ?", (duel_id,))
        return row

    @staticmethod
    def _out(row: dict) -> dict:
        """What the client may know: names, times and winner only after the pick."""
        out = {k: row[k] for k in ("id", "question", "source", "dataset_id", "status", "error", "created_at")}
        done = [bool(row["answer_a"]), bool(row["answer_b"])]
        out["answered"] = sum(done)
        out["answer_a"] = row["answer_a"] if row["status"] in ("offen", "entschieden") else ""
        out["answer_b"] = row["answer_b"] if row["status"] in ("offen", "entschieden") else ""
        if row["status"] == "entschieden":
            out.update(winner=row["winner"], decided_at=row["decided_at"], pair=bool(row["example_id"]),
                       better=row["better"],
                       a={"model": row["model_a"], "label": row["label_a"], "seconds": row["seconds_a"]},
                       b={"model": row["model_b"], "label": row["label_b"], "seconds": row["seconds_b"]})
        return out

    def get(self, user: dict, duel_id: str) -> dict:
        return self._out(self._row(user, duel_id))

    def history(self, user: dict, limit: int = 20) -> list[dict]:
        return [self._out(r) for r in self.db.q("SELECT * FROM ft_duels WHERE user_id = ? AND status = 'entschieden' "
                                                "ORDER BY decided_at DESC LIMIT ?", (user["id"], max(1, min(limit, 100))))]

    def current(self, user: dict) -> dict | None:
        """The round that is still running or waiting for a pick (after a reload or on another device)."""
        row = self.db.one("SELECT id FROM ft_duels WHERE user_id = ? AND status IN ('laeuft', 'offen') "
                          "ORDER BY created_at DESC LIMIT 1", (user["id"],))
        found = self.get(user, row["id"]) if row else None
        return found if found and found["status"] in ("laeuft", "offen") else None

    def ranking(self, dataset_id: str = "") -> list[dict]:
        from ..localai import models

        where, args = ("AND dataset_id = ?", (dataset_id,)) if dataset_id else ("", ())
        rows = self.db.q("SELECT model_a, model_b, label_a, label_b, winner FROM ft_duels WHERE status = 'entschieden' "
                         f"{where} ORDER BY decided_at, id", args)
        labels: dict[str, str] = {}
        for row in rows:
            labels.update({row["model_a"]: row["label_a"], row["model_b"]: row["label_b"]})
        known = models.all_models(self.core)
        out = []
        for name, stat in elo(rows).items():
            out.append({"model": name, "label": models.display(self.core, name) if name in known else labels[name],
                        **stat, "elo": round(stat["elo"]),
                        "win_rate": round(100 * (stat["wins"] + stat["ties"] / 2) / stat["games"])})
        return sorted(out, key=lambda r: (-r["elo"], -r["games"], r["label"]))

    async def overview(self, user: dict) -> dict:
        return {"models": await self.models(), "ranking": self.ranking(), "history": self.history(user, 12),
                "current": self.current(user),
                "pairs": self.db.val("SELECT count(*) FROM ft_duels WHERE user_id = ? AND example_id IS NOT NULL",
                                     (user["id"],)),
                "datasets": [{"id": d["id"], "name": d["name"], "approved": d["approved"], "tests": d["tests"]}
                             for d in self.ft.datasets(user)]}

    # --- Pick ---------------------------------------------------------------------------------------------------------
    def decide(self, user: dict, duel_id: str, pick: str, better: str = "") -> dict:
        self.ft.require(user)
        pick = {"unentschieden": "gleich", "keine": "beide_schlecht"}.get((pick or "").strip().lower(),
                                                                          (pick or "").strip().lower())
        if pick not in PICKS:
            raise ArenaError("Die Wahl ist „a“, „b“, „gleich“ oder „beide_schlecht“.")
        row = self._row(user, duel_id)
        if row["status"] == "entschieden":
            raise ArenaError("Diese Runde ist schon entschieden. „Zurücknehmen“ macht die Wahl rückgängig.")
        if row["status"] != "offen":
            raise ArenaError("Diese Runde hat noch keine zwei Antworten.")
        better = ds.clean_text(better or "")[:MAX_ANSWER]
        if better and pick != "beide_schlecht":
            raise ArenaError("Eine bessere Antwort gibt es nur zu „beide schlecht“.")
        example_id, attached = self._train(user, row, pick, better)
        self.db.x("UPDATE ft_duels SET status = 'entschieden', winner = ?, better = ?, example_id = ?, attached = ?, "
                  "decided_at = ? WHERE id = ?", (pick, better, example_id, int(attached), now(), duel_id))
        self.core.audit("arena_pick", f"{row['label_a']} – {row['label_b']}: {pick}", user)
        return self.get(user, duel_id)

    def _train(self, user: dict, row: dict, pick: str, better: str) -> tuple[int | None, bool]:
        """Turn the pick into a preference pair. Returns (example, attached to an existing one?)."""
        if row["source"] == "test":
            return None, False  # test questions never go into the training
        worse = {"a": row["answer_b"], "b": row["answer_a"]}.get(pick, "")
        good = {"a": row["answer_a"], "b": row["answer_b"]}.get(pick, "")
        if pick == "beide_schlecht" and better:
            good, worse = better, max(row["answer_a"], row["answer_b"], key=len)
        if row["source"] == "training":
            # The dataset already holds the right answer: only the turned-down one is new. Both being bad is a pair too.
            worse = worse or (max(row["answer_a"], row["answer_b"], key=len) if pick == "beide_schlecht" else "")
            example = self.db.one("SELECT id, response, extra FROM ft_examples WHERE dataset_id = ? AND prompt = ? AND "
                                  "split = '' ORDER BY id LIMIT 1", (row["dataset_id"], row["question"]))
            if example:
                if not worse or ds.rejected_answer(example["extra"]) or worse.strip() == example["response"].strip():
                    return None, False
                extra = {**ds.extra_dict(example["extra"]), "abgelehnt": worse, "abgelehnt_art": ORIGIN}
                self.ft.versions.before_edit(row["dataset_id"])
                self.db.x("UPDATE ft_examples SET extra = ? WHERE id = ?",
                          (json.dumps(extra, ensure_ascii=False), example["id"]))
                return example["id"], True
        if not good or not worse or good.strip() == worse.strip():
            return None, False
        dataset_id = row["dataset_id"] or self._own_dataset(user)
        self.ft.add_examples(user, dataset_id, [{"prompt": row["question"], "response": good, "source": "Modell-Arena",
                                                 "extra": {"abgelehnt": worse, "abgelehnt_art": ORIGIN}}], origin=ORIGIN)
        return self.db.val("SELECT max(id) FROM ft_examples WHERE dataset_id = ? AND origin = ?",
                           (dataset_id, ORIGIN)), False

    def _own_dataset(self, user: dict) -> str:
        row = self.db.one("SELECT id FROM ft_datasets WHERE name = ? AND created_by = ? ORDER BY created_at LIMIT 1",
                          (DATASET_NAME, user["id"]))
        if row:
            return row["id"]
        return self.ft.create_dataset(user, DATASET_NAME, kind="frei", sensitive=True, system_prompt="",
                                      description="Im Blindvergleich gewählte Antworten lokaler Modelle – die "
                                                  "unterlegene steht als Gegenbeispiel fürs Präferenztraining dabei.")["id"]

    def undo(self, user: dict, duel_id: str) -> dict:
        """Take a pick back: the example (or the attached rejected answer) goes away, the round is open again."""
        self.ft.require(user)
        row = self._row(user, duel_id)
        if row["status"] != "entschieden":
            raise ArenaError("Diese Runde ist noch nicht entschieden.")
        self._remove_example(row)
        self.db.x("UPDATE ft_duels SET status = 'offen', winner = '', better = '', example_id = NULL, attached = 0, "
                  "decided_at = NULL WHERE id = ?", (duel_id,))
        return self.get(user, duel_id)

    def _remove_example(self, row: dict) -> None:
        if not row["example_id"]:
            return
        dataset_id = self.db.val("SELECT dataset_id FROM ft_examples WHERE id = ?", (row["example_id"],))
        if dataset_id:
            self.ft.versions.before_edit(dataset_id)
        if not row["attached"]:
            self.db.x("DELETE FROM ft_examples WHERE id = ? AND origin = ?", (row["example_id"], ORIGIN))
            return
        example = self.db.one("SELECT extra FROM ft_examples WHERE id = ?", (row["example_id"],))
        if example:
            extra = ds.extra_dict(example["extra"])
            extra.pop("abgelehnt", None)
            extra.pop("abgelehnt_art", None)
            self.db.x("UPDATE ft_examples SET extra = ? WHERE id = ?",
                      (json.dumps(extra, ensure_ascii=False) if extra else "", row["example_id"]))

    def discard(self, user: dict, duel_id: str) -> None:
        """Drop a round without a pick (question was no good, answers take too long)."""
        self.ft.require(user)
        row = self._row(user, duel_id)
        if row["status"] == "entschieden":
            raise ArenaError("Eine entschiedene Runde bleibt in der Rangliste – die Wahl lässt sich zurücknehmen.")
        task = self._tasks.pop(duel_id, None)
        if task:
            task.cancel()
        self.db.x("DELETE FROM ft_duels WHERE id = ?", (duel_id,))

    def real_pairs(self, dataset_id: str) -> int:
        """Training examples whose rejected answer came from a person (arena, chat feedback) – for the autopilot log."""
        return sum(1 for r in self.db.q("SELECT extra FROM ft_examples WHERE dataset_id = ? AND approved = 1 AND "
                                        "split = '' AND extra LIKE '%\"abgelehnt\"%'", (dataset_id,))
                   if ds.rejected_answer(r["extra"]))

    def rename(self, old: str, new: str) -> None:
        """A model got a new Ollama name: its rounds stay its own."""
        for side in ("a", "b"):
            self.db.x(f"UPDATE ft_duels SET model_{side} = ? WHERE model_{side} = ?", (new, old))


def running(core: Any, user: dict) -> list[dict]:
    """For /status and the control room (``progress.register``)."""
    ft = core.finetune
    if ft is None or not ft.allowed(user):
        return []
    duel = ft.arena.current(user)
    if not duel:
        return []
    return [{"titel": f"Modell-Arena: {duel['question'][:60]}",
             "prozent": 50.0 * duel["answered"] if duel["status"] == "laeuft" else 100.0,
             "stand": "zwei Modelle antworten" if duel["status"] == "laeuft" else "wartet auf Ihre Wahl",
             "link": "#/feintuning/arena"}]
