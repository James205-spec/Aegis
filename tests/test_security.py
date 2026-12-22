"""Passwort-Hashing und AES-256-Verschlüsselung aller Datenbanken."""
from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest
import sqlcipher3

from aegis import security
from aegis.crypto import KeyRing
from aegis.db import Database, DatabaseError
from aegis.security import hash_password, validate_password, verify_password

from .conftest import ADMIN, make_kb


def _raw_bytes(path) -> bytes:
    data = b""
    for suffix in ("", "-wal"):
        candidate = path.parent / (path.name + suffix)
        if candidate.exists():
            data += candidate.read_bytes()
    return data


def test_password_is_hashed_with_argon2id():
    hashed = hash_password("Sehr-Geheim-2026")
    assert hashed.startswith("$argon2id$")
    assert "Sehr-Geheim-2026" not in hashed
    assert hash_password("Sehr-Geheim-2026") != hashed  # zufälliges Salt
    assert verify_password(hashed, "Sehr-Geheim-2026")
    assert not verify_password(hashed, "falsch")
    assert not verify_password(None, "egal")


def test_the_app_itself_hashes_with_the_full_cost(_quick_password_hashes):
    """The tests hash cheaply (conftest) – the hasher the app starts with must keep the RFC 9106 cost."""
    real = _quick_password_hashes
    assert real.memory_cost >= 64 * 1024 and real.time_cost >= 3 and real.parallelism >= 4
    source = (Path(security.__file__)).read_text(encoding="utf-8")
    assert "_hasher = PasswordHasher()" in source


def test_password_policy():
    assert validate_password("kurz1!") is not None
    assert validate_password("nurbuchstabenhier") is not None
    assert validate_password("1234567890123") is not None
    assert validate_password("Sehr-Geheim-2026") is None


def test_only_hash_is_stored(admin, core):
    row = core.db.one("SELECT password_hash FROM users WHERE email = ?", (ADMIN["email"],))
    assert row["password_hash"].startswith("$argon2id$")
    assert ADMIN["password"] not in row["password_hash"]
    assert "password" not in admin.get("/api/me").json()
    assert "password_hash" not in admin.get("/api/users").json()[0]


def test_main_database_is_encrypted(admin, core, config):
    core.db.x("INSERT INTO notes(user_id, title, content, created_at) VALUES(1, 'x', 'KLARTEXT-MARKER-4711', 0)")
    path = config.data_dir / "aegis.db"
    raw = _raw_bytes(path)
    assert not raw.startswith(b"SQLite format 3")
    assert b"KLARTEXT-MARKER-4711" not in raw
    assert ADMIN["email"].encode() not in raw
    # Ohne Schlüssel ist die Datei für SQLite unlesbar
    with pytest.raises(sqlite3.DatabaseError):
        sqlite3.connect(path).execute("SELECT count(*) FROM sqlite_master").fetchone()


def test_database_uses_aes_256(core):
    info = core.db.cipher_info()
    assert info["cipher"].startswith("AES-256")
    conn = core.db._conn
    assert conn.execute("PRAGMA cipher_version").fetchone()[0][0] == "4"
    assert len(core.keys.derive("db:main")) == 32  # 256 Bit


def test_wrong_key_cannot_open_database(tmp_path):
    path = tmp_path / "test.db"
    db = Database(path, b"\x01" * 32, "CREATE TABLE t(a TEXT); INSERT INTO t VALUES('geheim');")
    db.close()
    with pytest.raises(DatabaseError):
        Database(path, b"\x02" * 32)
    assert Database(path, b"\x01" * 32).val("SELECT a FROM t") == "geheim"
    with pytest.raises(DatabaseError):
        Database(tmp_path / "kurz.db", b"zu-kurz")


def test_each_knowledge_base_is_its_own_encrypted_database(admin, core, config):
    kb_id = make_kb(admin, files={"geheim.txt": "Das Projekt Polarstern startet im GEHEIMMARKER-9000.".encode()})
    path = config.data_dir / "kb" / f"{kb_id}.db"
    assert path.exists()
    raw = _raw_bytes(path)
    assert not raw.startswith(b"SQLite format 3")
    assert b"GEHEIMMARKER-9000" not in raw  # weder Originaldatei noch Textabschnitte im Klartext
    assert b"Polarstern" not in raw
    # Eigener Schlüssel je Datenbank: Der Schlüssel der Hauptdatenbank passt nicht
    core.kb._dbs[kb_id].close()
    del core.kb._dbs[kb_id]
    with pytest.raises(DatabaseError):
        Database(path, core.keys.derive("db:main"))
    assert Database(path, core.keys.derive(f"db:kb:{kb_id}")).val("SELECT count(*) FROM documents") == 1


def test_api_keys_are_encrypted_and_never_returned(admin, core, config):
    secret = "sk-mistral-SUPERGEHEIM-123456"
    assert admin.put("/api/settings", json={"mistral_api_key": secret}).status_code == 200
    stored = core.db.val("SELECT value FROM settings WHERE key = 'mistral_api_key'")
    assert stored.startswith("aes256gcm:v1:") and secret not in stored
    assert core.get("mistral_api_key") == secret
    body = admin.get("/api/settings").text
    assert secret not in body
    item = next(i for i in admin.get("/api/settings").json()["items"] if i["key"] == "mistral_api_key")
    assert item["is_set"] and item["value"] == "" and item["hint"].endswith("3456")
    assert secret not in admin.get("/api/audit").text
    assert secret.encode() not in _raw_bytes(config.data_dir / "aegis.db")


def test_field_encryption_roundtrip_and_tamper_detection():
    keys = KeyRing(b"\x07" * 32)
    token = keys.encrypt("streng geheim")
    assert keys.decrypt(token) == "streng geheim"
    assert keys.encrypt("streng geheim") != token  # zufällige Nonce
    tampered = token[:-4] + ("AAAA" if not token.endswith("AAAA") else "BBBB")
    with pytest.raises(Exception):
        keys.decrypt(tampered)
    with pytest.raises(Exception):
        KeyRing(b"\x08" * 32).decrypt(token)


def test_master_key_file_is_created_with_strict_permissions(core, config):
    key_file = config.data_dir / "master.key"
    assert key_file.exists()
    assert key_file.stat().st_mode & 0o077 == 0
    assert len(bytes.fromhex(key_file.read_text())) == 32


def test_master_key_from_environment(tmp_path, monkeypatch):
    monkeypatch.setenv("AEGIS_MASTER_KEY", "ab" * 32)
    keys = KeyRing.load(tmp_path)
    assert not (tmp_path / "master.key").exists()
    assert keys.derive("x") == KeyRing(bytes.fromhex("ab" * 32)).derive("x")
    assert isinstance(sqlcipher3.sqlite_version, str)
