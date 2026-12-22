"""Nachgestellte Dienste für Solana-Wallet und Trading (Tests und e2e/serve_trading.py): Solana-JSON-RPC, Jupiter,
CoinGecko (SOL/USDC), DexScreener, RugCheck. Alles andere geht an ``tresor_fixtures``.

``SENT`` sammelt, was Ægis „verschickt“ hätte (signierte Transaktionen), ``STATE`` steuert die Antworten."""
from __future__ import annotations

import base64
import json

import httpx

from aegis.tresor import solana

from . import tresor_fixtures as tf

SENT: list[dict] = []
GOOD_MINT = "7GCihgDB8fe6KNjn2MYtkzZcRjQy3t9GHdC8uHYmW2hr"
SCAM_MINT = "9xQeWvG816bUx9EPjHmaT23yvVM2ZWbrrpZb9PusVFin"
STATE: dict = {"lamports": 2_500_000_000, "sol_eur": 150.0, "usdc_eur": 0.92, "confirmed": True, "jup_status": 200,
               "out_amount": 1_000_000_000, "foreign_payer": False, "tokens": [], "honeypot": set()}
BLOCKHASH = solana.b58encode(bytes(range(32)))


def reset() -> None:
    SENT.clear()
    STATE.update(lamports=2_500_000_000, sol_eur=150.0, usdc_eur=0.92, confirmed=True, jup_status=200,
                 out_amount=1_000_000_000, foreign_payer=False, tokens=[], honeypot=set())


def _sol_rpc(body: dict) -> dict:
    method, params = body["method"], body.get("params") or []
    if method == "getBalance":
        result: object = {"context": {"slot": 1}, "value": STATE["lamports"]}
    elif method == "getTokenAccountsByOwner":
        program = (params[1] or {}).get("programId") if len(params) > 1 else ""
        value = [] if program != solana.TOKEN_PROGRAM else [
            {"pubkey": "x", "account": {"data": {"parsed": {"info": {"mint": mint, "tokenAmount": {"uiAmountString": amount}}}}}}
            for mint, amount in STATE["tokens"]]
        result = {"context": {"slot": 1}, "value": value}
    elif method == "getLatestBlockhash":
        result = {"context": {"slot": 1}, "value": {"blockhash": BLOCKHASH, "lastValidBlockHeight": 100}}
    elif method == "sendTransaction":
        raw = base64.b64decode(params[0])
        count, offset = solana.read_compact_u16(raw, 0)
        signature = raw[offset:offset + 64]
        message = raw[offset + 64 * count:]
        _, keys = solana.message_accounts(message)
        SENT.append({"kind": "sol", "raw": params[0], "payer": keys[0],
                     "valid": solana.verify(keys[0], message, signature)})
        result = solana.b58encode(signature)
    elif method == "getSignatureStatuses":
        status = {"confirmationStatus": "confirmed", "err": None} if STATE["confirmed"] else {"confirmationStatus": "processed", "err": {"x": 1}}
        result = {"context": {"slot": 1}, "value": [status]}
    else:
        return {"jsonrpc": "2.0", "id": body.get("id"), "error": {"code": -32601, "message": "unbekannt"}}
    return {"jsonrpc": "2.0", "id": body.get("id"), "result": result}


def _swap_tx(owner: str) -> str:
    """Unsignierte Transaktion wie von Jupiter: Zahler = owner (oder ein fremdes Konto, um die Prüfung zu testen)."""
    payer = solana.address_of(bytes([7]) * 32) if STATE["foreign_payer"] else owner
    message = solana.transfer_message(payer, solana.address_of(bytes([9]) * 32), 1, BLOCKHASH)
    return base64.b64encode(solana.compact_u16(1) + bytes(64) + message).decode()


def _pair(mint: str, symbol: str, liquidity: float, minutes: float) -> dict:
    import time

    return {"chainId": "solana", "dexId": "pumpswap", "url": f"https://dexscreener.com/solana/{mint}",
            "baseToken": {"address": mint, "name": symbol.title(), "symbol": symbol}, "priceUsd": "0.00042",
            "liquidity": {"usd": liquidity}, "marketCap": 420000, "fdv": 420000, "volume": {"m5": 24000, "h1": 90000},
            "priceChange": {"m5": 12.5}, "txns": {"m5": {"buys": 180, "sells": 95}},
            "pairCreatedAt": int((time.time() - minutes * 60) * 1000),
            "info": {"websites": [{"url": "https://example.org"}], "socials": [{"type": "twitter", "url": "https://x.com/x"}]}}


def _rugcheck(mint: str) -> dict:
    if mint == SCAM_MINT:
        return {"mintAuthority": "Creator111", "freezeAuthority": None, "creator": "Dev111", "totalHolders": 40,
                "topHolders": [{"owner": "Dev111", "pct": 41.0, "insider": True}] + [{"owner": f"h{i}", "pct": 3.0} for i in range(9)],
                "markets": [{"lp": {"lpLockedPct": 0}}], "rugged": False,
                "risks": [{"name": "Mint Authority still enabled", "level": "danger"}]}
    return {"mintAuthority": None, "freezeAuthority": None, "creator": "Dev222", "totalHolders": 640,
            "topHolders": [{"owner": "Dev222", "pct": 2.0}] + [{"owner": f"h{i}", "pct": 1.6} for i in range(9)],
            "markets": [{"lp": {"lpLockedPct": 100}}], "rugged": False, "risks": []}


def handler(request: httpx.Request) -> httpx.Response:
    host, path = request.url.host, request.url.path
    body = json.loads(request.content) if request.content and request.headers.get("content-type", "").startswith(
        "application/json") else None
    if host.endswith("solana.com") and isinstance(body, dict) and body.get("jsonrpc"):
        return httpx.Response(200, json=_sol_rpc(body))
    if host == "api.coingecko.com":
        coin = request.url.params.get("ids")
        prices = {"solana": STATE["sol_eur"], "usd-coin": STATE["usdc_eur"], "ethereum": 3000.0}
        if coin in prices and prices[coin] is None:
            return httpx.Response(503)
        return httpx.Response(200, json={coin: {"eur": prices.get(coin, 1.0)}})
    if host == "api.jup.ag":
        if STATE["jup_status"] != 200:
            return httpx.Response(STATE["jup_status"], json={"error": "Unauthorized"})
        if path.endswith("/quote"):
            mint = request.url.params.get("inputMint")
            if mint in STATE["honeypot"]:
                return httpx.Response(400, json={"error": "No route found"})
            SENT.append({"kind": "quote", "params": dict(request.url.params)})
            return httpx.Response(200, json={"inputMint": mint, "outputMint": request.url.params.get("outputMint"),
                                             "inAmount": request.url.params.get("amount"), "outAmount": str(STATE["out_amount"]),
                                             "slippageBps": int(request.url.params.get("slippageBps", 300)), "routePlan": []})
        if path.endswith("/swap"):
            SENT.append({"kind": "swap", "body": body})
            return httpx.Response(200, json={"swapTransaction": _swap_tx(body["userPublicKey"]), "lastValidBlockHeight": 100})
    if host == "api.dexscreener.com":
        if path in ("/token-profiles/latest/v1", "/token-boosts/latest/v1"):
            return httpx.Response(200, json=[{"chainId": "solana", "tokenAddress": GOOD_MINT},
                                             {"chainId": "solana", "tokenAddress": SCAM_MINT},
                                             {"chainId": "ethereum", "tokenAddress": "0xabc"}])
        if path.startswith("/tokens/v1/solana/"):
            mints = path.rsplit("/", 1)[1].split(",")
            pairs = {GOOD_MINT: _pair(GOOD_MINT, "MARS", 52000, 12), SCAM_MINT: _pair(SCAM_MINT, "ELONX", 4000, 2)}
            return httpx.Response(200, json=[pairs[m] for m in mints if m in pairs])
    if host == "api.rugcheck.xyz":
        mint = path.split("/")[-2]
        return httpx.Response(200, json=_rugcheck(mint))
    return tf.handler(request)


def transport() -> httpx.MockTransport:
    return httpx.MockTransport(handler)
