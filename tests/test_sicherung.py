"""Encrypted backups to an external disk (roadmap P1): code, contents, weekly restore test, pruning, restore."""
from __future__ import annotations

import json
import os
import shutil
import time

import pytest
from fastapi.testclient import TestClient

from aegis import migration, sicherung
from aegis.app import create_app
from aegis.config import Config
from aegis.sicherung import BackupError, backups

from .conftest import ADMIN, EMPLOYEE, ask, login_as, make_kb, make_user

SECRET = "sk-mistral-only-for-the-test-0815"


@pytest.fixture
def disk(tmp_path):
    path = tmp_path / "disk"
    path.mkdir()
    return path


@pytest.fixture
def filled(admin):
    make_user(admin, EMPLOYEE)
    make_kb(admin)
    assert admin.put("/api/settings", json={"mistral_api_key": SECRET, "company_name": "Nordlicht GmbH"}).status_code == 200
    ask(admin, "Wie viele Tage Urlaub stehen mir zu?")
    return admin


def set_up(client: TestClient, disk) -> str:
    response = client.post("/api/sicherung/einrichten", json={"ziel": str(disk)})
    assert response.status_code == 200, response.text
    return response.json()["code"]


def service(client: TestClient) -> sicherung.BackupService:
    return backups(client.app.state.core)


def folders(disk):
    return sorted(p for p in disk.glob(f"{sicherung.TARGET_DIR}/*/20*") if p.is_dir())


# --- Setting up ---------------------------------------------------------------------------------------------------------
def test_the_code_is_shown_once_and_never_stored(filled, disk):
    code = set_up(filled, disk)
    assert len(code.replace("-", "")) == 20
    assert not filled.post("/api/sicherung/einrichten", json={"ziel": str(disk)}).json()["code"]
    state = filled.get("/api/sicherung")
    assert state.json()["zustand"] == "neu"
    raw = code.replace("-", "")
    data = filled.app.state.core.config.data_dir
    stored = (data / sicherung.FOLDER / "config.json").read_text()
    assert code not in stored and raw not in stored and code not in state.text and "key" not in state.json()
    if os.name != "nt":
        assert (data / sicherung.FOLDER / "config.json").stat().st_mode & 0o077 == 0
    assert filled.post("/api/sicherung/code/pruefen", json={"code": code.lower()}).json() == {"passt": True}
    assert filled.post("/api/sicherung/code/pruefen", json={"code": migration.new_code()}).json() == {"passt": False}


def test_only_administrators(filled, disk):
    employee = login_as(filled.app, EMPLOYEE)
    assert employee.get("/api/sicherung").status_code == 403
    assert employee.post("/api/sicherung/einrichten", json={"ziel": str(disk)}).status_code == 403
    assert employee.post("/api/sicherung/start", json={"art": "sicherung"}).status_code == 403
    assert employee.get("/api/sicherung/gefunden").status_code == 401
    assert employee.post("/api/sicherung/wiederherstellen", json={"ordner": str(disk), "code": "x"}).status_code == 403


def test_not_into_the_data_folder_and_not_into_nowhere(filled, tmp_path):
    data = filled.app.state.core.config.data_dir
    for path in (str(data), str(data / "kb"), "", "relativ", str(tmp_path / "gone")):
        assert filled.post("/api/sicherung/einrichten", json={"ziel": path}).status_code == 400, path


# --- Backing up ---------------------------------------------------------------------------------------------------------
def test_a_backup_is_encrypted_and_passes_the_restore_test(filled, disk):
    set_up(filled, disk)
    assert service(filled).run("sicherung")["zustand"] == "ok"
    [folder] = folders(disk)
    everything = b"".join(p.read_bytes() for p in folder.iterdir())
    for plain in (SECRET.encode(), b"Nordlicht", b"Urlaub", b"SQLite format 3", ADMIN["email"].encode(), b"transfer_key"):
        assert plain not in everything, plain
    state = service(filled).run("probe")
    assert state["probe"]["ok"], state["probe"]
    assert state["probe"]["zahlen"]["users"] == 2 and state["probe"]["zahlen"]["knowledge_bases"] == 1
    data = filled.app.state.core.config.data_dir
    assert not list(data.glob(f"{migration.OUTBOX_PREFIX}*")), "nothing of the test stays behind"
    assert not list(disk.rglob("*-wal")) and not list(disk.rglob(f"{sicherung.UNFINISHED}*"))


def test_a_flipped_byte_fails_the_restore_test_and_tells_the_admin(filled, disk):
    set_up(filled, disk)
    service(filled).run("sicherung")
    victim = folders(disk)[0] / "000.db"
    data = bytearray(victim.read_bytes())
    data[len(data) // 2] ^= 1
    victim.write_bytes(data)
    state = service(filled).run("probe")
    assert state["zustand"] == "fehler" and "beschädigt" in state["probe"]["meldung"]
    rows = filled.app.state.core.db.q("SELECT * FROM notifications")
    assert any("Probe-Wiederherstellung fehlgeschlagen" in json.dumps(dict(r), ensure_ascii=False, default=str) for r in rows)


def test_missing_rows_fail_the_restore_test(filled, disk, monkeypatch):
    set_up(filled, disk)
    service(filled).run("sicherung")
    real = sicherung._count
    monkeypatch.setattr(sicherung, "_count", lambda *a: {**real(*a), "users": 1})
    probe = service(filled).run("probe")["probe"]
    assert not probe["ok"] and "users" in probe["meldung"]


def test_an_unplugged_disk_is_noticed_and_nothing_lands_in_the_empty_mount_point(filled, disk, tmp_path):
    set_up(filled, disk)
    disk.rename(tmp_path / "unplugged")
    disk.mkdir()
    state = service(filled).run("sicherung")
    assert state["zustand"] == "platte_fehlt" and "nicht angeschlossen" in state["fehler"]
    assert not list(disk.iterdir())
    assert filled.post("/api/sicherung/start", json={"art": "sicherung"}).status_code == 409
    disk.rmdir()
    (tmp_path / "unplugged").rename(disk)
    assert service(filled).run("sicherung")["zustand"] == "ok"


def test_a_full_disk_is_an_error_not_a_half_backup(filled, disk, monkeypatch):
    set_up(filled, disk)
    monkeypatch.setattr(sicherung.shutil, "disk_usage", lambda _: shutil._ntuple_diskusage(100, 99, 1))
    state = service(filled).run("sicherung")
    assert state["zustand"] == "fehler" and "Zu wenig Platz" in state["fehler"] and not folders(disk)


def test_pruning_keeps_days_weeks_and_months(tmp_path):
    start = time.mktime((2026, 12, 20, 3, 0, 0, 0, 0, -1))
    for day in range(200):
        folder = tmp_path / time.strftime("%Y-%m-%d_%H%M%S", time.localtime(start - day * 86400))
        folder.mkdir()
        (folder / sicherung.ENVELOPE).write_text("{}")
    foreign = tmp_path / "my own folder"
    foreign.mkdir()
    sicherung.BackupService.prune(tmp_path)
    left = sorted((p.name for p in tmp_path.iterdir() if p != foreign), reverse=True)
    assert foreign.is_dir()
    assert left[:7] == [time.strftime("%Y-%m-%d_%H%M%S", time.localtime(start - d * 86400)) for d in range(7)]
    assert len(left) <= sicherung.DAILY + sicherung.WEEKLY + sicherung.MONTHLY
    assert len({name[:7] for name in left}) == sicherung.MONTHLY


# --- Schedule -----------------------------------------------------------------------------------------------------------
def test_daily_backup_weekly_test_and_catching_up(filled, disk):
    own = service(filled)
    night = time.mktime((2026, 12, 20, 3, 30, 0, 0, 0, -1))
    assert own.due(night) == ""  # not set up
    set_up(filled, disk)
    assert own.due(night) == "sicherung"
    own._save(letzte={"am": night})
    assert own.due(night + 60) == "probe"  # the first backup is tested right away
    own._save(probe={"ok": True, "am": night}, probe_versuch_am=night)
    assert own.due(night + 3600) == ""
    assert own.due(night + 86400) == "sicherung"
    own._save(letzte={"am": night + 6 * 86400})
    assert own.due(night + 6 * 86400 + 60) == ""
    own._save(letzte={"am": night + 7 * 86400})
    assert own.due(night + 7 * 86400 + 60) == "probe"
    own.configure(on=False)
    assert own.due(night + 9 * 86400) == ""


def test_too_old_backups_are_reported_once(filled, disk):
    set_up(filled, disk)
    own = service(filled)
    own._save(letzte={"am": time.time() - 5 * 86400}, fehler="Die Platte fehlt.")
    told = []
    filled.app.state.core.notify = lambda user, text, *a, **k: told.append(text)
    own.warn(time.time())
    own.warn(time.time() + 3600)
    assert len(told) == 1 and "5 Tagen" in told[0] and "Die Platte fehlt." in told[0]


# --- Restoring ----------------------------------------------------------------------------------------------------------
@pytest.fixture
def fresh(tmp_path):
    """A new device with its own master key and no accounts."""
    with TestClient(create_app(Config(data_dir=tmp_path / "new", background=False, demo_delay=0.0)), base_url="https://new.test") as client:
        yield client


def test_a_new_device_takes_over_the_backup_and_carries_on(filled, disk, fresh, monkeypatch):
    code = set_up(filled, disk)
    service(filled).run("sicherung")
    monkeypatch.setattr(sicherung, "mount_points", lambda: [disk])
    [found] = fresh.get("/api/sicherung/gefunden").json()["sicherungen"]
    assert fresh.get(f"/api/sicherung/gefunden?ordner={disk}").status_code == 403  # nobody browses the server from outside
    wrong = fresh.post("/api/sicherung/wiederherstellen", json={"ordner": found["ordner"], "code": migration.new_code()})
    assert wrong.status_code in (400, 403) and fresh.get("/api/auth/status").json()["setup_required"]
    done = fresh.post("/api/sicherung/wiederherstellen", json={"ordner": found["ordner"], "code": code})
    assert done.status_code == 200, done.text
    fresh = login_as(fresh.app, ADMIN)
    assert fresh.app.state.core.get("mistral_api_key") == SECRET
    assert len(fresh.get("/api/kb").json()) >= 1
    state = fresh.get("/api/sicherung").json()
    assert state["eingerichtet"] and state["ziel"] == str(disk)
    assert fresh.post("/api/sicherung/code/pruefen", json={"code": code}).json()["passt"]
    assert service(fresh).run("sicherung")["zustand"] == "ok"
    assert len(folders(disk)) == 2


def test_restoring_over_existing_data_needs_the_password_and_keeps_the_old_state(filled, disk):
    code = set_up(filled, disk)
    service(filled).run("sicherung")
    filled.put("/api/settings", json={"company_name": "Later GmbH"})
    folder = str(folders(disk)[0])
    body = {"ordner": folder, "code": code, "passwort": "wrong"}
    for _ in range(5):
        assert filled.post("/api/sicherung/wiederherstellen", json=body).status_code == 403
    assert filled.post("/api/sicherung/wiederherstellen", json={**body, "passwort": ADMIN["password"]}).status_code == 429
    filled.app.state.core.db.x("DELETE FROM login_attempts")
    done = filled.post("/api/sicherung/wiederherstellen", json={**body, "passwort": ADMIN["password"]})
    assert done.status_code == 200, done.text
    core = filled.app.state.core
    assert core.get("company_name") == "Nordlicht GmbH"
    assert list(core.config.data_dir.glob("vor-uebernahme-*"))


def test_a_new_code_leaves_old_backups_with_the_old_code(filled, disk):
    old = set_up(filled, disk)
    own = service(filled)
    own.run("sicherung")
    assert filled.post("/api/sicherung/code/neu", json={"passwort": "wrong"}).status_code == 403
    new = filled.post("/api/sicherung/code/neu", json={"passwort": ADMIN["password"]}).json()["code"]
    time.sleep(1.1)
    own.run("sicherung")
    first, second = folders(disk)
    for folder, code, fits in ((first, old, True), (first, new, False), (second, new, True), (second, old, False)):
        envelope = sicherung.read_envelope(folder)
        key = sicherung.code_key(code.replace("-", ""), sicherung.base64.b64decode(envelope["salt"]))
        if fits:
            assert sicherung.unseal(envelope, key)["files"]
        else:
            with pytest.raises(BackupError):
                sicherung.unseal(envelope, key)


# --- Chat, Telegram and running work ------------------------------------------------------------------------------------
def test_the_tool_reports_and_starts_but_never_shows_the_code(filled, disk):
    import asyncio

    from aegis.agent.betrieb_tools import backup
    from aegis.agent.tools import ToolContext

    code = set_up(filled, disk)
    core = filled.app.state.core
    user = dict(core.db.one("SELECT * FROM users WHERE role = 'admin'"))
    context = ToolContext.__new__(ToolContext)
    context.core, context.user = core, user
    result = asyncio.run(backup(context, "jetzt_sichern"))
    assert "Gestartet" in result["erledigt"]
    deadline = time.time() + 60
    while service(filled).running and time.time() < deadline:
        time.sleep(0.05)
    result = asyncio.run(backup(context, "status"))
    assert result["zustand"] == "alles in Ordnung" and result["anzahl"] == 1
    assert code not in json.dumps(result)
