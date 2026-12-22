"""Börsenkonten für die Trading-Seite: Kraken und Binance über ihre offiziellen REST-Schnittstellen.

Zugang zu einem Börsenkonto, mit dem die KI handeln kann.

* Zugang: API-Schlüssel + Geheimnis, verschlüsselt im Tresor (``vault``). Bitte nur mit dem Recht „Handeln“ anlegen,
  NIE mit „Abheben“ – Ægis hat keine Auszahlungsfunktion, und so kann auch ein gestohlener Schlüssel kein Geld abziehen.
* Kaufen läuft nur über ``trading.ausfuehren`` – und dort vorher durch Risikowächter und Geldsperre.
* Auf Börsen gibt es keine frisch gestarteten Meme-Coins. Der Sniper handelt hier eine Beobachtungsliste gelisteter
  Meme-Coins (PEPE, BONK, WIF …) nach Schwung; frische Starts gehen nur über eine Solana-Wallet.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import time
import urllib.parse
from decimal import Decimal
from typing import Any

import httpx

from ..core import Core
from . import vault

EXCHANGES: dict[str, dict[str, Any]] = {
    "kraken": {"name": "Kraken", "quote": "USD", "url": "https://api.kraken.com",
               "pairs": ["PEPEUSD", "BONKUSD", "WIFUSD", "DOGEUSD", "SHIBUSD", "FLOKIUSD"]},
    "binance": {"name": "Binance", "quote": "USDT", "url": "https://api.binance.com",
                "pairs": ["PEPEUSDT", "BONKUSDT", "WIFUSDT", "DOGEUSDT", "SHIBUSDT", "FLOKIUSDT"]},
}


class ExchangeError(Exception):
    pass


def _client(core: Core) -> httpx.AsyncClient:
    return httpx.AsyncClient(timeout=20, transport=core.http_transport)


class Kraken:
    def __init__(self, core: Core, wallet: dict):
        self.core, self.wallet = core, wallet
        self.base = EXCHANGES["kraken"]["url"]

    def _secret(self) -> dict:
        return vault.reveal(self.core, f"wallet:{self.wallet['id']}", "boerse")

    @staticmethod
    def signature(path: str, data: dict, secret_b64: str) -> str:
        post = urllib.parse.urlencode(data)
        digest = hashlib.sha256((str(data["nonce"]) + post).encode()).digest()
        mac = hmac.new(base64.b64decode(secret_b64), path.encode() + digest, hashlib.sha512)
        return base64.b64encode(mac.digest()).decode()

    async def _private(self, method: str, data: dict | None = None) -> Any:
        secret = self._secret()
        path = f"/0/private/{method}"
        body = {"nonce": int(time.time() * 1000), **(data or {})}
        headers = {"API-Key": secret["api_key"], "API-Sign": self.signature(path, body, secret["api_secret"])}
        async with _client(self.core) as client:
            response = await client.post(self.base + path, data=body, headers=headers)
        return self._result(response)

    @staticmethod
    def _result(response: httpx.Response) -> Any:
        try:
            data = response.json()
        except ValueError as exc:
            raise ExchangeError(f"Kraken antwortet unerwartet (HTTP {response.status_code}).") from exc
        if data.get("error"):
            raise ExchangeError("Kraken: " + "; ".join(data["error"]))
        return data.get("result") or {}

    async def price(self, pair: str) -> Decimal:
        async with _client(self.core) as client:
            response = await client.get(f"{self.base}/0/public/Ticker", params={"pair": pair})
        result = self._result(response)
        ticker = next(iter(result.values()), {})
        return Decimal(str(ticker["c"][0]))

    async def balance(self) -> list[dict]:
        result = await self._private("Balance")
        return [{"asset": k.removeprefix("Z").removeprefix("X") if len(k) == 4 else k, "amount": str(Decimal(v).normalize())}
                for k, v in result.items() if Decimal(v) > 0]

    async def buy(self, pair: str, usd: Decimal) -> dict:
        price = await self.price(pair)
        volume = (usd / price).quantize(Decimal("0.00000001"))
        res = await self._private("AddOrder", {"pair": pair, "type": "buy", "ordertype": "market", "volume": str(volume)})
        return {"menge": volume, "preis": price, "id": ",".join(res.get("txid") or [])}

    async def sell(self, pair: str, amount: Decimal) -> dict:
        price = await self.price(pair)
        res = await self._private("AddOrder", {"pair": pair, "type": "sell", "ordertype": "market", "volume": str(amount)})
        return {"erloes": amount * price, "preis": price, "id": ",".join(res.get("txid") or [])}


class Binance:
    def __init__(self, core: Core, wallet: dict):
        self.core, self.wallet = core, wallet
        self.base = EXCHANGES["binance"]["url"]

    def _secret(self) -> dict:
        return vault.reveal(self.core, f"wallet:{self.wallet['id']}", "boerse")

    @staticmethod
    def signature(query: str, secret: str) -> str:
        return hmac.new(secret.encode(), query.encode(), hashlib.sha256).hexdigest()

    async def _signed(self, method: str, path: str, params: dict | None = None) -> Any:
        secret = self._secret()
        query = urllib.parse.urlencode({**(params or {}), "timestamp": int(time.time() * 1000), "recvWindow": 5000})
        query += "&signature=" + self.signature(query, secret["api_secret"])
        async with _client(self.core) as client:
            response = await client.request(method, f"{self.base}{path}?{query}", headers={"X-MBX-APIKEY": secret["api_key"]})
        return self._result(response)

    @staticmethod
    def _result(response: httpx.Response) -> Any:
        try:
            data = response.json()
        except ValueError as exc:
            raise ExchangeError(f"Binance antwortet unerwartet (HTTP {response.status_code}).") from exc
        if response.status_code >= 400:
            raise ExchangeError(f"Binance: {data.get('msg') if isinstance(data, dict) else data}")
        return data

    async def price(self, pair: str) -> Decimal:
        async with _client(self.core) as client:
            response = await client.get(f"{self.base}/api/v3/ticker/price", params={"symbol": pair})
        return Decimal(str(self._result(response)["price"]))

    async def balance(self) -> list[dict]:
        data = await self._signed("GET", "/api/v3/account")
        return [{"asset": b["asset"], "amount": str((Decimal(b["free"]) + Decimal(b["locked"])).normalize())}
                for b in data.get("balances", []) if Decimal(b["free"]) + Decimal(b["locked"]) > 0]

    async def buy(self, pair: str, usd: Decimal) -> dict:
        data = await self._signed("POST", "/api/v3/order", {"symbol": pair, "side": "BUY", "type": "MARKET",
                                                            "quoteOrderQty": f"{usd:.2f}"})
        qty = Decimal(str(data.get("executedQty") or "0"))
        spent = Decimal(str(data.get("cummulativeQuoteQty") or usd))
        return {"menge": qty, "preis": (spent / qty) if qty else await self.price(pair), "id": str(data.get("orderId", ""))}

    async def sell(self, pair: str, amount: Decimal) -> dict:
        data = await self._signed("POST", "/api/v3/order", {"symbol": pair, "side": "SELL", "type": "MARKET",
                                                            "quantity": str(amount)})
        got = Decimal(str(data.get("cummulativeQuoteQty") or "0"))
        qty = Decimal(str(data.get("executedQty") or amount))
        return {"erloes": got, "preis": (got / qty) if qty else Decimal(0), "id": str(data.get("orderId", ""))}


def client(core: Core, wallet: dict) -> Kraken | Binance:
    if wallet.get("network") == "binance":
        return Binance(core, wallet)
    return Kraken(core, wallet)
