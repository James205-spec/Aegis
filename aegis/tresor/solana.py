"""Solana ohne Zusatzpakete: Base58, Ed25519-Schlüssel (über ``cryptography``), SOL-Überweisungen und das Signieren
fertiger Transaktionen (z. B. eines Tauschs von Jupiter).

Warum selbst gebaut: wie ``evm.py`` – Ægis läuft auf Pi, Mac und Windows ohne Build-Werkzeuge. ``solders``/``solana-py``
brächten native Teile mit. Eine Wallet braucht nur wenige, gut prüfbare Schritte (``tests/test_solana.py``).

Was dieses Modul NICHT tut: Geld bewegen, ohne dass vorher die Geldsperre zugestimmt hat. Den privaten Schlüssel gibt
nur ``wallets.pay`` bzw. ``trading.ausfuehren`` nach ``geldsperre.authorize`` aus dem Tresor heraus.
"""
from __future__ import annotations

import base64
import json
import secrets
import struct
from decimal import Decimal

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey, Ed25519PublicKey

ALPHABET = "123456789ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz"
_INDEX = {c: i for i, c in enumerate(ALPHABET)}
SYSTEM_PROGRAM = "11111111111111111111111111111111"
TOKEN_PROGRAM = "TokenkegQfeZyiNwAJbNbGKPFXCWuBvf9Ss623VQ5DA"
TOKEN_2022_PROGRAM = "TokenzQdBNbLqP5VEhdkAS6EPFLC1PHnBqCXEpPxuEb"
SOL_MINT = "So11111111111111111111111111111111111111112"
USDC_MINT = "EPjFWdd5AufqSSqeM2qN1xzybapC8G4wEGGkZwyTDt1v"
LAMPORTS = 10 ** 9


class SolanaError(ValueError):
    pass


# --- Base58 --------------------------------------------------------------------------------------------------------
def b58encode(data: bytes) -> str:
    zeros = len(data) - len(data.lstrip(b"\x00"))
    num = int.from_bytes(data, "big")
    out = ""
    while num:
        num, rem = divmod(num, 58)
        out = ALPHABET[rem] + out
    return "1" * zeros + out


def b58decode(text: str) -> bytes:
    text = (text or "").strip()
    if not text:
        raise SolanaError("Leerer Base58-Text.")
    num = 0
    for char in text:
        if char not in _INDEX:
            raise SolanaError(f"„{char}“ kommt in Base58 nicht vor.")
        num = num * 58 + _INDEX[char]
    zeros = len(text) - len(text.lstrip("1"))
    body = num.to_bytes((num.bit_length() + 7) // 8, "big") if num else b""
    return b"\x00" * zeros + body


def valid_address(text: str) -> bool:
    try:
        return len(b58decode(text)) == 32
    except SolanaError:
        return False


# --- Schlüssel -----------------------------------------------------------------------------------------------------
def new_seed() -> bytes:
    return secrets.token_bytes(32)


def public_key(seed: bytes) -> bytes:
    return Ed25519PrivateKey.from_private_bytes(seed).public_key().public_bytes(
        serialization.Encoding.Raw, serialization.PublicFormat.Raw)


def address_of(seed: bytes) -> str:
    return b58encode(public_key(seed))


def parse_secret(text: str) -> bytes:
    """Privaten Schlüssel aus allen üblichen Formen lesen – liefert den 32-Byte-Kern (Seed).

    * Phantom/Solflare-Export: Base58 von 64 Bytes (Seed + öffentlicher Schlüssel)
    * ``solana-keygen``-Datei: JSON-Liste mit 64 Zahlen
    * 32 oder 64 Bytes als Hex
    """
    raw = (text or "").strip()
    if not raw:
        raise SolanaError("Bitte den privaten Schlüssel eintragen.")
    data: bytes
    if raw.startswith("["):
        try:
            data = bytes(int(x) for x in json.loads(raw))
        except (ValueError, TypeError) as exc:
            raise SolanaError("Die Schlüsseldatei ist keine Liste mit Zahlen von 0 bis 255.") from exc
    elif all(c in "0123456789abcdefABCDEF" for c in raw.removeprefix("0x")) and len(raw.removeprefix("0x")) in (64, 128):
        data = bytes.fromhex(raw.removeprefix("0x"))
    else:
        data = b58decode(raw)
    if len(data) == 64:
        seed, pub = data[:32], data[32:]
        if public_key(seed) != pub:
            raise SolanaError("Schlüssel und öffentlicher Teil passen nicht zusammen – bitte den Export prüfen.")
        return seed
    if len(data) == 32:
        return data
    raise SolanaError("Ein Solana-Schlüssel hat 32 oder 64 Bytes (Phantom: Base58, solana-keygen: JSON-Liste).")


def export_secret(seed: bytes) -> str:
    """So, wie Phantom/Solflare ihn importieren: Base58 von Seed + öffentlichem Schlüssel."""
    return b58encode(seed + public_key(seed))


def sign(seed: bytes, message: bytes) -> bytes:
    return Ed25519PrivateKey.from_private_bytes(seed).sign(message)


def verify(address: str, message: bytes, signature: bytes) -> bool:
    try:
        Ed25519PublicKey.from_public_bytes(b58decode(address)).verify(signature, message)
        return True
    except Exception:  # noqa: BLE001 – falsche Signatur oder Adresse
        return False


# --- Transaktionen -------------------------------------------------------------------------------------------------
def compact_u16(value: int) -> bytes:
    out = bytearray()
    while True:
        byte = value & 0x7F
        value >>= 7
        if value:
            out.append(byte | 0x80)
        else:
            out.append(byte)
            return bytes(out)


def read_compact_u16(data: bytes, offset: int) -> tuple[int, int]:
    value = shift = 0
    for _ in range(3):
        byte = data[offset]
        offset += 1
        value |= (byte & 0x7F) << shift
        if not byte & 0x80:
            return value, offset
        shift += 7
    raise SolanaError("Ungültige Länge in der Transaktion.")


def transfer_message(sender: str, recipient: str, lamports: int, blockhash: str) -> bytes:
    """Nachricht (Legacy-Format) einer SOL-Überweisung über das System-Programm."""
    if sender == recipient:
        raise SolanaError("Absender und Empfänger sind gleich.")
    keys = [b58decode(sender), b58decode(recipient), b58decode(SYSTEM_PROGRAM)]
    header = bytes([1, 0, 1])  # 1 Unterschrift, 0 nur lesende Unterzeichner, 1 nur lesendes Konto (Programm)
    data = struct.pack("<IQ", 2, lamports)  # Anweisung 2 = Transfer
    instruction = bytes([2]) + compact_u16(2) + bytes([0, 1]) + compact_u16(len(data)) + data
    return (header + compact_u16(len(keys)) + b"".join(keys) + b58decode(blockhash)
            + compact_u16(1) + instruction)


def signed_transfer(seed: bytes, recipient: str, lamports: int, blockhash: str) -> tuple[str, str]:
    """(Base64 für ``sendTransaction``, Signatur in Base58 = Transaktions-ID)."""
    message = transfer_message(address_of(seed), recipient, lamports, blockhash)
    signature = sign(seed, message)
    raw = compact_u16(1) + signature + message
    return base64.b64encode(raw).decode(), b58encode(signature)


def message_accounts(message: bytes) -> tuple[int, list[str]]:
    """(nötige Unterschriften, Konten) einer Nachricht – Legacy und Version 0."""
    offset = 1 if message and message[0] & 0x80 else 0
    required = message[offset]
    count, pos = read_compact_u16(message, offset + 3)
    keys = [b58encode(message[pos + 32 * i:pos + 32 * (i + 1)]) for i in range(count)]
    return required, keys


def sign_serialized(seed: bytes, tx_base64: str) -> tuple[str, str]:
    """Eine fertige, unsignierte Transaktion (z. B. ``swapTransaction`` von Jupiter) unterschreiben.

    Prüft vorher: Die eigene Adresse ist der Zahler (Konto 0) und die einzige nötige Unterschrift – sonst könnte eine
    untergeschobene Transaktion fremde Konten bewegen."""
    try:
        raw = bytearray(base64.b64decode(tx_base64))
    except (ValueError, TypeError) as exc:
        raise SolanaError("Die Transaktion ist kein gültiges Base64.") from exc
    count, offset = read_compact_u16(bytes(raw), 0)
    message = bytes(raw[offset + 64 * count:])
    required, keys = message_accounts(message)
    own = address_of(seed)
    if not keys or keys[0] != own:
        raise SolanaError("Die Transaktion ist nicht für diese Wallet gebaut – Ægis unterschreibt sie nicht.")
    if required != 1 or count != 1:
        raise SolanaError("Die Transaktion verlangt weitere Unterschriften – Ægis unterschreibt sie nicht.")
    signature = sign(seed, message)
    raw[offset:offset + 64] = signature
    return base64.b64encode(bytes(raw)).decode(), b58encode(signature)


def to_lamports(amount: Decimal) -> int:
    return int((Decimal(amount) * LAMPORTS).to_integral_value())


def from_lamports(value: int) -> Decimal:
    return Decimal(value) / LAMPORTS
