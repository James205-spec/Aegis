"""Befinden: Selbstbeobachtung aus den eigenen Nachrichten und den eigenen Arbeitszeiten.

Wofür: Wer möchte, sieht hier, wie sich Ton und Belastung in den **eigenen** Nachrichten über die Wochen verändern,
und kann das mit den eigenen Arbeitszeiten vergleichen. Das ist ein Tagebuch in Zahlen, keine Diagnose.

Grundsätze, die im Code stehen und nicht nur in der Oberfläche:

* **Nur eigene Nachrichten.** Was andere schreiben, fließt nie ein. Über andere Personen sagt dieser Bereich nichts.
* **Ohne KI-Anbieter.** Ausgewertet wird mit festen Wortlisten auf dem eigenen Gerät. Kein Text und keine Kennzahl
  geht an ein Sprachmodell, an Telegram oder in eine Mitteilung.
* **Nur mit Zustimmung.** Ohne ausdrückliche Zustimmung rechnet Ægis nichts. Wer sie zurückzieht, löscht alles.
* **Arbeitszeit ohne Ortsdaten.** Das iPhone erkennt selbst, ob es am Arbeitsort ist (Kurzbefehle-Automation), und
  meldet nur „angekommen“ oder „gegangen“. Koordinaten kommen nie bei Ægis an und werden nie gespeichert.
* **Hilfe statt Urteil.** Klingt etwas nach großer Not, zeigt Ægis deutlich, wo es sofort Hilfe gibt.

Zeitstempel sind wie im übrigen WhatsApp-Agenten Wanduhr-Sekunden (Ortszeit als UTC).
"""
from __future__ import annotations

import calendar
import datetime as dt
import hashlib
import re
import secrets
import statistics
from collections import Counter

from ..core import Core
from ..db import now
from . import stats, store
from .store import SocialError

NOTE = ("Selbstbeobachtung, keine Diagnose. Ægis zählt Wörter in Ihren eigenen Nachrichten und kann nicht beurteilen, "
        "wie es Ihnen wirklich geht. Ironie, Zitate und alles, was Sie nicht schreiben, sieht es nicht.")
HELP = [
    {"name": "TelefonSeelsorge", "contact": "0800 111 0 111", "tel": "08001110111",
     "text": "Rund um die Uhr, kostenlos und anonym. Auch 0800 111 0 222 oder im Chat auf telefonseelsorge.de."},
    {"name": "Ärztlicher Bereitschaftsdienst", "contact": "116 117", "tel": "116117",
     "text": "Hilft auch bei seelischen Krisen und vermittelt Termine für die psychotherapeutische Sprechstunde."},
    {"name": "Notruf", "contact": "112", "tel": "112",
     "text": "Wenn Sie in akuter Gefahr sind oder sich selbst nicht mehr sicher fühlen."},
]
MIN_WEEK = 5          # so viele eigene Nachrichten braucht eine Woche für einen Wert
SMOOTH = 6            # dämpft Wochen mit wenigen Treffern Richtung 50
MAX_WEEKS = 26
MAX_SESSION = 18 * 3600
STALE_DAYS = 14
MOODS = {1: "sehr schlecht", 2: "eher schlecht", 3: "mittel", 4: "eher gut", 5: "sehr gut"}
EVENTS = {"ankunft": "ankunft", "kommen": "ankunft", "arrive": "ankunft", "start": "ankunft",
          "abfahrt": "abfahrt", "gehen": "abfahrt", "leave": "abfahrt", "ende": "abfahrt"}

POSITIVE = re.compile(
    r"\b(freu\w*|gefreut|schön\w*|super|toll\w*|mega|geil\w*|glücklich\w*|dankbar|stolz|entspannt\w*|erholt|"
    r"gut gelaunt|gute laune|läuft gut|läuft bei|(?:endlich|viel|alles|es|das) geschafft|hat geklappt|klingt gut|"
    r"lieb dich|liebe dich|hab dich lieb|vorfreude|lecker|genial|perfekt|wunderbar|herrlich|spaß|lustig|gelacht|"
    r"ausgeschlafen|motiviert|zufrieden|erleichtert|geht mir gut|gehts mir gut|mir gehts gut|mir geht es gut|"
    r"richtig gut|echt gut|sehr gut|war gut|tat gut|tut gut)\b|[😊😄😁🥰😍🎉👍😂🤣🙂😃🥳💪😌☀❤]", re.I)
NEGATIVE = re.compile(
    r"\b(nervt|genervt|wütend|sauer|enttäuscht|frustriert|scheiß\w*|kacke|beschissen|schlimm|furchtbar|ätzend|"
    r"kotzt mich an|hab(?:e)? die schnauze voll|zum kotzen)\b|[😔😞😢😭😩😫😓😣🙁☹😟💔😰😥]", re.I)
CATEGORIES: dict[str, tuple[str, re.Pattern]] = {
    "erschoepfung": ("Erschöpfung", re.compile(
        r"\b(müde|todmüde|hundemüde|erschöpft|kaputt|ausgelaugt|ausgebrannt|platt|fix und fertig|"
        r"(?:völlig|total|so|echt|richtig) fertig|keine kraft|keine energie|kann nicht mehr|bin am ende|am limit)\b", re.I)),
    "schlaf": ("Schlaf", re.compile(
        r"\b((?:schlecht|kaum|nicht|wenig|nix) geschlafen|nicht (?:mehr )?(?:ein|durch)?schlafen|wach gelegen|"
        r"lieg\w* wach|schlaflos\w*|albtr[aä]um\w*|seit \d+ uhr wach)\b", re.I)),
    "antrieb": ("Antrieb", re.compile(
        r"\b(keine lust(?! auf (?:leute|menschen|party|feiern))|kein(?:en)? bock|kein(?:en)? antrieb|keine motivation|nicht aus dem bett|"
        r"kriege? nichts (?:hin|gebacken|auf die reihe)|schaff\w* (?:es|das) (?:heute |grad |gerade |einfach )*nicht|"
        r"nicht aufraffen|alles egal|ist mir egal|zu nichts lust)\b", re.I)),
    "niedergeschlagen": ("Niedergeschlagenheit", re.compile(
        r"\b(traurig\w*|niedergeschlagen|bedrückt|deprimiert|depri\w*|depressiv\w*|(?:bin|so|ziemlich|total|echt) down|"
        r"(?:fühl\w* mich|innerlich|alles) leer|hoffnungslos|sinnlos|wertlos|versager|geheult|heulen|geweint|weinen|"
        r"geht mir (?:gar |echt |grad |gerade |heute )*(?:nicht gut|schlecht|beschissen|mies)|"
        r"gehts mir (?:gar |echt |grad |gerade |heute )*(?:nicht gut|schlecht)|"
        r"mir gehts? (?:es )?(?:gar |echt |grad |gerade |heute )*(?:nicht gut|schlecht)|"
        r"(?:schlecht|mies) drauf|einsam|verzweifelt)\b", re.I)),
    "rueckzug": ("Rückzug", re.compile(
        r"\b(will (?:niemanden|keinen) sehen|mag (?:niemanden|keinen) sehen|muss (?:leider |heute )*absagen|"
        r"sag\w* (?:leider |heute |lieber )*ab|bleib\w* (?:lieber |heute |einfach )*(?:zuhause|zu hause|daheim|im bett)|"
        r"brauch\w* (?:meine |einfach |grad |gerade |nur )*ruhe|lieber allein\w*|"
        r"keine lust auf (?:leute|menschen|party|feiern)|kann (?:heute |leider |doch )*nicht kommen)\b", re.I)),
    "arbeit": ("Arbeitsdruck", re.compile(
        r"\b(überstunden|(?:zu|so) viel arbeit|arbeit nervt|arbeit ist (?:so |echt |grad |gerade )*(?:stressig|anstrengend|"
        r"viel|die hölle)|stress\w*|überfordert|überlastet|unter druck|deadline\w*|länger arbeiten|noch arbeiten|"
        r"bis spät|chef nervt|doppelschicht|keine pause|durchgearbeitet|am wochenende arbeiten)\b", re.I)),
    "anspannung": ("Anspannung & Sorgen", re.compile(
        r"\b(angst|panik\w*|sorgen|sorge mich|grüble|grübel\w*|gedankenkarussell|unruhig|nervös|angespannt|kopfkino|"
        r"herzrasen)\b", re.I)),
}
CATEGORY_LABELS = {key: label for key, (label, _pattern) in CATEGORIES.items()}
CRISIS = re.compile(
    r"(nicht mehr leben|will nicht mehr (?:da sein|aufwachen)|nicht mehr aufwachen|mich umbringen|bring mich um\b|"
    r"mich umzubringen|mir das leben nehmen|mir (?:et)?was antun|suizid\w*|selbstmord\w*|will sterben|"
    r"wäre? (?:ich )?(?:lieber|besser) tot|besser dran ohne mich|ohne mich besser dran|allem ein ende|"
    r"hat (?:doch )?alles keinen sinn|alles keinen sinn mehr|mich (?:selbst )?verletz\w*|ritze? mich)", re.I)
NEGATION = re.compile(r"\b(nicht|kein\w*|nie|niemals|ohne)(?:\s+\w+){0,2}\s+$", re.I)


def allowed(core: Core, user: dict | None) -> bool:
    return store.allowed(core, user) and core.get_bool("social_wellbeing")


# --- Text auswerten --------------------------------------------------------------------
def _negated(text: str, start: int) -> bool:
    return bool(NEGATION.search(text[max(0, start - 40):start]))


def score_text(text: str) -> dict:
    """Zählt Treffer in einem Text: positiv, negativ, Belastungsthemen, Krisenformulierung."""
    text = re.sub(r"\s+", " ", text or "")
    pos = neg = 0
    for match in POSITIVE.finditer(text):
        if _negated(text, match.start()):
            neg += 1  # „nicht so toll“
        else:
            pos += 1
    for match in NEGATIVE.finditer(text):
        if not _negated(text, match.start()):
            neg += 1
    cats: Counter = Counter()
    for key, (_label, pattern) in CATEGORIES.items():
        for match in pattern.finditer(text):
            if not _negated(text, match.start()):
                cats[key] += 1
    neg += sum(cats.values())
    return {"pos": pos, "neg": neg, "cats": cats, "crisis": bool(CRISIS.search(text))}


def own_text(row: dict) -> str:
    return f"{row.get('text') or ''} {row.get('transcript') or ''}".strip()


# --- Zeit ---------------------------------------------------------------------------------
def _date(ts: float) -> dt.date:
    return dt.datetime.fromtimestamp(ts, dt.timezone.utc).date()


def _monday(day: dt.date) -> dt.date:
    return day - dt.timedelta(days=day.weekday())


def _week_label(monday: dt.date) -> str:
    return monday.strftime("%d.%m.")


def _wall(day: dt.date, hour: int = 0, minute: int = 0) -> float:
    return float(calendar.timegm((day.year, day.month, day.day, hour, minute, 0)))


# --- Zustimmung, Einstellungen, Löschen --------------------------------------------------------
def profile(core: Core, user: dict) -> dict:
    row = core.db.one("SELECT * FROM wellbeing_profiles WHERE user_id = ?", (user["id"],))
    return row or {"user_id": user["id"], "consent_at": None, "tracking": 0, "token_hash": "", "token_at": None,
                   "notify": 0, "notified_at": None}


def _save(core: Core, user: dict, **fields) -> dict:
    current = profile(core, user)
    current.update(fields)
    core.db.x("INSERT INTO wellbeing_profiles(user_id, consent_at, tracking, token_hash, token_at, notify, notified_at, "
              "updated_at) VALUES(?,?,?,?,?,?,?,?) ON CONFLICT(user_id) DO UPDATE SET consent_at = excluded.consent_at, "
              "tracking = excluded.tracking, token_hash = excluded.token_hash, token_at = excluded.token_at, "
              "notify = excluded.notify, notified_at = excluded.notified_at, updated_at = excluded.updated_at",
              (user["id"], current["consent_at"], int(current["tracking"]), current["token_hash"], current["token_at"],
               int(current["notify"]), current["notified_at"], now()))
    return profile(core, user)


def _consented(core: Core, user: dict) -> dict:
    prof = profile(core, user)
    if not prof["consent_at"]:
        raise SocialError("Bitte stimmen Sie zuerst der Auswertung zu.")
    return prof


def give_consent(core: Core, user: dict) -> None:
    if not profile(core, user)["consent_at"]:
        _save(core, user, consent_at=now())
        core.audit("wellbeing_consent", "erteilt", user)


def delete_all(core: Core, user: dict) -> dict:
    """Zustimmung zurückziehen: Arbeitszeiten, Selbsteinschätzungen, Zugang des iPhones und Einstellungen löschen."""
    counts = {"work": core.db.val("SELECT count(*) FROM wellbeing_work WHERE user_id = ?", (user["id"],)) or 0,
              "checkins": core.db.val("SELECT count(*) FROM wellbeing_checkins WHERE user_id = ?", (user["id"],)) or 0}
    with core.db.tx():
        core.db.x("DELETE FROM wellbeing_work WHERE user_id = ?", (user["id"],))
        core.db.x("DELETE FROM wellbeing_checkins WHERE user_id = ?", (user["id"],))
        core.db.x("DELETE FROM wellbeing_profiles WHERE user_id = ?", (user["id"],))
    core.audit("wellbeing_deleted", "Zustimmung zurückgezogen, alles gelöscht", user)
    return counts


def set_notify(core: Core, user: dict, enabled: bool) -> None:
    _consented(core, user)
    _save(core, user, notify=int(bool(enabled)))


# --- Arbeitszeiten ---------------------------------------------------------------------------
def _hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def enable_tracking(core: Core, user: dict) -> str:
    """Schaltet die Meldungen vom iPhone ein und liefert den Zugangscode – einmalig, gespeichert wird nur sein Hash."""
    _consented(core, user)
    token = secrets.token_urlsafe(24)
    _save(core, user, tracking=1, token_hash=_hash(token), token_at=now())
    core.audit("wellbeing_tracking", "eingeschaltet", user)
    return token


def disable_tracking(core: Core, user: dict) -> None:
    """Schaltet die Meldungen ab. Der Zugangscode ist danach wertlos; eine offene Arbeitszeit wird verworfen."""
    _save(core, user, tracking=0, token_hash="", token_at=None)
    core.db.x("DELETE FROM wellbeing_work WHERE user_id = ? AND end_ts IS NULL", (user["id"],))
    core.audit("wellbeing_tracking", "ausgeschaltet", user)


def report(core: Core, token: str, event: str) -> dict:
    """Meldung der Kurzbefehle-Automation: „ankunft“ oder „abfahrt“. Mehr als das Ereignis kommt nicht an."""
    kind = EVENTS.get((event or "").strip().lower())
    row = core.db.one("SELECT user_id FROM wellbeing_profiles WHERE token_hash = ? AND tracking = 1 AND "
                      "consent_at IS NOT NULL", (_hash(token or ""),)) if token else None
    if not row or not kind:
        raise SocialError("Zugang nicht gefunden.")
    user_id = row["user_id"]
    wall = store.wall_now()
    clock = dt.datetime.fromtimestamp(wall, dt.timezone.utc).strftime("%H:%M")
    open_row = core.db.one("SELECT * FROM wellbeing_work WHERE user_id = ? AND end_ts IS NULL ORDER BY start_ts DESC "
                           "LIMIT 1", (user_id,))
    if open_row and wall - open_row["start_ts"] > MAX_SESSION:
        core.db.x("DELETE FROM wellbeing_work WHERE id = ?", (open_row["id"],))  # Abfahrt nie gemeldet: nicht raten
        open_row = None
    if kind == "ankunft":
        if open_row:
            return {"ok": True, "meldung": "Arbeitsbeginn war schon notiert."}
        core.db.x("INSERT INTO wellbeing_work(user_id, start_ts, source, created_at) VALUES(?,?,?,?)",
                  (user_id, wall, "iphone", now()))
        return {"ok": True, "meldung": f"Arbeitsbeginn {clock} notiert."}
    if not open_row:
        return {"ok": True, "meldung": "Kein offener Arbeitsbeginn – nichts notiert."}
    core.db.x("UPDATE wellbeing_work SET end_ts = ? WHERE id = ?", (wall, open_row["id"]))
    hours = (wall - open_row["start_ts"]) / 3600
    return {"ok": True, "meldung": f"Feierabend {clock} notiert ({hours:.1f} Std.).".replace(".", ",", 1)}


def add_work(core: Core, user: dict, day: str, start: str, end: str) -> dict:
    """Arbeitszeit von Hand nachtragen (Tag JJJJ-MM-TT, Beginn und Ende HH:MM; Ende vor Beginn = nächster Tag)."""
    _consented(core, user)
    try:
        date = dt.date.fromisoformat(day)
        (h1, m1), (h2, m2) = ([int(p) for p in value.split(":")] for value in (start, end))
        begin, finish = _wall(date, h1, m1), _wall(date, h2, m2)
    except (ValueError, TypeError) as exc:
        raise SocialError("Bitte Tag, Beginn und Ende angeben, z. B. 2026-11-12, 08:30, 17:00.") from exc
    if finish <= begin:
        finish += 86400
    if finish - begin > MAX_SESSION:
        raise SocialError("Eine Arbeitszeit kann höchstens 18 Stunden lang sein.")
    if begin > store.wall_now():
        raise SocialError("Der Tag liegt in der Zukunft.")
    work_id = core.db.x("INSERT INTO wellbeing_work(user_id, start_ts, end_ts, source, created_at) VALUES(?,?,?,?,?)",
                        (user["id"], begin, finish, "manuell", now()))
    return {"id": work_id, "start_ts": begin, "end_ts": finish, "source": "manuell"}


def delete_work(core: Core, user: dict, work_id: int | None = None) -> int:
    if work_id is None:
        count = core.db.val("SELECT count(*) FROM wellbeing_work WHERE user_id = ?", (user["id"],)) or 0
        core.db.x("DELETE FROM wellbeing_work WHERE user_id = ?", (user["id"],))
        core.audit("wellbeing_work_deleted", f"{count} Arbeitszeiten", user)
        return count
    if not core.db.one("SELECT id FROM wellbeing_work WHERE id = ? AND user_id = ?", (work_id, user["id"])):
        raise SocialError("Arbeitszeit nicht gefunden.")
    core.db.x("DELETE FROM wellbeing_work WHERE id = ?", (work_id,))
    return 1


def work_rows(core: Core, user: dict) -> list[dict]:
    return core.db.q("SELECT id, start_ts, end_ts, source FROM wellbeing_work WHERE user_id = ? ORDER BY start_ts",
                     (user["id"],))


# --- Selbsteinschätzung -----------------------------------------------------------------------
def checkin(core: Core, user: dict, mood: int, note: str = "") -> dict:
    _consented(core, user)
    if mood not in MOODS:
        raise SocialError("Bitte einen Wert von 1 bis 5 wählen.")
    day = _date(store.wall_now()).isoformat()
    core.db.x("INSERT INTO wellbeing_checkins(user_id, day, mood, note, created_at) VALUES(?,?,?,?,?) "
              "ON CONFLICT(user_id, day) DO UPDATE SET mood = excluded.mood, note = excluded.note",
              (user["id"], day, mood, (note or "").strip()[:500], now()))
    return {"day": day, "mood": mood, "note": (note or "").strip()[:500]}


def checkins(core: Core, user: dict) -> list[dict]:
    return core.db.q("SELECT day, mood, note FROM wellbeing_checkins WHERE user_id = ? ORDER BY day", (user["id"],))


# --- Auswertung ---------------------------------------------------------------------------------
def _pearson(pairs: list[tuple[float, float]]) -> float | None:
    if len(pairs) < 3:
        return None
    xs, ys = [p[0] for p in pairs], [p[1] for p in pairs]
    mx, my = statistics.fmean(xs), statistics.fmean(ys)
    sx = sum((x - mx) ** 2 for x in xs)
    sy = sum((y - my) ** 2 for y in ys)
    if not sx or not sy:
        return None
    return sum((x - mx) * (y - my) for x, y in pairs) / (sx * sy) ** 0.5


def _de(value: float, digits: int = 1) -> str:
    return f"{value:.{digits}f}".replace(".", ",")


def analyze(rows: list[dict], work: list[dict], marks: list[dict], wall: float | None = None) -> dict:
    """Rechnet Wochenwerte, Phasen, Arbeitszeiten, Vergleich und Hinweise. Reine Funktion ohne Datenbank."""
    wall = wall or store.wall_now()
    today = _date(wall)
    this_week = _monday(today)
    own = [r for r in rows if r["is_me"] and r["kind"] != "system"]

    # Nachrichten je Woche
    weekly: dict[dt.date, dict] = {}
    crisis_ts: list[float] = []
    recent_cats: Counter = Counter()
    earlier_cats: Counter = Counter()
    for row in own:
        week = weekly.setdefault(_monday(_date(row["ts"])), {"n": 0, "pos": 0, "neg": 0, "cats": Counter(), "night": 0})
        week["n"] += 1
        hour = dt.datetime.fromtimestamp(row["ts"], dt.timezone.utc).hour
        week["night"] += int(hour < 5)
        text = own_text(row)
        if not text:
            continue
        score = score_text(text)
        week["pos"] += score["pos"]
        week["neg"] += score["neg"]
        week["cats"].update(score["cats"])
        if score["crisis"]:
            crisis_ts.append(row["ts"])
        (recent_cats if wall - row["ts"] <= 30 * 86400 else earlier_cats).update(score["cats"])

    # Arbeitszeit je Woche und Tag
    sessions = [w for w in work if w["end_ts"] and 60 <= w["end_ts"] - w["start_ts"] <= MAX_SESSION]
    work_week: dict[dt.date, dict] = {}
    for item in sessions:
        day = _date(item["start_ts"])
        week = work_week.setdefault(_monday(day), {"hours": 0.0, "days": set(), "late": 0, "longest": 0.0})
        hours = (item["end_ts"] - item["start_ts"]) / 3600
        week["hours"] += hours
        week["days"].add(day)
        week["longest"] = max(week["longest"], hours)
        end = dt.datetime.fromtimestamp(item["end_ts"], dt.timezone.utc)
        week["late"] += int(end.hour >= 19 or end.date() != day)

    # Selbsteinschätzung je Woche
    mark_week: dict[dt.date, list[int]] = {}
    for mark in marks:
        mark_week.setdefault(_monday(dt.date.fromisoformat(mark["day"])), []).append(mark["mood"])

    keys = [*weekly, *work_week, *mark_week]
    first = max(min(keys), this_week - dt.timedelta(weeks=MAX_WEEKS - 1)) if keys else this_week
    weeks: list[dict] = []
    monday = first
    while monday <= this_week:
        data = weekly.get(monday)
        job = work_week.get(monday)
        moods = mark_week.get(monday)
        item = {"key": monday.isoformat(), "label": _week_label(monday), "partial": monday == this_week,
                "n": data["n"] if data else 0, "index": None, "state": None, "pos": 0, "neg": 0, "cats": {}, "rate": None,
                "night": None, "hours": round(job["hours"], 1) if job else None, "work_days": len(job["days"]) if job else 0,
                "late": job["late"] if job else 0, "longest": round(job["longest"], 1) if job else None,
                "checkin": round((statistics.fmean(moods) - 1) * 25) if moods else None}
        if data and data["n"] >= MIN_WEEK:
            hits = data["pos"] + data["neg"]
            item.update(index=round(50 + 50 * (data["pos"] - data["neg"]) / (hits + SMOOTH)), pos=data["pos"],
                        neg=data["neg"], cats=dict(data["cats"]),
                        rate=round(100 * sum(data["cats"].values()) / data["n"], 1),
                        night=round(100 * data["night"] / data["n"]))
        weeks.append(item)
        monday += dt.timedelta(weeks=1)

    valued = [w for w in weeks if w["index"] is not None]
    baseline = round(statistics.median(w["index"] for w in valued)) if len(valued) >= 4 else None
    base_rate = statistics.median(w["rate"] for w in valued) if valued else 0.0
    for week in valued:
        if baseline is None:
            continue
        burden = sum(week["cats"].values())
        heavy = burden >= 3 and week["rate"] >= max(8.0, 1.75 * base_rate)
        if week["index"] <= baseline - 20 or (heavy and week["index"] <= baseline - 8):
            week["state"] = "belastet"
        elif week["index"] <= baseline - 10 or heavy:
            week["state"] = "gedrueckt"
        elif week["index"] >= baseline + 10:
            week["state"] = "gut"
        else:
            week["state"] = "ueblich"

    # Phasen: mindestens zwei gedrückte Wochen in Folge (Wochen ohne Wert unterbrechen nicht)
    phases: list[dict] = []
    run: list[dict] = []
    for week in [*valued, None]:
        if week and week["state"] in ("gedrueckt", "belastet"):
            run.append(week)
            continue
        if len(run) >= 2:
            cats: Counter = Counter()
            for item in run:
                cats.update(item["cats"])
            hours = [w["hours"] for w in run if w["hours"] is not None]
            phases.append({"from": run[0]["key"], "to": run[-1]["key"], "weeks": len(run),
                           "low": min(w["index"] for w in run),
                           "topics": [CATEGORY_LABELS[k] for k, _c in cats.most_common(3)],
                           "hours": round(statistics.fmean(hours), 1) if hours else None,
                           "current": run[-1] is valued[-1]})
        run = []

    last_ts = max((r["ts"] for r in own), default=None)
    stale = round((wall - last_ts) / 86400) if last_ts else None
    current = _current(valued, baseline, stale)

    # Arbeitszeit: Übersicht
    full = [w for w in weeks if w["hours"] is not None and not w["partial"]]
    median_hours = round(statistics.median(w["hours"] for w in full), 1) if full else None
    last_full = full[-1] if full else None
    open_row = next((w for w in reversed(work) if not w["end_ts"] and wall - w["start_ts"] <= MAX_SESSION), None)
    today_hours = sum((w["end_ts"] - w["start_ts"]) / 3600 for w in sessions if _date(w["start_ts"]) == today)
    work_out = {
        "sessions": [{"id": w["id"], "start_ts": w["start_ts"], "end_ts": w["end_ts"], "source": w["source"],
                      "hours": round((w["end_ts"] - w["start_ts"]) / 3600, 1)} for w in sessions[-40:]][::-1],
        "count": len(sessions), "median_hours": median_hours, "weeks": len(full),
        "last_week": last_full["hours"] if last_full and last_full["key"] == (this_week - dt.timedelta(weeks=1)).isoformat() else None,
        "this_week": next((w["hours"] for w in weeks if w["partial"]), None),
        "today_hours": round(today_hours, 1), "open": {"start_ts": open_row["start_ts"]} if open_row else None,
    }

    compare = _compare(weeks)
    crisis_recent = any(wall - ts <= 30 * 86400 for ts in crisis_ts)
    signals = [{"key": key, "label": label, "recent": recent_cats.get(key, 0), "earlier": earlier_cats.get(key, 0)}
               for key, (label, _p) in CATEGORIES.items() if recent_cats.get(key) or earlier_cats.get(key)]
    result = {
        "empty": not own, "messages": len(own), "as_of": last_ts, "stale_days": stale,
        "first_ts": min((r["ts"] for r in own), default=None), "weeks": weeks, "baseline": baseline,
        "current": current, "phases": phases[::-1], "signals": signals, "categories": CATEGORY_LABELS,
        "work": work_out, "compare": compare, "crisis": {"active": crisis_recent},
        "checkins": marks[-60:], "today": next((m for m in marks if m["day"] == today.isoformat()), None),
    }
    result["good"] = _good_contacts(own, weeks)
    result["hints"] = _hints(result, rows, wall)
    return result


def _current(valued: list[dict], baseline: int | None, stale: int | None) -> dict:
    if not valued:
        return {"state": None, "label": "Noch kein Wert", "index": None, "weeks_low": 0,
                "text": f"Für einen Wochenwert braucht Ægis mindestens {MIN_WEEK} eigene Nachrichten in einer Woche."}
    last = valued[-1]
    low = 0
    for week in reversed(valued):
        if week["state"] not in ("gedrueckt", "belastet"):
            break
        low += 1
    out = {"state": last["state"], "index": last["index"], "weeks_low": low, "week": last["key"]}
    if baseline is None:
        out.update(label="Noch kein Vergleich", text="Ab vier Wochen mit Nachrichten vergleicht Ægis jede Woche mit "
                                                    "Ihrem eigenen üblichen Bereich.")
    elif low >= 2:
        out.update(label=f"Seit {low} Wochen unter Ihrem üblichen Bereich",
                   text="Ihre Nachrichten klingen seit einiger Zeit gedrückter als sonst bei Ihnen. Das kann viele "
                        "Gründe haben. Nehmen Sie es als Anlass, kurz bei sich selbst nachzufragen.")
    elif low == 1:
        out.update(label="Unter Ihrem üblichen Bereich",
                   text="Die letzte Woche klang gedrückter als sonst bei Ihnen. Eine einzelne Woche sagt wenig – "
                        "schauen Sie, wie die nächste wird.")
    elif last["state"] == "gut":
        out.update(label="Über Ihrem üblichen Bereich", text="Die letzte Woche klang leichter als sonst bei Ihnen.")
    else:
        out.update(label="In Ihrem üblichen Bereich", text="Die letzte Woche klang so wie meistens bei Ihnen.")
    if stale is not None and stale > STALE_DAYS:
        out["text"] += f" Stand der Chats: vor {stale} Tagen – für ein aktuelles Bild bitte neu exportieren."
    return out


def _compare(weeks: list[dict]) -> dict:
    """Arbeitszeit und Stimmungswert derselben Woche nebeneinander – Beobachtung, keine Ursache."""
    pairs = [(w["hours"], w["index"]) for w in weeks if not w["partial"] and w["hours"] and w["index"] is not None]
    out = {"n": len(pairs), "needed": 4, "enough": len(pairs) >= 4, "r": None, "facts": [], "direction": None,
           "text": "Sobald es vier Wochen gibt, in denen Ægis sowohl Arbeitszeiten als auch genug Nachrichten kennt, "
                   "stehen hier beide nebeneinander."}
    if not out["enough"]:
        return out
    cut = statistics.median(h for h, _i in pairs)
    long_weeks = [i for h, i in pairs if h > cut]
    short_weeks = [i for h, i in pairs if h <= cut]
    r = _pearson(pairs) if len(pairs) >= 6 else None
    out["r"] = round(r, 2) if r is not None else None
    diff = (statistics.fmean(long_weeks) - statistics.fmean(short_weeks)) if long_weeks and short_weeks else 0.0
    if long_weeks and short_weeks:
        out["facts"].append({"label": f"Wochen über {_de(cut)} Std.", "value": round(statistics.fmean(long_weeks)),
                             "weeks": len(long_weeks)})
        out["facts"].append({"label": f"Wochen bis {_de(cut)} Std.", "value": round(statistics.fmean(short_weeks)),
                             "weeks": len(short_weeks)})
    low_hours = [w["hours"] for w in weeks if not w["partial"] and w["hours"] and w["state"] in ("gedrueckt", "belastet")]
    other_hours = [w["hours"] for w in weeks if not w["partial"] and w["hours"] and w["state"] in ("ueblich", "gut")]
    if low_hours and other_hours:
        out["low_hours"] = round(statistics.fmean(low_hours), 1)
        out["other_hours"] = round(statistics.fmean(other_hours), 1)
    if abs(diff) < 5 and (r is None or abs(r) < 0.3):
        out["text"] = ("Bisher zeigt sich kein klarer Zusammenhang zwischen Ihren Arbeitsstunden und dem Ton Ihrer "
                       "Nachrichten.")
    elif diff < 0:
        out["direction"] = "mehr"
        out["text"] = ("In Wochen mit mehr Arbeitsstunden klangen Ihre Nachrichten im Schnitt gedrückter als in "
                       "Wochen mit weniger Stunden.")
    else:
        out["direction"] = "weniger"
        out["text"] = ("In Wochen mit weniger Arbeitsstunden klangen Ihre Nachrichten im Schnitt gedrückter als in "
                       "Wochen mit mehr Stunden.")
    if "low_hours" in out:
        out["text"] += (f" In gedrückten Wochen haben Sie im Schnitt {_de(out['low_hours'])} Std. gearbeitet, "
                        f"sonst {_de(out['other_hours'])} Std.")
    out["text"] += " Das ist eine Beobachtung aus wenigen Wochen und sagt nichts über Ursache und Wirkung."
    return out


def _good_contacts(own: list[dict], weeks: list[dict]) -> list[dict]:
    """Mit wem schreiben Sie in leichteren Wochen mehr als sonst? (nur Familie, Partnerschaft, Freunde)"""
    state = {dt.date.fromisoformat(w["key"]): w["state"] for w in weeks}
    good_weeks = sum(1 for s in state.values() if s == "gut")
    other_weeks = sum(1 for s in state.values() if s in ("ueblich", "gedrueckt", "belastet"))
    if not good_weeks or not other_weeks:
        return []
    good: Counter = Counter()
    other: Counter = Counter()
    names: dict[str, str] = {}
    for row in own:
        if row.get("chat_kind") != "einzel" or row.get("relation") not in stats.SOCIAL_RELATIONS or not row.get("contact_id"):
            continue
        names[row["contact_id"]] = row.get("contact_name") or ""
        which = state.get(_monday(_date(row["ts"])))
        if which == "gut":
            good[row["contact_id"]] += 1
        elif which:
            other[row["contact_id"]] += 1
    out = []
    for contact_id, count in good.most_common():
        if count / good_weeks > 1.25 * (other[contact_id] / other_weeks) and count >= 5:
            out.append({"contact_id": contact_id, "name": names[contact_id]})
    return out[:3]


def _hints(data: dict, rows: list[dict], wall: float) -> list[dict]:
    """Sanfte, konkrete Vorschläge – höchstens fünf, das Wichtigste zuerst."""
    hints: list[dict] = []
    current = data["current"]
    weeks = data["weeks"]
    stale = data["stale_days"]
    fresh = stale is not None and stale <= STALE_DAYS
    recent = {s["key"]: s["recent"] for s in data["signals"]}
    if current["weeks_low"] >= 2 and fresh:
        hints.append({"key": "anhaltend", "icon": "heart", "title": "Sprechen Sie mit jemandem darüber",
                      "text": "Wenn sich das seit zwei Wochen oder länger so anfühlt, wie es klingt, lohnt sich ein "
                              "Gespräch – mit einem Menschen, dem Sie vertrauen, mit Ihrer Hausärztin oder Ihrem Hausarzt "
                              "oder in einer psychotherapeutischen Sprechstunde (Termin über 116 117). Sie müssen damit "
                              "nicht allein bleiben."})
    work = data["work"]
    last, median = work["last_week"], work["median_hours"]
    if last and median and work["weeks"] >= 3 and last >= max(median * 1.2, median + 5):
        hints.append({"key": "arbeit_viel", "icon": "clock", "title": "Letzte Woche war lang",
                      "text": f"{_de(last)} Stunden bei der Arbeit, sonst sind es bei Ihnen um die {_de(median)}. Planen Sie "
                              "diese Woche einen festen Feierabend und einen Abend ganz ohne Termin ein."})
    elif last and median and work["weeks"] >= 3 and last <= median * 0.7:
        hints.append({"key": "arbeit_wenig", "icon": "clock", "title": "Letzte Woche war kürzer als sonst",
                      "text": f"{_de(last)} Stunden bei der Arbeit, sonst sind es bei Ihnen um die {_de(median)}. Falls es "
                              "Ihnen schwerfiel hinzugehen: Das ist kein Versagen. Ein kleiner, fester Anfang am Morgen "
                              "hilft oft mehr als ein großer Vorsatz."})
    if fresh:
        nights = [w["night"] for w in weeks[-2:] if w["night"] is not None]
        usual = [w["night"] for w in weeks[:-2] if w["night"] is not None]
        if recent.get("schlaf", 0) >= 2 or (nights and usual and max(nights) >= 15 and max(nights) >= 2 * statistics.fmean(usual) + 5):
            hints.append({"key": "schlaf", "icon": "moon", "title": "Schlaf im Blick behalten",
                          "text": "Zuletzt schreiben Sie öfter nachts oder über schlechten Schlaf. Eine feste Zeit zum "
                                  "Aufstehen und das Handy abends außer Reichweite sind ein guter erster Schritt. Hält es "
                                  "an, sprechen Sie es ärztlich an."})
        close = _withdrawal(rows, wall)
        if close:
            hints.append({"key": "rueckzug", "icon": "users", "title": f"Melden Sie sich bei {close['name']}",
                          "text": "Mit den Menschen, die Ihnen nahestehen, schreiben Sie gerade deutlich weniger als in "
                                  "den Wochen davor. Ein kurzes „Wie geht's dir?“ reicht.",
                          "contact_id": close["contact_id"]})
        if recent.get("antrieb", 0) + recent.get("erschoepfung", 0) >= 3:
            hints.append({"key": "antrieb", "icon": "spark", "title": "Klein anfangen",
                          "text": "Wenn wenig Kraft da ist: zehn Minuten an die frische Luft, eine einzige Sache von der "
                                  "Liste, etwas Warmes essen. Kleine Schritte zählen."})
    if data["good"]:
        names = " und ".join(g["name"] for g in data["good"][:2])
        hints.append({"key": "guttut", "icon": "sun", "title": "Was Ihnen offenbar guttut",
                      "text": f"In Ihren leichteren Wochen schreiben Sie mehr mit {names}.",
                      "contact_id": data["good"][0]["contact_id"]})
    if stale is not None and stale > STALE_DAYS:
        hints.append({"key": "veraltet", "icon": "upload", "title": "Chats neu exportieren",
                      "text": f"Ihre letzte eigene Nachricht in Ægis ist {stale} Tage alt. Für ein aktuelles Bild bitte die "
                              "wichtigsten Chats noch einmal exportieren – oder die tägliche Selbsteinschätzung nutzen.",
                      "link": "#/whatsapp/import"})
    return hints[:5]


def _withdrawal(rows: list[dict], wall: float) -> dict | None:
    """Deutlich weniger eigene Nachrichten an nahe Menschen als in den acht Wochen davor? Dann: wer am längsten still ist."""
    recent = 0
    before = 0
    last_seen: dict[str, tuple[float, str]] = {}
    for row in rows:
        if row.get("chat_kind") != "einzel" or row.get("relation") not in stats.SOCIAL_RELATIONS or not row.get("contact_id"):
            continue
        seen = last_seen.get(row["contact_id"])
        if not seen or row["ts"] > seen[0]:
            last_seen[row["contact_id"]] = (row["ts"], row.get("contact_name") or "")
        if not row["is_me"]:
            continue
        age = (wall - row["ts"]) / 86400
        if age <= 14:
            recent += 1
        elif age <= 70:
            before += 1
    if before < 40 or recent >= 0.5 * before / 4:
        return None
    quiet = [(ts, cid, name) for cid, (ts, name) in last_seen.items() if wall - ts <= 120 * 86400]
    if not quiet:
        return None
    _ts, contact_id, name = min(quiet)
    return {"contact_id": contact_id, "name": name}


# --- Zusammenspiel ----------------------------------------------------------------------------
def overview(core: Core, user: dict) -> dict:
    from . import service

    prof = profile(core, user)
    base = {"allowed": True, "consent": bool(prof["consent_at"]), "consent_at": prof["consent_at"], "note": NOTE,
            "help": HELP, "moods": MOODS, "is_client": core.sync.is_client(),
            "tracking": {"enabled": bool(prof["tracking"]), "since": prof["token_at"]}, "notify": bool(prof["notify"]),
            "push": core.push.enabled(), "server_url": _server_url(core)}
    if not base["consent"]:
        return base
    return base | analyze(service._rows(core, user), work_rows(core, user), checkins(core, user))


def _server_url(core: Core) -> str:
    """Wohin das iPhone meldet: an den Pi. Die Mac-App ist von außen nicht erreichbar und gleicht mit dem Pi ab."""
    try:
        client = core.sync.client()
    except Exception:  # noqa: BLE001
        client = None
    return (client["url"] if client else core.base_url()).rstrip("/")


def run_due(core: Core) -> int:
    """Einmal in der Woche (sonntags ab 17 Uhr) eine behutsame Mitteilung – nur wer sie selbst eingeschaltet hat.

    Der Text nennt bewusst keinen Wert und keine Einschätzung: Auf dem Sperrbildschirm steht nichts über die Gesundheit.
    """
    if not core.get_bool("social_enabled") or not core.get_bool("social_wellbeing"):
        return 0
    wall = dt.datetime.fromtimestamp(store.wall_now(), dt.timezone.utc)
    if wall.weekday() != 6 or wall.hour < 17:
        return 0
    sent = 0
    for row in core.db.q("SELECT user_id, notified_at FROM wellbeing_profiles WHERE notify = 1 AND consent_at IS NOT NULL"):
        if row["notified_at"] and now() - row["notified_at"] < 5 * 86400:
            continue
        core.db.x("UPDATE wellbeing_profiles SET notified_at = ?, updated_at = ? WHERE user_id = ?",
                  (now(), now(), row["user_id"]))
        core.notify(row["user_id"], "Ihr Wochenrückblick ist da. Wenn Sie mögen, schauen Sie kurz hinein.",
                    link="#/whatsapp/befinden", push=False)
        sent += 1
    return sent
