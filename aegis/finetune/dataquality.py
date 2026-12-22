"""Deeper data checks for fine-tuning datasets (roadmap T10), all without AI and on the device.

- **Near-duplicates** (``fastgleich``): MinHash over character 5-grams finds pairs whose question *and* answer say the same
  with a few letters changed. Pairs with different numbers or codes are different facts and never count.
- **Test-set leakage** (``leck``): a training example that is (almost) a test question, or the same answer to a reworded
  one. The score on such a test question says nothing. Always the training side is reported, the test question stays.
- **Language** (``sprache``): German/English by function words. Reported when an answer is in another language than the
  question, or than nearly all of the dataset.
- **Length outliers** (``ausreisser``) and **format errors** (``format``: chat markers, HTML, open code blocks, placeholders,
  cut-off answers, “as an AI language model”).

``dataset.quality`` merges the findings into its report; ``FinetuneService.fix_quality`` cleans them up.
"""
from __future__ import annotations

import re
import unicodedata
import zlib
from typing import Any, Iterable

import numpy as np

HASHES, BANDS = 64, 16
ROWS = HASHES // BANDS
SHINGLE = 5
SIMILAR = 0.8       # question against question
SAME_ANSWER = 0.85  # answer against answer
MAX_COMPARE = 32    # per example – templates with thousands of alike questions must not take minutes
_PRIME = (1 << 31) - 1
_RNG = np.random.RandomState(20261222)
_A = _RNG.randint(1, _PRIME, HASHES, dtype=np.int64).reshape(-1, 1)
_B = _RNG.randint(0, _PRIME, HASHES, dtype=np.int64).reshape(-1, 1)

LABELS = {"fastgleich": "Fast identische Beispiele", "leck": "Testfrage steckt im Training",
          "sprache": "Falsche Sprache", "ausreisser": "Auffällig lange Antworten", "format": "Formatfehler"}
WEIGHTS = {"fastgleich": 2, "leck": 4, "sprache": 1, "ausreisser": 0.5, "format": 2}
KINDS = tuple(LABELS)


def normal(text: str) -> str:
    text = unicodedata.normalize("NFKC", text or "").lower()
    return re.sub(r"[^\w]+", " ", text).strip()


def shingles(text: str) -> set[int]:
    """Hashed character 5-grams of the normalised text."""
    text = normal(text)
    if len(text) <= SHINGLE:
        return {zlib.crc32(text.encode())} if text else set()
    return {zlib.crc32(text[i:i + SHINGLE].encode()) for i in range(len(text) - SHINGLE + 1)}


def signature(items: set[int]) -> np.ndarray:
    values = np.fromiter((v % _PRIME for v in items), dtype=np.int64, count=len(items))
    return ((_A * values + _B) % _PRIME).min(axis=1)


def jaccard(a: set[int], b: set[int]) -> float:
    if not a or not b:
        return 0.0
    both = len(a & b)
    return both / (len(a) + len(b) - both)


def facts(text: str) -> tuple[str, ...]:
    """Numbers and codes in a text (sums, dates, versions, IP addresses): different ones mean a different fact."""
    return tuple(sorted(t.lower().strip(".,:;") for t in re.findall(r"[^\s]*\d[^\s]*", text or "")))


class Index:
    """MinHash index with locality-sensitive hashing: similar texts land in at least one common bucket."""

    def __init__(self) -> None:
        self.buckets: dict[tuple[int, bytes], list[int]] = {}
        self.items: list[tuple[Any, set[int], np.ndarray]] = []

    @staticmethod
    def _keys(sig: np.ndarray) -> list[tuple[int, bytes]]:
        return [(band, sig[band * ROWS:(band + 1) * ROWS].tobytes()) for band in range(BANDS)]

    def similar(self, items: set[int], minimum: float) -> list[tuple[Any, float]]:
        """Already added texts at least ``minimum`` alike, best first."""
        if not items:
            return []
        found: dict[int, None] = {}
        sig = signature(items)
        for key in self._keys(sig):
            for i in self.buckets.get(key, ()):
                found.setdefault(i)
            if len(found) >= MAX_COMPARE:
                break
        # The share of equal hashes estimates the similarity (within about 0.1): only close ones are counted exactly
        close = [i for i in list(found)[:MAX_COMPARE] if (self.items[i][2] == sig).mean() >= minimum - 0.2]
        scored = [(self.items[i][0], jaccard(items, self.items[i][1])) for i in close]
        return sorted((s for s in scored if s[1] >= minimum), key=lambda s: -s[1])

    def add(self, ref: Any, items: set[int]) -> None:
        if not items:
            return
        sig = signature(items)
        for key in self._keys(sig):
            self.buckets.setdefault(key, []).append(len(self.items))
        self.items.append((ref, items, sig))


# --- Language ---------------------------------------------------------------------------------------------------------
_DE = set("der die das und ist nicht ein eine einen einem einer mit für auf den dem des von zu im in sie ich wir ihr er es "
          "wird werden wurde haben hat sind kann können muss müssen soll bei nach auch oder aber wenn als wie was wo wer "
          "bitte über unter durch vor aus am zum zur dass nur noch schon mehr sich mein dein ihre ihren unser kein keine "
          "gibt welche welcher diese dieser dieses".split())
_EN = set("the and is not a an with for on of to in you i we they he she it will be was were have has are can must should "
          "at by also or but if as how what where who please about under through before from that only still more my your "
          "our no there which this these those do does did would could their them its when why".split())


def language(text: str) -> str:
    """„de“, „en“ or „“ (too short, mixed or something else)."""
    words = re.findall(r"[a-zäöüß]+", (text or "").lower())
    de = sum(w in _DE and w not in _EN for w in words) + 2 * sum(any(c in "äöüß" for c in w) for w in words)
    en = sum(w in _EN and w not in _DE for w in words)
    if max(de, en) < 3 or min(de, en) * 2.5 > max(de, en):
        return ""
    return "de" if de > en else "en"


_WANTS_OTHER = re.compile(r"übersetz|translat|englisch|english|deutsch|german|auf (en|de)\b|in (en|de)\b|vokabel|"
                          r"sprache|language", re.I)
_NAMES = {"de": "deutsch", "en": "englisch"}

# --- Format -----------------------------------------------------------------------------------------------------------
_FORMAT = (
    ("Chat-Marken im Text", re.compile(r"<\|(?:im_start|im_end|eot_id|start_header_id|end_of_text|user|assistant)[^>]*\|>|"
                                       r"\[/?INST\]|<</?SYS>>|</?s>|^#{2,3} (?:Response|Instruction|Input):", re.M)),
    ("HTML-Reste", re.compile(r"</?(?:div|span|p|br|td|tr|li|ul|font|script)\b[^>]*>|&(?:nbsp|amp|quot|lt|gt);", re.I)),
    ("Platzhalter", re.compile(r"\[(?:Ihr |Dein |Your )?(?:Name|Datum|Date|Firma|Company|Betrag|Adresse|einfügen|insert)[^\]]{0,20}\]|"
                               r"\{\{[^}]*\}\}|\bLorem ipsum\b|\bTODO\b|\bXXX+\b", re.I)),
    ("KI-Floskel", re.compile(r"\bals (?:ein(?:e)? )?(?:großes )?(?:KI-?|künstliche )(?:Sprachmodell|Intelligenz|Modell)|"
                              r"\bas an? (?:AI|artificial intelligence|large) (?:language )?model\b", re.I)),
)
_ASKS_FORMAT = re.compile(r"\bhtml\b|xml|vorlage|template|platzhalter|placeholder|markup|quellcode|\bcode\b|snippet", re.I)


def format_error(question: str, answer: str) -> str:
    """What is wrong with the form of an answer („“ = nothing). A question that asks for HTML or a template may get one."""
    asked = bool(_ASKS_FORMAT.search(question))
    without_code = re.sub(r"```.*?```|`[^`]*`", " ", answer, flags=re.S)
    for label, pattern in _FORMAT:
        if pattern.search(without_code) and not (asked and label in ("HTML-Reste", "Platzhalter")):
            return label
    if answer.count("```") % 2:
        return "Codeblock nicht geschlossen"
    last = answer.rstrip().rsplit("\n", 1)[-1]
    if len(last) >= 80 and re.search(r"(?:^|\s)[A-Za-zÄÖÜäöüß]+[,\-–]?$", last) and re.search(r"[.!?:] ", last) and \
            not re.match(r"\s*(?:[-*•|]|\d+[.)])", last) and "›" not in last[-60:]:
        return "bricht mitten im Satz ab"
    return ""


# --- The whole dataset ------------------------------------------------------------------------------------------------
def check(examples: list[dict], skip: Iterable[Any] = ()) -> tuple[dict[str, list], dict[Any, list[str]]]:
    """(ids per kind, reason per id). ``skip``: ids already reported as exact duplicates."""
    skip = set(skip)
    issues: dict[str, list] = {k: [] for k in KINDS}
    notes: dict[Any, list[str]] = {}

    def add(kind: str, ex: dict, note: str) -> None:
        issues[kind].append(ex.get("id"))
        notes.setdefault(ex.get("id"), []).append(note)

    # Click examples (T16) share a few short instructions on purpose; the screen makes the difference, not the words
    rows = [ex for ex in examples if ex.get("id") not in skip and not ("klick" in ex["extra"] if ex.get("extra") else False)]
    tests = [ex for ex in rows if ex.get("split") == "test"]
    train = [ex for ex in rows if ex.get("split") != "test"]
    grams = {id(ex): shingles(ex.get("prompt", "")) for ex in rows}
    said: dict[int, tuple] = {}  # numbers, codes and names of question and answer – computed once per example

    def key(ex: dict) -> tuple:
        if id(ex) not in said:
            said[id(ex)] = (facts(ex.get("prompt", "")), _names(ex.get("prompt", "")), facts(ex.get("response", "")))
        return said[id(ex)]

    # Leakage first: a leaked example is reported once, not again as a near-duplicate
    leaked: set[int] = set()
    if tests:
        index, by_answer = Index(), {}
        for ex in tests:
            index.add(ex, grams[id(ex)])
            if len(normal(ex.get("response", ""))) >= 40:
                by_answer.setdefault(normal(ex["response"]), []).append(ex)
        for ex in train:
            hit = next((t for t, _ in index.similar(grams[id(ex)], SIMILAR)
                        if key(t)[:2] == key(ex)[:2]), None)
            if hit is None:  # same answer, question only reworded
                hit = next((t for t in by_answer.get(normal(ex.get("response", "")), [])
                            if jaccard(grams[id(t)], grams[id(ex)]) >= 0.3), None)
            if hit is not None:
                leaked.add(id(ex))
                add("leck", ex, "fast gleich wie die Testfrage „" + hit.get("prompt", "")[:60] + "“")

    index = Index()
    answers: dict[int, set[int]] = {}
    for ex in train:
        if id(ex) in leaked:
            continue
        for other, _ in index.similar(grams[id(ex)], SIMILAR):
            if key(other) != key(ex):
                continue
            for item in (other, ex):
                if id(item) not in answers:
                    answers[id(item)] = shingles(_answer(item))
            if jaccard(answers[id(other)], answers[id(ex)]) >= SAME_ANSWER:
                add("fastgleich", ex, "fast identisch mit „" + other.get("prompt", "")[:60] + "“")
                break
        else:
            index.add(ex, grams[id(ex)])  # only the first of a group stays as the reference

    known = [(ex, language(ex.get("prompt", "")), language(ex.get("response", ""))) for ex in rows]
    count = {lang: sum(a == lang for _, _, a in known) for lang in ("de", "en")}
    total = sum(count.values())
    main = next((lang for lang, n in count.items() if total >= 20 and n / total >= 0.9), "")
    for ex, asked, answered in known:
        if not answered or _WANTS_OTHER.search(ex.get("prompt", "")):
            continue
        if asked and asked != answered:
            add("sprache", ex, f"Frage {_NAMES[asked]}, Antwort {_NAMES[answered]}")
        elif main and answered != main:
            add("sprache", ex, f"Antwort {_NAMES[answered]}, der Datensatz ist {_NAMES[main]}")

    lengths = np.array([max(1, len(ex.get("response", ""))) for ex in rows], dtype=float)
    if len(rows) >= 30:
        logs = np.log(lengths)
        middle = float(np.median(logs))
        spread = max(0.25, 1.4826 * float(np.median(np.abs(logs - middle))))
        for ex, size, value in zip(rows, lengths, logs):
            if size > 600 and value - middle > 3.5 * spread and size > 4 * np.exp(middle):
                add("ausreisser", ex, f"{int(size)} Zeichen, üblich sind etwa {int(round(np.exp(middle), -1))}")

    for ex in rows:
        problem = format_error(ex.get("prompt", ""), ex.get("response", ""))
        if problem:
            add("format", ex, problem)
    return issues, notes


def _answer(ex: dict) -> str:
    """The answer – for tool flows with the calls: same words around a different call are not the same example."""
    extra = ex.get("extra") or ""
    return ex.get("response", "") + ("\n" + (extra if isinstance(extra, str) else repr(extra)) if '"steps"' in str(extra)
                                     or isinstance(extra, dict) and extra.get("steps") else "")


def _names(text: str) -> tuple[str, ...]:
    """Domains, e-mail addresses, file names and quoted names: exchanged ones make a different question."""
    return tuple(sorted(m.lower() for m in re.findall(r"„[^“]+“|\"[^\"]+\"|[\w.\-]+@[\w.\-]+|[\w\-]+(?:\.[\w\-]+)+", text or "")))
