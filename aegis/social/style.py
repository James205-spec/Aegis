"""Der eigene Schreibstil – gemessen an den eigenen Nachrichten, nicht geraten.

``features`` zählt, was sich zählen lässt (Länge, Kleinschreibung, Satzzeichen, Emojis, Lachen, Abkürzungen,
Begrüßungen, typische Wendungen). ``rules`` macht daraus Sätze, die ein Mensch und ein Sprachmodell verstehen.
``examples`` wählt echte Nachrichten als Vorbilder aus – für einen Kontakt zuerst die an ihn, dazu Paare
„Nachricht des Kontakts → eigene Antwort“. ``match`` prüft einen Entwurf gegen den gemessenen Stil.
"""
from __future__ import annotations

import re
import statistics
from collections import Counter

from . import text as tx
from .stats import sessions, turns

LENGTH_BUCKETS = [(1, 3, "1–3"), (4, 7, "4–7"), (8, 15, "8–15"), (16, 30, "16–30"), (31, 10_000, "31+")]


def _first_letter_lower(text: str) -> bool | None:
    letters = re.search(r"[A-Za-zÄÖÜäöü]", text)
    return letters.group(0).islower() if letters else None


def _ending(text: str) -> str:
    stripped = tx.strip_emojis(text).rstrip()
    if not stripped:
        return "emoji"
    if stripped.endswith(("...", "…")):
        return "dots"
    last = stripped[-1]
    return {"." : "punkt", "!": "ausruf", "?": "frage"}.get(last, "ohne")


def features(rows: list[dict]) -> dict:
    """Stilmerkmale aus eigenen Textnachrichten (``rows``: alle Nachrichten, eigene werden herausgesucht)."""
    mine = [r for r in rows if r["is_me"] and r["kind"] == "text" and r["text"] and not r["text"].startswith("http")]
    if len(mine) < 5:
        return {"enough": False, "messages": len(mine)}
    texts = [r["text"] for r in mine]
    word_counts = [len(tx.words(t)) for t in texts]
    lower = [v for v in (_first_letter_lower(t) for t in texts) if v is not None]
    endings = Counter(_ending(t) for t in texts)
    emo = Counter(e for t in texts for e in tx.emojis(t))
    with_emoji = sum(1 for t in texts if tx.emojis(t))
    emoji_only = sum(1 for t in texts if tx.emojis(t) and not tx.words(t))
    laugh = Counter(l for t in texts for l in tx.laughs(t))
    abbr = Counter(a for t in texts for a in tx.abbreviations(t))
    multi_bang = sum(1 for t in texts if "!!" in t)
    dots = sum(1 for t in texts if "..." in t or "…" in t)
    breaks = sum(1 for t in texts if "\n" in t)
    capitals = sum(1 for t in texts if re.search(r"\b[A-ZÄÖÜ]{3,}\b", t))
    du = sum(len(re.findall(r"\b(du|dir|dich|dein\w*)\b", t, re.I)) for t in texts)
    sie = sum(len(re.findall(r"(?<!^)(?<![.!?]\s)\b(Sie|Ihnen|Ihr\w*)\b", t)) for t in texts)
    vocab_words = [w.lower() for t in texts[-3000:] for w in tx.words(t)][:6000]
    by_chat: dict[str, list[dict]] = {}
    for r in rows:
        by_chat.setdefault(r["chat_id"], []).append(r)
    greetings: Counter = Counter()
    farewells: Counter = Counter()
    bursts: list[int] = []
    for chat_rows in by_chat.values():
        chat_rows = sorted(chat_rows, key=lambda r: (r["ts"], r["id"]))
        for session in sessions(chat_rows):
            opener = next((m for m in session if m["is_me"] and m["kind"] == "text"), None)
            if opener and session[0]["is_me"]:
                phrase = tx.starts_with(opener["text"], tx.GREETINGS)
                if phrase:
                    greetings[phrase] += 1
            closer = next((m for m in reversed(session) if m["is_me"] and m["kind"] == "text"), None)
            if closer:
                phrase = tx.contains_phrase(closer["text"], tx.FAREWELLS)
                if phrase:
                    farewells[phrase] += 1
        bursts += [len(t) for t in turns(chat_rows) if t[0]["is_me"]]
    buckets = [sum(1 for w in word_counts if lo <= w <= hi) for lo, hi, _ in LENGTH_BUCKETS]
    n = len(texts)
    return {
        "enough": True, "messages": n,
        "avg_words": round(statistics.mean(word_counts), 1), "median_words": statistics.median(word_counts),
        "avg_chars": round(statistics.mean(len(t) for t in texts)),
        "short_share": tx.percent(sum(1 for w in word_counts if w <= 3), n),
        "long_share": tx.percent(sum(1 for w in word_counts if w >= 20), n),
        "length_buckets": [{"label": label, "count": count} for (_, _, label), count in zip(LENGTH_BUCKETS, buckets)],
        "lowercase_share": tx.percent(sum(lower), len(lower)),
        "endings": {k: tx.percent(v, n) for k, v in endings.items()},
        "emoji_share": tx.percent(with_emoji, n), "emoji_only_share": tx.percent(emoji_only, n),
        "emojis_per_100": round(100 * sum(emo.values()) / n), "emojis": emo.most_common(12),
        "laughs": laugh.most_common(5), "laugh_share": tx.percent(sum(1 for t in texts if tx.laughs(t)), n),
        "abbreviations": abbr.most_common(10), "multi_bang_share": tx.percent(multi_bang, n),
        "dots_share": tx.percent(dots, n), "linebreak_share": tx.percent(breaks, n),
        "caps_share": tx.percent(capitals, n), "address": "Sie" if sie > du else "du",
        "greetings": greetings.most_common(5), "farewells": farewells.most_common(5),
        "burst": round(statistics.mean(bursts), 1) if bursts else 1.0,
        "phrases": [p for p, _ in tx.ngrams(texts, 3, 3, 8)] + [p for p, _ in tx.ngrams(texts, 2, 4, 10)],
        "vocabulary": round(len(set(vocab_words)) / len(vocab_words), 2) if vocab_words else 0,
    }


def _de(number: float) -> str:
    return str(number).replace(".", ",")


def rules(feat: dict) -> list[str]:
    """Der gemessene Stil in Sätzen – Grundlage für Entwürfe und für die Anzeige."""
    if not feat.get("enough"):
        return []
    out = []
    if feat["lowercase_share"] >= 70:
        out.append(f"Schreibt fast immer klein ({feat['lowercase_share']} % der Nachrichten beginnen klein).")
    elif feat["lowercase_share"] >= 35:
        out.append(f"Mischt Groß- und Kleinschreibung ({feat['lowercase_share']} % beginnen klein).")
    else:
        out.append("Beginnt Nachrichten meist groß und schreibt eher korrekt.")
    period = feat["endings"].get("punkt", 0)
    if period <= 15:
        out.append(f"Setzt am Ende selten einen Punkt (nur {period} %), meist endet die Nachricht ohne Satzzeichen "
                   f"({feat['endings'].get('ohne', 0)} %).")
    elif period >= 45:
        out.append(f"Beendet Nachrichten oft mit Punkt ({period} %).")
    out.append(f"Nachrichten sind im Schnitt {_de(feat['avg_words'])} Wörter lang (Median {_de(feat['median_words'])}); "
               f"{feat['short_share']} % haben höchstens drei Wörter.")
    if feat["burst"] >= 1.6:
        out.append(f"Teilt Gedanken auf mehrere kurze Nachrichten hintereinander auf (im Schnitt {_de(feat['burst'])}).")
    if feat["emoji_share"] >= 10:
        top = " ".join(e for e, _ in feat["emojis"][:5])
        out.append(f"Emojis in {feat['emoji_share']} % der Nachrichten, am häufigsten {top}.")
    elif feat["emoji_share"] > 0:
        out.append(f"Nutzt Emojis sparsam ({feat['emoji_share']} %).")
    else:
        out.append("Nutzt keine Emojis.")
    if feat["laughs"]:
        out.append("Lacht schriftlich mit " + ", ".join(f"„{l}“" for l, _ in feat["laughs"][:3]) + ".")
    if feat["abbreviations"]:
        out.append("Typische Abkürzungen: " + ", ".join(a for a, _ in feat["abbreviations"][:6]) + ".")
    if feat["greetings"]:
        out.append("Begrüßt mit " + " oder ".join(f"„{g}“" for g, _ in feat["greetings"][:3]) + ".")
    if feat["farewells"]:
        out.append("Verabschiedet sich mit " + " oder ".join(f"„{f}“" for f, _ in feat["farewells"][:3]) + ".")
    if feat["multi_bang_share"] >= 8:
        out.append(f"Verstärkt mit mehreren Ausrufezeichen ({feat['multi_bang_share']} %).")
    if feat["dots_share"] >= 8:
        out.append(f"Nutzt gern Auslassungspunkte … ({feat['dots_share']} %).")
    if feat["endings"].get("frage", 0) >= 20:
        out.append(f"Stellt viele Fragen ({feat['endings']['frage']} % enden mit Fragezeichen).")
    if feat["phrases"]:
        out.append("Wiederkehrende Wendungen: " + ", ".join(f"„{p}“" for p in feat["phrases"][:5]) + ".")
    out.append(f"Spricht das Gegenüber mit „{feat['address']}“ an.")
    return out


def _clean_example(text: str) -> str:
    return re.sub(r"\s+", " ", text).strip()[:240]


def examples(rows: list[dict], contact_id: str | None = None, limit: int = 30) -> dict:
    """Echte eigene Nachrichten als Vorbilder: an diesen Kontakt, an dieselbe Beziehung, allgemein – plus Paare."""
    relation = None
    if contact_id:
        relation = next((r.get("relation") for r in rows if r.get("contact_id") == contact_id), None)
    usable = [r for r in rows if r["is_me"] and r["kind"] == "text" and 2 <= len(r["text"]) <= 240
              and not r["text"].startswith("http")]

    def pick(candidates: list[dict], count: int) -> list[str]:
        seen, out = set(), []
        for r in sorted(candidates, key=lambda r: -r["ts"]):
            clean = _clean_example(r["text"])
            key = clean.lower()
            if key in seen:
                continue
            seen.add(key)
            out.append(clean)
            if len(out) >= count:
                break
        return out

    direct = pick([r for r in usable if contact_id and r.get("contact_id") == contact_id], limit // 2)
    same = pick([r for r in usable if relation and r.get("relation") == relation and r.get("contact_id") != contact_id],
                limit // 4)
    general = pick([r for r in usable if r not in direct], limit - len(direct) - len(same))
    pairs = []
    if contact_id:
        chat = sorted((r for r in rows if r.get("contact_id") == contact_id and r["chat_kind"] == "einzel"),
                      key=lambda r: (r["ts"], r["id"]))
        blocks = turns(chat)
        for prev, cur in zip(blocks, blocks[1:]):
            if not prev[0]["is_me"] and cur[0]["is_me"] and cur[0]["ts"] - prev[-1]["ts"] < 6 * 3600:
                theirs = " / ".join(_clean_example(m["text"]) for m in prev if m["kind"] == "text" and m["text"])[:300]
                mine = " / ".join(_clean_example(m["text"]) for m in cur if m["kind"] == "text" and m["text"])[:300]
                if theirs and mine:
                    pairs.append({"kontakt": theirs, "ich": mine})
        pairs = pairs[-12:]
    return {"direct": direct, "relation": same, "general": general, "pairs": pairs}


def match(draft: str, feat: dict) -> dict:
    """Wie gut passt ein Entwurf zum gemessenen Stil? 0–100 mit Begründung (regelbasiert)."""
    if not feat.get("enough") or not draft.strip():
        return {"score": None, "notes": []}
    notes, points, total = [], 0.0, 0.0
    parts = [p for p in re.split(r"\n{2,}|\n", draft) if p.strip()] or [draft]
    word_counts = [len(tx.words(p)) for p in parts]
    avg = statistics.mean(word_counts) if word_counts else 0
    target = feat["avg_words"] or 1
    closeness = max(0.0, 1 - abs(avg - target) / max(target, 4) / 1.5)
    points += 30 * closeness
    total += 30
    if closeness < .5:
        notes.append(f"Länge weicht ab: {_de(round(avg, 1))} statt üblicher {_de(target)} Wörter je Nachricht.")
    lowers = [v for v in (_first_letter_lower(p) for p in parts) if v is not None]
    if lowers:
        share = 100 * sum(lowers) / len(lowers)
        ok = abs(share - feat["lowercase_share"]) <= 40
        points += 20 if ok else 5
        total += 20
        if not ok:
            notes.append("Groß-/Kleinschreibung passt nicht zu Ihrem Stil.")
    periods = 100 * sum(1 for p in parts if _ending(p) == "punkt") / len(parts)
    ok = abs(periods - feat["endings"].get("punkt", 0)) <= 45
    points += 15 if ok else 3
    total += 15
    if not ok:
        notes.append("Satzzeichen am Ende anders als sonst.")
    has_emoji = bool(tx.emojis(draft))
    expect_emoji = feat["emoji_share"] >= 25
    if has_emoji == expect_emoji or 10 <= feat["emoji_share"] < 25:
        points += 20
    else:
        notes.append("Sie nutzen sonst " + ("öfter Emojis." if expect_emoji else "kaum Emojis."))
    total += 20
    signature = {a for a, _ in feat["abbreviations"][:6]} | {l for l, _ in feat["laughs"][:3]} | \
                {g for g, _ in feat["greetings"][:3]}
    used = {w.lower() for w in tx.words(draft)} | set(tx.laughs(draft))
    points += 15 if signature & used or not signature else 8
    total += 15
    return {"score": round(100 * points / total), "notes": notes}
