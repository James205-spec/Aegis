"""Startet Ægis für den Oberflächentest „Startseite zum Selbstgestalten“.

Wie ``e2e/serve_ueberblick.py`` (KI-Verbrauch eines Monats, Chats, Aufgabe, laufende Vorgänge im Leitstand), dazu
``POST /e2e/startseite``: KI-Team (Vera, Kai, Lea, Finn – Vera arbeitet gerade), Feintuning-Datensätze mit Code,
Werkzeug-Abläufen, Charakter, Wissen und Regeln (zwei Trainings fertig, eins läuft bei 63 %), drei
Wissensdatenbanken mit Dokumenten, Akten der letzten Wochen, Radar-Meldungen, Aufgaben und 16 Wochen Chat-Verlauf.
"""
from __future__ import annotations

import json
import logging
import os
import random
import secrets
import sys
from datetime import date, datetime, timedelta
from pathlib import Path

import uvicorn

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "e2e"))

import serve_osint  # noqa: E402
import serve_ueberblick  # noqa: E402
from aegis import progress  # noqa: E402
from aegis.app import create_app  # noqa: E402
from aegis.config import Config  # noqa: E402
from aegis.db import now  # noqa: E402
from aegis.team.service import team  # noqa: E402

CODE = ["Schreib eine Funktion, die Rechnungsnummern prüft.", "```python\ndef pruefe(nr: str) -> bool:\n    return nr.startswith('RE-')\n```"]
TOOL = ["Wie ist das Wetter in Kiel?", "Ich frage das Wetter-Werkzeug."]
SPEAK = ["Wie begrüßt du Kunden?", "Moin! Schön, dass Sie da sind – wie kann ich helfen?"]
KNOW = ["Wann liefert Polarstern?", "Dienstags und donnerstags, Annahme bis 14 Uhr."]
RULE = ["Darf ich Kundendaten weitergeben?", "Nein, nur mit schriftlicher Einwilligung."]


def _ts(day: date, hour: int = 10) -> float:
    return datetime.combine(day, datetime.min.time()).timestamp() + hour * 3600


def seed(core) -> None:
    serve_ueberblick.seed(core)
    rnd = random.Random(11)
    admin = core.db.one("SELECT * FROM users WHERE role = 'admin'")
    uid = admin["id"]
    t = now()
    today = date.today()

    # KI-Team: Vera und Kai, dazu Lea (Texte) und Finn (Belege); Vera arbeitet an einer Firmenprüfung
    svc = team(core)
    svc.seed()
    for name, role, char, bg in (("Lea", "Texte & Social Media", "redaktion", "violett"),
                                 ("Finn", "Belege & Tabellen", "analystin", "sonne")):
        if not core.db.one("SELECT 1 FROM team_agents WHERE name = ?", (name,)):
            svc.create_agent(admin, {"name": name, "role": role, "preset": "eigene",
                                     "avatar": {"character": char, "background": bg}}, seed=True)
    vera = core.db.one("SELECT id FROM team_agents WHERE preset = 'recherche'")
    if vera and not core.db.one("SELECT 1 FROM team_tasks WHERE agent_id = ? AND status = 'laeuft'", (vera["id"],)):
        core.db.x("INSERT INTO team_tasks(id, agent_id, user_id, kind, target, instruction, status, phase, created_at, "
                  "started_at) VALUES(?,?,?,?,?,?,?,?,?,?)",
                  (secrets.token_hex(5), vera["id"], uid, "firma", "Nordwind Logistik AG", "Firma prüfen", "laeuft",
                   "Tiefenrecherche", t - 900, t - 900))

    # Akten der letzten 12 Wochen
    for week in range(12):
        for _ in range(rnd.choice((0, 1, 1, 2, 3, 4)) if week < 11 else 3):
            day = today - timedelta(days=7 * week + rnd.randint(0, 5))
            core.db.x("INSERT INTO team_akten(id, agent_id, user_id, kind, subject, title, summary, markdown, created_at) "
                      "VALUES(?,?,?,?,?,?,?,?,?)",
                      (secrets.token_hex(6), vera["id"] if vera else None, uid, "firma", "Firma",
                       rnd.choice(["Polarstern Logistik GmbH", "Nordwind Logistik AG", "Hafenbau Kiel", "Kühlhaus Nord"]),
                       "Prüfung abgeschlossen, keine Auffälligkeiten.", "# Akte", _ts(day, 9 + rnd.randint(0, 8))))

    # Feintuning: Datensätze je Bereich, zwei Trainings fertig, eins läuft
    core.set("local_model", "qwen3:8b")
    sets = [("Kundenservice-Ton", "charakter", [SPEAK] * 140 + [CODE] * 10),
            ("Ægis-Werkzeuge", "frei", [TOOL] * 90),
            ("Kai: Python & Web", "frei", [CODE] * 160),
            ("Lieferanten-Wissen", "wissen", [KNOW] * 110),
            ("Datenschutz-Regeln", "richtlinien", [RULE] * 60)]
    done = {"Kundenservice-Ton", "Lieferanten-Wissen", "Kai: Python & Web"}
    for name, kind, rows in sets:
        ds = secrets.token_hex(5)
        core.db.x("INSERT INTO ft_datasets(id, name, kind, status, created_at, updated_at) VALUES(?,?,?,?,?,?)",
                  (ds, name, kind, "fertig", t - 86400 * 20, t))
        core.db.many("INSERT INTO ft_examples(dataset_id, prompt, response, extra, created_at) VALUES(?,?,?,?,?)",
                     [(ds, p, r, json.dumps({"tools": ["wetter"]}) if kind == "frei" and p == TOOL[0] else "", t)
                      for p, r in rows])
        if name in done:
            core.db.x("INSERT INTO ft_jobs(id, dataset_id, name, base_key, status, created_at, finished_at) "
                      "VALUES(?,?,?,?,?,?,?)", (secrets.token_hex(5), ds, f"Training {name}", "qwen3-8b", "fertig",
                                                t - 86400 * 5, t - 86400 * 4))
        if name == "Ægis-Werkzeuge":
            core.db.x("INSERT INTO ft_jobs(id, dataset_id, name, base_key, status, progress, params, created_at) "
                      "VALUES(?,?,?,?,?,?,?,?)", (secrets.token_hex(5), ds, "Training Ægis-Werkzeuge", "qwen3-8b",
                                                  "laeuft", json.dumps({"iteration": 378}), json.dumps({"iters": 600}),
                                                  t - 1800))

    # Wissen: drei Datenbanken mit Dokumenten
    for name, docs in (("Handbuch", 46), ("Lieferanten", 23), ("Verträge", 12)):
        if core.db.one("SELECT 1 FROM knowledge_bases WHERE name = ?", (name,)):
            continue
        kb = core.kb.create(name, "", ["admin", "manager", "mitarbeiter"], uid)
        db = core.kb._db(kb["id"])  # noqa: SLF001
        db.many("INSERT INTO documents(filename, mime, size, sha256, content, status, chunk_count, created_at) "
                "VALUES(?,?,?,?,?,?,?,?)", [(f"{name}-{i}.pdf", "application/pdf", 1000, secrets.token_hex(8), b"x",
                                             "indexiert", rnd.randint(4, 30), t) for i in range(docs)])

    # KI-Radar: 14 Tage Meldungen
    src = core.db.val("SELECT id FROM radar_sources LIMIT 1")
    if src is None:
        core.db.x("INSERT INTO radar_sources(slug, kind, name, target, created_at) VALUES(?,?,?,?,?)",
                  ("e2e", "rss", "E2E", "https://example.org/feed", t))
        src = core.db.val("SELECT id FROM radar_sources WHERE slug = 'e2e'")
    for back in range(14):
        day = today - timedelta(days=back)
        for n in range(rnd.randint(2, 11)):
            core.db.x("INSERT OR IGNORE INTO radar_items(source_id, ext_id, kind, priority, title, found_at) "
                      "VALUES(?,?,?,?,?,?)", (src, f"e2e-{back}-{n}", "modell",
                                              "hoch" if rnd.random() < 0.22 else "normal", f"Meldung {n}",
                                              _ts(day, 8 + n)))

    # Aufgaben
    for title, status, prio, due in (("Angebot Kühllager prüfen", "offen", "hoch", 1), ("Rechnungen März ablegen", "offen", "normal", 6),
                                      ("Website-Texte von Lea freigeben", "in_arbeit", "normal", 2),
                                      ("Steuerberater anrufen", "offen", "hoch", -1), ("Vertrag Nordwind", "erledigt", "normal", None),
                                      ("Belege Februar", "erledigt", "normal", None), ("Team-Meeting vorbereiten", "erledigt", "normal", None)):
        core.db.x("INSERT INTO todos(title, status, priority, creator_id, assignee_id, due_date, created_at, updated_at) "
                  "VALUES(?,?,?,?,?,?,?,?)", (title, status, prio, uid, uid,
                                              (today + timedelta(days=due)).isoformat() if due is not None else None, t, t))

    # 16 Wochen Chat-Verlauf
    conv = "e2e-verlauf"
    core.db.x("INSERT OR IGNORE INTO conversations(id, user_id, title, channel, created_at, updated_at) VALUES(?,?,?,?,?,?)",
              (conv, uid, "Alltag", "web", t - 86400 * 120, t))
    rows = []
    for back in range(16 * 7):
        day = today - timedelta(days=back)
        weekend = day.weekday() >= 5
        n = 0 if rnd.random() < (0.55 if weekend else 0.12) else rnd.randint(1, 4 if weekend else 18)
        rows += [(conv, "user", "Frage", _ts(day, 8 + i % 10)) for i in range(n)]
    core.db.many("INSERT INTO messages(conversation_id, role, content, created_at) VALUES(?,?,?,?)", rows)


WIDGET_ENGLISH = {"Läuft gerade": "Running now", "laufen": "running", "läuft": "running", "KI-Gehirn": "AI brain", "Neuronen": "neurons",
                  "weitere": "more", "Training Ægis-Kundenservice": "Training Ægis customer service",
                  "Vera: Firma Nordwind Logistik AG": "Vera: company Northwind Logistics",
                  "Download qwen3:14b auf Robins-MacBook-Pro": "Download qwen3:14b on Robin's MacBook Pro"}


def widget_in_english() -> None:
    """The widget is painted on the server: for English screenshots its few texts are swapped right before painting."""
    from PIL import ImageDraw

    from aegis import iphone_widget

    def swapped(paint):
        def with_english(draw, text, *rest):
            for german, english in WIDGET_ENGLISH.items():
                text = str(text).replace(german, english)
            return paint(draw, text, *rest)
        return with_english

    iphone_widget._fit, iphone_widget._wrap = swapped(iphone_widget._fit), swapped(iphone_widget._wrap)  # noqa: SLF001
    write = ImageDraw.ImageDraw.text

    def text(self, xy, text, *rest, **options):
        for german, english in WIDGET_ENGLISH.items():
            text = text.replace(german, english)
        return write(self, xy, text, *rest, **options)

    ImageDraw.ImageDraw.text = text


def main() -> None:
    if os.environ.get("AEGIS_E2E_ENGLISH"):
        widget_in_english()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    config = Config.from_env()
    app = create_app(config)
    app.state.core.http_transport = serve_osint.RoutingTransport()

    @app.post("/e2e/startseite")
    def startseite():
        seed(app.state.core)
        for key, label, entry in serve_ueberblick.RUNNING:
            progress.register(key, label, lambda core, user, entry=entry: [entry])
        return {"ok": True}

    uvicorn.run(app, host=config.host, port=config.port, log_level="warning")


if __name__ == "__main__":
    main()
