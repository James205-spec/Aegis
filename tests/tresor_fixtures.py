"""Nachgestellte Dienste für Konnektoren und Wallets (Tests und e2e/serve_skills.py): Kursdienst, EVM-Knoten
(JSON-RPC), Slack, GitHub, Notion, Discord, Home Assistant, Webhook und ein iCal-Kalender.

``SENT`` sammelt, was Ægis „verschickt“ hätte (Roh-Transaktionen, Slack-Nachrichten, Webhook-Aufrufe)."""
from __future__ import annotations

import datetime as dt
import json

import httpx

from aegis.tresor import evm

SENT: list[dict] = []
STATE = {"eth_wei": 50_000_000_000_000_000, "usdc": 125_500_000, "nonce": 3, "price_down": False}


def _rpc(body: dict) -> dict:
    method, params = body["method"], body.get("params") or []
    result: object
    if method == "eth_getBalance":
        result = hex(STATE["eth_wei"])
    elif method == "eth_call":
        result = "0x" + STATE["usdc"].to_bytes(32, "big").hex()
    elif method == "eth_getTransactionCount":
        result = hex(STATE["nonce"])
    elif method == "eth_getBlockByNumber":
        result = {"number": "0x1", "baseFeePerGas": hex(1_000_000_000)}
    elif method == "eth_maxPriorityFeePerGas":
        result = hex(100_000_000)
    elif method == "eth_estimateGas":
        result = hex(52_000)
    elif method == "eth_sendRawTransaction":
        raw = bytes.fromhex(params[0][2:])
        SENT.append({"kind": "tx", "raw": params[0]})
        STATE["nonce"] += 1
        result = "0x" + evm.keccak256(raw).hex()
    else:
        return {"jsonrpc": "2.0", "id": body.get("id"), "error": {"code": -32601, "message": "unbekannt"}}
    return {"jsonrpc": "2.0", "id": body.get("id"), "result": result}


def _ics() -> str:
    now = dt.datetime.now().replace(minute=0, second=0, microsecond=0)
    events = [(now + dt.timedelta(days=1, hours=2), "Abstimmung Polarstern", "Kiel, Hafen 3"),
              (now + dt.timedelta(days=2, hours=-1), "Zahnarzt", ""),
              (now + dt.timedelta(days=4), "Team-Frühstück", "Büro")]
    blocks = "".join(f"BEGIN:VEVENT\r\nDTSTART:{w:%Y%m%dT%H%M%S}\r\nSUMMARY:{t}\r\nLOCATION:{loc}\r\nEND:VEVENT\r\n"
                     for w, t, loc in events)
    return f"BEGIN:VCALENDAR\r\nVERSION:2.0\r\n{blocks}END:VCALENDAR\r\n"


def handler(request: httpx.Request) -> httpx.Response:
    host, path = request.url.host, request.url.path
    body = json.loads(request.content) if request.content and request.headers.get("content-type", "").startswith(
        "application/json") else None
    if host == "api.coingecko.com":
        if STATE["price_down"]:
            return httpx.Response(503)
        coin = request.url.params.get("ids")
        prices = {"ethereum": 3000.0, "usd-coin": 0.92, "polygon-ecosystem-token": 0.4}
        return httpx.Response(200, json={coin: {"eur": prices.get(coin, 1.0)}})
    if body and isinstance(body, dict) and body.get("jsonrpc"):
        return httpx.Response(200, json=_rpc(body))
    auth = request.headers.get("authorization", "")
    if host == "slack.com":
        if auth != "Bearer xoxb-test-1234567890":
            return httpx.Response(200, json={"ok": False, "error": "invalid_auth"})
        if path.endswith("chat.postMessage"):
            SENT.append({"kind": "slack", **body})
            return httpx.Response(200, json={"ok": True, "channel": "C01", "ts": "1700000000.1"})
        if path.endswith("conversations.list"):
            return httpx.Response(200, json={"ok": True, "channels": [
                {"id": "C01", "name": "allgemein", "num_members": 7, "topic": {"value": "x" * 50}},
                {"id": "C02", "name": "vertrieb", "num_members": 3}]})
    if host == "api.github.com" and path == "/user/repos":
        if not auth.startswith("Bearer github_pat_"):
            return httpx.Response(401, json={"message": "Bad credentials"})
        return httpx.Response(200, json=[{"full_name": "nordlicht/aegis", "private": True, "open_issues_count": 4,
                                          "updated_at": "2026-12-09T10:00:00Z", "node_id": "x"}])
    if host == "api.notion.com" and path == "/v1/search":
        return httpx.Response(200, json={"results": [{"id": "p1", "object": "page", "url": "https://notion.so/p1",
                                                      "properties": {"title": {"title": [{"plain_text": "Angebote 2026"}]}}}]})
    if host == "discord.com":
        SENT.append({"kind": "discord", **(body or {})})
        return httpx.Response(204)
    if host == "homeassistant.local":
        if path == "/api/states":
            return httpx.Response(200, json=[
                {"entity_id": "light.wohnzimmer", "state": "on", "attributes": {"friendly_name": "Wohnzimmer"}},
                {"entity_id": "sensor.temperatur", "state": "21.5", "attributes": {"friendly_name": "Temperatur"}}])
        if path.startswith("/api/services/"):
            SENT.append({"kind": "homeassistant", "path": path, **(body or {})})
            return httpx.Response(200, json=[])
    if host == "hooks.zapier.com" or host == "hook.example":
        SENT.append({"kind": "webhook", "url": str(request.url), "headers": dict(request.headers), "body": body})
        return httpx.Response(200, json={"status": "success"})
    if host == "calendar.google.com":
        return httpx.Response(200, text=_ics())
    if host == "api.beispiel.de":
        SENT.append({"kind": "rest", "method": request.method, "url": str(request.url), "headers": dict(request.headers)})
        return httpx.Response(200, json={"kunden": [{"id": 1, "name": "Polarstern GmbH"}],
                                         "echo_auth": request.headers.get("x-api-key", "")})
    return httpx.Response(404, json={"message": f"unbekannt: {host}{path}"})


def transport() -> httpx.MockTransport:
    return httpx.MockTransport(handler)
