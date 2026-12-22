"""Overnight queue (roadmap T17): window, order, breaks, pause and continue on Mac and KI-Rechner, morning report, chat tool."""
import json
import time

import pytest

from aegis.agent.tools import ToolContext
from aegis.finetune import pausen
from aegis.finetune.nacht import report_text

from .test_finetune import policy_dataset
from .test_finetune_beenden import _drive_mac, _job, _mac, _pc_job, _status
from .test_rechner_training import (  # noqa: F401 – fixtures
    PI, _finish, drive, fake, fake_tools, local, mac_hw, pc, pc_ollama, status_of, wired_pc)


def at(text: str) -> float:
    return time.mktime(time.strptime(text, "%Y-%m-%d %H:%M"))


def hours(core, start: float, end: float) -> None:
    """The night from now + ``start`` to now + ``end`` hours."""
    for key, shift in (("finetune_night_start", start), ("finetune_night_end", end)):
        core.set(key, time.strftime("%H:%M", time.localtime(time.time() + shift * 3600)))


# --- Breaks between two steps (workers) ----------------------------------------------------------------------------
class Clock:
    def __init__(self):
        self.now = 1000.0

    def __call__(self):
        return self.now

    def sleep(self, seconds):
        self.now += seconds


def breaks(plan, values, monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    clock, events = Clock(), []
    left = list(values)
    read = (lambda: left.pop(0) if len(left) > 1 else left[0])
    return pausen.Breaks(plan, lambda event, **data: events.append((event, data)), read, clock.sleep, clock), clock, events


def test_too_hot_rests_until_it_has_cooled_down(monkeypatch, tmp_path):
    guard, clock, events = breaks({"hot": 84}, [("grad", v) for v in (70, 85, 82, 78, 75)], monkeypatch, tmp_path)
    assert guard.between() is False and not events  # 70 degrees
    assert guard.between() is False and not events  # not asked again right away
    clock.now += 30
    assert guard.between() is False
    assert [d["value"] for e, d in events if e == "kuehlen"] == [85, 82, 78, 75] and events[-1][1]["on"] is False
    assert events[-1][1]["seconds"] == 30 and ("alive", {}) in events


def test_a_card_that_stays_hot_does_not_stop_a_training_forever(monkeypatch, tmp_path):
    guard, clock, events = breaks({"hot": 84}, [("grad", 95.0)], monkeypatch, tmp_path)
    assert guard.between() is False and clock.now - 1000 <= pausen.LONGEST_REST + pausen.LOOK_EVERY
    off, _, none = breaks({"hot": 0}, [("grad", 95.0)], monkeypatch, tmp_path)
    assert off.between() is False and not none


def test_mac_reports_pressure_instead_of_degrees(monkeypatch, tmp_path):
    guard, clock, events = breaks({"hot": 84}, [("druck", v) for v in (1.0, 2.0, 2.0, 1.0)], monkeypatch, tmp_path)
    guard.between()
    clock.now += 30
    guard.between()
    assert sum(d.get("on") is True for e, d in events) == 2
    monkeypatch.setattr(pausen.shutil, "which", lambda name, **k: name)
    monkeypatch.setattr(pausen.sys, "platform", "darwin")
    monkeypatch.setattr(pausen, "_run", lambda command: "com.apple.system.thermalpressurelevel 2\n")
    assert pausen.heat() == ("druck", 2.0)
    monkeypatch.setattr(pausen.sys, "platform", "win32")
    monkeypatch.setattr(pausen, "_run", lambda command: "71\n64\n")
    assert pausen.heat() == ("grad", 71.0)
    monkeypatch.setattr(pausen, "_run", lambda command: "[N/A]\n")
    assert pausen.heat() is None


def test_end_of_the_night_and_pause_file(monkeypatch, tmp_path):
    guard, clock, _ = breaks({"until": 1100, "hot": 0}, [None], monkeypatch, tmp_path)
    assert guard.between() is False
    clock.now = 1100
    assert guard.between() is True
    guard, _, _ = breaks({}, [None], monkeypatch, tmp_path)
    assert guard.between() is False
    (tmp_path / pausen.PAUSE_FILE).write_text("")
    assert guard.between() is True


# --- Window and queue ----------------------------------------------------------------------------------------------
def test_window_over_midnight_and_within_a_day(admin, core):
    night = core.finetune.night
    assert night.window(at("2026-12-22 15:00")) == (at("2026-12-22 22:00"), at("2026-12-23 06:00"))
    assert night.window(at("2026-12-23 02:00")) == (at("2026-12-22 22:00"), at("2026-12-23 06:00"))
    assert night.window(at("2026-12-23 06:00"))[0] == at("2026-12-23 22:00") and not night.running(at("2026-12-23 06:00"))
    assert night.last(at("2026-12-23 07:00")) == (at("2026-12-22 22:00"), at("2026-12-23 06:00"))
    core.set("finetune_night_start", "01:30")
    core.set("finetune_night_end", "05:00")
    assert night.window(at("2026-12-23 00:10")) == (at("2026-12-23 01:30"), at("2026-12-23 05:00"))
    core.set("finetune_night_start", "abends")  # nonsense: back to the default
    assert time.localtime(night.window()[0]).tm_hour == 22


def test_queue_waits_for_the_night_and_keeps_the_order(admin, core, monkeypatch):
    _mac(core, monkeypatch)
    hours(core, 2, 8)
    dataset = policy_dataset(admin)
    a, b = (_job(admin, dataset, name=n, night=True) for n in ("Lauf A", "Lauf B"))
    assert a["params"]["night"] == {"order": 1} and "wartet auf die Nacht" in a["waiting"]
    ft = core.finetune
    assert ft._next_job(ft.node()) is None
    day = _job(admin, dataset, name="Am Tag")
    assert ft._next_job(ft.node())["id"] == day["id"]
    data = admin.get("/api/finetune/night").json()
    assert [e["name"] for e in data["queue"]] == ["Lauf A", "Lauf B"] and [e["name"] for e in data["others"]] == ["Am Tag"]
    assert data["queue"][0]["fits"] == "ganz" and data["queue"][1]["from"] >= data["queue"][0]["to"] and not data["running"]
    assert admin.put("/api/finetune/night/order", json={"jobs": [b["id"], a["id"], "x"]}).status_code == 200
    hours(core, -1, 7)  # now it is night: the training of the day first, then in the new order
    assert ft._next_job(ft.node())["id"] == day["id"]
    core.db.x("DELETE FROM ft_jobs WHERE id = ?", (day["id"],))
    assert ft._next_job(ft.node())["id"] == b["id"]
    monkeypatch.setattr(ft, "on_power", lambda: False)
    ft.night.power = (0.0, True)
    assert ft._next_job(ft.node()) is None and ft.job(b["id"])["waiting"] == "wartet aufs Netzteil"
    out = admin.post(f"/api/finetune/night/{b['id']}", json={"night": False}).json()
    assert "night" not in out["params"] and ft._next_job(ft.node())["id"] == b["id"]
    hours(core, -5, 0.1)  # the last minutes of the night
    ft.night.power = (time.time() + 60, True)
    assert "nächsten Nacht" in ft.job(a["id"])["waiting"]


# --- Pause and continue --------------------------------------------------------------------------------------------
def test_mac_unplugged_pauses_and_goes_on(admin, core, monkeypatch):
    ft = _mac(core, monkeypatch, delay="0.05")
    hours(core, -1, 7)
    monkeypatch.setattr("aegis.finetune.nacht.POWER_EVERY", 0.0)
    plugged = {"in": True}
    monkeypatch.setattr(ft, "on_power", lambda: plugged["in"])
    job = _job(admin, policy_dataset(admin), night=True)

    def unplug():
        if (ft.job(job["id"])["progress"].get("iteration") or 0) > 20 and ft.job(job["id"])["status"] == "laeuft":
            plugged["in"] = False

    _drive_mac(core, lambda: bool(ft.job(job["id"])["params"].get("resume")), during=unplug)
    paused = ft.job(job["id"])
    assert paused["status"] == "wartet" and paused["waiting"] == "wartet aufs Netzteil" and paused["params"]["resume_from"] > 0
    assert "Netzteil" in paused["params"]["night"]["paused"][0]["reason"] and "auto_resumes" not in paused["params"]
    plugged["in"] = True
    _drive_mac(core, lambda: _status(core, job["id"]) not in ("wartet", "laeuft"))
    done = ft.job(job["id"])
    assert done["status"] == "fertig", done["error"]
    assert done["progress"]["resumed"]["iteration"] >= paused["params"]["resume_from"] and not done["result"]["finished_by_user"]


def test_pc_pauses_at_the_end_of_the_night_and_reports(wired_pc, core, pc, monkeypatch):  # noqa: F811
    monkeypatch.setenv("AEGIS_FAKE_CUDA_DELAY", "0.1")
    monkeypatch.setenv("AEGIS_FAKE_HOT", "0.01")
    core.finetune.hardware_override = PI
    night, dataset = core.finetune.night, policy_dataset(wired_pc)
    monkeypatch.setattr("aegis.finetune.nacht.MIN_LEFT", 1)
    window = {"end": time.time() + 4}  # a short night
    monkeypatch.setattr(night, "window", lambda at=None: (window["end"] - 8 * 3600, window["end"]))
    job = _pc_job(wired_pc, dataset, name="Nachts", night=True)
    drive(core, lambda: bool(core.finetune.job(job["id"])["params"].get("resume")))
    waiting = core.finetune.job(job["id"])
    assert waiting["status"] == "wartet" and "Nacht ist vorbei" in waiting["params"]["night"]["paused"][0]["reason"]
    entry = night.entries(time.time() - 7200, time.time() + 1)[0]
    assert entry["outcome"] == "pausiert" and 0 < entry["iteration"] < entry["iters"]
    monkeypatch.setenv("AEGIS_FAKE_CUDA_DELAY", "0.001")
    window["end"] = time.time() + 3600  # the next night
    _finish(core, job["id"])
    done = core.finetune.job(job["id"])
    assert done["status"] == "fertig", done["error"]
    assert done["progress"]["cooled"] == 140 and "cooling" not in done["progress"]

    # the morning: one report, one message, never twice
    told = []
    monkeypatch.setattr(core, "notify", lambda user, text, link="", **k: told.append((user, text, link)))
    monkeypatch.setattr(night, "last", lambda at=None: (time.time() - 8 * 3600, time.time() - 1))
    for _ in range(2):
        night.checked = 0
        night.tick()
    assert len(told) == 1 and told[0][2] == "#/feintuning/nacht" and "1 von 1 Training fertig" in told[0][1] and "Abkühlpausen" in told[0][1]
    report = wired_pc.get("/api/finetune/night").json()["reports"][0]["data"]["jobs"][0]
    assert report["outcome"] == "fertig" and report["after"] is not None


def test_only_the_central_server_reports(admin, core, monkeypatch):
    night = core.finetune.night
    monkeypatch.setattr(core.sync, "is_client", lambda: True)
    monkeypatch.setattr(night, "last", lambda at=None: (0.0, time.time() - 60))
    monkeypatch.setattr(night, "entries", lambda *a: pytest.fail("the Pi writes the report"))
    night.checked = 0
    night.tick()


def test_report_text():
    text = report_text([{"name": "A", "outcome": "fertig", "before": 20, "after": 81}, {"name": "B", "outcome": "pausiert", "iteration": 30, "iters": 120},
                        {"name": "C", "outcome": "fehler", "reason": "Speicher"}, {"name": "D", "outcome": "offen", "reason": "wartet aufs Netzteil"}])
    assert text.splitlines() == ["Nachtbericht Feintuning: 1 von 4 Trainings fertig.", "• A: fertig, 20 → 81 von 100 Punkten",
                                 "• B: zu 25 % trainiert, geht in der nächsten Nacht weiter", "• C: fehlgeschlagen: Speicher",
                                 "• D: kam noch nicht dran (wartet aufs Netzteil)"]


def test_chat_tool(admin, core, monkeypatch):
    from aegis.agent.runner import create_conversation

    from .test_control import call, confirmed, say

    _mac(core, monkeypatch)
    hours(core, 2, 8)
    dataset = policy_dataset(admin)
    user = core.db.one("SELECT * FROM users WHERE role = 'admin'")
    ctx = ToolContext(core=core, user=user, conversation_id=create_conversation(core, user["id"])["id"])
    say(ctx, "Trainiere das heute Nacht.")
    started = confirmed(ctx, "finetune_train", action="starten", dataset=dataset["id"], base_model="llama3.2-1b", preset="schnell", name="Nachtlauf",
                        nacht=True)
    assert started["gestartet"]
    plan = call(ctx, "finetune_train", action="nachtplan")
    assert plan["reihenfolge"][0]["name"] == "Nachtlauf" and "diese Nacht" in plan["reihenfolge"][0]["aussicht"] and plan["letzter_bericht"] == "noch keiner"
    out = call(ctx, "finetune_train", action="nachtplan", trainings=["Nachtlauf"], nacht=False)
    assert out["reihenfolge"] == [] and out["wartet_ohne_nachtplan"] == ["Nachtlauf"] and json.dumps(out)
