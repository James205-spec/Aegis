"""Skills-Seite: Konnektoren, Wallets/Konto mit Geldsperre und der Tresor (aegis/tresor).

Lesen (Übersicht ohne Werte) dürfen alle Admins. Alles, was Zugangsdaten schreibt, Grenzen ändert, eine Geldsperre
aufhebt, den Notaus ausschaltet oder einen Schlüssel exportiert, braucht zusätzlich das Anmeldepasswort (Tresor
entsperren, gilt 15 Minuten für diese Anmeldung). Das Sperren (Notaus an, Wallet aus) geht immer sofort.
"""
from __future__ import annotations

import time

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel

from ..core import Core
from ..db import now
from ..deps import COOKIE, client_ip, current_user, get_core, require_admin
from ..security import token_hash, verify_password
from ..tresor import boerse, connectors, geldsperre, vault, wallets

router = APIRouter(prefix="/api/tresor", tags=["tresor"])
UNLOCK_SECONDS = 15 * 60
MAX_ATTEMPTS = 5
LOCK_SECONDS = 15 * 60


def _key(request: Request) -> str:
    return token_hash(request.cookies.get(COOKIE) or "")


def _unlocks(core: Core) -> dict:
    return core.__dict__.setdefault("_tresor_unlocks", {})


def _unlocked_until(core: Core, request: Request) -> float:
    until = _unlocks(core).get(_key(request), 0)
    return until if until > time.time() else 0


def unlocked_admin(request: Request, admin: dict = Depends(require_admin), core: Core = Depends(get_core)) -> dict:
    if not _unlocked_until(core, request):
        raise HTTPException(423, "Tresor gesperrt – bitte mit deinem Anmeldepasswort entsperren.")
    return admin


def _fail(exc: Exception, code: int = 422) -> HTTPException:
    return HTTPException(code, str(exc))


class PasswordBody(BaseModel):
    password: str


@router.post("/entsperren")
def unlock(body: PasswordBody, request: Request, admin: dict = Depends(require_admin), core: Core = Depends(get_core)):
    key = f"tresor:{admin['id']}"
    since = now() - LOCK_SECONDS
    core.db.x("DELETE FROM login_attempts WHERE ts < ?", (since,))
    if core.db.val("SELECT count(*) FROM login_attempts WHERE key = ? AND ts >= ?", (key, since)) >= MAX_ATTEMPTS:
        raise HTTPException(429, "Zu viele Fehlversuche. Bitte in 15 Minuten erneut versuchen.")
    if not verify_password(admin["password_hash"], body.password):
        core.db.x("INSERT INTO login_attempts(key, ts) VALUES(?,?)", (key, now()))
        core.audit("tresor_entsperren_fehlgeschlagen", "", admin, client_ip(request))
        raise HTTPException(403, "Das Passwort stimmt nicht.")
    core.db.x("DELETE FROM login_attempts WHERE key = ?", (key,))
    store = _unlocks(core)
    for k, v in list(store.items()):
        if v < time.time():
            store.pop(k, None)
    store[_key(request)] = until = time.time() + UNLOCK_SECONDS
    core.audit("tresor_entsperrt", "", admin, client_ip(request))
    return {"ok": True, "until": until}


@router.post("/sperren")
def lock(request: Request, admin: dict = Depends(require_admin), core: Core = Depends(get_core)):
    _unlocks(core).pop(_key(request), None)
    return {"ok": True}


@router.get("")
def overview(request: Request, user: dict = Depends(current_user), core: Core = Depends(get_core)):
    """Alles für die Skills-Seite in einem Abruf (schnell auf dem Pi)."""
    admin = user["role"] == "admin"
    rows = core.db.q("SELECT * FROM connectors ORDER BY name COLLATE NOCASE")
    items = [connectors.public(core, r) for r in rows if admin or (r["enabled"] and r["everyone"])]
    if not admin:
        for item in items:
            item.pop("secrets", None)
    out = {"catalog": connectors.catalog_public(), "categories": connectors.CATEGORIES, "connectors": items,
           "admin": admin, "notaus": geldsperre.notaus(core)}
    if admin:
        out.update(wallets=[wallets.public(core, w) for w in core.db.q("SELECT * FROM wallets ORDER BY created_at")],
                   networks=[{"id": k, **{x: v[x] for x in ("name", "native", "test", "chain_id")}}
                             for k, v in wallets.NETWORKS.items()],
                   solana_networks=[{"id": k, "name": v["name"], "native": v["native"], "test": v["test"]}
                                    for k, v in wallets.SOLANA_NETWORKS.items()],
                   exchanges=[{"id": k, "name": v["name"], "quote": v["quote"]} for k, v in boerse.EXCHANGES.items()],
                   kinds=wallets.KINDS, limits_default=geldsperre.DEFAULT_LIMITS,
                   vault={"count": core.db.val("SELECT count(*) FROM vault_secrets") or 0,
                          "unlocked_until": _unlocked_until(core, request)},
                   is_client=core.sync.is_client())
    return out


@router.get("/tresor")
def vault_listing(admin: dict = Depends(require_admin), core: Core = Depends(get_core)):
    return vault.listing(core)


# --- Konnektoren ---------------------------------------------------------------------------------------------------
class ConnectorBody(BaseModel):
    type: str = ""
    name: str = ""
    values: dict = {}
    forget: list[str] = []
    enabled: bool = True
    everyone: bool = False
    telegram: bool = True
    confirm_writes: bool = True


def _connector(core: Core, connector_id: str) -> dict:
    row = core.db.one("SELECT * FROM connectors WHERE id = ?", (connector_id,))
    if not row:
        raise HTTPException(404, "Konnektor nicht gefunden.")
    return row


@router.post("/konnektoren")
def add_connector(body: ConnectorBody, admin: dict = Depends(unlocked_admin), core: Core = Depends(get_core)):
    try:
        return connectors.public(core, connectors.create(core, admin, body.model_dump()))
    except connectors.ConnectorError as exc:
        raise _fail(exc) from exc


@router.put("/konnektoren/{connector_id}")
def edit_connector(connector_id: str, body: ConnectorBody, request: Request, admin: dict = Depends(require_admin),
                   core: Core = Depends(get_core)):
    row = _connector(core, connector_id)
    data = body.model_dump()
    touches_secret = any(data["values"].get(f["key"]) for f in connectors.CATALOG_BY_TYPE[row["type"]]["fields"]
                         if f["secret"]) or data["forget"]
    widens = (data["everyone"] and not row["everyone"]) or (data["telegram"] and not row["telegram"]) or \
             (not data["confirm_writes"] and row["confirm_writes"]) or (data["enabled"] and not row["enabled"])
    if (touches_secret or widens) and not _unlocked_until(core, request):
        raise HTTPException(423, "Tresor gesperrt – bitte mit deinem Anmeldepasswort entsperren.")
    try:
        return connectors.public(core, connectors.update(core, admin, row, data))
    except connectors.ConnectorError as exc:
        raise _fail(exc) from exc


@router.delete("/konnektoren/{connector_id}")
def delete_connector(connector_id: str, admin: dict = Depends(unlocked_admin), core: Core = Depends(get_core)):
    connectors.remove(core, admin, _connector(core, connector_id))
    return {"ok": True}


@router.post("/konnektoren/{connector_id}/pruefen")
async def check_connector(connector_id: str, admin: dict = Depends(require_admin), core: Core = Depends(get_core)):
    return await connectors.check(core, admin, _connector(core, connector_id))


class RunBody(BaseModel):
    action: str
    params: dict = {}


@router.post("/konnektoren/{connector_id}/ausfuehren")
async def run_connector(connector_id: str, body: RunBody, admin: dict = Depends(require_admin),
                        core: Core = Depends(get_core)):
    """Aktion von Hand ausprobieren (Knopf „Ausprobieren“) – genauso, wie Ægis sie aufriefe."""
    try:
        result = await connectors.run(core, admin, _connector(core, connector_id), body.action, body.params, "probelauf")
    except (connectors.ConnectorError, vault.VaultError) as exc:
        raise _fail(exc) from exc
    import json as _json

    return _json.loads(vault.redact(core, _json.dumps(result, ensure_ascii=False, default=str)))


# --- Wallets -------------------------------------------------------------------------------------------------------
class WalletBody(BaseModel):
    kind: str = "evm"
    name: str = ""
    network: str = ""
    private_key: str = ""
    address: str = ""
    api_key: str = ""
    api_secret: str = ""
    phrase: str = ""          # Recovery Phrase (12/24 Wörter) – wird nur zum Ableiten benutzt, nie gespeichert
    passphrase: str = ""      # optionales 25. Wort / BIP39-Passwort
    konto: int = 0            # Kontonummer in der Wallet-App (Phantom „Account 2“ = 1)
    ableitung: str = "phantom"  # Solana-Ableitung: phantom, kurz, cli
    iban: str = ""
    sandbox: bool = False
    rpc: str | None = None
    limits: dict | None = None
    enabled: bool = True
    telegram: bool = False
    note: str = ""


def _wallet(core: Core, wallet_id: str) -> dict:
    row = core.db.one("SELECT * FROM wallets WHERE id = ?", (wallet_id,))
    if not row:
        raise HTTPException(404, "Wallet nicht gefunden.")
    return row


@router.post("/wallets")
def add_wallet(body: WalletBody, admin: dict = Depends(unlocked_admin), core: Core = Depends(get_core)):
    try:
        return wallets.public(core, wallets.create(core, admin, body.model_dump()))
    except (wallets.WalletError, ValueError) as exc:
        raise _fail(exc) from exc


class PhraseBody(BaseModel):
    kind: str = "solana"
    phrase: str
    passphrase: str = ""


@router.post("/wallets/vorschau")
def phrase_preview(body: PhraseBody, admin: dict = Depends(unlocked_admin)):
    """Welche Adressen gehören zu dieser Recovery Phrase? Zum Wiedererkennen der richtigen Wallet – ohne Schlüssel."""
    from ..tresor import mnemonic

    try:
        return {"konten": mnemonic.preview("solana" if body.kind == "solana" else "evm", body.phrase, body.passphrase)}
    except mnemonic.MnemonicError as exc:
        raise HTTPException(422, str(exc)) from exc


@router.put("/wallets/{wallet_id}")
def edit_wallet(wallet_id: str, body: WalletBody, request: Request, admin: dict = Depends(require_admin),
                core: Core = Depends(get_core)):
    """Grenzen senken und ausschalten geht sofort, alles Lockernde braucht den entsperrten Tresor."""
    row = _wallet(core, wallet_id)
    data = body.model_dump(exclude_unset=True)
    old = geldsperre.limits_of(row)
    new = geldsperre.clean_limits({**old, **(data.get("limits") or {})}) if data.get("limits") is not None else old
    looser = any(new[k] > old[k] or (old[k] and not new[k] and k == "gesamt")
                 for k in ("pro_zahlung", "pro_tag", "pro_monat", "gesamt", "pro_stunde_anzahl", "freigabe_ab")) \
        or (old["nur_empfaenger"] and not new["nur_empfaenger"]) \
        or {e["adresse"] for e in new["empfaenger"]} - {e["adresse"] for e in old["empfaenger"]} \
        or (data.get("enabled") and not row["enabled"]) or (data.get("telegram") and not row["telegram"]) \
        or data.get("rpc") is not None
    if looser and not _unlocked_until(core, request):
        raise HTTPException(423, "Tresor gesperrt – Grenzen lockern geht nur mit deinem Anmeldepasswort.")
    try:
        return wallets.public(core, wallets.update(core, admin, row, {**data, "limits": new}))
    except (wallets.WalletError, ValueError) as exc:
        raise _fail(exc) from exc


@router.delete("/wallets/{wallet_id}")
def delete_wallet(wallet_id: str, admin: dict = Depends(unlocked_admin), core: Core = Depends(get_core)):
    wallets.remove(core, admin, _wallet(core, wallet_id))
    return {"ok": True}


@router.get("/wallets/{wallet_id}")
def wallet_detail(wallet_id: str, admin: dict = Depends(require_admin), core: Core = Depends(get_core)):
    row = _wallet(core, wallet_id)
    return {**wallets.public(core, row), "verlauf": wallets.history(core, row)}


@router.get("/wallets/{wallet_id}/kontostand")
async def wallet_balance(wallet_id: str, admin: dict = Depends(require_admin), core: Core = Depends(get_core)):
    return await wallets.balance(core, _wallet(core, wallet_id))


@router.post("/wallets/{wallet_id}/entsperren")
def wallet_unlock(wallet_id: str, admin: dict = Depends(unlocked_admin), core: Core = Depends(get_core)):
    row = _wallet(core, wallet_id)
    geldsperre.unlock_wallet(core, row, admin)
    return wallets.public(core, _wallet(core, wallet_id))


@router.post("/wallets/{wallet_id}/sperren")
def wallet_lock(wallet_id: str, admin: dict = Depends(require_admin), core: Core = Depends(get_core)):
    row = _wallet(core, wallet_id)
    geldsperre.lock_wallet(core, row, "Von Hand gesperrt.", admin)
    return wallets.public(core, _wallet(core, wallet_id))


@router.post("/wallets/{wallet_id}/schluessel")
def wallet_export(wallet_id: str, body: PasswordBody, request: Request, admin: dict = Depends(unlocked_admin),
                  core: Core = Depends(get_core)):
    """Privaten Schlüssel zur Sicherung anzeigen – Tresor entsperrt UND Passwort noch einmal."""
    if not verify_password(admin["password_hash"], body.password):
        core.audit("wallet_schluessel_export_abgelehnt", wallet_id, admin, client_ip(request))
        raise HTTPException(403, "Das Passwort stimmt nicht.")
    try:
        return {"private_key": wallets.export_key(core, admin, _wallet(core, wallet_id))}
    except wallets.WalletError as exc:
        raise _fail(exc) from exc


class NotausBody(BaseModel):
    on: bool


@router.put("/notaus")
def set_notaus(body: NotausBody, request: Request, admin: dict = Depends(require_admin), core: Core = Depends(get_core)):
    if not body.on and not _unlocked_until(core, request):
        raise HTTPException(423, "Notaus ausschalten geht nur mit deinem Anmeldepasswort.")
    geldsperre.set_notaus(core, body.on, admin)
    return {"notaus": geldsperre.notaus(core)}
