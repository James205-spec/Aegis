"""Wallet aus Recovery Phrase (2026-12-10).

Erwartete Adressen stammen aus den BIP39-Testvektoren bzw. wurden mit der unabhängigen Bibliothek bip_utils gegengeprüft
(Phantom-Pfad m/44'/501'/n'/0', MetaMask-Pfad m/44'/60'/0'/0/n)."""
from __future__ import annotations

import json

import pytest

from aegis.tresor import evm, mnemonic, solana

from . import trading_fixtures as fx
from .conftest import ADMIN

ABOUT = "abandon abandon abandon abandon abandon abandon abandon abandon abandon abandon abandon about"
TOWN = ("town scale panda canal around atom animal spawn father neutral margin claim street park believe upgrade glare "
        "quarter expect borrow tuition evoke hawk organ")


def test_bip39_seed_matches_official_vector():
    assert mnemonic.to_seed(ABOUT).hex() == (
        "5eb00bbddcf069084889a8ab9155568165f5c453ccb85e70811aaed6f6da5fc19a5ac40b389cd370d086206dec8aa6c43daea6690f20ad3d8"
        "d48b2d2ce9e38e4")
    assert mnemonic.to_seed(ABOUT, "TREZOR").hex().startswith("c55257c360c07c72029aebc1b53c05ed0362ada38ead3e3e9efa3708e5349553")


def test_wordlist_is_the_official_one():
    import hashlib
    from pathlib import Path

    raw = (Path(mnemonic.__file__).with_name("bip39_english.txt")).read_bytes()
    assert hashlib.sha256(raw).hexdigest() == "2f5eed53a4727b4bf8880d8f3f199efc90e58503646d9ff8eff3a2ed3b24dbda"


def test_solana_like_phantom_and_solflare():
    assert solana.address_of(mnemonic.solana_seed(ABOUT)) == "HAgk14JpMQLgt6rVgv7cBQFJWFto5Dqxi472uT3DKpqk"
    assert solana.address_of(mnemonic.solana_seed(ABOUT, account=1)) == "Hh8QwFUA6MtVu1qAoq12ucvFHNwCcVTV7hpWjeY1Hztb"
    assert solana.address_of(mnemonic.solana_seed(TOWN, "Ægis")) == "4Y7558juTRmfefeRaKvgNzhdtKFuUyMXRYSoZaTVHdAd"
    # andere Ableitungen ergeben andere Adressen
    assert len({solana.address_of(mnemonic.solana_seed(ABOUT, scheme=s)) for s in mnemonic.SOLANA_SCHEMES}) == 3
    assert mnemonic.solana_seed(ABOUT, scheme="cli") == mnemonic.to_seed(ABOUT)[:32]


def test_evm_like_metamask():
    assert evm.address_of(mnemonic.evm_private(ABOUT)) == "0x9858EfFD232B4033E47d90003D41EC34EcaEda94"
    assert evm.address_of(mnemonic.evm_private(ABOUT, account=1)) == "0x6Fac4D18c912343BF86fa7049364Dd4E424Ab9C0"
    assert evm.address_of(mnemonic.evm_private(TOWN, "Ægis", 3)) == "0x33bEFF815981d09c966cF9D2E90727A57BFF21a3"


def test_slip10_ed25519_vector():
    seed = bytes.fromhex("000102030405060708090a0b0c0d0e0f")
    assert mnemonic.ed25519_key(seed, "m").hex() == "2b4be7f19ee27bbf30c667b642d5f4aa69fd169872f8fc3059c08ebae2eb19e7"
    assert mnemonic.ed25519_key(seed, "m/0'").hex() == "68e0fe46dfb67e368c75379acec591dad19df3cde26e63b93a8e704f1dade7a3"


def test_pasted_phrases_are_forgiving_but_checked():
    numbered = "\n".join(f"{i}. {w.upper()}" for i, w in enumerate(ABOUT.split(), 1))
    assert mnemonic.normalize(numbered) == ABOUT
    assert mnemonic.looks_like(numbered) and not mnemonic.looks_like("4c0883a69102937d6231471b5dbb6204fe5129617082792a")
    with pytest.raises(mnemonic.MnemonicError, match="12, 15, 18, 21 oder 24"):
        mnemonic.normalize("abandon " * 11)
    with pytest.raises(mnemonic.MnemonicError, match="Prüfsumme"):
        mnemonic.normalize("abandon " * 12)
    with pytest.raises(mnemonic.MnemonicError, match="Meintest du „abandon“"):
        mnemonic.normalize(ABOUT.replace("abandon", "abandn", 1))


@pytest.fixture
def unlocked(admin, core):
    core.http_transport = fx.transport()
    fx.reset()
    assert admin.post("/api/tresor/entsperren", json={"password": ADMIN["password"]}).status_code == 200
    return admin


LIMITS = {"pro_zahlung": 10, "pro_tag": 20, "pro_monat": 50, "freigabe_ab": 100}


def test_api_imports_solana_and_evm_from_phrase_and_never_stores_words(unlocked, core):
    sol = unlocked.post("/api/tresor/wallets", json={"kind": "solana", "network": "solana", "phrase": ABOUT,
                                                       "konto": 1, "limits": LIMITS})
    assert sol.status_code == 200, sol.text
    assert sol.json()["address"] == "Hh8QwFUA6MtVu1qAoq12ucvFHNwCcVTV7hpWjeY1Hztb"
    # Wörter versehentlich ins Schlüsselfeld eingefügt: wird erkannt
    eth = unlocked.post("/api/tresor/wallets", json={"kind": "evm", "network": "base", "private_key": ABOUT,
                                                       "limits": LIMITS})
    assert eth.status_code == 200, eth.text
    assert eth.json()["address"] == "0x9858EfFD232B4033E47d90003D41EC34EcaEda94"
    everything = json.dumps(core.db.q("SELECT * FROM vault_secrets")) + json.dumps(core.db.q("SELECT * FROM audit_log"))
    assert "abandon" not in everything
    audit = core.db.val("SELECT detail FROM audit_log WHERE action = 'wallet_angelegt' ORDER BY id DESC LIMIT 1")
    assert "m/44'/60'/0'/0/0" in audit


def test_api_preview_and_errors(unlocked):
    res = unlocked.post("/api/tresor/wallets/vorschau", json={"kind": "solana", "phrase": ABOUT})
    assert res.status_code == 200
    konten = res.json()["konten"]
    assert konten[0] == {"ableitung": "phantom", "ableitung_name": mnemonic.SOLANA_SCHEMES["phantom"], "konto": 0,
                         "pfad": "m/44'/501'/0'/0'", "adresse": "HAgk14JpMQLgt6rVgv7cBQFJWFto5Dqxi472uT3DKpqk"}
    assert "private" not in json.dumps(konten).lower()
    bad = unlocked.post("/api/tresor/wallets", json={"kind": "solana", "network": "solana", "phrase": "abandon " * 12,
                                                       "limits": LIMITS})
    assert bad.status_code == 422 and "Prüfsumme" in bad.json()["detail"]
    unlocked.post("/api/tresor/sperren")
    assert unlocked.post("/api/tresor/wallets/vorschau", json={"kind": "evm", "phrase": ABOUT}).status_code == 423
