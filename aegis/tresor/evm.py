"""Ethereum & EVM-Netze ohne Zusatzpakete: Keccak-256, secp256k1 (RFC 6979), RLP und EIP-1559-Überweisungen.

Warum selbst gebaut: Ægis läuft auf dem Pi (ARM64), dem Mac und Windows ohne Build-Werkzeuge. ``eth-account`` zöge
ein Dutzend Pakete mit nativen Teilen nach. Die paar Rechenschritte, die eine Wallet braucht, sind überschaubar und
gegen bekannte Prüfwerte getestet (``tests/test_evm.py``, dort auch der Abgleich mit eth-account, wenn installiert).

Was dieses Modul NICHT tut: Geld bewegen, ohne dass vorher die Geldsperre zugestimmt hat. Das Signieren braucht den
privaten Schlüssel, und den gibt nur ``wallets.pay`` nach ``geldsperre.authorize`` aus dem Tresor heraus.
"""
from __future__ import annotations

import hashlib
import hmac
import secrets
from decimal import Decimal

# --- Keccak-256 (die Ethereum-Variante, nicht SHA3-256) ------------------------------------------------------------
_RC = [
    0x0000000000000001, 0x0000000000008082, 0x800000000000808A, 0x8000000080008000, 0x000000000000808B,
    0x0000000080000001, 0x8000000080008081, 0x8000000000008009, 0x000000000000008A, 0x0000000000000088,
    0x0000000080008009, 0x000000008000000A, 0x000000008000808B, 0x800000000000008B, 0x8000000000008089,
    0x8000000000008003, 0x8000000000008002, 0x8000000000000080, 0x000000000000800A, 0x800000008000000A,
    0x8000000080008081, 0x8000000000008080, 0x0000000080000001, 0x8000000080008008,
]
_ROT = [[0, 36, 3, 41, 18], [1, 44, 10, 45, 2], [62, 6, 43, 15, 61], [28, 55, 25, 21, 56], [27, 20, 39, 8, 14]]
_M64 = (1 << 64) - 1


def _rol(x: int, n: int) -> int:
    n %= 64
    return ((x << n) | (x >> (64 - n))) & _M64 if n else x


def _keccak_f(a: list[list[int]]) -> None:
    for rc in _RC:
        c = [a[x][0] ^ a[x][1] ^ a[x][2] ^ a[x][3] ^ a[x][4] for x in range(5)]
        d = [c[(x - 1) % 5] ^ _rol(c[(x + 1) % 5], 1) for x in range(5)]
        for x in range(5):
            for y in range(5):
                a[x][y] ^= d[x]
        b = [[0] * 5 for _ in range(5)]
        for x in range(5):
            for y in range(5):
                b[y][(2 * x + 3 * y) % 5] = _rol(a[x][y], _ROT[x][y])
        for x in range(5):
            for y in range(5):
                a[x][y] = b[x][y] ^ ((~b[(x + 1) % 5][y]) & b[(x + 2) % 5][y])
        a[0][0] ^= rc


def keccak256(data: bytes) -> bytes:
    rate = 136
    padded = bytearray(data) + b"\x01"
    while len(padded) % rate:
        padded += b"\x00"
    padded[-1] |= 0x80
    state = [[0] * 5 for _ in range(5)]
    for off in range(0, len(padded), rate):
        block = padded[off:off + rate]
        for i in range(rate // 8):
            x, y = i % 5, i // 5
            state[x][y] ^= int.from_bytes(block[8 * i:8 * i + 8], "little")
        _keccak_f(state)
    out = b"".join(state[i % 5][i // 5].to_bytes(8, "little") for i in range(4))
    return out


# --- secp256k1 -----------------------------------------------------------------------------------------------------
P = 0xFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFEFFFFFC2F
N = 0xFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFEBAAEDCE6AF48A03BBFD25E8CD0364141
G = (0x79BE667EF9DCBBAC55A06295CE870B07029BFCDB2DCE28D959F2815B16F81798,
     0x483ADA7726A3C4655DA4FBFC0E1108A8FD17B448A68554199C47D08FFB10D4B8)


def _add(p1, p2):
    """Punktaddition in Jacobi-Koordinaten (X, Y, Z); ``None`` = Unendlich."""
    if p1 is None:
        return p2
    if p2 is None:
        return p1
    x1, y1, z1 = p1
    x2, y2, z2 = p2
    z1z1, z2z2 = z1 * z1 % P, z2 * z2 % P
    u1, u2 = x1 * z2z2 % P, x2 * z1z1 % P
    s1, s2 = y1 * z2 * z2z2 % P, y2 * z1 * z1z1 % P
    if u1 == u2:
        if s1 != s2:
            return None
        return _double(p1)
    h = (u2 - u1) % P
    r = (s2 - s1) % P
    h2 = h * h % P
    h3 = h * h2 % P
    x3 = (r * r - h3 - 2 * u1 * h2) % P
    y3 = (r * (u1 * h2 - x3) - s1 * h3) % P
    return x3, y3, h * z1 * z2 % P


def _double(p1):
    if p1 is None:
        return None
    x, y, z = p1
    if y == 0:
        return None
    ysq = y * y % P
    s = 4 * x * ysq % P
    m = 3 * x * x % P
    x3 = (m * m - 2 * s) % P
    y3 = (m * (s - x3) - 8 * ysq * ysq) % P
    return x3, y3, 2 * y * z % P


def _mul(k: int, point=G):
    result = None
    addend = (point[0], point[1], 1)
    while k:
        if k & 1:
            result = _add(result, addend)
        addend = _double(addend)
        k >>= 1
    return result


def _affine(p) -> tuple[int, int]:
    x, y, z = p
    zi = pow(z, -1, P)
    return x * zi * zi % P, y * zi * zi * zi % P


def new_private_key() -> bytes:
    while True:
        key = secrets.token_bytes(32)
        if 0 < int.from_bytes(key, "big") < N:
            return key


def parse_private_key(text: str) -> bytes:
    raw = (text or "").strip().lower().removeprefix("0x")
    if len(raw) != 64 or any(c not in "0123456789abcdef" for c in raw):
        raise ValueError("Ein privater Schlüssel hat 64 Hex-Zeichen (optional mit 0x davor).")
    key = bytes.fromhex(raw)
    if not 0 < int.from_bytes(key, "big") < N:
        raise ValueError("Das ist kein gültiger privater Schlüssel.")
    return key


def public_key(private: bytes) -> bytes:
    x, y = _affine(_mul(int.from_bytes(private, "big")))
    return x.to_bytes(32, "big") + y.to_bytes(32, "big")


def checksum(address: str) -> str:
    """EIP-55-Schreibweise (Groß-/Kleinbuchstaben als Prüfsumme)."""
    raw = address.lower().removeprefix("0x")
    digest = keccak256(raw.encode()).hex()
    return "0x" + "".join(c.upper() if c.isalpha() and int(digest[i], 16) >= 8 else c for i, c in enumerate(raw))


def address_of(private: bytes) -> str:
    return checksum(keccak256(public_key(private))[-20:].hex())


def valid_address(text: str) -> bool:
    raw = (text or "").strip()
    if not raw.startswith("0x") or len(raw) != 42:
        return False
    try:
        int(raw[2:], 16)
    except ValueError:
        return False
    body = raw[2:]
    if body.lower() == body or body.upper() == body:
        return True
    return checksum(raw) == raw  # gemischte Schreibweise muss die Prüfsumme treffen (Tippfehler-Schutz)


def _rfc6979_k(private: bytes, digest: bytes):
    v, k = b"\x01" * 32, b"\x00" * 32
    k = hmac.new(k, v + b"\x00" + private + digest, hashlib.sha256).digest()
    v = hmac.new(k, v, hashlib.sha256).digest()
    k = hmac.new(k, v + b"\x01" + private + digest, hashlib.sha256).digest()
    v = hmac.new(k, v, hashlib.sha256).digest()
    while True:
        v = hmac.new(k, v, hashlib.sha256).digest()
        candidate = int.from_bytes(v, "big")
        if 0 < candidate < N:
            yield candidate
        k = hmac.new(k, v + b"\x00", hashlib.sha256).digest()
        v = hmac.new(k, v, hashlib.sha256).digest()


def sign(digest: bytes, private: bytes) -> tuple[int, int, int]:
    """(Wiederherstellungs-Bit, r, s) mit kleinem s (EIP-2)."""
    d = int.from_bytes(private, "big")
    z = int.from_bytes(digest, "big")
    for k in _rfc6979_k(private, digest):
        rx, ry = _affine(_mul(k))
        r = rx % N
        if r == 0:
            continue
        s = pow(k, -1, N) * (z + r * d) % N
        if s == 0:
            continue
        recid = (ry & 1) | (2 if rx >= N else 0)
        if s > N // 2:
            s = N - s
            recid ^= 1
        return recid, r, s
    raise RuntimeError("unerreichbar")


def recover(digest: bytes, recid: int, r: int, s: int) -> bytes:
    """Öffentlicher Schlüssel (64 Byte) aus einer Signatur – zum Selbsttest nach dem Signieren."""
    x = r + (N if recid & 2 else 0)
    alpha = (pow(x, 3, P) + 7) % P
    beta = pow(alpha, (P + 1) // 4, P)
    y = beta if (beta & 1) == (recid & 1) else P - beta
    rinv = pow(r, -1, N)
    z = int.from_bytes(digest, "big")
    point = _add(_mul(s * rinv % N, (x, y)), _mul((-z * rinv) % N))
    px, py = _affine(point)
    return px.to_bytes(32, "big") + py.to_bytes(32, "big")


# --- RLP -----------------------------------------------------------------------------------------------------------
def _int_bytes(value: int) -> bytes:
    return b"" if value == 0 else value.to_bytes((value.bit_length() + 7) // 8, "big")


def rlp(item) -> bytes:
    if isinstance(item, int):
        item = _int_bytes(item)
    if isinstance(item, (bytes, bytearray)):
        item = bytes(item)
        if len(item) == 1 and item[0] < 0x80:
            return item
        return _len_prefix(len(item), 0x80) + item
    payload = b"".join(rlp(x) for x in item)
    return _len_prefix(len(payload), 0xC0) + payload


def _len_prefix(length: int, offset: int) -> bytes:
    if length < 56:
        return bytes([offset + length])
    raw = _int_bytes(length)
    return bytes([offset + 55 + len(raw)]) + raw


# --- Überweisungen (EIP-1559, Typ 2) -------------------------------------------------------------------------------
def sign_transaction(private: bytes, *, chain_id: int, nonce: int, to: str, value: int, gas: int,
                     max_fee: int, max_priority_fee: int, data: bytes = b"") -> tuple[str, str]:
    """Liefert (Roh-Transaktion als 0x-Hex, Transaktions-Hash)."""
    fields = [chain_id, nonce, max_priority_fee, max_fee, gas, bytes.fromhex(to[2:]), value, data, []]
    digest = keccak256(b"\x02" + rlp(fields))
    recid, r, s = sign(digest, private)
    if recover(digest, recid, r, s) != public_key(private):  # Selbsttest: nie eine kaputte Signatur senden
        raise RuntimeError("Signatur-Selbsttest fehlgeschlagen.")
    raw = b"\x02" + rlp([*fields, recid & 1, r, s])
    return "0x" + raw.hex(), "0x" + keccak256(raw).hex()


def erc20_transfer(to: str, amount: int) -> bytes:
    return bytes.fromhex("a9059cbb") + bytes(12) + bytes.fromhex(to[2:]) + amount.to_bytes(32, "big")


def erc20_balance_call(owner: str) -> str:
    return "0x70a08231" + "0" * 24 + owner[2:].lower()


def to_units(amount: Decimal | str | float, decimals: int) -> int:
    value = Decimal(str(amount)) * (Decimal(10) ** decimals)
    if value != value.to_integral_value():
        raise ValueError(f"Zu viele Nachkommastellen (höchstens {decimals}).")
    return int(value)


def from_units(value: int, decimals: int) -> Decimal:
    return Decimal(value) / (Decimal(10) ** decimals)
