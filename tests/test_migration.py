"""Umzug auf einen zentralen Server (Raspberry Pi): Übernahme-Code, Ende-zu-Ende-Verschlüsselung, Neuverschlüsselung."""
from __future__ import annotations

import json
import os
import stat

import httpx
import pytest
from fastapi.testclient import TestClient

from aegis import migration
from aegis.app import create_app
from aegis.config import Config
from aegis.crypto import KeyRing
from aegis.db import MAIN_SCHEMA, Database
from aegis.migration import (
    CODE_ALPHABET, MigrationError, Receiver, apply_pending, create_code, export_bundle, normalize_address,
    normalize_code, pending_code, seal, unseal,
)

from .conftest import ADMIN, EMPLOYEE, ask, login_as, make_kb, make_user, standalone_core

SECRET = "sk-mistral-nur-fuer-den-test-0815"


@pytest.fixture
def target(config, tmp_path):
    """Der „Raspberry Pi“: eine zweite, frisch installierte Ægis-Instanz mit eigenem Hauptschlüssel."""
    pi = Config(data_dir=tmp_path / "pi", background=False, demo_delay=0.0)
    with TestClient(create_app(pi), base_url="https://aegis-pi.tail1234.ts.net") as client:
        yield client


def connect_to(target: TestClient):
    """Client-Fabrik für den Umzug: spricht direkt mit der Pi-App statt über das Netz."""
    return lambda base, verify: TestClient(target.app, base_url=base)


def pi_dir(target: TestClient):
    return target.app.state.core.config.data_dir


def move(source: TestClient, target: TestClient, code: str, address: str = "aegis-pi.tail1234.ts.net") -> dict:
    pusher = migration.Pusher(source.app.state.core)
    pusher.client_factory = connect_to(target)
    source.app.state.umzug_pusher = pusher
    response = source.post("/api/migration/push", json={"address": address, "code": code})
    assert response.status_code == 200, response.text
    return pusher.wait(60)


def fill_source(admin: TestClient) -> str:
    make_user(admin, EMPLOYEE)
    kb_id = make_kb(admin)
    assert admin.put("/api/settings", json={"mistral_api_key": SECRET, "company_name": "Nordlicht GmbH"}).status_code == 200
    ask(admin, "Wie viele Tage Urlaub stehen mir zu?")
    return kb_id


# --- Übernahme-Code ---------------------------------------------------------------------
def test_code_has_100_bits_and_no_ambiguous_characters():
    code = migration.new_code()
    assert len(code) == 24 and code.count("-") == 4
    raw = normalize_code(code)
    assert len(raw) * 5 == 100
    assert not set("0O1I") & set(CODE_ALPHABET)
    assert normalize_code(code.lower().replace("-", " ")) == raw


@pytest.mark.parametrize("bad", ["", "ABCD-EFGH", "ABCD-EFGH-JKLM-NPQR-STU0", "1" * 20])
def test_code_format_is_checked(bad):
    with pytest.raises(MigrationError):
        normalize_code(bad)


def test_code_file_is_private_and_expires(tmp_path):
    create_code(tmp_path)
    assert stat.S_IMODE(os.stat(tmp_path / "uebernahme.json").st_mode) == 0o600
    assert pending_code(tmp_path)["replace"] is False
    create_code(tmp_path, hours=-1)
    assert pending_code(tmp_path) is None
    assert not (tmp_path / "uebernahme.json").exists()


def test_command_line_creates_a_code(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("AEGIS_DATA_DIR", str(tmp_path))
    assert migration.main(["code", "--ersetzen"]) == 0
    code = capsys.readouterr().out.strip()
    assert pending_code(tmp_path) == {**pending_code(tmp_path), "code": normalize_code(code), "replace": True}
    assert migration.main(["status"]) == 0


def test_envelope_opens_only_with_the_right_code():
    code = migration.new_code()
    envelope = seal({"hallo": "welt"}, code)
    assert "welt" not in json.dumps(envelope)
    assert unseal(envelope, code) == {"hallo": "welt"}
    with pytest.raises(MigrationError) as err:
        unseal(envelope, migration.new_code())
    assert err.value.status == 403
    envelope["data"] = envelope["data"][:-4] + "AAAA"
    with pytest.raises(MigrationError):
        unseal(envelope, code)


@pytest.mark.parametrize("address, expected", [
    ("aegis-pi", "https://aegis-pi"),
    ("aegis-pi.tail1234.ts.net/", "https://aegis-pi.tail1234.ts.net"),
    ("100.101.102.103", "https://100.101.102.103"),
    ("http://100.101.102.103:8000/#/chat", "http://100.101.102.103:8000"),
    ("https://[fd7a:115c:a1e0::1]", "https://[fd7a:115c:a1e0::1]"),
])
def test_addresses_are_normalized(address, expected):
    assert normalize_address(address) == expected


@pytest.mark.parametrize("address", ["", "ftp://pi", "https://user:pw@pi", "https://pi:99999", "pi; rm -rf /"])
def test_bad_addresses_are_rejected(address):
    with pytest.raises(MigrationError):
        normalize_address(address)


# --- Server-Info --------------------------------------------------------------------------
def test_server_info_is_public_and_short(client):
    info = client.get("/api/server-info").json()
    assert info["app"] == "aegis" and info["mode"] == "server"
    assert info["setup_required"] is True and info["uebernahme_bereit"] is False
    assert set(info) == {"app", "version", "name", "mode", "setup_required", "uebernahme_bereit"}


def test_server_info_shows_when_a_code_is_waiting(target):
    create_code(pi_dir(target))
    assert target.get("/api/server-info").json()["uebernahme_bereit"] is True


# --- Der ganze Umzug --------------------------------------------------------------------------
def test_full_move_to_the_pi(admin, target):
    kb_id = fill_source(admin)
    source_core, pi_core = admin.app.state.core, target.app.state.core
    pi_key = (pi_dir(target) / "master.key").read_text()
    code = create_code(pi_dir(target))

    result = move(admin, target, code.lower().replace("-", " "))
    assert result["state"] == "fertig", result
    assert result["server_url"] == "https://aegis-pi.tail1234.ts.net"
    assert result["summary"]["users"] == 2 and result["summary"]["knowledge_bases"] == 1
    assert result["summary"]["documents"] == 1 and result["summary"]["conversations"] == 1
    assert result["certificate_verified"] is True

    # Der Pi ist jetzt eingerichtet, der Code ist verbraucht
    info = target.get("/api/server-info").json()
    assert info["setup_required"] is False and info["uebernahme_bereit"] is False
    assert info["name"] == "Nordlicht GmbH"
    assert not (pi_dir(target) / "uebernahme.json").exists()

    # Anmelden mit dem bisherigen Passwort, Wissen und Gespräche sind da
    login = target.post("/api/auth/login", json={"email": ADMIN["email"], "password": ADMIN["password"]})
    assert login.status_code == 200, login.text
    assert [kb["id"] for kb in target.get("/api/kb").json()] == [kb_id]
    docs = target.get(f"/api/kb/{kb_id}/documents").json()["documents"]
    assert docs[0]["filename"] == "Mitarbeiterhandbuch.pdf" and docs[0]["status"] == "indexiert"
    assert len(target.get("/api/conversations").json()) == 1
    message, _ = ask(target, "Wie viele Tage Urlaub stehen mir zu?")
    assert "30" in message["content"]
    login_as(target.app, EMPLOYEE)

    # Der Pi behält seinen eigenen Hauptschlüssel und verschlüsselt alles damit neu
    assert (pi_dir(target) / "master.key").read_text() == pi_key
    assert pi_core.get("mistral_api_key") == SECRET
    stored = pi_core.db.val("SELECT value FROM settings WHERE key = 'mistral_api_key'")
    assert KeyRing.is_encrypted(stored)
    assert stored != source_core.db.val("SELECT value FROM settings WHERE key = 'mistral_api_key'")
    # Anmeldungen vom Mac gelten auf dem Pi nicht
    assert pi_core.db.val("SELECT count(*) FROM sessions") == 2

    # Nichts liegt im Klartext auf dem Pi, keine Zwischenstände bleiben liegen
    for path in pi_dir(target).rglob("*"):
        if path.is_file() and path.suffix == ".db":
            raw = path.read_bytes()
            assert b"CREATE TABLE" not in raw and SECRET.encode() not in raw and b"Urlaub" not in raw
    leftovers = {p.name for p in pi_dir(target).iterdir()}
    assert not {n for n in leftovers if n.startswith(("uebernahme", "vor-uebernahme", "umzug"))}, leftovers
    assert not [p for p in admin.app.state.core.config.data_dir.iterdir() if p.name.startswith("umzug")]

    # Auf dem Mac bleibt alles, wie es war
    assert admin.get("/api/me").status_code == 200
    assert len(admin.get("/api/conversations").json()) == 1
    assert pi_core.db.val("SELECT count(*) FROM audit_log WHERE action = 'server_import'") == 1
    assert source_core.db.val("SELECT count(*) FROM audit_log WHERE action = 'server_export'") == 1


def test_replacing_existing_data_keeps_a_backup(admin, target):
    fill_source(admin)
    target.post("/api/auth/setup", json={"name": "Alt", "email": "alt@firma.de", "password": "Altes-Passwort-2026"})
    create_code(pi_dir(target))
    assert target.get("/api/server-info").json()["uebernahme_bereit"] is False  # Konten da, kein Ersetzen erlaubt
    assert move(admin, target, create_code(pi_dir(target)))["state"] == "fehler"

    code = create_code(pi_dir(target), replace=True)
    result = move(admin, target, code)
    assert result["state"] == "fertig", result
    backups = [p for p in pi_dir(target).iterdir() if p.name.startswith("vor-uebernahme-")]
    assert len(backups) == 1 and (backups[0] / "aegis.db").is_file()
    assert target.post("/api/auth/login", json={"email": ADMIN["email"], "password": ADMIN["password"]}).status_code == 200


def test_push_needs_an_administrator(admin, target):
    make_user(admin, EMPLOYEE)
    employee = login_as(admin.app, EMPLOYEE)
    assert employee.post("/api/migration/push", json={"address": "pi", "code": migration.new_code()}).status_code == 403
    assert employee.get("/api/migration").status_code == 403
    overview = admin.get("/api/migration").json()
    assert overview["mode"] == "server" and overview["summary"]["users"] == 2


def test_push_explains_a_missing_code(admin, target):
    result = move(admin, target, migration.new_code())
    assert result["state"] == "fehler" and "--uebernahme" in result["message"]


def test_wrong_codes_are_counted_and_lock_the_import(admin, target):
    create_code(pi_dir(target))
    envelope = seal({"format": migration.FORMAT}, migration.new_code())
    for left in (4, 3, 2, 1):
        response = target.post("/api/migration/import", json={"envelope": envelope})
        assert response.status_code == 403 and f"Noch {left} Versuche" in response.json()["detail"]
    response = target.post("/api/migration/import", json={"envelope": envelope})
    assert response.status_code == 403 and "gesperrt" in response.json()["detail"]
    assert target.post("/api/migration/import", json={"envelope": envelope}).status_code == 409


def test_tampered_files_are_rejected(admin, target, tmp_path):
    fill_source(admin)
    code = create_code(pi_dir(target))
    bundle = export_bundle(admin.app.state.core, tmp_path / "paket")
    start = target.post("/api/migration/import", json={"envelope": seal(bundle.manifest, code)})
    assert start.status_code == 200, start.text
    session = start.json()["session"]
    data = bytearray(bundle.files[0][1].read_bytes())
    data[5000] ^= 0xFF
    response = target.put(f"/api/migration/import/{session}/files/0", content=bytes(data))
    assert response.status_code == 400 and "Prüfsumme" in response.json()["detail"]
    assert target.put(f"/api/migration/import/{session}/files/0", content=bytes(data) + b"x").status_code == 400
    assert target.post(f"/api/migration/import/{session}/finish").status_code == 409
    assert target.post("/api/migration/import/falsch/finish").status_code == 404
    assert target.get("/api/server-info").json()["setup_required"] is True


@pytest.mark.parametrize("name", ["../aegis.db", "kb/../../x.db", "/etc/passwd", "kb/a b.db"])
def test_unexpected_file_names_are_rejected(target, name):
    code = create_code(pi_dir(target))
    manifest = {"format": migration.FORMAT, "transfer_key": "ab" * 32,
                "files": [{"name": "aegis.db", "size": 1, "sha256": "0" * 64}, {"name": name, "size": 1, "sha256": "0" * 64}]}
    response = target.post("/api/migration/import", json={"envelope": seal(manifest, code)})
    assert response.status_code == 400


def test_unreachable_server_gives_a_clear_message(admin):
    def offline(base, verify):
        def handler(request):
            raise httpx.ConnectError("Name or service not known")
        return httpx.Client(base_url=base, transport=httpx.MockTransport(handler))

    pusher = migration.Pusher(admin.app.state.core)
    pusher.client_factory = offline
    pusher.start("aegis-pi", migration.new_code())
    result = pusher.wait(10)
    assert result["state"] == "fehler" and "Tailscale" in result["message"]


def test_falls_back_when_only_the_certificate_cannot_be_checked(admin, target):
    fill_source(admin)
    code = create_code(pi_dir(target))

    def factory(base, verify):
        if verify:
            def handler(request):
                raise httpx.ConnectError("[SSL: CERTIFICATE_VERIFY_FAILED] self-signed certificate")
            return httpx.Client(base_url=base, transport=httpx.MockTransport(handler))
        return TestClient(target.app, base_url=base)

    result = migration.push(admin.app.state.core, "100.101.102.103", code, client_factory=factory)
    assert result["certificate_verified"] is False and result["summary"]["users"] == 2


def test_desktop_app_never_accepts_data(config):
    config.desktop_token = "geheim"
    core = standalone_core(config)
    try:
        create_code(config.data_dir)
        receiver = Receiver(core)
        assert receiver.ready() is False
        with pytest.raises(MigrationError) as err:
            receiver.start({})
        assert err.value.status == 404
    finally:
        core.close()


def test_interrupted_takeover_is_finished_on_the_next_start(tmp_path):
    data = tmp_path / "data"
    keys = KeyRing.load(data)
    old = Database(data / "aegis.db", keys.derive("db:main"), MAIN_SCHEMA)
    old.x("INSERT INTO settings(key, value, updated_at) VALUES('company_name', 'Alt', 0)")
    old.close()
    ready = data / migration.READY_DIR
    (ready / "kb").mkdir(parents=True)
    new = Database(ready / "aegis.db", keys.derive("db:main"), MAIN_SCHEMA)
    new.x("INSERT INTO settings(key, value, updated_at) VALUES('company_name', 'Neu', 0)")
    new.close()
    Database(ready / "kb" / "abc.db", keys.derive("db:kb:abc")).close()
    (ready / migration.MARKER).write_text(json.dumps({"state": "bereit", "replace": True}))

    # Absturz nach dem Sichern, bevor die neuen Dateien an ihrem Platz waren
    info = json.loads((ready / migration.MARKER).read_text())
    info.update(state="gesichert", backup="vor-uebernahme-test")
    (data / "vor-uebernahme-test").mkdir()
    os.replace(data / "aegis.db", data / "vor-uebernahme-test" / "aegis.db")
    (ready / migration.MARKER).write_text(json.dumps(info))

    assert apply_pending(data)["state"] == "fertig"
    assert not ready.exists() and (data / "kb" / "abc.db").is_file()
    db = Database(data / "aegis.db", keys.derive("db:main"))
    assert db.val("SELECT value FROM settings WHERE key = 'company_name'") == "Neu"
    db.close()
    assert (data / "vor-uebernahme-test" / "aegis.db").is_file()
    assert apply_pending(data) is None
