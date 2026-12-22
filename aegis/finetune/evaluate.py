"""Automatische Bewertung: Wie nah kommen die Antworten vorher und nachher an die erwartete Antwort?

Bewusst ohne KI-Richter und ohne Zusatzpakete, damit es auf jedem Gerät gleich rechnet und nichts das Gerät
verlässt. Drei Maße, zusammen 0–100 Punkte:

- **Kernaussagen** (50 %): Zahlen, Fristen, Namen in Anführungszeichen, Fachwörter aus der erwarteten Antwort –
  stehen sie in der Antwort? Das ist das, worauf es bei Richtlinien ankommt („zwölf Zeichen“, „eine Stunde“).
- **Wortübereinstimmung** (30 %): F1 über Inhaltswörter (ohne Füllwörter), grob „sagt es dasselbe?“.
- **Reihenfolge** (20 %): ROUGE-L, die längste gemeinsame Wortfolge – belohnt ähnlich formulierte Antworten.

Die Punktzahl ersetzt kein Lesen, macht aber Läufe vergleichbar: gleicher Datensatz, gleiche Testfragen.
"""
from __future__ import annotations

import re
import unicodedata

STOP = set("""
a ab aber alle allem allen aller alles als also am an ander andere anderem anderen anderer anderes auch auf aus bei
beim bin bis bist da dabei damit dann das dass dein deine dem den denn der des dessen dich die dies diese diesem
diesen dieser dieses dir doch dort du durch ein eine einem einen einer eines er es etwa euch euer für gegen hat
hatte haben hier hin ich ihm ihn ihnen ihr ihre im in ins ist ja jede jedem jeden jeder jedes jetzt kann kein keine
können man mehr mein meine mit muss müssen nach nicht noch nun nur ob oder ohne sehr sein seine sich sie sind so
soll sollte sollten über um und uns unser unter vom von vor war waren was weil wenn wer werden wie wir wird wo zu
zum zur zwar the and of to is in it for on with as be or you your please bitte immer
""".split())

NUMBER_WORDS = {
    "null": "0", "eins": "1", "ein": "1", "eine": "1", "einer": "1", "zwei": "2", "drei": "3", "vier": "4",
    "fünf": "5", "sechs": "6", "sieben": "7", "acht": "8", "neun": "9", "zehn": "10", "elf": "11", "zwölf": "12",
    "fünfzehn": "15", "zwanzig": "20", "dreißig": "30", "hundert": "100",
}
WORD = re.compile(r"[\wäöüß]+", re.I)
QUOTED = re.compile(r"[„\"“»«']([^„\"“»«']{2,60})[\"“”»«']")


def _norm(text: str) -> str:
    return unicodedata.normalize("NFC", (text or "").lower())


def words(text: str) -> list[str]:
    out = []
    for w in WORD.findall(_norm(text)):
        w = NUMBER_WORDS.get(w, w)
        if w not in STOP and (len(w) > 2 or w.isdigit()):
            out.append(w[:-1] if len(w) > 5 and w.endswith(("n", "s", "e")) else w)  # grobe Grundform
    return out


def key_facts(expected: str) -> list[str]:
    """Kernaussagen der erwarteten Antwort: Zahlen (auch ausgeschrieben), Zitate, lange Fachwörter."""
    text = _norm(expected)
    facts: list[str] = []
    for match in QUOTED.findall(expected or ""):
        facts.append(_norm(match).strip())
    for w in WORD.findall(text):
        if w.isdigit() or w in NUMBER_WORDS and NUMBER_WORDS[w] not in ("1",):
            facts.append(NUMBER_WORDS.get(w, w))
        elif len(w) >= 9 and w not in STOP:  # Komposita wie „Passwort-Manager“, „Serverräume“
            facts.append(w)
    seen: set[str] = set()
    return [f for f in facts if not (f in seen or seen.add(f))][:12]


def _fact_hit(fact: str, answer_text: str, answer_words: set[str]) -> bool:
    if fact.isdigit():
        return fact in answer_words or re.search(rf"\b{fact}\b", answer_text) is not None
    if " " in fact:
        return fact in answer_text
    return fact in answer_text or fact[:-1] in answer_words


def _f1(a: list[str], b: list[str]) -> float:
    if not a or not b:
        return 0.0
    common = 0
    pool = list(b)
    for w in a:
        if w in pool:
            pool.remove(w)
            common += 1
    if not common:
        return 0.0
    p, r = common / len(a), common / len(b)
    return 2 * p * r / (p + r)


def _rouge_l(a: list[str], b: list[str]) -> float:
    if not a or not b:
        return 0.0
    prev = [0] * (len(b) + 1)
    for x in a:
        cur = [0]
        for j, y in enumerate(b, 1):
            cur.append(prev[j - 1] + 1 if x == y else max(prev[j], cur[j - 1]))
        prev = cur
    lcs = prev[-1]
    if not lcs:
        return 0.0
    p, r = lcs / len(a), lcs / len(b)
    return 2 * p * r / (p + r)


def score(expected: str, answer: str) -> dict:
    """0–100 Punkte plus Einzelwerte und welche Kernaussagen getroffen bzw. verfehlt wurden."""
    exp_w, ans_w = words(expected), words(answer)
    ans_text = " ".join(WORD.findall(_norm(answer)))
    ans_text_raw = _norm(answer)
    ans_set = set(ans_w) | {NUMBER_WORDS.get(w, w) for w in WORD.findall(ans_text)}
    facts = key_facts(expected)
    hit = [f for f in facts if _fact_hit(f, ans_text_raw, ans_set)]
    fact_rate = len(hit) / len(facts) if facts else None
    f1 = _f1(ans_w, exp_w)
    rouge = _rouge_l(ans_w, exp_w)
    if fact_rate is None:
        total = 0.6 * f1 + 0.4 * rouge
    else:
        total = 0.5 * fact_rate + 0.3 * f1 + 0.2 * rouge
    return {"score": round(100 * total), "facts": round(100 * fact_rate) if fact_rate is not None else None,
            "f1": round(100 * f1), "rouge": round(100 * rouge), "hit": hit,
            "missed": [f for f in facts if f not in hit]}


def summarize(items: list[dict]) -> dict:
    """items: [{"expected", "before", "after"}] → Durchschnitt vorher/nachher, Gewinner je Frage."""
    rows = []
    for item in items:
        before = score(item.get("expected", ""), item.get("before", ""))
        after = score(item.get("expected", ""), item.get("after", ""))
        rows.append({"before": before, "after": after, "delta": after["score"] - before["score"]})
    if not rows:
        return {"count": 0, "before": 0, "after": 0, "delta": 0, "better": 0, "worse": 0, "rows": []}
    avg_b = round(sum(r["before"]["score"] for r in rows) / len(rows))
    avg_a = round(sum(r["after"]["score"] for r in rows) / len(rows))
    return {"count": len(rows), "before": avg_b, "after": avg_a, "delta": avg_a - avg_b,
            "better": sum(1 for r in rows if r["delta"] > 5), "worse": sum(1 for r in rows if r["delta"] < -5),
            "rows": rows}


def verdict(summary: dict) -> str:
    if not summary.get("count"):
        return ""
    d = summary["delta"]
    if d >= 25:
        return "Deutlich besser – das Modell hat die Inhalte gelernt."
    if d >= 10:
        return "Spürbar besser. Mehr oder genauere Beispiele holen noch mehr heraus."
    if d > -5:
        return "Kaum Unterschied. Mehr Beispiele, „Gründlich“ oder DoRA probieren."
    return "Schlechter als vorher – vermutlich überangepasst. Weniger Durchläufe oder kleinere Lernrate wählen."
