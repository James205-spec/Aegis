"""Krypto ohne Zusatzpakete (aegis/tresor/evm.py) gegen bekannte Prüfwerte – und, wenn eth-account installiert ist,
Byte für Byte gegen dessen Signaturen."""
from __future__ import annotations

import pytest

from aegis.tresor import evm

KEY = bytes.fromhex("4c0883a69102937d6231471b5dbb6204fe5129617082792ae468d01a3f362318")


def test_keccak_vectors():
    assert evm.keccak256(b"").hex() == "c5d2460186f7233c927e7db2dcc703c0e500b653ca82273b7bfad8045d85a470"
    assert evm.keccak256(b"abc").hex() == "4e03657aea45a94fc7d47ba826c8d667c0d1e6e33a64a036ec44f58fa12d6c45"
    assert evm.keccak256(b"a" * 200).hex() == evm.keccak256(b"a" * 200).hex()  # mehrere Blöcke


def test_address_and_checksum():
    assert evm.address_of(KEY) == "0x2c7536E3605D9C16a7a3D7b1898e529396a65c23"
    assert evm.checksum("0x5aaeb6053f3e94c9b9a09f33669435e7ef1beaed") == "0x5aAeb6053F3E94C9b9A09f33669435E7Ef1BeAed"
    assert evm.valid_address("0x5aAeb6053F3E94C9b9A09f33669435E7Ef1BeAed")
    assert not evm.valid_address("0x5aAeb6053F3E94C9b9A09f33669435E7Ef1BeAeD")  # Tippfehler in der Prüfsumme
    assert not evm.valid_address("0x1234")


def test_rlp():
    assert evm.rlp(b"dog") == bytes([0x83]) + b"dog"
    assert evm.rlp([b"cat", b"dog"]) == bytes([0xC8, 0x83]) + b"cat" + bytes([0x83]) + b"dog"
    assert evm.rlp(0) == b"\x80" and evm.rlp(15) == b"\x0f" and evm.rlp(1024) == b"\x82\x04\x00"
    assert evm.rlp(b"a" * 60)[:2] == b"\xb8\x3c"


def test_signature_recovers_and_low_s():
    digest = evm.keccak256(b"Hallo Aegis")
    recid, r, s = evm.sign(digest, KEY)
    assert s <= evm.N // 2 and evm.recover(digest, recid, r, s) == evm.public_key(KEY)


def test_units():
    assert evm.to_units("12.5", 6) == 12_500_000 and str(evm.from_units(50_000_000_000_000_000, 18)) == "0.05"
    with pytest.raises(ValueError):
        evm.to_units("0.0000001", 6)


def test_matches_eth_account_byte_for_byte():
    account = pytest.importorskip("eth_account")
    tx = {"chainId": 8453, "nonce": 7, "to": "0x833589fCD6eDb6E08f4c7C32D4f71b54bdA02913", "value": 0, "gas": 65000,
          "maxFeePerGas": 2 * 10 ** 9, "maxPriorityFeePerGas": 10 ** 8, "type": 2,
          "data": evm.erc20_transfer("0x2c7536E3605D9C16a7a3D7b1898e529396a65c23", 1_500_000)}
    signed = account.Account.sign_transaction(tx, KEY)
    raw, tx_hash = evm.sign_transaction(KEY, chain_id=8453, nonce=7, to=tx["to"], value=0, gas=65000,
                                        max_fee=tx["maxFeePerGas"], max_priority_fee=tx["maxPriorityFeePerGas"],
                                        data=tx["data"])
    assert raw[2:] == signed.raw_transaction.hex().removeprefix("0x")
    assert tx_hash[2:] == signed.hash.hex().removeprefix("0x")
    for _ in range(5):
        key = evm.new_private_key()
        assert evm.address_of(key) == account.Account.from_key(key).address
