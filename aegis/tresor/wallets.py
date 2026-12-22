"""Wallets und Konto für Ægis (2026-12-10).

Arten:
* ``evm`` – eigene Krypto-Wallet in Ethereum-kompatiblen Netzen (Ethereum, Base, Arbitrum, Optimism, Polygon und die
  Testnetze Sepolia/Base Sepolia). Ægis erzeugt den Schlüssel selbst (oder man importiert einen), er liegt nur im
  Tresor. Zahlbar: die Netzwährung und USDC.
* ``bunq`` – ein eigenes Unterkonto bei der bunq-Bank (Ägis bekommt einen API-Schlüssel, am besten auf ein
  Unterkonto mit kleinem Guthaben beschränkt). Überweisung per IBAN, Kontostand.
* ``solana`` – eigene Solana-Wallet (2026-12-10). Neu
  erzeugt oder importiert (Phantom/Solflare-Export, solana-keygen-Datei). Zahlbar: SOL; Token (USDC, Meme-Coins)
  werden angezeigt und von der Trading-Seite über Jupiter getauscht – auch das nur durch die Geldsperre.
* ``boerse`` – Börsenkonto (Kraken oder Binance) per API-Schlüssel, für die Trading-Seite. Auszahlungen gibt es über
  Ægis nicht: Den Schlüssel bitte nur mit „Handeln“ anlegen, ohne „Abheben“.
* ``beobachten`` – nur ansehen (Adresse ohne Schlüssel), z. B. die eigene Hardware-Wallet. Ægis kann nie zahlen.

Jede Zahlung: ``pay()`` → Kurs in Euro → ``geldsperre.authorize()`` → erst dann Schlüssel aus dem Tresor → senden →
``geldsperre.settle()``. Die Netz-Adressen (RPC) sind öffentliche Knoten und lassen sich je Wallet ändern.
"""
from __future__ import annotations

import base64
import json
import secrets
import time
import uuid
from decimal import Decimal, InvalidOperation
from typing import Any

import httpx

from ..core import Core
from ..db import now
from . import evm, geldsperre, mnemonic, solana, vault

NETWORKS: dict[str, dict[str, Any]] = {
    "base": {"name": "Base", "chain_id": 8453, "native": "ETH", "rpc": "https://mainnet.base.org",
             "explorer": "https://basescan.org", "usdc": "0x833589fCD6eDb6E08f4c7C32D4f71b54bdA02913", "test": False},
    "ethereum": {"name": "Ethereum", "chain_id": 1, "native": "ETH", "rpc": "https://ethereum-rpc.publicnode.com",
                 "explorer": "https://etherscan.io", "usdc": "0xA0b86991c6218b36c1d19D4a2e9Eb0cE3606eB48", "test": False},
    "arbitrum": {"name": "Arbitrum", "chain_id": 42161, "native": "ETH", "rpc": "https://arb1.arbitrum.io/rpc",
                 "explorer": "https://arbiscan.io", "usdc": "0xaf88d065e77c8cC2239327C5EDb3A432268e5831", "test": False},
    "optimism": {"name": "Optimism", "chain_id": 10, "native": "ETH", "rpc": "https://mainnet.optimism.io",
                 "explorer": "https://optimistic.etherscan.io", "usdc": "0x0b2C639c533813f4Aa9D7837CAf62653d097Ff85",
                 "test": False},
    "polygon": {"name": "Polygon", "chain_id": 137, "native": "POL", "rpc": "https://polygon-rpc.com",
                "explorer": "https://polygonscan.com", "usdc": "0x3c499c542cEF5E3811e1192ce70d8cC03d5c3359", "test": False},
    "sepolia": {"name": "Sepolia (Testnetz)", "chain_id": 11155111, "native": "ETH",
                "rpc": "https://ethereum-sepolia-rpc.publicnode.com", "explorer": "https://sepolia.etherscan.io",
                "usdc": "0x1c7D4B196Cb0C7B01d743Fbc6116a902379C7238", "test": True},
    "base-sepolia": {"name": "Base Sepolia (Testnetz)", "chain_id": 84532, "native": "ETH",
                     "rpc": "https://sepolia.base.org", "explorer": "https://sepolia.basescan.org",
                     "usdc": "0x036CbD53842c5426634e7929541eC2318f3dCF7e", "test": True},
}
SOLANA_NETWORKS: dict[str, dict[str, Any]] = {
    "solana": {"name": "Solana", "native": "SOL", "rpc": "https://api.mainnet-beta.solana.com",
               "explorer": "https://solscan.io", "suffix": "", "test": False, "solana": True},
    "solana-devnet": {"name": "Solana Devnet (Testnetz)", "native": "SOL", "rpc": "https://api.devnet.solana.com",
                      "explorer": "https://solscan.io", "suffix": "?cluster=devnet", "test": True, "solana": True},
}
ALL_NETWORKS: dict[str, dict[str, Any]] = {**NETWORKS, **SOLANA_NETWORKS}
KINDS = {"evm": "Krypto-Wallet", "solana": "Solana-Wallet", "bunq": "Bankkonto (bunq)", "boerse": "Börsenkonto",
         "beobachten": "Nur beobachten"}
BUNQ_URL = "https://api.bunq.com/v1"
BUNQ_SANDBOX = "https://public-api.sandbox.bunq.com/v1"
_PRICE_IDS = {"ETH": "ethereum", "POL": "polygon-ecosystem-token", "USDC": "usd-coin", "SOL": "solana"}
_prices: dict[str, tuple[float, float]] = {}
PRICE_TTL = 300


class WalletError(Exception):
    pass


def _client(core: Core, **kw) -> httpx.AsyncClient:
    return httpx.AsyncClient(timeout=20, transport=core.http_transport, **kw)


def _limits(wallet: dict) -> dict:
    return geldsperre.limits_of(wallet)


def public(core: Core, wallet: dict) -> dict:
    """Für Oberfläche und Werkzeuge – ohne Schlüssel, mit Ausgaben und Grenzen."""
    net = ALL_NETWORKS.get(wallet.get("network") or "", {})
    out = {k: wallet[k] for k in ("id", "name", "kind", "network", "address", "currency", "enabled", "locked",
                                  "lock_reason", "locked_at", "telegram", "note", "created_at")}
    if wallet["kind"] == "boerse":
        from . import boerse

        net = {"name": boerse.EXCHANGES.get(wallet["network"], {}).get("name", wallet["network"])}
    out.update(kind_label=KINDS.get(wallet["kind"], wallet["kind"]), network_name=net.get("name", ""),
               test=bool(net.get("test")), explorer=_explorer(net, wallet), has_key=bool(vault.meta(core, f"wallet:{wallet['id']}")),
               can_pay=wallet["kind"] != "beobachten", usage=geldsperre.usage(core, wallet))
    return out


def _explorer(net: dict, wallet: dict) -> str:
    if not net or not wallet.get("address") or not net.get("explorer"):
        return ""
    if net.get("solana"):
        return f"{net['explorer']}/account/{wallet['address']}{net['suffix']}"
    return f"{net['explorer']}/address/{wallet['address']}"


def is_solana(wallet: dict) -> bool:
    return bool(SOLANA_NETWORKS.get(wallet.get("network") or ""))


# --- Anlegen -------------------------------------------------------------------------------------------------------
def create(core: Core, user: dict, body: dict) -> dict:
    kind = body.get("kind") or "evm"
    if kind not in KINDS:
        raise WalletError("Unbekannte Art.")
    name = str(body.get("name") or "").strip()[:80] or ("Ægis-Wallet" if kind == "evm" else "Ægis-Konto")
    limits = geldsperre.clean_limits(body.get("limits"))
    wallet_id = secrets.token_hex(6)
    network, address, currency, secret, keys = "", "", "", {}, set()
    path = ""  # Ableitungspfad, wenn aus einer Recovery Phrase importiert (nur der Schlüssel wird gespeichert)
    if kind == "solana" or (kind == "beobachten" and body.get("network") in SOLANA_NETWORKS):
        network = body.get("network") or "solana"
        if network not in SOLANA_NETWORKS:
            raise WalletError("Unbekanntes Solana-Netz.")
        currency = "SOL"
        if kind == "solana":
            phrase = _phrase(body)
            try:
                if phrase:
                    seed = mnemonic.solana_seed(phrase, body.get("passphrase") or "", body.get("konto") or 0,
                                                body.get("ableitung") or "phantom")
                    path = mnemonic.solana_path(body.get("ableitung") or "phantom", int(body.get("konto") or 0)) or "ohne Pfad"
                else:
                    seed = solana.parse_secret(body["private_key"]) if body.get("private_key") else solana.new_seed()
            except (solana.SolanaError, mnemonic.MnemonicError) as exc:
                raise WalletError(str(exc)) from exc
            address = solana.address_of(seed)
            secret, keys = {"private_key": solana.export_secret(seed)}, {"private_key"}
            if body.get("rpc"):
                secret["rpc"] = str(body["rpc"]).strip()
        else:
            address = str(body.get("address") or "").strip()
            if not solana.valid_address(address):
                raise WalletError("Bitte eine gültige Solana-Adresse (Base58, 32 bis 44 Zeichen) eintragen.")
    elif kind == "boerse":
        from . import boerse

        network = body.get("network") or "kraken"
        if network not in boerse.EXCHANGES:
            raise WalletError("Unbekannte Börse.")
        api_key, api_secret = str(body.get("api_key") or "").strip(), str(body.get("api_secret") or "").strip()
        if len(api_key) < 10 or len(api_secret) < 10:
            raise WalletError("Bitte API-Schlüssel und Geheimnis der Börse eintragen (nur mit Recht „Handeln“, ohne "
                              "„Abheben“).")
        secret, keys = {"api_key": api_key, "api_secret": api_secret}, {"api_key", "api_secret"}
        currency = boerse.EXCHANGES[network]["quote"]
        name = str(body.get("name") or "").strip()[:80] or f"{boerse.EXCHANGES[network]['name']}-Konto"
    elif kind in ("evm", "beobachten"):
        network = body.get("network") or "base"
        if network not in NETWORKS:
            raise WalletError("Unbekanntes Netz.")
        currency = NETWORKS[network]["native"]
        if kind == "evm":
            phrase = _phrase(body)
            try:
                if phrase:
                    private = mnemonic.evm_private(phrase, body.get("passphrase") or "", body.get("konto") or 0)
                    path = f"m/44'/60'/0'/0/{int(body.get('konto') or 0)}"
                else:
                    private = evm.parse_private_key(body["private_key"]) if body.get("private_key") else evm.new_private_key()
            except mnemonic.MnemonicError as exc:
                raise WalletError(str(exc)) from exc
            address = evm.address_of(private)
            secret, keys = {"private_key": "0x" + private.hex()}, {"private_key"}
            if body.get("rpc"):
                secret["rpc"] = str(body["rpc"]).strip()
        else:
            address = str(body.get("address") or "").strip()
            if not evm.valid_address(address):
                raise WalletError("Bitte eine gültige Adresse (0x… mit 40 Hex-Zeichen) eintragen.")
            address = evm.checksum(address)
    else:  # bunq
        api_key = str(body.get("api_key") or "").strip()
        if len(api_key) < 20:
            raise WalletError("Bitte den API-Schlüssel aus der bunq-App eintragen (Profil → Sicherheit → API-Schlüssel).")
        secret, keys = {"api_key": api_key, "sandbox": bool(body.get("sandbox"))}, {"api_key"}
        currency = "EUR"
        network = "bunq-sandbox" if body.get("sandbox") else "bunq"
        address = str(body.get("iban") or "").replace(" ", "").upper()[:34]
    core.db.x("INSERT INTO wallets(id, name, kind, network, address, currency, limits, enabled, telegram, note, "
              "created_at, created_by) VALUES(?,?,?,?,?,?,?,1,?,?,?,?)",
              (wallet_id, name, kind, network, address, currency, json.dumps(limits), int(bool(body.get("telegram"))),
               str(body.get("note") or "")[:500], now(), user["id"]))
    if secret:
        vault.put(core, f"wallet:{wallet_id}", secret, name=name, kind="wallet", user=user, secret_keys=keys)
    core.audit("wallet_angelegt", f"{name} ({KINDS[kind]}, {network}) {address}"
               + (f" – aus Recovery Phrase, Pfad {path}" if path else ""), user)
    return core.db.one("SELECT * FROM wallets WHERE id = ?", (wallet_id,))


def _phrase(body: dict) -> str:
    """Recovery Phrase aus dem eigenen Feld – oder versehentlich ins Schlüsselfeld eingefügt."""
    phrase = str(body.get("phrase") or "").strip()
    if not phrase and mnemonic.looks_like(body.get("private_key")):
        phrase = str(body["private_key"])
    return phrase


def update(core: Core, user: dict, wallet: dict, body: dict) -> dict:
    limits = geldsperre.clean_limits(body.get("limits") if body.get("limits") is not None else _limits(wallet))
    name = str(body.get("name") or wallet["name"]).strip()[:80]
    core.db.x("UPDATE wallets SET name = ?, limits = ?, enabled = ?, telegram = ?, note = ? WHERE id = ?",
              (name, json.dumps(limits), int(bool(body.get("enabled", wallet["enabled"]))),
               int(bool(body.get("telegram", wallet["telegram"]))), str(body.get("note", wallet["note"]) or "")[:500],
               wallet["id"]))
    if body.get("rpc") is not None and wallet["kind"] in ("evm", "solana"):
        vault.put(core, f"wallet:{wallet['id']}", {"rpc": str(body["rpc"]).strip() or None}, name=name, kind="wallet",
                  user=user, secret_keys={"private_key"})
    core.audit("wallet_geaendert", f"{name}: Grenzen {json.dumps(limits, ensure_ascii=False)}", user)
    return core.db.one("SELECT * FROM wallets WHERE id = ?", (wallet["id"],))


def remove(core: Core, user: dict, wallet: dict) -> None:
    core.db.x("DELETE FROM wallets WHERE id = ?", (wallet["id"],))
    vault.remove(core, f"wallet:{wallet['id']}", user)
    core.audit("wallet_geloescht", wallet["name"], user)


def find(core: Core, ref: str) -> dict | None:
    text = (ref or "").strip().lower()
    rows = core.db.q("SELECT * FROM wallets ORDER BY created_at")
    if not text:
        return rows[0] if len(rows) == 1 else None
    for row in rows:
        if text in (row["id"], row["name"].lower(), row["address"].lower()):
            return row
    hits = [r for r in rows if text in r["name"].lower()]
    return hits[0] if len(hits) == 1 else None


# --- Kurse ---------------------------------------------------------------------------------------------------------
async def eur_price(core: Core, asset: str) -> float | None:
    asset = asset.upper()
    if asset == "EUR":
        return 1.0
    hit = _prices.get(asset)
    if hit and time.time() - hit[1] < PRICE_TTL:
        return hit[0]
    coin = _PRICE_IDS.get(asset)
    if not coin:
        return None
    try:
        async with _client(core) as client:
            response = await client.get("https://api.coingecko.com/api/v3/simple/price",
                                        params={"ids": coin, "vs_currencies": "eur"})
            response.raise_for_status()
            price = float(response.json()[coin]["eur"])
    except Exception:  # noqa: BLE001 – kein Kurs → keine Zahlung (geldsperre)
        return None
    _prices[asset] = (price, time.time())
    return price


# --- EVM -----------------------------------------------------------------------------------------------------------
async def _rpc(core: Core, url: str, method: str, params: list) -> Any:
    async with _client(core) as client:
        response = await client.post(url, json={"jsonrpc": "2.0", "id": 1, "method": method, "params": params})
        response.raise_for_status()
        data = response.json()
    if data.get("error"):
        raise WalletError(f"Netz meldet: {data['error'].get('message', data['error'])}")
    return data["result"]


def _rpc_url(core: Core, wallet: dict) -> str:
    custom = (vault.reveal(core, f"wallet:{wallet['id']}", "rpc") if wallet["kind"] in ("evm", "solana") else {}).get("rpc")
    return custom or ALL_NETWORKS[wallet["network"]]["rpc"]


# --- Solana --------------------------------------------------------------------------------------------------------
async def sol_rpc(core: Core, wallet: dict, method: str, params: list) -> Any:
    return await _rpc(core, _rpc_url(core, wallet), method, params)


async def _sol_balance(core: Core, wallet: dict) -> list[dict]:
    lamports = (await sol_rpc(core, wallet, "getBalance", [wallet["address"], {"commitment": "confirmed"}]))["value"]
    out = [{"asset": "SOL", "amount": str(solana.from_lamports(int(lamports)).normalize())}]
    tokens: dict[str, Decimal] = {}
    for program in (solana.TOKEN_PROGRAM, solana.TOKEN_2022_PROGRAM):
        try:
            res = await sol_rpc(core, wallet, "getTokenAccountsByOwner",
                                [wallet["address"], {"programId": program}, {"encoding": "jsonParsed"}])
        except WalletError:
            continue
        for acc in (res or {}).get("value", []):
            info = (((acc.get("account") or {}).get("data") or {}).get("parsed") or {}).get("info") or {}
            amount = Decimal(str(((info.get("tokenAmount") or {}).get("uiAmountString")) or "0"))
            if amount > 0 and info.get("mint"):
                tokens[info["mint"]] = tokens.get(info["mint"], Decimal(0)) + amount
    for mint, amount in tokens.items():
        out.append({"asset": "USDC" if mint == solana.USDC_MINT else mint[:4] + "…" + mint[-4:], "mint": mint,
                    "amount": str(amount.normalize())})
    return out


async def sol_seed(core: Core, wallet: dict, why: str) -> bytes:
    """Den Schlüssel einer Solana-Wallet – nur aufrufen, NACHDEM die Geldsperre zugestimmt hat."""
    return solana.parse_secret(vault.reveal(core, f"wallet:{wallet['id']}", why)["private_key"])


async def sol_send(core: Core, wallet: dict, tx_base64: str) -> str:
    return await sol_rpc(core, wallet, "sendTransaction", [tx_base64, {"encoding": "base64", "maxRetries": 3,
                                                                       "preflightCommitment": "confirmed"}])


async def _sol_transfer(core: Core, wallet: dict, seed: bytes, amount: Decimal, to: str) -> str:
    blockhash = (await sol_rpc(core, wallet, "getLatestBlockhash", [{"commitment": "confirmed"}]))["value"]["blockhash"]
    raw, signature = solana.signed_transfer(seed, to, solana.to_lamports(amount), blockhash)
    sent = await sol_send(core, wallet, raw)
    return sent or signature


async def _evm_balance(core: Core, wallet: dict) -> list[dict]:
    net = NETWORKS[wallet["network"]]
    url = _rpc_url(core, wallet)
    native = int(await _rpc(core, url, "eth_getBalance", [wallet["address"], "latest"]), 16)
    out = [{"asset": net["native"], "amount": str(evm.from_units(native, 18).normalize())}]
    if net.get("usdc"):
        try:
            raw = await _rpc(core, url, "eth_call", [{"to": net["usdc"], "data": evm.erc20_balance_call(wallet["address"])},
                                                     "latest"])
            out.append({"asset": "USDC", "amount": str(evm.from_units(int(raw or "0x0", 16), 6).normalize())})
        except (WalletError, ValueError):
            pass
    return out


async def _evm_send(core: Core, wallet: dict, private: bytes, asset: str, amount: Decimal, to: str) -> str:
    net = NETWORKS[wallet["network"]]
    url = _rpc_url(core, wallet)
    sender = wallet["address"]
    nonce = int(await _rpc(core, url, "eth_getTransactionCount", [sender, "pending"]), 16)
    base_fee = int((await _rpc(core, url, "eth_getBlockByNumber", ["latest", False]))["baseFeePerGas"], 16)
    try:
        tip = int(await _rpc(core, url, "eth_maxPriorityFeePerGas", []), 16)
    except WalletError:
        tip = 10 ** 8
    max_fee = base_fee * 2 + tip
    if asset == net["native"]:
        value, data, target = evm.to_units(amount, 18), b"", to
    else:
        value, data, target = 0, evm.erc20_transfer(to, evm.to_units(amount, 6)), net["usdc"]
    estimate = await _rpc(core, url, "eth_estimateGas", [{"from": sender, "to": target, "value": hex(value),
                                                          "data": "0x" + data.hex()}])
    gas = int(int(estimate, 16) * 1.2) + 1000
    raw, tx_hash = evm.sign_transaction(private, chain_id=net["chain_id"], nonce=nonce, to=target, value=value,
                                        gas=gas, max_fee=max_fee, max_priority_fee=tip, data=data)
    sent = await _rpc(core, url, "eth_sendRawTransaction", [raw])
    return sent or tx_hash


# --- bunq ----------------------------------------------------------------------------------------------------------
class Bunq:
    """bunq-API (https://doc.bunq.com): Installation → Gerät → Sitzung, Anfragen mit RSA-Signatur des Inhalts."""

    def __init__(self, core: Core, wallet: dict):
        self.core, self.wallet = core, wallet
        self.secret = vault.reveal(core, f"wallet:{wallet['id']}", "bunq")
        self.base = BUNQ_SANDBOX if self.secret.get("sandbox") else BUNQ_URL
        self.owner = f"wallet:{wallet['id']}:bunq"

    def _sign(self, body: str, private_pem: str) -> str:
        from cryptography.hazmat.primitives import hashes, serialization
        from cryptography.hazmat.primitives.asymmetric import padding

        key = serialization.load_pem_private_key(private_pem.encode(), password=None)
        return base64.b64encode(key.sign(body.encode(), padding.PKCS1v15(), hashes.SHA256())).decode()

    def _headers(self, token: str = "") -> dict:
        headers = {"Content-Type": "application/json", "Cache-Control": "no-cache", "User-Agent": "Aegis",
                   "X-Bunq-Language": "de_DE", "X-Bunq-Region": "de_DE", "X-Bunq-Geolocation": "0 0 0 0 000",
                   "X-Bunq-Client-Request-Id": str(uuid.uuid4())}
        if token:
            headers["X-Bunq-Client-Authentication"] = token
        return headers

    async def _call(self, client: httpx.AsyncClient, method: str, path: str, body: dict | None, token: str,
                    private_pem: str = "") -> list:
        payload = json.dumps(body, separators=(",", ":")) if body is not None else ""
        headers = self._headers(token)
        if private_pem and payload:
            headers["X-Bunq-Client-Signature"] = self._sign(payload, private_pem)
        response = await client.request(method, self.base + path, content=payload or None, headers=headers)
        data = response.json() if response.content else {}
        if response.status_code >= 400:
            errors = "; ".join(e.get("error_description_translated") or e.get("error_description", "")
                               for e in data.get("Error", [])) or f"HTTP {response.status_code}"
            raise WalletError(f"bunq: {errors}")
        return data.get("Response", [])

    async def context(self, client: httpx.AsyncClient) -> dict:
        ctx = vault.local_get(self.core, self.owner)
        if ctx.get("session") and ctx.get("expires", 0) > time.time() + 60:
            return ctx
        from cryptography.hazmat.primitives import serialization
        from cryptography.hazmat.primitives.asymmetric import rsa

        if not ctx.get("private_pem"):
            key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
            ctx["private_pem"] = key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                                   serialization.NoEncryption()).decode()
            ctx["public_pem"] = key.public_key().public_bytes(serialization.Encoding.PEM,
                                                              serialization.PublicFormat.SubjectPublicKeyInfo).decode()
        if not ctx.get("installation"):
            items = await self._call(client, "POST", "/installation", {"client_public_key": ctx["public_pem"]}, "")
            ctx["installation"] = next(i["Token"]["token"] for i in items if "Token" in i)
            vault.local_put(self.core, self.owner, ctx)
        if not ctx.get("device"):
            await self._call(client, "POST", "/device-server", {"description": "Ægis", "secret": self.secret["api_key"],
                                                                "permitted_ips": ["*"]}, ctx["installation"],
                             ctx["private_pem"])
            ctx["device"] = True
            vault.local_put(self.core, self.owner, ctx)
        items = await self._call(client, "POST", "/session-server", {"secret": self.secret["api_key"]},
                                 ctx["installation"], ctx["private_pem"])
        ctx["session"] = next(i["Token"]["token"] for i in items if "Token" in i)
        user = next((v for i in items for k, v in i.items() if k.startswith("User")), {})
        ctx["user_id"] = user.get("id")
        ctx["expires"] = time.time() + int(user.get("session_timeout") or 3600) - 120
        vault.local_put(self.core, self.owner, ctx)
        return ctx

    async def accounts(self) -> list[dict]:
        async with _client(self.core) as client:
            ctx = await self.context(client)
            items = await self._call(client, "GET", f"/user/{ctx['user_id']}/monetary-account-bank", None, ctx["session"])
        out = []
        for item in items:
            acc = item.get("MonetaryAccountBank") or {}
            if acc.get("status") not in (None, "ACTIVE"):
                continue
            iban = next((a["value"] for a in acc.get("alias", []) if a.get("type") == "IBAN"), "")
            out.append({"id": acc.get("id"), "name": acc.get("description", ""), "iban": iban,
                        "balance": (acc.get("balance") or {}).get("value", "0"),
                        "currency": (acc.get("balance") or {}).get("currency", "EUR")})
        return out

    def _account(self, accounts: list[dict]) -> dict:
        wanted = (self.wallet.get("address") or "").replace(" ", "").upper()
        for acc in accounts:
            if wanted and acc["iban"].replace(" ", "").upper() == wanted:
                return acc
        if wanted or not accounts:
            raise WalletError("Das hinterlegte Unterkonto (IBAN) gibt es in diesem bunq-Zugang nicht.")
        return accounts[0]

    async def balance(self) -> list[dict]:
        acc = self._account(await self.accounts())
        return [{"asset": acc["currency"], "amount": acc["balance"], "iban": acc["iban"]}]

    async def pay(self, amount: Decimal, iban: str, name: str, purpose: str) -> str:
        acc = self._account(await self.accounts())
        async with _client(self.core) as client:
            ctx = await self.context(client)
            items = await self._call(client, "POST", f"/user/{ctx['user_id']}/monetary-account/{acc['id']}/payment",
                                     {"amount": {"value": f"{amount:.2f}", "currency": "EUR"},
                                      "counterparty_alias": {"type": "IBAN", "value": iban, "name": name or iban},
                                      "description": purpose[:140]}, ctx["session"], ctx["private_pem"])
        return str(next((i["Id"]["id"] for i in items if "Id" in i), ""))


# --- Kontostand & Zahlen -------------------------------------------------------------------------------------------
async def balance(core: Core, wallet: dict) -> dict:
    try:
        if wallet["kind"] == "solana" or (wallet["kind"] == "beobachten" and is_solana(wallet)):
            items = await _sol_balance(core, wallet)
        elif wallet["kind"] == "boerse":
            from . import boerse

            items = await boerse.client(core, wallet).balance()
        elif wallet["kind"] in ("evm", "beobachten"):
            items = await _evm_balance(core, wallet)
        else:
            items = await Bunq(core, wallet).balance()
    except (httpx.HTTPError, WalletError, vault.VaultError, KeyError, ValueError) as exc:
        return {"fehler": str(exc) or exc.__class__.__name__, "posten": []}
    total = 0.0
    for item in items:
        price = await eur_price(core, item["asset"]) if not item.get("mint") or item["asset"] == "USDC" else None
        item["eur"] = round(float(Decimal(item["amount"])) * price, 2) if price is not None else None
        total += item["eur"] or 0
    return {"posten": items, "eur": round(total, 2), "stand": now()}


def _amount(text: Any) -> Decimal:
    try:
        value = Decimal(str(text).replace(",", ".").strip())
    except InvalidOperation as exc:
        raise WalletError("Der Betrag ist keine Zahl.") from exc
    if value <= 0:
        raise WalletError("Der Betrag muss größer als 0 sein.")
    return value


async def quote(core: Core, wallet: dict, amount: Any, asset: str = "") -> tuple[Decimal, str, float | None]:
    value = _amount(amount)
    asset = (asset or wallet["currency"] or "").upper()
    if wallet["kind"] == "evm":
        net = NETWORKS[wallet["network"]]
        if asset not in (net["native"], "USDC"):
            raise WalletError(f"Mit dieser Wallet geht {net['native']} oder USDC.")
    elif wallet["kind"] == "solana":
        if asset not in ("SOL", ""):
            raise WalletError("Mit einer Solana-Wallet zahlt Ægis in SOL. Token tauscht die Trading-Seite.")
        asset = "SOL"
    elif wallet["kind"] == "boerse":
        raise WalletError("Von einem Börsenkonto zahlt Ægis nicht – es dient nur dem Handel auf der Trading-Seite.")
    elif wallet["kind"] == "bunq":
        asset = "EUR"
    price = await eur_price(core, asset)
    return value, asset, (round(float(value) * price, 2) if price is not None else None)


async def pay(core: Core, user: dict, wallet: dict, *, amount: Any, asset: str, recipient: str, recipient_name: str = "",
              purpose: str = "", channel: str = "web") -> dict:
    """Eine Zahlung – immer durch die Geldsperre. Liefert das Ergebnis für Werkzeug und Oberfläche."""
    if wallet["kind"] == "beobachten":
        raise WalletError("Diese Wallet ist nur zum Beobachten – Ægis hat keinen Schlüssel dafür.")
    recipient = (recipient or "").strip()
    if wallet["kind"] == "evm":
        if not evm.valid_address(recipient):
            raise WalletError("Die Empfänger-Adresse ist ungültig (0x… mit 40 Hex-Zeichen, Prüfsumme beachten).")
        recipient = evm.checksum(recipient)
    elif wallet["kind"] == "solana":
        if not solana.valid_address(recipient):
            raise WalletError("Die Empfänger-Adresse ist keine gültige Solana-Adresse.")
    elif wallet["kind"] == "boerse":
        raise WalletError("Von einem Börsenkonto zahlt Ægis nicht – es dient nur dem Handel auf der Trading-Seite.")
    else:
        recipient = recipient.replace(" ", "").upper()
        if not (15 <= len(recipient) <= 34 and recipient[:2].isalpha()):
            raise WalletError("Bitte eine IBAN als Empfänger angeben.")
    value, asset, eur = await quote(core, wallet, amount, asset)
    reservation = await geldsperre.authorize(core, wallet, amount=str(value), asset=asset, eur=eur, recipient=recipient,
                                             purpose=purpose, channel=channel, user=user)
    try:
        if wallet["kind"] == "evm":
            secret = vault.reveal(core, f"wallet:{wallet['id']}", "zahlung")
            private = evm.parse_private_key(secret["private_key"])
            tx = await _evm_send(core, wallet, private, asset, value, recipient)
            del private, secret
            link = f"{NETWORKS[wallet['network']]['explorer']}/tx/{tx}"
        elif wallet["kind"] == "solana":
            seed = await sol_seed(core, wallet, "zahlung")
            tx = await _sol_transfer(core, wallet, seed, value, recipient)
            del seed
            net = SOLANA_NETWORKS[wallet["network"]]
            link = f"{net['explorer']}/tx/{tx}{net['suffix']}"
        else:
            tx = await Bunq(core, wallet).pay(value, recipient, recipient_name, purpose)
            link = ""
    except (WalletError, vault.VaultError, ValueError, KeyError) as exc:
        geldsperre.settle(core, reservation, False, note=str(exc))
        raise WalletError(str(exc)) from exc
    except httpx.HTTPError as exc:  # unklar, ob die Zahlung durchging: zählt weiter gegen die Grenzen
        core.db.x("UPDATE wallet_ledger SET status = 'unklar', note = ? WHERE id = ?", (str(exc)[:300], reservation.id))
        raise WalletError("Die Verbindung brach beim Senden ab – ob die Zahlung durchging, ist unklar. Sie zählt "
                          "vorsichtshalber gegen die Grenzen. Bitte im Verlauf nachsehen.") from exc
    geldsperre.settle(core, reservation, True, tx=tx)
    core.audit("wallet_zahlung", f"{wallet['name']}: {value} {asset} (~{geldsperre._eur(eur)} €) an {recipient} – {purpose} [{tx}]",
               user)
    return {"ok": True, "wallet": wallet["name"], "betrag": f"{value.normalize()} {asset}", "eur": eur,
            "empfaenger": recipient_name or recipient, "zweck": purpose, "transaktion": tx, "link": link,
            "noch_heute": round(_limits(wallet)["pro_tag"] - geldsperre.usage(core, wallet)["heute"], 2)}


def history(core: Core, wallet: dict, limit: int = 50) -> list[dict]:
    return core.db.q("SELECT id, ts, amount, asset, amount_eur, recipient, purpose, status, tx, channel, note "
                     "FROM wallet_ledger WHERE wallet_id = ? ORDER BY ts DESC LIMIT ?", (wallet["id"], limit))


def export_key(core: Core, user: dict, wallet: dict) -> str:
    if wallet["kind"] not in ("evm", "solana"):
        raise WalletError("Nur Krypto-Wallets haben einen exportierbaren Schlüssel.")
    core.audit("wallet_schluessel_export", wallet["name"], user)
    return vault.reveal(core, f"wallet:{wallet['id']}", "export durch Admin")["private_key"]
