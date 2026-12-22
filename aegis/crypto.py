"""Schlüsselverwaltung und AES-256-Verschlüsselung.

* Ein 256-Bit-Hauptschlüssel (``AEGIS_MASTER_KEY`` oder ``data/master.key``).
* Daraus werden per HKDF-SHA256 getrennte 256-Bit-Schlüssel abgeleitet:
  einer je Datenbank (SQLCipher, AES-256) und einer für Feldverschlüsselung
  (AES-256-GCM) besonders sensibler Werte wie API-Keys.
"""
from __future__ import annotations

import base64
import binascii
import os
import secrets
from pathlib import Path

from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

KEY_BYTES = 32  # 256 Bit
_PREFIX = "aes256gcm:v1:"


class KeyError_(Exception):
    """Fehler beim Laden oder Verwenden des Hauptschlüssels."""


def _parse_key(raw: str) -> bytes:
    raw = raw.strip()
    try:
        key = bytes.fromhex(raw) if len(raw) == KEY_BYTES * 2 else base64.b64decode(raw, validate=True)
    except (ValueError, binascii.Error) as exc:
        raise KeyError_("Hauptschlüssel ist weder Hex noch Base64.") from exc
    if len(key) != KEY_BYTES:
        raise KeyError_("Hauptschlüssel muss genau 32 Byte (256 Bit) lang sein.")
    return key


class KeyRing:
    def __init__(self, master: bytes):
        if len(master) != KEY_BYTES:
            raise KeyError_("Hauptschlüssel muss genau 32 Byte (256 Bit) lang sein.")
        self._master = master
        self._field = AESGCM(self.derive("field-encryption"))

    @classmethod
    def load(cls, data_dir: Path) -> "KeyRing":
        """Lädt den Hauptschlüssel oder erzeugt ihn beim ersten Start.

        Reihenfolge: ``AEGIS_MASTER_KEY`` (Wert), ``AEGIS_MASTER_KEY_FILE`` (Datei, z. B. Docker-Secret),
        systemd-Credential ``master.key`` (``LoadCredential=``, wie im Raspberry-Pi-Installer), zuletzt
        ``data/master.key``, das beim ersten Start angelegt wird.
        """
        env = os.environ.get("AEGIS_MASTER_KEY")
        if env:
            return cls(_parse_key(env))
        key_file = os.environ.get("AEGIS_MASTER_KEY_FILE")
        if key_file:
            try:
                return cls(_parse_key(Path(key_file).read_text()))
            except OSError as exc:
                raise KeyError_(f"Hauptschlüssel-Datei {key_file} ist nicht lesbar.") from exc
        credentials = os.environ.get("CREDENTIALS_DIRECTORY")
        if credentials:
            credential = Path(credentials) / "master.key"
            try:
                if credential.is_file():
                    return cls(_parse_key(credential.read_text()))
            except OSError as exc:
                raise KeyError_(f"Hauptschlüssel {credential} ist nicht lesbar.") from exc
        path = data_dir / "master.key"
        if path.exists():
            return cls(_parse_key(path.read_text()))
        data_dir.mkdir(parents=True, exist_ok=True)
        key = secrets.token_bytes(KEY_BYTES)
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "w") as fh:
            fh.write(key.hex())
        return cls(key)

    def derive(self, purpose: str) -> bytes:
        """Leitet einen eigenen 256-Bit-Schlüssel für einen Zweck ab."""
        return HKDF(
            algorithm=hashes.SHA256(), length=KEY_BYTES, salt=b"aegis-v1", info=purpose.encode()
        ).derive(self._master)

    def encrypt(self, plaintext: str) -> str:
        nonce = secrets.token_bytes(12)
        ct = self._field.encrypt(nonce, plaintext.encode(), None)
        return _PREFIX + base64.b64encode(nonce + ct).decode()

    def decrypt(self, token: str) -> str:
        if not token.startswith(_PREFIX):
            raise KeyError_("Unbekanntes Chiffrat-Format.")
        blob = base64.b64decode(token[len(_PREFIX):])
        return self._field.decrypt(blob[:12], blob[12:], None).decode()

    @staticmethod
    def is_encrypted(value: str) -> bool:
        return value.startswith(_PREFIX)
