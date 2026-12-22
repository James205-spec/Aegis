"""Skills-Seite 2026-12-10: Konnektoren, Wallets/Konto mit Geldsperre, Tresor – verschlüsselt und für die KI unzugänglich."""
from __future__ import annotations

import asyncio
import json

import pytest

from aegis.agent.tools import TOOLS_BY_NAME, ToolContext, tools_for
from aegis.sync import ENCRYPTED_PREFIX, EXCLUDED_TABLES
from aegis.tresor import evm, geldsperre, vault

from . import tresor_fixtures as fx
from .conftest import ADMIN, EMPLOYEE, login_as, make_user

SLACK = "xoxb-test-1234567890"
KEY = "4c0883a69102937d6231471b5dbb6204fe5129617082792ae468d01a3f362318"
FRIEND = "0x2c7536E3605D9C16a7a3D7b1898e529396a65c23"


@pytest.fixture
def tresor(admin, core):
    core.http_transport = fx.transport()
    fx.SENT.clear()
    fx.STATE.update(nonce=3, price_down=False)
    geldsperre_reset()
    assert admin.post("/api/tresor/entsperren", json={"password": ADMIN["password"]}).status_code == 200
    return admin


def geldsperre_reset():
    from aegis.tresor import wallets

    wallets._prices.clear()


def _ctx(core, channel="web", conversation="c1", role="admin"):
    user = core.db.one("SELECT * FROM users WHERE role = ?", (role,))
    return ToolContext(core=core, user=user, channel=channel, conversation_id=conversation)


def _say(core, conversation, text):
    user = core.db.one("SELECT id FROM users WHERE role = 'admin'")
    if not core.db.one("SELECT 1 FROM conversations WHERE id = ?", (conversation,)):
        core.db.x("INSERT INTO conversations(id, user_id, title, created_at, updated_at) VALUES(?,?,?,?,?)",
                  (conversation, user["id"], "Test", 0, 0))
    core.db.x("INSERT INTO messages(conversation_id, role, content, created_at) VALUES(?,?,?,?)",
              (conversation, "user", text, 0))


def run(coro):
    return asyncio.get_event_loop().run_until_complete(coro) if False else asyncio.run(coro)


# --- Tresor --------------------------------------------------------------------------------------------------------
def test_secrets_need_password_and_never_come_back(tresor, client, core):
    client.post("/api/tresor/sperren")
    locked = client.post("/api/tresor/konnektoren", json={"type": "slack", "values": {"token": SLACK}})
    assert locked.status_code == 423
    wrong = client.post("/api/tresor/entsperren", json={"password": "falsch"})
    assert wrong.status_code == 403
    assert client.post("/api/tresor/entsperren", json={"password": ADMIN["password"]}).status_code == 200
    made = client.post("/api/tresor/konnektoren", json={"type": "slack", "name": "Slack Firma",
                                                        "values": {"token": SLACK, "channel": "#allgemein"}})
    assert made.status_code == 200, made.text
    data = made.json()
    assert data["secrets"]["fields"] == ["token"] and data["secrets"]["hint"] == "…7890"
    assert data["config"] == {"channel": "#allgemein"}
    everything = json.dumps([client.get("/api/tresor").json(), client.get("/api/tresor/tresor").json()])
    assert SLACK not in everything
    raw = core.db.val("SELECT value FROM vault_secrets WHERE owner = ?", (f"konnektor:{data['id']}",))
    assert raw.startswith(ENCRYPTED_PREFIX) and SLACK not in raw  # verschlüsselt, reist verschlüsselt im Abgleich
    assert "vault_secrets" not in EXCLUDED_TABLES and "vault_local" in EXCLUDED_TABLES


def test_redact_hides_secrets_and_master_key(tresor, core):
    vault.put(core, "konnektor:x", {"token": "sk-live-ABCDEFGH12345678"}, name="Test")
    text = json.dumps({"echo": "Bearer sk-live-ABCDEFGH12345678", "key": core.keys._master.hex().upper()})
    out = vault.redact(core, text)
    assert "sk-live" not in out and core.keys._master.hex() not in out.lower() and out.count("[Tresor]") == 2


def test_employee_sees_no_secrets_and_cannot_write(tresor, client, core):
    make_user(client, EMPLOYEE)
    worker = login_as(client.app, EMPLOYEE)
    assert worker.post("/api/tresor/entsperren", json={"password": EMPLOYEE["password"]}).status_code == 403
    client.post("/api/tresor/konnektoren", json={"type": "slack", "values": {"token": SLACK}, "everyone": True})
    view = worker.get("/api/tresor").json()
    assert view["connectors"] and "secrets" not in view["connectors"][0] and "wallets" not in view


# --- Konnektoren ---------------------------------------------------------------------------------------------------
def test_slack_connector_via_tool_with_confirmation(tresor, client, core):
    client.post("/api/tresor/konnektoren", json={"type": "slack", "name": "Slack", "values": {"token": SLACK,
                                                                                              "channel": "#allgemein"}})
    check = client.post(f"/api/tresor/konnektoren/{core.db.val('SELECT id FROM connectors')}/pruefen").json()
    assert check["status"] == "ok"
    tool = TOOLS_BY_NAME["konnektor"]
    ctx = _ctx(core)
    listed = run(tool.handler(ctx, aktion="liste"))
    assert listed["konnektoren"][0]["dienst"] == "Slack" and SLACK not in json.dumps(listed)
    _say(core, "c1", "Schreib ins Slack: Lieferung kommt Dienstag")
    ask = run(tool.handler(ctx, aktion="ausfuehren", konnektor="Slack", befehl="nachricht",
                           werte={"text": "Lieferung kommt Dienstag"}))
    assert ask.get("rueckfrage") and not [s for s in fx.SENT if s["kind"] == "slack"]
    _say(core, "c1", "ja")
    done = run(tool.handler(ctx, aktion="ausfuehren", konnektor="Slack", befehl="nachricht",
                            werte={"text": "Lieferung kommt Dienstag"}, bestaetigung=True))
    assert done["ergebnis"]["ok"] is True
    sent = [s for s in fx.SENT if s["kind"] == "slack"][0]
    assert sent == {"kind": "slack", "channel": "#allgemein", "text": "Lieferung kommt Dienstag"}


def test_rest_api_stays_on_its_host_and_echo_is_redacted(tresor, client, core):
    made = client.post("/api/tresor/konnektoren", json={"type": "rest", "name": "Kunden-API", "values": {
        "base_url": "https://api.beispiel.de/v1", "auth_type": "header", "auth_name": "X-API-Key",
        "secret": "geheim-api-schluessel-42", "methods": "lesen"}}).json()
    out = client.post(f"/api/tresor/konnektoren/{made['id']}/ausfuehren",
                      json={"action": "anfrage", "params": {"pfad": "/kunden", "abfrage": {"suche": "polar"}}}).json()
    assert out["ergebnis"]["kunden"][0]["name"] == "Polarstern GmbH"
    assert out["ergebnis"]["echo_auth"] == "[Tresor]"
    assert fx.SENT[-1]["url"] == "https://api.beispiel.de/v1/kunden?suche=polar"
    for path in ("https://evil.example/x", "//evil.example/x", "/../../x", "@evil.example/"):
        bad = client.post(f"/api/tresor/konnektoren/{made['id']}/ausfuehren",
                          json={"action": "anfrage", "params": {"pfad": path}})
        assert bad.status_code == 422, path
    post = client.post(f"/api/tresor/konnektoren/{made['id']}/ausfuehren",
                       json={"action": "anfrage", "params": {"methode": "POST", "pfad": "/kunden"}})
    assert post.status_code == 422 and "nur Lesen" in post.json()["detail"]


def test_github_wrong_token_marks_error_and_calendar_reads_events(tresor, client, core):
    gh = client.post("/api/tresor/konnektoren", json={"type": "github", "values": {"token": "falsch-0123456789"}}).json()
    assert client.post(f"/api/tresor/konnektoren/{gh['id']}/pruefen").json()["status"] == "fehler"
    client.put(f"/api/tresor/konnektoren/{gh['id']}", json={"values": {"token": "github_pat_richtig_123456"}})
    assert client.post(f"/api/tresor/konnektoren/{gh['id']}/pruefen").json()["status"] == "ok"
    cal = client.post("/api/tresor/konnektoren", json={"type": "kalender", "values": {
        "ical": "https://calendar.google.com/calendar/ical/x/private-abc/basic.ics"}}).json()
    events = client.post(f"/api/tresor/konnektoren/{cal['id']}/ausfuehren",
                         json={"action": "termine", "params": {"tage": 7}}).json()["ergebnis"]["termine"]
    assert [e["titel"] for e in events] == ["Abstimmung Polarstern", "Zahnarzt", "Team-Frühstück"]


def test_connector_rights_employee_and_telegram(tresor, client, core):
    make_user(client, EMPLOYEE)
    made = client.post("/api/tresor/konnektoren", json={"type": "slack", "values": {"token": SLACK},
                                                        "telegram": False}).json()
    employee = _ctx(core, role="mitarbeiter")
    assert "konnektor" not in {t.name for t in tools_for(employee)}
    assert "konnektor" not in {t.name for t in tools_for(_ctx(core, channel="telegram"))}
    assert "konnektor" in {t.name for t in tools_for(_ctx(core))}
    client.post("/api/tresor/sperren")
    widen = client.put(f"/api/tresor/konnektoren/{made['id']}", json={"everyone": True, "telegram": False})
    assert widen.status_code == 423  # Rechte erweitern nur mit Passwort


# --- Wallets & Geldsperre ------------------------------------------------------------------------------------------
def _wallet(client, **limits):
    body = {"kind": "evm", "name": "Ægis-Wallet", "network": "base", "private_key": KEY,
            "limits": {"pro_zahlung": 25, "pro_tag": 40, "pro_monat": 200, "freigabe_ab": 10, **limits}}
    response = client.post("/api/tresor/wallets", json=body)
    assert response.status_code == 200, response.text
    return response.json()


def test_wallet_created_key_stays_in_vault(tresor, client, core):
    made = _wallet(client)
    assert made["address"] == evm.address_of(bytes.fromhex(KEY)) and made["has_key"]
    assert KEY not in json.dumps(client.get("/api/tresor").json()) and KEY not in json.dumps(
        client.get(f"/api/tresor/wallets/{made['id']}").json())
    balance = client.get(f"/api/tresor/wallets/{made['id']}/kontostand").json()
    assert {p["asset"]: p["amount"] for p in balance["posten"]} == {"ETH": "0.05", "USDC": "125.5"}
    assert balance["eur"] == round(0.05 * 3000 + 125.5 * 0.92, 2)
    fresh = client.post("/api/tresor/wallets", json={"kind": "evm", "network": "sepolia"}).json()
    assert evm.valid_address(fresh["address"]) and fresh["test"]
    # Schlüssel zur Sicherung: nur mit Passwort, steht im Protokoll
    assert client.post(f"/api/tresor/wallets/{made['id']}/schluessel", json={"password": "x"}).status_code == 403
    shown = client.post(f"/api/tresor/wallets/{made['id']}/schluessel", json={"password": ADMIN["password"]}).json()
    assert shown["private_key"] == "0x" + KEY
    assert core.db.val("SELECT count(*) FROM audit_log WHERE action = 'wallet_schluessel_export'") == 1


def test_payment_asks_signs_and_counts(tresor, client, core):
    made = _wallet(client)
    tool = TOOLS_BY_NAME["wallet"]
    ctx = _ctx(core, conversation="w1")
    _say(core, "w1", "Zahl 12 USDC an Anna für die Domain")
    ask = run(tool.handler(ctx, aktion="zahlen", wallet="Ægis-Wallet", betrag="12", waehrung="USDC",
                           empfaenger=FRIEND, empfaenger_name="Anna", zweck="Domain"))
    assert ask.get("rueckfrage") and "11,04 €" in ask["rueckfrage"]  # 12 USDC × 0,92 über der Freigabe-Grenze 10 €
    _say(core, "w1", "ja, zahlen")
    paid = run(tool.handler(ctx, aktion="zahlen", wallet="Ægis-Wallet", betrag="12", waehrung="USDC",
                            empfaenger=FRIEND, empfaenger_name="Anna", zweck="Domain", bestaetigung=True))
    assert paid["ok"] and paid["eur"] == 11.04 and paid["link"].startswith("https://basescan.org/tx/0x")
    raw = bytes.fromhex(fx.SENT[-1]["raw"][2:])
    assert raw[0] == 2 and bytes.fromhex(FRIEND[2:].lower()) in raw and (12_000_000).to_bytes(32, "big") in raw
    small = run(tool.handler(ctx, aktion="zahlen", wallet="Ægis-Wallet", betrag="5", waehrung="USDC", empfaenger=FRIEND))
    assert small["ok"]  # 4,60 € < 10 € Freigabe-Grenze → ohne Rückfrage
    use = geldsperre.usage(core, core.db.one("SELECT * FROM wallets WHERE id = ?", (made["id"],)))
    assert use["heute"] == 15.64 and use["stunde_anzahl"] == 2


def test_limit_breach_locks_wallet_and_hides_tool(tresor, client, core):
    made = _wallet(client, pro_tag=15, freigabe_ab=100)
    tool = TOOLS_BY_NAME["wallet"]
    ctx = _ctx(core)
    assert run(tool.handler(ctx, aktion="zahlen", wallet="Ægis-Wallet", betrag="10", waehrung="USDC", empfaenger=FRIEND))["ok"]
    blocked = run(tool.handler(ctx, aktion="zahlen", wallet="Ægis-Wallet", betrag="10", waehrung="USDC",
                               empfaenger=FRIEND))
    assert blocked["gesperrt"] and "Tagesgrenze" in blocked["fehler"]
    row = core.db.one("SELECT * FROM wallets WHERE id = ?", (made["id"],))
    assert row["locked"] == 1 and len([s for s in fx.SENT if s["kind"] == "tx"]) == 1
    again = run(tool.handler(ctx, aktion="zahlen", wallet="Ægis-Wallet", betrag="0.01", waehrung="USDC",
                             empfaenger=FRIEND))
    assert "gesperrt" in again["fehler"] and len([s for s in fx.SENT if s["kind"] == "tx"]) == 1
    assert core.db.val("SELECT count(*) FROM notifications WHERE text LIKE 'Geldsperre%'") >= 1
    # Entsperren nur mit entsperrtem Tresor (Passwort), nie über ein Werkzeug
    client.post("/api/tresor/sperren")
    assert client.post(f"/api/tresor/wallets/{made['id']}/entsperren").status_code == 423
    client.post("/api/tresor/entsperren", json={"password": ADMIN["password"]})
    assert client.post(f"/api/tresor/wallets/{made['id']}/entsperren").json()["locked"] == 0
    assert not any("entsperr" in json.dumps(t.parameters) for t in tools_for(ctx) if t.name == "wallet")


def test_hour_rate_and_recipient_list(tresor, client, core):
    _wallet(client, pro_stunde_anzahl=1, freigabe_ab=100, nur_empfaenger=True,
            empfaenger=[{"name": "Anna", "adresse": FRIEND}])
    tool = TOOLS_BY_NAME["wallet"]
    ctx = _ctx(core)
    other = "0x" + "11" * 20
    stranger = run(tool.handler(ctx, aktion="zahlen", wallet="Ægis-Wallet", betrag="1", waehrung="USDC", empfaenger=other))
    assert "nicht auf der Liste" in stranger["fehler"]
    assert run(tool.handler(ctx, aktion="zahlen", wallet="Ægis-Wallet", betrag="1", waehrung="USDC", empfaenger=FRIEND))["ok"]
    second = run(tool.handler(ctx, aktion="zahlen", wallet="Ægis-Wallet", betrag="1", waehrung="USDC", empfaenger=FRIEND))
    assert second["gesperrt"] and "Stunde" in second["fehler"]


def test_notaus_no_price_and_client_refuse(tresor, client, core, monkeypatch):
    _wallet(client, freigabe_ab=100)
    tool = TOOLS_BY_NAME["wallet"]
    ctx = _ctx(core)
    assert run(tool.handler(ctx, aktion="notaus"))["ok"]
    stopped = run(tool.handler(ctx, aktion="zahlen", wallet="Ægis-Wallet", betrag="1", waehrung="USDC", empfaenger=FRIEND))
    assert "Notaus" in stopped["fehler"]
    client.post("/api/tresor/sperren")
    assert client.put("/api/tresor/notaus", json={"on": False}).status_code == 423
    client.post("/api/tresor/entsperren", json={"password": ADMIN["password"]})
    assert client.put("/api/tresor/notaus", json={"on": False}).json() == {"notaus": False}
    fx.STATE["price_down"] = True
    geldsperre_reset()
    no_price = run(tool.handler(ctx, aktion="zahlen", wallet="Ægis-Wallet", betrag="1", waehrung="USDC", empfaenger=FRIEND))
    assert "Kurs" in no_price["fehler"]
    fx.STATE["price_down"] = False
    monkeypatch.setattr(core.sync, "is_client", lambda: True)
    mac = run(tool.handler(ctx, aktion="zahlen", wallet="Ægis-Wallet", betrag="1", waehrung="USDC", empfaenger=FRIEND))
    assert "nur der Ægis-Server" in mac["fehler"]
    assert not [s for s in fx.SENT if s["kind"] == "tx"]


def test_loosening_limits_needs_password_tightening_not(tresor, client, core):
    made = _wallet(client)
    client.post("/api/tresor/sperren")
    tighter = client.put(f"/api/tresor/wallets/{made['id']}", json={"limits": {"pro_tag": 20}})
    assert tighter.status_code == 200 and tighter.json()["usage"]["grenzen"]["pro_tag"] == 20
    looser = client.put(f"/api/tresor/wallets/{made['id']}", json={"limits": {"pro_tag": 500}})
    assert looser.status_code == 423
    off = client.put(f"/api/tresor/wallets/{made['id']}", json={"enabled": False})
    assert off.status_code == 200 and off.json()["enabled"] == 0
    assert client.put(f"/api/tresor/wallets/{made['id']}", json={"enabled": True}).status_code == 423


def test_wallet_tool_only_for_admins_and_telegram_opt_in(tresor, client, core):
    _wallet(client)
    make_user(client, EMPLOYEE)
    assert "wallet" not in {t.name for t in tools_for(_ctx(core, role="mitarbeiter"))}
    assert "wallet" not in {t.name for t in tools_for(_ctx(core, channel="telegram"))}
    assert "wallet" in {t.name for t in tools_for(_ctx(core))}


def test_bunq_signs_requests_and_pays(tresor, client, core):
    import base64

    import httpx
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import padding

    seen = []

    def bunq(request: httpx.Request) -> httpx.Response:
        if request.url.host == "api.coingecko.com":
            return fx.handler(request)
        path = request.url.path.removeprefix("/v1")
        seen.append((request.method, path, request.headers.get("x-bunq-client-signature"), request.content))
        if path == "/installation":
            seen.append(("pem", json.loads(request.content)["client_public_key"]))
            return httpx.Response(200, json={"Response": [{"Id": {"id": 1}}, {"Token": {"token": "inst-token"}},
                                                          {"ServerPublicKey": {"server_public_key": "x"}}]})
        if path == "/device-server":
            return httpx.Response(200, json={"Response": [{"Id": {"id": 2}}]})
        if path == "/session-server":
            return httpx.Response(200, json={"Response": [{"Id": {"id": 3}}, {"Token": {"token": "sess"}},
                                                          {"UserPerson": {"id": 77, "session_timeout": 3600}}]})
        if path == "/user/77/monetary-account-bank":
            return httpx.Response(200, json={"Response": [{"MonetaryAccountBank": {
                "id": 9, "status": "ACTIVE", "description": "Ægis", "balance": {"value": "48.20", "currency": "EUR"},
                "alias": [{"type": "IBAN", "value": "NL12BUNQ0123456789"}]}}]})
        if path == "/user/77/monetary-account/9/payment":
            return httpx.Response(200, json={"Response": [{"Id": {"id": 4711}}]})
        return httpx.Response(404, json={"Error": [{"error_description": "nope"}]})

    core.http_transport = httpx.MockTransport(bunq)
    made = client.post("/api/tresor/wallets", json={"kind": "bunq", "name": "Ægis-Konto", "api_key": "sandbox_" + "a" * 40,
                                                    "iban": "NL12 BUNQ 0123 4567 89", "limits": {"freigabe_ab": 100}}).json()
    balance = client.get(f"/api/tresor/wallets/{made['id']}/kontostand").json()
    assert balance["posten"][0]["amount"] == "48.20" and balance["eur"] == 48.2
    paid = run(TOOLS_BY_NAME["wallet"].handler(_ctx(core), aktion="zahlen", wallet="Ægis-Konto", betrag="9,90",
                                               empfaenger="DE89 3704 0044 0532 0130 00", empfaenger_name="Domainhoster",
                                               zweck="Rechnung 42"))
    assert paid["ok"] and paid["transaktion"] == "4711" and paid["eur"] == 9.9
    pem = next(s[1] for s in seen if s[0] == "pem")
    key = serialization.load_pem_public_key(pem.encode())
    pay = next(s for s in seen if s[1] == "/user/77/monetary-account/9/payment")
    key.verify(base64.b64decode(pay[2]), pay[3], padding.PKCS1v15(), hashes.SHA256())  # Signatur über den Inhalt
    assert json.loads(pay[3])["counterparty_alias"] == {"type": "IBAN", "value": "DE89370400440532013000",
                                                        "name": "Domainhoster"}


def test_homeassistant_check_and_switch(tresor, core):
    """Home Assistant: Prüfung über „Entitäten auflisten“, Schalten ist eine schreibende Aktion."""
    made = tresor.post("/api/tresor/konnektoren", json={"type": "homeassistant", "name": "Zuhause",
                                                         "values": {"url": "http://homeassistant.local:8123",
                                                                    "token": "ha-token-0123456789abcdef"}}).json()
    checked = tresor.post(f"/api/tresor/konnektoren/{made['id']}/pruefen").json()
    assert checked["status"] == "ok", checked
    run = tresor.post(f"/api/tresor/konnektoren/{made['id']}/ausfuehren",
                      json={"action": "entitaeten", "params": {"bereich": "light"}}).json()
    rows = run.get("ergebnis", run) if isinstance(run, dict) else run
    assert [e["entity_id"] for e in rows] == ["light.wohnzimmer"], run


def test_connector_base_from_settings(tresor, core):
    """Adressen aus den Einstellungen (Airtable-Base, Shopify-Shop) landen in der Basis-URL."""
    from aegis.tresor import connectors

    spec = connectors.CATALOG_BY_TYPE["airtable"]
    assert connectors._fill(spec["base"], {}, {"base": "appXYZ"}) == "https://api.airtable.com/v0/appXYZ"
    shop = connectors.CATALOG_BY_TYPE["shopify"]
    assert connectors._fill(shop["base"], {}, {"shop": "laden.myshopify.com"}).startswith("https://laden.myshopify.com/admin/")
