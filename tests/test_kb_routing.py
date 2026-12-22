"""Datenbank-Routing: Ægis vermischt keine Datenbanken verschiedener Personen, Kontakte lassen sich an Datenbanken
knüpfen und von Ægis erstellte Dokumente landen in der passenden Datenbank."""
from __future__ import annotations

import time

from aegis.rag import routing
from aegis.social import store as social_store
from aegis.sync import describe

from .conftest import EMPLOYEE, ask, login_as, make_kb, make_user, wait_indexed

MAMA_TXT = ("Chat mit Mama\n\nMama mag Rosen und Kreuzworträtsel. Mama hat am 3. Mai Geburtstag. "
            "Mama wünscht sich zum Geburtstag einen Ausflug an den Bodensee.").encode()
KARL_TXT = "Notizen Opa Karl\n\nKarl mag Schach und alte Filme. Karl wohnt in Lindau.".encode()


def _user(core, email="admin@firma.de") -> dict:
    return core.db.one("SELECT * FROM users WHERE email = ?", (email,))


def setup_people(admin, core) -> dict:
    """Handbuch (allgemein), Datenbank „Mama“ (heißt wie der Kontakt), Kontakte Mama und Lukas Becker."""
    user = _user(core)
    mama = social_store.create_contact(core, user, "Mama", "familie")
    lukas = social_store.create_contact(core, user, "Lukas Becker", "freunde", aliases=["Lukas Becker", "Luki"])
    handbook = make_kb(admin)
    mama_kb = make_kb(admin, "Mama", files={"Chat Mama.txt": MAMA_TXT})
    return {"user": user, "mama": mama, "lukas": lukas, "handbook": handbook, "mama_kb": mama_kb}


def test_normalising_and_name_matching():
    assert routing.norm("Müller") == routing.norm("Mueller") == "mueller"
    assert routing.tokens("Was schreibt Lukas' Freundin?") == ["was", "schreibt", "lukas", "freundin"]
    entity = routing.Entity("c:1", "Oma Hilde", "person")
    entity.add_phrase("Oma Hilde")
    assert entity.match(routing.tokens("Was hat Oma Hilde erzählt?")) == 2
    assert entity.match(routing.tokens("Wie geht es Hildes Garten?")) == 1  # „Hildes“ = Hilde
    assert entity.match(routing.tokens("Was macht Oma?")) == 0  # „Oma“ allein ist zu allgemein
    assert routing.clean_terms("Mama, mama ; Petra Falk\n") == ["Mama", "Petra Falk"]


def test_question_about_other_contact_leaves_person_database_out(admin, core):
    s = setup_people(admin, core)
    route = routing.route(core, s["user"], "Was mag Lukas gern?")
    assert [f["name"] for f in route.focus] == ["Lukas Becker"]
    assert route.kb_ids == [s["handbook"]]
    assert {"id": s["mama_kb"], "name": "Mama", "why": "gehört zu Mama"} in route.excluded
    assert route.focus_contact_id == s["lukas"]["id"]
    prompt = route.prompt(social=True)
    assert "NICHT verwenden" in prompt and "„Mama“ (gehört zu Mama)" in prompt
    assert "Für Lukas Becker gibt es keine eigene Wissensdatenbank" in prompt


def test_question_about_the_person_uses_her_database(admin, core):
    s = setup_people(admin, core)
    route = routing.route(core, s["user"], "Was wünscht sich Mama zum Geburtstag?")
    assert set(route.kb_ids) == {s["handbook"], s["mama_kb"]}
    assert next(u for u in route.used if u["id"] == s["mama_kb"])["why"] == "gehört zu Mama"
    assert route.file_kb == s["mama_kb"]
    # Allgemeine Frage: die Personen-Datenbank bleibt draußen
    general = routing.route(core, s["user"], "Wie viele Urlaubstage habe ich?")
    assert general.kb_ids == [s["handbook"]] and not general.focus and general.file_kb is None


def test_chat_does_not_mix_databases(admin, core):
    s = setup_people(admin, core)
    message, events = ask(admin, "Was mag Lukas gern?")
    route = message["meta"]["route"]
    assert [e["name"] for e in route["excluded"]] == ["Mama"]
    assert all(src["kb_name"] != "Mama" for src in message["meta"]["sources"])
    assert "Rosen" not in message["content"]
    assert events[0]["route"]["focus"][0]["name"] == "Lukas Becker"
    # Zum Vergleich: Fragt Robin nach Mama, kommt ihre Datenbank dran
    message, _ = ask(admin, "Was mag Mama gern?")
    assert any(src["kb_name"] == "Mama" for src in message["meta"]["sources"])
    assert "Rosen" in message["content"]
    assert message["meta"]["knowledge_bases"] == ["Handbuch", "Mama"]


def test_focus_stays_with_the_person_until_another_is_named(admin, core):
    s = setup_people(admin, core)
    conv = admin.post("/api/conversations").json()["id"]
    ask(admin, "Was mag Mama gern?", conversation=conv)
    message, _ = ask(admin, "Und wann hat sie Geburtstag?", conversation=conv)
    route = message["meta"]["route"]
    assert route["sticky"] is True and route["focus"][0]["name"] == "Mama"
    assert any("3. Mai" in src["excerpt"] for src in message["meta"]["sources"])
    message, _ = ask(admin, "Was schreibt Luki so?", conversation=conv)  # Spitzname von Lukas Becker
    route = message["meta"]["route"]
    assert route["sticky"] is False and route["focus"][0]["name"] == "Lukas Becker"
    assert s["mama_kb"] not in route["kb_ids"]


def test_persons_without_whatsapp_and_keywords(admin, core):
    s = setup_people(admin, core)
    karl = make_kb(admin, "Familienarchiv", files={"Karl.txt": KARL_TXT})
    response = admin.patch(f"/api/kb/{karl}", json={"persons": ["Opa Karl"], "keywords": ["Schach"]})
    assert response.status_code == 200, response.text
    assert response.json()["persons"] == ["Opa Karl"]
    assert set(routing.route(core, s["user"], "Was mag Karl?").kb_ids) == {s["handbook"], karl}
    assert karl not in routing.route(core, s["user"], "Was mag Mama?").kb_ids
    topic = routing.route(core, s["user"], "Welche Schachbücher gibt es?")  # Stichwort als Wortanfang
    assert karl in topic.kb_ids and topic.topics[0]["name"] == "Schach"
    # „Nur wenn passend“ für eine Themen-Datenbank ohne Personen
    admin.patch(f"/api/kb/{s['handbook']}", json={"scope": "passend", "keywords": ["Urlaub"]})
    assert s["handbook"] not in routing.route(core, s["user"], "Was mag Lukas?").kb_ids
    assert s["handbook"] in routing.route(core, s["user"], "Wie beantrage ich Urlaub?").kb_ids
    assert admin.patch(f"/api/kb/{karl}", json={"scope": "irgendwas"}).status_code == 422


def test_own_selection_and_all_databases(admin, core):
    s = setup_people(admin, core)
    manual = routing.route(core, s["user"], "Was mag Lukas?", kb_ids=[s["mama_kb"]])
    assert manual.manual and manual.kb_ids == [s["mama_kb"]]
    everything = routing.route(core, s["user"], "Such in allen Datenbanken nach Geburtstag")
    assert everything.everything and set(everything.kb_ids) == {s["handbook"], s["mama_kb"]}


def test_contacts_can_be_linked_to_a_database(admin, core):
    s = setup_people(admin, core)
    family = make_kb(admin, "Familie Becker", files={"Notiz.txt": b"Familie Becker grillt jeden Sommer am See."})
    assert set(routing.route(core, s["user"], "Was macht Lukas im Sommer?").kb_ids) == {s["handbook"], family}  # allgemein
    response = admin.put(f"/api/kb/{family}/contacts", json={"contact_ids": [s["lukas"]["id"]]})
    assert response.status_code == 200, response.text
    assert response.json()["contacts"] == [{"id": s["lukas"]["id"], "name": "Lukas Becker"}]
    route = routing.route(core, s["user"], "Was macht Lukas im Sommer?")
    assert family in route.kb_ids and route.file_kb == family
    assert family not in routing.route(core, s["user"], "Was mag Mama?").kb_ids  # jetzt Personen-Datenbank
    # Von der Kontaktseite aus
    listing = admin.get(f"/api/kb/contact/{s['mama']['id']}").json()["databases"]
    assert next(d for d in listing if d["id"] == s["mama_kb"])["by_name"] is True
    response = admin.put(f"/api/kb/contact/{s['mama']['id']}", json={"kb_ids": [family]})
    assert next(d for d in response.json()["databases"] if d["id"] == family)["linked"] is True
    assert {c["name"] for c in admin.get(f"/api/kb/{family}/documents").json()["kb"]["contacts"]} == {
        "Lukas Becker", "Mama"}
    assert admin.put(f"/api/kb/{family}/contacts", json={"contact_ids": ["gibtsnicht"]}).status_code == 404
    # Kontakt gelöscht → Verknüpfung weg
    social_store.delete_contact(core, s["user"], s["lukas"]["id"])
    assert not core.db.q("SELECT * FROM kb_contacts WHERE contact_id = ?", (s["lukas"]["id"],))


def test_links_are_private_per_user(admin, core):
    s = setup_people(admin, core)
    admin.put(f"/api/kb/{s['handbook']}/contacts", json={"contact_ids": [s["mama"]["id"]]})
    make_user(admin, EMPLOYEE)
    other = login_as(admin.app, EMPLOYEE)
    kbs = other.get("/api/kb").json()
    assert all(kb["contacts"] == [] for kb in kbs)
    # Fremde Kontakte lassen sich nicht verknüpfen
    assert other.put(f"/api/kb/{s['handbook']}/contacts", json={"contact_ids": [s["mama"]["id"]]}).status_code == 404
    assert other.get(f"/api/kb/contact/{s['mama']['id']}").status_code == 404


def test_link_through_chat(admin, core):
    s = setup_people(admin, core)
    family = make_kb(admin, "Familie Becker", files={})
    message, _ = ask(admin, "Verknüpfe Lukas Becker mit der Datenbank Familie Becker")
    assert "verknüpft" in message["content"]
    assert [c["name"] for c in routing.linked_contacts(core, s["user"], family)] == ["Lukas Becker"]


def test_created_document_is_filed_in_matching_database(admin, core):
    s = setup_people(admin, core)
    message, _ = ask(admin, "Erstelle einen Brief für Mama zum Geburtstag")
    assert "Mama" in message["content"] and "Von Ægis" in message["content"]
    filed = message["meta"]["filed"]
    assert len(filed) == 1 and filed[0]["kb_name"] == "Mama"
    assert filed[0]["filename"].startswith("Von Ægis/Brief") and filed[0]["filename"].endswith(".docx")
    assert message["meta"]["files"][0]["kb"]["name"] == "Mama"
    docs = wait_indexed(admin, s["mama_kb"])
    created = [d for d in docs if d["origin"] == "aegis"]
    assert len(created) == 1 and created[0]["status"] == "indexiert"
    assert created[0]["source"]["chat"] and created[0]["source"]["file_id"] == filed[0]["file_id"]
    # Schnell wiederfinden: Liste aller Ægis-Dokumente, Suche mit Filter, Zähler in der Übersicht
    listing = admin.get("/api/kb/created").json()["documents"]
    assert [d["filename"] for d in listing] == [created[0]["filename"]]
    found = admin.post("/api/kb/search", json={"query": "Brief Geburtstag", "origin": "aegis"}).json()
    assert found["hits"] and all(h["origin"] == "aegis" for h in found["hits"])
    assert found["documents"][0]["kb_name"] == "Mama"
    assert next(kb for kb in admin.get("/api/kb").json() if kb["id"] == s["mama_kb"])["created"] == 1


def test_nothing_is_filed_without_a_matching_database(admin, core):
    s = setup_people(admin, core)
    message, _ = ask(admin, "Erstelle eine Notiz zum Urlaubsantrag")
    assert message["meta"]["filed"] == [] and message["meta"]["files"]
    assert all(d["origin"] != "aegis" for d in core.kb.documents(s["handbook"]))
    # Mehrere passende Datenbanken: lieber nichts als die falsche
    family = make_kb(admin, "Familie", files={})
    admin.patch(f"/api/kb/{family}", json={"persons": ["Mama"]})
    assert routing.route(core, s["user"], "Brief für Mama").file_kb is None
    # Ablage ausgeschaltet
    admin.patch(f"/api/kb/{family}", json={"persons": [], "auto_file": False})
    assert routing.route(core, s["user"], "Brief für Mama").file_kb == s["mama_kb"]


def test_save_to_knowledge_tool(admin, core):
    import asyncio

    from aegis.agent.tools import ToolContext, create_file, save_to_knowledge

    s = setup_people(admin, core)
    ctx = ToolContext(core=core, user=s["user"], conversation_id=admin.post("/api/conversations").json()["id"])

    async def run():
        await create_file(ctx, "Protokoll", "# Protokoll\n\nAlles gut.", "md")
        out = await save_to_knowledge(ctx, "Handbuch")
        again = await save_to_knowledge(ctx, "Handbuch")
        missing = await save_to_knowledge(ctx, "Gibtsnicht")
        await core.kb.wait_idle()
        return out, again, missing

    out, again, missing = asyncio.run(run())
    assert out["datenbank"] == "Handbuch" and out["abgelegt"] == "Von Ægis/Protokoll.md"
    assert again["hinweis"] == "Liegt schon dort."
    assert "fehler" in missing


def test_route_preview_endpoint(admin, core):
    s = setup_people(admin, core)
    preview = admin.post("/api/kb/route", json={"text": "Was schreibt Lukas?"}).json()
    assert preview["focus"][0]["name"] == "Lukas Becker" and preview["excluded"][0]["name"] == "Mama"
    assert admin.post("/api/kb/route", json={"text": "x", "conversation_id": "fremd"}).status_code == 404


def test_search_tool_refuses_database_of_another_person(admin, core):
    import asyncio

    from aegis.agent.tools import ToolContext, list_knowledge_bases, read_document, search_knowledge

    s = setup_people(admin, core)
    route = routing.route(core, s["user"], "Was mag Lukas?")
    ctx = ToolContext(core=core, user=s["user"], kb_ids=route.kb_ids, route=route)
    out = asyncio.run(search_knowledge(ctx, "Rosen", databases=["Mama"]))
    assert all(h["datenbank"] != "Mama" for h in out["treffer"])
    assert out["nicht_durchsucht"]["datenbanken"] == ["Mama"]
    assert "fehler" in asyncio.run(read_document(ctx, "Chat Mama.txt"))
    listed = asyncio.run(list_knowledge_bases(ctx))["wissensdatenbanken"]
    assert next(kb for kb in listed if kb["name"] == "Mama")["passt_zu_dieser_frage"] is False
    empty = ToolContext(core=core, user=s["user"], kb_ids=[])
    assert asyncio.run(search_knowledge(empty, "Urlaub"))["treffer"] == []


def test_schema_migrates_and_new_table_syncs(admin, core):
    core.db.x("ALTER TABLE knowledge_bases DROP COLUMN scope")
    core.db.x("ALTER TABLE conversations DROP COLUMN kb_focus")
    core._migrate()
    assert "scope" in {c["name"] for c in core.db.q("PRAGMA table_info(knowledge_bases)")}
    assert "kb_focus" in {c["name"] for c in core.db.q("PRAGMA table_info(conversations)")}
    infos = describe(core.db, "main")
    assert "kb_contacts" in infos and infos["kb_contacts"].kind == "text"
    assert "user_id" in infos["kb_contacts"].refs and "persons" in infos["knowledge_bases"].columns


def test_telegram_lists_persons_and_created_documents(admin, core):
    s = setup_people(admin, core)
    admin.put(f"/api/kb/{s['mama_kb']}/contacts", json={"contact_ids": [s["mama"]["id"]]})
    ask(admin, "Erstelle einen Brief für Mama zum Geburtstag")
    wait_indexed(admin, s["mama_kb"])
    sent = []
    bot = core.telegram

    async def fake_send(chat_id, text, markdown=True):
        sent.append(text)

    bot.send_text = fake_send
    core.db.x("UPDATE users SET telegram_chat_id = '42' WHERE id = ?", (s["user"]["id"],))
    import asyncio
    asyncio.run(bot._handle_message("42", {"text": "/wissen"}))
    assert "Mama – 2 Dokumente · zu Mama · 1 von Ægis" in sent[-1]
    asyncio.run(bot._handle_message("42", {"text": "/wissen Mama"}))
    assert "Von Ægis/Brief" in sent[-1] and "Personen: Mama" in sent[-1]
    time.sleep(0)


def test_any_contact_can_be_discussed_in_a_normal_chat(admin, core):
    """2026-11-13: Im Chat lassen sich beliebige Kontakte ansprechen."""
    from tests import social_fixtures as fx
    from tests.test_social import import_chat

    import_chat(admin, "Lukas")
    import_chat(admin, "Mama")
    message, events = ask(admin, "Wie läuft es eigentlich mit Lukas?")
    route = message["meta"]["route"]
    assert route["contacts"] == ["Lukas"] and route["focus"][0]["name"] == "Lukas"
    step = next(e for e in events if e["type"] == "step")
    assert step["name"] == "whatsapp_contact"
    assert "Lukas" in message["content"] and "Mama" not in message["content"]
    # Zwei Kontakte in einer Frage: beide Akten, sauber getrennt
    message, _ = ask(admin, "Wer meldet sich öfter, Mama oder Lukas?")
    assert sorted(message["meta"]["route"]["contacts"]) == ["Lukas", "Mama"]
    # Ohne WhatsApp-Freigabe: keine Akte
    admin.put("/api/settings", json={"social_enabled": "0"})
    message, _ = ask(admin, "Wie läuft es mit Lukas?")
    assert message["meta"]["route"]["contacts"] == []
    assert fx.ME


def test_everything_about_databases_works_in_chat(admin, core):
    """2026-11-13: jede Funktion muss auch im Chat gehen – hier: anlegen, einstellen, finden."""
    import asyncio

    from aegis.agent.tools import (ToolContext, TOOLS_BY_NAME, create_file, find_created_documents,
                                   knowledge_base_settings, tools_for)

    s = setup_people(admin, core)
    ctx = ToolContext(core=core, user=s["user"], conversation_id=admin.post("/api/conversations").json()["id"])
    created = asyncio.run(knowledge_base_settings(ctx, "Lukas", create=True, persons=["Lukas Becker", "Luki"],
                                                  contacts=["Lukas Becker"], keywords=["Umzug"]))
    assert created["angelegt"] and created["verknuepfte_kontakte"] == ["Lukas Becker"]
    changed = asyncio.run(knowledge_base_settings(ctx, "Lukas", scope="passend", auto_file=False))
    assert changed["im_chat"] == routing.SCOPE_LABELS["passend"] and changed["ablage_von_aegis"] is False
    assert "fehler" in asyncio.run(knowledge_base_settings(ctx, "Lukas", scope="quatsch"))
    route = routing.route(core, s["user"], "Was macht Luki?")
    assert "Lukas" in [u["name"] for u in route.used] and route.file_kb is None  # Ablage ausgeschaltet

    route = routing.route(core, s["user"], "Brief für Mama")
    ctx2 = ToolContext(core=core, user=s["user"], route=route, kb_ids=route.kb_ids,
                       conversation_id=ctx.conversation_id)

    async def make():
        await create_file(ctx2, "Brief Mama", "# Liebe Mama", "md")
        await core.kb.wait_idle()
        return await find_created_documents(ctx2, "brief")

    found = asyncio.run(make())
    assert found["dokumente"][0]["datenbank"] == "Mama"
    # Für Mitarbeitende gibt es das Einstellen nicht
    make_user(admin, EMPLOYEE)
    employee = core.db.one("SELECT * FROM users WHERE email = ?", (EMPLOYEE["email"],))
    names = {t.name for t in tools_for(ToolContext(core=core, user=employee))}
    assert "knowledge_base_settings" not in names and {"link_knowledge", "find_created_documents"} <= names
    assert TOOLS_BY_NAME["save_to_knowledge"].category == "Wissen"
