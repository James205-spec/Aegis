"""Starts Ægis for the browser test of the knowledge net (e2e/netz.mjs).

``POST /e2e/netz`` fills the account of the demo person Robin Falk: remembered people, places, topics and companies with
facts and links, knowledge bases with documents, chats, dossiers, notes and the AI team, spread over the last four months
(for the time lapse). ``POST /e2e/lesen`` runs one round of the background reader. ``POST /e2e/whatsapp`` adds three WhatsApp
chats; a scripted model reads them. ``POST /e2e/bot`` puts a stand-in for the Telegram bot in place, ``GET /e2e/bot`` lists
what it sent. No network needed.
"""
from __future__ import annotations

import json
import random
import secrets
import sys
from pathlib import Path

import uvicorn

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from aegis.app import create_app  # noqa: E402
from aegis.config import Config  # noqa: E402
from aegis.db import now  # noqa: E402
from aegis.netz import graph, merken, store, whatsapp  # noqa: E402
from aegis.team.service import team  # noqa: E402

DAY = 86400
# kind, name, days ago, summary, facts
NODES = [
    ("person", "Mara Lindholm", 118, "Geschäftspartnerin, leitet den Einkauf", ["Trinkt nur Tee, nie Kaffee.", "Spricht Dänisch und Deutsch.", "Hat im Mai Geburtstag."]),
    ("person", "Jonas Behrend", 110, "Bruder, Tischler", ["Baut die neue Theke für das Café.", "Hat zwei Kinder: Ida und Tom."]),
    ("person", "Ida Behrend", 96, "Nichte", ["Spielt Handball beim Verein in Flensburg."]),
    ("person", "Dr. Selma Aydin", 91, "Steuerberaterin", ["Braucht die Belege immer bis zum 10. des Monats."]),
    ("person", "Henrik Voss", 84, "Architekt", ["Plant den Umbau der Lagerhalle.", "Erreicht man am besten vormittags."]),
    ("person", "Tilda Marquardt", 70, "Freundin aus dem Studium", ["Wohnt seit 2024 in Lissabon.", "Fotografiert Leuchttürme."]),
    ("person", "Emre Kaplan", 55, "Ansprechpartner bei Nordwind Logistik", ["Ist montags im Außendienst."]),
    ("person", "Greta Falk", 48, "Mutter", ["Mag Ausflüge an die Schlei."]),
    ("person", "Pavel Novak", 21, "Röster", ["Liefert donnerstags frisch geröstete Bohnen."]),
    ("ort", "Kiel", 117, "Wohnort und Firmensitz", []),
    ("ort", "Flensburg", 108, "", ["Dort ist die Werkstatt von Jonas."]),
    ("ort", "Lissabon", 70, "Reiseziel im Frühjahr", ["Flug ab Hamburg ist am günstigsten."]),
    ("ort", "Schlei", 47, "", ["Schöner Radweg von Kappeln nach Schleswig."]),
    ("ort", "Hafenstraße 12", 82, "Lagerhalle, wird umgebaut", ["Baubeginn ist im März geplant."]),
    ("firma", "Nordlicht GmbH", 119, "Eigene Firma", ["Handelt mit Kaffee und Tee."]),
    ("firma", "Nordwind Logistik", 100, "Spedition", ["Liefert dienstags und donnerstags."]),
    ("firma", "Rösterei Mole", 60, "Kaffeerösterei in Kiel", ["Mindestbestellung sind 20 Kilo."]),
    ("firma", "Polarstern Tee", 40, "Teelieferant", []),
    ("thema", "Lagerumbau", 82, "Größtes Vorhaben in diesem Jahr", ["Budget sind 85.000 Euro."]),
    ("thema", "Café Leuchtfeuer", 58, "Idee für ein eigenes Café", ["Eröffnung ist für September angedacht.", "Der Name kommt von Tildas Fotos."]),
    ("thema", "Fotografie", 69, "", ["Interesse an analogen Kameras."]),
    ("thema", "Fairer Handel", 66, "", ["Siegel für zwei Sorten beantragt."]),
    ("thema", "Dänisch lernen", 35, "", ["Übt jeden Morgen zehn Minuten."]),
    ("thema", "Segeln", 28, "", ["Möchte im Sommer den Segelschein machen."]),
]
LINKS = [
    ("ich", "Mara Lindholm", "Geschäftspartnerin"), ("ich", "Jonas Behrend", "Bruder"), ("ich", "Greta Falk", "Mutter"), ("ich", "Dr. Selma Aydin", "Steuerberaterin"),
    ("ich", "Tilda Marquardt", "Freundin"), ("ich", "Kiel", "wohnt in"), ("ich", "Nordlicht GmbH", "leitet"), ("ich", "Dänisch lernen", ""), ("ich", "Segeln", ""),
    ("Jonas Behrend", "Ida Behrend", "Vater von"), ("Jonas Behrend", "Flensburg", "wohnt in"), ("Ida Behrend", "Flensburg", ""), ("Jonas Behrend", "Café Leuchtfeuer", "baut die Theke"),
    ("Mara Lindholm", "Nordlicht GmbH", "arbeitet bei"), ("Mara Lindholm", "Nordwind Logistik", "verhandelt mit"), ("Mara Lindholm", "Fairer Handel", "kümmert sich um"), ("Mara Lindholm", "Dänisch lernen", "hilft bei"),
    ("Henrik Voss", "Lagerumbau", "plant"), ("Henrik Voss", "Hafenstraße 12", ""), ("Lagerumbau", "Hafenstraße 12", "findet statt in"), ("Hafenstraße 12", "Kiel", "liegt in"),
    ("Tilda Marquardt", "Lissabon", "wohnt in"), ("Tilda Marquardt", "Fotografie", ""), ("Tilda Marquardt", "Café Leuchtfeuer", "Ideengeberin"), ("Emre Kaplan", "Nordwind Logistik", "arbeitet bei"),
    ("Pavel Novak", "Rösterei Mole", "arbeitet bei"), ("Rösterei Mole", "Kiel", "sitzt in"), ("Rösterei Mole", "Café Leuchtfeuer", "beliefert"), ("Rösterei Mole", "Fairer Handel", ""),
    ("Greta Falk", "Schlei", "mag"), ("Greta Falk", "Kiel", "wohnt in"), ("Polarstern Tee", "Nordlicht GmbH", "beliefert"), ("Polarstern Tee", "Fairer Handel", ""), ("Segeln", "Schlei", ""), ("Dr. Selma Aydin", "Lagerumbau", "berät zu"),
]
BASES = [("Handbuch", "Abläufe bei Nordlicht", 115, ["Arbeitszeiten", "Urlaub", "Kasse", "Reklamationen", "Datenschutz", "Schlüssel", "Notfallplan"]),
         ("Lieferanten", "Nordwind Logistik, Polarstern Tee, Rösterei Mole", 98, ["Preisliste Nordwind Logistik", "Rahmenvertrag Polarstern Tee", "Muster Rösterei Mole", "Zertifikat Fairer Handel", "Lieferzeiten", "Ansprechpartner"]),
         ("Umbau Lagerhalle", "Pläne und Angebote zum Lagerumbau", 80, ["Grundriss Hafenstraße 12", "Angebot Elektrik", "Angebot Boden", "Brandschutz", "Zeitplan Henrik Voss"]),
         ("Reisen", "", 68, ["Reiseplan Lissabon", "Unterkünfte", "Fähre"]),
         ("Finanzen", "Belege für Dr. Selma Aydin", 90, ["BWA Januar", "BWA Februar", "Umsatzsteuer", "Kreditvertrag", "Investitionsplan"])]
CHATS = [("Tee für das Frühjahr", 95, ["Mara Lindholm", "Polarstern Tee"]), ("Angebot von Nordwind", 88, ["Nordwind Logistik", "Emre Kaplan"]), ("Umbau: erste Schritte", 81, ["Henrik Voss", "Lagerumbau", "Hafenstraße 12"]),
         ("Reise nach Lissabon", 69, ["Tilda Marquardt", "Lissabon"]), ("Name für das Café", 57, ["Café Leuchtfeuer", "Tilda Marquardt"]), ("Theke und Möbel", 45, ["Jonas Behrend", "Café Leuchtfeuer"]),
         ("Ausflug mit Mama", 44, ["Greta Falk", "Schlei"]), ("Vokabeln für morgens", 34, ["Dänisch lernen"]), ("Segelschein", 27, ["Segeln", "Schlei"]), ("Neue Bohnen", 20, ["Pavel Novak", "Rösterei Mole"]),
         ("Belege Februar", 12, ["Dr. Selma Aydin"]), ("Handballturnier", 6, ["Ida Behrend", "Flensburg"])]


def seed(core) -> None:
    rnd = random.Random(4)
    user = core.db.one("SELECT * FROM users WHERE role = 'admin'")
    uid, t = user["id"], now()
    core.db.x("UPDATE users SET created_at = ? WHERE id = ?", (t - 120 * DAY, uid))
    ids = {"ich": store.myself(core, uid)["id"]}
    chats = {}
    for title, ago, names in CHATS:
        conv = secrets.token_hex(8)
        chats[conv] = names
        core.db.x("INSERT INTO conversations(id, user_id, title, channel, created_at, updated_at) VALUES(?,?,?,?,?,?)",
                  (conv, uid, title, "web", t - ago * DAY, t - ago * DAY + 900))
        core.db.many("INSERT INTO messages(conversation_id, role, content, created_at) VALUES(?,?,?,?)",
                     [(conv, "user", f"Lass uns über {names[0]} sprechen.", t - ago * DAY),
                      (conv, "assistant", "Gern, was möchtest du wissen?", t - ago * DAY + 60)])
    for kind, name, ago, summary, facts in NODES:
        node = store.upsert(core, uid, name, kind, summary=summary)
        ids[name] = node["id"]
        conv = next((c for c, names in chats.items() if name in names), "")
        for text in facts:
            store.add_fact(core, uid, node["id"], text, conversation_id=conv)
        if conv:
            store.source(core, uid, node["id"], conv, t - ago * DAY)
        core.db.x("UPDATE netz_knoten SET created_at = ?, last_seen = ? WHERE id = ?",
                  (t - ago * DAY, t - rnd.randint(1, ago) * DAY, node["id"]))
        core.db.x("UPDATE netz_fakten SET created_at = ? WHERE node_id = ?", (t - ago * DAY, node["id"]))
    for conv, names in chats.items():
        for name in names:
            store.source(core, uid, ids[name], conv, t - DAY)
    store.add_fact(core, uid, ids["ich"], "Trinkt morgens Ostfriesentee.")
    for a, b, label in LINKS:
        store.link(core, uid, ids[a], ids[b], label)
    for name, description, ago, docs in BASES:
        kb = core.kb.create(name, description, ["admin", "manager", "mitarbeiter"], uid)
        core.db.x("UPDATE knowledge_bases SET created_at = ? WHERE id = ?", (t - ago * DAY, kb["id"]))
        core.kb._db(kb["id"]).many(  # noqa: SLF001
            "INSERT INTO documents(filename, mime, size, sha256, content, status, chunk_count, created_at) VALUES(?,?,?,?,?,?,?,?)",
            [(f"{doc}.pdf", "application/pdf", 1000, secrets.token_hex(8), b"x", "indexiert", 12, t - rnd.randint(2, ago) * DAY) for doc in docs])
    for title, description, ago in (("Nordwind Logistik: Bonität", "Prüfung der Spedition Nordwind Logistik", 86), ("Standort Hafenstraße 12", "Grundstück und Umgebung", 79)):
        core.db.x("INSERT INTO osint_dossiers(id, user_id, title, description, created_at, updated_at) VALUES(?,?,?,?,?,?)",
                  (secrets.token_hex(6), uid, title, description, t - ago * DAY, t - ago * DAY))
    for title, content, ago in (("Einkauf für die Eröffnung", "Café Leuchtfeuer: Tassen, Lampen, Schild", 30), ("Geschenkidee", "Bildband für Tilda Marquardt", 15)):
        core.db.x("INSERT INTO notes(user_id, title, content, created_at) VALUES(?,?,?,?)", (uid, title, content, t - ago * DAY))
    core.db.x("INSERT INTO memories(user_id, text, created_at) VALUES(?,?,?)", (uid, "Antworten bitte kurz halten.", t - 100 * DAY))
    team(core).seed()
    core.db.x("UPDATE team_agents SET created_at = ?", (t - 100 * DAY,))
    # The seeded chats count as read – except two, for "Read earlier conversations"
    core.db.x("DELETE FROM netz_stand WHERE user_id = ?", (uid,))
    for conv in list(chats)[2:]:
        core.db.x("INSERT INTO netz_stand(conversation_id, user_id, bis) VALUES(?,?,?)", (conv, uid, t))
    graph.touch(core, uid)


# Contact or group, relation, days ago, messages (sender or None for Robin)
WHATSAPP = [
    ("Jonas Behrend", "familie", 40, [("Jonas Behrend", "Das Motorrad läuft wieder, neue Kette ist drauf"), (None, "Super! Dann fahren wir im Mai nach Norwegen, wie geplant"),
                                      ("Jonas Behrend", "Ja, die Fähre nach Bergen ist gebucht. Ida will unbedingt die Fjorde sehen"), (None, "Ich bringe das Zelt mit")]),
    ("Tilda Marquardt", "freunde", 25, [("Tilda Marquardt", "Meine Ausstellung im Kulturhaus Alma wird am 14. März eröffnet"), (None, "Wie schön, ich komme nach Lissabon!"),
                                        ("Tilda Marquardt", "Nuno kocht für alle, danach hören wir Fado in der Altstadt"), (None, "Dann übe ich vorher Portugiesisch")]),
    ("Segelgruppe Förde", "", 12, [("Jonas Behrend", "Die Regatta startet am 7. Juni in Laboe"), ("Wiebke Hansen", "Wir brauchen noch neue Segel, die Segelmacherei Tamm macht ein Angebot"),
                                   (None, "Ich frage dort am Montag nach"), ("Wiebke Hansen", "Danach grillen wir am Strand von Laboe, wie jedes Jahr")]),
]
LEARNED = {
    "Jonas Behrend": {"eintraege": [
        {"name": "Motorrad", "art": "thema", "kurz": "Jonas schraubt und fährt gern", "fakten": ["Jonas hat am Motorrad eine neue Kette montiert."]},
        {"name": "Norwegenreise im Mai", "art": "ereignis", "kurz": "Tour mit Jonas und Ida", "fakten": ["Die Fähre nach Bergen ist gebucht.", "Ida will die Fjorde sehen."]},
        {"name": "Bergen", "art": "ort", "fakten": []}, {"name": "Ida Behrend", "art": "person", "fakten": []}],
        "verbindungen": [{"von": "Jonas Behrend", "zu": "Motorrad", "was": "fährt"}, {"von": "ich", "zu": "Norwegenreise im Mai", "was": "plant"}, {"von": "Norwegenreise im Mai", "zu": "Bergen", "was": "führt nach"},
                         {"von": "Ida Behrend", "zu": "Norwegenreise im Mai", "was": "fährt mit"}]},
    "Tilda Marquardt": {"eintraege": [
        {"name": "Ausstellung von Tilda", "art": "ereignis", "kurz": "Eröffnung am 14. März", "fakten": ["Tilda eröffnet ihre Ausstellung am 14. März im Kulturhaus Alma."]},
        {"name": "Kulturhaus Alma", "art": "firma", "fakten": []}, {"name": "Nuno", "art": "person", "kurz": "kocht zur Eröffnung", "fakten": []},
        {"name": "Fado", "art": "thema", "fakten": ["Tilda hört Fado in der Altstadt."]}, {"name": "Portugiesisch lernen", "art": "thema", "fakten": []}],
        "verbindungen": [{"von": "Ausstellung von Tilda", "zu": "Kulturhaus Alma", "was": "findet statt in"}, {"von": "Tilda Marquardt", "zu": "Nuno", "was": "befreundet"}, {"von": "ich", "zu": "Portugiesisch lernen", "was": ""},
                         {"von": "Kulturhaus Alma", "zu": "Lissabon", "was": "liegt in"}]},
    "Segelgruppe Förde": {"eintraege": [
        {"name": "Regatta", "art": "ereignis", "kurz": "am 7. Juni ab Laboe", "fakten": ["Die Regatta startet am 7. Juni in Laboe."]}, {"name": "Laboe", "art": "ort", "fakten": ["Dort wird nach der Regatta am Strand gegrillt."]},
        {"name": "Segelmacherei Tamm", "art": "firma", "fakten": ["Macht ein Angebot für neue Segel."]}, {"name": "Segeln", "art": "thema", "fakten": []}, {"name": "Wiebke Hansen", "art": "person", "fakten": []}],
        "verbindungen": [{"von": "Regatta", "zu": "Laboe", "was": "startet in"}, {"von": "Wiebke Hansen", "zu": "Regatta", "was": "organisiert"}, {"von": "Segelmacherei Tamm", "zu": "Segeln", "was": ""}]},
}


def seed_whatsapp(core) -> None:
    from aegis.osint import ai as osint_ai
    from aegis.social import store as social

    user = core.db.one("SELECT * FROM users WHERE role = 'admin'")
    for name, relation, ago, lines in WHATSAPP:
        chat_id, start = secrets.token_hex(6), social.wall_now() - ago * DAY
        contact = social.create_contact(core, user, name, relation)["id"] if relation else None
        core.db.x("INSERT INTO social_chats(id, user_id, contact_id, title, kind, imported_at, updated_at) VALUES(?,?,?,?,?,?,?)",
                  (chat_id, user["id"], contact, name, "einzel" if relation else "gruppe", now(), now()))
        core.db.many("INSERT INTO social_messages(chat_id, ts, sender, is_me, text, digest) VALUES(?,?,?,?,?,?)",
                     [(chat_id, start + i * 60, who or "Robin", int(who is None), text, secrets.token_hex(8)) for i, (who, text) in enumerate(lines)])
        social._refresh_chat(core, chat_id)  # noqa: SLF001

    async def ask(_core, _target, messages, temperature=0.1):
        chat = next((name for name in LEARNED if name in messages[0]["content"].split("Antworte nur")[0]), "")
        return json.dumps(LEARNED.get(chat, {}), ensure_ascii=False), "Test"

    osint_ai.ask = ask
    whatsapp.social_ai.text_model = lambda _core: ("mistral", "ministral-14b-latest")
    graph.touch(core, user["id"])


def main() -> None:
    config = Config.from_env()
    app = create_app(config)

    @app.post("/e2e/netz")
    def fill():
        seed(app.state.core)
        return {"ok": True}

    @app.post("/e2e/whatsapp")
    def fill_whatsapp():
        seed_whatsapp(app.state.core)
        return {"ok": True}

    sent: list[tuple[str, str]] = []

    @app.post("/e2e/bot")
    def bot():
        """A stand-in for the Telegram bot; the user and a colleague have connected it (e2e/weihnachten-seiten.mjs)."""
        core = app.state.core

        async def send_text(chat, text, formatted=True, translate=True):
            sent.append((str(chat), text))

        core.telegram.send_text = send_text
        core.telegram.running = True
        core.db.x("UPDATE users SET telegram_chat_id = '111' WHERE role = 'admin'")
        core.db.x("INSERT INTO users(email, name, password_hash, role, telegram_chat_id, created_at) VALUES('mara@nordlicht.example', 'Mara Lindholm', '-', "
                  "'mitarbeiter', '222', ?)", (now(),))
        return {"ok": True}

    @app.get("/e2e/bot")
    def bot_sent():
        return sent

    @app.post("/e2e/lesen")
    async def read():
        core = app.state.core
        core.db.x("UPDATE messages SET created_at = created_at - 200 WHERE created_at > ?", (now() - 190,))  # finished talking
        return {"gelesen": await merken.run_due(core)}

    uvicorn.run(app, host=config.host, port=config.port, log_level="warning")


if __name__ == "__main__":
    main()
