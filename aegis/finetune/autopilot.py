"""Autopilot fürs Feintuning (seit 0.55): Ægis trainiert ein Modell von selbst so gut, wie es mit den Daten geht.

Ein Lauf geht diese Stufen durch und schreibt jede Entscheidung mit Begründung ins Protokoll:

1. **Daten** – aufbereiten, Doppeltes löschen, Geheimnisse sperren, Testfragen beiseitelegen (die nie trainiert
   werden – nur so ist die Bewertung ehrlich), kleine Datensätze erweitern (ohne KI oder mit lokalem Modell).
2. **Modell** – das beste Basismodell für die Rechner, schon heruntergeladene zuerst, mit Werkzeugen, wenn der
   Datensatz Werkzeug-Abläufe hat.
3. **Suche** – Probeläufe mit Lernrate, Rang und Länge, die ein statistisches Modell nach jedem Ergebnis neu vorschlägt
   (``suche.py``, seit T18), innerhalb eines Zeitbudgets. Mac und PC rechnen parallel, wenn beide frei sind.
4. **Haupttraining** – mit den Einstellungen des Gewinners; war der schon so lang, wird er übernommen.
5. **Schwächen** – Testfragen, die noch danebengehen, zeigen die Themen; die passenden *Trainings*beispiele werden
   verstärkt nachtrainiert. Die Testfragen selbst kommen nie ins Training.
6. **Präferenzen** – Präferenztraining (DPO) auf dem besten Stand: eigene Fehler des Modells und verfälschte
   Antworten als Gegenbeispiele.
7. **Auswahl** – der beste Stand (nach Bewertung, nicht nach dem letzten) kommt in den Lokal-Modus.

Ein Schritt, der nicht besser macht, wird verworfen. Probeläufe kommen nie in Ollama. Den Lauf treibt genau ein
Gerät voran (``driver``); meldet es sich 10 Minuten nicht, übernimmt ein anderes (die Tabelle wird abgeglichen).
"""
from __future__ import annotations

import asyncio
import json
import logging
import math
import random
import re
import secrets
import zlib
from typing import Any

from ..db import now
from ..jsonsafe import dumps as safe_dumps
from . import catalog, suche

log = logging.getLogger("aegis.finetune.autopilot")

STAGES = ["daten", "modell", "suche", "haupt", "schwach", "praeferenz", "auswahl"]
STAGE_LABELS = {"daten": "Daten prüfen", "modell": "Basismodell wählen", "suche": "Einstellungen suchen",
                "haupt": "Haupttraining", "schwach": "Schwächen nachtrainieren", "praeferenz": "Präferenztraining",
                "auswahl": "Bestes Modell bereitstellen", "fertig": "Fertig"}
STATUS_LABELS = {"laeuft": "Läuft", "fertig": "Fertig", "fehler": "Fehler", "abgebrochen": "Abgebrochen"}
GOALS = {"ausgewogen": "Ausgewogen", "gruendlich": "Gründlich", "intensiv": "Maximal"}
SEARCH_TRIALS = {"ausgewogen": 8, "gruendlich": 12, "intensiv": 16}  # at most (roadmap T18)
SEARCH_OVER = {"genug": "genug Probeläufe", "gescheitert": "die ersten Probeläufe sind alle gescheitert", "zeit": "die Zeit für die Suche ist aufgebraucht",
               "kaum": "weitere Probeläufe versprechen kaum noch Punkte"}
SEARCH_SHARE = 0.28       # of a time limit
SEARCH_LEAST = 30 * 60    # seconds; small datasets may search a little longer than they train
TAKEOVER = 600            # so lange darf das treibende Gerät schweigen, bevor ein anderes übernimmt
SEARCH_MIN_EXAMPLES = 40  # darunter lohnt keine Suche: zu wenige Testfragen, um Unterschiede zu sehen
WEAK_SCORE = 60           # Testfrage unter so vielen Punkten = Schwäche
AUGMENT_BELOW = 150       # darunter erweitert der Autopilot den Datensatz einmal
DONE = ("fertig", "fehler", "abgebrochen")
WORD = re.compile(r"[\wäöüß]{4,}")


class AutopilotError(Exception):
    pass


def _words(text: str) -> set[str]:
    return {w for w in WORD.findall((text or "").lower())}


def similar_examples(weak: list[dict], rows: list[dict], per_item: int = 5, limit: int = 40) -> list[int]:
    """IDs der Trainingsbeispiele, die thematisch zu den verfehlten Testfragen passen (gemeinsame Inhaltswörter von
    Frage und Musterantwort). Die Testfragen selbst bleiben draußen."""
    pool = [(r["id"], _words(r["prompt"] + " " + r["response"])) for r in rows if r.get("id") is not None]
    chosen: list[int] = []
    for item in weak:
        want = _words(item.get("prompt", "") + " " + item.get("expected", ""))
        if not want:
            continue
        scored = sorted(((len(want & words) / (len(want) ** 0.5 * max(1, len(words)) ** 0.5), ex_id)
                         for ex_id, words in pool if want & words), reverse=True)
        for score, ex_id in scored[:per_item]:
            if score >= 0.15 and ex_id not in chosen:
                chosen.append(ex_id)
    return chosen[:limit]


def score_of(job: dict) -> float | None:
    """Bewertung eines fertigen Trainings, 0–100 (Testfragen, bei Werkzeug-Abläufen anteilig die Werkzeug-Bewertung).
    ``None`` ohne Bewertung – dann vergleicht der Autopilot den Prüfverlust."""
    result = job.get("result") or {}
    ev, tools = result.get("eval") or {}, result.get("tool_eval") or {}
    if not ev.get("count") and not tools.get("count"):
        return None
    if ev.get("count") and tools.get("count"):
        return round(0.7 * float(ev.get("after") or 0) + 0.3 * float(tools.get("after") or 0), 1)
    return float((ev if ev.get("count") else tools).get("after") or 0)


def loss_of(job: dict) -> float | None:
    result, progress = job.get("result") or {}, job.get("progress") or {}
    value = result.get("best_loss") or progress.get("val_loss")
    return float(value) if isinstance(value, (int, float)) else None


def better(a: dict, b: dict | None) -> bool:
    """Ist Training ``a`` besser als ``b``? Bewertung zuerst, sonst Prüfverlust (nur gleichartige vergleichen)."""
    if b is None:
        return True
    sa, sb = score_of(a), score_of(b)
    if sa is not None and sb is not None:
        return sa > sb
    la, lb = loss_of(a), loss_of(b)
    return la is not None and lb is not None and la < lb


class Autopilot:
    def __init__(self, service: Any):
        self.ft = service
        self._tasks: dict[str, asyncio.Task] = {}

    @property
    def db(self):
        return self.ft.db

    # --- Ein- und Ausgabe -------------------------------------------------------------------------------------------
    def _out(self, row: dict) -> dict:
        state = json.loads(row["state"] or "{}")
        log_items = json.loads(row["log"] or "[]")
        stage = row["stage"]
        jobs = []
        for job_id in state.get("jobs") or []:
            try:
                job = self.ft.job(job_id)
            except Exception:  # noqa: BLE001 – inzwischen gelöscht
                continue
            jobs.append({"id": job["id"], "name": job["name"], "status": job["status"],
                         "status_label": job["status_label"], "stage": job["params"].get("stage", ""),
                         "variant": job["params"].get("variant", ""), "score": score_of(job), "loss": loss_of(job),
                         "device_name": job.get("device_name", ""), "phase_label": job.get("phase_label", ""),
                         "percent": _percent(job), "objective": job["params"].get("objective", "sft"),
                         "learning_rate": job["params"].get("learning_rate"),
                         "best": job["id"] == (state.get("best") or {}).get("job_id")})
        index = STAGES.index(stage) if stage in STAGES else len(STAGES)
        timeline = [{"key": s, "label": STAGE_LABELS[s],
                     "state": ("fertig" if i < index or row["status"] == "fertig" else
                               "aktiv" if i == index and row["status"] == "laeuft" else
                               "fehler" if i == index and row["status"] == "fehler" else "offen"),
                     "skipped": s in (state.get("skipped") or {}), "note": (state.get("skipped") or {}).get(s, "")}
                    for i, s in enumerate(STAGES)]
        done = sum(1 for t in timeline if t["state"] == "fertig")
        return {"id": row["id"], "dataset_id": row["dataset_id"], "name": row["name"], "status": row["status"],
                "status_label": STATUS_LABELS.get(row["status"], row["status"]), "stage": stage,
                "stage_label": STAGE_LABELS.get(stage, stage), "error": row["error"], "goal": state.get("goal"),
                "goal_label": GOALS.get(state.get("goal", ""), ""), "base_key": state.get("base_key", ""),
                "base_label": catalog.BY_KEY[state["base_key"]].label if state.get("base_key") in catalog.BY_KEY else "",
                "minutes": state.get("minutes", 0), "best": state.get("best"), "baseline": state.get("baseline"),
                "timeline": timeline, "log": log_items, "jobs": jobs, "created_at": row["created_at"],
                "updated_at": row["updated_at"], "finished_at": row["finished_at"],
                "percent": round(100 * done / len(STAGES)) if row["status"] != "fertig" else 100,
                "model_name": state.get("model_name", ""), "lr": state.get("lr"), "search": self._search_out(state, jobs)}

    @staticmethod
    def _search_out(state: dict, jobs: list[dict]) -> dict | None:
        """The search for the page: every trial with its settings, plus what each setting is worth."""
        search, by_id = state.get("suche"), {j["id"]: j for j in jobs}
        if not search:
            return None
        trials = [{"job": t["job"], "learning_rate": search["lr"] * t["factor"], "rank": t["rank"], "repeats": round(search["repeats"] * t["length"], 1),
                   "iters": round(search["iters"] * t["length"]), "cut": bool(t.get("cut")), "won": t["job"] == search.get("won"),
                   **{k: by_id[t["job"]][k] for k in ("status", "status_label", "score", "loss", "percent", "device_name")}}
                  for t in search["trials"] if t["job"] in by_id]
        return {"trials": trials, "max": search["max"], "budget": search["budget"], "spent": search.get("spent"), "ranks": search["ranks"],
                "low": search["lr"] * suche.FACTORS[0], "high": search["lr"] * suche.FACTORS[1], "planned": search["lr"],
                "influence": search.get("influence"), "over": search.get("over", "")}

    def runs(self, user: dict | None = None, dataset_id: str = "") -> list[dict]:
        sql, args = "SELECT * FROM ft_autopilot", []
        if dataset_id:
            sql, args = sql + " WHERE dataset_id = ?", [dataset_id]
        return [self._out(r) for r in self.db.q(sql + " ORDER BY created_at DESC LIMIT 50", tuple(args))]

    def get(self, run_id: str) -> dict:
        row = self.db.one("SELECT * FROM ft_autopilot WHERE id = ?", (run_id,))
        if not row:
            raise AutopilotError("Autopilot-Lauf nicht gefunden.")
        return self._out(row)

    def _row(self, run_id: str) -> tuple[dict, dict, list]:
        row = self.db.one("SELECT * FROM ft_autopilot WHERE id = ?", (run_id,))
        if not row:
            raise AutopilotError("Autopilot-Lauf nicht gefunden.")
        return dict(row), json.loads(row["state"] or "{}"), json.loads(row["log"] or "[]")

    def _save(self, run_id: str, state: dict | None = None, log_items: list | None = None, **fields: Any) -> None:
        fields["updated_at"] = now()
        fields["beat"] = now()
        if state is not None:
            fields["state"] = safe_dumps(state)
        if log_items is not None:
            fields["log"] = safe_dumps(log_items[-200:])
        cols = ", ".join(f"{k} = ?" for k in fields)
        self.db.x(f"UPDATE ft_autopilot SET {cols} WHERE id = ?", (*fields.values(), run_id))

    @staticmethod
    def _note(log_items: list, stage: str, text: str, kind: str = "info") -> None:
        log_items.append({"at": now(), "stage": stage, "text": text, "kind": kind})

    # --- Starten, Abbrechen -----------------------------------------------------------------------------------------
    def start(self, user: dict, dataset_id: str, base_key: str = "", goal: str = "ausgewogen", minutes: int = 0,
              name: str = "", preference: bool = True, search: bool = True) -> dict:
        self.ft.require(user)
        current = self.ft.dataset(dataset_id)
        if goal not in GOALS:
            raise AutopilotError(f"Unbekanntes Ziel: {goal} (erlaubt: {', '.join(GOALS)}).")
        if base_key and base_key not in catalog.BY_KEY:
            raise AutopilotError(f"Unbekanntes Basismodell: {base_key}")
        busy = self.db.one("SELECT id FROM ft_autopilot WHERE dataset_id = ? AND status = 'laeuft'", (current["id"],))
        if busy:
            return self.get(busy["id"])  # derselbe Datensatz läuft schon: diesen Lauf zeigen statt einen zweiten
        if current.get("clicks"):
            raise AutopilotError("Klick-Datensätze trainieren ohne Autopiloten: Der Autopilot sucht mit Textfragen nach "
                                 "Schwächen. Bitte „Training starten“ mit Qwen3-VL wählen.")
        if current.get("generating"):
            raise AutopilotError("Für diesen Datensatz entstehen gerade Beispiele – den Autopiloten bitte danach starten.")
        run_id = secrets.token_hex(6)
        state = {"goal": goal, "base_key": base_key, "minutes": max(0, min(int(minutes or 0), 24 * 60)),
                 "jobs": [], "skipped": {}, "preference": bool(preference), "search": bool(search),
                 "user_id": user["id"]}
        entry = [{"at": now(), "stage": "daten", "kind": "start",
                  "text": f"Autopilot gestartet: Ziel „{GOALS[goal]}“"
                          + (f", höchstens {_duration(state['minutes'] * 60)}" if state["minutes"] else "")
                          + (f", Basismodell {catalog.BY_KEY[base_key].label}" if base_key else ", Basismodell wählt Ægis")
                          + "."}]
        self.db.x("INSERT INTO ft_autopilot(id, dataset_id, name, status, stage, state, log, error, driver, beat, "
                  "created_by, created_at, updated_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",
                  (run_id, current["id"], (name or current["name"]).strip()[:80], "laeuft", "daten", safe_dumps(state),
                   safe_dumps(entry), "", self.ft.node(), now(), user["id"], now(), now()))
        self.ft.core.audit("finetune_autopilot", f"{current['name']} ({GOALS[goal]})", user)
        return self.get(run_id)

    def stop(self, user: dict, run_id: str) -> dict:
        self.ft.require(user)
        row, state, log_items = self._row(run_id)
        if row["status"] != "laeuft":
            return self.get(run_id)
        for job_id in state.get("jobs") or []:
            try:
                job = self.ft.job(job_id)
                if job["status"] in ("wartet", "laeuft"):
                    self.ft.cancel(user, job_id)
            except Exception:  # noqa: BLE001
                pass
        task = self._tasks.pop(run_id, None)
        if task:
            task.cancel()
        self._note(log_items, row["stage"], "Abgebrochen – laufende Trainings des Autopiloten wurden beendet.", "stopp")
        self._save(run_id, state, log_items, status="abgebrochen", finished_at=now())
        return self.get(run_id)

    def delete(self, user: dict, run_id: str) -> None:
        self.ft.require(user)
        row, _, _ = self._row(run_id)
        if row["status"] == "laeuft":
            self.stop(user, run_id)
        self.db.x("DELETE FROM ft_autopilot WHERE id = ?", (run_id,))

    # --- Voranbringen (aus dem Takt des Feintunings, alle 5 s) -----------------------------------------------------
    async def tick(self) -> None:
        for row in self.db.q("SELECT * FROM ft_autopilot WHERE status = 'laeuft'"):
            mine = row["driver"] == self.ft.node()
            if not mine and now() - float(row["beat"] or 0) < TAKEOVER:
                continue  # ein anderes Gerät treibt diesen Lauf
            if not mine:
                log.info("Autopilot %s: übernimmt von %s", row["id"], row["driver"])
                self.db.x("UPDATE ft_autopilot SET driver = ?, beat = ? WHERE id = ?", (self.ft.node(), now(), row["id"]))
            task = self._tasks.get(row["id"])
            if task and not task.done():
                self.db.x("UPDATE ft_autopilot SET beat = ? WHERE id = ?", (now(), row["id"]))
                continue
            try:
                await self.step(row["id"])
            except Exception as exc:  # noqa: BLE001 – ein Fehler beendet den Lauf mit verständlicher Meldung
                log.warning("Autopilot %s: %s", row["id"], exc)
                self._fail(row["id"], str(exc))

    def _fail(self, run_id: str, error: str) -> None:
        try:
            row, state, log_items = self._row(run_id)
        except AutopilotError:
            return
        self._note(log_items, row["stage"], f"Abgebrochen mit Fehler: {error[:300]}", "fehler")
        self._save(run_id, state, log_items, status="fehler", error=error[:500], finished_at=now())
        self._notify(row, f"Autopilot „{row['name']}“ ist fehlgeschlagen: {error[:120]}")

    def _user(self, state: dict, row: dict) -> dict:
        user = self.db.one("SELECT * FROM users WHERE id = ?", (state.get("user_id") or row["created_by"],))
        if not user:
            raise AutopilotError("Der Nutzer, der den Autopiloten gestartet hat, existiert nicht mehr.")
        return dict(user)

    async def step(self, run_id: str) -> None:
        """Genau einen Schritt weiter: Stufe ausführen bzw. prüfen, ob ihre Trainings fertig sind."""
        row, state, log_items = self._row(run_id)
        if row["status"] != "laeuft":
            return
        stage = row["stage"]
        handler = getattr(self, f"_stage_{stage}")
        next_stage = await handler(row, state, log_items)
        row2 = self.db.one("SELECT status FROM ft_autopilot WHERE id = ?", (run_id,))
        if not row2 or row2["status"] != "laeuft":
            return  # inzwischen abgebrochen
        if next_stage and next_stage != stage:
            state.pop("waiting", None)
            if next_stage == "fertig":
                self._save(run_id, state, log_items, stage="fertig", status="fertig", finished_at=now())
                return
            self._save(run_id, state, log_items, stage=next_stage)
        else:
            self._save(run_id, state, log_items)

    def _skip(self, state: dict, log_items: list, stage: str, why: str) -> None:
        state.setdefault("skipped", {})[stage] = why
        self._note(log_items, stage, f"{STAGE_LABELS[stage]} übersprungen: {why}", "skip")

    def _wait(self, state: dict) -> tuple[list[dict], bool]:
        """Trainings, auf die die aktuelle Stufe wartet – und ob alle fertig (oder gescheitert) sind."""
        jobs = []
        for job_id in state.get("waiting") or []:
            try:
                jobs.append(self.ft.job(job_id))
            except Exception:  # noqa: BLE001 – gelöscht: zählt als gescheitert
                jobs.append({"id": job_id, "status": "fehler", "error": "gelöscht", "params": {}, "result": {}})
        return jobs, all(j["status"] in DONE or j["status"] == "unterbrochen" for j in jobs)

    def _create(self, user: dict, row: dict, state: dict, stage: str, name: str, overrides: dict,
                parent_id: str = "", variant: str = "", focus: list[int] | None = None) -> dict:
        internal = {"no_deploy": True, "autopilot": row["id"], "stage": stage}
        if focus:
            internal["focus_ids"] = focus
        job = self.ft.create_job(user, row["dataset_id"], state["base_key"], state["goal"], name, overrides,
                                 method=state.get("method", "lora"), parent_id=parent_id,
                                 group_id=state.get("group", "") if stage == "suche" else "", variant=variant,
                                 internal=internal)
        state.setdefault("jobs", []).append(job["id"])
        state.setdefault("waiting", []).append(job["id"])
        return job

    def _budget(self, state: dict, share: float) -> dict:
        """Mit Zeitlimit: Anteil der Gesamtzeit als Wunschdauer für ein Training (Ægis rechnet die Schritte aus)."""
        if not state.get("minutes"):
            return {}
        return {"minutes": max(3, int(state["minutes"] * share))}

    # --- Stufen ----------------------------------------------------------------------------------------------------
    async def _stage_daten(self, row: dict, state: dict, log_items: list) -> str:
        if state.get("augmenting"):
            task = self._tasks.get(row["id"])
            if task and not task.done():
                return "daten"
            state.pop("augmenting", None)
            if task and not task.cancelled():
                exc = task.exception()
                if exc:
                    self._note(log_items, "daten", f"Erweitern ging nicht ({exc}) – es geht mit den vorhandenen "
                                                   "Beispielen weiter.", "warnung")
                else:
                    self._note(log_items, "daten", f"Datensatz erweitert: {task.result().get('added', 0)} neue "
                                                   "Beispiele (Umformulierungen und Abgrenzungen).", "daten")
            self._tasks.pop(row["id"], None)
            return "modell"
        user = self._user(state, row)
        dataset_id = row["dataset_id"]
        prepared = self.ft.prepare_dataset(user, dataset_id)
        if prepared.get("summary"):
            self._note(log_items, "daten", f"Aufbereitet: {prepared['summary']}.", "daten")
        quality = self.ft.quality(dataset_id)
        fixable = [i["kind"] for i in quality.get("issues", []) if i["kind"] in ("doppelt", "geheimnis", "leck", "fastgleich", "format")
                   and i.get("ids")]
        if fixable:
            fixed = self.ft.fix_quality(user, dataset_id, fixable)["changed"]
            what = {"doppelt": "doppelte gelöscht", "geheimnis": "mit Geheimnissen gesperrt",
                    "leck": "gesperrt, weil sie Testfragen verraten", "fastgleich": "fast identische gesperrt",
                    "format": "mit Formatfehlern gesperrt"}
            parts = [f"{n} {what[k]}" for k, n in fixed.items() if n]
            if parts:
                self._note(log_items, "daten", "Qualität: " + ", ".join(parts) + ".", "daten")
        score = quality.get("score")
        if isinstance(score, (int, float)):
            self._note(log_items, "daten", f"Qualitätsnote des Datensatzes: {score:.0f} von 100.", "info")
        rows = [dict(r) for r in self.db.q("SELECT id, prompt, response, extra FROM ft_examples WHERE dataset_id = ? "
                                           "AND approved = 1 AND split = '' ORDER BY id", (dataset_id,))]
        tests = self.db.val("SELECT count(*) FROM ft_examples WHERE dataset_id = ? AND approved = 1 AND split = 'test'",
                            (dataset_id,))
        if len(rows) < self.ft.min_examples:
            raise AutopilotError(f"Für den Autopiloten braucht es mindestens {self.ft.min_examples} freigegebene "
                                 f"Beispiele (jetzt {len(rows)}).")
        simple = [r for r in rows if not r["extra"]]
        if tests < 3 and len(rows) >= 30 and len(simple) >= 20:
            want = max(3, min(12, round(len(rows) * 0.1)))
            picked = random.Random(row["id"]).sample(simple, min(want, len(simple)))
            with self.ft.versions.change(dataset_id, "autopilot", user=user):
                self.db.many("UPDATE ft_examples SET split = 'test' WHERE id = ?", [(r["id"],) for r in picked])
                leaked = self.ft.fix_quality(user, dataset_id, ["leck"])["changed"].get("leck", 0)
            state["marked_tests"] = [r["id"] for r in picked]
            if leaked:
                self._note(log_items, "daten", f"{leaked} Trainingsbeispiele gesperrt, die fast gleich wie eine der neuen "
                                               "Testfragen sind.", "daten")
            self._note(log_items, "daten", f"{len(picked)} Beispiele als Testfragen beiseitegelegt – sie werden nie "
                                           "trainiert, nur zum ehrlichen Bewerten benutzt.", "entscheidung")
        elif tests >= 3:
            self._note(log_items, "daten", f"{tests} Testfragen vorhanden – an ihnen wird jeder Schritt bewertet.", "info")
        else:
            self._note(log_items, "daten", "Zu wenige Beispiele für eigene Testfragen – bewertet wird am Prüfverlust.",
                       "warnung")
        current = self.ft.dataset(dataset_id)
        grown = self.db.val("SELECT count(*) FROM ft_examples WHERE dataset_id = ? AND origin IN ('umformuliert', "
                            "'abgrenzung')", (dataset_id,))
        n = len(rows) - len(state.get("marked_tests") or [])
        if n < AUGMENT_BELOW and not grown and current["kind"] != "osint":
            teacher = current["teacher"] or "ohne"
            local = not current["sensitive"] or self.ft._is_local_teacher(teacher)  # noqa: SLF001
            self._note(log_items, "daten", f"Nur {n} Trainingsbeispiele: Ægis erweitert den Datensatz einmal "
                       + ("(sensibel – nur ohne KI bzw. mit lokalem Modell)." if current["sensitive"] and not local
                          else "um Umformulierungen und Abgrenzungen."), "entscheidung")
            state["augmenting"] = True
            self._tasks[row["id"]] = asyncio.get_running_loop().create_task(self.ft.augment(user, dataset_id))
            return "daten"
        return "modell"

    async def _stage_modell(self, row: dict, state: dict, log_items: list) -> str:
        flows = self.db.val("SELECT count(*) FROM ft_examples WHERE dataset_id = ? AND approved = 1 AND extra != ''",
                            (row["dataset_id"],))
        if state.get("base_key"):
            model = catalog.BY_KEY[state["base_key"]]
            self._note(log_items, "modell", f"Basismodell vorgegeben: {model.label}.", "info")
        else:
            model, why = await self._choose_model(bool(flows))
            if not model:
                raise AutopilotError("Kein Basismodell passt auf die angeschlossenen Rechner.")
            state["base_key"] = model.key
            self._note(log_items, "modell", f"Basismodell: {model.label} – {why}.", "entscheidung")
        if flows and not catalog.supports_tools(model):
            self._note(log_items, "modell", f"{model.label} kennt keine Werkzeugaufrufe – die {flows} Abläufe werden "
                                            "übersprungen.", "warnung")
        state["method"] = "lora"  # wandert zwischen Mac und PC und lässt sich überall weitertrainieren
        plan = self.ft.plan(row["dataset_id"], state["base_key"], state["goal"], self._budget(state, 0.45))
        if plan["warning"]:
            raise AutopilotError(plan["warning"])
        state["plan"] = {"iters": plan["params"]["iters"], "lr": plan["params"]["learning_rate"],
                         "est": plan["est_seconds"], "n_train": plan["params"]["n_train"],
                         "n_test": plan["params"]["n_test"], "rank": plan["params"]["rank"],
                         "repeats": plan["params"]["repeats"], "fits_on": plan["params"]["fits_on"]}
        self._note(log_items, "modell", f"Geplant: {plan['params']['iters']} Schritte Haupttraining auf "
                                        f"{plan['plan_on']} (~{_duration(plan['est_seconds'])}).", "info")
        return "suche"

    async def _choose_model(self, tools: bool) -> tuple[Any, str]:
        candidates = self.ft.training_devices()
        hw = max((c[2] for c in candidates), key=lambda h: float(h.get("vram_gb") or 0), default=None) \
            or self.ft.planning_hardware()[0]
        installed = await self.ft.installed_models()
        good = [m for m in catalog.BASE_MODELS if not m.images and catalog.fit(m, hw)["level"] == "gut"
                and (catalog.supports_tools(m) or not tools)]
        brisk = [m for m in good if catalog.train_speed(m, hw) >= 40] or good[:2]
        if not brisk:
            return None, ""
        best = max(brisk, key=lambda m: (m.key in installed, m.adapter_ok, m.german, m.license == "Apache 2.0",
                                         m.params_b))
        bits = ["schon heruntergeladen" if best.key in installed else "passt gut auf den stärksten Rechner"]
        if tools:
            bits.append("kann Werkzeuge")
        if best.german:
            bits.append("gutes Deutsch")
        return best, ", ".join(bits)

    async def _stage_suche(self, row: dict, state: dict, log_items: list) -> str:
        """Bayesian search for learning rate, rank and length with a time budget (roadmap T18, ``suche.py``)."""
        search = state.get("suche")
        if not search:
            plan = state.get("plan") or {}
            reason = ""
            if not state.get("search", True):
                reason = "abgeschaltet"
            elif plan.get("n_train", 0) < SEARCH_MIN_EXAMPLES:
                reason = f"bei {plan.get('n_train', 0)} Trainingsbeispielen sind die Unterschiede nicht messbar"
            elif plan.get("n_test", 0) < 3 and not state.get("marked_tests"):
                reason = "ohne Testfragen lässt sich der Gewinner nicht ehrlich bestimmen"
            if reason:
                state["lr"] = plan.get("lr")
                self._skip(state, log_items, "suche", reason)
                return "haupt"
            search = state["suche"] = self._search_space(row, state)
            state["group"] = secrets.token_hex(4)
            ranks = ", ".join(str(r) for r in search["ranks"])
            self._note(log_items, "suche", f"Suche gestartet: Lernrate {_lr(search['lr'] * suche.FACTORS[0])} bis "
                       f"{_lr(search['lr'] * suche.FACTORS[1])}, Rang {ranks}, bis {_times(search, search['longest'])}. Höchstens "
                       f"{search['max']} Probeläufe und {_duration(search['budget'])} Rechenzeit"
                       + (f", {search['workers']} Rechner gleichzeitig." if search["workers"] > 1 else "."), "entscheidung")
        jobs = {j["id"]: j for j in self._trial_jobs(search)}
        running = [j for j in jobs.values() if j["status"] not in DONE and j["status"] != "unterbrochen"]
        finished = [j for j in jobs.values() if j["status"] == "fertig"]
        for job in running:
            others = [((j.get("progress") or {}).get("val") or [], j["params"].get("iters") or 0) for j in finished]
            if suche.hopeless((job.get("progress") or {}).get("val") or [], job["params"].get("iters") or 0, others):
                self.ft.cancel(self._user(state, row), job["id"])
                trial = next(t for t in search["trials"] if t["job"] == job["id"])
                trial["cut"] = True
                self._note(log_items, "suche", f"{job['params'].get('variant', '')} vorzeitig beendet: Die Prüfkurve liegt klar "
                                               "hinter den anderen.", "verworfen")
                return "suche"
        trials = self._rate(search, jobs)
        told = search.setdefault("told", [])
        for trial in search["trials"]:
            if trial["job"] in told or trial["job"] in {j["id"] for j in running}:
                continue
            told.append(trial["job"])
            job = jobs[trial["job"]]
            if job["status"] == "fertig":
                self._note(log_items, "suche", f"Probelauf {search['trials'].index(trial) + 1}: {_settings(search, trial)} – "
                                               f"{_score_text(job)}.", "info")
            elif not trial.get("cut"):
                self._note(log_items, "suche", f"Probelauf {search['trials'].index(trial) + 1} gescheitert: "
                                               f"{job.get('error') or job['status']}", "warnung")
        engine = self._engine(row, search, trials)
        if not search.get("over"):
            while len(running) < search["workers"]:
                x, why = self._next_trial(search, engine, trials, len(finished))
                if why:
                    search["over"] = why
                    break
                number = len(search["trials"]) + 1
                trial = {**x, "job": ""}
                job = self._create(self._user(state, row), row, state, "suche", f"{row['name']} – Suche {number}",
                                   {"iters": max(20, round(search["iters"] * x["length"])), "rank": x["rank"],
                                    "learning_rate": search["lr"] * x["factor"], "patience": 0},
                                   variant=_settings(search, trial))
                trial["job"] = job["id"]
                search["trials"].append(trial)
                running.append(job)
                trials.append({"x": x, "y": None})
                engine = self._engine(row, search, trials)
        if running:
            return "suche"
        if not finished:
            raise AutopilotError("Alle Probeläufe sind gescheitert: " + "; ".join(
                f"{j.get('name', j['id'])}: {j.get('error') or j['status']}" for j in jobs.values())[:300])
        return self._decide(state, search, engine, jobs, log_items)

    def _search_space(self, row: dict, state: dict) -> dict:
        """What is tried, how long at most, and on how many computers at once."""
        plan = state.get("plan") or {}
        ranks, usable = [], [r for r in (8, 16, 32, 64) if plan["rank"] / 4 <= r <= plan["rank"] * 4]
        for rank in usable:
            if rank == plan["rank"] or not self.ft.plan(row["dataset_id"], state["base_key"], state["goal"], {"rank": rank})["warning"]:
                ranks.append(rank)
        est = max(30.0, float(plan.get("est") or 0))
        if state.get("minutes"):
            budget = state["minutes"] * 60 * SEARCH_SHARE
        else:  # without a time limit about as long as the main training, small datasets a little longer
            budget = max(est, SEARCH_LEAST)
        workers = max(1, min(3, len(plan.get("fits_on") or [])))
        longest = max(suche.SHORTEST, min(1.0, budget * workers / (4 * est)))  # room for at least four trials
        return {"lr": float(plan.get("lr") or 1e-5), "rank": plan["rank"], "ranks": sorted(set(ranks) | {plan["rank"]}), "iters": plan["iters"],
                "repeats": plan.get("repeats") or 0, "est": est, "longest": round(longest, 3), "budget": round(budget), "workers": workers,
                "max": SEARCH_TRIALS[state["goal"]], "tests": max(3, plan.get("n_test") or len(state.get("marked_tests") or [])), "trials": []}

    def _trial_jobs(self, search: dict) -> list[dict]:
        return self._wait({"waiting": [t["job"] for t in search["trials"]]})[0]

    @staticmethod
    def _rate(search: dict, jobs: dict[str, dict]) -> list[dict]:
        """The trials as the search sees them; failed and cut ones count as bad as the worst finished one, minus a little."""
        first = next((loss_of(j) for j in jobs.values() if j["status"] == "fertig" and loss_of(j)), None)
        out = []
        for trial in search["trials"]:
            job = jobs[trial["job"]]
            y = suche.value(score_of(job), loss_of(job), first) if job["status"] == "fertig" else None
            out.append({"x": {k: trial[k] for k in ("factor", "rank", "length")}, "y": y, "job": job["id"],
                        "dead": y is None and (job["status"] in DONE or job["status"] == "unterbrochen")})
        worst = min((t["y"] for t in out if t["y"] is not None), default=0.0)
        for t in out:
            if t["dead"]:
                t["y"], t["cut"] = worst - 2.0, True
        return out

    @staticmethod
    def _engine(row: dict, search: dict, trials: list[dict]) -> suche.Search:
        return suche.Search(search["ranks"], search["rank"], search["longest"], trials, search["tests"], zlib.crc32(row["id"].encode()) % 1000)

    def _next_trial(self, search: dict, engine: suche.Search, trials: list[dict], finished: int) -> tuple[dict, str]:
        """Next settings, or the reason why the search ends here."""
        if len(trials) >= search["max"]:
            return {}, "genug"
        if finished == 0 and sum(bool(t.get("dead")) for t in trials) >= suche.FIRST:
            return {}, "gescheitert"
        extra = self._overhead(search)
        x, gain = engine.suggest(lambda x: extra + search["est"] * x["length"])
        spent = self._spent(search)
        if finished >= suche.FIRST and spent + (extra + search["est"] * x["length"]) / search["workers"] > search["budget"]:
            return {}, "zeit"
        if finished >= suche.FIRST + 1 and gain < suche.ENOUGH:
            return {}, "kaum"
        return x, ""

    def _times_of(self, search: dict) -> list[tuple[float, float]]:
        """(seconds a finished trial took, seconds of training that were estimated for it)"""
        by_job = {t["job"]: t["length"] * search["est"] for t in search["trials"]}
        out = []
        for job in self._trial_jobs(search):
            start, end = float(job.get("started_at") or 0), float(job.get("finished_at") or 0)
            if start:
                out.append((max(0.0, (end or now()) - start), by_job[job["id"]]))
        return out

    def _overhead(self, search: dict) -> float:
        """Loading the model and answering the test questions; measured as soon as there are finished trials."""
        times = [took - trained for took, trained in self._times_of(search)]
        return max(0.0, sum(times) / len(times)) if times else 180.0

    def _spent(self, search: dict) -> float:
        return sum(took for took, _ in self._times_of(search)) / search["workers"]

    def _decide(self, state: dict, search: dict, engine: suche.Search, jobs: dict[str, dict], log_items: list) -> str:
        won = engine.winner()
        job, x = jobs[won["job"]], won["x"]
        search["spent"], search["won"] = round(self._spent(search)), job["id"]
        search["influence"] = engine.influence(x)
        # shorter was clearly better: keep that length; otherwise the full one (the best checkpoint counts anyway)
        whole = x["length"] > 0.7 * search["longest"] or search["influence"]["length"] < 2 * suche.SAME
        target = search["iters"] if whole else max(20, round(search["iters"] * x["length"]))
        state["lr"], state["rank"], state["iters"] = float(job["params"]["learning_rate"]), x["rank"], target
        state["baseline"] = (job["result"].get("eval") or {}).get("before")
        points = {"factor": "Lernrate", "rank": "Rang", "length": "Länge"}
        ranking = ", ".join(f"{points[k]} {_de(v)}" for k, v in sorted(search["influence"].items(), key=lambda i: -i[1]))
        self._note(log_items, "suche", f"Suche beendet nach {len(search['trials'])} Probeläufen: {SEARCH_OVER.get(search.get('over', ''), 'fertig')}. "
                                       f"So viele Punkte machen die Einstellungen aus: {ranking}.", "info")
        self._note(log_items, "suche", f"Gewinner: {job['params'].get('variant', '')} ({_score_text(job)}).", "entscheidung")
        if job["params"]["iters"] >= 0.95 * target:  # it already is the main training
            state["best"] = {"job_id": job["id"], "score": score_of(job), "loss": loss_of(job), "stage": "suche"}
            self._skip(state, log_items, "haupt", "der beste Probelauf war schon genauso lang und wird übernommen")
            return "schwach"
        return "haupt"

    async def _stage_haupt(self, row: dict, state: dict, log_items: list) -> str:
        if not state.get("waiting"):
            user = self._user(state, row)
            overrides = {"learning_rate": state.get("lr") or (state.get("plan") or {}).get("lr"), "rank": state.get("rank"),
                         **({"iters": state["iters"]} if state.get("iters") else self._budget(state, 0.45))}
            job = self._create(user, row, state, "haupt", f"{row['name']} – Haupttraining",
                               {k: v for k, v in overrides.items() if v})
            self._note(log_items, "haupt", f"Haupttraining gestartet ({job['params']['iters']} Schritte, Lernrate "
                                           f"{_lr(job['params']['learning_rate'])}, Rang {job['params']['rank']}).", "entscheidung")
            return "haupt"
        jobs, done = self._wait(state)
        if not done:
            return "haupt"
        job = jobs[0]
        if job["status"] != "fertig":
            raise AutopilotError(f"Das Haupttraining ist gescheitert: {job.get('error') or job['status']}")
        state["best"] = {"job_id": job["id"], "score": score_of(job), "loss": loss_of(job), "stage": "haupt"}
        if state.get("baseline") is None:
            state["baseline"] = (job["result"].get("eval") or {}).get("before")
        self._note(log_items, "haupt", f"Haupttraining fertig: {_score_text(job)}"
                   + (f" (Basismodell vorher {state['baseline']})" if state.get("baseline") is not None else "")
                   + ".", "ergebnis")
        return "schwach"

    async def _stage_schwach(self, row: dict, state: dict, log_items: list) -> str:
        best = self.ft.job(state["best"]["job_id"])
        if not state.get("waiting"):
            compare = best["result"].get("compare") or []
            weak = [c for c in compare if isinstance(c.get("score_after"), (int, float)) and c["score_after"] < WEAK_SCORE]
            if not compare:
                self._skip(state, log_items, "schwach", "keine Testfragen-Bewertung vorhanden")
                return "praeferenz"
            if not weak:
                self._skip(state, log_items, "schwach", f"alle {len(compare)} Testfragen sitzen (≥ {WEAK_SCORE} Punkte)")
                return "praeferenz"
            rows = [dict(r) for r in self.db.q("SELECT id, prompt, response FROM ft_examples WHERE dataset_id = ? "
                                               "AND approved = 1 AND split = '' AND extra = ''", (row["dataset_id"],))]
            focus = similar_examples(weak, rows)
            if not focus:
                self._skip(state, log_items, "schwach", f"{len(weak)} Testfragen schwach, aber kein Trainingsbeispiel "
                                                        "behandelt diese Themen – hier helfen nur neue Beispiele")
                state["missing_topics"] = [w["prompt"][:120] for w in weak[:5]]
                return "praeferenz"
            user = self._user(state, row)
            iters = max(40, int(best["params"]["iters"] * 0.3))
            overrides = {"learning_rate": float(best["params"]["learning_rate"]) * 0.5, "iters": iters,
                         **self._budget(state, 0.12)}
            self._create(user, row, state, "schwach", f"{row['name']} – Schwächen", overrides, parent_id=best["id"],
                         focus=focus)
            topics = "; ".join(f"„{w['prompt'][:60]}“" for w in weak[:3])
            self._note(log_items, "schwach", f"{len(weak)} von {len(compare)} Testfragen noch schwach ({topics}). "
                                             f"{len(focus)} passende Trainingsbeispiele werden verstärkt "
                                             f"nachtrainiert ({iters} Schritte).", "entscheidung")
            return "schwach"
        jobs, done = self._wait(state)
        if not done:
            return "schwach"
        self._judge(state, log_items, "schwach", jobs[0], best)
        return "praeferenz"

    def _judge(self, state: dict, log_items: list, stage: str, job: dict, best: dict, min_gain: float = 0.0) -> bool:
        if job["status"] != "fertig":
            self._note(log_items, stage, f"{STAGE_LABELS[stage]} gescheitert ({job.get('error') or job['status']}) – "
                                         "der bisherige Stand bleibt.", "warnung")
            return False
        new, old = score_of(job), score_of(best)
        if new is not None and old is not None:
            if new >= old + min_gain:
                state["best"] = {"job_id": job["id"], "score": new, "loss": loss_of(job), "stage": stage}
                self._note(log_items, stage, f"Übernommen: {_de(old)} → {_de(new)} Punkte.", "ergebnis")
                return True
            self._note(log_items, stage, f"Verworfen: {_de(new)} statt {_de(old)} Punkte – der bisherige Stand "
                                         "bleibt.", "verworfen")
            return False
        if stage == "praeferenz":  # ohne Testfragen: Präferenztraining nur, wenn es klar unterscheiden gelernt hat
            acc = (job["result"].get("technik") or {}).get("accuracy")
            if isinstance(acc, (int, float)) and acc >= 0.7:
                state["best"] = {"job_id": job["id"], "score": None, "loss": loss_of(job), "stage": stage}
                self._note(log_items, stage, f"Übernommen: zieht {acc * 100:.0f} % der richtigen Antworten vor.",
                           "ergebnis")
                return True
            self._note(log_items, stage, "Verworfen: hat die richtige Antwort nicht verlässlich vorziehen gelernt.",
                       "verworfen")
            return False
        if better(job, best):
            state["best"] = {"job_id": job["id"], "score": None, "loss": loss_of(job), "stage": stage}
            self._note(log_items, stage, f"Übernommen: Prüfverlust {_de(loss_of(best), 3)} → {_de(loss_of(job), 3)}.",
                       "ergebnis")
            return True
        self._note(log_items, stage, "Verworfen: nicht besser als der bisherige Stand.", "verworfen")
        return False

    async def _stage_praeferenz(self, row: dict, state: dict, log_items: list) -> str:
        best = self.ft.job(state["best"]["job_id"])
        if not state.get("waiting"):
            if not state.get("preference", True):
                self._skip(state, log_items, "praeferenz", "abgeschaltet")
                return "auswahl"
            user = self._user(state, row)
            try:
                job = self._create(user, row, state, "praeferenz", f"{row['name']} – Präferenzen",
                                   {"objective": "dpo", **self._budget(state, 0.15)}, parent_id=best["id"])
            except Exception as exc:  # noqa: BLE001 – z. B. nur Werkzeug-Abläufe: dann ohne
                self._skip(state, log_items, "praeferenz", str(exc))
                return "auswahl"
            picked = self.ft.arena.real_pairs(row["dataset_id"])
            real = f" {picked} davon {'hat' if picked == 1 else 'haben'} Sie selbst gewählt (Modell-Arena und " \
                   "Chat-Feedback) – die kommen zuerst." if picked else ""
            self._note(log_items, "praeferenz", f"Präferenztraining auf dem besten Stand gestartet: "
                                                f"{job['params'].get('pairs', 0)} Paare aus Verfälschungen, dazu die "
                                                "eigenen Fehler des Modells." + real, "entscheidung")
            return "praeferenz"
        jobs, done = self._wait(state)
        if not done:
            return "praeferenz"
        self._judge(state, log_items, "praeferenz", jobs[0], best)
        return "auswahl"

    async def _stage_auswahl(self, row: dict, state: dict, log_items: list) -> str:
        task = self._tasks.get(row["id"])
        if task is None and not state.get("deploying"):
            best = self.ft.job(state["best"]["job_id"])
            state["deploying"] = True
            state["model_name"] = best["model_name"]
            self._note(log_items, "auswahl", f"Bester Stand: „{best['name']}“ ({_score_text(best)}) – wird im "
                                             "Lokal-Modus bereitgestellt.", "entscheidung")
            self._tasks[row["id"]] = asyncio.get_running_loop().create_task(self.ft.deploy(None, best["id"]))
            return "auswahl"
        if task is None:  # das Gerät hat gewechselt: noch einmal bereitstellen
            state.pop("deploying", None)
            return "auswahl"
        if not task.done():
            return "auswahl"
        self._tasks.pop(row["id"], None)
        state.pop("deploying", None)
        best = self.ft.job(state["best"]["job_id"])
        exc = task.exception() if not task.cancelled() else None
        if exc:
            self._note(log_items, "auswahl", f"Bereitstellen ging nicht: {exc}. Das Modell ist trainiert – „Bereitstellen“ "
                                             "beim Training versucht es erneut.", "warnung")
        else:
            self._note(log_items, "auswahl", f"Bereitgestellt als {best['model_name']}.", "ergebnis")
        await self.ft.judge.after_training(best["id"])
        summary = self._summary(state, best)
        self._note(log_items, "auswahl", summary, "fertig")
        self._notify(row, f"Autopilot „{row['name']}“ ist fertig: {summary}")
        return "fertig"

    def _summary(self, state: dict, best: dict) -> str:
        score, base = score_of(best), state.get("baseline")
        text = f"Bestes Modell: {best['model_name']}"
        if score is not None and base is not None:
            text += f", Testfragen {_de(base)} → {_de(score)} Punkte"
        elif score is not None:
            text += f", Testfragen {_de(score)} Punkte"
        steps = sorted({j for j in (state.get("skipped") or {})})
        if steps:
            text += f" (übersprungen: {', '.join(STAGE_LABELS[s] for s in steps)})"
        return text + "."

    def _notify(self, row: dict, text: str) -> None:
        if row.get("created_by"):
            self.ft.core.notify(row["created_by"], text, f"#/feintuning/autopilot/{row['id']}")


def _percent(job: dict) -> float:
    if job["status"] == "fertig":
        return 100.0
    progress = job.get("progress") or {}
    iters = progress.get("iters") or (job.get("params") or {}).get("iters") or 0
    return round(100 * float(progress.get("iteration") or 0) / iters, 1) if iters else 0.0


def _de(value: Any, digits: int = 0) -> str:
    if value is None:
        return "–"
    return f"{float(value):.{digits}f}".replace(".", ",")


def _lr(value: float) -> str:
    return f"{value:.1e}".replace("e-0", "e-").replace(".0e", "e").replace(".", ",")


def _times(search: dict, length: float) -> str:
    """How often every example is seen, or the steps if that is not known."""
    if not search.get("repeats"):
        return f"{round(search['iters'] * length)} Schritte"
    return f"{_de(search['repeats'] * length, 1)} Durchgänge"


def _settings(search: dict, x: dict) -> str:
    return f"Lernrate {_lr(search['lr'] * x['factor'])}, Rang {x['rank']}, {_times(search, x['length'])}"


def _score_text(job: dict) -> str:
    score = score_of(job)
    if score is not None:
        return f"{_de(score)} Punkte"
    loss = loss_of(job)
    return f"Prüfverlust {_de(loss, 3)}" if loss is not None else "ohne Bewertung"


def _duration(seconds: float) -> str:
    minutes = max(1, math.ceil(float(seconds or 0) / 60))
    if minutes < 60:
        return f"{minutes} Min."
    hours, rest = divmod(minutes, 60)
    return f"{hours} Std." + (f" {rest} Min." if rest else "")
