"""Ausgehende Anfragen des KI-Radars.

* Nur ``http(s)`` und nur Adressen im öffentlichen Internet – auch nach Weiterleitungen (Schutz vor SSRF, denn
  Quellen können von Nutzern stammen).
* Bedingte Abrufe: ``ETag`` und ``Last-Modified`` werden mitgeschickt; „304 Not Modified“ kostet die Gegenseite
  fast nichts und zählt bei GitHub nicht auf das Stundenlimit.
* Webseiten ohne Feed werden nur gelesen, wenn ``robots.txt`` es erlaubt.
* Antworten sind auf wenige Megabyte begrenzt.
"""
from __future__ import annotations

import asyncio
import ipaddress
import time
from dataclasses import dataclass
from urllib.parse import urljoin, urlparse
from urllib.robotparser import RobotFileParser

import httpx

from .. import netguard
from ..osint.net import resolve_public

USER_AGENT = "AegisRadar/1.0 (Feed-Leser; prueft oeffentliche Quellen auf neue Beitraege)"
ROBOTS_AGENT = "AegisRadar"
MAX_BODY = 4 * 1024 * 1024
MAX_REDIRECTS = 4
_ROBOTS: dict[str, tuple[float, RobotFileParser | None]] = {}
_ROBOTS_TTL = 24 * 3600
_HOSTS_OK: dict[str, float] = {}
_HOST_TTL = 600


class RadarError(Exception):
    """Eine Quelle hat nicht geantwortet oder etwas Unerwartetes geliefert (Meldung für die Oberfläche)."""


class NotModified(Exception):
    """Seit dem letzten Abruf unverändert (HTTP 304)."""


class RateLimited(RadarError):
    def __init__(self, message: str, retry_after: float = 0.0):
        super().__init__(message)
        self.retry_after = retry_after


@dataclass
class Page:
    url: str
    status: int
    body: bytes
    headers: httpx.Headers

    @property
    def text(self) -> str:
        encoding = httpx.Response(200, headers=self.headers, content=b"").charset_encoding or "utf-8"
        try:
            return self.body.decode(encoding, errors="replace")
        except LookupError:
            return self.body.decode("utf-8", errors="replace")

    def json(self):
        import json

        try:
            return json.loads(self.body)
        except ValueError as exc:
            raise RadarError("Die Antwort ist kein gültiges JSON.") from exc


def _literal_ip(host: str) -> ipaddress._BaseAddress | None:
    try:
        return ipaddress.ip_address(host.strip("[]"))
    except ValueError:
        return None


def check_url(url: str) -> str:
    """Prüft Schema und Host einer Adresse (ohne Namensauflösung) und liefert den Host."""
    parsed = urlparse(url)
    host = (parsed.hostname or "").lower()
    if parsed.scheme not in ("http", "https") or not host:
        raise RadarError("Die Adresse muss mit https:// beginnen.")
    if parsed.username or parsed.password:
        raise RadarError("Adressen mit Benutzername oder Passwort werden nicht abgerufen.")
    address = _literal_ip(host)
    if address is not None and not netguard.public_ip(str(address)):
        raise RadarError("Adressen in internen Netzen werden nicht abgerufen.")
    if address is None and ("." not in host or host.endswith((".local", ".internal", ".lan", ".home.arpa"))):
        raise RadarError("Adressen in internen Netzen werden nicht abgerufen.")
    return host


class RadarHttp:
    """Ein HTTP-Zugang je Prüflauf. ``transport`` gesetzt (Tests): keine Namensauflösung."""

    def __init__(self, transport: httpx.AsyncBaseTransport | None = None):
        self.transport = transport
        self._client: httpx.AsyncClient | None = None
        self._locks: dict[str, asyncio.Semaphore] = {}

    async def __aenter__(self) -> "RadarHttp":
        self._client = httpx.AsyncClient(timeout=httpx.Timeout(20, connect=8), transport=netguard.transport(self.transport),
                                         follow_redirects=False,
                                         headers={"User-Agent": USER_AGENT, "Accept-Language": "en, de;q=0.8"})
        return self

    async def __aexit__(self, *exc) -> None:
        if self._client is not None:
            await self._client.aclose()

    async def _host_ok(self, url: str) -> None:
        host = check_url(url)
        if self.transport is not None or _literal_ip(host) is not None:
            return
        if _HOSTS_OK.get(host, 0) > time.time():
            return
        if not await asyncio.to_thread(resolve_public, host):
            raise RadarError(f"{host} ist nicht erreichbar oder liegt in einem internen Netz.")
        _HOSTS_OK[host] = time.time() + _HOST_TTL

    async def get(self, url: str, headers: dict | None = None, etag: str = "", modified: str = "",
                  ok: tuple[int, ...] = (200,)) -> Page:
        assert self._client is not None, "RadarHttp nur mit „async with“ verwenden"
        send = dict(headers or {})
        if etag:
            send["If-None-Match"] = etag
        if modified:
            send["If-Modified-Since"] = modified
        for _ in range(MAX_REDIRECTS + 1):
            await self._host_ok(url)
            host = urlparse(url).hostname or ""
            lock = self._locks.setdefault(host, asyncio.Semaphore(2))  # höflich: höchstens zwei Abrufe je Host zugleich
            async with lock:
                try:
                    response = await netguard.fetch(self._client, "GET", url, MAX_BODY, headers=send)
                except netguard.TooLarge as exc:
                    raise RadarError(f"Die Antwort von {host} ist zu groß.") from exc
                except httpx.TimeoutException as exc:
                    raise RadarError(f"{host} antwortet nicht (Zeitüberschreitung).") from exc
                except httpx.HTTPError as exc:
                    raise RadarError(f"{host} ist nicht erreichbar ({exc.__class__.__name__}).") from exc
            location = response.headers.get("location")
            if response.status_code in (301, 302, 303, 307, 308) and location:
                target = urljoin(url, location)
                if urlparse(target).hostname != host:  # Schlüssel nie an einen anderen Host weiterreichen
                    send = {k: v for k, v in send.items() if k.lower() not in ("authorization", "x-api-key",
                                                                                 "x-goog-api-key")}
                url = target
                continue
            if response.status_code == 304:
                raise NotModified()
            if response.status_code == 429 or (response.status_code == 403 and
                                               response.headers.get("x-ratelimit-remaining") == "0"):
                raise RateLimited(f"{host}: Anfragelimit erreicht.", _retry_after(response.headers))
            if response.status_code in (401, 403) and response.status_code not in ok:
                raise RadarError(f"{host} lehnt den Abruf ab ({response.status_code})."
                                 + (" Bitte den Schlüssel unter Einstellungen → Schlüssel & Zugänge prüfen."
                                    if any(k.lower() in ("authorization", "x-api-key", "x-goog-api-key") for k in send)
                                    else ""))
            if response.status_code not in ok:
                raise RadarError(f"{host} antwortet mit Status {response.status_code}.")
            return Page(url, response.status_code, response.content, response.headers)
        raise RadarError("Zu viele Weiterleitungen.")

    async def allowed_by_robots(self, url: str) -> bool:
        """Erlaubt ``robots.txt`` den Abruf? Fehlt die Datei oder ist sie nicht lesbar, gilt: erlaubt."""
        parsed = urlparse(url)
        origin = f"{parsed.scheme}://{parsed.netloc}"
        cached = _ROBOTS.get(origin)
        if cached is None or cached[0] < time.time():
            parser: RobotFileParser | None = None
            try:
                page = await self.get(f"{origin}/robots.txt")
                if "<html" not in page.text[:300].lower():
                    parser = RobotFileParser()
                    parser.parse(page.text.splitlines())
            except (RadarError, NotModified):
                parser = None
            cached = (time.time() + _ROBOTS_TTL, parser)
            _ROBOTS[origin] = cached
        return cached[1] is None or cached[1].can_fetch(ROBOTS_AGENT, url)


def _retry_after(headers: httpx.Headers) -> float:
    """Sekunden bis zum nächsten erlaubten Abruf laut Antwortkopf (GitHub, X, allgemein)."""
    value = headers.get("retry-after")
    if value and value.isdigit():
        return float(value)
    for name in ("x-ratelimit-reset", "x-rate-limit-reset"):
        reset = headers.get(name)
        if reset and reset.isdigit():
            return max(0.0, float(reset) - time.time())
    return 0.0


def reset_caches() -> None:
    _ROBOTS.clear()
    _HOSTS_OK.clear()
