"""Regelbasierte Auswertung der Chats: nachvollziehbar, ohne KI, mit festen Regeln.

* Gespräch: Nachrichten ohne Pause von 6 Stunden oder mehr. Wer die erste Nachricht schreibt, „meldet sich“.
* Antwortzeit: Zeit vom letzten Beitrag des Gegenübers bis zur ersten eigenen Antwort – nur innerhalb von 24
  Stunden (danach ist es ein neues Gespräch, keine Antwort).
* Kontakttag: ein Tag mit mindestens einer Nachricht in einem Einzelchat.
* Rhythmus: Wie viele Tage liegen üblicherweise zwischen zwei Kontakttagen (Median), und wie lange ist der letzte
  Kontakt her? Das Ziel (alle N Tage) legt der Nutzer je Kontakt fest; sonst gilt die Vorgabe je Beziehung.

Zeitstempel sind Wanduhr-Sekunden (siehe ``parser``): Uhrzeit und Wochentag stimmen so, wie im Telefon.
"""
from __future__ import annotations

import datetime as dt
import statistics
from collections import Counter, defaultdict

from ..agent import charts as chart_service
from . import text as tx
from .store import DEFAULT_TARGET_DAYS, RELATIONS, message_text, wall_now

SESSION_GAP = 6 * 3600
REPLY_WINDOW = 24 * 3600
WEEKDAYS = ["Mo", "Di", "Mi", "Do", "Fr", "Sa", "So"]
MONTHS = ["Jan", "Feb", "Mär", "Apr", "Mai", "Jun", "Jul", "Aug", "Sep", "Okt", "Nov", "Dez"]
RELATION_WEIGHT = {"partner": 3, "familie": 2, "freunde": 2, "bekannte": 1, "arbeit": 0.5, "sonstige": 0.5}
SOCIAL_RELATIONS = ("partner", "familie", "freunde")


def _utc(ts: float) -> dt.datetime:
    return dt.datetime.fromtimestamp(ts, dt.timezone.utc)


def day_key(ts: float) -> str:
    return _utc(ts).strftime("%Y-%m-%d")


def month_key(ts: float) -> str:
    return _utc(ts).strftime("%Y-%m")


def month_label(key: str) -> str:
    year, month = key.split("-")
    return f"{MONTHS[int(month) - 1]} {year[2:]}"


def date_de(ts: float | None) -> str:
    return _utc(ts).strftime("%d.%m.%Y") if ts else ""


def _median(values: list[float]) -> float | None:
    return statistics.median(values) if values else None


def _quantile(values: list[float], q: float) -> float | None:
    if not values:
        return None
    ordered = sorted(values)
    return ordered[min(len(ordered) - 1, int(q * len(ordered)))]


def chart(key: str, title: str, kind: str, labels: list, series: list[dict], unit: str = "") -> dict | None:
    """Diagramm im Layout des Chats (SVG + Tabelle). ``None``, wenn es nichts zu zeigen gibt."""
    if not labels or not any(any(v for v in s["values"]) for s in series):
        return None
    try:
        spec = chart_service.normalize(title, kind, labels, series, unit)
        scene = chart_service.layout(spec)
    except chart_service.ChartError:
        return None
    return {"key": key, "title": spec["title"], "svg": chart_service.to_svg(scene, spec["title"]),
            "table": chart_service.table_rows(spec), "spec": spec}


# --- Bausteine -------------------------------------------------------------------------
def sessions(msgs: list[dict]) -> list[list[dict]]:
    out: list[list[dict]] = []
    last = None
    for message in msgs:
        if last is None or message["ts"] - last >= SESSION_GAP:
            out.append([])
        out[-1].append(message)
        last = message["ts"]
    return out


def turns(msgs: list[dict]) -> list[list[dict]]:
    """Aufeinanderfolgende Nachrichten derselben Seite (Nachrichtensalven)."""
    out: list[list[dict]] = []
    for message in msgs:
        if out and out[-1][-1]["is_me"] == message["is_me"] and message["ts"] - out[-1][-1]["ts"] < SESSION_GAP:
            out[-1].append(message)
        else:
            out.append([message])
    return out


def reply_times(msgs: list[dict]) -> dict[str, list[float]]:
    out: dict[str, list[float]] = {"me": [], "them": []}
    for prev, cur in zip(msgs, msgs[1:]):
        if prev["is_me"] != cur["is_me"]:
            gap = cur["ts"] - prev["ts"]
            if 0 <= gap < REPLY_WINDOW:
                out["me" if cur["is_me"] else "them"].append(gap)
    return out


def _side(msgs: list[dict]) -> dict:
    """Kennzahlen einer Seite (eigene oder fremde Nachrichten)."""
    texts = [m for m in msgs if m["kind"] == "text" and m["text"]]
    word_counts = [len(tx.words(m["text"])) for m in texts]
    emo = Counter(e for m in texts for e in tx.emojis(m["text"]))
    with_emoji = sum(1 for m in texts if tx.emojis(m["text"]))
    laugh = Counter(l for m in texts for l in tx.laughs(m["text"]))
    kinds = Counter(m["kind"] for m in msgs)
    questions = sum(1 for m in texts if "?" in m["text"])
    hours = [0] * 24
    weekdays = [0] * 7
    for m in msgs:
        moment = _utc(m["ts"])
        hours[moment.hour] += 1
        weekdays[moment.weekday()] += 1
    night = sum(hours[0:5])
    spoken = " ".join(message_text(m) for m in msgs if m["kind"] in ("text", "audio", "video"))
    topics = Counter(tx.content_words(spoken))
    return {
        "messages": len(msgs), "texts": len(texts), "words": sum(word_counts),
        "avg_words": round(sum(word_counts) / len(word_counts), 1) if word_counts else 0,
        "median_words": _median(word_counts) or 0,
        "emoji_share": tx.percent(with_emoji, len(texts)), "emojis": emo.most_common(10),
        "laughs": laugh.most_common(5), "question_share": tx.percent(questions, len(texts)),
        "kinds": dict(kinds), "voice_notes": kinds.get("audio", 0), "images": kinds.get("bild", 0),
        "hours": hours, "weekdays": weekdays, "night_share": tx.percent(night, len(msgs)),
        "topics": [w for w, c in topics.most_common(40) if c >= 2][:25],
        "deleted": kinds.get("geloescht", 0), "edited": sum(1 for m in msgs if m.get("edited")),
    }


def _contact_days(msgs: list[dict]) -> list[str]:
    return sorted({day_key(m["ts"]) for m in msgs})


def _typical_gap(days: list[str], horizon_days: int = 365) -> float | None:
    if len(days) < 3:
        return None
    dates = [dt.date.fromisoformat(d) for d in days]
    cutoff = dates[-1] - dt.timedelta(days=horizon_days)
    recent = [d for d in dates if d >= cutoff] or dates
    gaps = [(b - a).days for a, b in zip(recent, recent[1:])]
    return _median(gaps) if gaps else None


def _streak(days: list[str]) -> tuple[int, str]:
    best, current, best_end = 0, 0, ""
    previous = None
    for d in days:
        date = dt.date.fromisoformat(d)
        current = current + 1 if previous and (date - previous).days == 1 else 1
        if current > best:
            best, best_end = current, d
        previous = date
    return best, best_end


def _silence(days: list[str]) -> dict | None:
    if len(days) < 2:
        return None
    dates = [dt.date.fromisoformat(d) for d in days]
    gap, start = max(((b - a).days, a) for a, b in zip(dates, dates[1:]))
    return {"days": gap, "from": start.strftime("%d.%m.%Y"),
            "to": (start + dt.timedelta(days=gap)).strftime("%d.%m.%Y")}


def months_between(first: float, last: float, limit: int = 18) -> list[str]:
    start = _utc(first).replace(day=1)
    end = _utc(last).replace(day=1)
    keys = []
    while start <= end:
        keys.append(start.strftime("%Y-%m"))
        start = (start + dt.timedelta(days=32)).replace(day=1)
    return keys[-limit:]


# --- Einzelchat / Kontakt ----------------------------------------------------------------
def pair_stats(msgs: list[dict], name: str = "Kontakt", target_days: int | None = None) -> dict:
    """Alles über einen Einzelchat (bzw. alle Einzelchats mit einem Kontakt)."""
    msgs = sorted((m for m in msgs if m["kind"] != "system"), key=lambda m: (m["ts"], m["id"]))
    if not msgs:
        return {"empty": True}
    mine = [m for m in msgs if m["is_me"]]
    theirs = [m for m in msgs if not m["is_me"]]
    convs = sessions(msgs)
    started_by_me = sum(1 for s in convs if s[0]["is_me"])
    replies = reply_times(msgs)
    bursts = turns(msgs)
    days = _contact_days(msgs)
    first, last = msgs[0]["ts"], msgs[-1]["ts"]
    now = wall_now()
    since = (now - last) / 86400
    typical = _typical_gap(days)
    streak, streak_end = _streak(days)
    me_side, their_side = _side(mine), _side(theirs)

    def recent(window: int, offset: int = 0) -> int:
        hi, lo = now - offset * 86400, now - (offset + window) * 86400
        return sum(1 for m in msgs if lo <= m["ts"] < hi)

    month_keys = months_between(first, last)
    per_month = {"me": Counter(month_key(m["ts"]) for m in mine), "them": Counter(month_key(m["ts"]) for m in theirs)}
    words_me, words_them = me_side["words"], their_side["words"]
    out = {
        "empty": False, "first_ts": first, "last_ts": last, "days_since": round(since, 1),
        "messages": len(msgs), "me": me_side, "them": their_side,
        "share_me": tx.percent(len(mine), len(msgs)), "word_share_me": tx.percent(words_me, words_me + words_them),
        "sessions": len(convs), "initiated_me": tx.percent(started_by_me, len(convs)),
        "initiated_counts": {"me": started_by_me, "them": len(convs) - started_by_me},
        "reply_me": _median(replies["me"]), "reply_them": _median(replies["them"]),
        "reply_me_p75": _quantile(replies["me"], .75), "reply_them_p75": _quantile(replies["them"], .75),
        "fast_me": tx.percent(sum(1 for r in replies["me"] if r <= 300), len(replies["me"])),
        "fast_them": tx.percent(sum(1 for r in replies["them"] if r <= 300), len(replies["them"])),
        "burst_me": round(statistics.mean(len(b) for b in bursts if b[0]["is_me"]), 1) if mine else 0,
        "burst_them": round(statistics.mean(len(b) for b in bursts if not b[0]["is_me"]), 1) if theirs else 0,
        "contact_days": len(days), "typical_gap": typical, "streak": streak,
        "streak_end": dt.date.fromisoformat(streak_end).strftime("%d.%m.%Y") if streak_end else "",
        "silence": _silence(days), "last_30": recent(30), "prev_30": recent(30, 30), "last_90": recent(90),
        "days_30": len({day_key(m["ts"]) for m in msgs if m["ts"] >= now - 30 * 86400}),
        "days_90": len({day_key(m["ts"]) for m in msgs if m["ts"] >= now - 90 * 86400}),
        "months": [{"key": k, "label": month_label(k), "me": per_month["me"].get(k, 0),
                    "them": per_month["them"].get(k, 0)} for k in month_keys],
        "heatmap": _heatmap(msgs),
    }
    out["status"] = rhythm_status(since, target_days, typical)
    out["charts"] = [c for c in (
        chart("verlauf", "Nachrichten je Monat", "saeulen", [m["label"] for m in out["months"]],
              [{"name": "Sie", "values": [m["me"] for m in out["months"]]},
               {"name": name, "values": [m["them"] for m in out["months"]]}]),
        chart("tageszeit", "Wann geschrieben wird (Uhrzeit)", "linie", [f"{h}" for h in range(24)],
              [{"name": "Sie", "values": me_side["hours"]}, {"name": name, "values": their_side["hours"]}]),
        chart("wochentag", "Nachrichten nach Wochentag", "saeulen", WEEKDAYS,
              [{"name": "Sie", "values": me_side["weekdays"]}, {"name": name, "values": their_side["weekdays"]}]),
        chart("antwortzeit", "Antwortzeit im Median (Minuten)", "balken", ["Sie", name],
              [{"name": "Minuten", "values": [round((out["reply_me"] or 0) / 60, 1),
                                              round((out["reply_them"] or 0) / 60, 1)]}], "Min."),
        chart("medien", "Was geschickt wird", "saeulen", ["Text", "Sprachnachr.", "Bilder", "Videos", "Sticker/GIF"],
              [{"name": side_name, "values": [side["kinds"].get("text", 0), side["kinds"].get("audio", 0),
                                              side["kinds"].get("bild", 0), side["kinds"].get("video", 0),
                                              side["kinds"].get("sticker", 0) + side["kinds"].get("gif", 0)]}
               for side_name, side in (("Sie", me_side), (name, their_side))]),
    ) if c]
    out["dimensions"] = rule_dimensions(out)
    return out


def _heatmap(msgs: list[dict]) -> list[list[int]]:
    grid = [[0] * 24 for _ in range(7)]
    for m in msgs:
        moment = _utc(m["ts"])
        grid[moment.weekday()][moment.hour] += 1
    return grid


RECENCY = {"rhythmus": 1.0, "faellig": 0.5, "ueberfaellig": 0.15, "eingeschlafen": 0.0}


def days_ago(days: float) -> str:
    d = round(days)
    return "heute" if d <= 0 else "gestern" if d == 1 else f"vor {d} Tagen"


def rhythm_status(days_since: float, target: int | None, typical: float | None) -> dict:
    goal = target or 30
    if days_since > 180:
        key, label = "eingeschlafen", "Eingeschlafen"
    elif days_since <= goal:
        key, label = "rhythmus", "Im Rhythmus"
    elif days_since <= 2 * goal:
        key, label = "faellig", "Fällig"
    else:
        key, label = "ueberfaellig", "Überfällig"
    return {"key": key, "label": label, "goal": goal, "typical": typical, "days_since": round(days_since)}


def _scale(value: float | None, low: float, high: float, invert: bool = False) -> int | None:
    if value is None:
        return None
    ratio = (value - low) / (high - low) if high != low else 0
    ratio = max(0.0, min(1.0, ratio))
    return round(100 * (1 - ratio if invert else ratio))


def rule_dimensions(pair: dict) -> list[dict]:
    """Messbare Seiten des Kommunikationsverhaltens des Gegenübers (0–100) – regelbasiert, mit Erklärung."""
    them = pair["them"]
    reply = pair.get("reply_them")
    return [d for d in (
        {"key": "reaktionsfreude", "label": "Reaktionsschnelle", "value": _scale(reply, 60, 6 * 3600, invert=True),
         "basis": f"antwortet im Median nach {tx.human_duration(reply)}", "source": "regel"},
        {"key": "initiative", "label": "Initiative", "value": 100 - pair["initiated_me"] if pair["sessions"] else None,
         "basis": f"beginnt {100 - pair['initiated_me']} % der Gespräche", "source": "regel"},
        {"key": "ausfuehrlichkeit", "label": "Ausführlichkeit", "value": _scale(them["avg_words"], 2, 25),
         "basis": f"{str(them['avg_words']).replace('.', ',')} Wörter je Nachricht", "source": "regel"},
        {"key": "ausdruck", "label": "Emojis & Ausdruck", "value": _scale(them["emoji_share"], 0, 60),
         "basis": f"Emojis in {them['emoji_share']} % der Nachrichten", "source": "regel"},
        {"key": "neugier", "label": "Fragen", "value": _scale(them["question_share"], 0, 40),
         "basis": f"{them['question_share']} % der Nachrichten sind Fragen", "source": "regel"},
    ) if d["value"] is not None]


# --- Eigenes Verhaltensprofil --------------------------------------------------------------
def self_stats(rows: list[dict]) -> dict:
    """Wie schreibe ich – über alle Chats, nach Beziehung aufgeschlüsselt."""
    by_chat: dict[str, list[dict]] = defaultdict(list)
    for row in rows:
        by_chat[row["chat_id"]].append(row)
    mine = [r for r in rows if r["is_me"]]
    if not mine:
        return {"empty": True}
    replies_all: list[float] = []
    replies_rel: dict[str, list[float]] = defaultdict(list)
    init_rel: dict[str, list[int]] = defaultdict(lambda: [0, 0])
    bursts: list[int] = []
    for chat_rows in by_chat.values():
        chat_rows.sort(key=lambda r: (r["ts"], r["id"]))
        if chat_rows[0]["chat_kind"] != "einzel":
            continue
        relation = chat_rows[0].get("relation") or "sonstige"
        rt = reply_times(chat_rows)["me"]
        replies_all += rt
        replies_rel[relation] += rt
        for session in sessions(chat_rows):
            init_rel[relation][0] += int(session[0]["is_me"])
            init_rel[relation][1] += 1
        bursts += [len(t) for t in turns(chat_rows) if t[0]["is_me"]]
    side = _side(mine)
    first, last = min(r["ts"] for r in rows), max(r["ts"] for r in rows)
    month_keys = months_between(first, last)
    per_month: dict[str, Counter] = defaultdict(Counter)
    for r in mine:
        per_month[r.get("relation") or ("gruppe" if r["chat_kind"] == "gruppe" else "sonstige")][month_key(r["ts"])] += 1
    relations = []
    for relation in RELATIONS:
        rel_msgs = [r for r in mine if (r.get("relation") or "sonstige") == relation and r["chat_kind"] == "einzel"]
        if not rel_msgs:
            continue
        rel_side = _side(rel_msgs)
        init = init_rel.get(relation, [0, 0])
        relations.append({
            "key": relation, "label": RELATIONS[relation], "messages": len(rel_msgs),
            "contacts": len({r["contact_id"] for r in rel_msgs}), "avg_words": rel_side["avg_words"],
            "emoji_share": rel_side["emoji_share"], "question_share": rel_side["question_share"],
            "reply": _median(replies_rel.get(relation, [])), "initiated": tx.percent(init[0], init[1]),
            "voice_notes": rel_side["voice_notes"], "night_share": rel_side["night_share"],
        })
    group_count = sum(1 for r in mine if r["chat_kind"] == "gruppe")
    peak = max(range(24), key=lambda h: side["hours"][h])
    evening = sum(side["hours"][18:24])
    morning = sum(side["hours"][5:11])
    chronotype = ("Nachtaktiv" if side["night_share"] >= 20 else "Abendmensch" if evening > 1.4 * morning
                  else "Frühaufsteher" if morning > 1.4 * evening else "Über den Tag verteilt")
    series = [{"name": RELATIONS.get(k, "Gruppen" if k == "gruppe" else k), "values": [per_month[k].get(m, 0) for m in month_keys]}
              for k in sorted(per_month, key=lambda k: -sum(per_month[k].values()))][:7]
    contacts_count = len({r["contact_id"] for r in rows if r.get("contact_id")})
    out = {
        "empty": False, "messages": len(mine), "received": len(rows) - len(mine), "first_ts": first, "last_ts": last,
        "chats": len(by_chat), "contacts": contacts_count, "group_messages": group_count, "me": side,
        "reply": _median(replies_all), "reply_fast": tx.percent(sum(1 for r in replies_all if r <= 300), len(replies_all)),
        "burst": round(statistics.mean(bursts), 1) if bursts else 0, "peak_hour": peak, "chronotype": chronotype,
        "relations": relations, "heatmap": _heatmap(mine),
        "initiated": tx.percent(sum(v[0] for v in init_rel.values()), sum(v[1] for v in init_rel.values())),
    }
    out["charts"] = [c for c in (
        chart("tageszeit", "Ihre Nachrichten nach Uhrzeit", "saeulen", [f"{h}" for h in range(24)],
              [{"name": "Nachrichten", "values": side["hours"]}]),
        chart("verlauf", "Ihre Nachrichten je Monat nach Beziehung", "linie" if len(series) > 1 else "saeulen",
              [month_label(m) for m in month_keys], series),
        chart("beziehungen", "Wem Sie schreiben (Anteil Ihrer Nachrichten)", "anteile",
              [r["label"] for r in relations] + (["Gruppen"] if group_count else []),
              [{"name": "Nachrichten", "values": [r["messages"] for r in relations] + ([group_count] if group_count else [])}]),
        chart("antwort_beziehung", "Ihre Antwortzeit nach Beziehung (Median, Minuten)", "balken",
              [r["label"] for r in relations if r["reply"] is not None],
              [{"name": "Minuten", "values": [round(r["reply"] / 60, 1) for r in relations if r["reply"] is not None]}], "Min."),
        chart("laenge_beziehung", "Wörter je Nachricht nach Beziehung", "balken", [r["label"] for r in relations],
              [{"name": "Wörter", "values": [r["avg_words"] for r in relations]}]),
    ) if c]
    return out


# --- Social-Dashboard ----------------------------------------------------------------------
def overview(contacts: list[dict], rows: list[dict]) -> dict:
    """Kontakt zu Familie und Freunden: Rhythmus, Initiative, Entwicklung, Hinweise und soziale Bilanz."""
    now = wall_now()
    by_contact: dict[str, list[dict]] = defaultdict(list)
    for row in rows:
        if row["chat_kind"] == "einzel" and row.get("contact_id"):
            by_contact[row["contact_id"]].append(row)
    people = []
    for contact in contacts:
        msgs = sorted(by_contact.get(contact["id"], []), key=lambda r: (r["ts"], r["id"]))
        if not msgs:
            people.append({"contact": contact, "empty": True})
            continue
        days = _contact_days(msgs)
        last = msgs[-1]["ts"]
        since = (now - last) / 86400
        recent = [m for m in msgs if m["ts"] >= now - 90 * 86400]
        convs = sessions(recent)
        prev_convs = sessions([m for m in msgs if now - 180 * 86400 <= m["ts"] < now - 90 * 86400])
        replies = reply_times(recent)
        last_30 = sum(1 for m in msgs if m["ts"] >= now - 30 * 86400)
        prev_30 = sum(1 for m in msgs if now - 60 * 86400 <= m["ts"] < now - 30 * 86400)
        days_90 = len({day_key(m["ts"]) for m in recent})
        target = contact["target"]
        expected = 90 / target
        people.append({
            "contact": contact, "empty": False, "last_ts": last, "days_since": round(since, 1),
            "typical_gap": _typical_gap(days), "status": rhythm_status(since, target, _typical_gap(days)),
            "messages": len(msgs), "last_30": last_30, "prev_30": prev_30, "days_30": len({day_key(m["ts"]) for m in msgs if m["ts"] >= now - 30 * 86400}),
            "days_90": days_90, "fulfilment": min(1.0, days_90 / expected) if expected else 1.0,
            "sessions_90": len(convs), "initiated_me_90": tx.percent(sum(1 for s in convs if s[0]["is_me"]), len(convs)),
            "initiated_me_prev": tx.percent(sum(1 for s in prev_convs if s[0]["is_me"]), len(prev_convs)),
            "reply_me": _median(replies["me"]), "reply_them": _median(replies["them"]),
            "voice_90": sum(1 for m in recent if m["kind"] == "audio"),
        })
    active = [p for p in people if not p["empty"]]
    for p in active:  # Bilanz je Kontakt: Rhythmus der letzten 90 Tage und wie es gerade steht
        p["health"] = round(0.6 * p["fulfilment"] + 0.4 * RECENCY.get(p["status"]["key"], 0), 3)
    counted = [p for p in active if p["contact"]["relation"] in SOCIAL_RELATIONS] or active
    weights = [(RELATION_WEIGHT.get(p["contact"]["relation"], 0.5), p["health"]) for p in counted]
    score = round(100 * sum(w * f for w, f in weights) / sum(w for w, _ in weights)) if weights else None
    weeks = _week_series(rows, now)
    hints = _hints(active, rows, now)
    by_relation = []
    for relation, label in RELATIONS.items():
        group = [p for p in active if p["contact"]["relation"] == relation]
        if not group:
            continue
        by_relation.append({
            "key": relation, "label": label, "contacts": len(group),
            "in_rhythm": sum(1 for p in group if p["status"]["key"] == "rhythmus"),
            "messages_30": sum(p["last_30"] for p in group), "days_30": sum(p["days_30"] for p in group),
            "initiated_me": round(statistics.mean(p["initiated_me_90"] for p in group if p["sessions_90"]))
            if any(p["sessions_90"] for p in group) else None,
            "fulfilment": round(100 * statistics.mean(p["fulfilment"] for p in group)),
            "health": round(100 * statistics.mean(p["health"] for p in group)),
        })
    ranking = sorted(active, key=lambda p: -p["last_30"])[:10]
    status_counts = Counter(p["status"]["key"] for p in active)
    charts = [c for c in (
        chart("wochen", "Kontakttage je Woche nach Beziehung (letzte 12 Wochen)", "linie" if len(weeks["series"]) > 1 else "saeulen",
              weeks["labels"], weeks["series"]),
        chart("anteile", "Mit wem Sie in den letzten 90 Tagen schreiben", "anteile",
              [r["label"] for r in by_relation if r["messages_30"] or True],
              [{"name": "Kontakttage", "values": [sum(p["days_90"] for p in active if p["contact"]["relation"] == r["key"])
                                                  for r in by_relation]}]),
        chart("rangliste", "Meiste Nachrichten in den letzten 30 Tagen", "balken",
              [p["contact"]["name"] for p in ranking if p["last_30"]],
              [{"name": "Nachrichten", "values": [p["last_30"] for p in ranking if p["last_30"]]}]),
        chart("initiative", "Wer sich meldet: Anteil der Gespräche, die Sie beginnen (90 Tage)", "balken",
              [p["contact"]["name"] for p in sorted(active, key=lambda p: -p["sessions_90"])[:10] if p["sessions_90"] >= 2],
              [{"name": "Von Ihnen begonnen", "values": [p["initiated_me_90"] for p in sorted(active, key=lambda p: -p["sessions_90"])[:10]
                                                         if p["sessions_90"] >= 2]}], "%"),
    ) if c]
    return {
        "score": score, "people": people, "by_relation": by_relation, "hints": hints, "charts": charts,
        "status_counts": dict(status_counts), "weeks": weeks,
        "heatmap": _heatmap([r for r in rows if r["is_me"] and r["ts"] >= now - 90 * 86400]),
        "score_formula": "Je Kontakt zu 60 %: Kontakttage der letzten 90 Tage geteilt durch die gewünschten "
                         "(90 ÷ Rhythmus), höchstens 100 %; zu 40 %: wie es gerade steht (im Rhythmus 100 %, fällig 50 %, "
                         "überfällig 15 %, eingeschlafen 0 %). Gewichtet: Partnerschaft ×3, Familie und Freunde ×2. "
                         "Gezählt werden nur Familie, Partnerschaft und Freunde (gibt es die nicht: alle).",
        "contacts": len(contacts), "active": len(active),
    }


def _week_series(rows: list[dict], now: float, weeks: int = 12) -> dict:
    start_today = _utc(now).date()
    monday = start_today - dt.timedelta(days=start_today.weekday())
    starts = [monday - dt.timedelta(weeks=i) for i in range(weeks - 1, -1, -1)]
    buckets: dict[str, dict[int, set]] = defaultdict(lambda: defaultdict(set))
    for row in rows:
        if row["chat_kind"] != "einzel" or not row.get("contact_id"):
            continue
        date = _utc(row["ts"]).date()
        index = (date - starts[0]).days // 7
        if 0 <= index < weeks:
            buckets[row.get("relation") or "sonstige"][index].add((row["contact_id"], date))
    series = [{"name": RELATIONS[k], "values": [len(buckets[k][i]) for i in range(weeks)]}
              for k in RELATIONS if k in buckets]
    return {"labels": [s.strftime("%d.%m.") for s in starts], "series": series[:7]}


def _hints(active: list[dict], rows: list[dict], now: float) -> list[dict]:
    hints: list[dict] = []
    for p in active:
        c = p["contact"]
        social = c["relation"] in SOCIAL_RELATIONS
        status = p["status"]["key"]
        typical = p["typical_gap"]
        if status in ("faellig", "ueberfaellig") and (social or status == "ueberfaellig"):
            hints.append({"kind": "melden", "weight": RELATION_WEIGHT.get(c["relation"], .5) * (2 if status == "ueberfaellig" else 1),
                          "contact_id": c["id"], "name": c["name"],
                          "title": f"Bei {c['name']} mal wieder melden",
                          "text": (f"Letzter Kontakt {days_ago(p['days_since'])}, sonst meist alle {round(typical)} Tage. "
                                   f"Ihr Ziel: alle {c['target']} Tage." if typical else
                                   f"Letzter Kontakt {days_ago(p['days_since'])}. Ihr Ziel: alle {c['target']} Tage."),
                          "action": "entwurf", "instruction": "Melde dich mal wieder, frag wie es geht.",
                          "_overdue": p["days_since"] / (c["target"] or 30)})
        if p["sessions_90"] >= 6 and p["initiated_me_90"] >= 80:
            hints.append({"kind": "initiative", "weight": 1.2, "contact_id": c["id"], "name": c["name"],
                          "title": f"Meist melden Sie sich zuerst bei {c['name']}",
                          "text": f"{p['initiated_me_90']} % der Gespräche der letzten 90 Tage haben Sie begonnen."})
        elif p["sessions_90"] >= 6 and p["initiated_me_90"] <= 20 and social:
            hints.append({"kind": "initiative", "weight": 1.4, "contact_id": c["id"], "name": c["name"],
                          "title": f"{c['name']} meldet sich fast immer zuerst",
                          "text": f"Nur {p['initiated_me_90']} % der Gespräche haben Sie begonnen. Ein Anstoß von Ihnen "
                                  "zeigt, dass Ihnen der Kontakt wichtig ist.",
                          "action": "entwurf", "instruction": "Melde dich von dir aus, ohne Anlass, einfach so."})
        if p["reply_me"] and p["reply_them"] and p["reply_me"] > 6 * 3600 and p["reply_them"] < 3600 and social:
            hints.append({"kind": "antwort", "weight": 1.0, "contact_id": c["id"], "name": c["name"],
                          "title": f"{c['name']} wartet länger auf Ihre Antworten",
                          "text": f"Sie antworten im Median nach {tx.human_duration(p['reply_me'])}, {c['name']} Ihnen nach "
                                  f"{tx.human_duration(p['reply_them'])}."})
        if p["prev_30"] >= 30 and p["last_30"] < 0.4 * p["prev_30"] and social:
            hints.append({"kind": "trend", "weight": 1.1, "contact_id": c["id"], "name": c["name"],
                          "title": f"Mit {c['name']} schreiben Sie deutlich weniger",
                          "text": f"{p['last_30']} Nachrichten in den letzten 30 Tagen, davor {p['prev_30']}."})
    mine = [r for r in rows if r["is_me"] and r["ts"] >= now - 90 * 86400]
    night = sum(1 for r in mine if _utc(r["ts"]).hour < 5)
    if len(mine) >= 50 and night / len(mine) >= 0.2:
        hints.append({"kind": "nacht", "weight": 0.6, "title": "Viele Nachrichten mitten in der Nacht",
                      "text": f"{tx.percent(night, len(mine))} % Ihrer Nachrichten der letzten 90 Tage zwischen 0 und 5 Uhr."})
    family = [p for p in active if p["contact"]["relation"] == "familie"]
    if family and all(p["days_30"] == 0 for p in family):
        hints.append({"kind": "familie", "weight": 2.5, "title": "Kein Kontakt zur Familie in den letzten 30 Tagen",
                      "text": "In keinem Familien-Chat gab es in den letzten 30 Tagen eine Nachricht."})
    # Bei gleichem Gewicht zuerst, wer im Verhältnis zum eigenen Ziel am längsten wartet (unabhängig von der Uhrzeit)
    hints.sort(key=lambda h: (-h["weight"], -h.pop("_overdue", 0)))
    return hints[:10]
