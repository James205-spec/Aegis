"""Overnight queue (roadmap T17): several trainings wait for the night and run one after the other on every computer.

- **Window:** they only start between two times of day (settings, 22:00 to 06:00). What is not finished in the morning stores its
  exact checkpoint and goes on the next night (``pausen.py`` in the workers).
- **Power:** a MacBook only trains while it is plugged in; without power the training pauses and goes on once the power is back.
- **Temperature:** every training, also by day, rests while the graphics card is too hot.
- **Report:** in the morning one message per person (in Ægis and on Telegram) with what got finished, paused, or failed. Only the
  central server writes it, or the one device there is.

A training of the night is a normal training with ``params["night"] = {"order": n}``.
"""
from __future__ import annotations

import json
import logging
import time
from typing import TYPE_CHECKING, Any

from .pausen import PAUSE_FILE

if TYPE_CHECKING:  # pragma: no cover
    from .service import FinetuneService

log = logging.getLogger("aegis.finetune")

MIN_LEFT = 10 * 60        # nothing new is started in the last minutes of the night
SETTLE = 45 * 60          # so long the report waits for trainings that are being completed (comparing, merging)
LATE = 12 * 3600          # a computer that slept in the morning still reports until the evening
AROUND = 6 * 60           # loading the model, comparing and deploying, on top of the training itself
POWER_EVERY = 30.0


def minute_of_day(text: str, fallback: int) -> int:
    try:
        hour, minute = str(text).strip().split(":")
        value = int(hour) * 60 + int(minute)
    except ValueError:
        return fallback
    return value if 0 <= value < 24 * 60 else fallback


def clock(at: float) -> str:
    return time.strftime("%H:%M", time.localtime(at))


class Night:
    def __init__(self, ft: "FinetuneService"):
        self.ft = ft
        self.power: tuple[float, bool] = (0.0, True)
        self.checked = 0.0

    @property
    def db(self):
        return self.ft.db

    # --- Window -----------------------------------------------------------------------------------------------------
    def window(self, at: float | None = None) -> tuple[float, float]:
        """Start and end of the night that is running at ``at``, otherwise of the next one."""
        at = time.time() if at is None else at
        begin = minute_of_day(self.ft.core.get("finetune_night_start"), 22 * 60)
        end = minute_of_day(self.ft.core.get("finetune_night_end"), 6 * 60)
        length = (end - begin) % (24 * 60) or 24 * 60
        day = time.localtime(at)
        for shift in (-1, 0, 1):  # mktime keeps the time of day over the change to summer time
            start = time.mktime((day.tm_year, day.tm_mon, day.tm_mday + shift, begin // 60, begin % 60, 0, 0, 0, -1))
            if at < start + length * 60:
                return start, start + length * 60
        raise AssertionError("unreachable")

    def last(self, at: float | None = None) -> tuple[float, float]:
        """The night that ended most recently."""
        start, _ = self.window(at)
        return self.window(start - 24 * 3600 + 60)

    def running(self, at: float | None = None) -> bool:
        return self.window(at)[0] <= (time.time() if at is None else at)

    def on_power(self) -> bool:
        now = time.time()
        if now - self.power[0] > POWER_EVERY:
            self.power = (now, self.ft.on_power())
        return self.power[1]

    # --- What the queue asks -----------------------------------------------------------------------------------------
    @staticmethod
    def key(row: dict, params: dict) -> tuple:
        """Order of the waiting trainings: those of the night after the others, in the chosen order."""
        night = params.get("night")
        return (1, float(night.get("order") or 0), row["created_at"]) if night else (0, 0.0, row["created_at"])

    def waits(self, params: dict, remote: bool) -> str:
        """Why a training of the night does not start now ("" = it may)."""
        if not params.get("night"):
            return ""
        now = time.time()
        start, end = self.window(now)
        if now < start:
            return f"wartet auf die Nacht (ab {clock(start)} Uhr)"
        if end - now < MIN_LEFT:
            return "kommt in der nächsten Nacht dran"
        if not remote and not self.on_power():
            return "wartet aufs Netzteil"
        return ""

    def plan(self, params: dict) -> dict:
        """What the worker has to know (``extra["pausen"]``)."""
        return {"until": self.window()[1] if params.get("night") else 0, "hot": self.hot()}

    def hot(self) -> int:
        try:
            return max(0, min(100, int(self.ft.core.get("finetune_heat_limit") or 0)))
        except ValueError:
            return 84

    def power_lost(self, params: dict) -> bool:
        """Asked every few seconds while a training runs on this Mac."""
        return bool(params.get("night")) and not self.on_power()

    @staticmethod
    def pause(folder: Any) -> None:
        (folder / PAUSE_FILE).write_text("", encoding="utf-8")

    # --- Putting trainings in and out ----------------------------------------------------------------------------------
    def _waiting(self) -> list[dict]:
        rows = [(self.ft._params(r), r) for r in self.db.q("SELECT * FROM ft_jobs WHERE status = 'wartet' AND id NOT IN (SELECT job_id FROM ft_stops)")]
        return [r for p, r in sorted(((p, r) for p, r in rows if p.get("night")), key=lambda x: self.key(x[1], x[0]))]

    def next_order(self) -> int:
        orders = [int(self.ft._params(r)["night"].get("order") or 0) for r in self._waiting()]
        return max(orders, default=0) + 1

    def _write(self, job_id: str, change) -> None:
        row = self.db.one("SELECT params FROM ft_jobs WHERE id = ?", (job_id,))
        params = self.ft._params(row)
        change(params)
        self.db.x("UPDATE ft_jobs SET params = ? WHERE id = ?", (json.dumps(params), job_id))

    def put(self, user: dict, job_id: str, night: bool) -> dict:
        """A waiting training into the night, or out of it (then it starts as soon as the computer is free)."""
        from .service import FinetuneError

        self.ft.require(user)
        job = self.ft.job(job_id)
        if job["status"] != "wartet":
            raise FinetuneError("Nur ein wartendes Training lässt sich verschieben." if job["status"] != "laeuft" else
                                "Dieses Training läuft schon. Erst abbrechen, dann für die Nacht einplanen.")
        if job["params"].get("autopilot"):
            raise FinetuneError("Dieses Training gehört zu einem Autopilot-Lauf und lässt sich nicht einzeln verschieben.")
        order = self.next_order()

        def change(params: dict) -> None:
            if not night:
                params.pop("night", None)
            elif not params.get("night"):
                params["night"] = {"order": order}
            params.pop("start_after", None)

        self._write(job_id, change)
        self.ft.core.audit("finetune_night_put" if night else "finetune_night_out", job["name"], user)
        return self.ft.job(job_id)

    def arrange(self, user: dict, job_ids: list[str]) -> None:
        self.ft.require(user)
        waiting = [r["id"] for r in self._waiting()]
        wanted = [i for i in dict.fromkeys(job_ids) if i in waiting]
        for n, job_id in enumerate(wanted + [i for i in waiting if i not in wanted], 1):
            self._write(job_id, lambda params, n=n: params["night"].update(order=n))

    # --- What the page shows -------------------------------------------------------------------------------------------
    @staticmethod
    def seconds_left(job: dict) -> int:
        share = 1.0
        if job["params"].get("resume") and job["params"].get("iters"):
            share = max(0.0, 1 - float(job["params"].get("resume_from") or 0) / float(job["params"]["iters"]))
        return int(float(job["params"].get("est_seconds") or 0) * share) + AROUND

    def overview(self) -> dict:
        """The queue with a forecast per computer: what is done this night, what goes on the next one."""
        now = time.time()
        start, end = self.window(now)
        lanes: dict[str, dict] = {}
        for device in self.ft.training_devices():
            lanes[device[0]] = {"id": device[0], "name": device[1], "free": max(start, now), "jobs": []}
        out, others = [], []
        busy = [self.ft._job_out(r) for r in self.db.q("SELECT * FROM ft_jobs WHERE status = 'laeuft' ORDER BY started_at")]
        for row in self.db.q("SELECT * FROM ft_jobs WHERE status = 'wartet' AND id NOT IN (SELECT job_id FROM ft_stops) ORDER BY created_at"):
            params = self.ft._params(row)
            if not params.get("night") and not params.get("autopilot"):
                job = self.ft._job_out(row)
                others.append({k: job[k] for k in ("id", "name", "base_label", "waiting")})
        for job in busy + [self.ft._job_out(r) for r in self._waiting()]:
            night, runs = bool(job["params"].get("night")), job["status"] == "laeuft"
            if job["status"] not in ("laeuft", "wartet"):
                continue
            target = job["device"] or job["params"].get("target") or ""
            lane = next((lane for key, lane in lanes.items() if target and target in self.ft.aliases(key) | {key}), None)
            if lane is None and not target and lanes:  # automatic: the computer that is free first
                lane = min(lanes.values(), key=lambda x: x["free"])
            left = int(job["progress"].get("eta") or self.seconds_left(job)) + AROUND if runs else self.seconds_left(job)
            entry = {"id": job["id"], "name": job["name"], "base_label": job["base_label"], "status": job["status"], "seconds": left,
                     "waiting": job.get("waiting") or "", "lane": lane["id"] if lane else "", "night": night, "from": 0, "to": 0,
                     "fits": "offen", "done": round(float(job["params"].get("resume_from") or 0) / max(1, float(job["params"].get("iters") or 1)), 3)
                     if job["params"].get("resume") else 0}
            if lane:
                begin = now if runs else lane["free"]
                stop = begin + left
                if not runs and end - begin < MIN_LEFT:
                    entry["fits"] = "naechste"
                else:
                    entry.update({"from": begin, "to": min(stop, end) if night else stop,
                                  "fits": "ganz" if stop <= end or not night else "teil"})
                    lane["free"] = entry["to"]
                lane["jobs"].append(entry["id"])
            if night or runs:
                out.append(entry)
        return {"start": start, "end": end, "now": now, "running": start <= now, "queue": [e for e in out if e["night"]],
                "busy": [e for e in out if not e["night"]], "others": others, "lanes": [{k: v for k, v in x.items() if k != "free"} for x in lanes.values()],
                "power": self.on_power(), "heat": self.hot(), "reports": self.reports()}

    # --- In the morning --------------------------------------------------------------------------------------------------
    def reports(self, limit: int = 7) -> list[dict]:
        rows = self.db.q("SELECT * FROM ft_nights ORDER BY ended DESC, id LIMIT ?", (limit,))
        return [{**r, "data": json.loads(r["data"] or "{}")} for r in rows]

    def note_pause(self, job_id: str, reason: str) -> None:
        """Kept for the report: this training was put aside, at this step."""
        job = self.ft.job(job_id)
        entry = {"at": time.time(), "iteration": int(job["progress"].get("iteration") or 0), "iters": int(job["params"].get("iters") or 0),
                 "reason": reason[:120]}
        self._write(job_id, lambda params: params.setdefault("night", {"order": 0}).update(
            paused=[*(params["night"].get("paused") or []), entry][-20:]))

    def entries(self, start: float, end: float) -> list[dict]:
        """What happened to the trainings of this night."""
        out = []
        for row in self.db.q("SELECT * FROM ft_jobs WHERE created_at < ? ORDER BY started_at IS NULL, started_at, created_at", (end,)):
            night = self.ft._params(row).get("night")
            if not night:
                continue
            job = self.ft._job_out(row)
            entry = {"id": job["id"], "name": job["name"], "base_label": job["base_label"], "by": job.get("created_by"),
                     "device": job["device_name"], "cooled": int(job["progress"].get("cooled") or 0)}
            finished = float(job.get("finished_at") or 0)
            pauses = [p for p in night.get("paused") or [] if start <= p["at"] <= end + SETTLE]
            if job["status"] == "laeuft":
                entry.update(outcome="laeuft", iteration=job["progress"].get("iteration") or 0, iters=job["params"].get("iters") or 0)
            elif job["status"] == "fertig" and start <= finished:
                ev = job["result"].get("eval") or {}
                entry.update(outcome="fertig", before=ev.get("before"), after=ev.get("after"),
                             seconds=round(finished - float(job.get("started_at") or finished)))
            elif job["status"] in ("fehler", "unterbrochen") and start <= finished:
                entry.update(outcome="fehler", reason=job.get("error", "")[:200])
            elif job["status"] == "wartet":
                last = pauses[-1] if pauses else None
                entry.update({"outcome": "pausiert", "iteration": last["iteration"], "iters": last["iters"], "reason": last["reason"]} if last else
                             {"outcome": "offen", "reason": job.get("waiting") or ""})
            else:
                continue  # cancelled, or from an earlier night
            out.append(entry)
        return out

    def tick(self) -> None:
        """Every few seconds; writes the report once the night is over and everything has settled."""
        now = time.time()
        if now - self.checked < 20 or self.ft.core.sync.is_client():
            return
        self.checked = now
        start, end = self.last(now)
        if not end <= now < end + LATE:
            return
        name = time.strftime("%Y-%m-%d", time.localtime(start))
        if self.db.one("SELECT 1 AS x FROM ft_nights WHERE id = ?", (name,)):
            return
        entries = self.entries(start, end)
        if any(e["outcome"] == "laeuft" for e in entries) and now < end + SETTLE:
            return
        if not entries:
            return
        self.db.x("INSERT INTO ft_nights(id, started, ended, data, created_at) VALUES(?,?,?,?,?)",
                  (name, start, end, json.dumps({"jobs": entries}, ensure_ascii=False), now))
        for user_id in dict.fromkeys(e["by"] for e in entries if e["by"]):
            self.ft.core.notify(user_id, report_text([e for e in entries if e["by"] == user_id]), "#/feintuning/nacht")


def report_text(entries: list[dict]) -> str:
    """The report as one message (German, like every message of the server)."""
    done = [e for e in entries if e["outcome"] == "fertig"]
    lines = [f"Nachtbericht Feintuning: {len(done)} von {len(entries)} {'Training' if len(entries) == 1 else 'Trainings'} fertig."]
    for e in entries:
        if e["outcome"] == "fertig":
            points = f", {e['before']} → {e['after']} von 100 Punkten" if e.get("before") is not None and e.get("after") is not None else ""
            text = f"fertig{points}"
        elif e["outcome"] in ("pausiert", "laeuft"):
            share = round(100 * e["iteration"] / e["iters"]) if e.get("iters") else 0
            text = f"zu {share} % trainiert, " + ("läuft noch" if e["outcome"] == "laeuft" else "geht in der nächsten Nacht weiter")
        elif e["outcome"] == "fehler":
            text = f"fehlgeschlagen: {e.get('reason', '')[:120]}"
        else:
            text = "kam noch nicht dran" + (f" ({e['reason']})" if e.get("reason") else "")
        cooled = f" ({max(1, round(e['cooled'] / 60))} Min. Abkühlpausen)" if e.get("cooled") else ""
        lines.append(f"• {e['name']}: {text}{cooled}")
    return "\n".join(lines)
