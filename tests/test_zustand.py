"""Health page (roadmap P2): pulse and restart of the background loops, findings, repairs, the server's view, no secrets."""
from __future__ import annotations

import asyncio
import json
import logging
import re
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from aegis import hintergrund, sicherung, zustand
from aegis.agent.tools import TOOLS_BY_NAME, ToolContext
from aegis.app import create_app
from aegis.config import Config
from aegis.hintergrund import ErrorLog, Loops, redact

from .conftest import ADMIN, EMPLOYEE, login_as, make_kb, make_user
from .test_sync import fill, move_and_pair, pi  # noqa: F401 – fixture "pi"

ROOT = Path(__file__).resolve().parents[1]


def points(client: TestClient, where: str = "hier") -> dict[str, dict]:
    response = client.get("/api/zustand")
    assert response.status_code == 200, response.text
    return {item["key"]: item for item in response.json()[where]["punkte"]}


# --- Loops --------------------------------------------------------------------------------------------------------------
def test_a_crashed_loop_comes_back_and_is_counted(monkeypatch):
    monkeypatch.setattr(hintergrund, "FIRST_PAUSE", 0.01)
    runs = []

    async def fragile():
        runs.append(1)
        await asyncio.sleep(0)
        if len(runs) < 3:
            raise RuntimeError("no luck, token=abc123secret")
        await asyncio.sleep(60)

    async def scenario():
        loops = Loops()
        loops.start("x", fragile)
        for _ in range(200):
            await asyncio.sleep(0.01)
            if len(runs) == 3:
                break
        state = loops.status()[0]
        loops.cancel()
        return state

    state = asyncio.run(scenario())
    assert state["zustand"] == "laeuft" and state["abstuerze"] == 2
    assert "no luck" in state["letzter_fehler"] and "abc123secret" not in state["letzter_fehler"]


def test_a_stuck_loop_is_noticed_and_restarted():
    async def scenario():
        loops, calls = Loops(), []

        async def loop():
            calls.append(1)
            while True:
                await (asyncio.Event().wait() if len(calls) == 1 else asyncio.sleep(0.01))

        loops.start("x", loop, idle=0.05)
        await asyncio.sleep(0.15)
        stuck = loops.status()[0]["zustand"]
        await loops.restart("x")
        await asyncio.sleep(0.15)
        again = loops.status()[0]["zustand"]
        loops.cancel()
        return stuck, again, len(calls)

    assert asyncio.run(scenario()) == ("haengt", "laeuft", 2)


def test_the_pulse_changes_nothing_for_the_loop():
    """Return values, errors, wait_for, cancelling and clean-up behave as without the pulse."""
    seen = []

    async def inner():
        try:
            await asyncio.wait_for(asyncio.Event().wait(), 0.01)
        except asyncio.TimeoutError:
            seen.append("timeout")
        assert await asyncio.to_thread(lambda: 7) == 7
        try:
            await asyncio.sleep(60)
        except asyncio.CancelledError:
            seen.append("cancelled")
            raise
        finally:
            seen.append("clean")

    async def scenario():
        beats = []

        async def wrapped():
            await hintergrund._Pulse(inner(), lambda: beats.append(1))

        task = asyncio.create_task(wrapped())
        await asyncio.sleep(0.1)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        return len(beats)

    assert asyncio.run(scenario()) >= 3 and seen == ["timeout", "cancelled", "clean"]


def test_every_loop_of_the_app_is_watched_and_has_a_name(tmp_path):
    with TestClient(create_app(Config(data_dir=tmp_path / "live", background=True, demo_delay=0.0)), base_url="https://live.test") as client:
        states = client.app.state.core.loops.status()
        assert {s["key"] for s in states} == set(zustand.LOOP_NAMES)
        assert not [s for s in states if s["zustand"] in ("abgestuerzt", "haengt")]
    source = (ROOT / "aegis/app.py").read_text(encoding="utf-8")
    assert not re.search(r"create_task\([^)]*loop", source), "start loops with core.loops.start()"
    for language in ("de", "en"):
        texts = zustand._catalog(language)
        assert all(f"health.loop.{key}" in texts for key in zustand.LOOP_NAMES)


# --- Error log ----------------------------------------------------------------------------------------------------------
@pytest.mark.parametrize("secret", ["bot123456789:AAHdqTcvCH1vGWJxfSeofSAs0K5PALDsaw", "Authorization: Bearer abcdef0123456789", "api_key=abcdef0123",
                                    "sk-proj-abcdef0123456789", "hf_abcdefghijklmnop", "robin@nordlicht.example", '"password": "geheim-12"'])
def test_no_secrets_in_messages(secret):
    text = redact(f"GET https://x.example/{secret} failed")
    assert "•••" in text and not re.search(r"AAHdq|abcdef0|abcdefgh|nordlicht|geheim-12", text), text


def test_equal_errors_are_counted_together():
    handler, logger = ErrorLog(size=3), logging.getLogger("aegis.test-errors")
    logger.addHandler(handler)
    try:
        for _ in range(4):
            logger.error("same")
        logger.warning("only a warning")
        for n in range(3):
            logger.error("other %s", n)
        logger.error("same")
    finally:
        logger.removeHandler(handler)
    latest = handler.latest()
    assert [e["text"] for e in latest] == ["same", "other 2", "other 1"] and latest[0]["anzahl"] == 1


# --- Findings and repairs -----------------------------------------------------------------------------------------------
def test_a_fresh_ægis_is_fine_and_only_for_administrators(admin):
    data = admin.get("/api/zustand").json()
    assert data["server"] is None and data["hier"]["anzahl"]["fehler"] == 0, data
    make_user(admin, EMPLOYEE)
    employee = login_as(admin.app, EMPLOYEE)
    assert employee.get("/api/zustand").status_code == 403
    assert employee.post("/api/zustand/beheben", json={"punkt": "ki"}).status_code == 403


def test_every_finding_has_a_sentence_in_both_languages():
    source = (ROOT / "aegis/zustand.py").read_text(encoding="utf-8")
    calls = re.findall(r'finding\((?:f?"([^":]+)[^"]*"|key|node\["id"\]), "(geraete|dienste|hintergrund)", "(\w+)", "(\w+)"(.*)', source)
    codes = {call[3] for call in calls} | {"deviceAsleep", "deviceNew", "docsOk", "docsWaiting"}
    assert len(codes) > 40
    for language in ("de", "en"):
        texts = zustand._catalog(language)
        assert not [code for code in codes if f"health.{code}" not in texts]
        assert not [key for key in re.findall(r'finding\("(\w+)"', source) if f"health.name.{key}" not in texts and key not in ("speicher", "server")]
    assert all(state in zustand.ORDER for _, _, state, _, _ in calls)
    assert all(fix in zustand.FIXES for fix in re.findall(r'fix="(\w+)"', source))


def test_a_full_disk_is_an_error(admin, monkeypatch):
    monkeypatch.setattr(zustand.shutil, "disk_usage", lambda _: zustand.shutil._ntuple_diskusage(100e9, 99.9e9, 0.1e9))
    item = points(admin)["speicher"]
    assert item["state"] == "fehler" and "0,1 GB von 93,1 GB" in zustand.sentence(item)


def test_failed_documents_are_indexed_again(admin, core):
    kb = make_kb(admin)
    core.kb._db(kb).x("UPDATE documents SET status = 'fehler', error = 'broken'")
    item = points(admin)["wissen"]
    assert item["state"] == "hinweis" and item["fix"] == "wissen"
    assert admin.post("/api/zustand/beheben", json={"punkt": "wissen"}).status_code == 200
    deadline = time.time() + 15
    while points(admin)["wissen"]["code"] != "docsOk" and time.time() < deadline:
        time.sleep(0.05)
    assert points(admin)["wissen"]["state"] == "ok"
    assert core.db.one("SELECT * FROM audit_log WHERE action = 'health_repair'")


def test_a_stopped_bot_is_restarted(admin, core, monkeypatch):
    admin.put("/api/settings", json={"telegram_bot_token": "1234567:abc", "telegram_enabled": True})
    core.telegram.running, core.telegram.error = False, "Telegram ist nicht erreichbar."
    assert points(admin)["telegram"]["code"] == "telegramDown"

    async def restart(poll=True):
        core.telegram.running, core.telegram.error, core.telegram.username = True, "", "aegis_bot"

    monkeypatch.setattr(core.telegram, "restart", restart)
    after = admin.post("/api/zustand/beheben", json={"punkt": "telegram"}).json()
    assert next(i for i in after["hier"]["punkte"] if i["key"] == "telegram")["state"] == "ok"


def test_a_failed_backup_shows_up_and_runs_again(admin, core, tmp_path):
    assert points(admin)["sicherung"]["code"] == "backupNone"
    disk = tmp_path / "disk"
    disk.mkdir()
    service = sicherung.backups(core)
    service.setup(str(disk))
    service._save(fehler="Zu wenig Platz", letzte=None)
    assert points(admin)["sicherung"]["fix"] == "sicherung"
    assert admin.post("/api/zustand/beheben", json={"punkt": "sicherung"}).status_code == 200
    deadline = time.time() + 30
    while service.running and time.time() < deadline:
        time.sleep(0.05)
    assert points(admin)["sicherung"]["code"] == "backupOk"


def test_only_what_is_offered_can_be_repaired(admin):
    assert admin.post("/api/zustand/beheben", json={"punkt": "speicher"}).status_code == 409
    assert admin.post("/api/zustand/beheben", json={"punkt": "schleife:erfunden"}).status_code == 404
    assert admin.post("/api/zustand/beheben", json={"punkt": "speicher", "ort": "server"}).status_code == 409


def test_a_broken_check_does_not_hide_the_others(admin, monkeypatch):
    async def broken(core):
        raise RuntimeError("oops")

    async def slow(core):
        await asyncio.sleep(5)

    monkeypatch.setattr(zustand, "CHECK_TIMEOUT", 0.3)
    monkeypatch.setattr(zustand, "CHECKS", [broken, slow, zustand.this_device])
    found = points(admin)
    assert found["pruefung:broken"]["code"] == "checkFailed" and found["pruefung:slow"]["code"] == "checkSlow" and found["speicher"]


# --- Several devices ----------------------------------------------------------------------------------------------------
def test_a_paired_mac_sees_and_repairs_the_server(admin, pi):  # noqa: F811
    fill(admin)
    move_and_pair(admin, pi)
    server = pi.app.state.core
    kb = server.db.val("SELECT id FROM knowledge_bases LIMIT 1")
    server.kb._db(kb).x("UPDATE documents SET status = 'fehler'")
    data = admin.get("/api/zustand").json()
    assert data["server"]["erreichbar"]
    assert next(i for i in data["server"]["punkte"] if i["key"] == "wissen")["fix"] == "wissen"
    assert [i for i in data["server"]["punkte"] if i["key"].startswith("geraet:")], "the server lists the Mac"
    assert next(i for i in data["hier"]["punkte"] if i["key"] == "server")
    assert admin.post("/api/zustand/beheben", json={"punkt": "wissen", "ort": "server"}).status_code == 200
    assert not server.kb._db(kb).val("SELECT count(*) FROM documents WHERE status = 'fehler'")
    assert TestClient(pi.app).get("/api/sync/zustand").status_code == 401


# --- Chat and Telegram --------------------------------------------------------------------------------------------------
def test_the_tool_answers_and_repairs(admin, core):
    kb = make_kb(admin)
    core.kb._db(kb).x("UPDATE documents SET status = 'fehler'")
    context = ToolContext(core=core, user=dict(core.db.one("SELECT * FROM users WHERE role = 'admin'")))
    tool = TOOLS_BY_NAME["health_status"]
    answer = asyncio.run(tool.handler(context))
    assert "Wissensdatenbanken: Dokumente mit Fehler: 1" in answer["zustand"] and "(Reparatur: wissen)" in answer["zustand"]
    assert "fehler" in asyncio.run(tool.handler(context, action="beheben"))
    core.errors.items[("x", "private message")] = {"quelle": "x", "text": "private message", "am": 0, "anzahl": 1}
    assert "private message" not in json.dumps(asyncio.run(tool.handler(context)))
    employee = {**context.user, "role": "mitarbeiter"}
    assert not tool.available(ToolContext(core=core, user=employee))
    assert ADMIN["email"] not in answer["zustand"]
