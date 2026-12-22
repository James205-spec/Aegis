"""Automatischer WhatsApp-Abgleich: WhatsApp für Mac, iPhone-Backup, Eingangsordner – ohne Export, ohne Doppeltes."""
from __future__ import annotations

import asyncio
import datetime as dt
import json
import time

import pytest

from aegis.social import autosync, wadb
from tests import social_fixtures as fx
from tests import wadb_fixtures as wf
from tests.conftest import login_as, make_user
from tests.test_social import contact_by_name, import_chat, upload, wa  # noqa: F401 – Fixture


@pytest.fixture
def container(tmp_path):
    return wf.build(tmp_path / "Group Containers" / wf.GROUP)


def setup_mac(client, container, **extra) -> dict:
    response = client.post("/api/whatsapp/auto/sources", json={"kind": "mac", "path": str(container), **extra})
    assert response.status_code == 200, response.text
    return response.json()


def run(client, source_id: str) -> dict:
    response = client.post(f"/api/whatsapp/auto/sources/{source_id}/run")
    assert response.status_code == 200, response.text
    return response.json()


def select(client, source_id: str, **chats) -> dict:
    body = {"chats": [{"key": key, "selected": True, "relation": relation} for key, relation in chats.items()]}
    response = client.patch(f"/api/whatsapp/auto/sources/{source_id}", json=body)
    assert response.status_code == 200, response.text
    return response.json()


def wait_media(client, chat_id: str) -> dict:
    deadline = time.time() + 10
    while time.time() < deadline:
        chat = client.get(f"/api/whatsapp/chats/{chat_id}").json()
        if chat["media"].get("state") in ("fertig", "teilweise", "fehler"):
            return chat
        time.sleep(0.05)
    return chat


# --- Leser ---------------------------------------------------------------------------------
def test_reader_lists_chats_and_maps_messages(container):
    location = wadb.resolve("mac", str(container))
    with wadb.snapshot(location) as reader:
        chats = {c["key"]: c for c in reader.chats()}
        assert set(chats) == {wf.MAMA, wf.LEA, wf.BAECKER, wf.FAMILY}  # Kanal (@newsletter) bleibt draußen
        assert chats[wf.MAMA]["title"] == "Mama" and chats[wf.MAMA]["phone"] == "+4917612345678"
        assert chats[wf.FAMILY]["kind"] == "gruppe"
        mama = reader.messages(wf.MAMA, 0, "Robin")
        kinds = [m.message.kind for m in mama[-4:]]
        assert kinds == ["text", "audio", "text", "bild"]  # Systemhinweis übersprungen
        assert mama[-1].message.text == "Unser Garten heute" and mama[-1].message.media == "garten.jpg"
        assert mama[-2].message.sender == "Robin" and mama[-2].is_me
        assert reader.read_media(mama[-1].media_path)[:2] == b"\xff\xd8"
        family = reader.messages(wf.FAMILY, 0, "Robin")
        assert {m.message.sender for m in family} == {"Papa", "Mama", "Robin"}
        shop = reader.messages(wf.BAECKER, 0, "Robin")
        assert shop[-1].message.kind == "standort"
        # Zeit: Core-Data-Sekunden → Wanduhr wie im Export
        last = mama[-1].message.ts
        assert abs(last - (time.time() + time.localtime().tm_gmtoff)) < 3 * 86400


def test_reader_sees_unwritten_wal_messages(tmp_path):
    folder = wf.build(tmp_path / "wal")
    writer = __import__("sqlite3").connect(folder / "ChatStorage.sqlite")
    writer.execute("PRAGMA journal_mode=WAL")
    writer.execute("PRAGMA wal_autocheckpoint=0")
    session = writer.execute("SELECT Z_PK FROM ZWACHATSESSION WHERE ZCONTACTJID = ?", (wf.LEA,)).fetchone()[0]
    writer.execute("INSERT INTO ZWAMESSAGE(ZCHATSESSION, ZISFROMME, ZMESSAGEDATE, ZMESSAGETYPE, ZTEXT) VALUES(?,?,?,0,?)",
                   (session, 0, wf.apple(dt.datetime.now()), "steht erst in der WAL"))
    writer.commit()
    assert (folder / "ChatStorage.sqlite-wal").stat().st_size > 0
    with wadb.snapshot(wadb.resolve("mac", str(folder))) as reader:
        assert reader.messages(wf.LEA)[-1].message.text == "steht erst in der WAL"
    writer.close()
    assert not list(tmp_path.glob("aegis-wa-*"))


def test_resolve_explains_missing_app_and_encrypted_backup(tmp_path, container):
    with pytest.raises(wadb.WaDbError, match="nicht gefunden"):
        wadb.resolve("mac", str(tmp_path / "fehlt"))
    (tmp_path / "leer").mkdir()
    with pytest.raises(wadb.WaDbError, match="ChatStorage.sqlite"):
        wadb.resolve("mac", str(tmp_path / "leer"))
    backup = wf.build_backup(tmp_path / "Backup" / "00008030-ABC", container, encrypted=True)
    with pytest.raises(wadb.WaDbError, match="verschlüsselt"):
        wadb.resolve("iphone", str(backup))


# --- Einrichten und Abgleichen --------------------------------------------------------------
def test_mac_source_continues_imported_chat_without_duplicates(wa, container, core):
    chat = import_chat(wa, "Mama")
    before = chat["message_count"]
    source = setup_mac(wa, container)
    chats = {c["key"]: c for c in source["chats"]}
    # Mama ist schon importiert → automatisch ausgewählt; alles andere wartet auf die Auswahl
    assert chats[wf.MAMA]["selected"] and chats[wf.MAMA]["chat_id"] == chat["id"]
    assert not chats[wf.LEA]["selected"] and not chats[wf.FAMILY]["selected"]
    result = run(wa, source["id"])
    assert result["result"]["ok"] and result["result"]["added"] == 4  # nur die vier von heute
    after = wa.get(f"/api/whatsapp/chats/{chat['id']}").json()
    assert after["message_count"] == before + 4
    chat = wait_media(wa, chat["id"])
    assert chat["media"]["done"]["audio"] == 1 and chat["media"]["done"]["bild"] == 1
    rows = core.db.q("SELECT kind, transcript, vision, sender FROM social_messages WHERE chat_id = ? ORDER BY ts DESC LIMIT 4",
                     (chat["id"],))
    assert any(r["kind"] == "audio" and "Sonntag um drei" in r["transcript"] for r in rows)
    assert {r["sender"] for r in rows} == {"Mama", fx.ME}  # eigener Name wie im Export
    # Zweiter Durchlauf ohne Änderung: nichts Neues, Datenbank wird nicht einmal kopiert
    again = run(wa, source["id"])
    assert again["result"]["added"] == 0
    # WhatsApp schreibt eine neue Nachricht → nur diese kommt dazu
    wf.add_message(container, wf.MAMA, dt.datetime.now(), False, "Bis Sonntag, mein Schatz!")
    newer = run(wa, source["id"])
    assert newer["result"]["added"] == 1
    assert newer["result"]["touched"][0]["title"] == "Mama"


def test_selected_new_chat_creates_contact_with_phone_and_group(wa, container):
    source = setup_mac(wa, container)
    select(wa, source["id"], **{wf.LEA: "freunde", wf.FAMILY: None})
    result = run(wa, source["id"])
    assert result["result"]["chats"] == 2
    lea = contact_by_name(wa, "Lea")
    assert lea["relation"] == "freunde" and lea["phone"] == "+4915112345678"
    chats = {c["title"]: c for c in wa.get("/api/whatsapp/chats").json()}
    assert chats["Lea"]["platform"] == "mac" and chats["Familie ❤️"]["kind"] == "gruppe"
    assert "Bäckerei Krume" not in chats  # nicht ausgewählt
    board = wa.get("/api/whatsapp/dashboard").json()
    assert any(p["contact"]["name"] == "Lea" for p in board["people"])


def test_new_chats_option_and_deleted_chat_stays_deleted(wa, container):
    source = setup_mac(wa, container, new_chats=True)
    picked = {c["key"] for c in source["chats"] if c["selected"]}
    assert picked == {wf.MAMA, wf.LEA, wf.BAECKER}  # Einzelchats ja, Gruppen nur von Hand
    run(wa, source["id"])
    shop = next(c for c in wa.get("/api/whatsapp/chats").json() if c["title"] == "Bäckerei Krume")
    assert wa.delete(f"/api/whatsapp/chats/{shop['id']}").status_code == 200
    wf.add_message(container, wf.BAECKER, dt.datetime.now(), False, "Neue Brötchen im Angebot")
    run(wa, source["id"])
    titles = {c["title"] for c in wa.get("/api/whatsapp/chats").json()}
    assert "Bäckerei Krume" not in titles
    state = wa.get("/api/whatsapp/auto").json()["sources"][0]
    assert not next(c for c in state["chats"] if c["key"] == wf.BAECKER)["selected"]


def test_iphone_backup_source(wa, container, tmp_path):
    backup = wf.build_backup(tmp_path / "Backup" / "00008030-ABC", container)
    response = wa.post("/api/whatsapp/auto/sources", json={"kind": "iphone", "path": str(backup)})
    assert response.status_code == 200, response.text
    source = response.json()
    assert source["label"].startswith("iPhone von Robin")
    select(wa, source["id"], **{wf.MAMA: "familie"})
    result = run(wa, source["id"])
    assert result["result"]["added"] > 100
    mama = contact_by_name(wa, "Mama")
    assert mama["relation"] == "familie"


def test_inbox_folder_imports_exports_by_itself(wa, tmp_path):
    inbox = tmp_path / "WhatsApp-Eingang"
    inbox.mkdir()
    import_chat(wa, "Lukas")  # einmal von Hand: danach kennt Ægis den eigenen Namen
    for key in ("Mama", "Familie ❤️"):
        name, data = fx.EXPORTS[key][0]()
        (inbox / name.replace(" ❤️", "")).write_bytes(data)
    (inbox / "notiz.pdf").write_bytes(b"%PDF")
    response = wa.post("/api/whatsapp/auto/sources", json={"kind": "ordner", "path": str(inbox)})
    assert response.status_code == 200, response.text
    source = response.json()
    result = run(wa, source["id"])["result"]
    assert result["chats"] == 2 and not result["skipped"]
    titles = {c["title"] for c in wa.get("/api/whatsapp/chats").json()}
    assert {"Mama", "Familie", "Lukas"} <= titles
    # Unveränderte Dateien werden nicht noch einmal gelesen, ein neuer Export desselben Chats ergänzt nur
    assert run(wa, source["id"])["result"]["chats"] == 0
    name, data = fx.EXPORTS["Mama"][0]()
    (inbox / name).write_bytes(data + b"")
    import os
    os.utime(inbox / name, (time.time() + 5, time.time() + 5))
    again = run(wa, source["id"])["result"]
    assert again["chats"] == 1 and again["added"] == 0


def test_inbox_asks_for_manual_import_when_name_unclear(wa, tmp_path):
    inbox = tmp_path / "Eingang"
    inbox.mkdir()
    name, data = fx.family_export()
    (inbox / "Familie.zip").write_bytes(data)
    source = wa.post("/api/whatsapp/auto/sources", json={"kind": "ordner", "path": str(inbox)}).json()
    result = run(wa, source["id"])["result"]
    assert result["chats"] == 0 and "von Hand importieren" in result["skipped"][0]["error"]


# --- Rechte, Takt, andere Rechner ------------------------------------------------------------
def test_only_admin_or_local_device_may_configure(wa, client, container):
    make_user(wa, {"email": "mia@example.com", "name": "Mia", "password": "Sicheres-Passwort-123"})
    mia = login_as(client.app, {"email": "mia@example.com", "password": "Sicheres-Passwort-123"})
    overview = mia.get("/api/whatsapp/auto").json()
    assert overview["may_configure"] is False and overview["found"] == []
    response = mia.post("/api/whatsapp/auto/sources", json={"kind": "mac", "path": str(container)})
    assert response.status_code == 422 and "Mac" in response.json()["detail"]
    # Quellen anderer sind unsichtbar
    source = setup_mac(wa, container)
    assert mia.get("/api/whatsapp/auto").json()["sources"] == []
    assert mia.post(f"/api/whatsapp/auto/sources/{source['id']}/run").status_code == 404


def test_background_runs_due_sources_only_on_their_host(wa, container, core, monkeypatch):
    source = setup_mac(wa, container)
    select(wa, source["id"], **{wf.LEA: "freunde"})
    assert asyncio.run(autosync.run_due(core)) == 1
    assert asyncio.run(autosync.run_due(core)) == 0  # erst nach dem Takt wieder
    core.db.x("UPDATE social_sources SET last_run = 0")
    monkeypatch.setattr(autosync, "host", lambda: "raspberrypi")
    assert asyncio.run(autosync.run_due(core)) == 0  # der Pi liest nicht die Quelle des Macs
    overview = wa.get("/api/whatsapp/auto").json()
    assert overview["sources"][0]["here"] is False
    response = wa.post(f"/api/whatsapp/auto/sources/{source['id']}/run")
    assert response.status_code == 422 and "Rechner" in response.json()["detail"]


def test_switch_off_and_delete_keep_imported_chats(wa, container):
    source = setup_mac(wa, container)
    select(wa, source["id"], **{wf.LEA: "freunde"})
    run(wa, source["id"])
    off = wa.patch(f"/api/whatsapp/auto/sources/{source['id']}", json={"enabled": False, "interval_min": 0}).json()
    assert off["enabled"] is False and off["interval_min"] == 1
    assert wa.delete(f"/api/whatsapp/auto/sources/{source['id']}").status_code == 200
    assert any(c["title"] == "Lea" for c in wa.get("/api/whatsapp/chats").json())
    wa.put("/api/settings", json={"social_auto": False})
    response = wa.post("/api/whatsapp/auto/sources", json={"kind": "mac", "path": str(container)})
    assert response.status_code == 422 and "ausgeschaltet" in response.json()["detail"]


def test_delete_everything_removes_sources(wa, container, core):
    setup_mac(wa, container)
    assert wa.delete("/api/whatsapp/all").status_code == 200
    assert core.db.val("SELECT count(*) FROM social_sources") == 0
    assert core.db.val("SELECT count(*) FROM social_source_chats") == 0


def test_telegram_whatsapp_abgleich(config, tmp_path):
    """/whatsapp abgleich holt sofort neue Nachrichten und zeigt den Stand – ohne Quelle eine Anleitung."""
    import httpx

    from aegis.db import now as db_now
    from aegis.security import hash_password
    from tests.conftest import standalone_core
    from tests.test_telegram import FakeTelegram, update

    tg = FakeTelegram()
    core = standalone_core(config, httpx.MockTransport(tg))
    container = wf.build(tmp_path / "gc")
    try:
        core.db.x("INSERT INTO users(email, name, password_hash, role, created_at, telegram_chat_id) VALUES(?,?,?,?,?,?)",
                  ("robin@firma.de", "Robin Falk", hash_password("Sehr-Geheim-2026"), "admin", db_now(), "111"))
        for key, value in {"telegram_bot_token": "TEST-TOKEN", "telegram_enabled": "1", "llm_provider": "demo",
                           "public_base_url": "https://aegis.example"}.items():
            core.set(key, value)
        user = core.db.one("SELECT * FROM users WHERE email = 'robin@firma.de'")

        async def scenario():
            await core.telegram.start(poll=False)
            await core.telegram.handle_update(update("/whatsapp abgleich"))
            source = autosync.create_source(core, user, "mac", str(container))
            autosync.update_source(core, user, source["id"], chats=[{"key": wf.LEA, "selected": True, "relation": "freunde"}])
            await core.telegram.handle_update(update("/whatsapp abgleich"))
            await core.telegram.handle_update(update("/whatsapp aktualisieren"))

        asyncio.run(scenario())
        texts = tg.texts
        assert "Noch kein automatischer Abgleich" in texts[0]
        assert "WhatsApp für Mac:" in texts[1] and "neue Nachrichten (Lea +" in texts[1] and "/#/whatsapp/auto" in texts[1]
        assert "alles aktuell" in texts[2]
    finally:
        core.close()


def test_chat_tool_whatsapp_sync(wa, container, core):
    from aegis.agent import tools

    user = core.db.one("SELECT * FROM users WHERE role = 'admin'")
    empty = asyncio.run(tools.whatsapp_sync(tools.ToolContext(core=core, user=user)))
    assert empty["quellen"] == [] and "/#/whatsapp/auto" in empty["hinweis"]
    source = setup_mac(wa, container)
    select(wa, source["id"], **{wf.LEA: "freunde"})
    out = asyncio.run(tools.whatsapp_sync(tools.ToolContext(core=core, user=user)))
    assert out["quellen"][0]["neue_nachrichten"] > 0 and out["quellen"][0]["chats"][0]["chat"] == "Lea"
    assert any(t.name == "whatsapp_sync" for t in tools.TOOLS)


# --- Windows: WhatsApp für Windows finden, ehrlich sagen, was lesbar ist ----------------------
@pytest.fixture
def windows_env(tmp_path, monkeypatch):
    local, roaming, profile = tmp_path / "AppData" / "Local", tmp_path / "AppData" / "Roaming", tmp_path / "Profil"
    for folder in (local, roaming, profile):
        folder.mkdir(parents=True)
    monkeypatch.setenv("LOCALAPPDATA", str(local))
    monkeypatch.setenv("APPDATA", str(roaming))
    monkeypatch.setenv("USERPROFILE", str(profile))
    monkeypatch.delenv("OneDrive", raising=False)
    return {"local": local, "roaming": roaming, "profile": profile}


def found_windows() -> list[dict]:
    return [f for f in wadb.discover() if f["kind"] == "windows"]


def test_windows_store_app_found_but_encrypted(windows_env):
    root = wf.build_windows(windows_env["local"], "verschluesselt")
    (windows_env["local"] / "Packages" / "Microsoft.WindowsCalculator_8wekyb3d8bbwe").mkdir()
    found = found_windows()
    assert len(found) == 1
    item = found[0]
    assert item["path"] == str(root) and item["label"] == "WhatsApp für Windows (Microsoft Store)"
    assert not item["readable"] and item["status"] == "verschluesselt"
    assert "verschlüsselt" in item["reason"] and "messages.db" in item["reason"]
    assert "iPhone-Backup" in item["fallback"] and "Eingangsordner" in item["fallback"]
    # Einrichten ohne Pfad sucht selbst und erklärt ehrlich, warum es nicht geht
    with pytest.raises(wadb.WaDbError) as err:
        wadb.resolve("windows", "")
    assert "umgeht diese Verschlüsselung nicht" in str(err.value) and "Apple-Geräte" in str(err.value)


def test_windows_webview_beta_and_old_install(windows_env):
    wf.build_windows(windows_env["local"], "webview", package="5319275A.51895FA4EA97F_cv1g1gvanyjgm")
    old = windows_env["roaming"] / "WhatsApp" / "IndexedDB" / "file__0.indexeddb.leveldb"
    old.mkdir(parents=True)
    (old / "000005.ldb").write_bytes(b"\x00" * 2048)
    found = {f["label"]: f for f in found_windows()}
    assert set(found) == {"WhatsApp für Windows (Beta)", "WhatsApp für Windows (alte Installation)"}
    assert all(f["status"] == "webspeicher" and not f["readable"] for f in found.values())
    assert "WhatsApp Web" in found["WhatsApp für Windows (Beta)"]["reason"]


def test_windows_not_installed_and_not_linked(windows_env):
    assert found_windows() == []
    with pytest.raises(wadb.WaDbError, match="nicht gefunden"):
        wadb.resolve("windows", "")
    wf.build_windows(windows_env["local"], "leer")
    item = found_windows()[0]
    assert item["status"] == "leer" and "verknüpft" in item["reason"]


def test_windows_readable_database_syncs_like_mac(wa, windows_env):
    root = wf.build_windows(windows_env["local"], "lesbar")
    item = found_windows()[0]
    assert item["readable"] and item["status"] == "lesbar"
    response = wa.post("/api/whatsapp/auto/sources", json={"kind": "windows", "path": item["path"]})
    assert response.status_code == 200, response.text
    source = response.json()
    assert source["kind_label"] == "WhatsApp für Windows" and source["path"].endswith("ChatStorage.sqlite")
    assert source["interval_min"] == 5
    select(wa, source["id"], **{wf.LEA: "freunde"})
    result = run(wa, source["id"])
    assert result["result"]["ok"] and result["result"]["added"] > 0
    assert contact_by_name(wa, "Lea")["relation"] == "freunde"
    wf.add_message(root / "LocalState" / "shared", wf.LEA, dt.datetime.now(), False, "Grüße vom PC!")
    assert run(wa, source["id"])["result"]["added"] == 1
    # Seite: der gefundene Ordner gilt als eingerichtet (Quelle zeigt auf die Datenbank darin)
    overview = wa.get("/api/whatsapp/auto").json()
    assert next(f for f in overview["found"] if f["kind"] == "windows")["configured"]


def test_windows_encrypted_source_refused_with_fallback(wa, windows_env):
    wf.build_windows(windows_env["local"], "verschluesselt")
    response = wa.post("/api/whatsapp/auto/sources", json={"kind": "windows", "path": ""})
    assert response.status_code == 422
    detail = response.json()["detail"]
    assert "verschlüsselt" in detail and "Eingangsordner" in detail
    assert wa.get("/api/whatsapp/auto").json()["sources"] == []


def test_windows_finds_iphone_backups_and_cloud_folders(wa, windows_env, container):
    wf.build_windows(windows_env["local"], "verschluesselt")
    apple = wf.build_backup(windows_env["profile"] / "Apple" / "MobileSync" / "Backup" / "00008110-PC", container)
    wf.build_backup(windows_env["roaming"] / "Apple Computer" / "MobileSync" / "Backup" / "00008030-ALT", container,
                    encrypted=True)
    (windows_env["profile"] / "iCloudDrive").mkdir()
    (windows_env["profile"] / "OneDrive").mkdir()
    overview = wa.get("/api/whatsapp/auto").json()
    backups = {f["path"]: f for f in overview["found"] if f["kind"] == "iphone"}
    assert str(apple) in backups and not backups[str(apple)]["encrypted"]
    assert sum(1 for f in backups.values() if f["encrypted"]) == 1
    labels = {c["label"]: c["path"] for c in overview["inbox_suggestions"]}
    assert labels["iCloud Drive"].endswith("iCloudDrive" + __import__("os").sep + "WhatsApp-Eingang")
    assert "OneDrive" in labels
    assert overview["kinds"]["windows"] == "WhatsApp für Windows"
    # Das Backup lässt sich mit %USERPROFILE% angeben und gleicht ab wie auf dem Mac
    response = wa.post("/api/whatsapp/auto/sources",
                       json={"kind": "iphone", "path": "$USERPROFILE/Apple/MobileSync/Backup/00008110-PC"})
    assert response.status_code == 200, response.text
    source = response.json()
    select(wa, source["id"], **{wf.MAMA: "familie"})
    assert run(wa, source["id"])["result"]["added"] > 100


def test_chat_tool_reports_windows_honestly(wa, windows_env, core):
    from aegis.agent import control
    from aegis.agent.tools import ToolContext

    wf.build_windows(windows_env["local"], "verschluesselt")
    user = core.db.one("SELECT * FROM users WHERE role = 'admin'")
    out = asyncio.run(control.whatsapp_auto(ToolContext(core=core, user=user), "anzeigen"))
    windows = next(f for f in out["gefunden"] if f["art"] == "windows")
    assert windows["lesbar"] is False and "verschlüsselt" in windows["befund"] and windows["stattdessen"]
