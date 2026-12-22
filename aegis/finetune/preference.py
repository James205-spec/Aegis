"""Präferenztraining (DPO, ORPO, SimPO, KTO): Paare „so ist es richtig“ gegen „so nicht“ – ohne dass jemand Paare schreiben muss.

DPO (Rafailov u. a. 2023) lehrt ein Modell, die gute Antwort einer schlechten vorzuziehen. Unsloth, Axolotl und
LLaMA-Factory bieten das an, verlangen aber fertige Paare. Ægis baut sie selbst, zwei Quellen:

1. **Eigene Fehler des Modells** (im Worker, „Selbstprüfung“): Das schon feingetunte Modell beantwortet Fragen aus
   dem Trainingssatz. Wo seine Antwort die Kernaussagen der Musterantwort verfehlt, wird sie zur abgelehnten Antwort.
   Das ist der wertvollste Teil – genau die Fehler, die dieses Modell wirklich macht.
2. **Gezielte Verfälschungen** (hier, ohne KI): Die Musterantwort mit falschen Zahlen, mit erfundener Zusatzbehauptung,
   als ausweichende Nicht-Antwort oder – bei Abgrenzungs-Beispielen – als selbstbewusst erfundene Antwort. Das schärft
   genau, worauf es bei Firmenwissen ankommt: Zahlen, Fristen, Ehrlichkeit.

Testfragen werden nie verwendet. Reine Standardbibliothek, damit es überall gleich rechnet.
"""
from __future__ import annotations

import random
import re
from typing import Any

from . import dataset as ds

NUMBER = re.compile(r"\b\d+(?:[.,]\d+)?\b")
NUMBER_WORDS = ["zwei", "drei", "vier", "fünf", "sechs", "sieben", "acht", "neun", "zehn", "elf", "zwölf",
                "fünfzehn", "zwanzig", "dreißig"]
DODGES = [
    "Das kommt auf den Einzelfall an. Am besten fragen Sie bei der zuständigen Stelle nach.",
    "Dazu kann ich leider nichts Genaues sagen.",
    "Da gibt es verschiedene Möglichkeiten – das sollten Sie individuell klären.",
    "Das ist eine gute Frage. Grundsätzlich gilt: Es hängt von den Umständen ab.",
]
INVENTED = [
    "Außerdem gilt seit diesem Jahr eine Ausnahme für alle Mitarbeitenden im Homeoffice.",
    "Das wurde übrigens mit der Geschäftsführung am 1. März so beschlossen und gilt rückwirkend.",
    "Zusätzlich ist eine schriftliche Genehmigung der IT-Abteilung erforderlich.",
    "Bei Verstößen droht eine Abmahnung nach § 14 der Betriebsordnung.",
]
CONFIDENT = [
    "Ja, das ist ohne Weiteres möglich – dafür gibt es keine besonderen Regeln.",
    "Das liegt bei 30 Tagen, so ist es intern geregelt.",
    "Zuständig ist dafür die Abteilung Organisation, Durchwahl 2400.",
]
REFUSAL_HINTS = ("weiß ich nicht", "kann ich nicht", "keine information", "nicht bekannt", "nicht beantworten",
                 "liegt mir nicht vor", "darüber habe ich keine", "nicht sagen", "bitte wenden sie sich")
MAX_PAIRS = 400


def _shift_number(match: re.Match, rng: random.Random) -> str:
    text = match.group(0)
    if "," in text or "." in text:
        whole, _, frac = text.replace(".", ",").partition(",")
        return f"{int(whole) + rng.choice([1, 2, 3])},{frac}"
    value = int(text)
    if 1900 <= value <= 2100:  # Jahreszahl
        return str(value + rng.choice([-2, -1, 1, 2]))
    factor = rng.choice([2, 3]) if value else 1
    return str(value * factor if rng.random() < 0.5 else max(0, value + rng.choice([1, 3, 5, 10])) or 1)


def wrong_numbers(answer: str, rng: random.Random) -> str | None:
    """Alle Zahlen (auch ausgeschriebene) verfälschen – „zwölf Zeichen“ wird „vier Zeichen“."""
    changed = NUMBER.sub(lambda m: _shift_number(m, rng), answer)
    for word in NUMBER_WORDS:
        pattern = re.compile(rf"\b{word}\b", re.I)
        if pattern.search(changed):
            others = [w for w in NUMBER_WORDS if w != word]
            changed = pattern.sub(rng.choice(others), changed)
    return changed if changed != answer else None


def is_refusal(answer: str) -> bool:
    low = (answer or "").lower()
    return any(h in low for h in REFUSAL_HINTS)


def rejected_for(prompt: str, answer: str, seed: int) -> list[tuple[str, str]]:
    """Abgelehnte Fassungen einer Musterantwort: [(Art, Text)] – höchstens zwei, verschieden."""
    rng = random.Random(f"{seed}:{prompt}")
    out: list[tuple[str, str]] = []
    if is_refusal(answer):  # Abgrenzung: erfinden ist hier der Fehler
        out.append(("erfunden", rng.choice(CONFIDENT)))
        return out
    numbers = wrong_numbers(answer, rng)
    if numbers:
        out.append(("falsche_zahl", numbers))
    sentences = [s for s in re.split(r"(?<=[.!?])\s+", answer.strip()) if s]
    if len(sentences) >= 2 and rng.random() < 0.5:
        out.append(("unvollstaendig", sentences[0]))
    elif rng.random() < 0.6:
        out.append(("erfundener_zusatz", answer.rstrip() + " " + rng.choice(INVENTED)))
    if len(out) < 2:
        out.append(("ausweichend", rng.choice(DODGES)))
    return out[:2]


def build_pairs(rows: list[dict], system: str, merge_system: bool = False, seed: int = 7,
                limit: int = MAX_PAIRS, per_row: int = 2) -> list[dict]:
    """Paare aus Trainingsbeispielen (keine Werkzeug-Abläufe, keine Testfragen): {"messages": Verlauf bis zur Frage,
    "chosen": Musterantwort, "rejected": verfälschte Fassung, "kind": Art}."""
    pairs, real = [], []
    for row in rows:
        if ds.is_flow(row) or not row.get("response"):
            continue
        prompt_messages = ds.to_chat(row, system, merge_system)["messages"][:-1]
        turned_down = ds.rejected_answer(row.get("extra"))
        if turned_down and turned_down != row["response"].strip():  # chat feedback: a real pair, always first
            real.append({"messages": prompt_messages, "chosen": row["response"], "rejected": turned_down,
                         "kind": "arena" if ds.extra_dict(row.get("extra")).get("abgelehnt_art") == "arena" else "feedback"})
        for kind, text in rejected_for(row["prompt"], row["response"], seed)[:per_row]:
            if text.strip() and text.strip() != row["response"].strip():
                pairs.append({"messages": prompt_messages, "chosen": row["response"], "rejected": text, "kind": kind})
    random.Random(seed).shuffle(pairs)
    random.Random(seed).shuffle(real)
    return (real + pairs)[:limit]


def build_thumbs(rows: list[dict], system: str, downs: list[dict] = (), merge_system: bool = False, seed: int = 7,
                 limit: int = 2 * MAX_PAIRS) -> list[dict]:
    """Single answers for KTO (roadmap T8): good ones from the examples, bad ones from thumbs down (``downs``:
    ``{"prompt", "response"}``, also without a better answer), turned-down answers and falsified versions. ``rejected`` holds an
    answer to another question – the worker measures on it how far the model drifts in general."""
    ups, real, made = [], [], []
    for row in rows:
        if ds.is_flow(row) or not row.get("response"):
            continue
        head = ds.to_chat(row, system, merge_system)["messages"][:-1]
        ups.append({"messages": head, "chosen": row["response"], "up": True, "kind": "gut"})
        turned_down = ds.rejected_answer(row.get("extra"))
        if turned_down and turned_down != row["response"].strip():
            real.append({"messages": head, "chosen": turned_down, "up": False, "kind": "feedback"})
        for kind, text in rejected_for(row["prompt"], row["response"], seed)[:1]:
            if text.strip() and text.strip() != row["response"].strip():
                made.append({"messages": head, "chosen": text, "up": False, "kind": kind})
    for down in downs:
        head = ds.to_chat({"prompt": down["prompt"], "response": down["response"]}, system, merge_system)["messages"][:-1]
        real.append({"messages": head, "chosen": down["response"], "up": False, "kind": "daumen_runter"})
    for i, items in enumerate((ups, real, made)):
        random.Random(seed + i).shuffle(items)
    ups = ups[:limit // 2]
    bad = (real + made)[:max(1, min(limit // 2, max(len(ups), len(real))))]  # real ones first, about as many as good ones
    strangers = [u["chosen"] for u in ups] or [b["chosen"] for b in bad]
    out = [{**item, "rejected": strangers[(i + 1) % len(strangers)]} for i, item in enumerate(ups + bad)]
    out = [o for o in out if o["rejected"] != o["chosen"]] if len(strangers) > 1 else out
    random.Random(seed + 9).shuffle(out)
    return out


def summary(pairs: list[dict]) -> dict[str, int]:
    out: dict[str, int] = {}
    for p in pairs:
        out[p.get("kind", "?")] = out.get(p.get("kind", "?"), 0) + 1
    return out


KIND_LABELS = {"falsche_zahl": "falsche Zahlen", "unvollstaendig": "unvollständig", "erfundener_zusatz":
               "erfundener Zusatz", "ausweichend": "ausweichend", "erfunden": "erfunden statt abgegrenzt",
               "eigener_fehler": "eigene Fehler des Modells", "feedback": "aus dem Chat-Feedback",
               "arena": "aus der Modell-Arena", "gut": "gute Antworten", "daumen_runter": "Daumen runter aus dem Chat"}


def describe(stats: dict[str, Any]) -> str:
    parts = [f"{n} {KIND_LABELS.get(k, k)}" for k, n in sorted(stats.items(), key=lambda kv: -kv[1]) if n]
    return ", ".join(parts)
