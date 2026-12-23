"""Christmas (aegis/weihnachten): advent calendar, gift ideas from the knowledge net, greetings over Telegram."""
from __future__ import annotations

import asyncio
import json
import re

import pytest

from aegis import dashboard, navigation, servertext
from aegis.agent.tools import TOOLS_BY_NAME, ToolContext
from aegis.db import now
from aegis.netz import store
from aegis.rag.store import CLOUD_GUARD
from aegis.weihnachten import WeihnachtenError, geschenke, gruesse, kalender
from aegis.weihnachten import telegram as wtelegram

from .conftest import EMPLOYEE, login_as, make_user
from .test_darstellung import WEB, _admin, _core
from .test_team import tg  # noqa: F401 – fixture
from .test_telegram import update


@pytest.fixture
def day(monkeypatch):
    def pin(text: str) -> None:
        monkeypatch.setenv("AEGIS_HEUTE", text)
    pin("2026-12-23")
    monkeypatch.delenv("AEGIS_WINTER", raising=False)
    return pin


def _person(core, user, name="Lukas Becker", facts=("Klettert gern in der Halle.", "Mag Krimis aus Schweden."), private=False):
    node = store.upsert(core, user["id"], name, "person", private=private, origin="chat")
    for fact in facts:
        store.add_fact(core, user["id"], node["id"], fact, private=private, origin="chat")
    return node


def _tool(core, user, conversation="", **args):
    ctx = ToolContext(core=core, user=user, conversation_id=conversation)
    return asyncio.run(TOOLS_BY_NAME["weihnachten"].handler(ctx, **args))


def _colleague(core, admin, chat="222"):
    make_user(admin, EMPLOYEE)
    core.db.x("UPDATE users SET telegram_chat_id = ? WHERE email = ?", (chat, EMPLOYEE["email"]))
    return core.db.one("SELECT * FROM users WHERE email = ?", (EMPLOYEE["email"],))


class Bot:
    def __init__(self, fail=False):
        self.running, self.sent, self.fail = True, [], fail

    def say(self, chat, text):
        return text

    async def send_text(self, chat, text, formatted=True, translate=True):
        if self.fail:
            raise RuntimeError("Forbidden: bot was blocked by the user")
        self.sent.append((str(chat), text))

    async def stop(self):
        self.running = False


@pytest.fixture
def bot(admin):
    core = _core(admin)
    core.telegram = Bot()
    core.db.x("UPDATE users SET telegram_chat_id = '111' WHERE id = ?", (_admin(core)["id"],))
    return core.telegram


# --- Advent calendar -------------------------------------------------------------------------------------------------
def test_missed_doors_can_be_opened_later(admin, day):
    state = admin.get("/api/weihnachten/kalender").json()
    assert (state["year"], state["today"], state["waiting"], state["opened"]) == (2026, 23, 23, 0)
    assert all("title" not in d for d in state["doors"])  # nothing is given away
    door = admin.post("/api/weihnachten/kalender/5").json()
    assert door["opened"] and door["ask"].startswith("Erinnere")
    refused = admin.post("/api/weihnachten/kalender/24")
    assert refused.status_code == 409 and "24. Dezember" in refused.json()["detail"]
    assert admin.post("/api/weihnachten/kalender/25").status_code == 400
    admin.post("/api/weihnachten/kalender/5")  # opening twice counts once
    assert admin.get("/api/weihnachten/kalender").json()["opened"] == 1
    day("2026-12-24")
    assert admin.post("/api/weihnachten/kalender/24").json()["extra"] == "sterne"


def test_every_year_anew_and_readable_afterwards(admin, day):
    admin.post("/api/weihnachten/kalender/1")
    day("2027-03-02")
    state = admin.get("/api/weihnachten/kalender").json()
    assert (state["year"], state["today"], state["last"], state["opened"]) == (2026, None, 24, 1)
    day("2027-12-01")
    assert admin.get("/api/weihnachten/kalender").json()["opened"] == 0
    core = _core(admin)
    assert kalender.next_door(core, _admin(core)) == 1


def test_tips_are_real_and_available(admin, day):
    core = _core(admin)
    user = _admin(core)
    assert sorted(kalender.TIPS) == list(range(1, 25))
    routes = set(re.findall(r"view === '(\w+)'", (WEB / "js" / "app.js").read_text("utf-8")))
    for tip in [*kalender.TIPS.values(), *kalender.SPARE]:
        assert tip["link"] or tip["ask"] or tip["extra"]
        if tip["link"]:
            assert tip["link"].removeprefix("#/").split("/")[0].split("?")[0] in routes, tip["link"]
    needed = {t["needs"] for t in kalender.TIPS.values() if t["needs"]}
    assert needed <= set(navigation.features(core, user))
    assert len(kalender.SPARE) >= sum(1 for t in kalender.TIPS.values() if t["needs"])


def test_tip_for_an_area_that_is_off_is_replaced(admin, day, monkeypatch):
    core = _core(admin)
    real = navigation.features
    monkeypatch.setattr(navigation, "features", lambda c, u: {**real(c, u), "osint": False})
    assert kalender.open_door(core, _admin(core), 14)["title"] not in {t["title"] for t in kalender.TIPS.values()}


def test_shows_up_in_december_only(admin, day, monkeypatch):
    core = _core(admin)
    user = _admin(core)

    def visible():
        nav = {i["id"] for i in navigation.layout(core, user)["items"]}
        return "weihnachten" in nav, "adventskalender" in {i["widget"] for i in dashboard.layout(core, user)["items"]}
    assert visible() == (True, True)
    assert dashboard.data(core, user, ["adventskalender"])["adventskalender"]["next"] == 23
    day("2027-01-01")
    assert visible() == (False, False)
    day("2026-12-23")
    monkeypatch.setenv("AEGIS_WINTER", "aus")
    assert visible() == (False, False)


# --- Gift ideas --------------------------------------------------------------------------------------------------------
def test_ideas_need_a_fact(admin):
    core = _core(admin)
    node = _person(core, _admin(core))
    made = admin.post("/api/weihnachten/geschenke/vorschlagen", json={"person": node["id"], "budget": 50}).json()
    assert made["added"] and all(i["facts"] for i in made["ideas"])
    again = admin.post("/api/weihnachten/geschenke/vorschlagen", json={"person": "Lukas"})
    assert again.status_code in (200, 422)
    titles = [i["title"] for i in admin.get("/api/weihnachten/geschenke").json()["ideas"]]
    assert len(titles) == len(set(titles))
    _person(core, _admin(core), "Nora Sand", facts=())
    empty = admin.post("/api/weihnachten/geschenke/vorschlagen", json={"person": "Nora Sand"})
    assert empty.status_code == 422 and "noch nichts" in empty.json()["detail"]
    assert admin.post("/api/weihnachten/geschenke/vorschlagen", json={"person": "Nora Sand", "hint": "liebt Tee"}).status_code == 200


def _model(monkeypatch, answer, seen, target=("mistral", "test")):
    async def ask(core, to, messages, temperature=0.1):
        seen.append((to, messages[1]["content"]))
        return answer if isinstance(answer, str) else json.dumps(answer), "Test"
    monkeypatch.setattr("aegis.osint.ai.ask", ask)
    monkeypatch.setattr("aegis.agent.runner.resolve_model", lambda *a, **k: target)


def test_answers_of_the_model_are_checked(admin, monkeypatch):
    core = _core(admin)
    user = _admin(core)
    node = _person(core, user)
    seen = []
    _model(monkeypatch, {"ideen": [
        {"idee": "Kletterschuhe", "warum": "Klettert gern.", "angaben": [1], "preis_von": 40, "preis_bis": 90},
        {"idee": "Schuhe Kletter", "warum": "Ohne Beleg", "angaben": [], "preis_von": 5, "preis_bis": 9},
        {"idee": "Uhr", "warum": "Falsche Nummer", "angaben": [99], "preis_von": 5, "preis_bis": 9},
        {"idee": "Krimi https://shop.example", "warum": "Link", "angaben": [2], "preis_von": 5, "preis_bis": 9},
        {"idee": "Reise nach Schweden", "warum": "Zu teuer", "angaben": [2], "preis_von": 900, "preis_bis": 1200},
        {"idee": "kletterschuhe", "warum": "Doppelt", "angaben": [1], "preis_von": 40, "preis_bis": 90},
        "Unsinn", {"idee": "Krimi-Abend", "warum": "Mag Krimis.", "angaben": "2", "preis_von": "x", "preis_bis": None}]}, seen)
    made = asyncio.run(geschenke.suggest(core, user, node["id"], budget=60))
    assert sorted(i["title"] for i in made["ideas"]) == ["Kletterschuhe", "Krimi-Abend"]
    assert next(i for i in made["ideas"] if i["title"] == "Kletterschuhe")["price_to"] == 60
    _model(monkeypatch, "Das kann ich nicht.", seen)
    with pytest.raises(WeihnachtenError, match="brauchbaren"):
        asyncio.run(geschenke.suggest(core, user, node["id"]))
    assert "Nicht noch einmal" in seen[-1][1] and "Kletterschuhe" in seen[-1][1]


def test_small_models_get_some_help(admin, monkeypatch):
    """Quotes that are not escaped cost one idea only, and a fact that has nothing to do with the idea is not shown with it."""
    core = _core(admin)
    user = _admin(core)
    n = store.upsert(core, user["id"], "Tilda Marquardt", "person", origin="chat")
    for text in ("Fotografiert Leuchttürme, am liebsten analog.", "Trinkt nur Kaffee."):
        store.add_fact(core, user["id"], n["id"], text, origin="chat")
    _model(monkeypatch, """{"ideen": [
        {"idee": "Filme für Leuchttürme", "warum": "Fotografiert analog (1, 2).", "angaben": [1, 2], "preis_von": 25, "preis_bis": 35},
        {"idee": "Ein "Leuchtturm"-Kalender", "warum": "Selbst gemacht.", "angaben": [1], "preis_von": 5, "preis_bis": 9},
        {"idee": "Fahrt zum Leuchtturm", "warum": "Etwas zum Fotografieren.", "angaben": [1], "preis_von": 40, "preis_bis": 60}""", [])
    found = asyncio.run(geschenke.suggest(core, user, "Tilda"))["ideas"]
    assert {i["title"] for i in found} == {"Filme für Leuchttürme", "Fahrt zum Leuchtturm"}
    assert next(i for i in found if i["title"].startswith("Filme"))["why"] == "Fotografiert analog."
    assert all(i["facts"] == ["Fotografiert Leuchttürme, am liebsten analog."] for i in found)


def test_painful_facts_never_reach_the_model(admin, monkeypatch):
    core = _core(admin)
    user = _admin(core)
    n = store.upsert(core, user["id"], "Tilda Marquardt", "person", origin="chat")
    for text in ("Lernt gerade Segeln.", "War im Herbst krank und hat viel Geld verloren.", "Arbeitet als Krankenschwester."):
        store.add_fact(core, user["id"], n["id"], text, origin="chat")
    seen = []
    _model(monkeypatch, {"ideen": [{"idee": "Segeltuchtasche", "warum": "Lernt segeln.", "angaben": [1], "preis_von": 20, "preis_bis": 40},
                                   {"idee": "Postkarte", "warum": "Ohne Druck, da sie krank war.", "angaben": [1], "preis_von": 2, "preis_bis": 5}]}, seen)
    assert [i["title"] for i in asyncio.run(geschenke.suggest(core, user, "Tilda"))["ideas"]] == ["Segeltuchtasche"]
    asyncio.run(gruesse.draft(core, user, "Tilda"))
    assert len(seen) == 2 and all("Krankenschwester" in text and "Geld" not in text for _, text in seen)


def test_private_facts_stay_with_the_local_model(admin, monkeypatch):
    core = _core(admin)
    user = _admin(core)
    node = _person(core, user)
    store.add_fact(core, user["id"], node["id"], "Plant heimlich einen Heiratsantrag.", private=True, origin="chat")
    seen = []
    answer = {"ideen": [{"idee": "Kletterschuhe", "warum": "Klettert.", "angaben": [1], "preis_von": 1, "preis_bis": 2}]}
    _model(monkeypatch, answer, seen)
    monkeypatch.setattr("aegis.rag.privacy.local_chat_model", lambda c: "")
    made = asyncio.run(geschenke.suggest(core, user, node["id"]))
    assert "Heiratsantrag" not in seen[-1][1] and made["left_out"] == 1
    monkeypatch.setattr("aegis.rag.privacy.local_chat_model", lambda c: "lokal:1")
    _model(monkeypatch, {"ideen": [{"idee": "Ringschachtel", "warum": "Passt.", "angaben": [3], "preis_von": 1, "preis_bis": 2}]}, seen)
    made = asyncio.run(geschenke.suggest(core, user, node["id"]))
    assert seen[-1][0] == ("ollama", "lokal:1") and "Heiratsantrag" in seen[-1][1]
    assert {i["title"]: i["privat"] for i in made["ideas"]} == {"Ringschachtel": True, "Kletterschuhe": False}
    token = CLOUD_GUARD.set(True)  # the chat answers over an API: neither the fact nor the idea made from it
    try:
        assert "Ringschachtel" not in json.dumps(_tool(core, user, aktion="geschenkliste"), ensure_ascii=False)
        _model(monkeypatch, {"ideen": [{"idee": "Kletterseil", "warum": "Passt.", "angaben": [1], "preis_von": 1, "preis_bis": 2}]}, seen)
        listed = json.dumps(_tool(core, user, aktion="geschenkideen", person="Lukas"), ensure_ascii=False)
    finally:
        CLOUD_GUARD.reset(token)
    assert "Kletterseil" in listed and "Heiratsantrag" not in seen[-1][1] and "Ringschachtel" not in seen[-1][1] + listed


def test_ideas_follow_the_person(admin):
    core = _core(admin)
    user = _admin(core)
    a, b = _person(core, user), _person(core, user, "Luki Bergmann")
    idea = admin.post("/api/weihnachten/geschenke", json={"person": b["id"], "title": "Stirnlampe"}).json()
    assert admin.post("/api/weihnachten/geschenke", json={"person": b["id"], "title": "stirnlampe"}).status_code == 409
    store.merge(core, user["id"], a["id"], b["id"])
    assert geschenke.ideas(core, user)[0]["node_id"] == a["id"]
    assert admin.patch(f"/api/weihnachten/geschenke/{idea['id']}", json={"status": "besorgt"}).status_code == 200
    assert admin.patch(f"/api/weihnachten/geschenke/{idea['id']}", json={"status": "weg"}).status_code == 400
    assert _tool(core, user, aktion="geschenk_status", idee="Stirnlampe", stand="verschenkt")["stand"] == "Verschenkt"
    store.forget(core, user["id"], a["id"], block=True)
    assert geschenke.ideas(core, user) == []


def test_everybody_sees_only_their_own(admin):
    core = _core(admin)
    make_user(admin, EMPLOYEE)
    employee = login_as(admin.app, EMPLOYEE)
    user = _admin(core)
    node = _person(core, user)
    idea = geschenke.add(core, user, node["id"], "Stirnlampe")
    assert employee.get("/api/weihnachten/geschenke").json() == {"people": [], "ideas": []}
    assert employee.delete(f"/api/weihnachten/geschenke/{idea['id']}").status_code == 404
    assert employee.post("/api/weihnachten/geschenke/vorschlagen", json={"person": node["id"]}).status_code == 404


# --- Greetings ---------------------------------------------------------------------------------------------------------
def test_greeting_names_the_sender_first(admin, bot):
    core = _core(admin)
    user, other = _admin(core), _colleague(core, admin)
    data = admin.get("/api/weihnachten/gruesse").json()
    assert [(r["name"], r["me"]) for r in data["recipients"]] == [(user["name"], True), (other["name"], False)] and data["bot"] == "da"
    draft = admin.post("/api/weihnachten/gruesse/entwurf", json={"name": other["name"]}).json()
    assert draft["recipient"] == other["id"] and not bot.sent  # a draft goes nowhere
    sent = admin.post("/api/weihnachten/gruesse", json={"recipient": other["id"], "text": "Frohes Fest, **Max**!"}).json()
    assert sent["status"] == "gesendet"
    assert bot.sent == [("222", f"Ægis überbringt einen Gruß von {user['name']}:\n\nFrohes Fest, **Max**!")]


def test_own_chat_gets_it_ready_to_forward(admin, bot):
    core = _core(admin)
    admin.post("/api/weihnachten/gruesse", json={"recipient": _admin(core)["id"], "name": "Oma", "text": "Liebe Oma"})
    assert [text for _, text in bot.sent][-1] == "Liebe Oma" and "für Oma" in bot.sent[0][1]
    kept = admin.post("/api/weihnachten/gruesse", json={"recipient": _admin(core)["id"], "text": "Frohe Weihnachten"}, headers={"X-Aegis-Lang": "en"}).json()
    assert kept["content"] == "Frohe Weihnachten"  # the user's words, although the catalog knows the sentence


def test_only_connected_accounts_and_limits(admin, bot, monkeypatch):
    core = _core(admin)
    user, other = _admin(core), _colleague(core, admin, chat="")
    post = lambda **kw: admin.post("/api/weihnachten/gruesse", json={"recipient": user["id"], "text": "Hallo", **kw})  # noqa: E731
    assert post(recipient=other["id"]).status_code == 409
    assert post(text="  ").status_code == 400 and post(text="x" * 1501).status_code == 400
    assert post(at=now() - 7200).status_code == 400 and post(at=now() + 3 * 366 * 86400).status_code == 400
    monkeypatch.setattr(gruesse, "PER_DAY", 1)
    assert post().status_code == 200 and post().status_code == 429
    bot.running = False
    assert post().status_code == 409


def test_planned_greeting_waits_and_goes_out_once(admin, bot):
    core = _core(admin)
    user, other = _admin(core), _colleague(core, admin)
    planned = asyncio.run(gruesse.send(core, user, other["id"], "Guten Morgen", at=now() + 3600))
    assert planned["status"] == "geplant" and asyncio.run(gruesse.run_due(core)) == 0 and not bot.sent
    core.db.x("UPDATE greetings SET send_at = ?", (now() - 5,))

    async def twice():
        return await asyncio.gather(gruesse.run_due(core), gruesse.run_due(core))
    assert sum(asyncio.run(twice())) == 1 and len(bot.sent) == 1
    assert gruesse.get(core, user, planned["id"])["status"] == "gesendet"


def test_called_off_missed_and_interrupted(admin, bot):
    core = _core(admin)
    user = _admin(core)
    ids = [asyncio.run(gruesse.send(core, user, user["id"], f"Gruß {i}", at=now() + 3600))["id"] for i in range(3)]
    assert admin.delete(f"/api/weihnachten/gruesse/{ids[0]}").status_code == 200
    core.db.x("UPDATE greetings SET send_at = ?", (now() - 5,))
    core.db.x("UPDATE greetings SET send_at = ? WHERE id = ?", (now() - 2 * 86400, ids[1]))
    core.db.x("UPDATE greetings SET status = 'sendet', updated_at = ? WHERE id = ?", (now() - 3600, ids[2]))
    assert asyncio.run(gruesse.run_due(core)) == 0 and not bot.sent
    assert [gruesse.get(core, user, i)["status"] for i in ids] == ["gestoppt", "verpasst", "fehler"]


def test_blocked_bot_is_reported(admin, bot):
    bot.fail = True
    core = _core(admin)
    sent = admin.post("/api/weihnachten/gruesse", json={"recipient": _admin(core)["id"], "text": "Hallo"}).json()
    assert sent["status"] == "fehler" and "nicht angenommen" in sent["error"]


def test_coupled_computer_leaves_it_to_the_server(admin, bot, monkeypatch):
    core = _core(admin)
    monkeypatch.setattr(core.sync, "is_client", lambda: True)
    user = _admin(core)
    assert asyncio.run(gruesse.send(core, user, user["id"], "Hallo"))["status"] == "geplant"
    assert asyncio.run(gruesse.run_due(core)) == 0 and not bot.sent
    from aegis.sync import EXCLUDED_TABLES
    assert not {"advent_doors", "gift_ideas", "greetings"} & EXCLUDED_TABLES


def test_chat_sends_only_after_a_yes(admin, bot):
    core = _core(admin)
    user, other = _admin(core), _colleague(core, admin)
    conv = admin.post("/api/conversations", json={}).json()["id"]
    say = lambda text: core.db.x("INSERT INTO messages(conversation_id, role, content, meta, created_at) VALUES(?,'user',?,'{}',?)", (conv, text, now()))  # noqa: E731
    args = {"aktion": "gruss_senden", "person": other["name"], "text": "Frohes Fest"}
    say("Schick Max einen Gruß")
    first = _tool(core, user, conv, **args, bestaetigung=True)
    assert not bot.sent and other["name"] in json.dumps(first, ensure_ascii=False)
    say("ja")
    assert _tool(core, user, conv, **{**args, "text": "Etwas ganz anderes"}, bestaetigung=True) != {"stand": "gesendet"} and not bot.sent
    assert _tool(core, user, conv, **args, bestaetigung=True)["stand"] == "gesendet" and len(bot.sent) == 1


# --- Telegram ----------------------------------------------------------------------------------------------------------
def test_telegram_commands(admin, bot, day):
    core = _core(admin)
    user, other = _admin(core), _colleague(core, admin)
    _person(core, user)
    run = lambda text: asyncio.run(wtelegram.answer(core, user, text))  # noqa: E731
    assert run("")[0].startswith("Türchen 23") and run("")[0].startswith("Türchen 1\n")
    assert "erst am 24. Dezember" in run("24")[0] and run("tür 5")[0].startswith("Türchen 5")
    gifts = run("geschenk Lukas 50 €")[0]
    assert "Geschenkideen für Lukas Becker" in gifts and "€" in gifts
    assert "Entwurf" in run("senden")[0]  # nothing there yet
    assert len(run("gruß Lukas")) == 2 and "Weiterleiten" in run("gruß Lukas")[0]
    head, text = run(f"gruß {other['name']}: bis bald")
    assert "/weihnachten senden" in head and "bis bald" in text and not bot.sent
    assert "angekommen" in run("senden")[0] and bot.sent[-1][0] == "222"
    assert "Entwurf" in run("senden")[0] and len(bot.sent) == 1  # one draft, one greeting
    assert "/weihnachten geschenk" in run("quatsch")[0]


def test_telegram_message(tg, day):  # noqa: F811
    core, fake = tg

    async def scenario():
        await core.telegram.start(poll=False)
        for text in ("/weihnachten 3", "/advent"):
            await core.telegram.handle_update(update(text))

    asyncio.run(scenario())
    assert fake.texts[-2].startswith("Türchen 3\n") and fake.texts[-1].startswith("Türchen 23\n")


def test_english(admin, day):
    core = _core(admin)
    user = _admin(core)
    for tip in [*kalender.TIPS.values(), *kalender.SPARE]:
        for text in filter(None, (tip["title"], tip["text"], tip["ask"])):
            assert servertext.translate(text, "en") != text, text
    said = [asyncio.run(wtelegram.answer(core, user, text))[0] for text in ("5", "24", "geschenk", "geschenk Niemand", "gruß", "senden", "quatsch")]
    for text in said:
        assert not re.search(r"\b(Türchen|Geschenk|Gruß|steht|Beispiel|kein|schreiben)\b", servertext.translate_message(text, "en")), text
    door = admin.post("/api/weihnachten/kalender/5", headers={"X-Aegis-Lang": "en"}).json()
    assert "Remind" in door["ask"]
