"""Wallet aus Recovery Phrase (Seed-Wörter) – BIP39, ohne Fremdpakete.

Phantom, Solflare, MetaMask &
Co. geben beim Sichern 12 oder 24 Wörter aus, keinen privaten Schlüssel. Daraus leitet Ægis den Schlüssel genauso ab wie
die Wallet-Apps:

* **BIP39:** Wörter prüfen (offizielle englische Liste, Prüfsumme), Seed = PBKDF2-HMAC-SHA512(Wörter, „mnemonic“ +
  optionales Passwort, 2048 Runden).
* **Solana:** SLIP-0010 (Ed25519, nur gehärtete Schritte).
  - ``phantom`` – ``m/44'/501'/{konto}'/0'`` (Phantom, Solflare, Backpack, Solana CLI mit ``--derivation-path``)
  - ``kurz`` – ``m/44'/501'/{konto}'`` (Trust Wallet, ältere Solflare-Konten)
  - ``cli`` – ohne Pfad, die ersten 32 Bytes des Seeds (``solana-keygen recover`` ohne Pfad)
* **EVM:** BIP32 (secp256k1) ``m/44'/60'/0'/0/{konto}`` (MetaMask, Rabby, Coinbase Wallet, Ledger Live).

Gespeichert wird NUR der abgeleitete private Schlüssel des gewählten Kontos (verschlüsselt im Tresor), nie die Wörter –
so kann Ægis an keine anderen Konten derselben Phrase.
"""
from __future__ import annotations

import difflib
import hashlib
import hmac
import re
import unicodedata
from functools import lru_cache
from pathlib import Path

from . import evm, solana

LENGTHS = (12, 15, 18, 21, 24)
HARDENED = 0x80000000
SOLANA_SCHEMES = {
    "phantom": "Phantom, Solflare, Backpack (Standard)",
    "kurz": "Trust Wallet, ältere Solflare-Konten",
    "cli": "solana-keygen ohne Pfad",
}


class MnemonicError(ValueError):
    pass


@lru_cache(maxsize=1)
def wordlist() -> tuple[str, ...]:
    words = tuple((Path(__file__).with_name("bip39_english.txt")).read_text(encoding="utf-8").split())
    assert len(words) == 2048
    return words


def _words(text: str) -> list[str]:
    """Wörter aus einer eingefügten Phrase: Nummerierung („1. abandon“), Kommas, Zeilen und Großschreibung egal."""
    text = unicodedata.normalize("NFKD", text or "").lower()
    return [w for w in re.split(r"[^a-z]+", text) if w]


def looks_like(text: str | None) -> bool:
    """Sieht das nach Seed-Wörtern aus (statt nach einem Schlüssel)?"""
    words = _words(text or "")
    return len(words) >= 12 and sum(w in _index() for w in words) >= len(words) * 0.75


@lru_cache(maxsize=1)
def _index() -> dict[str, int]:
    return {w: i for i, w in enumerate(wordlist())}


def normalize(text: str) -> str:
    """Prüft Länge, jedes Wort und die Prüfsumme; liefert die Phrase in Normalform (Wörter mit einem Leerzeichen)."""
    words = _words(text)
    if len(words) not in LENGTHS:
        raise MnemonicError(f"Eine Recovery Phrase hat 12, 15, 18, 21 oder 24 Wörter – hier sind es {len(words)}.")
    index = _index()
    for pos, word in enumerate(words, 1):
        if word not in index:
            close = difflib.get_close_matches(word, wordlist(), n=1, cutoff=0.75)
            hint = f" Meintest du „{close[0]}“?" if close else ""
            raise MnemonicError(f"Wort {pos} („{word}“) gibt es in der Wortliste nicht.{hint}")
    bits = "".join(f"{index[w]:011b}" for w in words)
    cut = len(bits) * 32 // 33
    entropy = int(bits[:cut], 2).to_bytes(cut // 8, "big")
    check = bin(int.from_bytes(hashlib.sha256(entropy).digest(), "big"))[2:].zfill(256)[:len(bits) - cut]
    if bits[cut:] != check:
        raise MnemonicError("Die Prüfsumme stimmt nicht – wahrscheinlich ist ein Wort vertauscht oder falsch abgeschrieben.")
    return " ".join(words)


def to_seed(phrase: str, passphrase: str = "") -> bytes:
    words = normalize(phrase)
    salt = "mnemonic" + unicodedata.normalize("NFKD", passphrase or "")
    return hashlib.pbkdf2_hmac("sha512", words.encode("utf-8"), salt.encode("utf-8"), 2048)


def parse_path(path: str) -> list[int]:
    parts = path.strip().split("/")
    if parts[0] != "m":
        raise MnemonicError("Ein Ableitungspfad beginnt mit „m/“.")
    out = []
    for part in parts[1:]:
        hard = part.endswith(("'", "h", "H"))
        num = part.rstrip("'hH")
        if not num.isdigit() or int(num) >= HARDENED:
            raise MnemonicError(f"Ungültiger Teil im Pfad: {part}")
        out.append(int(num) + (HARDENED if hard else 0))
    return out


# --- SLIP-0010 für Ed25519 (Solana) -------------------------------------------------------------------------------------
def ed25519_key(seed: bytes, path: str) -> bytes:
    digest = hmac.new(b"ed25519 seed", seed, hashlib.sha512).digest()
    key, chain = digest[:32], digest[32:]
    for index in parse_path(path):
        if index < HARDENED:
            raise MnemonicError("Bei Ed25519 (Solana) gibt es nur gehärtete Schritte (mit ').")
        digest = hmac.new(chain, b"\x00" + key + index.to_bytes(4, "big"), hashlib.sha512).digest()
        key, chain = digest[:32], digest[32:]
    return key


# --- BIP32 für secp256k1 (EVM) -------------------------------------------------------------------------------------------
def _compressed(private: int) -> bytes:
    x, y = evm._affine(evm._mul(private))
    return bytes([2 + (y & 1)]) + x.to_bytes(32, "big")


def secp256k1_key(seed: bytes, path: str) -> bytes:
    digest = hmac.new(b"Bitcoin seed", seed, hashlib.sha512).digest()
    key, chain = int.from_bytes(digest[:32], "big"), digest[32:]
    if not 0 < key < evm.N:
        raise MnemonicError("Ungültiger Hauptschlüssel – bitte eine andere Phrase verwenden.")
    for index in parse_path(path):
        data = (b"\x00" + key.to_bytes(32, "big") if index >= HARDENED else _compressed(key)) + index.to_bytes(4, "big")
        digest = hmac.new(chain, data, hashlib.sha512).digest()
        tweak = int.from_bytes(digest[:32], "big")
        key = (tweak + key) % evm.N
        if tweak >= evm.N or key == 0:
            raise MnemonicError("Dieser Pfad ergibt keinen gültigen Schlüssel – bitte das nächste Konto wählen.")
        chain = digest[32:]
    return key.to_bytes(32, "big")


# --- Wallets ---------------------------------------------------------------------------------------------------------
def solana_path(scheme: str, account: int) -> str | None:
    if scheme == "cli":
        return None
    if scheme == "kurz":
        return f"m/44'/501'/{account}'"
    if scheme == "phantom":
        return f"m/44'/501'/{account}'/0'"
    raise MnemonicError("Unbekannte Ableitung.")


def solana_seed(phrase: str, passphrase: str = "", account: int = 0, scheme: str = "phantom") -> bytes:
    seed = to_seed(phrase, passphrase)
    path = solana_path(scheme, _account(account))
    return seed[:32] if path is None else ed25519_key(seed, path)


def evm_private(phrase: str, passphrase: str = "", account: int = 0) -> bytes:
    return secp256k1_key(to_seed(phrase, passphrase), f"m/44'/60'/0'/0/{_account(account)}")


def _account(value) -> int:
    try:
        account = int(value or 0)
    except (TypeError, ValueError) as exc:
        raise MnemonicError("Die Kontonummer muss eine Zahl sein.") from exc
    if not 0 <= account < 1000:
        raise MnemonicError("Kontonummer 0 bis 999.")
    return account


def preview(kind: str, phrase: str, passphrase: str = "", accounts: int = 5) -> list[dict]:
    """Adressen der ersten Konten – zum Wiedererkennen der richtigen Wallet. Gibt keine Schlüssel heraus."""
    seed = to_seed(phrase, passphrase)
    out = []
    if kind == "solana":
        for scheme, label in SOLANA_SCHEMES.items():
            for account in range(1 if scheme == "cli" else accounts):
                path = solana_path(scheme, account)
                key = seed[:32] if path is None else ed25519_key(seed, path)
                out.append({"ableitung": scheme, "ableitung_name": label, "konto": account, "pfad": path or "ohne Pfad",
                            "adresse": solana.address_of(key)})
    else:
        for account in range(accounts):
            path = f"m/44'/60'/0'/0/{account}"
            out.append({"ableitung": "evm", "ableitung_name": "MetaMask, Rabby, Ledger Live", "konto": account, "pfad": path,
                        "adresse": evm.address_of(secp256k1_key(seed, path))})
    return out
