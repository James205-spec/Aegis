"""WhatsApp-Agent: Export lesen, importieren, auswerten, Einschätzung, Entwürfe, Löschen, Rechte."""
from __future__ import annotations

import asyncio
import json
import time

import httpx
import pytest

from aegis.social import ai, parser, stats, store, style
from aegis.social import text as tx
from tests import social_fixtures as fx
from tests.conftest import EMPLOYEE, login_as, make_user


class FakeMistral:
    """Voxtral und Chat-Modell für den WhatsApp-Agenten – zählt, was hinausgeht."""

    def __init__(self) -> None:
        self.requests: list[str] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(f"{request.url.host}{request.url.path}")
        if request.url.path.endswith("/audio/transcriptions"):
            text = fx.transcript_for(request.content) or "unverständlich"
            return httpx.Response(200, json={"text": text, "model": "voxtral-mini-latest", "language": "de"})
        if request.url.path.endswith("/chat/completions"):
            body = json.loads(request.content)
            answer = fx.llm_answer(body) or "Verstanden."
            chunk = {"choices": [{"index": 0, "delta": {"content": answer}}]}
            return httpx.Response(200, content=f"data: {json.dumps(chunk)}\n\ndata: [DONE]\n\n".encode(),
                                  headers={"Content-Type": "text/event-stream"})
        return httpx.Response(404, json={"error": "nicht nachgestellt"})


@pytest.fixture
def wa(admin, core):
    fake = FakeMistral()
    core.http_transport = httpx.MockTransport(fake)
    admin.put("/api/settings", json={"mistral_api_key": "test-key", "social_ai_model": "mistral:mistral-large-latest",
                                     "social_vision_model": "mistral:mistral-medium-latest"})
    admin.fake = fake
    return admin


def upload(client, name: str, data: bytes) -> dict:
    response = client.post("/api/whatsapp/import", files={"file": (name, data)})
    assert response.status_code == 200, response.text
    return response.json()


def import_chat(client, key: str, wait: bool = True) -> dict:
    make, relation = fx.EXPORTS[key]
    name, data = make()
    preview = upload(client, name, data)
    body = {"me_name": fx.ME, "relation": relation or "sonstige"}
    response = client.post(f"/api/whatsapp/import/{preview['token']}", json=body)
    assert response.status_code == 200, response.text
    chat = response.json()
    if wait:
        deadline = time.time() + 10
        while time.time() < deadline:
            chat = client.get(f"/api/whatsapp/chats/{chat['id']}").json()
            if chat["media"].get("state") in ("fertig", "teilweise", "fehler"):
                break
            time.sleep(0.05)
    return chat


def import_all(client) -> dict[str, dict]:
    return {key: import_chat(client, key) for key in fx.EXPORTS}


def contact_by_name(client, name: str) -> dict:
    return next(c for c in client.get("/api/whatsapp/contacts").json() if c["name"] == name)


# --- Export lesen -------------------------------------------------------------------------
def test_reads_iphone_export_with_media_multiline_deleted_and_edited():
    name, data = fx.mama_export()
    chat = parser.parse_export(name, data, {"audio": 10, "bild": 10})
    assert chat.title == "Mama" and chat.platform == "ios" and not chat.is_group
    assert chat.participants[:2] in (["Mama", "Robin"], ["Robin", "Mama"])
    assert chat.messages[0].system, "Verschlüsselungshinweis ist ein Systemhinweis"
    kinds = {m.kind for m in chat.messages}
    assert {"text", "audio", "bild", "geloescht"} <= kinds
    audio = [m for m in chat.messages if m.kind == "audio"]
    assert [m.media for m in audio] == ["00000101-AUDIO-1.opus", "00000102-AUDIO-2.opus"]
    assert set(chat.media) == {"00000101-AUDIO-1.opus", "00000102-AUDIO-2.opus", "00000103-PHOTO-ostsee.jpg"}
    multi = next(m for m in chat.messages if "Prüfung am 3.12." in m.text)
    assert multi.text.endswith("Drück dir die Daumen!"), "mehrzeilige Nachricht bleibt zusammen"
    edited = next(m for m in chat.messages if m.text.startswith("danke!! bin aufgeregt"))
    assert edited.edited and "bearbeitet" not in edited.text
    omitted = [m for m in chat.messages if m.kind == "bild" and not m.media]
    assert omitted, "„Bild weggelassen“ zählt als Bild ohne Datei"


def test_reads_android_export_and_titles():
    name, data = fx.lukas_export()
    chat = parser.parse_export(name, data)
    assert chat.platform == "android" and chat.title == "Lukas"
    assert all(m.sender in ("Lukas", "Robin") for m in chat.messages if not m.system)
    assert parser.title_from_filename("WhatsApp-Chat mit Oma Hilde (1).zip") == "Oma Hilde"
    assert parser.title_from_filename("WhatsApp Chat with Ben.txt") == "Ben"
    assert parser.title_from_filename("_chat.txt") == ""


def test_reads_us_format_with_am_pm_and_android_attachments():
    raw = ("11/13/25, 9:05 PM - Ben: <Media omitted>\n"
           "11/13/25, 9:06 PM - Robin: PTT-20251113-WA0001.opus (file attached)\n"
           "11/13/25, 9:07 PM - Ben: see you at 8\nok?\n"
           "11/14/25, 7:00 AM - Ben: This message was deleted\n")
    chat = parser.parse_text(raw, "Ben")
    kinds = [m.kind for m in chat.messages]
    assert kinds == ["medien", "audio", "text", "geloescht"]
    assert chat.messages[1].media == "PTT-20251113-WA0001.opus"
    assert chat.messages[2].text == "see you at 8\nok?"
    hour = stats._utc(chat.messages[0].ts).hour
    assert hour == 21, "PM wird zu 21 Uhr"
    assert stats._utc(chat.messages[3].ts).day == 14, "Monat zuerst im US-Format"


def test_rejects_non_exports_and_zip_without_chat():
    with pytest.raises(parser.ExportError, match="WhatsApp-Export"):
        parser.parse_text("Einkaufsliste\nMilch\nBrot", "x")
    import io
    import zipfile

    out = io.BytesIO()
    with zipfile.ZipFile(out, "w") as archive:
        archive.writestr("foto.jpg", b"123")
    with pytest.raises(parser.ExportError, match="Chat-Datei"):
        parser.parse_export("export.zip", out.getvalue())


def test_group_detection():
    name, data = fx.family_export()
    chat = parser.parse_export(name, data)
    assert chat.is_group and chat.title == "Familie ❤️"
    assert set(chat.participants) == {"Mama", "Papa", "Robin"}


def test_text_helpers():
    assert tx.emojis("haha 😂😂 👍🏽") == ["😂", "😂", "👍"]
    assert "haha" in tx.laughs("hahaha nee") or "hahaha+" in tx.laughs("hahaha nee")
    assert tx.abbreviations("vllt morgen, kp") == ["vllt", "kp"]
    assert tx.human_duration(45) == "45 Sek." and tx.human_duration(600) == "10 Min."
    assert ai._sensitive("Sie war beim Arzt, alles krank") and not ai._sensitive("auf der Terrasse grillen")


# --- Import über die Oberfläche --------------------------------------------------------------
def test_import_preview_commit_and_media(wa, core):
    name, data = fx.mama_export()
    preview = upload(wa, name, data)
    assert preview["title"] == "Mama" and not preview["group"]
    assert {p["name"] for p in preview["participants"]} == {"Mama", "Robin"}
    assert preview["media_files"] == {"audio": 2, "video": 0, "bild": 1}
    assert preview["kinds"]["geloescht"] == 1
    bad = wa.post(f"/api/whatsapp/import/{preview['token']}", json={"me_name": "Niemand"})
    assert bad.status_code == 422
    chat = wa.post(f"/api/whatsapp/import/{preview['token']}", json={"me_name": "Robin", "relation": "familie"}).json()
    assert chat["kind"] == "einzel" and chat["message_count"] > 300
    deadline = time.time() + 10
    while wa.get(f"/api/whatsapp/chats/{chat['id']}").json()["media"]["state"] not in ("fertig", "teilweise"):
        assert time.time() < deadline
        time.sleep(0.05)
    state = wa.get(f"/api/whatsapp/chats/{chat['id']}").json()["media"]
    assert state["done"] == {"audio": 2, "video": 0, "bild": 1} and state["state"] == "fertig", state
    rows = core.db.q("SELECT kind, transcript, vision, is_me FROM social_messages WHERE chat_id = ? AND media_name != ''",
                     (chat["id"],))
    transcripts = {r["transcript"] for r in rows if r["kind"] == "audio"}
    assert fx.TRANSCRIPTS["AUDIO-1"] in transcripts and fx.TRANSCRIPTS["AUDIO-2"] in transcripts
    photo = next(r for r in rows if r["kind"] == "bild")
    assert json.loads(photo["vision"])["anlass"] == "Urlaub"
    contact = contact_by_name(wa, "Mama")
    assert contact["relation"] == "familie" and "Mama" in contact["aliases"]
    detail = wa.get(f"/api/whatsapp/contacts/{contact['id']}").json()
    assert detail["gallery"] and detail["gallery"][0]["preview"]
    image = wa.get(f"/api/whatsapp/media/{detail['gallery'][0]['id']}")
    assert image.status_code == 200 and image.headers["content-type"] == "image/jpeg"
    assert any("Kuchen mit" in v["text"] for v in detail["voice_notes"])
    # Was hinausging: zwei Aufnahmen an Voxtral, ein Bild an das Bildmodell – sonst nichts
    assert wa.fake.requests.count("api.mistral.ai/v1/audio/transcriptions") == 2
    assert wa.fake.requests.count("api.mistral.ai/v1/chat/completions") == 1


def test_reimport_merges_without_duplicates(wa):
    first = import_chat(wa, "Lukas")
    again = import_chat(wa, "Lukas")
    assert again["id"] == first["id"] and again["media"]["merged"] and again["media"]["added"] == 0
    assert len(wa.get("/api/whatsapp/contacts").json()) == 1


def test_wrong_file_types(wa):
    assert wa.post("/api/whatsapp/import", files={"file": ("bild.jpg", b"123")}).status_code == 415
    response = wa.post("/api/whatsapp/import", files={"file": ("notiz.txt", b"nur ein Text")})
    assert response.status_code == 422 and "WhatsApp-Export" in response.json()["detail"]


def test_media_skipped_without_voxtral_key(admin, core):
    core.http_transport = httpx.MockTransport(FakeMistral())
    chat = import_chat(admin, "Mama")
    assert chat["media"]["state"] in ("teilweise", "fertig")
    assert any("API-Key" in e or "Bildmodell" in e for e in chat["media"]["errors"]), chat["media"]


# --- Auswertung ------------------------------------------------------------------------------
def test_dashboard_rhythm_hints_and_score(wa):
    import_all(wa)
    data = wa.get("/api/whatsapp/dashboard").json()
    people = {p["contact"]["name"]: p for p in data["people"]}
    assert set(people) == {"Mama", "Lukas", "Oma Hilde", "Sophie"}, "Gruppen sind kein Kontakt"
    assert people["Oma Hilde"]["status"]["key"] == "ueberfaellig"
    assert people["Lukas"]["status"]["key"] == "faellig"
    assert people["Sophie"]["status"]["key"] == "rhythmus" and people["Mama"]["status"]["key"] == "rhythmus"
    assert people["Lukas"]["initiated_me_90"] >= 90
    titles = [h["title"] for h in data["hints"]]
    assert "Bei Oma Hilde mal wieder melden" in titles
    assert "Meist melden Sie sich zuerst bei Lukas" in titles
    assert 0 < data["score"] < 100
    keys = {c["key"] for c in data["charts"]}
    assert {"wochen", "anteile", "rangliste", "initiative"} <= keys
    assert all(c["svg"].startswith("<svg") for c in data["charts"])
    assert len(data["heatmap"]) == 7 and len(data["heatmap"][0]) == 24


def test_my_profile_and_writing_style(wa):
    import_all(wa)
    data = wa.get("/api/whatsapp/me").json()
    feat = data["style"]
    assert feat["enough"] and feat["lowercase_share"] >= 80
    assert feat["endings"].get("punkt", 0) <= 10
    assert any(l in ("haha", "hahaha+") for l, _ in feat["laughs"])
    assert "vllt" in [a for a, _ in feat["abbreviations"]]
    assert "hey" in [g for g, _ in feat["greetings"]]
    rules = " ".join(data["rules"])
    assert "fast immer klein" in rules and "selten einen Punkt" in rules and "„haha“" in rules
    st = data["stats"]
    assert st["messages"] > 500 and {r["key"] for r in st["relations"]} == {"familie", "freunde", "partner"}
    assert st["chronotype"] and len(st["charts"]) >= 4


def test_contact_stats_and_ai_assessment_is_verified(wa):
    import_all(wa)
    mama = contact_by_name(wa, "Mama")
    detail = wa.get(f"/api/whatsapp/contacts/{mama['id']}").json()
    pair = detail["stats"]
    assert pair["reply_them"] < pair["reply_me"], "Mama antwortet schneller als Robin"
    assert {d["key"] for d in pair["dimensions"]} >= {"reaktionsfreude", "ausfuehrlichkeit"}
    assert detail["group_messages"] > 0, "Mamas Nachrichten in der Familiengruppe gehören zu ihr"
    result = wa.post(f"/api/whatsapp/contacts/{mama['id']}/analyze").json()
    assert result["ton"]["label"] == "herzlich-fürsorglich"
    assert len(result["dimensionen"]) == 6
    points = [d["punkt"] for d in result["dynamik"]]
    assert "Erfundene Aussage ohne echten Beleg" not in points, "Zitat steht nicht im Chat"
    assert "Arzttermine" not in [t["thema"] for t in result["themen"]], "Gesundheit wird nie abgeleitet"
    assert result["verworfen"] == {"ohne_beleg": 1, "sensibel": 1}
    assert any("Kuchen" in f["punkt"] for f in result["offene_faeden"])
    assert "keine Diagnose" in result["note"]
    stored = wa.get(f"/api/whatsapp/contacts/{mama['id']}").json()
    assert stored["analysis"]["kurzbild"].startswith("Mama schreibt herzlich")


def test_self_assessment_drops_invented_phrases(wa):
    import_all(wa)
    result = wa.post("/api/whatsapp/me/analyze").json()
    assert result["typ"]["label"] == "der lockere Kümmerer"
    phrases = result["schreibstil"]["typische_formulierungen"]
    assert "ich meld mich später" in phrases and "erfunden und nie geschrieben" not in phrases
    assert wa.get("/api/whatsapp/me").json()["analysis"]["typ"]["label"] == "der lockere Kümmerer"


def test_ai_needs_a_model(admin):
    import_chat(admin, "Lukas")
    lukas = contact_by_name(admin, "Lukas")
    response = admin.post(f"/api/whatsapp/contacts/{lukas['id']}/analyze")
    assert response.status_code == 422 and "Sprachmodell" in response.json()["detail"]


def test_style_match_prefers_own_style():
    rows = [{"id": i, "chat_id": "c", "ts": 1_700_000_000 + i * 60, "is_me": 1, "kind": "text", "text": t,
             "chat_kind": "einzel", "contact_id": "k", "relation": "freunde"}
            for i, t in enumerate(fx.ME_LINES * 3)]
    feat = style.features(rows)
    casual = style.match("haha ja klar bin dabei 👍", feat)["score"]
    formal = style.match("Sehr geehrte Damen und Herren, hiermit bestätige ich den Termin am Samstag. Mit freundlichen "
                         "Grüßen.", feat)["score"]
    assert casual > formal


# --- Entwürfe --------------------------------------------------------------------------------
def test_drafts_need_explicit_approval_and_never_send(wa):
    import_all(wa)
    mama = contact_by_name(wa, "Mama")
    wa.patch(f"/api/whatsapp/contacts/{mama['id']}", json={"phone": "+49 170 1234567"})
    before = list(wa.fake.requests)
    draft = wa.post(f"/api/whatsapp/contacts/{mama['id']}/drafts", json={"instruction": "sag für Sonntag zu"}).json()
    assert draft["status"] == "entwurf" and len(draft["variants"]) == 3 and draft["wa_link"] == ""
    scores = {v["ton"]: v["match"]["score"] for v in draft["variants"]}
    assert scores["herzlich"] > scores["ausführlich"], "förmlicher Entwurf passt schlechter zum Stil"
    new = wa.fake.requests[len(before):]
    assert new == ["api.mistral.ai/v1/chat/completions"], "nur das Sprachmodell – nichts an WhatsApp"
    approved = wa.post(f"/api/whatsapp/drafts/{draft['id']}", json={"action": "freigeben",
                                                                    "text": "hey mama, ja klar komm ich sonntag"}).json()
    assert approved["status"] == "freigegeben"
    assert approved["wa_link"].startswith("https://wa.me/491701234567?text=hey%20mama")
    other = wa.post(f"/api/whatsapp/contacts/{mama['id']}/drafts", json={}).json()
    rejected = wa.post(f"/api/whatsapp/drafts/{other['id']}", json={"action": "verwerfen"}).json()
    assert rejected["status"] == "verworfen" and rejected["wa_link"] == ""
    assert [d["status"] for d in wa.get("/api/whatsapp/drafts").json()] == ["verworfen", "freigegeben"]
    assert wa.post(f"/api/whatsapp/drafts/{draft['id']}", json={"action": "senden"}).status_code == 422


# --- Gespräch über eine Person -----------------------------------------------------------------
def test_conversation_about_a_contact_knows_the_chat(wa, core):
    from aegis.agent import runner
    from aegis.agent.tools import ToolContext, whatsapp_contact, whatsapp_search

    import_all(wa)
    mama = contact_by_name(wa, "Mama")
    conv = wa.post(f"/api/whatsapp/contacts/{mama['id']}/chat").json()
    assert conv["social_contact_id"] == mama["id"] and conv["title"] == "Über Mama"
    assert wa.post(f"/api/whatsapp/contacts/{mama['id']}/chat").json()["id"] == conv["id"], "Gespräch wird fortgesetzt"
    user = core.db.one("SELECT * FROM users WHERE id = 1")
    linked = runner.social_context(core, user, conv["id"])
    assert linked and linked[0] == mama["id"] and "Gespräch über Mama" in linked[1]
    assert "Antwortzeit (Median)" in linked[1] and "Jüngste Nachrichten" in linked[1]
    ctx = ToolContext(core=core, user=user, conversation_id=conv["id"], social_contact_id=mama["id"])
    found = asyncio.run(whatsapp_search(ctx, "Kuchen"))
    assert found["treffer"] and found["kontakt"] == "Mama"
    assert any("Kuchen" in hit["nachricht"] for hit in found["treffer"]), "auch Transkripte werden durchsucht"
    read = asyncio.run(whatsapp_contact(ctx, "oma"))
    assert read["kontakt"] == "Oma Hilde"
    listed = wa.get("/api/conversations").json()
    assert any(c["social_contact_id"] == mama["id"] for c in listed)


# --- Löschen, Rechte ---------------------------------------------------------------------------
def test_delete_contact_removes_everything(wa, core):
    import_all(wa)
    mama = contact_by_name(wa, "Mama")
    wa.post(f"/api/whatsapp/contacts/{mama['id']}/analyze")
    conv = wa.post(f"/api/whatsapp/contacts/{mama['id']}/chat").json()
    family = next(c for c in wa.get("/api/whatsapp/chats").json() if c["kind"] == "gruppe")
    in_group = core.db.val("SELECT count(*) FROM social_messages WHERE chat_id = ? AND sender = 'Mama'", (family["id"],))
    assert in_group > 0
    result = wa.delete(f"/api/whatsapp/contacts/{mama['id']}").json()
    assert result["chats"] == 1 and result["group_messages"] == in_group and result["conversations"] == 1
    assert core.db.val("SELECT count(*) FROM social_messages WHERE chat_id = ? AND sender = 'Mama'", (family["id"],)) == 0
    assert core.db.val("SELECT count(*) FROM social_media") == 0
    assert core.db.val("SELECT count(*) FROM conversations WHERE id = ?", (conv["id"],)) == 0
    assert wa.get(f"/api/whatsapp/contacts/{mama['id']}").status_code == 404
    log = core.db.one("SELECT detail FROM audit_log WHERE action = 'social_contact_deleted'")
    assert "Kuchen" not in log["detail"], "Protokoll enthält keine Chatinhalte"
    wa.delete("/api/whatsapp/all")
    assert core.db.val("SELECT count(*) FROM social_messages") == 0
    assert wa.get("/api/whatsapp/contacts").json() == []


def test_users_only_see_their_own_chats(wa):
    import_chat(wa, "Lukas")
    lukas = contact_by_name(wa, "Lukas")
    make_user(wa, EMPLOYEE)
    other = login_as(wa.app, EMPLOYEE)
    assert other.get("/api/whatsapp/contacts").json() == []
    assert other.get(f"/api/whatsapp/contacts/{lukas['id']}").status_code == 404
    assert other.delete(f"/api/whatsapp/contacts/{lukas['id']}").status_code == 404
    assert other.get("/api/whatsapp/search", params={"q": "läuft"}).json() == []
    wa.put("/api/settings", json={"social_roles": "admin"})
    assert other.get("/api/whatsapp/dashboard").status_code == 403
    assert other.get("/api/auth/status").json()["features"]["whatsapp"] is False
    assert wa.get("/api/auth/status").json()["features"]["whatsapp"] is True


def test_contact_settings_validation(wa):
    import_chat(wa, "Lukas")
    lukas = contact_by_name(wa, "Lukas")
    assert wa.patch(f"/api/whatsapp/contacts/{lukas['id']}", json={"target_days": 500}).status_code == 422
    assert wa.patch(f"/api/whatsapp/contacts/{lukas['id']}", json={"phone": "abc12"}).status_code == 422
    updated = wa.patch(f"/api/whatsapp/contacts/{lukas['id']}", json={"target_days": 7, "relation": "familie",
                                                                       "relation_note": "Cousin"}).json()
    assert updated["target"] == 7 and updated["relation_label"] == "Familie"


def test_reports_are_pdfs(wa):
    import_all(wa)
    mama = contact_by_name(wa, "Mama")
    wa.post(f"/api/whatsapp/contacts/{mama['id']}/analyze")
    wa.post("/api/whatsapp/me/analyze")
    for path in ("/api/whatsapp/me/report", f"/api/whatsapp/contacts/{mama['id']}/report"):
        info = wa.post(path).json()
        data = wa.get(info["url"]).content
        assert data.startswith(b"%PDF") and len(data) > 20_000, path


# --- Telegram: gleicher Funktionsumfang ------------------------------------------------------
def test_telegram_import_overview_profile_and_contact(config):
    """/whatsapp mit Export als Datei importiert (inkl. Sprachnachrichten), /whatsapp zeigt die Bilanz,
    /whatsapp ich das Profil, /kontakt öffnet das Gespräch über eine Person."""
    from aegis.security import hash_password
    from aegis.db import now as db_now
    from tests.conftest import standalone_core
    from tests.test_telegram import FakeTelegram, update

    tg = FakeTelegram()
    mistral = FakeMistral()

    def route(request: httpx.Request) -> httpx.Response:
        return mistral(request) if request.url.host == "api.mistral.ai" else tg(request)

    core = standalone_core(config, httpx.MockTransport(route))
    try:
        core.db.x("INSERT INTO users(email, name, password_hash, role, created_at, telegram_chat_id) VALUES(?,?,?,?,?,?)",
                  ("robin@firma.de", "Robin Falk", hash_password("Sehr-Geheim-2026"), "admin", db_now(), "111"))
        for key, value in {"telegram_bot_token": "TEST-TOKEN", "telegram_enabled": "1", "llm_provider": "demo",
                           "embed_provider": "lokal", "embed_model": "hash-384", "mistral_api_key": "test-key",
                           "public_base_url": "https://aegis.example",
                           "social_ai_model": "mistral:mistral-large-latest",
                           "social_vision_model": "mistral:mistral-medium-latest"}.items():
            core.set(key, value)
        for key in ("Mama", "Lukas"):
            name, data = fx.EXPORTS[key][0]()
            tg.files[key] = data

        async def scenario():
            await core.telegram.start(poll=False)
            await core.telegram.handle_update(update("/whatsapp"))
            await core.telegram.handle_update(update("/whatsapp familie", document={"file_id": "Mama", "file_name": "WhatsApp Chat - Mama.zip"}))
            await core.telegram.handle_update(update("/whatsapp freunde", document={"file_id": "Lukas", "file_name": "WhatsApp Chat mit Lukas.txt"}))
            await core.telegram.handle_update(update("/whatsapp"))
            await core.telegram.handle_update(update("/whatsapp ich"))
            await core.telegram.handle_update(update("/kontakt Mama"))
            await core.telegram.handle_update(update("Was ist ihr wichtig?"))

        asyncio.run(scenario())
        texts = tg.texts
        assert "Noch keine WhatsApp-Chats importiert" in texts[0]
        assert any("„Mama“ (Familie): " in t and "Sie sind „Robin“" in t for t in texts), texts
        assert any("2 Sprachnachrichten transkribiert" in t and "1 Bilder beschrieben" in t for t in texts), texts
        assert any("„Lukas“ (Freunde)" in t for t in texts)
        bilanz = next(t for t in texts if t.startswith("Ihre Kontakt-Bilanz"))
        assert "Bei Lukas mal wieder melden" in bilanz and "/#/whatsapp" in bilanz
        profil = next(t for t in texts if t.startswith("Ihr Kommunikationsprofil"))
        assert "Schreibt fast immer klein" in profil
        assert any(t.startswith("Gespräch über Mama geöffnet") for t in texts)
        user = core.db.one("SELECT * FROM users WHERE email = 'robin@firma.de'")
        conv = core.db.one("SELECT * FROM conversations WHERE user_id = ? AND channel = 'telegram' ORDER BY updated_at DESC",
                           (user["id"],))
        assert conv["social_contact_id"], "Folgefragen gehen in das Gespräch über Mama"
        last = core.db.one("SELECT * FROM messages WHERE conversation_id = ? AND role = 'assistant' ORDER BY id DESC",
                           (conv["id"],))
        assert "Mama" in last["content"] and "Diagnose" in last["content"]
        voice = core.db.val("SELECT count(*) FROM social_messages m JOIN social_chats c ON c.id = m.chat_id "
                            "WHERE c.user_id = ? AND m.transcript != ''", (user["id"],))
        assert voice == 2
    finally:
        core.close()


def test_equal_hints_put_the_longest_overdue_first():
    """Gleich gewichtete „mal wieder melden“-Hinweise: wer gemessen am eigenen Ziel länger wartet, steht oben."""
    from aegis.social import stats

    def person(name, days, target):
        return {"contact": {"id": name, "name": name, "relation": "familie", "target": target},
                "status": {"key": "ueberfaellig"}, "typical_gap": None, "days_since": days, "sessions_90": 0,
                "initiated_me_90": 50, "reply_me": None, "reply_them": None, "prev_30": 0, "last_30": 0, "days_30": 1}
    hints = stats._hints([person("Lukas", 29, 14), person("Oma Hilde", 23, 7)], [], 0)
    assert [h["name"] for h in hints] == ["Oma Hilde", "Lukas"]
    assert all("_overdue" not in h for h in hints)
