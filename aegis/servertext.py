"""Server texts in the user's language (nightly list L4).

German stays the source language on the server: error messages and other texts are written in German in the code, as
before. ``aegis/i18n/<code>.json`` maps each German text to its translation. Texts with variable parts are stored as
templates (``"Datei {name} fehlt."``) and matched against the finished German text, so the code that raises an error
does not have to change. ``tests/test_servertext.py`` checks that every message the covered modules raise has an
English entry with the same placeholders.

The language of a request comes from the header ``X-Aegis-Lang`` that the web app sends with every call (the language
the user sees), otherwise from ``Accept-Language``; without either the server answers in German.
"""
from __future__ import annotations

import ast
import contextlib
import contextvars
import json
import re
from functools import lru_cache
from pathlib import Path

from . import sprache

CATALOG_DIR = Path(__file__).parent / "i18n"
SOURCE = sprache.SOURCE
LANG: contextvars.ContextVar[str] = contextvars.ContextVar("aegis_lang", default=SOURCE)
PLACEHOLDER = re.compile(r"\{(\w+)\}")
# A template needs some fixed words, otherwise it would match any text ("{name}: {reason}").
MIN_FIXED = 3


def language_of(headers) -> str:
    """Language for a request: the web app's header first, then the browser's preference, else German."""
    code = (headers.get("x-aegis-lang") or "").strip().lower()
    if code in sprache.LANGUAGES:
        return code
    first = (headers.get("accept-language") or "").split(",")[0].split(";")[0].split("-")[0].strip().lower()
    return first if first in sprache.LANGUAGES else SOURCE


def user_language(core, user: dict | None) -> str:
    """The language a user reads in outside a request (reports made in the background): their choice, else German."""
    return (sprache.get(core, user) if user else "") or SOURCE


@contextlib.contextmanager
def using(lang: str):
    """Texts made inside the block (PDF reports, messages) are in ``lang``."""
    token = LANG.set(lang if lang in sprache.LANGUAGES else SOURCE)
    try:
        yield
    finally:
        LANG.reset(token)


def _fixed(template: str) -> str:
    return PLACEHOLDER.sub("", template)


@lru_cache(maxsize=None)
def catalog(lang: str) -> tuple[dict[str, str], dict[str, list], list]:
    """Exact texts and the templates of one language.

    Templates that begin with fixed text are grouped by their first two characters; the others carry their longest
    fixed part, so a text is only matched against templates it can belong to (responses may hold thousands of texts).
    """
    path = CATALOG_DIR / f"{lang}.json"
    if lang == SOURCE or not path.exists():
        return {}, {}, []
    data = json.loads(path.read_text(encoding="utf-8"))
    exact = {german: text for german, text in data.items() if not PLACEHOLDER.search(german)}
    by_start: dict[str, list] = {}
    loose = []
    for german, text in data.items():
        if not PLACEHOLDER.search(german) or len(_fixed(german).strip(" .:,–-")) < MIN_FIXED:
            continue
        parts = PLACEHOLDER.split(german)  # text, name, text, name, …
        # With a single fixed word ("Modell {name}") a value may not hold spaces, or "Modell für Telegram" would match
        value = r"\S*?" if len(_fixed(german).split()) < 2 else ".*?"
        regex = re.compile("".join(re.escape(part) if i % 2 == 0 else f"(?P<{part}>{value})"
                                   for i, part in enumerate(parts)) + r"\Z", re.S)
        entry = (len(_fixed(german)), regex, text, max(parts[::2], key=len))
        if len(parts[0]) >= 2:
            by_start.setdefault(parts[0][:2], []).append(entry)
        else:
            loose.append(entry)
    return exact, by_start, loose


def translate(text, lang: str | None = None, _depth: int = 0, _glued: bool = False, _dot: bool = True):
    """``text`` in ``lang`` (default: the current request's language); unknown texts come back unchanged.

    ``_glued`` (from ``compose``): a placeholder at the start or end of a template may not take in a list or a further
    sentence – in ``"A (seit 1.1.); B (seit 2.2.)"`` the template ``"{name} (seit {date})"`` would swallow ``A …; B``."""
    lang = lang or LANG.get()
    if lang == SOURCE or not isinstance(text, str) or not text.strip():
        return text
    exact, by_start, loose = catalog(lang)
    if text in exact:
        return exact[text]
    best = None
    for size, regex, target, needle in [*by_start.get(text[:2], ()), *loose]:
        if (best and size <= best[0]) or needle not in text:
            continue
        match = regex.match(text)
        if match and ((_glued and _swallows(match)) or _runs_across(match)):
            continue
        if match:  # the most specific template wins
            best = (size, match, target)
    if not best:
        if _dot and text.endswith(".") and not text.endswith(".."):  # "<known text>." – the catalog has no dot
            done = translate(text[:-1], lang, _depth, _glued, False)
            if done != text[:-1]:
                return done + "."
        return text
    values = best[1].groupdict()
    if _depth < 2:  # a variable part may itself be a known message ("Import: {reason}"), one level further down too
        values = {name: _nested(value, lang, _depth + 1) for name, value in values.items()}
    return PLACEHOLDER.sub(lambda m: values.get(m.group(1), m.group(0)), best[2])


BRACKET = re.compile(r"([^()]+?) \(([^()]+)\)\Z", re.S)
GLUE = re.compile(r"; | – |: |(?<=[.!?])\s+(?=[A-ZÄÖÜ„])")


def _swallows(match: re.Match) -> bool:
    text = match.string
    edges = [name for name, value in match.groupdict().items()
             if value and (match.start(name) <= 1 or match.end(name) >= len(text) - 2)
             and not text[match.start(name) - 1:match.start(name)] == "„"]  # a quoted value is one value
    return any(GLUE.search(match.group(name)) or _unbalanced(match.group(name)) for name in edges)


def _runs_across(match: re.Match) -> bool:
    """``"Bildschirmfoto {width} × {height}"`` must not take ``"machen – Bildschirmfoto von …"`` as its width: a value
    runs across " – " only when the template has one too (a quoted value is one value)."""
    text = match.string
    return " – " not in match.re.pattern and any(
        value and " – " in value and text[match.start(name) - 1:match.start(name)] != "„"
        for name, value in match.groupdict().items())


def _unbalanced(value: str) -> bool:
    """``"60 %), B (durchgerechnet 40 %"``: the value runs across the end of one bracket into the next item."""
    depth = 0
    for char in value:
        depth += {"(": 1, ")": -1}.get(char, 0)
        if depth < 0:
            return True
    return depth != 0


# Values under these keys are for the program, not for people (states, kinds, ids), and stay as they are
MACHINE_KEYS = frozenset({"id", "key", "status", "state", "kind", "type", "mode", "phase", "art", "level",
                          "origin", "source", "provider", "model", "email", "path", "url", "href", "icon",
                          "color", "tone", "slug", "tag", "value", "prompt", "response", "content", "text_raw",
                          "ort", "label_raw"})  # place names and labels the user typed are data
# Texts the server puts together from known sentences and pieces (OSINT findings: title, detail, advice)
COMPOSED_KEYS = frozenset({"title", "detail", "advice", "reason"})
TOKEN = re.compile(r"[a-zäöüß0-9_:.\-/]+\Z")  # a lower-case word without spaces is a value, not a label
MAX_LEN = 2000


LANGUAGE_NOTES = {
    "en": "Language: the user has chosen English. Write everything meant for people in English, even though these "
          "instructions, the tools and the sources are in German. Keep tool names, parameters, JSON keys and the "
          "fixed values given above exactly as they are.",
}


def with_language_note(messages: list[dict], lang: str | None = None) -> list[dict]:
    """``messages`` for a model, with the note on the answer language at the end of the system message (or as one)."""
    note = LANGUAGE_NOTES.get(lang or LANG.get())
    if not note or not messages:
        return messages
    first = messages[0]
    if first.get("role") == "system" and isinstance(first.get("content"), str):
        if note in first["content"]:
            return messages
        return [{**first, "content": first["content"].rstrip() + "\n\n" + note}, *messages[1:]]
    return [{"role": "system", "content": note}, *messages]


def noted_language(messages: list[dict]) -> str:
    """The answer language a model was asked for by ``with_language_note`` (``SOURCE`` when there is no note)."""
    system = next((m.get("content") for m in messages if m.get("role") == "system"), "")
    if isinstance(system, str):
        for lang, note in LANGUAGE_NOTES.items():
            if note in system:
                return lang
    return SOURCE


def translate_json(value, lang: str | None = None):
    """A JSON-ready value with every text the server wrote translated: labels, notes and hints in lists and objects.

    Only texts the catalog knows change. Values under ``MACHINE_KEYS`` and single lower-case words are left alone, so
    states like ``"abgebrochen"`` that the web app compares keep working.
    """
    lang = lang or LANG.get()
    if lang == SOURCE or not catalog(lang)[0]:
        return value

    def walk(item, key=""):
        if isinstance(item, str):
            if key in MACHINE_KEYS or len(item) > MAX_LEN or TOKEN.match(item):
                return item
            return compose(item, lang) if key in COMPOSED_KEYS else translate(item, lang)
        if isinstance(item, dict):
            # Key facts (``{"label": …, "value": …}``) put register data and the server's own counts side by side:
            # the value is composed piece by piece, so names and numbers stay and only known words change
            fact = "label" in item and isinstance(item.get("value"), str)
            return {k: walk(v, "detail" if fact and k == "value" else k if isinstance(k, str) else "")
                    for k, v in item.items()}
        if isinstance(item, (list, tuple)):
            return [walk(v, key) for v in item]
        return item

    return walk(value)


# What may stand before the words of a line: a bullet, a number, a symbol or emoji
LEAD = re.compile(r"\s*(?:\d+[.)]\s*(?:[✓✗]\s*)?|[-•·*▸›→✓✗●○]|[^\w\s„“\"'(\[{<]{1,3})?\s*")  # "1. ✓ " too
BOLD = re.compile(r"(\*\*|<b>)(.+?)(\*\*|</b>)(.*)\Z", re.S)


def translate_message(text, lang: str | None = None):
    """A message of several lines (Telegram, e-mail, notifications): as a whole if the catalog knows it, else line by
    line. A bullet or emoji at the start of a line and a bold heading (``**Quellen**: …``) are kept around the words."""
    lang = lang or LANG.get()
    if lang == SOURCE or not isinstance(text, str) or not text.strip() or not catalog(lang)[0]:
        return text
    if "\n" not in text:
        return _line(text, lang)
    if text in catalog(lang)[0]:  # a template would swallow the following lines into its last placeholder
        return catalog(lang)[0][text]
    return "\n".join(_line(line, lang) for line in text.split("\n"))


def _line(line: str, lang: str) -> str:
    words = line.strip()
    if not words or TOKEN.match(words):
        return line
    done = translate(words, lang)
    if done == words:
        head = LEAD.match(line).group(0)
        rest = line[len(head):].rstrip()
        if not rest or rest == words:
            done = _bold(words, lang)
            if done == words:
                done = compose(words, lang, 1)
            if done == words:
                return line
        else:
            done = _bold(rest, lang)
            if done == rest:
                done = translate(rest, lang)
            if done == rest:
                done = compose(rest, lang, 1)
            if done == rest:
                return line
            return head + done + line[len(line.rstrip()):]
    start = line.index(words)
    return line[:start] + done + line[start + len(words):]


PIECES = re.compile(r"( – | · |: )")
SENTENCES = re.compile(r"(?<=[.!?])(\s+)(?=[A-ZÄÖÜ„\"(])")
COMMAS = re.compile(r"(, |; )")
COUNTED = re.compile(r"(.+?)( \(\d+\)[.]?)\Z")


def compose(text: str, lang: str | None = None, level: int = 0) -> str:
    """A text the server put together (``"<sentence>. <sentence>"``, ``"<label>: <value> – <note>"``): as a whole if
    the catalog knows it, else sentence by sentence, then piece by piece and comma by comma. Only known parts change,
    so names and values in between stay as they are."""
    lang = lang or LANG.get()
    done = translate(text, lang, _glued=True)
    if done != text or level > 3 or lang == SOURCE:
        return done
    counted = COUNTED.match(text)  # "Sanktionen (2)": the label with a count after it
    if counted and translate(counted[1], lang) != counted[1]:
        return translate(counted[1], lang) + counted[2]
    bracket = BRACKET.match(text)  # "Freya Lindholm (Geschäftsführerin)": the name stays, the role changes
    if bracket and translate(bracket[2], lang) != bracket[2]:
        return f"{bracket[1]} ({translate(bracket[2], lang)})"
    if level == 1:
        return _pieces(text, lang)
    parts = (SENTENCES if level == 0 else COMMAS).split(text)
    if len(parts) < 3:
        done = compose(text, lang, level + 1)
    else:
        done = "".join(part if i % 2 else compose(part, lang, level + 1) for i, part in enumerate(parts))
    return translate(text, lang) if level == 0 and done == text else done


def _pieces(text: str, lang: str) -> str:
    """A line put together from labels ("Begrüßung & Frage – Breit"): each known label on its own. A line that begins
    with a name ("Ægis: …") is first tried as name and message."""
    if ": " in text:
        name, message = text.split(": ", 1)
        done = translate(message, lang)
        if done != message:
            return translate(name, lang) + ": " + done
    parts = PIECES.split(text)
    if len(parts) < 3:
        return compose(text, lang, 2)
    return "".join(part if i % 2 else compose(part, lang, 2) for i, part in enumerate(parts))


def _bold(text: str, lang: str) -> str:
    match = BOLD.match(text)
    if not match:
        return text
    opening, inner, closing, tail = match.groups()
    inner_done = translate(inner, lang)
    tail_core = tail.lstrip(" :–-·")
    tail_done = tail[:len(tail) - len(tail_core)] + (translate(tail_core, lang) if tail_core else "")
    return opening + inner_done + closing + tail_done


def _nested(value: str, lang: str, depth: int = 1) -> str:
    """A captured value, translated when the catalog knows it; spaces around it stay where they were."""
    core = value.strip()
    if not core:
        return value
    start = value.index(core)
    done = translate(core, lang, depth)
    if done == core and ", " in core:  # a list of known labels ("Firmenname, Registernummer, Sitz (Ort)")
        done = ", ".join(translate(part, lang, depth) for part in core.split(", "))
    return value[:start] + done + value[start + len(core):]


# --- Extracting the German texts from the code (used by the tests and to update the catalog) ---------------------------
def _template(node: ast.AST) -> str | None:
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value
    if isinstance(node, ast.JoinedStr):
        out, seen = "", {}
        for value in node.values:
            if isinstance(value, ast.Constant):
                out += value.value
                continue
            name = re.sub(r"\W+", "_", ast.unparse(value.value)).strip("_").lower()[:24] or "x"
            name = re.sub(r"^\d", "x", name)
            seen[name] = seen.get(name, -1) + 1
            out += "{" + (f"{name}{seen[name]}" if seen[name] else name) + "}"
        return out
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add):
        left, right = _template(node.left), _template(node.right)
        if left is not None and right is not None:
            return left + right
    return None


def raised_texts(paths) -> dict[str, str]:
    """German messages that ``raise …(…)`` statements in ``paths`` produce, as templates → file."""
    found: dict[str, str] = {}
    for path in paths:
        tree = ast.parse(Path(path).read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if not (isinstance(node, ast.Raise) and isinstance(node.exc, ast.Call)):
                continue
            for arg in [*node.exc.args, *(k.value for k in node.exc.keywords if k.arg == "detail")]:
                text = _template(arg)
                if text and re.search(r"[A-Za-zÄÖÜäöüß]{3}", _fixed(text)):
                    found.setdefault(text, str(path))
    return found


def code_texts(paths) -> set[str]:
    """Every string and f-string in ``paths`` as a template – what a catalog entry may stand for."""
    found: set[str] = set()
    for path in paths:
        for node in ast.walk(ast.parse(Path(path).read_text(encoding="utf-8"))):
            if isinstance(node, ast.JoinedStr) or (isinstance(node, ast.Constant) and isinstance(node.value, str)):
                text = _template(node)
                if text:  # a text of several lines (help, messages) is also translated line by line
                    found.add(text)
                    found.update(line.strip() for line in text.split("\n") if line.strip())
                    found.update(_core(line) for line in text.split("\n") if _core(line))
                    found.update(_core(part) for part in SENTENCES.split(text)[::2] if _core(part))
    return found


def _core(piece: str) -> str:
    """A piece the code glues to other text (". Die Website …", "Erlaubt: ") as ``compose`` finds it on its own."""
    return re.sub(r"[\s(:]+\Z", "", re.sub(r"\A[\s.,;–)]+", "", piece))
