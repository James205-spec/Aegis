"""Mitteilungen aufs Handy und an den Rechner (Web-Push).

Ægis schickt Benachrichtigungen – „Ægis braucht Sie“, zugewiesene Aufgaben, Erinnerungen, erledigte
Aufträge – als System-Mitteilung an jedes Gerät, auf dem der Nutzer sie eingeschaltet hat: iPhone und iPad
(Ægis auf dem Home-Bildschirm, ab iOS 16.4), Android, Mac, Windows und Linux.

Standards, alles ohne Fremddienst-Konto:

* **Web Push** (RFC 8030) über den Push-Dienst des Geräts (Apple, Google, Mozilla, Microsoft).
* **Ende-zu-Ende-verschlüsselt** (RFC 8291, aes128gcm): Der Push-Dienst sieht nur Chiffretext. Den Schlüssel
  kennt nur der Browser auf dem Gerät.
* **VAPID** (RFC 8292): Ægis weist sich mit einem eigenen Schlüsselpaar aus. Der private Schlüssel liegt
  AES-256-GCM-verschlüsselt in der Datenbank und verlässt den Server nie.

Ægis schickt Mitteilungen nur an die bekannten Push-Dienste (Host-Liste unten) – eine eingeschleuste Adresse
kann den Server nicht dazu bringen, beliebige Rechner anzusprechen.
"""
from __future__ import annotations

import asyncio
import base64
import hashlib
import hmac
import json
import logging
import os
import threading
import time
from concurrent.futures import Future, ThreadPoolExecutor
from typing import TYPE_CHECKING
from urllib.parse import urlparse

import httpx
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.asymmetric.utils import decode_dss_signature
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from .db import now

if TYPE_CHECKING:
    from .core import Core

log = logging.getLogger("aegis.push")

# Push-Dienste der Browser. Nur dorthin schickt Ægis Mitteilungen.
PUSH_HOSTS = (
    "web.push.apple.com",            # Safari auf iPhone, iPad und Mac
    "fcm.googleapis.com",            # Chrome, Edge auf Android, Samsung Internet, Opera
    "android.googleapis.com",
    "updates.push.services.mozilla.com",  # Firefox
)
PUSH_HOST_SUFFIXES = (".push.apple.com", ".notify.windows.com", ".push.services.mozilla.com")

MAX_PAYLOAD = 3000       # Bytes Klartext (Push-Dienste nehmen höchstens 4096 Bytes verschlüsselt an)
RECORD_SIZE = 4096
TTL_SECONDS = 24 * 3600  # Ist das Gerät einen Tag lang aus, verfällt die Mitteilung
MAX_DEVICES = 12         # je Nutzer
MAX_FAILURES = 5         # danach gilt ein Gerät als abgemeldet


class PushError(ValueError):
    """Ungültiges Abo oder nicht erlaubter Push-Dienst."""


# --- Hilfen ---------------------------------------------------------------------------------
def b64url(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def b64url_decode(text: str) -> bytes:
    text = (text or "").strip()
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


def allowed_endpoint(endpoint: str) -> bool:
    try:
        parsed = urlparse(endpoint)
    except ValueError:
        return False
    host = (parsed.hostname or "").lower()
    if parsed.scheme != "https" or not host or parsed.username or parsed.password or parsed.port not in (None, 443):
        return False
    return host in PUSH_HOSTS or host.endswith(PUSH_HOST_SUFFIXES)


def _hkdf(salt: bytes, ikm: bytes, info: bytes, length: int) -> bytes:
    prk = hmac.new(salt, ikm, hashlib.sha256).digest()
    return hmac.new(prk, info + b"\x01", hashlib.sha256).digest()[:length]


def _public_bytes(key: ec.EllipticCurvePublicKey) -> bytes:
    return key.public_bytes(serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint)


# --- Verschlüsselung (RFC 8291 / RFC 8188) --------------------------------------------------
def encrypt(payload: bytes, p256dh: str, auth: str, *, salt: bytes | None = None,
            server_key: ec.EllipticCurvePrivateKey | None = None) -> bytes:
    """Verschlüsselt eine Nachricht für genau ein Gerät (Content-Encoding: aes128gcm)."""
    ua_public = b64url_decode(p256dh)
    auth_secret = b64url_decode(auth)
    if len(ua_public) != 65 or ua_public[0] != 4 or len(auth_secret) < 16:
        raise PushError("Ungültige Geräteschlüssel.")
    if len(payload) > MAX_PAYLOAD:
        raise PushError("Mitteilung zu lang.")
    ua_key = ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256R1(), ua_public)
    server_key = server_key or ec.generate_private_key(ec.SECP256R1())
    as_public = _public_bytes(server_key.public_key())
    shared = server_key.exchange(ec.ECDH(), ua_key)
    ikm = _hkdf(auth_secret, shared, b"WebPush: info\x00" + ua_public + as_public, 32)
    salt = salt or os.urandom(16)
    cek = _hkdf(salt, ikm, b"Content-Encoding: aes128gcm\x00", 16)
    nonce = _hkdf(salt, ikm, b"Content-Encoding: nonce\x00", 12)
    ciphertext = AESGCM(cek).encrypt(nonce, payload + b"\x02", None)  # \x02: letzter (einziger) Datensatz
    header = salt + RECORD_SIZE.to_bytes(4, "big") + bytes([len(as_public)]) + as_public
    return header + ciphertext


# --- VAPID (RFC 8292) -----------------------------------------------------------------------
def vapid_jwt(private_key: ec.EllipticCurvePrivateKey, endpoint: str, subject: str, expires_in: int = 12 * 3600) -> str:
    parsed = urlparse(endpoint)
    header = b64url(json.dumps({"typ": "JWT", "alg": "ES256"}, separators=(",", ":")).encode())
    claims = b64url(json.dumps({"aud": f"{parsed.scheme}://{parsed.netloc}", "exp": int(time.time()) + expires_in,
                                "sub": subject}, separators=(",", ":")).encode())
    signing_input = f"{header}.{claims}".encode()
    r, s = decode_dss_signature(private_key.sign(signing_input, ec.ECDSA(hashes.SHA256())))
    return f"{header}.{claims}.{b64url(r.to_bytes(32, 'big') + s.to_bytes(32, 'big'))}"


# --- Dienst ---------------------------------------------------------------------------------
class PushService:
    """Abos verwalten und Mitteilungen im Hintergrund verschicken (blockiert nie die Anfrage)."""

    def __init__(self, core: Core):
        self.core = core
        self._lock = threading.Lock()
        self._key: ec.EllipticCurvePrivateKey | None = None
        self._pool = ThreadPoolExecutor(max_workers=2, thread_name_prefix="aegis-push")
        self._pending: set[Future] = set()

    # Schlüssel ------------------------------------------------------------------------------
    def private_key(self) -> ec.EllipticCurvePrivateKey:
        with self._lock:
            if self._key is None:
                stored = self.core.get("push_vapid_key")
                if stored:
                    self._key = ec.derive_private_key(int.from_bytes(b64url_decode(stored), "big"), ec.SECP256R1())
                else:
                    self._key = ec.generate_private_key(ec.SECP256R1())
                    raw = self._key.private_numbers().private_value.to_bytes(32, "big")
                    self.core.set("push_vapid_key", b64url(raw))
            return self._key

    def reset(self) -> None:
        """Schlüssel neu aus der Datenbank laden (nach einem Umzug der Daten)."""
        with self._lock:
            self._key = None

    def public_key(self) -> str:
        """Öffentlicher VAPID-Schlüssel für `pushManager.subscribe({applicationServerKey})`."""
        return b64url(_public_bytes(self.private_key().public_key()))

    def subject(self) -> str:
        base = self.core.base_url()
        return base if base.startswith("https://") else "mailto:aegis@example.com"

    def enabled(self) -> bool:
        return self.core.get_bool("push_enabled")

    # Abos -----------------------------------------------------------------------------------
    def subscribe(self, user_id: int, subscription: dict, label: str = "") -> dict:
        endpoint = str(subscription.get("endpoint") or "").strip()
        keys = subscription.get("keys") or {}
        p256dh, auth = str(keys.get("p256dh") or ""), str(keys.get("auth") or "")
        if len(endpoint) > 1000 or not allowed_endpoint(endpoint):
            raise PushError("Dieser Push-Dienst wird nicht unterstützt.")
        try:
            encrypt(b"probe", p256dh, auth)  # prüft die Schlüssel
        except (PushError, ValueError) as exc:
            raise PushError("Ungültige Geräteschlüssel.") from exc
        label = (label or "Gerät").strip()[:80]
        db = self.core.db
        db.x("DELETE FROM push_subscriptions WHERE endpoint = ?", (endpoint,))  # Gerät wechselt den Nutzer
        db.x("INSERT INTO push_subscriptions(user_id, endpoint, p256dh, auth, label, created_at, last_ok_at) "
             "VALUES(?,?,?,?,?,?,?)", (user_id, endpoint, p256dh, auth, label, now(), now()))
        # Älteste Geräte über der Grenze entfernen
        db.x("DELETE FROM push_subscriptions WHERE user_id = ? AND id NOT IN ("
             "SELECT id FROM push_subscriptions WHERE user_id = ? ORDER BY id DESC LIMIT ?)",
             (user_id, user_id, MAX_DEVICES))
        return self.device(db.one("SELECT * FROM push_subscriptions WHERE endpoint = ?", (endpoint,)))

    def unsubscribe(self, user_id: int, endpoint: str = "", device_id: int | None = None) -> bool:
        where, value = ("id = ?", device_id) if device_id is not None else ("endpoint = ?", endpoint)
        db = self.core.db
        if not db.one(f"SELECT id FROM push_subscriptions WHERE user_id = ? AND {where}", (user_id, value)):
            return False
        db.x(f"DELETE FROM push_subscriptions WHERE user_id = ? AND {where}", (user_id, value))
        return True

    @staticmethod
    def device(row: dict) -> dict:
        host = (urlparse(row["endpoint"]).hostname or "")
        service = ("Apple" if "apple" in host else "Google" if "google" in host
                   else "Mozilla" if "mozilla" in host else "Microsoft" if "windows" in host else host)
        return {"id": row["id"], "label": row["label"], "service": service, "created_at": row["created_at"],
                "last_ok_at": row["last_ok_at"], "failures": row["failures"],
                "endpoint_hash": hashlib.sha256(row["endpoint"].encode()).hexdigest()[:16]}

    def devices(self, user_id: int) -> list[dict]:
        return [self.device(r) for r in self.core.db.q(
            "SELECT * FROM push_subscriptions WHERE user_id = ? ORDER BY id DESC", (user_id,))]

    # Versand --------------------------------------------------------------------------------
    def payload(self, user_id: int, text: str, link: str, title: str, urgent: bool) -> dict:
        unread = self.core.db.val("SELECT count(*) FROM notifications WHERE user_id = ? AND read = 0", (user_id,)) or 0
        body = text if self.core.get_bool("push_preview") else "Es gibt etwas Neues für Sie. Tippen zum Öffnen."
        return {"title": (title or "Ægis")[:80], "body": body[:600], "url": "/" + (link or "#/chat").lstrip("/"),
                "tag": f"aegis-{int(now() * 1000)}", "badge": unread, "urgent": urgent}

    def send(self, user_id: int, text: str, link: str = "", title: str = "Ægis", urgent: bool = False) -> list[Future]:
        """Schickt die Mitteilung an alle Geräte des Nutzers (im Hintergrund)."""
        if not self.enabled():
            return []
        rows = self.core.db.q("SELECT * FROM push_subscriptions WHERE user_id = ?", (user_id,))
        if not rows:
            return []
        data = json.dumps(self.payload(user_id, text, link, title, urgent), ensure_ascii=False).encode()
        futures = []
        for row in rows:
            future = self._pool.submit(self._deliver, row, data, urgent)
            with self._lock:
                self._pending.add(future)
            future.add_done_callback(self._done)
            futures.append(future)
        return futures

    def _done(self, future: Future) -> None:
        with self._lock:
            self._pending.discard(future)

    def wait(self, timeout: float = 10) -> None:
        """Wartet, bis alle laufenden Zustellungen fertig sind (für Tests und beim Beenden)."""
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            with self._lock:
                pending = list(self._pending)
            if not pending:
                return
            for future in pending:
                try:
                    future.result(timeout=max(0.01, deadline - time.monotonic()))
                except Exception:  # noqa: BLE001
                    pass

    def deliver_now(self, row: dict, data: bytes, urgent: bool = False) -> int:
        return self._deliver(row, data, urgent)

    def _deliver(self, row: dict, data: bytes, urgent: bool) -> int:
        endpoint = row["endpoint"]
        if not allowed_endpoint(endpoint):
            return 0
        try:
            body = encrypt(data, row["p256dh"], row["auth"])
            key = self.private_key()
            headers = {
                "TTL": str(TTL_SECONDS),
                "Urgency": "high" if urgent else "normal",
                "Content-Encoding": "aes128gcm",
                "Content-Type": "application/octet-stream",
                "Authorization": f"vapid t={vapid_jwt(key, endpoint, self.subject())}, k={self.public_key()}",
            }
            # Eigene kleine Ereignisschleife je Zustellung: läuft im Hintergrund-Thread, nie in der des Servers
            status = asyncio.run(self._post(endpoint, body, headers))
        except (httpx.HTTPError, PushError) as exc:
            log.warning("Mitteilung an Gerät %s fehlgeschlagen: %s", row["id"], exc)
            status = 0
        db = self.core.db
        if status in (200, 201, 202):
            db.x("UPDATE push_subscriptions SET last_ok_at = ?, failures = 0 WHERE id = ?", (now(), row["id"]))
        elif status in (404, 410):  # Gerät hat sich abgemeldet (App gelöscht, Berechtigung entzogen)
            db.x("DELETE FROM push_subscriptions WHERE id = ?", (row["id"],))
        else:
            if status:
                log.warning("Push-Dienst antwortet %s für Gerät %s", status, row["id"])
            db.x("UPDATE push_subscriptions SET failures = failures + 1 WHERE id = ?", (row["id"],))
            db.x("DELETE FROM push_subscriptions WHERE id = ? AND failures >= ?", (row["id"], MAX_FAILURES))
        return status

    async def _post(self, endpoint: str, body: bytes, headers: dict) -> int:
        async with httpx.AsyncClient(timeout=15, transport=self.core.http_transport, follow_redirects=False) as client:
            response = await client.post(endpoint, content=body, headers=headers)
        return response.status_code

    def close(self) -> None:
        self.wait(5)
        self._pool.shutdown(wait=False, cancel_futures=True)
