"""Outgoing requests to addresses that somebody else chose (web pages, feeds, links in search results).

Such an address must not lead into the network Ægis runs in: other devices at home or in the company, the Tailscale
network, the cloud metadata service, Ægis itself (SSRF). Checking the name first and connecting afterwards is not enough –
the name can point somewhere else a moment later (DNS rebinding). So ``transport()`` checks the address at the moment of
connecting and connects to exactly that address. ``fetch()`` additionally stops reading at a size limit.
"""
from __future__ import annotations

import asyncio
import ipaddress
import socket
import urllib.request
from typing import Any

import httpcore
import httpx

_NAT64 = ipaddress.ip_network("64:ff9b::/96")


class TooLarge(httpx.HTTPError):
    """The answer is larger than allowed."""


def public_ip(value: str) -> bool:
    """Is this an address on the public internet? Tailscale and provider networks (100.64.0.0/10) are not."""
    try:
        address = ipaddress.ip_address(value.split("%", 1)[0])
    except ValueError:
        return False
    if isinstance(address, ipaddress.IPv6Address):  # an IPv4 address can hide in it
        inner = address.ipv4_mapped or address.sixtofour or (address.teredo[1] if address.teredo else None)
        if inner is None and address in _NAT64:
            inner = ipaddress.IPv4Address(int(address) & 0xFFFFFFFF)
        if inner is not None:
            return public_ip(str(inner))
    return address.is_global and not address.is_multicast


def addresses(host: str, port: int | None = None) -> list[str]:
    """The addresses behind a name – empty if there are none or if only one of them is not public."""
    try:
        infos = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    except (OSError, UnicodeError):
        return []
    found = list(dict.fromkeys(str(info[4][0]) for info in infos))
    return found if all(public_ip(ip) for ip in found) else []


class _Backend(httpcore.AsyncNetworkBackend):
    """Connects only to public addresses – to the one that was checked, not to the name."""

    def __init__(self) -> None:
        self._inner = httpcore.AnyIOBackend()

    async def connect_tcp(self, host: str, port: int, timeout: float | None = None, local_address: str | None = None,
                          socket_options: Any = None) -> httpcore.AsyncNetworkStream:
        found = await asyncio.to_thread(addresses, host, port)
        if not found:
            raise httpcore.ConnectError("not a public address")
        error: Exception | None = None
        for ip in found[:4]:
            try:
                return await self._inner.connect_tcp(ip, port, timeout, local_address, socket_options)
            except (httpcore.ConnectError, httpcore.ConnectTimeout) as exc:
                error = exc
        assert error is not None
        raise error

    async def connect_unix_socket(self, path: str, timeout: float | None = None,
                                  socket_options: Any = None) -> httpcore.AsyncNetworkStream:
        raise httpcore.ConnectError("not allowed")

    async def sleep(self, seconds: float) -> None:
        await self._inner.sleep(seconds)


def transport(given: httpx.AsyncBaseTransport | None = None) -> httpx.AsyncBaseTransport | None:
    """Transport for ``httpx.AsyncClient``. ``given`` (tests) wins. Behind a proxy (environment variables) the proxy opens
    the connections – then only the check of the name before the request remains."""
    if given is not None:
        return given
    if any(urllib.request.getproxies().get(kind) for kind in ("http", "https", "all")):
        return None
    guarded = httpx.AsyncHTTPTransport()
    guarded._pool._network_backend = _Backend()  # noqa: SLF001 – httpx has no public way in; tests/test_netguard.py checks it
    return guarded


async def fetch(client: httpx.AsyncClient, method: str, url: str, max_bytes: int, cut: bool = False,
                **options: Any) -> httpx.Response:
    """Like ``client.request``, but reads at most ``max_bytes`` (unpacked). More raises ``TooLarge``, or ends the text there
    with ``cut``."""
    async with client.stream(method, url, **options) as response:
        parts, size = [], 0
        async for chunk in response.aiter_bytes():
            parts.append(chunk)
            size += len(chunk)
            if size > max_bytes:
                if cut:
                    break
                raise TooLarge("answer too large")
        headers = [(k, v) for k, v in response.headers.multi_items()
                   if k.lower() not in ("content-encoding", "content-length", "transfer-encoding")]
        return httpx.Response(response.status_code, headers=headers, content=b"".join(parts)[:max_bytes],
                              request=response.request)
