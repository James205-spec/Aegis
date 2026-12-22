"""KI-Radar: Leser, Erkennung, Takt, Mitteilungen, Rechte, Oberfläche (API), Telegram und Chat-Tool."""
from __future__ import annotations

import asyncio
import time

import httpx
import pytest

from aegis.radar import adapters, classify
from aegis.radar.catalog import DEFAULTS, KINDS
from aegis.radar.net import RadarError, RadarHttp, check_url, reset_caches

from . import radar_fixtures as fx
from .conftest import EMPLOYEE, MANAGER, login_as, make_user, standalone_core

GEMINI_LOG = "https://ai.google.dev/gemini-api/docs/changelog"
OPENAI_FEED = "https://openai.com/news/rss.xml"


@pytest.fixture
def world():
    reset_caches()
    return fx.World()


@pytest.fixture
def radar(admin, world):
    """Angemeldeter Administrator, nachgestellte Quellen, erster Durchlauf (Ausgangsstand) ist erledigt."""
    core = admin.app.state.core
    core.http_transport = httpx.MockTransport(world)
    admin.put("/api/radar/prefs", json={"delivery": "sofort"})  # these tests check the instant notifications
    asyncio.run(core.radar.tick(force=True))
    return admin


def tick(client, force: bool = True) -> dict:
    return asyncio.run(client.app.state.core.radar.tick(force=force))


def notices(client) -> list[str]:
    return [n["text"] for n in client.get("/api/notifications").json()["items"]]


def items(client, **params) -> list[dict]:
    return client.get("/api/radar/items", params=params).json()["items"]


# --- Katalog und Einordnung ------------------------------------------------------------------
def test_catalog_is_consistent():
    slugs = [d.slug for d in DEFAULTS]
    assert len(slugs) == len(set(slugs)) and len(slugs) > 70
    assert {d.kind for d in DEFAULTS} <= set(KINDS) and all(d.kind in adapters.ADAPTERS for d in DEFAULTS)
    for d in DEFAULTS:
        if d.kind in ("models", "feed", "page"):
            assert d.target.startswith("https://") and check_url(d.target)
    assert all(d.priority in ("hoch", "normal", "niedrig") for d in DEFAULTS)


def test_model_topics_and_snapshots():
    assert classify.model_topic("openai/gpt-5.5") == classify.model_topic("gpt-5.5-2026-11-01") == "m:gpt-5-5"
    assert classify.model_topic("anthropic/claude-opus-5.5") == classify.model_topic("claude-opus-5-5-20261101")
    assert classify.model_topic("mistral-large-latest") == classify.model_topic("mistralai/mistral-large-2411")
    assert classify.model_topic("gpt-5.5") != classify.model_topic("gpt-5.5-mini")
    assert classify.is_snapshot("gpt-5-2026-08-07") and not classify.is_snapshot("gpt-5-mini")
    assert classify.provider_of("x-ai/grok-9") == "xAI" and classify.provider_of("claude-demo") == "Anthropic"


@pytest.mark.parametrize("text,expected", [
    ("Introducing GPT-Demo 7, our most capable model", True),
    ("Claude Demo 5 is now available in the API", True),
    ("Mistral stellt neues Modell vor", True),
    ("Our approach to evaluations", False),
    ("A new office in Tokyo", False),
])
def test_announcement_detection(text, expected):
    assert bool(classify.ANNOUNCEMENT.search(text)) is expected


def test_press_is_never_urgent_on_its_own():
    source = {"kind": "feed", "priority": "niedrig", "provider": ""}
    entry = adapters.Entry("a", "OpenAI launches new model GPT-Demo", "https://example.org/a")
    assert classify.classify(source, entry, [], False)["priority"] == "normal"
    assert classify.classify(source, entry, ["gpt-demo"], False)["priority"] == "hoch"  # eigenes Stichwort schlägt alles


# --- Leser -----------------------------------------------------------------------------------
def test_feed_parser_reads_rss_and_atom():
    rss = fx._rss([{"id": "https://x.example/a", "title": "A &amp; B", "at": time.time() - 60, "text": "<b>Hallo</b> Welt"}])
    entry = adapters.parse_feed(rss, "https://x.example/feed")[0]
    assert (entry.title, entry.summary, entry.url) == ("A & B", "Hallo Welt", "https://x.example/a")
    assert abs(entry.published - (time.time() - 60)) < 5
    atom = fx._atom([{"id": "tag:1", "title": "v1.0", "url": "https://github.com/o/r/releases/tag/v1.0", "at": time.time(),
                      "text": "Notes"}])
    entry = adapters.parse_feed(atom, "https://github.com/o/r/releases.atom")[0]
    assert (entry.ext_id, entry.url, entry.summary) == ("tag:1", "https://github.com/o/r/releases/tag/v1.0", "Notes")
    with pytest.raises(RadarError):
        adapters.parse_feed("<html><body>Kein Feed</body></html>", "https://x.example")
    with pytest.raises(RadarError):
        adapters.parse_feed('<?xml version="1.0"?><!DOCTYPE r [<!ENTITY a "aaaa">]><rss><channel/></rss>', "https://x.example")


def test_time_parsing():
    assert adapters.parse_time("2026-11-01T10:00:00Z") == adapters.parse_time("Sun, 01 Nov 2026 10:00:00 +0000")
    assert adapters.parse_time(1762000000000) == 1762000000.0
    assert adapters.parse_time("gestern") is None and adapters.parse_time(0) is None


def test_network_guard_blocks_internal_addresses():
    for url in ("http://127.0.0.1/x", "http://10.0.0.5/feed", "http://[::1]/", "http://localhost/feed",
                "http://raspberrypi.local/", "ftp://example.org/", "https://user:pw@example.org/"):
        with pytest.raises(RadarError):
            check_url(url)
    assert check_url("https://openai.com/news/rss.xml") == "openai.com"

    async def run():
        def handler(request):
            if request.url.host == "start.example":
                return httpx.Response(302, headers={"location": "http://169.254.169.254/latest/meta-data"})
            return httpx.Response(200, text="geheim")

        async with RadarHttp(httpx.MockTransport(handler)) as http:
            with pytest.raises(RadarError, match="internen Netzen"):
                await http.get("https://start.example/feed")

    asyncio.run(run())


def test_keys_are_not_forwarded_to_other_hosts():
    seen = {}

    def handler(request):
        if request.url.host == "api.example":
            return httpx.Response(302, headers={"location": "https://evil.example/x"})
        seen.update(request.headers)
        return httpx.Response(200, text="ok")

    async def run():
        async with RadarHttp(httpx.MockTransport(handler)) as http:
            await http.get("https://api.example/models", headers={"Authorization": "Bearer geheim"})

    asyncio.run(run())
    assert "authorization" not in seen


# --- Ausgangsstand und neue Funde -----------------------------------------------------------------
def test_first_run_is_silent_baseline(radar, world):
    assert notices(radar) == []  # der erste Durchlauf meldet nichts
    meta = radar.get("/api/radar/meta").json()
    assert meta["allowed"] and meta["can_manage"] and meta["notify"] == "wichtig" and meta["new"] == 0
    rows = items(radar)
    titles = [r["title"] for r in rows]
    assert "google/gemini-demo-3-pro" in titles and all(r["baseline"] and not r["new"] for r in rows)
    assert titles.count("mistralai/mistral-demo-large") == 1  # „:free“ ist kein eigenes Modell
    assert "spam-farm/free-coins" not in titles and "Why sourdough needs patience" not in titles
    assert any(r["title"].startswith("Show HN") for r in rows)
    # Neueste zuerst, nach Veröffentlichung
    assert [r["at"] for r in rows] == sorted((r["at"] for r in rows), reverse=True)
    models = radar.get("/api/radar/items").json()["models"]
    assert [m["title"] for m in models][:2] == ["google/gemini-demo-3-pro", "mistralai/Voxtral-Demo-Mini"]


def test_new_model_is_announced_once(radar, world, core):
    world.new_model("openai/gpt-demo-7", "OpenAI: GPT Demo 7")
    assert tick(radar)["new"] == 1
    assert notices(radar) == ["🆕 Neues Modell: openai/gpt-demo-7 – gesehen bei OpenRouter (alle Anbieter)"]
    link = radar.get("/api/notifications").json()["items"][0]["link"]
    first = items(radar, kind="modell")[0]
    assert link == f"#/radar?eintrag={first['id']}" and first["new"] and first["priority"] == "hoch" and first["first"]
    assert first["provider"] == "OpenAI" and radar.get("/api/radar/meta").json()["new"] == 1

    # Dasselbe Modell erscheint danach auch in der OpenAI-API: gespeichert, aber keine zweite Mitteilung
    radar.put("/api/settings", json={"openai_api_key": fx.OPENAI_KEY})
    tick(radar)  # Ausgangsstand der OpenAI-Liste
    world.openai.insert(0, {"id": "gpt-demo-7", "created": time.time()})
    world.openai.insert(0, {"id": "gpt-demo-7-2026-11-12", "created": time.time()})
    assert tick(radar)["new"] == 2
    assert len(notices(radar)) == 1
    rows = {r["title"]: r for r in items(radar, kind="modell")}
    assert not rows["gpt-demo-7"]["first"] and "OpenRouter (alle Anbieter)" in rows["gpt-demo-7"]["also"]
    assert rows["gpt-demo-7-2026-11-12"]["priority"] == "normal"  # nur ein datierter Schnappschuss
    assert rows["gpt-demo-7-2026-11-12"]["meta"]["why"].startswith("Schnappschuss")
    assert "OpenAI-API" in rows["openai/gpt-demo-7"]["also"]
    # Unter „Neue Modelle“ steht es einmal
    assert [m["title"] for m in radar.get("/api/radar/items").json()["models"]].count("openai/gpt-demo-7") == 1

    radar.post("/api/radar/seen")
    assert radar.get("/api/radar/meta").json()["new"] == 0 and not items(radar)[0]["new"]


def test_announcement_in_blog_is_urgent_and_summarised(radar, world, core, monkeypatch):
    from aegis.llm import base

    class Fake(base.Provider):
        configured = True

        async def chat(self, model, messages, tools=None, on_delta=None, temperature=0.3):
            assert "Introducing GPT Demo 7" in messages[0]["content"]
            return base.ChatResult(text="„OpenAI stellt GPT Demo 7 mit größerem Kontextfenster vor.“")

    monkeypatch.setattr("aegis.llm.get_provider", lambda core, provider: Fake())
    radar.put("/api/settings", json={"llm_provider": "mistral"})
    world.post_feed(OPENAI_FEED, "Introducing GPT Demo 7", "Our most capable model with a larger context window.")
    world.post_feed("https://the-decoder.com/feed/", "OpenAI launches new model GPT Demo 7", "Report.")
    world.post_feed("https://deepmind.google/blog/rss.xml", "Demo: A podcast about science")
    assert tick(radar)["new"] == 3
    assert notices(radar) == ["📣 OpenAI News: Introducing GPT Demo 7 – OpenAI stellt GPT Demo 7 mit größerem "
                              "Kontextfenster vor."]
    rows = {r["title"]: r for r in items(radar, kind="beitrag")}
    assert rows["Introducing GPT Demo 7"]["priority"] == "hoch" and rows["Introducing GPT Demo 7"]["meta"]["kurz"]
    assert rows["OpenAI launches new model GPT Demo 7"]["priority"] == "normal"  # Presse wird nie von allein dringend
    assert rows["Demo: A podcast about science"]["priority"] == "normal"
    assert [r["title"] for r in items(radar, wichtig=True) if not r["baseline"]] == ["Introducing GPT Demo 7"]
    assert items(radar, q="podcast")[0]["title"] == "Demo: A podcast about science"


def test_notify_levels_keywords_and_mute(radar, world, core):
    make_user(radar, EMPLOYEE)
    employee = login_as(radar.app, EMPLOYEE)
    assert employee.get("/api/radar/meta").json()["notify"] == "aus"  # Mitarbeitende müssen Mitteilungen selbst einschalten
    assert employee.put("/api/radar/prefs", json={"notify": "alle"}).json()["notify"] == "alle"
    assert employee.put("/api/radar/prefs", json={"notify": "ständig"}).status_code == 422
    radar.put("/api/settings", json={"radar_keywords": "Voxtral\nComputer Use", "radar_mute": "podcast"})
    world.post_feed("https://the-decoder.com/feed/", "Demo: Voxtral gets a new voice", "Speech.")
    world.post_feed("https://the-decoder.com/feed/", "Demo: Chip prices fall", "Hardware.")
    world.post_feed("https://the-decoder.com/feed/", "Demo: The big AI podcast", "Audio.")
    assert tick(radar)["new"] == 2  # der stummgeschaltete Beitrag wird gar nicht aufgenommen
    assert notices(radar) == ["📣 The Decoder: Demo: Voxtral gets a new voice"]
    assert sorted(notices(employee)) == ["📣 The Decoder: Demo: Chip prices fall", "📣 The Decoder: Demo: Voxtral gets a new voice"]
    hit = next(r for r in items(radar) if "Voxtral gets" in r["title"])
    assert hit["priority"] == "hoch" and hit["meta"]["why"] == "Stichwort „voxtral“"

    radar.put("/api/radar/prefs", json={"notify": "aus"})
    world.new_model("x-ai/grok-demo-9")
    tick(radar)
    assert len(notices(radar)) == 1 and len(notices(employee)) == 3


def test_burst_becomes_one_notification(radar, world):
    for n in range(6):
        world.new_model(f"demo-labs/model-{n}")
    assert tick(radar)["new"] == 6
    assert notices(radar) == ["📡 6 Neuigkeiten bei OpenRouter (alle Anbieter): demo-labs/model-5, demo-labs/model-4, "
                              "demo-labs/model-3 …"]


def test_old_entries_appearing_late_are_not_announced(radar, world):
    world.feeds[OPENAI_FEED].append({"id": "https://openai.com/news/demo-archive", "title": "Introducing GPT Demo 1",
                                     "at": time.time() - 90 * 86400, "text": "From the archive."})
    assert tick(radar)["new"] == 0 and notices(radar) == []
    assert next(r for r in items(radar, q="demo 1"))["baseline"]


# --- Webseiten ohne Feed ---------------------------------------------------------------------------
def test_page_watch_links_and_changelog_text(radar, world):
    titles = [r["title"] for r in items(radar, quelle=_source(radar, "Anthropic News")["id"])]
    assert titles == []  # Links ohne Datum bleiben beim Ausgangsstand unsichtbar
    fx.add_news(world, "https://www.anthropic.com/news", "/news/claude-demo-5", "Introducing Claude Demo 5")
    fx.add_changelog(world, GEMINI_LOG, "November 12", [
        "Demo: Released gemini-demo-3-flash, our fastest model, to all developers.",
        "Demo: Raised rate limits for the batch endpoint in every region."])
    assert tick(radar)["new"] == 2
    got = {r["source"]: r for r in items(radar) if not r["baseline"]}
    news, log = got["Anthropic News"], got["Gemini-API: Changelog"]
    assert news["title"] == "Introducing Claude Demo 5" and news["url"] == "https://www.anthropic.com/news/claude-demo-5"
    assert log["title"] == "November 12" and "gemini-demo-3-flash" in log["summary"] and "Raised rate limits" in log["summary"]
    assert log["url"] == GEMINI_LOG and log["priority"] == "hoch"
    assert len(notices(radar)) == 2
    assert tick(radar)["new"] == 0  # unverändert: nichts Neues


def test_page_watch_respects_robots_txt(radar, world):
    world.robots["www.anthropic.com"] = "User-agent: *\nDisallow: /news"
    reset_caches()
    tick(radar)
    source = _source(radar, "Anthropic News")
    assert source["status"] == "fehler" and "robots.txt" in source["error"]


# --- X und Instagram: nur mit Schlüssel, nur über die offiziellen APIs ----------------------------------
def test_x_needs_token_respects_budget_and_since_id(radar, world, core):
    source = _source(radar, "X: @OpenAI")
    assert source["status"] == "schluessel"
    assert not [c for c in world.calls if c.url.host == "api.x.com"]  # ohne Token geht keine Anfrage an X
    radar.put("/api/settings", json={"radar_x_bearer_token": fx.X_TOKEN, "radar_x_monthly_posts": "4"})
    tick(radar)  # Ausgangsstand: Nutzerkennung (1) + ein Beitrag (1)
    assert _source(radar, "X: @OpenAI")["status"] == "ok" and core.radar.x_usage()["used"] >= 2
    world.post_x("openai", "Introducing GPT Demo 7 – available today in the API.")
    tick(radar)
    assert notices(radar)[0].startswith("📣 X: @OpenAI: Introducing GPT Demo 7")
    post = items(radar, kind="post")[0]
    assert post["url"].startswith("https://x.com/OpenAI/status/") and post["priority"] == "hoch"
    last = [c for c in world.calls if c.url.host == "api.x.com" and "/tweets" in c.url.path][-1]
    assert b"exclude=retweets%2Creplies" in last.url.query or b"exclude=retweets,replies" in last.url.query
    # Monatslimit erreicht: X-Quellen ruhen, es geht keine weitere Anfrage hinaus
    world.post_x("openai", "Demo: one more")
    world.post_x("anthropicai", "Demo: hello")
    tick(radar)
    assert core.radar.x_usage()["used"] >= 4 and _source(radar, "X: @OpenAI")["status"] == "budget"
    before = len(world.calls)
    world.post_x("openai", "Demo: beyond the budget")
    tick(radar)
    assert not [c for c in world.calls[before:] if c.url.host == "api.x.com"]


def test_instagram_only_via_official_api(radar, world, core):
    assert _source(radar, "Instagram: @openai")["status"] == "schluessel"
    radar.put("/api/settings", json={"radar_instagram_token": "abgelaufen", "radar_instagram_user_id": fx.IG_USER})
    tick(radar)
    assert "abgelaufen" in _source(radar, "Instagram: @openai")["error"]
    radar.put("/api/settings", json={"radar_instagram_token": fx.IG_TOKEN})
    tick(radar)
    assert _source(radar, "Instagram: @openai")["status"] == "ok"
    world.instagram["openai"].insert(0, {"id": "1790002", "caption": "Demo: Meet GPT Demo 7 – rolling out today.",
                                         "permalink": "https://www.instagram.com/p/DEMO2/",
                                         "timestamp": fx._iso(time.time()), "media_type": "VIDEO"})
    tick(radar)
    post = items(radar, kind="post")[0]
    assert post["url"] == "https://www.instagram.com/p/DEMO2/" and post["meta"]["media"] == "video"
    call = [c for c in world.calls if c.url.host == "graph.facebook.com"][-1]
    assert b"access_token" not in call.url.query and call.headers["authorization"] == f"Bearer {fx.IG_TOKEN}"
    assert _source(radar, "Instagram: @googledeepmind")["status"] == "fehler"  # kein Business-Profil in der nachgestellten Welt


# --- Zustand, Fehler, Takt ---------------------------------------------------------------------------
def test_errors_back_off_and_recover(radar, world, core):
    world.fail["openrouter.ai"] = 503
    tick(radar)
    source = _source(radar, "OpenRouter (alle Anbieter)")
    assert source["status"] == "fehler" and "503" in source["error"]
    assert radar.get("/api/radar/meta").json()["status"]["errors"] >= 1
    calls = len([c for c in world.calls if c.url.host == "openrouter.ai"])
    tick(radar, force=False)  # noch nicht wieder fällig: Abstand wächst nach einem Fehler
    assert len([c for c in world.calls if c.url.host == "openrouter.ai"]) == calls
    del world.fail["openrouter.ai"]
    world.new_model("openai/gpt-demo-8")
    tick(radar)
    assert _source(radar, "OpenRouter (alle Anbieter)")["status"] == "ok"
    assert notices(radar)[0].startswith("🆕 Neues Modell: openai/gpt-demo-8")


def test_conditional_requests_and_quiet_database(radar, world, core):
    world.etag = True
    tick(radar)
    tick(radar)
    last = [c for c in world.calls if c.url.path == "/users/openai/repos"][-1]
    assert last.headers.get("if-none-match")
    # Ein Durchlauf ohne Neues schreibt nichts in die Datenbank (sonst müsste der Abgleich Mac ↔ Pi ständig arbeiten)
    snapshot = core.db.q("SELECT * FROM radar_sources ORDER BY id")
    tick(radar)
    assert core.db.q("SELECT * FROM radar_sources ORDER BY id") == snapshot


def test_intervals_and_due(radar, world, core):
    assert tick(radar, force=False)["checked"] == 0  # gerade geprüft: nichts fällig
    openrouter = _source(radar, "OpenRouter (alle Anbieter)")
    assert openrouter["interval"] == 120
    radar.put("/api/settings", json={"radar_model_interval": "5"})
    assert _source(radar, "OpenRouter (alle Anbieter)")["interval"] == 60  # nie öfter als einmal je Minute
    changed = radar.patch(f"/api/radar/sources/{openrouter['id']}", json={"interval": 300}).json()
    assert changed["interval"] == 300 and changed["custom_interval"]
    x = _source(radar, "X: @OpenAI")
    assert radar.patch(f"/api/radar/sources/{x['id']}", json={"interval": 10}).json()["interval"] == 300
    core.radar._next[openrouter["id"]] = time.time() - 1
    assert tick(radar, force=False)["checked"] == 1


def test_paired_mac_does_not_poll(radar, world, core, monkeypatch):
    monkeypatch.setattr(core.sync, "is_client", lambda: True)
    before = len(world.calls)
    world.new_model("openai/gpt-demo-9")
    assert tick(radar) == {"checked": 0, "new": 0} and len(world.calls) == before
    response = radar.post("/api/radar/poll", json={})
    assert response.status_code == 409 and "gekoppelt" in response.json()["detail"]
    assert radar.get("/api/radar/meta").json()["status"]["running"] is False


def test_retention_keeps_models_and_marked(radar, world, core):
    world.post_feed(OPENAI_FEED, "Demo: old news one")
    world.post_feed(OPENAI_FEED, "Demo: old news two")
    world.new_model("openai/gpt-demo-7")
    tick(radar)
    keep = next(r for r in items(radar) if r["title"] == "Demo: old news two")
    assert radar.post(f"/api/radar/items/{keep['id']}/mark", json={"marked": True}).json() == {"marked": True}
    assert [r["title"] for r in items(radar, gemerkt=True)] == ["Demo: old news two"]
    core.db.x("UPDATE radar_items SET found_at = found_at - 400 * 86400")
    core.radar.purge()
    left = [r["title"] for r in core.db.q("SELECT title FROM radar_items")]
    assert "Demo: old news two" in left and "Demo: old news one" not in left and "openai/gpt-demo-7" in left
    assert radar.post("/api/radar/items/999999/mark", json={"marked": True}).status_code == 404


# --- Quellen verwalten ---------------------------------------------------------------------------------
def _source(client, name: str) -> dict:
    return next(s for s in client.get("/api/radar/sources").json()["sources"] if s["name"] == name)


def test_sources_listing_and_states(radar):
    data = radar.get("/api/radar/sources").json()
    by_status: dict[str, int] = {}
    for source in data["sources"]:
        by_status[source["status"]] = by_status.get(source["status"], 0) + 1
    assert data["can_manage"] and by_status["schluessel"] >= 15  # X, Instagram und Anbieter-APIs ohne Schlüssel ruhen
    assert _source(radar, "OpenRouter (alle Anbieter)")["status"] == "ok"
    assert [s["kind"] for s in data["sources"]] == sorted((s["kind"] for s in data["sources"]), key=list(KINDS).index)
    status = radar.get("/api/radar/meta").json()["status"]
    assert status["sources"] == len(DEFAULTS) and status["needs_key"] == by_status["schluessel"] and status["last_check"]


@pytest.mark.parametrize("text,kind,target", [
    ("@demo_lab", "x", "demo_lab"),
    ("https://x.com/demo_lab", "x", "demo_lab"),
    ("https://twitter.com/@demo_lab/status/1", "x", "demo_lab"),
    ("https://www.instagram.com/Demo.Lab/", "instagram", "demo.lab"),
    ("https://bsky.app/profile/demo.example", "bluesky", "demo.example"),
    ("https://github.com/demo-labs/open-operator", "release", "demo-labs/open-operator"),
    ("demo-labs/open-operator", "release", "demo-labs/open-operator"),
    ("github.com/demo-labs", "github_org", "demo-labs"),
    ("https://huggingface.co/demo-labs", "hf", "demo-labs"),
])
def test_detect_profiles_and_repos(config, text, kind, target):
    core = standalone_core(config, httpx.MockTransport(fx.World()))
    try:
        found = asyncio.run(core.radar.detect(text))
        assert (found["kind"], found["target"]) == (kind, target)
    finally:
        core.close()


def test_add_feed_page_and_profile(radar, world, core):
    world.feeds["https://blog.demo.example/feed.xml"] = [
        {"id": "https://blog.demo.example/a", "title": "Demo: Hello", "at": time.time() - 3600, "text": "First."}]
    world.pages["https://blog.demo.example/"] = ('<html><head><title>Demo Lab Blog</title><link rel="alternate" '
                                                 'type="application/rss+xml" href="/feed.xml"></head><body></body></html>')
    # Blog-Adresse: Ægis findet den Feed selbst
    feed = radar.post("/api/radar/sources", json={"input": "https://blog.demo.example/"}).json()
    assert (feed["kind"], feed["name"], feed["target"]) == ("feed", "Demo Lab Blog", "https://blog.demo.example/feed.xml")
    assert feed["status"] == "ok" and feed["baseline"] == 1 and not feed["builtin"] and notices(radar) == []
    assert radar.post("/api/radar/sources", json={"input": "https://blog.demo.example/feed.xml"}).status_code == 422
    # Seite ohne Feed: neue Links
    world.pages["https://lab.demo.example/updates"] = fx._news_page([("/updates/a", "Demo: Update A"), ("/updates/b",
                                                                    "Demo: Update B"), ("/updates/c", "Demo: Update C")])
    page = radar.post("/api/radar/sources", json={"input": "lab.demo.example/updates", "name": "Demo Lab"}).json()
    assert (page["kind"], page["name"], page["status"], page["baseline"]) == ("page", "Demo Lab", "ok", 3)
    fx.add_news(world, "https://lab.demo.example/updates", "/updates/d", "Demo: Update D")
    tick(radar)
    assert items(radar, quelle=page["id"])[0]["title"] == "Demo: Update D"
    # X-Profil ohne Token: angelegt, ruht
    profile = radar.post("/api/radar/sources", json={"input": "@demo_lab"}).json()
    assert profile["status"] == "schluessel"
    # Nicht erlaubt: interne Adressen, Plattformen ohne erlaubten Weg, Unlesbares
    for bad in ("http://192.168.1.1/feed", "https://www.linkedin.com/company/demo", "https://nix.demo.example/", ""):
        assert radar.post("/api/radar/sources", json={"input": bad}).status_code == 422
    assert radar.delete(f"/api/radar/sources/{page['id']}").status_code == 200
    assert radar.delete(f"/api/radar/sources/{_source(radar, 'OpenAI News')['id']}").status_code == 422  # nur pausierbar
    paused = radar.patch(f"/api/radar/sources/{_source(radar, 'OpenAI News')['id']}", json={"enabled": False}).json()
    assert paused["status"] == "pausiert"
    world.post_feed(OPENAI_FEED, "Introducing GPT Demo 7")
    assert tick(radar)["new"] == 0
    assert [a["action"] for a in radar.get("/api/audit").json()].count("radar_source_added") == 3


def test_permissions(radar, world, core):
    make_user(radar, EMPLOYEE)
    make_user(radar, MANAGER, "manager")
    employee, manager = login_as(radar.app, EMPLOYEE), login_as(radar.app, MANAGER)
    assert employee.get("/api/auth/status").json()["features"]["radar"] is True
    assert employee.get("/api/radar/items").status_code == 200 and not employee.get("/api/radar/meta").json()["can_manage"]
    source = _source(radar, "OpenAI News")
    assert employee.post("/api/radar/sources", json={"input": "@demo_lab"}).status_code == 403
    assert employee.patch(f"/api/radar/sources/{source['id']}", json={"enabled": False}).status_code == 403
    assert employee.post("/api/radar/poll", json={}).status_code == 403
    assert manager.patch(f"/api/radar/sources/{source['id']}", json={"priority": "normal"}).json()["priority"] == "normal"
    radar.put("/api/settings", json={"radar_roles": "admin"})
    assert employee.get("/api/radar/items").status_code == 403 and employee.get("/api/radar/meta").json() == {"allowed": False}
    assert employee.get("/api/auth/status").json()["features"]["radar"] is False
    radar.put("/api/settings", json={"radar_enabled": False})
    assert radar.get("/api/radar/items").status_code == 403 and tick(radar) == {"checked": 0, "new": 0}
    anonymous = login_as.__globals__["TestClient"](radar.app)
    assert anonymous.get("/api/radar/items").status_code == 401


def test_secrets_stay_encrypted_and_hidden(radar, core):
    radar.put("/api/settings", json={"radar_x_bearer_token": fx.X_TOKEN, "radar_github_token": fx.GITHUB_TOKEN})
    stored = core.db.val("SELECT value FROM settings WHERE key = 'radar_x_bearer_token'")
    assert fx.X_TOKEN not in stored and core.get("radar_x_bearer_token") == fx.X_TOKEN
    listed = next(i for i in radar.get("/api/settings").json()["items"] if i["key"] == "radar_x_bearer_token")
    assert listed["value"] == "" and listed["is_set"] and listed["group"] == "radar"
    assert fx.X_TOKEN not in radar.get("/api/radar/sources").text + radar.get("/api/radar/meta").text


def test_github_token_is_sent_only_to_github(radar, world):
    radar.put("/api/settings", json={"radar_github_token": fx.GITHUB_TOKEN})
    world.calls.clear()
    tick(radar)
    with_token = {c.url.host for c in world.calls if fx.GITHUB_TOKEN in c.headers.get("authorization", "")}
    assert with_token == {"api.github.com"}


def test_poll_button_runs_in_background(radar, world):
    world.new_model("openai/gpt-demo-7")
    started = radar.post("/api/radar/poll", json={}).json()["started"]
    assert started > 20
    deadline = time.time() + 5
    while time.time() < deadline and not notices(radar):
        time.sleep(0.05)
    assert notices(radar)[0].startswith("🆕 Neues Modell: openai/gpt-demo-7")


# --- Telegram und Chat --------------------------------------------------------------------------------
def test_telegram_radar_command(radar, world, core):
    sent: list[str] = []

    async def send_text(chat_id, text, formatted=True):
        sent.append(text)

    core.telegram.send_text = send_text
    user = core.db.one("SELECT * FROM users")
    run = lambda argument: asyncio.run(core.telegram._radar_command("1", user, argument))  # noqa: E731
    world.new_model("openai/gpt-demo-7")
    tick(radar)
    run("")
    assert "Neues Modell: openai/gpt-demo-7 (OpenAI) · OpenRouter (alle Anbieter)" in sent[-1]
    assert radar.get("/api/radar/meta").json()["new"] == 0
    run("quellen")
    assert "Quellen" in sent[-1] and "Schlüssel fehlt" in sent[-1]
    run("folgen @demo_lab")
    assert "Ich beobachte jetzt „X: @demo_lab“" in sent[-1] and "ruht" in sent[-1]
    run("entfolgen demo_lab")
    assert "nicht mehr beobachtet" in sent[-1]
    run("mitteilungen alle")
    assert core.radar.prefs(user)["notify"] == "alle"
    world.new_model("openai/gpt-demo-8")
    run("jetzt")
    assert "1 neue Einträge" in sent[-1]
    assert "/radar" in __import__("aegis.telegram", fromlist=["HELP"]).HELP


def test_chat_tools(radar, world, core):
    from aegis.agent.tools import TOOLS_BY_NAME, ToolContext, tools_for

    user = core.db.one("SELECT * FROM users")
    ctx = ToolContext(core, user)
    assert {"ai_radar", "ai_radar_follow"} <= {t.name for t in tools_for(ctx)}
    world.new_model("openai/gpt-demo-7")
    tick(radar)
    out = asyncio.run(TOOLS_BY_NAME["ai_radar"].handler(ctx, kind="modelle", query="openai", days=3))
    assert out["eintraege"][0]["titel"] == "openai/gpt-demo-7" and out["eintraege"][0]["wichtig"]
    assert out["quellen"]["gesamt"] == len(DEFAULTS)
    added = asyncio.run(TOOLS_BY_NAME["ai_radar_follow"].handler(ctx, source="https://x.com/demo_lab"))
    assert added["art"] == "X-Profile" and added["zustand"] == "schluessel"
    radar.put("/api/settings", json={"radar_enabled": False})
    assert "ai_radar" not in {t.name for t in tools_for(ctx)}
