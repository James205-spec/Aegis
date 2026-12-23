"""Case files, protocols and work reports of the AI team in the reader's language.

A case file is stored once, in German headings plus whatever language the team member wrote in (``mission.compose``).
What Ægis itself wrote – headings, protocol lines, test counts, tool names – is translated here when the file is shown
or printed. The words of the user and of the model are never touched: a line is only changed where the catalog
(``aegis/i18n``) knows a label or a whole template of Ægis.
"""
from __future__ import annotations

import json
import re
from functools import lru_cache
from pathlib import Path

from .. import servertext

WEB_CATALOGS = Path(__file__).resolve().parents[1] / "web" / "i18n"
# Sections of a case file or notebook entry whose lines Ægis writes itself
OWN = frozenset({"Auftrag", "Dateien", "Dateien im Projekt", "Von Ægis nachgeprüft", "Zusammenarbeit", "Tests",
                 "Arbeitsschritte", "Rückfragen", "Arbeitsweise", "Vorgehen", "Interaktive Übersicht", "Tiefenrecherche"})
# Sections with OSINT findings: put together from known sentences, translated like the OSINT reports
COMPOSED = ("Wichtigste Funde", "Standardprüfung", "Neu seit der letzten Runde")
HEADING = re.compile(r"(#{1,6})\s+(.*)")
STAMP = re.compile(r"(- )?(\d\d\.\d\d\. \d\d:\d\d)( – | )(.*)", re.S)
BULLET = re.compile(r"(\s*(?:[-*>]|\d+\.)\s+)?(.*)", re.S)
BOLD = re.compile(r"(\*\*[^*]+\*\*)(.*)", re.S)
CHANGES = re.compile(r"(?:neu|geändert|gelöscht): |nichts geändert|keine Datei geändert|\d+ Datei\(en\)")


def _german(lang: str | None) -> bool:
    return (lang or servertext.LANG.get()) == servertext.SOURCE


@lru_cache(maxsize=None)
def _tools(lang: str) -> dict[str, str]:
    path = WEB_CATALOGS / f"{lang}.json"
    data = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
    return {key[5:]: text for key, text in data.items() if key.startswith("tool.")}


def tool_label(name: str, label: str, lang: str | None = None) -> str:
    """The name of a tool as the web app shows it; a label that is not Ægis' own (connectors, older names) stays."""
    if _german(lang) or _tools(servertext.SOURCE).get(name) != label:
        return label
    return _tools(lang or servertext.LANG.get()).get(name, label)


def stamp(value: str) -> str:
    """"23.12. 14:47" becomes "12-23 14:47", in line with the dates of English reports (``reports.design.date``)."""
    return f"{value[3:5]}-{value[:2]} {value[7:]}"


def step_text(text: str, lang: str | None = None) -> str:
    """One line of a task's protocol ("Kai gibt an Vera ab: …"): the part Ægis wrote, not the task behind it."""
    if _german(lang) or not text:
        return text
    head, colon, rest = text.partition(": ")
    if colon and CHANGES.match(rest):  # before the templates: file names may look like anything
        return f"{servertext.translate(head, lang)}: {changes(rest, lang)}"
    done = servertext.translate(text, lang)
    if done != text or not colon:
        return done
    label = servertext.translate(head, lang)
    return text if label == head else f"{label}: {servertext.translate(rest, lang)}"


def changes(text: str, lang: str | None = None) -> str:
    """"neu: a.py, b.py; geändert: c.py. Tests: 6 bestanden, alle grün." – file names stay as they are."""
    files, tests, result = text.partition(". Tests: ")
    parts = []
    for part in files.split("; "):
        kind, colon, names = part.partition(": ")
        parts.append(servertext.translate(kind, lang) + colon + names)
    return "; ".join(parts) + (f". Tests: {servertext.translate(result, lang)}" if tests else "")


def headings(text: str, lang: str | None = None) -> str:
    """A team member's answer with the headings Ægis prescribed ("## Kurzfazit") in the reader's language."""
    if _german(lang) or not text:
        return text
    return re.sub(r"(?m)^(#{1,6}) +(.+?) *$", lambda m: f"{m[1]} {_heading(m[1], m[2], lang)}", text)


def _heading(marks: str, title: str, lang: str | None) -> str:
    whole = servertext.translate(f"{marks} {title}", lang)  # "## Von Ægis nachgeprüft"
    if whole != f"{marks} {title}":
        return whole[len(marks) + 1:]
    done = servertext.translate(title, lang)
    if done == title and title.startswith(COMPOSED):  # "Standardprüfung: Firma Muster GmbH"
        done = servertext.compose(title, lang)
    role = re.fullmatch(r"(.+?) \(([^()]+)\)", title)
    if done == title and marks == "###" and role:  # "### Vera (Rechercheagentin)"
        return f"{role[1]} ({servertext.translate(role[2], lang)})"
    return done


def in_language(markdown: str, lang: str | None = None) -> str:
    """The Markdown of a case file or notebook entry in ``lang`` (default: the language of the request)."""
    if _german(lang) or not markdown:
        return markdown
    out, section, code, quoted = [], "", False, False
    for line in markdown.split("\n"):
        if line.lstrip().startswith("```"):
            code = not code
        elif not code:
            heading = HEADING.fullmatch(line)
            if heading:
                if len(heading[1]) <= 2:
                    section = heading[2].strip()
                quoted = False
                line = f"{heading[1]} {_heading(heading[1], heading[2].strip(), lang)}"
            elif quoted and not line.startswith("Dateien: "):  # a colleague's own words, without heading marks
                line = servertext.translate(line, lang) if line == "Kurzfazit" else line
            else:
                quoted = section == "Zusammenarbeit" and line.startswith("**Ergebnis von ")
                if section in OWN or line.startswith("**"):
                    line = _own_line(line, lang)
                elif section.startswith(COMPOSED):
                    line = servertext.translate_message(line, lang)
                elif line.startswith("*"):  # "*Ansatz dieser Runde: …*"
                    line = servertext.translate(line, lang)
        out.append(line)
    return "\n".join(out)


def _own_line(line: str, lang: str | None) -> str:
    protocol = STAMP.fullmatch(line)
    if protocol:
        return f"{protocol[1] or ''}{stamp(protocol[2])}{protocol[3]}{step_text(protocol[4], lang)}"
    lead, body = BULLET.fullmatch(line).groups()
    bold = BOLD.fullmatch(body)
    if bold:  # "**Auftrag von Kai:** …", "**6 bestanden, 0 fehlgeschlagen** – alles grün."
        text, rest = servertext.translate(bold[1], lang), bold[2]
        if rest.startswith(" – "):
            rest = " – " + servertext.translate(rest[3:], lang)
        return (lead or "") + text + rest
    done = servertext.translate(line.strip(), lang)
    if done != line.strip():
        return line[:len(line) - len(line.lstrip())] + done
    text, dash, end = body.rpartition(" – ")
    if dash:  # "- Vera: … – geliefert", "- Frage? – **Antwort:** Ja"
        answer = BOLD.fullmatch(end)
        end = servertext.translate(answer[1], lang) + answer[2] if answer else servertext.translate(end, lang)
        return f"{lead or ''}{text}{dash}{end}"
    return (lead or "") + step_text(body, lang)


def work(data: dict, lang: str | None = None) -> dict:
    """The work report of a case file (``mission.work_summary``): tool names, colleagues' roles and headings."""
    if _german(lang) or not data:
        return data
    steps = [{**s, "label": tool_label(s.get("name", ""), s.get("label", ""), lang),
              "detail": _detail(s, lang)} if s.get("kind") == "tool" else s for s in data.get("steps") or []]
    counts: dict[str, int] = {}
    for s in steps:
        if s.get("kind") == "tool":
            counts[s["label"]] = counts.get(s["label"], 0) + 1
    return {**data, "steps": steps, "tool_counts": counts,
            "colleagues": [{**c, "answer": headings(c.get("answer") or "", lang)} for c in data.get("colleagues") or []]}


def _detail(step: dict, lang: str | None) -> str:
    detail = step.get("detail") or ""
    if step.get("name") == "team_kollege":  # "Auftrag an Vera: …" – only what Ægis put in front
        who, colon, task = detail.partition(": ")
        return servertext.translate(who, lang) + colon + task
    return detail


def body(markdown: str, has_steps: bool, lang: str | None = None) -> str:
    """What the page of a case file shows below the summary: without title, summary and (when the work report shows
    them) the list of steps."""
    text = re.sub(r"\A# .*\n+(?:\*[^\n]*\*\n+)?", "", markdown or "")
    drop = ("Kurzfazit", "Arbeitsschritte") if has_steps else ("Kurzfazit",)
    for name in drop:
        text = re.sub(rf"(?ms)^## {name}\n.*?(?=^## |\Z)", "", text, count=1)
    return in_language(text.lstrip(), lang)


