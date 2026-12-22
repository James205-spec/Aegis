"""Startet Ægis für den Tempotest „Oberfläche schnell und sparsam“.

Wie ``e2e/serve_startseite.py`` (KI-Team, Feintuning, Wissen, Akten, Radar, Aufgaben), dazu:
ein gekoppelter KI-Rechner, der gerade aus ist (``pc-aus.tailnet``: jede Anfrage hängt ``AEGIS_TEMPO_HANG`` Sekunden,
wie ein ausgeschalteter PC über Tailscale), und große Feintuning-Datensätze (``POST /e2e/tempo``: 12 000 Beispiele mit
langen Antworten, wie die OSINT-Vorlage). ``POST /e2e/tempo/ablaufen`` lässt den letzten Blick auf die Rechner ablaufen, ``GET /e2e/tempo/zaehler`` zählt, wie oft
der PC abgefragt wurde.
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
import secrets
import sys
from pathlib import Path

import httpx
import uvicorn

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "e2e"))

import serve_osint  # noqa: E402
import serve_startseite  # noqa: E402
import serve_ueberblick  # noqa: E402
from aegis import progress  # noqa: E402
from aegis.app import create_app  # noqa: E402
from aegis.config import Config  # noqa: E402
from aegis.db import now  # noqa: E402

HANG = float(os.environ.get("AEGIS_TEMPO_HANG") or 6)
PROBES = {"pc": 0}
LONG = ("Recherche-Schritt: Zuerst das Handelsregister prüfen, dann Impressum und Whois vergleichen. " * 18).strip()


class SlowPcTransport(serve_osint.RoutingTransport):
    """Der KI-Rechner „pc-aus.tailnet“ antwortet nie – wie ein ausgeschalteter PC im Tailnet."""

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        if request.url.host == "pc-aus.tailnet":
            PROBES["pc"] += 1
            await asyncio.sleep(HANG)
            raise httpx.ConnectTimeout("Zeitüberschreitung", request=request)
        return await super().handle_async_request(request)


def seed(core) -> None:
    serve_startseite.seed(core)
    t = now()
    if not core.db.one("SELECT 1 FROM local_hosts WHERE url LIKE '%pc-aus.tailnet%'"):
        core.db.x("INSERT INTO local_hosts(id, name, url, created_at, kind) VALUES(?,?,?,?,?)",
                  (secrets.token_hex(4), "Gaming-PC", "http://pc-aus.tailnet:11434", t, "ollama"))
    for name in ("OSINT-Recherche (groß)", "OSINT-Recherche (Bilder)"):
        if core.db.one("SELECT 1 FROM ft_datasets WHERE name = ?", (name,)):
            continue
        ds = secrets.token_hex(5)
        core.db.x("INSERT INTO ft_datasets(id, name, kind, status, created_at, updated_at) VALUES(?,?,?,?,?,?)",
                  (ds, name, "frei", "fertig", t - 86400 * 3, t))
        core.db.many("INSERT INTO ft_examples(dataset_id, prompt, response, extra, created_at) VALUES(?,?,?,?,?)",
                     [(ds, f"Finde alles über Firma {i}.", LONG, json.dumps({"tools": ["osint"]}) if i % 3 else "", t)
                      for i in range(6000)])


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    config = Config.from_env()
    app = create_app(config)
    app.state.core.http_transport = SlowPcTransport()

    @app.post("/e2e/tempo")
    def tempo():
        seed(app.state.core)
        for key, label, entry in serve_ueberblick.RUNNING:
            progress.register(key, label, lambda core, user, entry=entry: [entry])
        return {"ok": True}

    @app.post("/e2e/tempo/ablaufen")
    def ablaufen():
        """Wie nach einer Viertelstunde: Der letzte Blick auf die Rechner und der Team-Rechnerstatus sind abgelaufen."""
        from aegis.localai.service import local_ai
        from aegis.team.service import team

        service = local_ai(app.state.core)
        if service._nodes:  # noqa: SLF001
            service._nodes = (service._nodes[0] - 3600, service._nodes[1])  # noqa: SLF001
        team(app.state.core)._compute = None  # noqa: SLF001
        return {"ok": True}

    @app.get("/e2e/tempo/zaehler")
    def zaehler():
        return dict(PROBES)

    uvicorn.run(app, host=config.host, port=config.port, log_level="warning")


if __name__ == "__main__":
    main()
