"""Befinden: Selbstbeobachtung aus eigenen Nachrichten, Arbeitszeiten vom iPhone, Vergleich, Hilfe, Löschen, Rechte."""
from __future__ import annotations

import asyncio
import calendar
import datetime as dt

import httpx

from aegis.social import store, wellbeing
from tests import social_fixtures as fx
from tests import wellbeing_fixtures as wf
from tests.conftest import EMPLOYEE, login_as, make_user
from tests.test_social import FakeMistral, import_chat, upload, wa  # noqa: F401 – wa ist ein Fixture

API = "/api/whatsapp/befinden"
NOW = float(calendar.timegm((2026, 11, 12, 12, 0, 0)))  # Donnerstag


def row(days_back: float, text: str, me: bool = True, hour: int = 12, **extra) -> dict:
    day = dt.datetime.fromtimestamp(NOW, dt.timezone.utc).replace(hour=hour, minute=0) - dt.timedelta(days=days_back)
    return {"id": 0, "ts": day.timestamp(), "is_me": int(me), "kind": "text", "text": text, "transcript": "",
            "chat_kind": "einzel", "relation": "freunde", "contact_id": "t", "contact_name": "Timo", **extra}


def import_timo(client) -> None:
    name, data = wf.export()
    preview = upload(client, name, data)
    response = client.post(f"/api/whatsapp/import/{preview['token']}", json={"me_name": fx.ME, "relation": "freunde"})
    assert response.status_code == 200, response.text


def consent(client) -> None:
    assert client.post(f"{API}/zustimmung", json={"consent": True}).json() == {"consent": True}


# --- Wortlisten -----------------------------------------------------------------------------
def test_scores_light_and_heavy_words_with_negation():
    good = wellbeing.score_text("freu mich mega auf samstag 😊")
    assert good["pos"] >= 2 and good["neg"] == 0 and not good["cats"]
    heavy = wellbeing.score_text("bin so müde, hab wieder kaum geschlafen und muss leider absagen")
    assert heavy["cats"] == {"erschoepfung": 1, "schlaf": 1, "rueckzug": 1} and heavy["neg"] == 3 and heavy["pos"] == 0
    assert wellbeing.score_text("mach dir keine sorgen, bin nicht mehr müde")["cats"] == {}
    assert wellbeing.score_text("war nicht so toll")["neg"] == 1
    assert wellbeing.score_text("wieder überstunden, so viel stress")["cats"] == {"arbeit": 2}
    assert wellbeing.score_text("der akku ist leer")["cats"] == {}


def test_crisis_wording_is_recognised_but_everyday_phrases_are_not():
    for text in ("ich will nicht mehr leben", "manchmal denk ich es wäre besser tot zu sein", "hat doch alles keinen sinn"):
        assert wellbeing.score_text(text)["crisis"], text
    for text in ("die arbeit bringt mich um haha", "ich will nicht mehr warten", "ich kann nicht mehr lachen 😂"):
        assert not wellbeing.score_text(text)["crisis"], text


# --- Auswertung -----------------------------------------------------------------------------
def test_only_own_messages_count():
    rows = [row(d, "alles gut, freu mich") for d in range(1, 6)]
    rows += [row(d, "ich bin so traurig und müde, will nicht mehr leben", me=False) for d in range(1, 6)]
    data = wellbeing.analyze(rows, [], [], NOW)
    assert data["messages"] == 5 and not data["signals"] and data["crisis"] == {"active": False}
    assert all(not week["cats"] for week in data["weeks"])


def test_weeks_need_enough_messages_and_baseline_needs_four_weeks():
    rows = [row(1, "müde")] * 3
    data = wellbeing.analyze(rows, [], [], NOW)
    assert data["weeks"][-1]["index"] is None and data["current"]["label"] == "Noch kein Wert"
    rows = [row(7 * week + day, "ok passt") for week in range(3) for day in range(6)]
    data = wellbeing.analyze(rows, [], [], NOW)
    assert data["baseline"] is None and data["current"]["label"] == "Noch kein Vergleich"


def test_low_phase_is_measured_against_own_baseline_and_gets_help_hint():
    rows = []
    for week in range(2, 10):  # acht übliche Wochen
        rows += [row(7 * week + day, text) for day in range(6) for text in ("freu mich", "ok passt", "bin unterwegs")]
    for week in range(0, 2):  # zwei gedrückte Wochen bis heute
        rows += [row(7 * week + day, text) for day in range(4)
                 for text in ("bin so müde", "keine lust auf leute", "ok passt")]
    data = wellbeing.analyze(rows, [], [], NOW)
    assert data["baseline"] > 70
    assert [w["state"] for w in data["weeks"] if w["index"] is not None][-2:] == ["belastet", "belastet"]
    assert data["current"]["weeks_low"] == 2 and "unter Ihrem üblichen Bereich" in data["current"]["label"]
    phase = data["phases"][0]
    assert phase["weeks"] == 2 and phase["current"] and set(phase["topics"]) == {"Erschöpfung", "Rückzug"}
    first = data["hints"][0]
    assert first["key"] == "anhaltend" and "116 117" in first["text"] and "Hausarzt" in first["text"]
    # Wörter wie Diagnose-Begriffe stehen nirgends in den Aussagen über den Nutzer
    spoken = " ".join([data["current"]["label"], data["current"]["text"], *(h["title"] + h["text"] for h in data["hints"])])
    assert "depress" not in spoken.lower() and "krank" not in spoken.lower()


def test_crisis_in_recent_own_messages_is_flagged_and_old_ones_are_not():
    recent = wellbeing.analyze([row(3, "ich will nicht mehr leben")], [], [], NOW)
    assert recent["crisis"] == {"active": True}
    old = wellbeing.analyze([row(90, "ich will nicht mehr leben"), row(1, "ok")], [], [], NOW)
    assert old["crisis"] == {"active": False}


def test_stale_chats_are_named_and_message_hints_are_held_back():
    rows = [row(40 + day, "bin so müde, kaum geschlafen") for day in range(30)]
    data = wellbeing.analyze(rows, [], [], NOW)
    assert data["stale_days"] == 40
    assert [h["key"] for h in data["hints"]] == ["veraltet"]


def test_work_weeks_compare_with_mood_and_say_it_is_no_cause():
    rows, work = [], []
    monday = dt.date(2026, 11, 9)
    for back in range(1, 9):
        long_week = back % 2 == 0
        start = monday - dt.timedelta(weeks=back)
        texts = ("bin total fertig", "wieder überstunden", "ok") if long_week else ("freu mich", "war schön", "ok")
        for offset in range(5):
            day = start + dt.timedelta(days=offset)
            ts = wellbeing._wall(day, 12)
            rows += [{**row(0, text), "ts": ts + i} for i, text in enumerate(texts)]
            work.append({"id": len(work), "start_ts": wellbeing._wall(day, 8), "source": "iphone",
                         "end_ts": wellbeing._wall(day, 19 if long_week else 16)})
    data = wellbeing.analyze(rows, work, [], NOW)
    compare = data["compare"]
    assert compare["enough"] and compare["n"] == 8 and compare["direction"] == "mehr" and compare["r"] < -0.8
    assert compare["low_hours"] == 55.0 and compare["other_hours"] == 40.0
    assert "sagt nichts über Ursache und Wirkung" in compare["text"]
    assert data["work"]["median_hours"] == 47.5 and data["work"]["last_week"] == 40.0
    assert [w["hours"] for w in data["weeks"] if not w["partial"]][-2:] == [55.0, 40.0]


def test_compare_waits_for_four_weeks():
    work = [{"id": 1, "start_ts": NOW - 8 * 86400, "end_ts": NOW - 8 * 86400 + 8 * 3600, "source": "manuell"}]
    compare = wellbeing.analyze([row(8, "ok")] * 6, work, [], NOW)["compare"]
    assert not compare["enough"] and compare["n"] == 1 and not compare["facts"]


# --- Über die API ---------------------------------------------------------------------------
def test_nothing_is_computed_without_consent(wa):
    import_timo(wa)
    data = wa.get(API).json()
    assert data["allowed"] and data["consent"] is False
    assert "weeks" not in data and "hints" not in data and "work" not in data
    assert [h["contact"] for h in data["help"]] == ["0800 111 0 111", "116 117", "112"]
    for path, body in ((f"{API}/checkin", {"mood": 3}), (f"{API}/standort", {"enabled": True}),
                       (f"{API}/arbeit", {"day": "2026-11-10", "start": "08:00", "end": "16:00"})):
        response = wa.post(path, json=body)
        assert response.status_code == 422 and "stimmen Sie zuerst" in response.json()["detail"]


def test_overview_with_phases_work_times_and_no_request_to_any_provider(wa):
    import_timo(wa)
    consent(wa)
    for item in wf.work_days():
        assert wa.post(f"{API}/arbeit", json=item).status_code == 200
    before = len(wa.fake.requests)
    data = wa.get(API).json()
    assert len(wa.fake.requests) == before, "Befinden geht an keinen KI-Anbieter"
    assert data["consent"] and "keine Diagnose" in data["note"]
    assert len(data["weeks"]) == wf.WEEKS and data["baseline"] is not None
    long_phase = next(p for p in data["phases"] if p["weeks"] >= 4)
    assert long_phase["hours"] > 48 and "Erschöpfung" in long_phase["topics"]
    assert data["compare"]["direction"] == "mehr" and data["compare"]["low_hours"] > data["compare"]["other_hours"] + 5
    assert 38 <= data["work"]["median_hours"] <= 42
    assert {"erschoepfung", "rueckzug", "arbeit"} <= {s["key"] for s in data["signals"]}
    assert data["crisis"] == {"active": False}


def test_iphone_reports_arrival_and_leaving_without_any_location(wa, core, monkeypatch):
    consent(wa)
    result = wa.post(f"{API}/standort", json={"enabled": True}).json()
    token = result["token"]
    assert result["paths"]["ankunft"] == f"{API}/ort/{token}/ankunft"
    stored = core.db.one("SELECT * FROM wellbeing_profiles")
    assert token not in str(stored) and stored["token_hash"] == wellbeing._hash(token)

    from fastapi.testclient import TestClient

    iphone = TestClient(wa.app)  # ohne Anmeldung
    clock = {"now": NOW}
    monkeypatch.setattr(store, "wall_now", lambda: clock["now"])
    arrive = iphone.post(result["paths"]["ankunft"], json={"lat": 54.32, "lon": 10.13})
    assert arrive.status_code == 200 and arrive.json()["meldung"] == "Arbeitsbeginn 12:00 notiert."
    assert iphone.post(result["paths"]["ankunft"]).json()["meldung"] == "Arbeitsbeginn war schon notiert."
    assert wa.get(API).json()["work"]["open"] == {"start_ts": NOW}
    clock["now"] = NOW + 8.5 * 3600
    leave = iphone.post(result["paths"]["abfahrt"])
    assert leave.json()["meldung"] == "Feierabend 20:30 notiert (8,5 Std.)."
    assert iphone.post(result["paths"]["abfahrt"]).json()["meldung"].startswith("Kein offener Arbeitsbeginn")
    rows = core.db.q("SELECT * FROM wellbeing_work")
    assert len(rows) == 1 and rows[0]["source"] == "iphone" and rows[0]["end_ts"] - rows[0]["start_ts"] == 8.5 * 3600
    assert set(rows[0]) == {"id", "user_id", "start_ts", "end_ts", "source", "created_at"}, "keine Ortsdaten"
    assert "54.32" not in str(core.db.q("SELECT * FROM wellbeing_work")) + str(core.db.q("SELECT detail FROM audit_log"))

    # Falscher Code, unbekanntes Ereignis, ausgeschaltet: immer dieselbe Antwort
    assert iphone.post(f"{API}/ort/falsch/ankunft").status_code == 404
    assert iphone.post(f"{API}/ort/{token}/unsinn").status_code == 404
    assert wa.post(f"{API}/standort", json={"enabled": False}).json() == {"enabled": False}
    assert iphone.post(result["paths"]["ankunft"]).status_code == 404
    assert core.db.one("SELECT * FROM wellbeing_profiles")["token_hash"] == ""


def test_forgotten_leave_is_dropped_not_guessed(wa, core, monkeypatch):
    consent(wa)
    paths = wa.post(f"{API}/standort", json={"enabled": True}).json()["paths"]
    clock = {"now": NOW}
    monkeypatch.setattr(store, "wall_now", lambda: clock["now"])
    wa.post(paths["ankunft"])
    clock["now"] = NOW + 30 * 3600
    assert wa.post(paths["abfahrt"]).json()["meldung"].startswith("Kein offener Arbeitsbeginn")
    assert core.db.val("SELECT count(*) FROM wellbeing_work") == 0


def test_new_code_replaces_the_old_one(wa):
    consent(wa)
    old = wa.post(f"{API}/standort", json={"enabled": True}).json()["paths"]
    new = wa.post(f"{API}/standort", json={"enabled": True}).json()["paths"]
    assert wa.post(old["ankunft"]).status_code == 404 and wa.post(new["ankunft"]).status_code == 200


def test_manual_work_times_validation_and_delete(wa):
    consent(wa)
    yesterday = (dt.date.today() - dt.timedelta(days=1)).isoformat()
    item = wa.post(f"{API}/arbeit", json={"day": yesterday, "start": "22:00", "end": "06:00"}).json()
    assert item["end_ts"] - item["start_ts"] == 8 * 3600, "Nachtschicht endet am Folgetag"
    assert wa.post(f"{API}/arbeit", json={"day": "kaputt", "start": "8", "end": "9"}).status_code == 422
    assert wa.post(f"{API}/arbeit", json={"day": yesterday, "start": "06:00", "end": "05:00"}).status_code == 422
    future = (dt.date.today() + dt.timedelta(days=3)).isoformat()
    assert wa.post(f"{API}/arbeit", json={"day": future, "start": "08:00", "end": "16:00"}).status_code == 422
    assert wa.get(API).json()["work"]["count"] == 1
    assert wa.delete(f"{API}/arbeit/{item['id']}").json() == {"deleted": 1}
    assert wa.delete(f"{API}/arbeit/{item['id']}").status_code == 404
    wa.post(f"{API}/arbeit", json={"day": yesterday, "start": "08:00", "end": "16:00"})
    assert wa.delete(f"{API}/arbeit").json() == {"deleted": 1}


def test_daily_checkin_is_one_per_day_and_shows_in_the_week(wa):
    consent(wa)
    assert wa.post(f"{API}/checkin", json={"mood": 9}).status_code == 422
    wa.post(f"{API}/checkin", json={"mood": 2, "note": "schlecht geschlafen"})
    wa.post(f"{API}/checkin", json={"mood": 4, "note": "Spaziergang half"})
    data = wa.get(API).json()
    assert len(data["checkins"]) == 1 and data["today"]["mood"] == 4 and data["today"]["note"] == "Spaziergang half"
    assert data["weeks"][-1]["checkin"] == 75


def test_withdrawing_consent_deletes_everything(wa, core):
    consent(wa)
    paths = wa.post(f"{API}/standort", json={"enabled": True}).json()["paths"]
    wa.post(paths["ankunft"])
    wa.post(f"{API}/checkin", json={"mood": 3})
    wa.post(f"{API}/einstellungen", json={"notify": True})
    assert wa.delete(API).json() == {"consent": False, "deleted": {"work": 1, "checkins": 1}}
    for table in ("wellbeing_profiles", "wellbeing_work", "wellbeing_checkins"):
        assert core.db.val(f"SELECT count(*) FROM {table}") == 0
    assert wa.post(paths["abfahrt"]).status_code == 404
    assert wa.get(API).json()["consent"] is False


def test_data_is_private_per_person_and_admin_can_switch_the_area_off(wa):
    consent(wa)
    yesterday = (dt.date.today() - dt.timedelta(days=1)).isoformat()
    item = wa.post(f"{API}/arbeit", json={"day": yesterday, "start": "08:00", "end": "16:00"}).json()
    paths = wa.post(f"{API}/standort", json={"enabled": True}).json()["paths"]
    make_user(wa, EMPLOYEE)
    other = login_as(wa.app, EMPLOYEE)
    assert other.get(API).json()["consent"] is False
    other.post(f"{API}/zustimmung", json={"consent": True})
    assert other.get(API).json()["work"]["count"] == 0
    assert other.delete(f"{API}/arbeit/{item['id']}").status_code == 404
    assert other.delete(API).status_code == 200 and wa.get(API).json()["work"]["count"] == 1

    wa.put("/api/settings", json={"social_wellbeing": "0"})
    assert wa.get(API).json() == {"allowed": False}
    assert wa.post(f"{API}/checkin", json={"mood": 3}).status_code == 403
    assert wa.post(paths["ankunft"]).status_code == 404
    assert wa.get("/api/whatsapp/meta").json()["wellbeing"] is False


def test_weekly_reminder_is_optional_and_says_nothing_about_health(wa, core, monkeypatch):
    consent(wa)
    sunday_evening = float(calendar.timegm((2026, 11, 15, 18, 0, 0)))
    monkeypatch.setattr(store, "wall_now", lambda: sunday_evening)
    assert wellbeing.run_due(core) == 0, "ausgeschaltet, solange es niemand einschaltet"
    wa.post(f"{API}/einstellungen", json={"notify": True})
    monkeypatch.setattr(store, "wall_now", lambda: sunday_evening - 86400)
    assert wellbeing.run_due(core) == 0, "nur sonntags"
    monkeypatch.setattr(store, "wall_now", lambda: sunday_evening)
    assert wellbeing.run_due(core) == 1 and wellbeing.run_due(core) == 0
    note = core.db.one("SELECT * FROM notifications ORDER BY id DESC")
    assert note["text"] == "Ihr Wochenrückblick ist da. Wenn Sie mögen, schauen Sie kurz hinein."
    assert note["link"] == "#/whatsapp/befinden"


def test_telegram_points_to_the_app_and_never_sends_values(config):
    from aegis.db import now as db_now
    from aegis.security import hash_password
    from tests.conftest import standalone_core
    from tests.test_telegram import FakeTelegram, update

    tg = FakeTelegram()
    core = standalone_core(config, httpx.MockTransport(tg))
    try:
        core.db.x("INSERT INTO users(email, name, password_hash, role, created_at, telegram_chat_id) VALUES(?,?,?,?,?,?)",
                  ("robin@firma.de", "Robin Falk", hash_password("Sehr-Geheim-2026"), "admin", db_now(), "111"))
        for key, value in {"telegram_bot_token": "TEST-TOKEN", "telegram_enabled": "1", "llm_provider": "demo",
                           "public_base_url": "https://aegis.example"}.items():
            core.set(key, value)

        async def scenario():
            await core.telegram.start(poll=False)
            await core.telegram.handle_update(update("/whatsapp befinden"))

        asyncio.run(scenario())
        text = tg.texts[-1]
        assert "nur in Ægis selbst" in text and "https://aegis.example/#/whatsapp/befinden" in text
        assert "0800 111 0 111" in text and "116 117" in text and "112" in text
    finally:
        core.close()
