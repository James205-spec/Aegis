"""Tresor: Zugangsdaten für Konnektoren und Wallets (2026-12-10).

Regeln (nicht aufweichen):
* Jeder Wert liegt als JSON AES-256-GCM-verschlüsselt in ``vault_secrets.value`` (Schlüssel aus dem Hauptschlüssel
  per HKDF, ``core.keys``). Die Datenbank selbst ist zusätzlich SQLCipher-verschlüsselt. Im Abgleich Pi ↔ Mac/PC
  verschlüsselt ``sync.py`` jedes ``aes256gcm``-Feld für die Reise mit dem Geräteschlüssel um – Klartext verlässt das
  Gerät nie.
* Herausgegeben wird ein Wert nur über ``reveal()`` – und das rufen ausschließlich die Konnektor- und Wallet-Module
  auf, unmittelbar bevor sie damit eine Anfrage stellen oder signieren. Kein Werkzeug des Agenten und keine API
  liefert Werte zurück; die API kennt nur ``has_value`` und einen kurzen Hinweis (z. B. „…a1b2“), private Schlüssel
  nicht einmal den.
* Was ein Werkzeug an das Sprachmodell zurückgibt, läuft durch ``redact()``: Steht dort ein Tresor-Wert oder der
  Hauptschlüssel (etwa weil ein Dienst ihn zurückspiegelt), wird er durch „[Tresor]“ ersetzt (runner.py).
* Schreiben, Ändern und Löschen nur Admins nach dem Anmeldepasswort (``routers/tresor.py``), jeder Zugriff im Protokoll.
"""
from __future__ import annotations

import json
import secrets
import threading
from typing import Any

from ..core import Core
from ..db import now

MASK = "[Tresor]"
_MIN_REDACT = 6  # kürzere Werte (z. B. Port „993“) würden sonst normale Antworten zerstückeln
_cache_lock = threading.Lock()
_cache: dict[int, tuple[str, list[str]]] = {}


class VaultError(Exception):
    pass


def _hint(fields: dict, secret_keys: set[str]) -> str:
    for key, value in fields.items():
        if key in secret_keys and key not in ("private_key", "seed") and isinstance(value, str) and len(value) >= 12:
            return "…" + value[-4:]
    return ""


def put(core: Core, owner: str, fields: dict[str, Any], *, name: str = "", kind: str = "konnektor",
        user: dict | None = None, secret_keys: set[str] | None = None, merge: bool = True) -> str:
    """Speichert (oder ergänzt) die Zugangsdaten eines Besitzers (``konnektor:<id>``, ``wallet:<id>``).

    ``merge``: leere Felder lassen den gespeicherten Wert stehen (Formular ohne erneute Eingabe des Passworts)."""
    clean = {k: v for k, v in fields.items() if v not in (None, "")}
    row = core.db.one("SELECT * FROM vault_secrets WHERE owner = ?", (owner,))
    if row and merge:
        old = json.loads(core.keys.decrypt(row["value"]))
        clean = {**old, **clean}
    for key in [k for k, v in fields.items() if v is None]:  # None = ausdrücklich löschen
        clean.pop(key, None)
    blob = core.keys.encrypt(json.dumps(clean, ensure_ascii=False))
    hint = _hint(clean, secret_keys if secret_keys is not None else set(clean))
    t = now()
    if row:
        core.db.x("UPDATE vault_secrets SET value = ?, hint = ?, name = ?, updated_at = ? WHERE owner = ?",
                  (blob, hint, name or row["name"], t, owner))
        secret_id = row["id"]
    else:
        secret_id = secrets.token_hex(8)
        core.db.x("INSERT INTO vault_secrets(id, owner, name, kind, value, hint, created_at, updated_at, created_by) "
                  "VALUES(?,?,?,?,?,?,?,?,?)", (secret_id, owner, name, kind, blob, hint, t, t, (user or {}).get("id")))
    core.audit("tresor_gespeichert", f"{name or owner}: Felder {', '.join(sorted(clean))}", user)
    _forget()
    return secret_id


def reveal(core: Core, owner: str, purpose: str) -> dict[str, Any]:
    """Klartext der Zugangsdaten – NUR für Konnektor-/Wallet-Code, nie für Ausgaben an Nutzer oder Modell."""
    row = core.db.one("SELECT id, value FROM vault_secrets WHERE owner = ?", (owner,))
    if not row:
        return {}
    try:
        data = json.loads(core.keys.decrypt(row["value"]))
    except Exception as exc:  # noqa: BLE001 – anderer Hauptschlüssel (z. B. Abgleich noch nicht durch)
        raise VaultError("Die Zugangsdaten lassen sich auf diesem Gerät nicht entschlüsseln – bitte im Tresor neu "
                         "eintragen.") from exc
    core.db.x("UPDATE vault_secrets SET last_used = ?, uses = uses + 1 WHERE id = ?", (now(), row["id"]))
    del purpose  # nur zur Lesbarkeit an den Aufrufstellen („wofür?“)
    return data


def keys_of(core: Core, owner: str) -> list[str]:
    row = core.db.one("SELECT value FROM vault_secrets WHERE owner = ?", (owner,))
    if not row:
        return []
    try:
        return sorted(json.loads(core.keys.decrypt(row["value"])))
    except Exception:  # noqa: BLE001
        return []


def meta(core: Core, owner: str) -> dict | None:
    row = core.db.one("SELECT id, name, kind, hint, created_at, updated_at, last_used, uses FROM vault_secrets "
                      "WHERE owner = ?", (owner,))
    if not row:
        return None
    return {**row, "fields": keys_of(core, owner)}


def remove(core: Core, owner: str, user: dict | None = None) -> None:
    if core.db.x("DELETE FROM vault_secrets WHERE owner = ?", (owner,)):
        core.audit("tresor_geloescht", owner, user)
    core.db.x("DELETE FROM vault_local WHERE owner LIKE ?", (owner + "%",))
    _forget()


def listing(core: Core) -> list[dict]:
    """Übersicht für die Oberfläche: Name, Besitzer, Felder, Hinweis – nie Werte."""
    out = []
    for row in core.db.q("SELECT id, owner, name, kind, hint, created_at, updated_at, last_used, uses "
                         "FROM vault_secrets ORDER BY name COLLATE NOCASE"):
        out.append({**row, "fields": keys_of(core, row["owner"])})
    return out


# --- gerätegebunden (nicht abgeglichen) ----------------------------------------------------------------------------
def local_get(core: Core, owner: str) -> dict:
    value = core.db.val("SELECT value FROM vault_local WHERE owner = ?", (owner,))
    if not value:
        return {}
    try:
        return json.loads(core.keys.decrypt(value))
    except Exception:  # noqa: BLE001
        return {}


def local_put(core: Core, owner: str, data: dict) -> None:
    core.db.x("INSERT INTO vault_local(owner, value, updated_at) VALUES(?,?,?) ON CONFLICT(owner) DO UPDATE SET "
              "value = excluded.value, updated_at = excluded.updated_at",
              (owner, core.keys.encrypt(json.dumps(data)), now()))


# --- Schwärzen -----------------------------------------------------------------------------------------------------
def _forget() -> None:
    with _cache_lock:
        _cache.clear()


def _plaintexts(core: Core) -> list[str]:
    stamp = f"{core.db.val('SELECT max(updated_at) FROM vault_secrets') or 0}:" \
            f"{core.db.val('SELECT count(*) FROM vault_secrets')}"
    with _cache_lock:
        hit = _cache.get(id(core))
        if hit and hit[0] == stamp:
            return hit[1]
    values: set[str] = set()
    for row in core.db.q("SELECT value FROM vault_secrets"):
        try:
            data = json.loads(core.keys.decrypt(row["value"]))
        except Exception:  # noqa: BLE001
            continue
        for value in data.values():
            text = str(value).strip()
            if len(text) >= _MIN_REDACT:
                values.add(text)
                if text.lower().startswith("0x"):
                    values.add(text[2:])
    master = getattr(core.keys, "_master", b"")
    if master:
        values.add(master.hex())
    ordered = sorted(values, key=len, reverse=True)
    with _cache_lock:
        _cache[id(core)] = (stamp, ordered)
    return ordered


def redact(core: Core, text: str) -> str:
    """Ersetzt Tresor-Werte und den Hauptschlüssel in einem Text (Werkzeug-Ergebnis) durch „[Tresor]“."""
    if not text or len(text) < _MIN_REDACT:
        return text
    try:
        values = _plaintexts(core)
    except Exception:  # noqa: BLE001 – Schwärzen darf ein Ergebnis nie verhindern
        return text
    lowered = None
    for value in values:
        if value in text:
            text = text.replace(value, MASK)
        elif value.isascii() and all(c in "0123456789abcdefABCDEF" for c in value):
            lowered = lowered if lowered is not None else text.lower()
            if value.lower() in lowered:  # Hex in anderer Schreibweise
                idx = lowered.find(value.lower())
                while idx >= 0:
                    text = text[:idx] + MASK + text[idx + len(value):]
                    lowered = text.lower()
                    idx = lowered.find(value.lower())
    return text
