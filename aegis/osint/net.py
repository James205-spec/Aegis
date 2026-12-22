"""Ausgehende Anfragen der OSINT-Recherche: nur freigegebene Hosts, höflich, zwischengespeichert, protokolliert."""
from __future__ import annotations

import asyncio
import hashlib
import ipaddress
import json
import socket
import time
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import urlencode, urljoin, urlparse

import httpx

from .sources import SOURCES_BY_ID

USER_AGENT = "Aegis-OSINT/1.0 (passive Recherche in oeffentlichen Quellen)"
MAX_BODY = 40 * 1024 * 1024
_CACHE: dict[str, tuple[float, Any]] = {}
_CACHE_LIMIT = 800
# Wie lange eine Antwort wiederverwendet wird (Sekunden) – schont die Quellen.
CACHE_TTL = {"dns": 300, "rdap": 6 * 3600, "ct": 6 * 3600, "archive": 24 * 3600, "gleif": 12 * 3600,
             "vies": 3600, "news": 3600, "web": 0, "openregister": 12 * 3600, "osm": 30 * 86400,
             "wikidata": 24 * 3600, "breaches": 24 * 3600, "ted": 12 * 3600, "reverse_image": 7 * 86400,
             "mapillary": 3600, "panoramax": 24 * 3600, "jobs": 6 * 3600, "openalex": 7 * 86400,
             "windy": 300, "autobahn": 3600, "tfl": 600, "digitraffic": 600, "hamburg_cams": 24 * 3600,
             "trafikverket": 600, "lta": 60, "hk_td": 6 * 3600, "caltrans": 600, "nyc_dot": 3600, "tfnsw": 600}
# Höchstens so viele gleichzeitige Anfragen je Quelle.
PARALLEL = {"dns": 8, "news": 1, "ct": 2, "archive": 2, "openregister": 3, "osm": 1, "wikidata": 2, "breaches": 1,
            "web": 4, "ted": 2, "reverse_image": 2,
            "mapillary": 2, "panoramax": 2, "orthophoto": 1, "jobs": 2, "openalex": 2,
            "windy": 2, "autobahn": 4, "tfl": 2, "digitraffic": 2, "hamburg_cams": 1, "trafikverket": 2,
            "lta": 2, "hk_td": 2, "caltrans": 4, "nyc_dot": 2, "tfnsw": 2}


class SourceError(Exception):
    """Eine Quelle hat nicht geantwortet oder etwas Unerwartetes geliefert."""


class SourceDisabled(SourceError):
    """Die Quelle ist in den Einstellungen abgeschaltet."""


def is_public_ip(value: str) -> bool:
    try:
        address = ipaddress.ip_address(value)
    except ValueError:
        return False
    return address.is_global and not address.is_multicast


def resolve_public(host: str) -> bool:
    """SSRF-Schutz: Der Host muss ausschließlich auf Adressen im öffentlichen Internet zeigen."""
    try:
        infos = socket.getaddrinfo(host, None)
    except (socket.gaierror, UnicodeError):
        return False
    return bool(infos) and all(is_public_ip(info[4][0]) for info in infos)


@dataclass
class Request:
    source: str
    url: str
    status: int | None
    ms: int
    error: str = ""
    cached: bool = False
    ts: float = field(default_factory=time.time)


class OsintHttp:
    """Ein HTTP-Zugang je Recherche. Sammelt das Anfrageprotokoll in ``requests``."""

    def __init__(self, transport: httpx.AsyncBaseTransport | None = None, disabled: set[str] | None = None):
        self.transport = transport
        self.disabled = disabled or set()
        self.requests: list[Request] = []
        self._locks: dict[str, asyncio.Semaphore] = {}
        self._client: httpx.AsyncClient | None = None

    async def __aenter__(self) -> "OsintHttp":
        self._client = httpx.AsyncClient(timeout=httpx.Timeout(25, connect=10), transport=self.transport,
                                         follow_redirects=False, headers={"User-Agent": USER_AGENT})
        return self

    async def __aexit__(self, *exc) -> None:
        if self._client is not None:
            await self._client.aclose()

    def enabled(self, source: str) -> bool:
        return source not in self.disabled

    def _check(self, source: str, url: str, allow_any_public: bool) -> None:
        if source in self.disabled:
            raise SourceDisabled(f"Die Quelle „{SOURCES_BY_ID[source].name}“ ist abgeschaltet.")
        parsed = urlparse(url)
        if parsed.scheme not in ("http", "https") or not parsed.hostname:
            raise SourceError("Ungültige Adresse.")
        if parsed.hostname in SOURCES_BY_ID[source].hosts:
            return
        if not allow_any_public:
            raise SourceError(f"{parsed.hostname} ist für die Quelle „{SOURCES_BY_ID[source].name}“ nicht freigegeben.")

    async def _send(self, source: str, url: str, headers: dict | None, timeout: float | None,
                    allow_any_public: bool, max_redirects: int, body: Any = None) -> httpx.Response:
        assert self._client is not None, "OsintHttp nur mit „async with“ verwenden"
        lock = self._locks.setdefault(source, asyncio.Semaphore(PARALLEL.get(source, 3)))
        async with lock:
            for _ in range(max_redirects + 1):
                self._check(source, url, allow_any_public)
                host = urlparse(url).hostname or ""
                if allow_any_public and host not in SOURCES_BY_ID[source].hosts \
                        and not await asyncio.to_thread(resolve_public, host):
                    raise SourceError(f"{host} ist nicht erreichbar oder liegt in einem internen Netz.")
                started = time.monotonic()
                try:
                    if body is None:
                        response = await self._client.get(url, headers=headers or {},
                                                          timeout=timeout if timeout else httpx.USE_CLIENT_DEFAULT)
                    else:
                        raw = isinstance(body, (str, bytes))  # XML-Abfragen (Trafikverket) gehen als Text
                        response = await self._client.post(url, headers=headers or {},
                                                           content=body if raw else None, json=None if raw else body,
                                                           timeout=timeout if timeout else httpx.USE_CLIENT_DEFAULT)
                except httpx.HTTPError as exc:
                    self.requests.append(Request(source, url, None, round((time.monotonic() - started) * 1000),
                                                 exc.__class__.__name__))
                    raise SourceError(f"{SOURCES_BY_ID[source].name} ist nicht erreichbar "
                                      f"({exc.__class__.__name__}).") from exc
                self.requests.append(Request(source, url, response.status_code,
                                             round((time.monotonic() - started) * 1000)))
                location = response.headers.get("location")
                if response.status_code in (301, 302, 303, 307, 308) and location and max_redirects and body is None:
                    url = urljoin(url, location)
                    continue
                return response
        raise SourceError("Zu viele Weiterleitungen.")

    async def get(self, source: str, url: str, params: dict | None = None, headers: dict | None = None,
                  timeout: float | None = None, allow_any_public: bool = False, max_redirects: int = 0,
                  ok: tuple[int, ...] = (200,), body: Any = None) -> httpx.Response:
        if params:
            url = f"{url}{'&' if '?' in url else '?'}{urlencode(params)}"
        response = await self._send(source, url, headers, timeout, allow_any_public, max_redirects, body)
        if response.status_code == 429:
            raise SourceError(f"{SOURCES_BY_ID[source].name}: Anfragelimit erreicht, bitte später erneut versuchen.")
        if response.status_code in (401, 403) and SOURCES_BY_ID[source].key_setting and response.status_code not in ok:
            raise SourceError(f"{SOURCES_BY_ID[source].name}: Der API-Schlüssel wurde abgelehnt "
                              f"({response.status_code}). Bitte unter Einstellungen → OSINT prüfen.")
        if response.status_code == 402 and response.status_code not in ok:
            raise SourceError(f"{SOURCES_BY_ID[source].name}: Das Guthaben ist aufgebraucht (402).")
        if response.status_code not in ok:
            raise SourceError(f"{SOURCES_BY_ID[source].name} antwortet mit Status {response.status_code}.")
        if len(response.content) > MAX_BODY:
            raise SourceError(f"{SOURCES_BY_ID[source].name}: Antwort zu groß.")
        return response

    async def json(self, source: str, url: str, params: dict | None = None, headers: dict | None = None,
                   timeout: float | None = None, allow_any_public: bool = False, max_redirects: int = 0,
                   ok: tuple[int, ...] = (200,)) -> Any:
        """JSON abrufen – mit Zwischenspeicher, damit wiederholte Recherchen die Quelle nicht erneut belasten."""
        full = f"{url}{'&' if '?' in url else '?'}{urlencode(params)}" if params else url
        ttl = CACHE_TTL.get(source, 600)
        hit = _CACHE.get(full)
        if ttl and hit and hit[0] > time.time():
            self._check(source, full, allow_any_public)
            self.requests.append(Request(source, full, 200, 0, cached=True))
            return hit[1]
        response = await self.get(source, full, None, {"Accept": "application/json", **(headers or {})}, timeout,
                                  allow_any_public, max_redirects, ok)
        try:
            data = response.json() if response.content.strip() else None
        except (ValueError, json.JSONDecodeError) as exc:
            raise SourceError(f"{SOURCES_BY_ID[source].name} hat keine gültigen Daten geliefert.") from exc
        if ttl and response.status_code == 200:
            if len(_CACHE) >= _CACHE_LIMIT:
                for key in sorted(_CACHE, key=lambda k: _CACHE[k][0])[:_CACHE_LIMIT // 4]:
                    _CACHE.pop(key, None)
            _CACHE[full] = (time.time() + ttl, data)
        return data

    @staticmethod
    def forget(url: str, params: dict | None = None) -> None:
        """Eine zwischengespeicherte Antwort verwerfen – etwa wenn sie sich als unbrauchbar herausstellt (leere
        Antwort eines überlasteten Dienstes), damit die nächste Recherche es erneut versucht."""
        _CACHE.pop(f"{url}{'&' if '?' in url else '?'}{urlencode(params)}" if params else url, None)

    async def post_json(self, source: str, url: str, body: Any, headers: dict | None = None,
                        timeout: float | None = None, ok: tuple[int, ...] = (200,)) -> Any:
        """JSON an eine freigegebene Schnittstelle senden (z. B. Suchanfragen, die nur per POST gehen).

        Zwischengespeichert wird über Adresse und Inhalt der Anfrage – Schlüssel im Header zählen nicht dazu. Ein Text
        als ``body`` geht unverändert hinaus (z. B. die XML-Abfrage von Trafikverket); die Antwort bleibt JSON."""
        ttl = CACHE_TTL.get(source, 600)
        digest = hashlib.sha256(json.dumps(body, sort_keys=True, default=str).encode()).hexdigest()[:24]
        key = f"POST {url}#{digest}"
        hit = _CACHE.get(key)
        if ttl and hit and hit[0] > time.time():
            self._check(source, url, False)
            self.requests.append(Request(source, url, 200, 0, cached=True))
            return hit[1]
        response = await self.get(source, url, None, {"Accept": "application/json", **(headers or {})}, timeout,
                                  False, 0, ok, body)
        try:
            data = response.json() if response.content.strip() else None
        except (ValueError, json.JSONDecodeError) as exc:
            raise SourceError(f"{SOURCES_BY_ID[source].name} hat keine gültigen Daten geliefert.") from exc
        if ttl and response.status_code == 200:
            if len(_CACHE) >= _CACHE_LIMIT:
                for old in sorted(_CACHE, key=lambda k: _CACHE[k][0])[:_CACHE_LIMIT // 4]:
                    _CACHE.pop(old, None)
            _CACHE[key] = (time.time() + ttl, data)
        return data

    def log(self) -> list[dict]:
        return [{"source": r.source, "url": r.url, "status": r.status, "ms": r.ms, "error": r.error,
                 "cached": r.cached, "ts": r.ts} for r in self.requests]


def clear_cache() -> None:
    _CACHE.clear()
