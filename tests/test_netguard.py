"""Outgoing requests must not lead into the own network (aegis/netguard.py)."""
from __future__ import annotations

import asyncio
import gzip
import socket
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

import httpx
import pytest

from aegis import netguard
from aegis.agent import tools
from aegis.osint.net import OsintHttp, SourceError

PROXIES = ("http_proxy", "https_proxy", "all_proxy", "HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY")


@pytest.fixture
def direct(monkeypatch):
    """Without the proxy that a development machine may have set."""
    monkeypatch.setattr(netguard.urllib.request, "getproxies", dict)
    for name in PROXIES:
        monkeypatch.delenv(name, raising=False)


@pytest.fixture
def internal():
    """A device in the own network."""
    seen = []

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            seen.append(self.path)
            self.send_response(200)
            self.end_headers()
            self.wfile.write(b"intern")

        def log_message(self, *args):
            pass

    server = HTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield server.server_port, seen
    server.shutdown()
    server.server_close()


@pytest.mark.parametrize("ip, public", [
    ("8.8.8.8", True), ("2606:4700:4700::1111", True),
    ("127.0.0.1", False), ("10.0.0.5", False), ("192.168.1.1", False), ("169.254.169.254", False), ("0.0.0.0", False),
    ("100.64.0.1", False), ("100.101.102.103", False),  # Tailscale
    ("::1", False), ("fe80::1", False), ("fe80::1%eth0", False), ("fd7a:115c:a1e0::1", False), ("224.0.0.1", False),
    ("::ffff:127.0.0.1", False), ("::ffff:100.101.102.103", False), ("64:ff9b::7f00:1", False), ("64:ff9b::a00:5", False),
    ("64:ff9b::808:808", True), ("2002:7f00:1::", False), ("kein-ip", False),
])
def test_which_addresses_are_public(ip, public):
    assert netguard.public_ip(ip) is public


def _resolver(monkeypatch, *answers):
    """Every further question for the name gets the next answer (the last one stays)."""
    left = list(answers)
    real = socket.getaddrinfo

    def fake(host, port, *args, **kwargs):
        if host != "seite.example":
            return real(host, port, *args, **kwargs)
        ip = left.pop(0) if len(left) > 1 else left[0]
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", (ip, port or 0))]

    monkeypatch.setattr(socket, "getaddrinfo", fake)


def test_a_name_that_changes_its_address_leads_nowhere(core, monkeypatch, direct, internal):
    """DNS rebinding: public when checked, internal when connecting."""
    port, seen = internal
    _resolver(monkeypatch, "8.8.8.8", "127.0.0.1")
    with pytest.raises(tools.PageError):
        asyncio.run(tools.load_page(core, f"http://seite.example:{port}/geheim"))

    async def osint():
        async with OsintHttp() as http:
            await http.get("web", f"http://seite.example:{port}/geheim", allow_any_public=True)

    _resolver(monkeypatch, "8.8.8.8", "127.0.0.1")
    with pytest.raises(SourceError):
        asyncio.run(osint())
    assert seen == []


def test_connects_to_the_checked_address(monkeypatch, direct, internal):
    """The guard really sits in the connection of httpx – and lets public addresses through."""
    port, seen = internal
    _resolver(monkeypatch, "127.0.0.1")

    async def get():
        async with httpx.AsyncClient(transport=netguard.transport()) as client:
            return await client.get(f"http://seite.example:{port}/offen")

    with pytest.raises(httpx.ConnectError):
        asyncio.run(get())
    monkeypatch.setattr(netguard, "public_ip", lambda ip: True)
    assert asyncio.run(get()).text == "intern" and seen == ["/offen"]


def test_answers_stop_at_the_limit_also_when_packed():
    packed = gzip.compress(b"0" * 5_000_000)

    def answer(request):
        return httpx.Response(200, headers={"content-encoding": "gzip", "content-type": "text/plain; charset=utf-8"},
                              content=packed)

    async def get(**options):
        async with httpx.AsyncClient(transport=httpx.MockTransport(answer)) as client:
            return await netguard.fetch(client, "GET", "https://seite.example/", 1000, **options)

    with pytest.raises(netguard.TooLarge):
        asyncio.run(get())
    assert asyncio.run(get(cut=True)).text == "0" * 1000


def test_behind_a_proxy_the_proxy_connects(monkeypatch):
    monkeypatch.setattr(netguard.urllib.request, "getproxies", lambda: {"https": "http://127.0.0.1:9"})
    assert netguard.transport() is None
