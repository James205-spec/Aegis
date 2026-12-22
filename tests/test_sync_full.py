"""Vollständiger Abgleich (0.39.0): Große WhatsApp-Chats kommen ganz auf dem Pi an, und „Alles nachholen“ liefert
früher verlorene Bestände in beide Richtungen nach (aegis/sync.py)."""
from __future__ import annotations

import datetime as dt

import pytest
from fastapi.testclient import TestClient

from aegis.sync import FieldCipher, apply_changes, export_changes, quiet

from . import social_fixtures as fx
from . import wadb_fixtures as wf
from .conftest import make_kb, make_pdf, wait_indexed
from .test_social import import_all, upload, wa  # noqa: F401 – Fixture
from .test_social_auto import container, run, select, setup_mac  # noqa: F401 – Fixture
from .test_sync import PI_URL, fill, move_and_pair, pi, pi_admin, route_to, sync  # noqa: F401 – Fixture

SOCIAL = ["social_contacts", "social_chats", "social_messages", "social_media", "social_profiles", "social_sources",
          "social_source_chats"]


def big_export(count: int, name: str = "Kollege Bernd") -> tuple[str, bytes]:
    start = dt.datetime(2022, 1, 3, 8, 0)
    lines = [(start + dt.timedelta(minutes=7 * i), fx.ME if i % 2 else name, f"Nachricht {i} an {name}")
             for i in range(count)]
    return f"WhatsApp Chat mit {name}.txt", fx._render(lines, ios=True).encode()


def import_big(client: TestClient, count: int, name: str = "Kollege Bernd") -> dict:
    file_name, data = big_export(count, name)
    preview = upload(client, file_name, data)
    response = client.post(f"/api/whatsapp/import/{preview['token']}", json={"me_name": fx.ME, "relation": "kollegen"})
    assert response.status_code == 200, response.text
    return response.json()


def counts(client: TestClient, tables=SOCIAL) -> dict[str, int]:
    db = client.app.state.core.db
    return {t: db.val(f"SELECT count(*) FROM {t}") for t in tables}


def lose(client: TestClient, where: str, params=()) -> int:
    """Stellt den alten Fehler nach: Zeilen, die nie angekommen sind (weder Zeile noch Kennung auf dieser Seite)."""
    db = client.app.state.core.db
    ids = [r["id"] for r in db.q(f"SELECT id FROM social_messages WHERE {where}", params)]
    with quiet(db):
        for message_id in ids:
            db.x("DELETE FROM sync_rows WHERE tbl = 'social_messages' AND pk = ?", (str(message_id),))
            db.x("DELETE FROM social_messages WHERE id = ?", (message_id,))
    return len(ids)


def full(client: TestClient) -> dict:
    response = client.post("/api/sync/full")
    assert response.status_code == 200, response.text
    job = client.app.state.core.sync.wait_full(120)
    assert job["state"] == "fertig", job
    return client.get("/api/sync/full").json()


@pytest.fixture
def paired_wa(wa, pi):  # noqa: F811
    fill(wa)
    move_and_pair(wa, pi)
    return wa, pi_admin(pi)


# --- Große Chats: nichts geht mehr verloren ---------------------------------------------------------
def test_big_whatsapp_chat_arrives_completely(paired_wa):
    """12.000 Nachrichten = 30 Pakete. Früher verwarf der Pi alles, was länger als 20 Pakete auf den Chat wartete –
    nachgestellt kamen nur 8.004 von 12.001 Nachrichten an, die ältesten fehlten."""
    mac, pi_client = paired_wa
    chat = import_big(mac, 12000)
    totals = sync(mac)
    assert totals["conflicts"] == 0
    assert counts(pi_client) == counts(mac)
    pi_db = pi_client.app.state.core.db
    assert pi_db.val("SELECT count(*) FROM sync_pending") == 0, "nichts musste auf den Chat warten"
    oldest = pi_db.val("SELECT text FROM social_messages WHERE chat_id = ? AND sender != '' AND text LIKE 'Nachricht %' "
                       "ORDER BY ts LIMIT 1", (chat["id"],))
    assert oldest == "Nachricht 0 an Kollege Bernd"
    # Der Chat zeigt auf dem Pi (iPhone) dieselbe Zahl wie auf dem Mac
    on_pi = pi_client.get(f"/api/whatsapp/chats/{chat['id']}").json()
    assert on_pi["message_count"] == mac.get(f"/api/whatsapp/chats/{chat['id']}").json()["message_count"] >= 12000
    assert sync(mac)["sent"] == 0


def test_parents_travel_before_their_children(paired_wa, monkeypatch):
    import aegis.sync

    mac, pi_client = paired_wa
    mac_core = mac.app.state.core
    since = int(mac_core.db.val("SELECT seq FROM sync_meta"))
    import_big(mac, 30)
    cipher = FieldCipher("test")
    # Erstes Paket: nur die ersten 10 Nachrichten – der Chat (Zeile mit höherer Nummer) und sein Kontakt reisen mit
    first_seq = int(mac_core.db.val("SELECT min(seq) FROM sync_rows WHERE tbl = 'social_messages' AND seq > ?", (since,)))
    # Was vor der ersten Nachricht entstand (Kontakt), ist schon auf dem Pi
    earlier = [c for c in export_changes(mac_core.db, "main", since, exclude_src="-", keys=mac_core.keys,
                                         cipher=cipher)["changes"] if c["s"] < first_seq]
    apply_changes(pi_client.app.state.core.db, "main", earlier, src="test", keys=pi_client.app.state.core.keys,
                  cipher=cipher)
    monkeypatch.setattr(aegis.sync, "BATCH_ROWS", 10)
    batch = export_changes(mac_core.db, "main", first_seq - 1, exclude_src="-", keys=mac_core.keys, cipher=cipher)
    tables = [c["t"] for c in batch["changes"]]
    assert tables.count("social_messages") == 10 and batch["more"]
    assert tables.index("social_chats") < tables.index("social_messages")
    result = apply_changes(pi_client.app.state.core.db, "main", batch["changes"], src="test",
                           keys=pi_client.app.state.core.keys, cipher=cipher)
    assert result.deferred == 0


def test_waiting_rows_are_kept_for_days_not_twenty_rounds(paired_wa):
    mac, pi_client = paired_wa
    mac_core, pi_core = mac.app.state.core, pi_client.app.state.core
    since = int(mac_core.db.val("SELECT seq FROM sync_meta"))
    import_big(mac, 5)
    cipher = FieldCipher("test")
    changes = export_changes(mac_core.db, "main", since, exclude_src="-", keys=mac_core.keys, cipher=cipher)["changes"]
    messages = [c for c in changes if c["t"] == "social_messages"]
    rest = [c for c in changes if c["t"] != "social_messages"]
    apply_changes(pi_core.db, "main", messages, src="test", keys=pi_core.keys, cipher=cipher)
    for _ in range(30):  # 30 leere Durchgänge – früher war nach 20 Schluss
        apply_changes(pi_core.db, "main", [], src="test", keys=pi_core.keys, cipher=cipher)
    assert pi_core.db.val("SELECT count(*) FROM sync_pending") == len(messages)
    result = apply_changes(pi_core.db, "main", rest, src="test", keys=pi_core.keys, cipher=cipher)
    assert result.deferred == 0 and pi_core.db.val("SELECT count(*) FROM sync_pending") == 0
    chat_id = next(c["g"] for c in rest if c["t"] == "social_chats")[len("t:social_chats:"):]
    assert pi_core.db.val("SELECT count(*) FROM social_messages WHERE chat_id = ?", (chat_id,)) == len(messages)


# --- Alles nachholen -------------------------------------------------------------------------------
def test_full_check_brings_lost_whatsapp_messages_to_the_pi(paired_wa, container):  # noqa: F811
    mac, pi_client = paired_wa
    import_all(mac)
    source = setup_mac(mac, container)
    run(mac, source["id"])
    select(mac, source["id"], **{wf.MAMA: "familie", wf.LEA: "freunde", wf.FAMILY: "familie"})
    run(mac, source["id"])
    sync(mac)
    expected = counts(mac)
    assert counts(pi_client) == expected
    # So sah es nach dem alten Fehler aus: Auf dem Pi fehlen die ältesten Nachrichten mehrerer Chats
    lost = lose(pi_client, "id IN (SELECT id FROM social_messages ORDER BY ts LIMIT 700)")
    assert lost == 700 and counts(pi_client)["social_messages"] == expected["social_messages"] - 700
    assert sync(mac)["sent"] == 0, "der normale Abgleich merkt davon nichts"

    status = full(mac)
    assert status["last_result"]["sent"] == 700
    assert status["last_result"]["databases"]["main"]["tables"] == {"social_messages": 700}
    assert "social_messages" not in status["last_result"]["databases"]["main"]["fetched_tables"]
    assert counts(pi_client) == expected
    # Ein zweites Mal findet nichts mehr
    again = full(mac)
    assert again["last_result"]["sent"] == 0 and again["last_result"]["fetched"] == 0
    assert mac.get("/api/sync").json()["full"]["last_full"]


def test_full_check_fetches_what_the_mac_is_missing(paired_wa):
    mac, pi_client = paired_wa
    import_big(pi_client, 600, "Oma Hilde")  # auf dem iPhone (Pi) importiert
    sync(mac)
    assert counts(mac) == counts(pi_client)
    lose(mac, "1 = 1")
    assert counts(mac)["social_messages"] == 0
    status = full(mac)
    assert status["last_result"]["databases"]["main"]["fetched_tables"]["social_messages"] == 601
    assert status["last_result"]["sent"] == 0
    assert counts(mac) == counts(pi_client)


def test_full_check_also_repairs_knowledge_bases(paired_wa):
    mac, pi_client = paired_wa
    kb_id = make_kb(mac, "Lukas")
    sync(mac)
    # Früher: Der Pi kannte die Datenbank nicht → jeder Abgleich brach ab. Heute wird sie übersprungen …
    pi_core = pi_client.app.state.core
    pi_core.kb.close()
    with quiet(pi_core.db):
        pi_core.db.x("DELETE FROM knowledge_bases WHERE id = ?", (kb_id,))
        pi_core.db.x("DELETE FROM sync_rows WHERE gid = ?", (f"t:knowledge_bases:{kb_id}",))
    (pi_core.config.data_dir / "kb" / f"{kb_id}.db").unlink(missing_ok=True)
    mac.post(f"/api/kb/{kb_id}/documents", files=[("files", ("Brief.pdf", make_pdf(["Lieber Lukas, danke für alles."])))])
    wait_indexed(mac, kb_id)
    assert sync(mac)["ok"] is True
    assert kb_id not in [kb["id"] for kb in pi_client.get("/api/kb").json()]
    # … und „Alles nachholen“ bringt Datenbank samt Dokument und Vektoren hinterher
    status = full(mac)
    assert status["last_result"]["sent"] >= 2
    docs = pi_client.get(f"/api/kb/{kb_id}/documents").json()["documents"]
    on_mac = mac.get(f"/api/kb/{kb_id}/documents").json()["documents"]
    view = lambda items: sorted((d["filename"], d["status"], d["chunk_count"]) for d in items)  # noqa: E731
    assert view(docs) == view(on_mac) and "Brief.pdf" in [d["filename"] for d in docs]
    assert any(d["chunk_count"] > 0 for d in docs), "Abschnitte und Vektoren reisen mit"



def test_full_check_runs_by_itself_once_after_the_update(paired_wa):
    mac, pi_client = paired_wa
    service = mac.app.state.core.sync
    assert service.full_due() is True  # noch nie vollständig verglichen
    service.full_check()
    assert service.full_due() is False
    service.db.x("UPDATE sync_client SET full_version = 0")
    assert service.full_due() is True  # ein Update, das einen neuen Vergleich verlangt


def test_full_check_explains_an_old_pi(paired_wa, monkeypatch):
    mac, pi_client = paired_wa
    real = route_to(pi_client)

    def old_pi(base):
        client = real(base)
        original = client.get

        def get(url, *args, **kwargs):
            if url == "/api/sync/inventory":
                return client.request("GET", "/api/gibt-es-nicht")
            return original(url, *args, **kwargs)

        client.get = get
        return client

    mac.app.state.core.sync.client_factory = old_pi
    response = mac.post("/api/sync/full")
    assert response.status_code == 200
    job = mac.app.state.core.sync.wait_full(30)
    assert job["state"] == "fehler" and "aktualisiert sich selbst" in job["message"]
    assert mac.app.state.core.sync.full_due() is False, "erst in einer Stunde erneut"


def test_inventory_and_fetch_need_a_paired_device(pi):  # noqa: F811
    assert pi.get("/api/sync/inventory", params={"db": "main"}).status_code == 401
    assert pi.post("/api/sync/fetch", params={"db": "main"}, json={"gids": []}).status_code == 401
    assert pi.post("/api/sync/full").status_code == 401  # nur angemeldete Administratoren


def test_chat_tool_can_fetch_everything(paired_wa):
    import asyncio

    from aegis.agent.control import sync_control
    from aegis.agent.tools import ToolContext

    mac, pi_client = paired_wa
    import_big(mac, 50)
    sync(mac)
    lose(pi_client, "1 = 1")
    core = mac.app.state.core
    user = core.db.one("SELECT * FROM users WHERE role = 'admin' ORDER BY id LIMIT 1")
    ctx = ToolContext(core=core, user=user)
    result = asyncio.run(sync_control(ctx, action="alles_nachholen"))
    assert result["erledigt"].startswith("Alles nachgeholt"), result
    assert result["an_den_server"] == 51
    assert counts(pi_client) == counts(mac)
    status = asyncio.run(sync_control(ctx, action="status"))
    assert status["vollstaendig_geprueft"]
