"""Startet Ægis für den Oberflächentest – wie ``python -m aegis``, nur mit nachgestellten OSINT-Quellen.

Alle Anfragen ins Internet (DNS, RDAP, GLEIF, Handelsregister, OpenStreetMap, Wikidata, HIBP, Sanktionslisten,
Sprachmodell …) beantworten die Fixtures aus ``tests/osint_fixtures.py``, Mitteilungen nimmt ein nachgestellter
Push-Dienst an. Anfragen an 127.0.0.1 (z. B. der Test-Suchdienst)
gehen wie gewohnt übers Netz. So läuft der Browser-Test ohne Internet und ohne echte Schlüssel.
"""
from __future__ import annotations

import logging
import os
import sys
from pathlib import Path

import httpx
import uvicorn

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from aegis import app as app_module  # noqa: E402
from aegis.app import create_app  # noqa: E402
from aegis.config import Config  # noqa: E402
from aegis import push  # noqa: E402
from aegis.osint import net  # noqa: E402
from tests import osint_fixtures as fx  # noqa: E402

LOCAL = {"127.0.0.1", "localhost", "::1"}
PUSHED: list[str] = []

SPOKEN_QUESTION = "Welche Aufgaben habe ich heute?"


def _tone(seconds: float = 2.4) -> bytes:
    """Ein leiser, an- und abschwellender Ton als „Stimme“ – der Test spielt echtes Audio ab."""
    import io
    import math
    import struct
    import wave

    rate = 16000
    frames = bytearray()
    for i in range(int(rate * seconds)):
        t = i / rate
        envelope = math.sin(math.pi * t / seconds) * 0.25
        frames += struct.pack("<h", int(32767 * envelope * math.sin(2 * math.pi * (180 + 40 * math.sin(3 * t)) * t)))
    out = io.BytesIO()
    with wave.open(out, "wb") as wav:
        wav.setnchannels(1)
        wav.setsampwidth(2)
        wav.setframerate(rate)
        wav.writeframes(bytes(frames))
    return out.getvalue()


def voxtral(request: httpx.Request) -> httpx.Response:
    """Nachgestellte Voxtral-API (Spracherkennung und Sprachausgabe) für den Browser-Test."""
    import base64

    if request.url.path.endswith("/audio/transcriptions"):
        from tests import social_fixtures

        spoken = social_fixtures.transcript_for(request.content)  # Sprachnachrichten aus dem WhatsApp-Export
        return httpx.Response(200, json={"model": "voxtral-mini-latest", "text": spoken or SPOKEN_QUESTION, "language": "de",
                                         "usage": {"prompt_audio_seconds": 2}})
    if request.url.path.endswith("/audio/speech"):
        return httpx.Response(200, json={"audio_data": base64.b64encode(_tone()).decode()})
    if request.url.path.endswith("/audio/voices"):
        return httpx.Response(200, json={"data": [], "next_page_token": None})
    return httpx.Response(404, json={"message": "Im Browser-Test nicht nachgestellt"})


TELEGRAM_TOKEN = "123456:e2e-telegram-token"  # passt zu e2e/schluessel.mjs


def key_checks(request: httpx.Request) -> httpx.Response | None:
    """Nachgestellte Antworten für „Schlüssel & Zugänge → prüfen“ (aegis/apikeys.py)."""
    host, path = request.url.host, request.url.path
    bearer = request.headers.get("authorization", "")
    if host == "api.mistral.ai" and path == "/v1/models":
        return httpx.Response(200, json={"data": [{"id": m} for m in (
            "mistral-large-latest", "mistral-medium-latest", "mistral-small-latest", "magistral-medium-latest",
            "voxtral-mini-latest", "mistral-ocr-latest", "mistral-embed")]})
    if host == "api.telegram.org":
        if path == f"/bot{TELEGRAM_TOKEN}/getMe":
            return httpx.Response(200, json={"ok": True, "result": {"id": 1, "is_bot": True, "username": "nordlicht_aegis_bot"}})
        return httpx.Response(401, json={"ok": False, "description": "Unauthorized"})
    if host == "api.github.com" and path == "/rate_limit":
        if bearer == "Bearer ghp_e2e_gueltig":
            return httpx.Response(200, json={"resources": {"core": {"limit": 5000, "remaining": 4999}}})
        return httpx.Response(401, json={"message": "Bad credentials"})
    return None


class RoutingTransport(httpx.AsyncBaseTransport):
    """Lokale Ziele echt, alles andere aus den Fixtures – nichts verlässt den Rechner."""

    def __init__(self) -> None:
        self.real = httpx.AsyncHTTPTransport()
        self.fixtures = fx.transport()

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        if push.allowed_endpoint(str(request.url)):  # Mitteilungen: nachgestellter Push-Dienst nimmt alles an
            PUSHED.append(request.url.path)
            return httpx.Response(201)

        checked = key_checks(request)
        if checked is not None:
            return checked
        if request.url.host == "api.mistral.ai" and "/audio/" in request.url.path:
            await request.aread()
            return voxtral(request)
        target = self.real if request.url.host in LOCAL else self.fixtures
        return await target.handle_async_request(request)

    async def aclose(self) -> None:
        await self.real.aclose()


def watch_update_marker() -> None:
    """A file outside the repository stands for a changed interface (update notice in e2e/run.mjs).

    Writing into aegis/web would show the notice in every other flow that runs at the same time.
    """
    marker = Path(os.environ.get("AEGIS_E2E_UPDATE_MARKER") or "/nonexistent")
    original = app_module.web_assets

    def web_assets() -> tuple[str, list[str]]:
        version, precache = original()
        return (f"{version[:-1]}x" if marker.exists() else version), precache

    app_module.web_assets = web_assets


def main() -> None:
    watch_update_marker()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    net.is_public_ip = fx.is_public_ip_for_tests
    net.resolve_public = lambda host: host.endswith(".example") or host in ("rdap.db.ripe.net", "rdap.verisign.com",
                                                                            "shz.de", "www.shz.de",
                                                                            "scontent-fra5-1.xx.fbcdn.net",
                                                                            "panoramax.openstreetmap.fr")
    config = Config.from_env()
    app = create_app(config)
    app.state.core.http_transport = RoutingTransport()
    uvicorn.run(app, host=config.host, port=config.port, log_level="warning")


if __name__ == "__main__":
    main()
