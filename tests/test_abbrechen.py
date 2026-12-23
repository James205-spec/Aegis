"""KI-Agenten zuverlässig beenden (0.65.0).

Beendete Aufträge dürfen im Hintergrund nicht weiterlaufen.

Ursachen, die diese Tests festhalten:
- Abbrechen setzte nur den Status. Der laufende Ablauf (Standardprüfung, Werkzeuge) rechnete weiter und startete danach
  sogar noch die Tiefenrecherche.
- Auf Mac und PC änderte Abbrechen nur die eigene Datenbank – die Aufträge laufen aber auf dem Pi, der davon nichts
  merkte (und dessen Fortschritt den Status beim Abgleich wieder auf „läuft“ setzen konnte).
- Teilaufträge an Kollegen liefen weiter, Programme (Tests, code_ausfuehren) blieben verwaist, ein laufender Aufruf
  des lokalen Modells in der Tiefenrecherche rechnete bis zum Ende, der Auto-Modus startete gleich die nächste Runde.
- In Telegram gab es kein Stopp – und eine Nachricht wartete hinter der laufenden Antwort.
"""
from __future__ import annotations

import asyncio
import json
import os
import time
from pathlib import Path

import pytest

from aegis.agent.runner import create_conversation
from aegis.db import now
from aegis.localai import research as research_mod
from aegis.localai.research import research
from aegis.osint import service as osint
from aegis.team import code, mission, projects
from aegis.team.service import team

from .test_localai_research import QUESTION, finished_case, world  # noqa: F401 – Fixture
from .test_sync import move_and_pair, pi, pi_admin, sync  # noqa: F401 – Fixture
from .test_team import ANLASS, tg  # noqa: F401 – Fixture
from .test_telegram import update


def run(coro):
    return asyncio.run(coro)


def admin_user(core) -> dict:
    return core.db.one("SELECT * FROM users WHERE role = 'admin'")


async def settle(svc, seconds: float = 5.0) -> None:
    """Alle Abläufe des KI-Teams müssen binnen ``seconds`` enden – sonst rechnet etwas im Hintergrund weiter."""
    if svc._jobs:  # noqa: SLF001
        await asyncio.wait_for(asyncio.gather(*list(svc._jobs), return_exceptions=True), seconds)  # noqa: SLF001


def hanging_osint(monkeypatch, found: bool = True) -> dict:
    """Standardprüfung, die nach dem ersten Fund hängt (wie eine langsame Quelle)."""
    seen = {"started": None, "cancelled": False}

    async def slow(core, case, report, http, options):
        seen["started"].set()
        if found:
            report.fact("Sitz", "Hamburg")
        try:
            await asyncio.sleep(3600)
        except asyncio.CancelledError:
            seen["cancelled"] = True
            raise

    monkeypatch.setattr(osint, "_run", slow)
    return seen


def osint_task(core, svc, monkeypatch):
    core.set("osint_enabled", "1")
    svc.seed()

    async def ready(agent):
        return True, ""

    monkeypatch.setattr(svc, "ready", ready)
    vera = svc.research_agent()
    return svc.create_task(admin_user(core), vera["id"], "firma", "Nordwind AG", 60, ANLASS,
                           purpose="lieferantenpruefung")


# --- Abbrechen hält den Ablauf wirklich an -------------------------------------------------------------------------
def test_cancel_stops_the_running_standard_check_and_starts_no_deep_research(admin, core, monkeypatch):
    svc = team(core)
    task = osint_task(core, svc, monkeypatch)
    seen = hanging_osint(monkeypatch)

    async def scenario():
        seen["started"] = asyncio.Event()
        await svc.tick()
        await asyncio.wait_for(seen["started"].wait(), 5)
        svc.stop_task(admin_user(core), task["id"], cancel=True)
        await settle(svc)

    run(scenario())
    row = svc.task_row(task["id"])
    assert row["status"] == "abgebrochen" and not row["akte_id"], "abgebrochen bleibt abgebrochen, keine Akte"
    assert seen["cancelled"], "die laufende Standardprüfung wurde wirklich abgebrochen"
    state = json.loads(row["state"])
    assert not state.get("research_id"), "danach startet keine Tiefenrecherche mehr"
    assert not core.db.val("SELECT count(*) FROM local_research")
    case = osint.get_case(core, state["case_ids"][0], None, deep=False)
    assert case["status"] == "abgebrochen", "die OSINT-Recherche steht nicht ewig auf „läuft“"
    assert any(f["label"] == "Sitz" for f in case["result"]["facts"]), "das bis dahin Gefundene bleibt"
    assert "Abgebrochen – Ægis hat alle Arbeiten" in " ".join(s["text"] for s in svc.task(task["id"])["steps"])
    # Auch im nächsten Takt startet nichts neu
    run(svc.tick())
    assert not svc._jobs and svc.task_row(task["id"])["status"] == "abgebrochen"  # noqa: SLF001


def test_finish_now_ends_the_standard_check_and_files_the_akte_with_what_is_there(admin, core, monkeypatch):
    svc = team(core)
    task = osint_task(core, svc, monkeypatch)
    seen = hanging_osint(monkeypatch)
    monkeypatch.setattr(mission, "STOP_GRACE_SECONDS", 0)

    async def scenario():
        seen["started"] = asyncio.Event()
        await svc.tick()
        await asyncio.wait_for(seen["started"].wait(), 5)
        done = svc.stop_task(admin_user(core), task["id"], cancel=False)
        assert done["stopping"] and done["stop_mode"] == "abschliessen"
        await settle(svc, 15)

    run(scenario())
    row = svc.task_row(task["id"])
    assert row["status"] == "fertig" and row["akte_id"], "abschließen heißt: aufhören und die Akte abgeben"
    assert not json.loads(row["state"]).get("research_id"), "keine Tiefenrecherche nach „Jetzt abschließen“"
    steps = " ".join(s["text"] for s in svc.task(task["id"])["steps"])
    assert "vorzeitig beendet" in steps and "Jetzt abschließen" in steps


def test_cancelled_task_is_never_overwritten_by_a_late_result(admin, core, monkeypatch):
    svc = team(core)
    task = osint_task(core, svc, monkeypatch)
    svc.save_state(task["id"], status="laeuft", started_at=now())
    svc.stop_task(admin_user(core), task["id"], cancel=True)
    svc.save_state(task["id"], status="fertig", akte_id="spaet", finished_at=now(), phase="")
    svc.save_state(task["id"], status="fehler", error="Zeitbudget überschritten.")
    row = svc.task_row(task["id"])
    assert (row["status"], row["akte_id"], row["error"]) == ("abgebrochen", "", "")
    run(mission.finish(svc, task["id"]))
    assert not core.db.val("SELECT count(*) FROM team_akten"), "keine Akte für einen abgebrochenen Auftrag"


# --- Teilaufträge an Kollegen enden mit --------------------------------------------------------------------------
def test_cancel_also_ends_handoffs_to_colleagues(admin, core, monkeypatch):
    svc = team(core)
    svc.seed()
    user = admin_user(core)
    vera = svc.research_agent()
    parent = svc.create_task(user, vera["id"], "frei", "Marktüberblick", 30, instruction="Fasse den Markt zusammen")
    svc.save_state(parent["id"], status="laeuft", started_at=now())
    waiting = svc.create_task(user, "kai", "code", "", 15, instruction="Baue eine Tabelle", parent_id=parent["id"])
    hanging = {"event": None, "cancelled": False}

    async def slow_free(svc_, row):
        hanging["event"].set()
        try:
            await asyncio.sleep(3600)
        except asyncio.CancelledError:
            hanging["cancelled"] = True
            raise

    monkeypatch.setattr(mission, "_free", slow_free)

    async def ready(agent):
        return True, ""

    monkeypatch.setattr(svc, "ready", ready)

    async def scenario():
        hanging["event"] = asyncio.Event()
        kai = svc.agent("kai")
        job = asyncio.ensure_future(mission.delegate(svc, parent["id"], kai, "Prüf die Zahlen", wait=True))
        svc._task_jobs[parent["id"]] = job  # noqa: SLF001 – so führt der Takt den Auftrag aus
        await asyncio.wait_for(hanging["event"].wait(), 5)
        svc.stop_task(user, parent["id"], cancel=True)
        with pytest.raises(asyncio.CancelledError):
            await asyncio.wait_for(job, 5)

    run(scenario())
    assert hanging["cancelled"], "der Kollege hört sofort auf"
    statuses = {r["id"]: r["status"] for r in core.db.q("SELECT id, status FROM team_tasks")}
    assert statuses[parent["id"]] == "abgebrochen"
    assert statuses[waiting["id"]] == "abgebrochen", "auch der wartende Teilauftrag startet nicht mehr"
    inline = [i for i, s in statuses.items() if i not in (parent["id"], waiting["id"])]
    assert inline and all(statuses[i] == "abgebrochen" for i in inline), "kein Teilauftrag läuft nach dem Neustart weiter"


def test_cancelling_an_auto_round_pauses_the_auto_mode(admin, core):
    svc = team(core)
    svc.seed()
    user = admin_user(core)
    project = projects.create(core, user, "Café-Seite", "Webseite fürs Café")
    core.db.x("UPDATE team_projects SET auto = 1 WHERE id = ?", (project["id"],))
    task = svc.create_task(user, "kai", "code", "Café-Seite: Auto-Runde 1", 20, instruction="Weiter bauen",
                           project_id=project["id"], auto=True)
    svc.save_state(task["id"], status="laeuft", started_at=now())
    svc.stop_task(user, task["id"], cancel=True)
    state = json.loads(projects.row(core, project["id"])["state"])
    assert "angehalten" in state.get("paused", ""), "nach dem Abbruch startet nicht gleich die nächste Runde"
    run(projects.auto_tick(svc))
    assert core.db.val("SELECT count(*) FROM team_tasks WHERE status IN ('wartet','laeuft')") == 0


# --- Mac/PC: Abbrechen erreicht den Pi, auf dem die Aufträge laufen ------------------------------------------------
def _pi_task(pi_core) -> str:
    svc = team(pi_core)
    svc.seed()
    user = pi_core.db.one("SELECT * FROM users WHERE role = 'admin' ORDER BY id")
    task = svc.create_task(user, svc.research_agent()["id"], "firma", "Nordwind AG", 60, ANLASS,
                           purpose="lieferantenpruefung")
    svc.save_state(task["id"], status="laeuft", phase="standard", started_at=now())
    return task["id"]


def test_cancel_on_the_mac_stops_the_task_on_the_pi_right_away(admin, pi):  # noqa: F811
    move_and_pair(admin, pi)
    pi_core = pi.app.state.core
    task_id = _pi_task(pi_core)
    sync(admin)
    mac_core = admin.app.state.core
    assert mac_core.db.val("SELECT status FROM team_tasks WHERE id = ?", (task_id,)) == "laeuft"
    done = admin.post(f"/api/team/tasks/{task_id}/stop", json={"cancel": True})
    assert done.status_code == 200, done.text
    assert done.json()["status"] == "abgebrochen"
    assert pi_core.db.val("SELECT status FROM team_tasks WHERE id = ?", (task_id,)) == "abgebrochen", \
        "der Pi hat sofort abgebrochen"
    # Ein später Fortschritt des Pi setzt den Status nicht zurück
    team(pi_core).step(task_id, "später Schritt")
    sync(admin)
    assert mac_core.db.val("SELECT status FROM team_tasks WHERE id = ?", (task_id,)) == "abgebrochen"


def test_cancel_on_the_mac_reaches_the_pi_through_the_sync_when_it_is_offline(admin, pi, monkeypatch):  # noqa: F811
    move_and_pair(admin, pi)
    pi_core = pi.app.state.core
    task_id = _pi_task(pi_core)
    sync(admin)
    mac_core = admin.app.state.core
    from aegis.sync import SyncError

    def offline(*args, **kwargs):
        raise SyncError("Pi nicht erreichbar (ConnectError).", 503)

    monkeypatch.setattr(mac_core.sync, "remote", offline)
    done = admin.post(f"/api/team/tasks/{task_id}/stop", json={"cancel": True}).json()
    assert done["stopping"] and done["stop_mode"] == "abbrechen", "der Mac zeigt ehrlich „wird abgebrochen“"
    monkeypatch.undo()
    sync(admin)
    assert pi_core.db.one("SELECT mode FROM team_stops WHERE task_id = ?", (task_id,))["mode"] == "abbrechen"
    assert team(pi_core).apply_pending_stops() == 1
    assert pi_core.db.val("SELECT status FROM team_tasks WHERE id = ?", (task_id,)) == "abgebrochen"
    sync(admin)
    assert mac_core.db.val("SELECT status FROM team_tasks WHERE id = ?", (task_id,)) == "abgebrochen"
    assert team(pi_core).apply_pending_stops() == 0, "nur einmal umgesetzt"


def test_pi_does_not_redo_a_handoff_the_mac_runs_itself(admin, core):
    svc = team(core)
    svc.seed()
    task = svc.create_task(admin_user(core), "kai", "code", "", 15, instruction="Baue eine Tabelle")
    svc.save_state(task["id"], status="laeuft", started_at=now())
    svc.update_state(task["id"], runner="mac-node")
    assert svc._runs_elsewhere(svc.task_row(task["id"]))  # noqa: SLF001
    svc.save_state(task["id"], started_at=now() - 3 * 3600)
    assert not svc._runs_elsewhere(svc.task_row(task["id"])), "hängt es dort, übernimmt der Pi"  # noqa: SLF001


# --- Tiefenrecherche: der laufende Modellaufruf endet sofort --------------------------------------------------------
def test_cancel_interrupts_the_running_model_call_of_the_deep_research(world, core):  # noqa: F811
    user = world["user"]
    service = research(core)
    case = finished_case(core, user)
    item = service.start(user, case["id"], QUESTION, 60)
    state = {"event": None, "cancelled": False}

    async def hanging(model, messages):
        state["event"].set()
        try:
            await asyncio.sleep(3600)
        except asyncio.CancelledError:
            state["cancelled"] = True
            raise

    service.chat_override = hanging

    async def scenario():
        state["event"] = asyncio.Event()
        job = asyncio.ensure_future(service.run(item["id"]))
        await asyncio.wait_for(state["event"].wait(), 5)
        service.stop(item["id"], user, cancel=True)
        return await asyncio.wait_for(job, 5)

    try:
        done = run(scenario())
    finally:
        service.chat_override = None
    assert done["status"] == "abgebrochen" and state["cancelled"]


# --- Programme der KI-Mitarbeiter laufen nach dem Abbruch nicht verwaist weiter ------------------------------------
@pytest.mark.skipif(os.name != "posix", reason="Prozessgruppen gibt es nur unter POSIX")
def test_cancel_kills_programs_started_by_an_agent(core, tmp_path):
    pid_file = tmp_path / "pid"

    async def scenario():
        job = asyncio.ensure_future(code._exec(core, ["sh", "-c", f"echo $$ > {pid_file}; sleep 60"], str(tmp_path),
                                               "", 120))
        for _ in range(50):
            if pid_file.exists() and pid_file.read_text().strip():
                break
            await asyncio.sleep(0.1)
        job.cancel()
        with pytest.raises(asyncio.CancelledError):
            await job
        await asyncio.sleep(0.3)

    run(scenario())
    pid = int(pid_file.read_text())
    status = Path(f"/proc/{pid}/status")
    assert not status.exists() or "zombie" in status.read_text(), "das Programm wurde beendet"


# --- Telegram: /stopp hält sofort alles an --------------------------------------------------------------------------
def test_telegram_stop_cancels_the_running_answer_and_team_tasks(tg, monkeypatch):  # noqa: F811
    core, fake = tg
    from aegis import telegram as telegram_mod

    started = {"event": None, "cancelled": False}

    async def slow_agent(core_, user, conv_id, text, **kwargs):
        started["event"].set()
        try:
            await asyncio.sleep(3600)
        except asyncio.CancelledError:
            started["cancelled"] = True
            return {"content": "Die Antwort wurde gestoppt.", "meta": {"stopped": True}}
        return {"content": "fertig", "meta": {}}

    monkeypatch.setattr(telegram_mod, "run_agent", slow_agent)

    async def no_team(*args, **kwargs):
        return False

    monkeypatch.setattr("aegis.team.telegram.route", no_team)
    svc = team(core)
    svc.seed()
    user = admin_user(core)
    task = svc.create_task(user, svc.research_agent()["id"], "firma", "Nordwind AG", 60, ANLASS,
                           purpose="lieferantenpruefung")
    svc.save_state(task["id"], status="laeuft", started_at=now())
    create_conversation(core, user["id"], "telegram", "Telegram")

    async def scenario():
        started["event"] = asyncio.Event()
        await core.telegram.start(poll=False)
        answer = asyncio.ensure_future(core.telegram.handle_update(update("Schreib mir einen langen Bericht")))
        await asyncio.wait_for(started["event"].wait(), 5)
        # wartet nicht hinter der laufenden Antwort
        await asyncio.wait_for(core.telegram.handle_update(update("/stopp")), 5)
        await asyncio.wait_for(answer, 5)

    run(scenario())
    assert started["cancelled"], "die laufende Antwort samt Werkzeugen ist angehalten"
    assert svc.task_row(task["id"])["status"] == "abgebrochen"
    reply = next(t for t in fake.texts if "Angehalten" in t)
    assert "die laufende Antwort" in reply and "Nordwind AG" in reply and reply.startswith("Ægis:")
    assert any("gestoppt" in t for t in fake.texts)


def test_plain_stop_word_only_stops_while_an_answer_runs(tg):  # noqa: F811
    core, _ = tg
    bot = core.telegram
    msg = {"text": "Stopp", "chat": {"id": 111}}
    assert bot._stop_request("111", msg) is None, "ohne laufende Antwort ist „Stopp“ vielleicht eine Antwort"  # noqa: SLF001
    assert bot._stop_request("111", {"text": "/stopp Vera"}) == ("Vera", True)  # noqa: SLF001

    async def scenario():
        job = asyncio.ensure_future(asyncio.sleep(10))
        bot._answers["111"] = {job}  # noqa: SLF001
        try:
            assert bot._stop_request("111", msg) == ("", False)  # noqa: SLF001
        finally:
            job.cancel()

    run(scenario())


def test_telegram_stop_without_anything_running(tg):  # noqa: F811
    core, fake = tg

    async def scenario():
        await core.telegram.start(poll=False)
        await core.telegram.handle_update(update("/stopp"))

    run(scenario())
    assert any("Gerade läuft nichts" in t for t in fake.texts)


def test_chat_tool_can_stop_all_tasks(admin, core):
    from aegis.agent.tools import TOOLS_BY_NAME, ToolContext

    svc = team(core)
    svc.seed()
    user = admin_user(core)
    ids = []
    for target in ("Nordwind AG", "Südwind GmbH"):
        task = svc.create_task(user, svc.research_agent()["id"], "firma", target, 60, ANLASS,
                               purpose="lieferantenpruefung")
        svc.save_state(task["id"], status="laeuft", started_at=now())
        ids.append(task["id"])
    conv = create_conversation(core, user["id"], "web", "Test")
    ctx = ToolContext(core=core, user=user, conversation_id=conv["id"], channel="web")
    result = run(TOOLS_BY_NAME["team_auftrag_beenden"].handler(ctx, auftrag="alle", art="abbrechen"))
    assert result["ok"] and len(result["beendet"]) == 2
    assert {svc.task_row(i)["status"] for i in ids} == {"abgebrochen"}


def test_ui_says_honestly_when_the_pi_still_has_to_stop_it():
    web = Path(__file__).parent.parent / "aegis/web"
    parts = (web / "js/views/team-parts.js").read_text()
    german = (web / "i18n/de.json").read_text(encoding="utf-8")
    assert "teamparts.wirdAbgebrochenDerPi" in parts and "stopToast" in parts
    assert "Wird abgebrochen – der Pi hält den Auftrag an" in german
    assert time  # (Modul genutzt)
