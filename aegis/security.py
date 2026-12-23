"""Passwort-Hashing (Argon2id), Sitzungen und Rollen."""
from __future__ import annotations

import hashlib
import re
import secrets
import threading

from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError

# Argon2id mit den Standardparametern von argon2-cffi (RFC 9106, „low memory“-Profil).
_hasher = PasswordHasher()
# Wird geprüft, wenn es das Konto nicht gibt – so verrät die Antwortzeit nichts.
_DUMMY_HASH = _hasher.hash("aegis-dummy-password")

ROLES = {
    "admin": "Administrator",
    "manager": "Teamleitung",
    "mitarbeiter": "Mitarbeiter",
}
ROLE_ORDER = ["mitarbeiter", "manager", "admin"]

MIN_PASSWORD_LENGTH = 10
_EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


# Jede Prüfung braucht 64 MB und einen Kern. Viele Anmeldungen zugleich (auch falsche, ohne Konto) dürfen einem kleinen
# Server nicht den Speicher nehmen – sie warten, bis eine der wenigen Prüfungen fertig ist.
_slots = threading.BoundedSemaphore(3)
MAX_PASSWORD_INPUT = 500  # längere Eingaben sind kein Passwort (höchstens 256 Zeichen, siehe validate_password)


def hash_password(password: str) -> str:
    with _slots:
        return _hasher.hash(password)


def verify_password(password_hash: str | None, password: str) -> bool:
    if len(password) > MAX_PASSWORD_INPUT:
        return False
    try:
        with _slots:
            return _hasher.verify(password_hash or _DUMMY_HASH, password) and password_hash is not None
    except (VerificationError, InvalidHashError):
        return False


def needs_rehash(password_hash: str) -> bool:
    return _hasher.check_needs_rehash(password_hash)


def validate_password(password: str) -> str | None:
    """Liefert eine Fehlermeldung oder ``None``, wenn das Passwort in Ordnung ist."""
    if len(password) < MIN_PASSWORD_LENGTH:
        return f"Das Passwort muss mindestens {MIN_PASSWORD_LENGTH} Zeichen lang sein."
    if len(password) > 256:
        return "Das Passwort ist zu lang."
    if password.isdigit() or password.isalpha():
        return "Das Passwort muss Buchstaben und Ziffern oder Sonderzeichen enthalten."
    return None


def validate_email(email: str) -> bool:
    return bool(_EMAIL_RE.match(email)) and len(email) <= 254


def new_token() -> str:
    return secrets.token_urlsafe(32)


def token_hash(token: str) -> str:
    """In der Datenbank liegt nur der SHA-256-Hash des Sitzungstokens."""
    return hashlib.sha256(token.encode()).hexdigest()


def role_at_least(role: str, minimum: str) -> bool:
    return ROLE_ORDER.index(role) >= ROLE_ORDER.index(minimum)
