"""Solana-Wallet (2026-12-10): Ed25519, Base58,
Schlüsselformate, Überweisung und das Unterschreiben fremd gebauter Transaktionen (Jupiter) – nur als Zahler."""
from __future__ import annotations

import base64
import json

import pytest

from aegis.tresor import solana, wallets

from . import trading_fixtures as fx

# RFC 8032, Testvektor 1
SEED = bytes.fromhex("9d61b19deffd5a60ba844af492ec2cc44449c5697b326919703bac031cae7f60")
PUB = bytes.fromhex("d75a980182b10ab7d54bfed3c964073a0ee172f3daa62325af021a68f707511a")
FRIEND = solana.address_of(bytes([3]) * 32)


def test_ed25519_matches_rfc8032():
    assert solana.public_key(SEED) == PUB
    sig = solana.sign(SEED, b"")
    assert sig.hex().startswith("e5564300c360ac72")
    assert solana.verify(solana.b58encode(PUB), b"", sig)
    assert not solana.verify(solana.b58encode(PUB), b"x", sig)


def test_base58_roundtrip_and_known_values():
    assert solana.b58encode(bytes(32)) == "11111111111111111111111111111111"
    assert solana.b58decode(solana.SYSTEM_PROGRAM) == bytes(32)
    for raw in (b"\x00\x00abc", bytes(range(64)), b"\xff" * 32):
        assert solana.b58decode(solana.b58encode(raw)) == raw
    assert solana.valid_address(solana.USDC_MINT)
    assert not solana.valid_address("0x2c7536E3605D9C16a7a3D7b1898e529396a65c23")
    assert not solana.valid_address("Il0O" * 10)  # kein Base58


def test_parse_secret_accepts_phantom_keygen_and_hex():
    phantom = solana.export_secret(SEED)
    keygen = json.dumps(list(SEED + PUB))
    for text in (phantom, keygen, SEED.hex(), (SEED + PUB).hex()):
        assert solana.parse_secret(text) == SEED
    with pytest.raises(solana.SolanaError):
        solana.parse_secret(json.dumps(list(SEED + bytes(32))))  # öffentlicher Teil passt nicht
    with pytest.raises(solana.SolanaError):
        solana.parse_secret("hallo")


def test_signed_transfer_verifies():
    raw, signature = solana.signed_transfer(SEED, FRIEND, 1_500_000, fx.BLOCKHASH)
    data = base64.b64decode(raw)
    count, offset = solana.read_compact_u16(data, 0)
    message = data[offset + 64 * count:]
    assert count == 1 and solana.b58encode(data[offset:offset + 64]) == signature
    assert solana.verify(solana.address_of(SEED), message, data[offset:offset + 64])
    required, keys = solana.message_accounts(message)
    assert required == 1 and keys[0] == solana.address_of(SEED) and keys[1] == FRIEND


def test_sign_serialized_only_as_payer():
    fx.reset()
    own = fx._swap_tx(solana.address_of(SEED))
    signed, signature = solana.sign_serialized(SEED, own)
    data = base64.b64decode(signed)
    assert solana.verify(solana.address_of(SEED), data[65:], data[1:65])
    fx.STATE["foreign_payer"] = True
    foreign = fx._swap_tx(solana.address_of(SEED))
    with pytest.raises(solana.SolanaError, match="nicht für diese Wallet"):
        solana.sign_serialized(SEED, foreign)
    fx.reset()


def test_compact_u16():
    for value in (0, 1, 127, 128, 300, 16383, 16384, 65535):
        assert solana.read_compact_u16(solana.compact_u16(value), 0)[0] == value


@pytest.fixture
def sol(admin, core):
    from .conftest import ADMIN

    core.http_transport = fx.transport()
    fx.reset()
    wallets._prices.clear()
    assert admin.post("/api/tresor/entsperren", json={"password": ADMIN["password"]}).status_code == 200
    return admin


def test_solana_wallet_api_create_balance_pay(sol, core):
    made = sol.post("/api/tresor/wallets", json={"kind": "solana", "name": "Sniper", "network": "solana",
                                                  "private_key": solana.export_secret(SEED),
                                                  "limits": {"pro_zahlung": 50, "pro_tag": 100, "pro_monat": 300,
                                                             "freigabe_ab": 100}})
    assert made.status_code == 200, made.text
    w = made.json()
    assert w["address"] == solana.address_of(SEED) and w["kind"] == "solana"
    assert solana.export_secret(SEED) not in json.dumps(sol.get("/api/tresor").json())
    fx.STATE["tokens"] = [(solana.USDC_MINT, "12.5"), (fx.GOOD_MINT, "23810.5")]
    balance = sol.get(f"/api/tresor/wallets/{w['id']}/kontostand").json()
    assets = {p["asset"]: p for p in balance["posten"]}
    assert assets["SOL"]["amount"] == "2.5" and assets["USDC"]["amount"] == "12.5"
    assert any(p.get("mint") == fx.GOOD_MINT for p in balance["posten"])
    row = core.db.one("SELECT * FROM wallets WHERE id = ?", (w["id"],))
    import asyncio

    res = asyncio.run(wallets.pay(core, core.db.one("SELECT * FROM users WHERE role = 'admin'"), row, amount="0.05",
                                  asset="SOL", recipient=FRIEND, purpose="Test", channel="web"))
    sent = [s for s in fx.SENT if s["kind"] == "sol"]
    assert sent and sent[-1]["valid"] and sent[-1]["payer"] == w["address"]
    assert "solscan.io/tx/" in json.dumps(res)


def test_solana_wallet_rejects_bad_key(sol):
    bad = sol.post("/api/tresor/wallets", json={"kind": "solana", "network": "solana", "private_key": "kaputt",
                                                 "limits": {"pro_zahlung": 5, "pro_tag": 5, "pro_monat": 5}})
    assert bad.status_code == 422
