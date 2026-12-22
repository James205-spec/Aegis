"""Ægis muss mit Python 3.11 laufen: Raspberry Pi OS Bookworm bringt nur 3.11 mit (pyproject: requires-python >=3.11).

Python 3.12 erlaubt in f-Strings dieselben Anführungszeichen wie außen und Backslashes im Ausdruck (PEP 701),
3.11 bricht dort beim Installieren mit SyntaxError ab (0.82.0: aegis/finetune/service.py). Die CI läuft mit 3.12,
deshalb prüft dieser Test die Quelltexte selbst über die f-String-Tokens.
"""
import io
import sys
import tokenize
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
SKIP = {".venv", "node_modules", ".git", "build", "dist"}


def _quote(token: str) -> str:
    body = token.lstrip("rRbBfFuU")
    return body[:3] if body[:3] in ('"""', "'''") else body[:1]


def _clashes(inner: str, outer: str) -> bool:
    if inner[0] != outer[0]:
        return False
    return not (len(outer) == 3 and len(inner) == 1)  # f"""{"x"}""" geht auch in 3.11


def problems_in(source: str) -> list[tuple[int, str]]:
    found = []
    stack: list[str] = []  # Anführungszeichen der offenen f-Strings
    for tok in tokenize.generate_tokens(io.StringIO(source).readline):
        if tok.type == tokenize.FSTRING_START:
            if stack and any(_clashes(_quote(tok.string), q) for q in stack):
                found.append((tok.start[0], "gleiche Anführungszeichen im f-String"))
            stack.append(_quote(tok.string))
        elif tok.type == tokenize.FSTRING_END:
            stack.pop()
        elif stack and tok.type == tokenize.STRING:
            if any(_clashes(_quote(tok.string), q) for q in stack):
                found.append((tok.start[0], "gleiche Anführungszeichen im f-String"))
            if "\\" in tok.string:
                found.append((tok.start[0], "Backslash im f-String-Ausdruck"))
        elif stack and tok.type == tokenize.COMMENT:
            found.append((tok.start[0], "Kommentar im f-String-Ausdruck"))
    return found


@pytest.mark.skipif(sys.version_info < (3, 12), reason="unter 3.11 prüft schon der Import")
def test_detector_finds_python312_only_fstrings():
    assert problems_in('x = f"{a.rstrip(".")}"\n')
    assert problems_in("x = f'{chr(10).join([\"a\"])}{\"\\n\".join(b)}'\n")
    assert not problems_in("x = f\"{a.rstrip('.')}\"\n")
    assert not problems_in('x = f"""{a["k"]}"""\n')


@pytest.mark.skipif(sys.version_info < (3, 12), reason="unter 3.11 prüft schon der Import")
def test_sources_parse_on_python311():
    bad = []
    for path in sorted(ROOT.rglob("*.py")):
        if SKIP & set(path.relative_to(ROOT).parts):
            continue
        for line, why in problems_in(path.read_text(encoding="utf-8")):
            bad.append(f"{path.relative_to(ROOT)}:{line}: {why}")
    assert not bad, "läuft nicht mit Python 3.11 (Pi OS Bookworm): " + "; ".join(bad)
