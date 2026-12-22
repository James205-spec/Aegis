"""AI radar evening report: delivery choice, schedule, PDF with images, charts, links and benchmark comparison."""
from __future__ import annotations

import asyncio
import io

import httpx
import pytest

from aegis.radar import adapters, benchmarks
from aegis.radar.net import reset_caches

from . import radar_fixtures as fx
from .conftest import EMPLOYEE, login_as, make_user

OPENAI_FEED = "https://openai.com/news/rss.xml"
ARTICLE = "https://openai.com/news/introducing-gpt-demo-7"
IMAGE = "https://images.openai.com/demo/gpt-demo-7-hero.png"
TABLE = ("<p>GPT Demo 7 is our most capable model.</p><table><tr><th>Benchmark</th><th>GPT Demo 7</th><th>GPT Demo 6</th>"
         "</tr><tr><td>Terminal-Bench 4.0</td><td>71.0%</td><td>60.2%</td></tr><tr><td>Humanity's Last Exam</td>"
         "<td>64.1%</td><td>50.0%</td></tr><tr><td>OSWorld 2.1</td><td>83.5%</td><td>70.0%</td></tr>"
         "<tr><td>SWE-bench Verified</td><td>84.2%</td><td>80.1%</td></tr></table>")


@pytest.fixture
def world():
    reset_caches()
    return fx.World()


@pytest.fixture
def radar(admin, world):
    core = admin.app.state.core
    core.http_transport = httpx.MockTransport(world)
    admin.put("/api/radar/prefs", json={"digest_time": "23:59"})  # not due while the baseline is taken
    asyncio.run(core.radar.tick(force=True))
    return admin


def tick(client) -> dict:
    return asyncio.run(client.app.state.core.radar.tick(force=True))


def due(client) -> int:
    return asyncio.run(client.app.state.core.radar.evening.due())


def notices(client) -> list[dict]:
    return client.get("/api/notifications").json()["items"]


def news(world) -> None:
    """A model launch with blog post, preview image and benchmark table – plus some other news."""
    world.pages[ARTICLE] = fx.article("Introducing GPT Demo 7", IMAGE, TABLE)
    world.binary[IMAGE] = (fx.demo_image(), "image/png")
    world.post_feed(OPENAI_FEED, "Introducing GPT Demo 7", "Our most capable model.", slug="introducing-gpt-demo-7")
    world.post_feed("https://the-decoder.com/feed/", "Demo: Chip prices fall", "Hardware.")
    world.new_model("openai/gpt-demo-7", "OpenAI: GPT Demo 7")


def pdf_text(data: bytes) -> str:
    from pypdf import PdfReader

    return "\n".join(page.extract_text() or "" for page in PdfReader(io.BytesIO(data)).pages)


def pdf_links(data: bytes) -> set[str]:
    from pypdf import PdfReader

    out = set()
    for page in PdfReader(io.BytesIO(data)).pages:
        for annot in page.get("/Annots") or []:
            action = annot.get_object().get("/A") or {}
            if action.get("/URI"):
                out.add(str(action["/URI"]))
    return out


# --- choosing how to be notified -----------------------------------------------------------------------------------
def test_delivery_choice_defaults_and_validation(radar):
    meta = radar.get("/api/radar/meta").json()
    # Whoever had notifications so far now gets the evening PDF
    assert meta["delivery"] == "abend" and set(meta["delivery_options"]) == {"aus", "sofort", "abend", "beides"}
    assert meta["compare"] == "Claude Opus 5.5" and meta["digest_time"] == "23:59" and meta["digest_next"]
    assert meta["digest_next_label"] in ("heute um 23:59 Uhr", "kommt in Kürze")
    for value in ("sofort", "beides", "aus", "abend"):
        assert radar.put("/api/radar/prefs", json={"delivery": value}).json()["delivery"] == value
    assert radar.put("/api/radar/prefs", json={"delivery": "manchmal"}).status_code == 422
    assert radar.put("/api/radar/prefs", json={"digest_time": "20"}).json()["digest_time"] == "20:00"
    assert radar.put("/api/radar/prefs", json={"digest_time": "25:00"}).status_code == 422
    out = radar.put("/api/radar/prefs", json={"compare": "  Gemini   Demo 3 Pro "}).json()
    assert out["compare"] == "Gemini Demo 3 Pro" and out["own_compare"]
    out = radar.put("/api/radar/prefs", json={"compare": "", "digest_time": ""}).json()
    assert out["compare"] == "Claude Opus 5.5" and out["digest_time"] == "21:00" and not out["own_compare"]
    # The default comparison model is a setting the admin can change for everybody
    radar.put("/api/settings", json={"radar_compare_model": "GPT Demo 5"})
    assert radar.get("/api/radar/meta").json()["compare"] == "GPT Demo 5"

    make_user(radar, EMPLOYEE)
    employee = login_as(radar.app, EMPLOYEE)
    assert employee.get("/api/radar/meta").json()["delivery"] == "aus"  # employees switch it on themselves
    # The old "notifications: all" switch still works and means continuous notifications
    assert employee.put("/api/radar/prefs", json={"notify": "alle"}).json()["delivery"] == "sofort"


def test_evening_pdf_replaces_instant_notifications(radar, world):
    news(world)
    assert tick(radar)["new"] >= 3
    assert notices(radar) == []  # evening PDF only: nothing during the day
    radar.put("/api/radar/prefs", json={"delivery": "beides"})
    world.new_model("x-ai/grok-demo-9")
    tick(radar)
    assert [n["text"] for n in notices(radar)] == ["🆕 Neues Modell: x-ai/grok-demo-9 (xAI) – gesehen bei OpenRouter (alle Anbieter)"]
    radar.put("/api/radar/prefs", json={"delivery": "aus"})
    world.new_model("x-ai/grok-demo-10")
    tick(radar)
    assert len(notices(radar)) == 1
    radar.put("/api/radar/prefs", json={"digest_time": "00:00"})
    assert due(radar) == 0  # everything off: no evening PDF either


def test_evening_report_with_images_charts_links_and_benchmarks(radar, world, core):
    news(world)
    tick(radar)
    assert due(radar) == 0  # 23:59 is not reached yet
    radar.put("/api/radar/prefs", json={"digest_time": "00:00"})
    assert due(radar) == 1
    assert due(radar) == 0  # never twice a day
    note = notices(radar)[0]
    assert note["text"].startswith("Dein Abendbericht vom ") and "1 neues Modell" in note["text"]
    reports = radar.get("/api/radar/berichte").json()["reports"]
    assert len(reports) == 1 and note["link"] == f"#/radar/berichte?bericht={reports[0]['id']}"
    report = reports[0]
    assert report["origin"] == "abend" and report["models"] == 1 and report["important"] >= 1
    assert report["images"] == 1 and report["compare"] == "Claude Opus 5.5"
    response = radar.get(report["url"])
    assert response.status_code == 200 and response.headers["content-type"] == "application/pdf"
    data = response.content
    text = pdf_text(data)
    assert "KI-Neuigkeiten vom" in text and "DAS WICHTIGSTE IN KÜRZE" in text
    assert "Neue Modelle" in text and "Wichtige Ankündigungen" in text and "Weitere Meldungen" in text
    assert "Introducing GPT Demo 7" in text and "Demo: Chip prices fall" in text
    assert "Abb. 1" in text and "images.openai.com" in text  # the blog's image, with its source
    assert "Werte aus der Ankündigung „Introducing GPT Demo 7“" in text  # the model takes the values of its post
    assert "Vergleichswerte von Claude Opus 5.5: * Humanity's Last Exam: mit Werkzeugen" in text
    # Benchmarks from the blog post next to the official Opus 5.5 values (same benchmark, same version only)
    assert "Claude Opus 5.5" in text and "Terminal-Bench 4.0" in text
    assert "71,0 %" in text and "66,4 %" in text and "+4,6 Pp." in text
    assert "anthropic.com/news/claude-opus-5-5" in " ".join(pdf_links(data))
    assert ARTICLE in pdf_links(data)
    # remembered for later reports
    assert {v["key"] for v in benchmarks.remembered(core, "Introducing GPT Demo 7")} >= {"terminal-bench-4.0",
                                                                                          "swe-bench-verified"}
    # Image only fetched after robots.txt allowed it
    assert any(c.url.path == "/robots.txt" and c.url.host == "images.openai.com" for c in world.calls)


def test_report_now_and_delete(radar, world):
    assert radar.post("/api/radar/berichte").status_code == 409  # nothing new in the last 24 hours
    news(world)
    tick(radar)
    made = radar.post("/api/radar/berichte").json()
    assert made["items"] >= 3 and made["url"].startswith("/api/files/") and "Vorschau" in made["name"]
    listed = radar.get("/api/radar/berichte").json()["reports"]
    assert listed[0]["origin"] == "manuell"
    assert radar.delete(f"/api/radar/berichte/{made['id']}").json()["ok"]
    assert radar.get("/api/radar/berichte").json()["reports"] == []
    assert radar.get(made["url"]).status_code == 404


def test_empty_evening_sends_a_short_note(radar):
    radar.put("/api/radar/prefs", json={"digest_time": "00:00"})
    assert due(radar) == 1
    assert notices(radar)[0]["text"].startswith("KI-Radar: Heute ist nichts Neues dazugekommen")
    assert radar.get("/api/radar/berichte").json()["reports"] == []


def test_images_respect_robots_and_can_be_switched_off(radar, world):
    news(world)
    world.robots["images.openai.com"] = "User-agent: *\nDisallow: /"
    tick(radar)
    assert radar.post("/api/radar/berichte").json()["images"] == 0
    assert not any(c.url.path.endswith("hero.png") for c in world.calls)
    world.robots.pop("images.openai.com")
    reset_caches()
    radar.put("/api/settings", json={"radar_digest_images": False})
    assert radar.post("/api/radar/berichte").json()["images"] == 0


def test_other_comparison_model_from_its_announcement(radar, world, core):
    page = "https://blog.google/technology/demo/gemini-demo-3-pro/"
    world.pages[page] = fx.article("Gemini Demo 3 Pro", body="<p>Terminal-Bench 4.0: 61.5% · Humanity's Last Exam "
                                                              "58.0% · GPQA Diamond 90.1%</p>")
    radar.put("/api/settings", json={"radar_compare_model": "Gemini Demo 3 Pro", "radar_compare_url": page})
    news(world)
    tick(radar)
    made = radar.post("/api/radar/berichte").json()
    text = pdf_text(radar.get(made["url"]).content)
    assert "Vergleichswerte: Gemini Demo 3 Pro" in text and "61,5 %" in text and "+9,5 Pp." in text
    assert benchmarks.remembered(core, "Gemini Demo 3 Pro")[0]["source"] == page


# --- benchmark reading --------------------------------------------------------------------------------------------
def test_benchmark_extraction_versions_and_verification():
    text = ("Terminal-Bench 4.0 66.4% 59.1% | Humanity's Last Exam: 67.7% with tools | AIME 2026: 97.5% | "
            "ARC-AGI-2 41% | GDPval-AA v2.1: 1846 Elo | SWE-bench Verified (500 tasks) | In 2026 Terminal-Bench 2.0 "
            "was released.")
    found = {v["key"]: v["value"] for v in benchmarks.extract(text)}
    assert found == {"terminal-bench-4.0": 66.4, "hle": 67.7, "aime-2026": 97.5, "arc-agi-2": 41.0,
                     "gdpval-2.1": 1846.0}
    # Only the same benchmark in the same version is compared
    rows = benchmarks.compare([{"key": "terminal-bench-2.0", "label": "Terminal-Bench 2.0", "value": 70.0, "unit": "%"},
                               {"key": "hle", "label": "HLE", "value": 70.0, "unit": "%"}],
                              benchmarks.builtin("claude-opus-5-5")["values"])
    assert [(r["key"], r["delta"]) for r in rows] == [("hle", 2.3)]
    # Numbers an AI invents are dropped
    claimed = [{"key": "hle", "value": 67.7}, {"key": "gpqa-diamond", "value": 91.3}]
    assert [v["key"] for v in benchmarks.verified(claimed, text)] == ["hle"]
    assert benchmarks.model_key("anthropic/claude-opus-5-5") == benchmarks.model_key("Opus 5.5") == "opus 5.5"


def test_ai_reading_is_checked_against_the_page(radar, world, core, monkeypatch):
    from aegis.llm import base

    class Fake(base.Provider):
        configured = True

        async def chat(self, model, messages, tools=None, on_delta=None, temperature=0.3):
            prompt = messages[0]["content"]
            if "Benchmark-Ergebnisse" in prompt:
                return base.ChatResult(text='[{"benchmark": "Terminal-Bench 4.0", "wert": 71.0}, '
                                            '{"benchmark": "GPQA Diamond", "wert": 93.3}]')
            if "Stichpunkte" in prompt:
                return base.ChatResult(text="- OpenAI stellt GPT Demo 7 vor.\n- Chip-Preise fallen.")
            return base.ChatResult(text="Kurzfassung.")

    monkeypatch.setattr("aegis.llm.get_provider", lambda core, provider: Fake())
    radar.put("/api/settings", json={"llm_provider": "mistral"})
    news(world)
    tick(radar)
    made = radar.post("/api/radar/berichte").json()
    assert made["headline"] == ["OpenAI stellt GPT Demo 7 vor.", "Chip-Preise fallen."]
    keys = {v["key"] for v in benchmarks.remembered(core, "Introducing GPT Demo 7")}
    assert "terminal-bench-4.0" in keys and "gpqa-diamond" not in keys  # 93.3 is nowhere on the page
    assert "Zusammengefasst von einem Sprachmodell" in pdf_text(radar.get(made["url"]).content)


def test_feed_images_are_kept():
    rss = ('<?xml version="1.0"?><rss version="2.0" xmlns:media="http://search.yahoo.com/mrss/"><channel>'
           '<item><title>A</title><link>https://a.example/1</link><media:content url="https://cdn.example/a.jpg" '
           'medium="image"/></item><item><title>B</title><link>https://a.example/2</link><description><![CDATA['
           '<p><img src="/img/b.png"> text</p>]]></description></item></channel></rss>')
    entries = adapters.parse_feed(rss, "https://a.example/feed")
    assert entries[0].meta["image"] == "https://cdn.example/a.jpg"
    assert entries[1].meta["image"] == "https://a.example/img/b.png"


# --- Telegram and chat --------------------------------------------------------------------------------------------
def test_telegram_and_chat_tool(radar, world, core):
    from aegis.agent.tools import TOOLS_BY_NAME, ToolContext

    sent: list[str] = []
    docs: list[tuple[str, int]] = []

    async def send_text(chat_id, text, formatted=True):
        sent.append(text)

    async def send_document(chat_id, name, data, mime):
        docs.append((name, len(data)))

    core.telegram.send_text = send_text
    core.telegram.send_document = send_document
    user = core.db.one("SELECT * FROM users")
    run = lambda argument: asyncio.run(core.telegram._radar_command("1", user, argument))  # noqa: E731
    run("benachrichtigung")
    assert "„Abend-PDF“" in sent[-1] and "Claude Opus 5.5" in sent[-1]
    run("benachrichtigung dauernd")
    assert core.radar.prefs(user)["delivery"] == "sofort"
    run("benachrichtigung abend")
    run("uhrzeit 20:30")
    assert core.radar.prefs(user)["digest_time"] == "20:30" and "20:30" in sent[-1]
    run("vergleich GPT Demo 5")
    assert core.radar.prefs(user)["compare"] == "GPT Demo 5"
    run("vergleich standard")
    assert core.radar.prefs(user)["compare"] == "Claude Opus 5.5"
    news(world)
    tick(radar)
    run("bericht")
    assert docs and docs[-1][0].endswith(".pdf") and docs[-1][1] > 20_000

    ctx = ToolContext(core, user)
    tool = TOOLS_BY_NAME["ai_radar_manage"].handler
    out = asyncio.run(tool(ctx, action="benachrichtigung", value="aus"))
    assert out["benachrichtigung"] == "aus"
    out = asyncio.run(tool(ctx, action="vergleichsmodell", value="Gemini Demo 3 Pro"))
    assert out["vergleichsmodell"] == "Gemini Demo 3 Pro"
    out = asyncio.run(tool(ctx, action="abendbericht"))
    assert out["datei"]["url"].startswith("/api/files/") and ctx.files and "Meldungen" in out["erledigt"]


def test_scheduled_report_goes_to_telegram(radar, world, core):
    sent: list[str] = []
    docs: list[str] = []

    async def send_text(chat_id, text, formatted=True):
        sent.append(text)

    async def send_document(chat_id, name, data, mime):
        docs.append(name)

    core.telegram.send_text = send_text
    core.telegram.send_document = send_document
    core.telegram.running = True
    core.db.x("UPDATE users SET telegram_chat_id = '42'")
    news(world)
    tick(radar)
    radar.put("/api/radar/prefs", json={"digest_time": "00:00"})
    assert due(radar) == 1
    assert sent[-1].startswith("KI-Radar: Dein Abendbericht vom") and docs[-1].startswith("KI-Radar ")



def test_restart_during_the_report_does_not_lose_the_evening(radar, world, core, monkeypatch):
    """The Pi restarts for every update. A restart while the report is being built must not cost the day's PDF."""
    evening = core.radar.evening
    news(world)
    tick(radar)
    radar.put("/api/radar/prefs", json={"digest_time": "00:00"})
    build = evening.create

    async def stopped(user, origin="manuell"):
        raise asyncio.CancelledError

    monkeypatch.setattr(evening, "create", stopped)
    with pytest.raises(asyncio.CancelledError):
        due(radar)
    monkeypatch.setattr(evening, "create", build)
    assert due(radar) == 1  # after the restart the report still comes …
    core.db.x("UPDATE radar_prefs SET digest_day = ''")
    assert due(radar) == 0  # … and never twice, even if only the note about it got lost
    assert len([r for r in radar.get("/api/radar/berichte").json()["reports"] if r["origin"] == "abend"]) == 1


def test_stuck_source_neither_blocks_the_others_nor_the_report(radar, world, core, monkeypatch):
    from aegis.radar import service

    async def hangs(*_):
        await asyncio.sleep(3600)

    monkeypatch.setitem(service.ADAPTERS, "feed", hangs)
    monkeypatch.setattr(service, "POLL_TIMEOUT", 0.05)
    world.new_model("openai/gpt-demo-7", "OpenAI: GPT Demo 7")
    assert tick(radar)["new"] >= 1  # the model lists are read all the same
    feed = core.db.one("SELECT last_error FROM radar_sources WHERE kind = 'feed' AND enabled = 1 LIMIT 1")
    assert "Zeitüberschreitung" in feed["last_error"]

    ingest = core.radar.ingest
    monkeypatch.setattr(core.radar, "ingest", lambda source, entries: ingest(source, entries)
                        if source["kind"] != "hf" else (_ for _ in ()).throw(RuntimeError("defekt")))
    world.new_model("openai/gpt-demo-8", "OpenAI: GPT Demo 8")
    assert tick(radar)["new"] >= 1


def test_report_goes_out_without_images_when_the_blogs_hang(radar, world, core, monkeypatch):
    from aegis.radar import digest

    async def hangs(*_):
        await asyncio.sleep(3600)

    news(world)
    tick(radar)
    monkeypatch.setattr(core.radar.evening, "_page", hangs)
    monkeypatch.setattr(digest, "ENRICH_TIMEOUT", 0.05)
    radar.put("/api/radar/prefs", json={"digest_time": "00:00"})
    assert due(radar) == 1
    report = radar.get("/api/radar/berichte").json()["reports"][0]
    assert report["images"] == 0 and "GPT Demo 7" in pdf_text(radar.get(report["url"]).content)


def test_health_page_says_why_the_radar_or_the_report_is_missing(radar, core):
    from aegis import zustand

    def codes():
        found = asyncio.run(zustand.radar(core)) + asyncio.run(zustand.evening_report(core))
        return {f["key"]: f["code"] for f in found}

    assert codes()["abendbericht"] == "eveningFirst"
    core.db.x("UPDATE radar_prefs SET digest_day = ?", (core.radar.evening.local_now().date().isoformat(),))
    assert codes()["abendbericht"] == "eveningOk"
    core.db.x("UPDATE radar_prefs SET digest_day = '2026-12-01'")
    assert codes()["abendbericht"] == "eveningMissing"
    radar.put("/api/radar/prefs", json={"delivery": "sofort"})
    assert codes()["abendbericht"] == "eveningOff"
    radar.put("/api/settings", json={"radar_enabled": False})
    assert codes() == {"radar": "radarOff"}
