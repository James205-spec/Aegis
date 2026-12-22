"""Abgleich Mac ↔ Pi: Der Mac rechnet selbst, beide Seiten bleiben auf demselben Stand (aegis/sync.py)."""
from __future__ import annotations

import json

import pytest
from fastapi.testclient import TestClient

from aegis import migration
from aegis.app import create_app
from aegis.config import Config
from aegis.crypto import KeyRing
from aegis.migration import create_code
from aegis.sync import FieldCipher, SyncError, check_address

from .conftest import ADMIN, EMPLOYEE, ask, login_as, make_kb, make_pdf, make_user, wait_indexed

SECRET = "sk-mistral-nur-fuer-den-test-0815"
PI_URL = "https://aegis-pi.tail1234.ts.net"


@pytest.fixture
def pi(tmp_path):
    """Der Raspberry Pi: eigene Ægis-Instanz mit eigenem Hauptschlüssel."""
    config = Config(data_dir=tmp_path / "pi", background=False, demo_delay=0.0)
    with TestClient(create_app(config), base_url=PI_URL) as client:
        yield client


def route_to(pi_client: TestClient):
    return lambda base: TestClient(pi_client.app, base_url=base)


def fill(admin: TestClient) -> str:
    make_user(admin, EMPLOYEE)
    kb_id = make_kb(admin)
    assert admin.put("/api/settings", json={"mistral_api_key": SECRET, "company_name": "Nordlicht GmbH"}).status_code == 200
    ask(admin, "Wie viele Tage Urlaub stehen mir zu?")
    return kb_id


def move_and_pair(mac: TestClient, pi_client: TestClient) -> dict:
    """Umzug mit Kopplung, wie ihn die Mac-App nach der Installation auf dem Pi macht."""
    pusher = migration.Pusher(mac.app.state.core)
    pusher.client_factory = lambda base, verify: TestClient(pi_client.app, base_url=base)
    mac.app.state.umzug_pusher = pusher
    mac.app.state.core.sync.client_factory = route_to(pi_client)
    code = create_code(pi_client.app.state.core.config.data_dir)
    response = mac.post("/api/migration/push", json={"address": PI_URL, "code": code, "sync": True})
    assert response.status_code == 200, response.text
    result = pusher.wait(60)
    assert result["state"] == "fertig", result
    return result


def pi_admin(pi_client: TestClient) -> TestClient:
    return login_as(pi_client.app, ADMIN)


def sync(mac: TestClient) -> dict:
    response = mac.post("/api/sync/now")
    assert response.status_code == 200, response.text
    return response.json()


@pytest.fixture
def paired(admin, pi):
    kb_id = fill(admin)
    result = move_and_pair(admin, pi)
    return admin, pi_admin(pi), kb_id, result


# --- Kopplung beim Umzug -----------------------------------------------------------------
def test_move_pairs_the_mac_automatically(paired):
    mac, pi_client, _, result = paired
    assert result["paired"] is True
    status = mac.get("/api/sync").json()
    assert status["role"] == "client" and status["client"]["url"] == PI_URL
    assert status["client"]["server_name"] == "Nordlicht GmbH"
    assert status["client"]["pending"] == 2  # die Protokolleinträge zum Umzug selbst
    devices = pi_client.get("/api/sync").json()
    assert devices["role"] == "server" and len(devices["devices"]) == 1
    # Beide Seiten haben verschiedene Gerätekennungen (sonst vergäben sie dieselben Kennungen für neue Zeilen)
    assert mac.app.state.core.sync.node() != pi_client.app.state.core.sync.node()
    # Gerätegeheimnis: auf dem Pi nur als Hash plus feldverschlüsselt, auf dem Mac feldverschlüsselt
    device = pi_client.app.state.core.db.one("SELECT * FROM sync_devices")
    client_row = mac.app.state.core.db.one("SELECT * FROM sync_client")
    assert KeyRing.is_encrypted(device["secret"]) and KeyRing.is_encrypted(client_row["secret"])
    assert len(device["secret_hash"]) == 64
    # Erster Abgleich: nur Protokolleinträge und die Anmeldung auf dem Pi, nichts doppelt
    totals = sync(mac)
    assert totals["sent"] == 2 and 0 < totals["received"] <= 4
    assert sync(mac) | {"status": None} == {"ok": True, "sent": 0, "received": 0, "conflicts": 0, "status": None}
    assert mac.get("/api/sync").json()["client"]["pending"] == 0
    assert len(pi_client.get("/api/conversations").json()) == 1
    assert pi_client.app.state.core.db.val("SELECT count(*) FROM audit_log WHERE action = 'server_export'") == 1


def test_move_without_sync_does_not_pair(admin, pi):
    fill(admin)
    pusher = migration.Pusher(admin.app.state.core)
    pusher.client_factory = lambda base, verify: TestClient(pi.app, base_url=base)
    admin.app.state.umzug_pusher = pusher
    admin.post("/api/migration/push", json={"address": PI_URL, "code": create_code(pi.app.state.core.config.data_dir)})
    assert pusher.wait(60)["paired"] is False
    assert admin.get("/api/sync").json()["role"] == "aus"


def test_sync_over_plain_http_is_only_allowed_inside_the_tailnet():
    assert check_address("aegis-pi.tail1234.ts.net") == PI_URL
    assert check_address("http://100.101.102.103:8000") == "http://100.101.102.103:8000"
    assert check_address("http://127.0.0.1:8000") == "http://127.0.0.1:8000"
    for bad in ("http://aegis-pi.local", "http://192.168.1.20", "http://8.8.8.8"):
        with pytest.raises(SyncError):
            check_address(bad)


# --- Abgleich in beide Richtungen --------------------------------------------------------------
def test_changes_flow_both_ways_and_new_rows_never_collide(paired):
    mac, pi_client, _, _ = paired
    # Beide legen gleichzeitig eine Aufgabe an – lokal bekommen beide dieselbe ID
    mac_todo = mac.post("/api/todos", json={"title": "Angebot Müller schreiben", "priority": "hoch"}).json()
    pi_todo = pi_client.post("/api/todos", json={"title": "Pi im Serverschrank anschließen"}).json()
    assert mac_todo["id"] == pi_todo["id"]
    # Auf dem iPhone (Pi) und auf dem Mac geschriebene Gespräche
    ask(mac, "Was steht im Handbuch zur Gleitzeit?")
    ask(pi_client, "Wie hoch ist die Verpflegungspauschale?")

    totals = sync(mac)
    assert totals["sent"] > 0 and totals["received"] > 0

    titles = lambda c: sorted(t["title"] for t in c.get("/api/todos").json())  # noqa: E731
    assert titles(mac) == titles(pi_client) == ["Angebot Müller schreiben", "Pi im Serverschrank anschließen"]
    for side in (mac, pi_client):
        conversations = side.get("/api/conversations").json()
        assert len(conversations) == 3
        for conversation in conversations:
            messages = side.get(f"/api/conversations/{conversation['id']}").json()["messages"]
            assert [m["role"] for m in messages][:2] == ["user", "assistant"]
    # Ein zweiter Durchgang schickt nichts erneut
    again = sync(mac)
    assert again["sent"] == 0 and again["received"] == 0


def test_newest_change_wins_and_deletions_travel(paired):
    mac, pi_client, _, _ = paired
    todo = mac.post("/api/todos", json={"title": "Entwurf"}).json()
    sync(mac)
    pi_id = next(t["id"] for t in pi_client.get("/api/todos").json() if t["title"] == "Entwurf")
    mac.patch(f"/api/todos/{todo['id']}", json={"title": "Fassung vom Mac"})
    pi_client.patch(f"/api/todos/{pi_id}", json={"title": "Fassung vom iPhone"})  # später geändert
    sync(mac)
    assert {t["title"] for t in mac.get("/api/todos").json()} == {"Fassung vom iPhone"}
    assert {t["title"] for t in pi_client.get("/api/todos").json()} == {"Fassung vom iPhone"}

    pi_client.delete(f"/api/todos/{pi_id}")
    sync(mac)
    assert mac.get("/api/todos").json() == []
    # Wiederverwendete IDs nach dem Löschen bringen nichts durcheinander
    mac.post("/api/todos", json={"title": "Neu nach dem Löschen"})
    sync(mac)
    assert [t["title"] for t in pi_client.get("/api/todos").json()] == ["Neu nach dem Löschen"]


def test_api_keys_and_settings_are_shared_but_never_travel_in_plain_text(paired):
    mac, pi_client, _, _ = paired
    mac_core, pi_core = mac.app.state.core, pi_client.app.state.core
    new_key = "sk-neuer-schluessel-vom-pi-4711"
    assert pi_client.put("/api/settings", json={"mistral_api_key": new_key, "temperature": "0.5"}).status_code == 200

    # Was der Pi für den Mac bereithält: der Schlüssel nur verschlüsselt
    device = pi_core.db.one("SELECT id FROM sync_devices")
    secret = mac_core.keys.decrypt(mac_core.db.val("SELECT secret FROM sync_client"))
    raw = TestClient(pi_client.app).get("/api/sync/changes", params={"db": "main", "since": 0},
                                        headers={"Authorization": f"Aegis-Sync {device['id']}:{secret}"})
    assert raw.status_code == 200 and new_key not in raw.text and SECRET not in raw.text
    sealed = next(c for c in raw.json()["changes"] if c["g"] == "t:settings:mistral_api_key")["row"]["value"]["s"]
    assert FieldCipher(secret).open(sealed, "t:settings:mistral_api_key/value") == new_key

    sync(mac)
    assert mac_core.get("mistral_api_key") == new_key and mac_core.get("temperature") == "0.5"
    mac_stored = mac_core.db.val("SELECT value FROM settings WHERE key = 'mistral_api_key'")
    pi_stored = pi_core.db.val("SELECT value FROM settings WHERE key = 'mistral_api_key'")
    assert KeyRing.is_encrypted(mac_stored) and mac_stored != pi_stored  # je Gerät mit eigenem Hauptschlüssel
    # Der Mitteilungs-Schlüssel des Pi bleibt auf dem Pi (sonst verlören iPhones ihre Mitteilungen)
    pi_core.push.public_key()
    sync(mac)
    assert mac_core.db.val("SELECT value FROM settings WHERE key = 'push_vapid_key'") != \
        pi_core.db.val("SELECT value FROM settings WHERE key = 'push_vapid_key'")


def test_key_checks_travel_and_expire_when_the_key_changes_elsewhere(paired):
    """Schlüssel & Zugänge: Prüfung auf dem Mac gilt auf dem Pi – bis dort ein anderer Schlüssel eingetragen wird."""
    import httpx

    mac, pi_client, _, _ = paired
    mac_core = mac.app.state.core
    mac_core.http_transport = httpx.MockTransport(lambda r: httpx.Response(200, json={"data": [{"id": "m"}]}))
    assert mac.post("/api/keys/mistral_api_key/check").json()["state"] == "ok"
    sync(mac)
    state = lambda client: next(i for i in client.get("/api/keys").json()["items"]  # noqa: E731
                                if i["key"] == "mistral_api_key")["state"]
    assert state(pi_client) == "ok"
    assert pi_client.get("/api/keys").json()["sync"]["role"] == "server"
    assert mac.get("/api/keys").json()["sync"] | {"last_ok": None} == {"role": "client", "server_name": "Nordlicht GmbH",
                                                                      "last_ok": None}
    pi_client.put("/api/settings", json={"mistral_api_key": "sk-anderer-schluessel-0001"})
    sync(mac)
    assert state(mac) == "gesetzt" and state(pi_client) == "gesetzt"


def test_accounts_and_passwords_travel_as_hashes(paired):
    mac, pi_client, _, _ = paired
    make_user(pi_client, {"name": "Ina Neu", "email": "ina@firma.de", "password": "Ina-Geheim-2026"})
    sync(mac)
    login_as(mac.app, {"email": "ina@firma.de", "password": "Ina-Geheim-2026"})
    stored = mac.app.state.core.db.val("SELECT password_hash FROM users WHERE email = 'ina@firma.de'")
    assert stored.startswith("$argon2id$")


def test_knowledge_bases_travel_with_chunks_and_vectors(paired):
    mac, pi_client, kb_id, _ = paired
    pdf = make_pdf(["Fuhrpark\n\nDienstwagen dürfen privat genutzt werden. Die Tankkarte gilt nur in Deutschland."])
    upload = mac.post(f"/api/kb/{kb_id}/documents", files=[("files", ("Fuhrpark.pdf", pdf))])
    assert upload.status_code == 200
    wait_indexed(mac, kb_id)
    second = mac.post("/api/kb", json={"name": "Vertrieb", "description": "Preise"}).json()["id"]
    mac.post(f"/api/kb/{second}/documents", files=[("files", ("Preise.pdf", make_pdf(["Preisliste 2026: Paket S 49 Euro."])))])
    wait_indexed(mac, second)

    sync(mac)
    docs = pi_client.get(f"/api/kb/{kb_id}/documents").json()["documents"]
    assert sorted(d["filename"] for d in docs) == ["Fuhrpark.pdf", "Mitarbeiterhandbuch.pdf"]
    assert all(d["status"] == "indexiert" and d["chunk_count"] > 0 for d in docs)
    hits = pi_client.post("/api/kb/search", json={"query": "Tankkarte", "kb_ids": [kb_id]})
    assert hits.status_code == 200 and "Tankkarte" in hits.text
    assert [d["filename"] for d in pi_client.get(f"/api/kb/{second}/documents").json()["documents"]] == ["Preise.pdf"]

    # Auf dem Pi gelöschte Wissensdatenbank verschwindet auch vom Mac, samt Datei
    assert pi_client.delete(f"/api/kb/{second}").status_code == 200
    sync(mac)
    assert second not in [kb["id"] for kb in mac.get("/api/kb").json()]
    assert not (mac.app.state.core.config.data_dir / "kb" / f"{second}.db").exists()


def test_test_questions_and_what_the_search_learned_travel_too(paired):
    """Roadmap T7: trained on one device, used on all of them (docs/search-training.md)."""
    import numpy as np

    from aegis.rag import suchtraining as st
    from aegis.rag.suchanpassung import Tuning

    mac, pi_client, kb_id, _ = paired
    core, pi_core = mac.app.state.core, pi_client.app.state.core
    pdf = make_pdf(["Fuhrpark\n\nDienstwagen dürfen privat genutzt werden. Die Tankkarte gilt nur in Deutschland."])
    mac.post(f"/api/kb/{kb_id}/documents", files=[("files", ("Fuhrpark.pdf", pdf))])
    wait_indexed(mac, kb_id)
    hit = mac.post("/api/kb/search", json={"query": "Tankkarte", "kb_ids": [kb_id]}).json()["hits"][0]
    st.add(core, {"id": None}, kb_id, "Wo gilt die Tankkarte?", hit["chunk_id"])
    kb = core.kb.get(kb_id)
    engine = (kb["embed_provider"], kb["embed_model"])
    weights = np.array([1, 2, 3, 0, 0, 0], np.float32)
    st.search_training(core)._save(kb_id, "aktuell", *engine, 1, Tuning(engine, weights=weights).dump(), {"kept": True})

    sync(mac)
    rows = st.questions(pi_core, kb_id)
    assert [(r["question"], r["filename"]) for r in rows] == [("Wo gilt die Tankkarte?", "Fuhrpark.pdf")]
    assert np.allclose(pi_core.kb.tuning(pi_core.kb.get(kb_id)).weights, weights)
    st.search_training(core).activate({"id": None, "role": "admin", "email": ""}, kb_id, False)
    st.remove(core, kb_id, [r["id"] for r in rows])
    sync(mac)
    assert pi_core.kb.tuning(pi_core.kb.get(kb_id)) is None and st.questions(pi_core, kb_id) == []


# --- Mac mit einem bestehenden Pi koppeln ---------------------------------------------------------
@pytest.fixture
def fresh_mac(tmp_path):
    config = Config(data_dir=tmp_path / "mac2", background=False, demo_delay=0.0)
    with TestClient(create_app(config)) as client:
        client.post("/api/auth/setup", json={"name": "Mac", "email": "mac@firma.de", "password": "Mac-Geheim-2026"})
        yield client


def connect(mac: TestClient, pi_client: TestClient, email: str = ADMIN["email"], password: str = ADMIN["password"]):
    mac.app.state.core.sync.client_factory = route_to(pi_client)
    response = mac.post("/api/sync/connect", json={"address": PI_URL, "email": email, "password": password})
    assert response.status_code == 200, response.text
    return mac.app.state.core.sync.wait_job(60)


def test_connecting_to_an_existing_pi_takes_over_its_data(admin, pi, fresh_mac):
    kb_id = fill(admin)
    move_and_pair(admin, pi)
    job = connect(fresh_mac, pi)
    assert job["state"] == "fertig", job
    assert job["server_name"] == "Nordlicht GmbH"
    # Die bisherigen Daten des Macs liegen als Sicherung daneben; angemeldet wird mit dem Konto vom Pi
    data_dir = fresh_mac.app.state.core.config.data_dir
    assert [p for p in data_dir.iterdir() if p.name.startswith("vor-uebernahme")]
    mac2 = login_as(fresh_mac.app, ADMIN)
    assert mac2.app.state.core.get("mistral_api_key") == SECRET
    assert [kb["id"] for kb in mac2.get("/api/kb").json()] == [kb_id]
    message, _ = ask(mac2, "Wie viele Tage Urlaub stehen mir zu?")
    assert "30" in message["content"]
    # Gerätegeheimnisse des Pi reisen nicht mit
    assert mac2.app.state.core.db.val("SELECT count(*) FROM sync_devices") == 0
    assert len(pi_admin(pi).get("/api/sync").json()["devices"]) == 2

    # Ab jetzt gleichen drei Seiten über den Pi ab: zweiter Mac → Pi → erster Mac
    mac2.post("/api/todos", json={"title": "Vom zweiten Mac"})
    sync(mac2)
    sync(admin)
    assert "Vom zweiten Mac" in [t["title"] for t in admin.get("/api/todos").json()]


def test_connecting_needs_an_administrator_of_the_pi(admin, pi, fresh_mac):
    fill(admin)
    move_and_pair(admin, pi)
    assert connect(fresh_mac, pi, password="falsch-falsch")["state"] == "fehler"
    assert connect(fresh_mac, pi, EMPLOYEE["email"], EMPLOYEE["password"])["message"].startswith("Koppeln dürfen nur")
    assert fresh_mac.get("/api/sync").json()["role"] == "aus"


def test_devices_must_authenticate_and_can_be_removed(paired):
    mac, pi_client, _, _ = paired
    anonymous = TestClient(pi_client.app)
    assert anonymous.get("/api/sync/changes", params={"db": "main"}).status_code == 401
    assert anonymous.get("/api/sync/changes", params={"db": "main"},
                         headers={"Authorization": "Aegis-Sync abc:def"}).status_code == 401
    assert anonymous.post("/api/sync/snapshot").status_code == 401
    assert login_as(pi_client.app, EMPLOYEE).get("/api/sync").status_code == 403

    device = pi_client.get("/api/sync").json()["devices"][0]
    assert pi_client.delete(f"/api/sync/devices/{device['id']}").status_code == 200
    response = mac.post("/api/sync/now")
    assert response.status_code == 401
    assert "nicht (mehr) gekoppelt" in mac.get("/api/sync").json()["client"]["last_error"]


def test_unreachable_pi_keeps_the_mac_working(paired):
    mac, _, _, _ = paired
    core = mac.app.state.core

    def offline(base):
        raise OSError("Netz weg")

    core.sync.client_factory = offline
    mac.post("/api/todos", json={"title": "Offline geschrieben"})
    response = mac.post("/api/sync/now")
    assert response.status_code == 503 and "lokal weiter" in response.json()["detail"]
    status = mac.get("/api/sync").json()["client"]
    assert status["pending"] >= 1 and status["last_error"]
    assert [t["title"] for t in mac.get("/api/todos").json()] == ["Offline geschrieben"]


def test_disconnect_keeps_the_data(paired):
    mac, _, _, _ = paired
    assert mac.post("/api/sync/disconnect").json()["role"] == "aus"
    assert mac.app.state.core.db.val("SELECT count(*) FROM sync_client") == 0
    assert len(mac.get("/api/conversations").json()) == 1
    assert mac.post("/api/sync/now").status_code == 409


def test_only_the_pi_runs_reminders_when_paired(paired):
    mac, _, _, _ = paired
    assert mac.app.state.core.sync.is_client() is True


def test_snapshot_manifest_is_sealed_with_the_device_secret(paired):
    mac, pi_client, _, _ = paired
    mac_core = mac.app.state.core
    device = pi_client.app.state.core.db.one("SELECT id FROM sync_devices")
    secret = mac_core.keys.decrypt(mac_core.db.val("SELECT secret FROM sync_client"))
    headers = {"Authorization": f"Aegis-Sync {device['id']}:{secret}"}
    offer = TestClient(pi_client.app).post("/api/sync/snapshot", headers=headers).json()
    assert "transfer_key" not in json.dumps(offer)
    manifest = json.loads(FieldCipher(secret).open(offer["manifest"], "snapshot"))
    assert manifest["files"][0]["name"] == "aegis.db" and "main" in manifest["seqs"]
    with pytest.raises(SyncError):
        FieldCipher("falsches-geheimnis").open(offer["manifest"], "snapshot")
    other = TestClient(pi_client.app).get(f"/api/sync/snapshot/{offer['token']}/files/0")
    assert other.status_code == 401
    assert TestClient(pi_client.app).delete(f"/api/sync/snapshot/{offer['token']}", headers=headers).status_code == 200


def test_same_unique_row_on_both_sides_is_merged_not_duplicated(paired):
    mac, pi_client, _, _ = paired
    sql = ("INSERT INTO skills(slug, name, description, instructions, created_at) "
           "VALUES('angebot', ?, 'Angebote', 'Schreibe ein Angebot.', 1)")
    mac.app.state.core.db.x(sql, ("Angebot (Mac)",))
    pi_client.app.state.core.db.x(sql, ("Angebot (Pi)",))
    totals = sync(mac)
    assert totals["conflicts"] == 0
    for side in (mac, pi_client):
        assert side.app.state.core.db.val("SELECT count(*) FROM skills WHERE slug = 'angebot'") == 1
    # Spätere Änderungen an der zusammengeführten Zeile kommen weiter an
    mac.app.state.core.db.x("UPDATE skills SET name = 'Angebot' WHERE slug = 'angebot'")
    sync(mac)
    assert pi_client.app.state.core.db.val("SELECT name FROM skills WHERE slug = 'angebot'") == "Angebot"


def test_notifications_from_the_mac_reach_the_iphone_via_the_pi(paired, monkeypatch):
    mac, pi_client, _, _ = paired
    sent = []
    monkeypatch.setattr(pi_client.app.state.core.push, "send", lambda user_id, text, link="", **_: sent.append(text))
    mac_core = mac.app.state.core
    user_id = mac_core.db.val("SELECT id FROM users WHERE email = ?", (EMPLOYEE["email"],))
    mac_core.notify(user_id, "Neue Aufgabe für dich", push=False)
    sync(mac)
    assert sent == ["Neue Aufgabe für dich"]
    # Umgekehrt schickt der Mac keine Mitteilungen für Benachrichtigungen vom Pi (das hat der Pi schon getan)
    mac_sent = []
    monkeypatch.setattr(mac_core.push, "send", lambda *a, **k: mac_sent.append(a))
    pi_client.app.state.core.notify(user_id, "Erinnerung vom Pi", push=False)
    sync(mac)
    assert mac_sent == []
    assert "Erinnerung vom Pi" in [n["text"] for n in login_as(mac.app, EMPLOYEE).get("/api/notifications").json()["items"]]


def test_children_arriving_before_their_parent_wait_for_it(paired):
    from aegis.sync import apply_changes, export_changes

    mac, pi_client, _, _ = paired
    mac_core, pi_core = mac.app.state.core, pi_client.app.state.core
    since = int(mac_core.db.val("SELECT seq FROM sync_meta"))
    ask(mac, "Gibt es eine Kernarbeitszeit?")
    cipher = FieldCipher("test")
    changes = export_changes(mac_core.db, "main", since, exclude_src="-", keys=mac_core.keys, cipher=cipher)["changes"]
    messages = [c for c in changes if c["t"] == "messages"]
    rest = [c for c in changes if c["t"] != "messages"]
    first = apply_changes(pi_core.db, "main", messages, src="test", keys=pi_core.keys, cipher=cipher)
    assert first.deferred == len(messages) == 2 and first.applied == 0
    second = apply_changes(pi_core.db, "main", rest, src="test", keys=pi_core.keys, cipher=cipher)
    assert second.deferred == 0 and second.applied == len(rest) + 2
    assert pi_core.db.val("SELECT count(*) FROM sync_pending") == 0


def test_own_sidebar_travels_between_devices(paired):
    """Linke Spalte (aegis/navigation.py): auf dem Mac angepasst, auf dem iPhone (über den Pi) gleich – und zurück."""
    mac, pi_client, _, _ = paired
    assert mac.put("/api/navigation", json={"pinned": ["chat", "profil", "wissen"]}).status_code == 200
    sync(mac)
    assert pi_client.get("/api/navigation").json()["pinned"] == ["chat", "profil", "wissen"]
    pi_client.put("/api/navigation", json={"pinned": ["wissen", "chat"]})
    sync(mac)
    assert mac.get("/api/navigation").json()["pinned"] == ["wissen", "chat"]
    pi_client.delete("/api/navigation")  # zurücksetzen gilt auch überall
    sync(mac)
    assert mac.get("/api/navigation").json()["custom"] is False
