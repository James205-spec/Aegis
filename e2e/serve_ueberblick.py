"""Startet Ægis für den Oberflächentest „Überblick“ (Verbrauch & Kosten, Leitstand, Überall-Suche).

Wie ``e2e/serve_osint.py``, dazu ``POST /e2e/ueberblick``: legt einen Monat KI-Verbrauch an (Mistral, OpenAI,
Anthropic, lokal – auf Pi und Mac), Chats, Aufgaben, Notizen und eine Akte rund um „Polarstern“ und meldet drei
laufende Vorgänge im Leitstand an (Training, Tiefenrecherche, Download). ``POST /e2e/ruhe`` nimmt sie wieder weg.
"""
from __future__ import annotations

import json
import logging
import random
import sys
from datetime import date, timedelta
from pathlib import Path

import uvicorn

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "e2e"))

import serve_osint  # noqa: E402
from aegis import progress  # noqa: E402
from aegis.app import create_app  # noqa: E402
from aegis.config import Config  # noqa: E402
from aegis.db import now  # noqa: E402

RUNNING = [
    ("training", "Feintuning", {"titel": "Training Ægis-Kundenservice", "prozent": 63.0,
                                "stand": "Training läuft · Schritt 378 von 600 · Val-Loss 1.214 · auf Robins Windows-PC",
                                "link": "#/feintuning"}),
    ("team", "KI-Team", {"titel": "Vera: Firma Nordwind Logistik AG", "prozent": 41.0,
                         "stand": "Tiefenrecherche · 86 Seiten, 23 Quellen · gerade: handelsregister.example",
                         "link": "#/team"}),
    ("downloads", "Modell-Downloads", {"titel": "Download qwen3:14b auf Robins-MacBook-Pro", "prozent": 78.4,
                                       "stand": "7.1 von 9.0 GB", "link": "#/labor"}),
]


def seed(core) -> None:
    rnd = random.Random(7)
    today = date.today()
    nodes = ("pi-hub-4b", "mac-m3pro")
    rows = []
    for back in range(34):
        day = (today - timedelta(days=back)).isoformat()
        weekend = (today - timedelta(days=back)).weekday() >= 5
        f = 0.35 if weekend else 1.0
        plan = [
            ("mistral", "mistral-medium-latest", "chat", 900_000, 140_000),
            ("mistral", "mistral-small-latest", "telegram", 600_000, 90_000),
            ("mistral", "mistral-large-latest", "osint", 400_000, 60_000),
            ("mistral", "mistral-embed", "wissen", 300_000, 0),
            ("openai", "gpt-5-mini", "team", 350_000, 80_000),
            ("anthropic", "claude-sonnet-4-5", "team", 60_000, 12_000),
            ("mistral", "magistral-medium-latest", "radar", 120_000, 30_000),
            ("ollama", "qwen3:8b", "team", 1_400_000, 260_000),
        ]
        for provider, model, area, tin, tout in plan:
            if back > 20 and provider == "anthropic":
                continue
            k = f * rnd.uniform(0.4, 1.4)
            node = nodes[rnd.random() < 0.3]
            rows.append(("|".join((node, day, provider, model, area)), day, node, provider, model, area,
                         max(1, int(k * 40)), int(tin * k), int(tout * k), 0, now()))
    core.db.many("INSERT OR REPLACE INTO usage_daily(id, day, node, provider, model, area, calls, tokens_in, tokens_out, "
                 "estimated, updated_at) VALUES(?,?,?,?,?,?,?,?,?,?,?)", rows)
    core.set("usage_budget_eur", "30")
    core.set("usage_budget_action", "warnen")
    admin = core.db.one("SELECT * FROM users WHERE role = 'admin'")
    uid = admin["id"]
    t = now()
    chats = [
        ("e2e-c1", "Lieferantenprüfung Polarstern", [
            ("user", "Wie zuverlässig liefert die Polarstern Logistik GmbH?"),
            ("assistant", "Die Polarstern Logistik GmbH liefert laut den letzten drei Rahmenverträgen pünktlich, "
                          "Lieferungen gehen nur dienstags und donnerstags raus. Ansprechpartnerin ist Frau Kühn.")]),
        ("e2e-c2", "Angebot Kühllager Hamburg", [
            ("user", "Vergleiche die Angebote für das Kühllager."),
            ("assistant", "Günstigstes Angebot: Nordwind Logistik. Polarstern liegt 8 % darüber, bietet aber "
                          "24-Stunden-Annahme.")]),
    ]
    for cid, title, msgs in chats:
        core.db.x("INSERT OR IGNORE INTO conversations(id, user_id, title, channel, created_at, updated_at) "
                  "VALUES(?,?,?,?,?,?)", (cid, uid, title, "web", t - 86400, t - 3600))
        for i, (role, text) in enumerate(msgs):
            core.db.x("INSERT INTO messages(conversation_id, role, content, created_at) VALUES(?,?,?,?)",
                      (cid, role, text, t - 3600 + i))
    core.db.x("INSERT INTO todos(title, description, status, priority, creator_id, assignee_id, due_date, created_at, "
              "updated_at) VALUES(?,?,?,?,?,?,?,?,?)", ("Rahmenvertrag Polarstern verlängern",
                                                         "Konditionen mit Frau Kühn klären", "offen", "hoch", uid, uid,
                                                         (today + timedelta(days=3)).isoformat(), t, t))
    core.db.x("INSERT INTO notes(user_id, title, content, created_at) VALUES(?,?,?,?)",
              (uid, "Lieferanten-Kontakte", "Polarstern Logistik: Frau Kühn, Durchwahl -214, nur vormittags.", t))
    core.db.x("INSERT INTO schedules(user_id, title, prompt, rhythm, time, next_run, enabled, created_at) "
              "VALUES(?,?,?,?,?,?,?,?)", (uid, "Wochenbericht Lieferanten", "Fasse jeden Montag neue Funde zu "
                                          "Polarstern und Nordwind zusammen.", "woechentlich", "08:00", t + 86400, 1, t))


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    config = Config.from_env()
    app = create_app(config)
    app.state.core.http_transport = serve_osint.RoutingTransport()

    @app.post("/e2e/ueberblick")
    def ueberblick():
        seed(app.state.core)
        for key, label, entry in RUNNING:
            progress.register(key, label, lambda core, user, entry=entry: [entry])
        return {"ok": True}

    @app.post("/e2e/ruhe")
    def ruhe():
        for key, _, _ in RUNNING:
            progress.SOURCES[key].fn = lambda core, user: []
        return {"ok": True}

    uvicorn.run(app, host=config.host, port=config.port, log_level="warning")


if __name__ == "__main__":
    main()
