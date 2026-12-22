"""Keyword side of the knowledge search: German word forms, compounds and typing errors, scored with BM25.

The full-text index of SQLite only knows whole words and word beginnings. German needs more: "Mahngebühr" and "Mahnung",
"Jahresumsatz" and "Umsatz", "Sprechzeiten" and "Sprechstunde". So every question word is first expanded with the words
that really occur in the knowledge base (its own vocabulary – no dictionary, no AI), each with a weight:

    same word 1.0 · same stem 0.9 · compound part 0.4–0.75 · typing error 0.7 (only when nothing else fits)

The passages found this way are then scored with BM25 over all searched databases together, so hits from different
databases are comparable.
"""
from __future__ import annotations

import bisect
import functools
import math
import posixpath
import re
import unicodedata
from collections import Counter
from collections.abc import Iterable, Mapping

_TOKEN = re.compile(r"[^\W_]+")
_SUFFIXES = ("ungen", "innen", "enden", "ende", "ung", "ern", "end", "est", "en", "em", "er", "es", "st", "e", "n",
             "s", "t")
MIN_PART = 4        # letters a compound part needs at least
HEAD = 5            # shared first letters of two related compounds
TYPO = 0.7
REAL = 0.5          # from this weight on a word counts as really occurring in the passage
MAX_EXPANSIONS = 24
MAX_LOOKUP = 400
K1, B = 1.2, 0.6

# Words that say nothing about the topic. Folded form (no umlauts), German and English.
STOP = frozenset("""
aber alle allem allen aller alles als also am an auch auf aus bei beim bin bis bist bitte da damit dann das dass dein
deine dem den denn der des dich die dies diese diesem diesen dieser dieses dir doch dort du durch ein eine einem einen
einer eines er es etwas euch fur gegen gibt hab habe haben hat hatte hier ich ihm ihn ihr ihre im in ist ja kann kein
keine man mein meine meinem meinen meiner mich mir mit muss mussen nach nicht noch nun nur ob oder ohne sehr sein seine
sich sie sind so soll sollen uber um und uns unser unsere unter viel viele vom von vor wann war warum was welche
welchen welcher welches wem wen wenn wer werden weshalb wie wieso wird wir wo woher wohin wurde zu zum zur darf durfen
konnen konnte mal gerne sagen zeig zeige finde
a about an and any are as at be been by can could do does for from had has have how i if in into is it its me my of on
or our please should so that the their them then there these they this those to us was we were what when where which who
whom why will with would you your
""".split())
# Verbs, units and fillers around a statement. They count for the order, but a passage that shares nothing else with the
# question ("Wo liegen die Gehälter?" – "Das Büro liegt …") is no hit.
WEAK = frozenset("""
steht stehen bekommt bekommen erhalt erhalten hat haben gibt geben betragt betragen liegt liegen lag lagen gilt gelten
laut gemaß gemass insgesamt außerdem ausserdem zudem dabei also genau jeweils pro je etwa rund derzeit aktuell mussen
muss sollen soll konnen kann durfen darf werden wird wurde wurden mochte sollten sie ihnen ihr ihre get gets have has
there must should may can will about per each total mio mrd million millionen milliarde milliarden
""".split())


@functools.lru_cache(maxsize=50_000)
def fold(word: str) -> str:
    """Lower case without accents – the same folding as the full-text index (unicode61, remove_diacritics 2)."""
    plain = unicodedata.normalize("NFKD", word.lower())
    return "".join(c for c in plain if not unicodedata.combining(c))


def tokens(text: str) -> list[str]:
    return [fold(t) for t in _TOKEN.findall(text)]


def query_terms(text: str) -> list[str]:
    """The meaningful words of a question, without repetition."""
    found = [t for t in dict.fromkeys(tokens(text)) if len(t) > 1 or t.isdigit()]
    return [t for t in found if t not in STOP] or found


@functools.lru_cache(maxsize=50_000)
def stem(word: str) -> str:
    """Light German stemmer: cuts at most two endings and never below four letters. Numbers stay as they are."""
    if any(c.isdigit() for c in word):
        return word
    for _ in range(2):
        for suffix in _SUFFIXES:
            if word.endswith(suffix) and len(word) - len(suffix) >= 4:
                word = word[: -len(suffix)]
                break
        else:
            break
    return word


def _distance(a: str, b: str, limit: int) -> int:
    """Damerau-Levenshtein distance (swapped letters count once), ``limit + 1`` as soon as it is exceeded."""
    if abs(len(a) - len(b)) > limit:
        return limit + 1
    before: list[int] = []
    previous = list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        current = [i]
        for j, cb in enumerate(b, 1):
            cost = min(previous[j] + 1, current[j - 1] + 1, previous[j - 1] + (ca != cb))
            if i > 1 and j > 1 and ca == b[j - 2] and a[i - 2] == cb:
                cost = min(cost, before[j - 2] + 1)
            current.append(cost)
        if min(current) > limit:
            return limit + 1
        before, previous = previous, current
    return previous[-1]


class Vocabulary:
    """All words of one knowledge base with the number of passages they occur in, sorted for fast lookup.

    A database with 100,000 different words answers in well under a millisecond per question word, because beginnings
    and endings are found by binary search instead of walking through the list."""

    def __init__(self, counts: Mapping[str, int]):
        self.counts = dict(counts)
        self._sorted = sorted(self.counts)
        self._by_stem: dict[str, list[str]] = {}
        self._by_shape: dict[tuple[str, int], list[str]] = {}
        for word in self._sorted:
            self._by_stem.setdefault(stem(word), []).append(word)
            self._by_shape.setdefault((word[0], len(word)), []).append(word)
        self._backwards = sorted(root[::-1] for root in self._by_stem)

    @staticmethod
    def _starting(values: list[str], beginning: str) -> list[str]:
        start = bisect.bisect_left(values, beginning)
        end = start
        while end < len(values) and end - start < MAX_LOOKUP and values[end].startswith(beginning):
            end += 1
        return values[start:end]

    def expand(self, term: str) -> dict[str, float]:
        """Words of the knowledge base that count for one question word, with their weight."""
        if any(c.isdigit() for c in term):  # numbers and IDs: exactly this one
            return {term: 1.0} if term in self.counts else {}
        out: dict[str, float] = {}

        def add(words: Iterable[str], weight: float) -> None:
            for word in words:
                if not word[0].isdigit():
                    out[word] = max(weight, out.get(word, 0.0))

        root = stem(term)
        if len(term) >= HEAD:  # two compounds with the same beginning: "Mahngebühr" and "Mahnung"
            for word in self._starting(self._sorted, term[:HEAD]):
                shared = len(posixpath.commonprefix((term, word)))
                if shared >= 0.45 * min(len(term), len(word)):
                    add([word], 0.35)
        if len(root) >= MIN_PART:  # the question word is part of a longer one: "Umsatz" in "Jahresumsatz"
            for word in self._starting(self._sorted, root):
                add([word], _part(root, stem(word)))
            for backwards in self._starting(self._backwards, root[::-1]):
                add(self._by_stem[backwards[::-1]], _part(root, backwards))
        for cut in range(MIN_PART, len(term)):  # … or the other way round: a part of the question word on its own
            add(self._by_stem.get(term[:cut], ()), _part(term[:cut], root))
        for cut in range(1, len(root) - MIN_PART + 1):
            add(self._by_stem.get(root[cut:], ()), _part(root[cut:], root))
        add(self._by_stem.get(root, ()), 0.9)
        if term in self.counts:
            out[term] = 1.0
        if len(term) >= 5 and not any(weight >= TYPO for weight in out.values()):
            limit = 1 if len(term) < 8 else 2
            for size in range(len(term) - limit, len(term) + limit + 1):
                add((w for w in self._by_shape.get((term[0], size), ()) if _distance(term, w, limit) <= limit), TYPO)
        return dict(sorted(out.items(), key=lambda item: (-item[1], len(item[0]), item[0]))[:MAX_EXPANSIONS])


def _part(short: str, long: str) -> float:
    return 0.4 + 0.35 * min(1.0, len(short) / max(1, len(long)))


class Question:
    """One question against one or several knowledge bases: expansion, document frequencies, BM25 score."""

    def __init__(self, text: str):
        self.terms = query_terms(text)
        strong = {t for t in self.terms if t not in WEAK and not (t.isdigit() and len(t) < 3)}
        self.strong = strong or set(self.terms)
        self.words: dict[str, dict[str, float]] = {t: {} for t in self.terms}
        self.df: Counter[str] = Counter()
        self.passages = 0

    def add_source(self, vocabulary: Vocabulary, passages: int) -> dict[str, float]:
        """Adds one knowledge base. Returns the words worth looking up there."""
        self.passages += passages
        lookup: dict[str, float] = {}
        for term in self.terms:
            found = vocabulary.expand(term)
            for word, weight in found.items():
                self.words[term][word] = max(weight, self.words[term].get(word, 0.0))
                lookup[word] = max(weight, lookup.get(word, 0.0))
            if found:  # how many passages contain a form of the word: at least as many as the most frequent form
                self.df[term] += max(vocabulary.counts[word] for word in found)
        return lookup

    def idf(self, term: str) -> float:
        df = min(self.df[term], self.passages)
        return math.log(1 + (self.passages - df + 0.5) / (df + 0.5))

    def score(self, passages: Iterable[str]) -> list[tuple[float, bool]]:
        """Per passage: BM25 divided by the best possible value of the question (0 … about 1), and whether a
        meaningful word of the question really occurs there (the word, a form of it, a clear part of it or a corrected
        typing error)."""
        counted = [Counter(tokens(p)) for p in passages]
        if not counted or not self.terms:
            return [(0.0, False)] * len(counted)
        lengths = [sum(c.values()) for c in counted]
        average = sum(lengths) / len(lengths) or 1.0
        best = sum(self.idf(t) for t in self.terms) * (K1 + 1) or 1.0
        out = []
        for counts, length in zip(counted, lengths):
            total, real = 0.0, False
            for term in self.terms:
                hits = [(weight, counts[word]) for word, weight in self.words[term].items() if counts.get(word)]
                if hits:
                    strength = max(w for w, _ in hits)
                    real = real or (term in self.strong and strength >= REAL)
                    tf = sum(w * n for w, n in hits) / strength
                    total += strength * self.idf(term) * tf * (K1 + 1) / (tf + K1 * (1 - B + B * length / average))
            out.append((total / best, real))
        return out

    def details(self, title: str, text: str) -> tuple[float, float, float, float]:
        """More about one passage, for the learned order of a database (suchanpassung.py): how much of the question stands
        in the title, how much within one window of 40 words, how much literally, and how long the passage is."""
        weigh = {t: self.idf(t) for t in self.strong}
        whole = sum(weigh.values()) or 1.0

        def share(words: list[str], least: float = 0.0) -> float:
            seen = set(words)
            best = {t: max((w for word, w in self.words[t].items() if word in seen), default=0.0) for t in weigh}
            return sum(weigh[t] * w for t, w in best.items() if w >= least) / whole

        words = tokens(text)
        near = max((share(words[i:i + 40]) for i in range(0, max(1, len(words) - 20), 20)), default=0.0)
        return share(tokens(title)), near, share(words, 0.99), math.log1p(len(words)) / 5

    def spelled(self, texts: Iterable[str], limit: int = 24) -> list[str]:
        """The words that matched, exactly as written in the passages – for highlighting."""
        wanted = {word for words in self.words.values() for word in words}
        found = dict.fromkeys(t.lower() for text in texts for t in _TOKEN.findall(text) if fold(t) in wanted)
        return list(found)[:limit]
