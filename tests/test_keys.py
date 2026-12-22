"""Schlüssel & Zugänge (aegis/apikeys.py, /api/keys): Übersicht, Status, Prüfung, Abgleich."""
from __future__ import annotations

import smtplib

import httpx
import pytest

from aegis import apikeys
from aegis.core import SETTINGS

from .conftest import EMPLOYEE, login_as, make_user

MISTRAL = "sk-mistral-test-0815"


def by_key(data: dict) -> dict:
    return {item["key"]: item for item in data["items"]}


def test_every_secret_setting_appears(admin):
    data = admin.get("/api/keys").json()
    keys = by_key(data)
    secret = {k for k, s in SETTINGS.items() if s.secret and s.group != "intern"}
    assert secret == set(keys), "Jeder geheime Schlüssel muss in der Übersicht stehen"
    assert "push_vapid_key" not in keys
    # Gruppen in fester Reihenfolge, nur solche mit Schlüsseln
    assert [g["id"] for g in data["groups"]] == ["ki", "recherche", "web", "radar", "kanaele", "trading"]
    assert data["total"] == len(secret)
    assert data["counts"]["fehlt"] == len(secret)
    mistral = keys["mistral_api_key"]
    assert mistral["state"] == "fehlt" and mistral["level"] == "empfohlen"
    assert mistral["get_url"].startswith("https://") and mistral["steps"] and "Chat" in mistral["used_by"]


def test_overview_never_contains_secret(admin):
    admin.put("/api/settings", json={"mistral_api_key": MISTRAL})
    text = admin.get("/api/keys").text
    assert MISTRAL not in text
    item = by_key(admin.get("/api/keys").json())["mistral_api_key"]
    assert item["is_set"] and item["state"] == "gesetzt" and item["hint"].endswith("0815")


def test_only_admins(admin, client):
    make_user(admin, EMPLOYEE)
    employee = login_as(client.app, EMPLOYEE)
    assert employee.get("/api/keys").status_code == 403
    assert employee.post("/api/keys/mistral_api_key/check").status_code == 403


def test_check_ok_then_value_change_resets(admin, core):
    seen = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json={"data": [{"id": "mistral-large-latest"}, {"id": "mistral-small-latest"}]})

    core.http_transport = httpx.MockTransport(handler)
    admin.put("/api/settings", json={"mistral_api_key": MISTRAL})
    res = admin.post("/api/keys/mistral_api_key/check").json()
    assert res["ok"] is True and res["state"] == "ok"
    assert "2 Modelle" in res["message"]
    assert seen and seen[-1].headers["authorization"] == f"Bearer {MISTRAL}"
    item = by_key(admin.get("/api/keys").json())["mistral_api_key"]
    assert item["state"] == "ok" and item["last_check"]["message"] == res["message"]
    # Neuer Schlüssel → die alte Prüfung gilt nicht mehr
    admin.put("/api/settings", json={"mistral_api_key": "sk-ganz-neu-4711"})
    assert by_key(admin.get("/api/keys").json())["mistral_api_key"]["state"] == "gesetzt"
    # Fingerabdruck verrät den Schlüssel nicht
    row = core.db.one("SELECT * FROM key_checks WHERE key = 'mistral_api_key'")
    assert MISTRAL not in row["fingerprint"] and len(row["fingerprint"]) == 24


def test_check_rejected(admin, core):
    core.http_transport = httpx.MockTransport(lambda r: httpx.Response(401, json={"message": "Unauthorized"}))
    admin.put("/api/settings", json={"openregister_api_key": "falsch"})
    res = admin.post("/api/keys/openregister_api_key/check").json()
    assert res["ok"] is False and res["state"] == "fehler"
    assert "lehnt den Schlüssel ab" in res["message"]
    assert by_key(admin.get("/api/keys").json())["openregister_api_key"]["state"] == "fehler"


def test_check_unreachable_is_not_an_error(admin, core):
    def handler(request):
        raise httpx.ConnectError("kein Netz", request=request)

    core.http_transport = httpx.MockTransport(handler)
    admin.put("/api/settings", json={"mapillary_access_token": "MLY|123"})
    res = admin.post("/api/keys/mapillary_access_token/check").json()
    assert res["ok"] is None and res["state"] == "unerreichbar"
    assert "nicht erreichbar" in res["message"]


def test_check_missing_key(admin):
    res = admin.post("/api/keys/google_vision_api_key/check").json()
    assert res["ok"] is False and res["state"] == "fehlt"
    assert admin.post("/api/keys/gibt_es_nicht/check").status_code == 404


@pytest.mark.parametrize("key,value,host,expect", [
    ("telegram_bot_token", "123:abc", "api.telegram.org", "@aegis_bot"),
    ("radar_github_token", "ghp_x", "api.github.com", "5.000"),
    ("radar_xai_api_key", "xai-x", "api.x.ai", "xAI"),
    ("radar_deepseek_api_key", "ds-x", "api.deepseek.com", "DeepSeek"),
    ("radar_google_api_key", "g-x", "generativelanguage.googleapis.com", "Gemini"),
    ("radar_x_bearer_token", "AAAA", "api.x.com", "X nimmt"),
    ("google_vision_api_key", "AIza-test", "vision.googleapis.com", "Vision"),
    ("mapillary_access_token", "MLY|1|abc", "graph.mapillary.com", "Mapillary"),
    ("radar_instagram_token", "EAAB-test", "graph.facebook.com", "nordlicht"),
])
def test_service_checks(admin, core, key, value, host, expect):
    hosts, urls = [], []

    def handler(request: httpx.Request) -> httpx.Response:
        hosts.append(request.url.host)
        urls.append(str(request.url))
        return httpx.Response(200, json={"ok": True, "result": {"username": "aegis_bot"}, "username": "nordlicht",
                                         "resources": {"core": {"limit": 5000}}, "data": [{"id": "m"}],
                                         "models": [{"name": "gemini"}], "responses": [{}]})

    core.http_transport = httpx.MockTransport(handler)
    admin.put("/api/settings", json={key: value, "radar_instagram_user_id": "17841400000000000"})
    res = admin.post(f"/api/keys/{key}/check").json()
    assert res["ok"] is True, res
    assert hosts == [host]
    assert expect in res["message"]
    if key != "telegram_bot_token":  # Telegram verlangt den Token im Pfad – alle anderen gehen im Header
        assert value not in urls[0], "Schlüssel gehört nicht in die Adresse (Protokolle)"


def test_required_extras(admin, core):
    # Instagram braucht die Konto-Kennung, eigener Anbieter die Adresse
    admin.put("/api/settings", json={"radar_instagram_token": "EAAB"})
    item = by_key(admin.get("/api/keys").json())["radar_instagram_token"]
    assert item["state"] == "fehlt" and item["missing"] == ["radar_instagram_user_id"]
    res = admin.post("/api/keys/radar_instagram_token/check").json()
    assert "Kennung" in res["message"]
    admin.put("/api/settings", json={"radar_instagram_user_id": "17841400000000000"})
    assert by_key(admin.get("/api/keys").json())["radar_instagram_token"]["state"] == "gesetzt"
    # Eigener Anbieter ohne Schlüssel, aber mit Adresse → eingerichtet
    admin.put("/api/settings", json={"custom_base_url": "http://localhost:11434/v1"})
    assert by_key(admin.get("/api/keys").json())["custom_api_key"]["state"] == "gesetzt"


def test_search_key_note_and_wrong_provider(admin, core):
    admin.put("/api/settings", json={"search_provider": "duckduckgo", "search_api_key": "BSA-x"})
    item = by_key(admin.get("/api/keys").json())["search_api_key"]
    assert item["note"].startswith("Nicht in Gebrauch")
    res = admin.post("/api/keys/search_api_key/check").json()
    assert res["state"] == "fehler" and "Brave" in res["message"]
    core.http_transport = httpx.MockTransport(lambda r: httpx.Response(200, json={"web": {"results": []}}))
    admin.put("/api/settings", json={"search_provider": "brave"})
    item = by_key(admin.get("/api/keys").json())["search_api_key"]
    assert item["note"] == ""
    assert admin.post("/api/keys/search_api_key/check").json()["state"] == "ok"


def test_smtp_check(admin, monkeypatch):
    calls = []

    class FakeSMTP:
        def __init__(self, host, port, timeout):
            calls.append(("connect", host, port))

        def starttls(self):
            calls.append(("tls",))

        def login(self, user, password):
            calls.append(("login", user))
            if password != "richtig":
                raise smtplib.SMTPAuthenticationError(535, b"nope")

        def quit(self):
            pass

    monkeypatch.setattr(smtplib, "SMTP", FakeSMTP)
    admin.put("/api/settings", json={"smtp_host": "mail.firma.de", "smtp_port": "587", "smtp_user": "aegis@firma.de",
                                     "smtp_password": "falsch"})
    res = admin.post("/api/keys/smtp_password/check").json()
    assert res["state"] == "fehler" and "Passwort" in res["message"]
    admin.put("/api/settings", json={"smtp_password": "richtig"})
    res = admin.post("/api/keys/smtp_password/check").json()
    assert res["state"] == "ok" and "mail.firma.de" in res["message"]
    assert ("tls",) in calls and ("login", "aegis@firma.de") in calls
    # Anderer Server → Prüfung gilt nicht mehr
    admin.put("/api/settings", json={"smtp_host": "smtp.anders.de"})
    assert by_key(admin.get("/api/keys").json())["smtp_password"]["state"] == "gesetzt"


def test_check_all(admin, core):
    core.http_transport = httpx.MockTransport(lambda r: httpx.Response(200, json={"data": []}))
    admin.put("/api/settings", json={"mistral_api_key": MISTRAL, "radar_xai_api_key": "xai"})
    data = admin.post("/api/keys/check-all").json()
    assert {r["key"] for r in data["results"]} == {"mistral_api_key", "radar_xai_api_key"}
    assert data["counts"]["ok"] == 2
    audit = admin.get("/api/audit").json()
    assert any(row["action"] == "keys_checked" for row in audit)
    assert all(MISTRAL not in (row["detail"] or "") for row in audit)


def test_register_extension():
    """Neue Bereiche (z. B. WhatsApp) beschreiben ihre Schlüssel selbst."""
    with pytest.raises(ValueError):
        apikeys.register(apikeys.KeySpec("company_name", "ki", "Kein Geheimnis", "x"))
    with pytest.raises(ValueError):
        apikeys.register(apikeys.KeySpec("mistral_api_key", "gibt-es-nicht", "x", "x"))
    names = [s.setting for s in apikeys.specs()]
    assert len(names) == len(set(names))
