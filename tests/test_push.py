"""Mitteilungen aufs Handy und an den Rechner: Verschlüsselung, VAPID, Geräte, Zustellung, Agenten-Tool."""
from __future__ import annotations

import asyncio
import base64
import json

import http_ece
import httpx
import pytest
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.asymmetric.utils import encode_dss_signature

from aegis import push
from aegis.agent.tools import NOTIFY_LIMIT, ToolContext, notify_user
from tests.conftest import EMPLOYEE, login_as, make_user

APPLE = "https://web.push.apple.com/QGuQyavXutnMH3a3xGhU9A"


class Device:
    """Ein nachgestellter Browser: eigenes Schlüsselpaar, Auth-Geheimnis und Push-Adresse."""

    def __init__(self, endpoint: str = APPLE):
        self.key = ec.generate_private_key(ec.SECP256R1())
        self.auth = b"0123456789abcdef"
        self.endpoint = endpoint

    def subscription(self) -> dict:
        public = self.key.public_key().public_bytes(serialization.Encoding.X962,
                                                    serialization.PublicFormat.UncompressedPoint)
        return {"endpoint": self.endpoint, "keys": {"p256dh": push.b64url(public), "auth": push.b64url(self.auth)}}

    def decrypt(self, body: bytes) -> dict:
        return json.loads(http_ece.decrypt(body, private_key=self.key, auth_secret=self.auth, version="aes128gcm"))


class PushServer:
    """Nachgestellter Push-Dienst: nimmt Mitteilungen an und merkt sie sich."""

    def __init__(self, status: int = 201):
        self.status = status
        self.requests: list[httpx.Request] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        return httpx.Response(self.status)


def _verify_vapid(header: str, public_key_b64: str, endpoint: str) -> dict:
    token = header.split("t=")[1].split(",")[0]
    assert header.split("k=")[1] == public_key_b64
    head, claims, signature = token.split(".")
    raw = push.b64url_decode(signature)
    public = ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256R1(), push.b64url_decode(public_key_b64))
    der = encode_dss_signature(int.from_bytes(raw[:32], "big"), int.from_bytes(raw[32:], "big"))
    public.verify(der, f"{head}.{claims}".encode(), ec.ECDSA(hashes.SHA256()))  # wirft bei falscher Signatur
    assert json.loads(push.b64url_decode(head)) == {"typ": "JWT", "alg": "ES256"}
    data = json.loads(push.b64url_decode(claims))
    assert data["aud"] == "https://" + endpoint.split("/")[2]
    assert data["sub"].startswith(("mailto:", "https://"))
    return data


def test_encryption_matches_rfc8291_reference_implementation():
    device = Device()
    sub = device.subscription()
    body = push.encrypt(b'{"title":"Hallo"}', sub["keys"]["p256dh"], sub["keys"]["auth"])
    # Kopf: Salz (16) + Datensatzgröße (4) + Schlüssellänge (1) + Absenderschlüssel (65)
    assert int.from_bytes(body[16:20], "big") == 4096 and body[20] == 65
    assert device.decrypt(body) == {"title": "Hallo"}
    # Jede Mitteilung bekommt neues Salz und neuen Absenderschlüssel
    assert push.encrypt(b"x", sub["keys"]["p256dh"], sub["keys"]["auth"])[:86] != body[:86]


def test_encryption_rejects_bad_keys_and_oversized_payloads():
    sub = Device().subscription()
    with pytest.raises(push.PushError):
        push.encrypt(b"x", push.b64url(b"\x04" + b"a" * 10), sub["keys"]["auth"])
    with pytest.raises(push.PushError):
        push.encrypt(b"x" * (push.MAX_PAYLOAD + 1), sub["keys"]["p256dh"], sub["keys"]["auth"])


@pytest.mark.parametrize("endpoint,ok", [
    (APPLE, True),
    ("https://fcm.googleapis.com/fcm/send/abc", True),
    ("https://updates.push.services.mozilla.com/wpush/v2/abc", True),
    ("https://wns2-par02p.notify.windows.com/w/?token=abc", True),
    ("http://web.push.apple.com/abc", False),                 # ohne TLS
    ("https://127.0.0.1/abc", False),                         # eigener Rechner
    ("https://169.254.169.254/latest/meta-data", False),      # Cloud-Metadaten
    ("https://web.push.apple.com.evil.example/abc", False),   # ähnlich aussehender Host
    ("https://user:pw@web.push.apple.com/abc", False),
    ("https://web.push.apple.com:8443/abc", False),
    ("javascript:alert(1)", False),
])
def test_only_known_push_services_are_contacted(endpoint, ok):
    assert push.allowed_endpoint(endpoint) is ok


def test_vapid_key_is_stored_encrypted_and_stable(core):
    public = core.push.public_key()
    assert len(push.b64url_decode(public)) == 65
    stored = core.db.val("SELECT value FROM settings WHERE key = 'push_vapid_key'")
    assert stored and push.b64url_decode(core.get("push_vapid_key")) != stored.encode()  # verschlüsselt abgelegt
    core.push._key = None  # neu laden wie nach einem Neustart
    assert core.push.public_key() == public


def test_device_registration_and_removal(admin, core):
    status = admin.get("/api/push").json()
    assert status["enabled"] is True and status["devices"] == [] and status["public_key"] == core.push.public_key()
    device = Device()
    response = admin.post("/api/push/subscribe", json={"subscription": device.subscription(), "label": "iPhone"})
    assert response.status_code == 200, response.text
    assert response.json()["service"] == "Apple" and response.json()["label"] == "iPhone"
    # Dasselbe Gerät erneut: kein Doppeleintrag
    admin.post("/api/push/subscribe", json={"subscription": device.subscription(), "label": "iPhone"})
    devices = admin.get("/api/push").json()["devices"]
    assert len(devices) == 1 and "endpoint" not in devices[0]
    assert admin.delete(f"/api/push/devices/{devices[0]['id']}").json() == {"ok": True}
    assert admin.get("/api/push").json()["devices"] == []
    assert admin.delete(f"/api/push/devices/{devices[0]['id']}").status_code == 404


def test_registration_rejects_foreign_hosts_and_broken_keys(admin):
    bad_host = Device("https://intranet.firma.local/push").subscription()
    assert admin.post("/api/push/subscribe", json={"subscription": bad_host}).status_code == 400
    broken = Device().subscription()
    broken["keys"]["p256dh"] = "kaputt"
    assert admin.post("/api/push/subscribe", json={"subscription": broken}).status_code == 400
    assert admin.get("/api/push").json()["devices"] == []


def test_devices_belong_to_their_user(admin, core):
    make_user(admin, EMPLOYEE)
    max_client = login_as(admin.app, EMPLOYEE)
    max_client.post("/api/push/subscribe", json={"subscription": Device().subscription(), "label": "Max"})
    own = max_client.get("/api/push").json()["devices"][0]
    assert admin.get("/api/push").json()["devices"] == []
    assert admin.delete(f"/api/push/devices/{own['id']}").status_code == 404
    assert len(max_client.get("/api/push").json()["devices"]) == 1


def test_notifications_reach_every_device_end_to_end_encrypted(admin, core):
    server = PushServer()
    core.http_transport = httpx.MockTransport(server)
    phone, mac = Device(), Device("https://fcm.googleapis.com/fcm/send/mac")
    for device, label in ((phone, "iPhone"), (mac, "Mac")):
        admin.post("/api/push/subscribe", json={"subscription": device.subscription(), "label": label})
    user_id = admin.get("/api/me").json()["id"]

    core.notify(user_id, "Max hat Ihnen eine Aufgabe zugewiesen: Angebot prüfen", "#/aufgaben")
    core.push.wait()

    assert len(server.requests) == 2
    by_host = {r.url.host: r for r in server.requests}
    for device in (phone, mac):
        request = by_host[device.endpoint.split("/")[2]]
        assert request.headers["content-encoding"] == "aes128gcm"
        assert int(request.headers["ttl"]) > 0
        assert b"Angebot" not in request.content  # der Push-Dienst sieht nur Chiffretext
        _verify_vapid(request.headers["authorization"], core.push.public_key(), device.endpoint)
        data = device.decrypt(request.content)
        assert data["body"] == "Max hat Ihnen eine Aufgabe zugewiesen: Angebot prüfen"
        assert data["url"] == "/#/aufgaben" and data["badge"] == 1 and data["title"] == "Ægis"
    # Die Glocke in Ægis hat die Benachrichtigung ebenfalls
    assert admin.get("/api/notifications").json()["unread"] == 1


def test_preview_off_hides_text_on_lock_screen(admin, core):
    server = PushServer()
    core.http_transport = httpx.MockTransport(server)
    device = Device()
    admin.post("/api/push/subscribe", json={"subscription": device.subscription()})
    admin.put("/api/settings", json={"push_preview": "0"})
    core.notify(admin.get("/api/me").json()["id"], "Geheimes Projekt Nordwind", "#/chat")
    core.push.wait()
    data = device.decrypt(server.requests[0].content)
    assert "Nordwind" not in data["body"]


def test_gone_devices_are_removed_and_failing_ones_retired(admin, core):
    device = Device()
    admin.post("/api/push/subscribe", json={"subscription": device.subscription()})
    user_id = admin.get("/api/me").json()["id"]
    core.http_transport = httpx.MockTransport(PushServer(500))
    for _ in range(push.MAX_FAILURES - 1):
        core.notify(user_id, "Test")
        core.push.wait()
    assert admin.get("/api/push").json()["devices"][0]["failures"] == push.MAX_FAILURES - 1
    core.http_transport = httpx.MockTransport(PushServer(410))  # App gelöscht oder Berechtigung entzogen
    core.notify(user_id, "Test")
    core.push.wait()
    assert admin.get("/api/push").json()["devices"] == []


def test_test_message_and_admin_switch(admin, core):
    server = PushServer()
    core.http_transport = httpx.MockTransport(server)
    device = Device()
    admin.post("/api/push/subscribe", json={"subscription": device.subscription()})
    result = admin.post("/api/push/test").json()
    assert result == {"sent": 1, "devices": 1, "failed": 0}
    assert device.decrypt(server.requests[0].content)["title"] == "Ægis: Probe-Mitteilung"

    admin.put("/api/settings", json={"push_enabled": "0"})
    assert admin.post("/api/push/test").status_code == 409
    assert admin.post("/api/push/subscribe", json={"subscription": Device().subscription()}).status_code == 409
    core.notify(admin.get("/api/me").json()["id"], "Nichts senden")
    core.push.wait()
    assert len(server.requests) == 1


def test_settings_page_lists_push_options_but_hides_the_key(admin):
    settings = admin.get("/api/settings").json()
    flat = json.dumps(settings)
    assert "push_enabled" in flat and "push_preview" in flat
    assert "push_vapid_key" not in flat
    assert admin.put("/api/settings", json={"push_vapid_key": "x"}).status_code in (400, 422)


def test_agent_tool_notifies_user_with_link_to_conversation(admin, core):
    server = PushServer()
    core.http_transport = httpx.MockTransport(server)
    device = Device()
    admin.post("/api/push/subscribe", json={"subscription": device.subscription(), "label": "iPhone"})
    user = core.db.one("SELECT * FROM users WHERE email = 'admin@firma.de'")
    ctx = ToolContext(core=core, user=user, channel="auftrag", conversation_id="abc123")

    result = asyncio.run(notify_user(ctx, "Soll ich das Angebot an Hansa so verschicken?", urgent=True))
    core.push.wait()
    assert result["gesendet"] is True and "1 Gerät" in result["zustellung"]
    data = device.decrypt(server.requests[0].content)
    assert data["title"] == "Ægis: dringend" and data["url"] == "/#/chat/abc123" and data["urgent"] is True
    assert server.requests[0].headers["urgency"] == "high"
    assert admin.get("/api/notifications").json()["items"][0]["link"] == "#/chat/abc123"

    for _ in range(NOTIFY_LIMIT - 1):
        asyncio.run(notify_user(ctx, "Noch eine Frage"))
    assert "fehler" in asyncio.run(notify_user(ctx, "Zu viel"))
    assert "fehler" in asyncio.run(notify_user(ctx, "   "))


def test_service_worker_shows_push_and_opens_the_right_page(client):
    source = client.get("/sw.js").text
    assert "addEventListener('push'" in source
    assert "addEventListener('notificationclick'" in source
    assert "pushsubscriptionchange" in source
    assert "showNotification" in source


def test_b64url_roundtrip():
    for raw in (b"", b"\x00", b"\xff" * 33, bytes(range(65))):
        assert push.b64url_decode(push.b64url(raw)) == raw
    assert base64.urlsafe_b64encode(b"\xfb\xff").decode().rstrip("=") == push.b64url(b"\xfb\xff")
