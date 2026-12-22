"""Namen vergleichen: Normalisierung (Umlaute, Rechtsformen) und unscharfer Abgleich mit Begründung."""
from __future__ import annotations

import re
import unicodedata
from difflib import SequenceMatcher

LEGAL_FORMS = {
    "gmbh", "mbh", "ag", "kg", "ohg", "gbr", "ug", "haftungsbeschrankt", "eg", "ev", "se", "kgaa", "co", "und", "and",
    "ltd", "limited", "llc", "inc", "incorporated", "corp", "corporation", "plc", "sa", "sas", "sarl", "srl", "spa",
    "bv", "nv", "oy", "oyj", "ab", "as", "aps", "sp", "zoo", "ooo", "oao", "zao", "pjsc", "jsc", "pao", "llp", "lp",
    "company", "the", "der", "die", "das", "fze", "fzco", "fzc", "dmcc", "sl", "kft", "zrt", "doo", "sro", "spol",
}
_SPECIAL = str.maketrans({"ß": "ss", "æ": "ae", "Æ": "ae", "ø": "o", "Ø": "o", "ł": "l", "Ł": "l", "đ": "d",
                          "Đ": "d", "þ": "th", "œ": "oe", "Œ": "oe", "ı": "i", "&": " und "})
_GERMAN = str.maketrans({"ä": "ae", "ö": "oe", "ü": "ue", "Ä": "ae", "Ö": "oe", "Ü": "ue"})


def tokens(name: str, keep_legal: bool = False) -> list[str]:
    """„Müller & Söhne GmbH“ → ["muller", "sohne"] (Umlaute vereinfacht, Rechtsform entfernt)."""
    text = unicodedata.normalize("NFKD", (name or "").translate(_SPECIAL))
    text = "".join(ch for ch in text if not unicodedata.combining(ch)).lower()
    parts = [p for p in re.split(r"[^a-z0-9]+", text) if p]
    if not keep_legal:
        stripped = [p for p in parts if p not in LEGAL_FORMS]
        parts = stripped or parts
    return parts


def key(name: str) -> str:
    return " ".join(tokens(name))


def _variants(name: str) -> list[list[str]]:
    """Mit „ü“ als „u“ und als „ue“ – Listen schreiben deutsche Namen mal so, mal so."""
    first = tokens(name)
    second = tokens(name.translate(_GERMAN))
    return [first] if first == second else [first, second]


def _similar(a: str, b: str) -> float:
    if a == b:
        return 1.0
    if min(len(a), len(b)) <= 3:
        return 0.0
    return SequenceMatcher(None, a, b).ratio()


def _coverage(source: list[str], target: list[str], minimum: float = 0.84) -> tuple[float, int]:
    total = sum(len(t) for t in source) or 1
    score, matched = 0.0, 0
    for token in source:
        best = max((_similar(token, other) for other in target), default=0.0)
        if best >= minimum:
            score += best * len(token)
            matched += 1
    return score / total, matched


def match(query: str, candidate: str) -> float:
    """Ähnlichkeit 0…1. Verlangt bei mehrteiligen Namen mindestens zwei übereinstimmende Bestandteile,
    damit „Hans Müller“ nicht jeden „Müller“ der Liste trifft."""
    best = 0.0
    for q in _variants(query):
        for c in _variants(candidate):
            if not q or not c:
                continue
            cover_q, matched_q = _coverage(q, c)
            cover_c, _ = _coverage(c, q)
            if matched_q < min(2, len(q), len(c)):
                continue
            ordered = SequenceMatcher(None, " ".join(sorted(q)), " ".join(sorted(c))).ratio()
            best = max(best, ordered, 0.75 * cover_q + 0.25 * cover_c)
    return round(min(best, 1.0), 3)
