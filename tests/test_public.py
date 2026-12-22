"""The repository is meant to be public: no names or quotes of the people behind it, no screenshots nobody links, and
everything a visitor reads is in English."""
from __future__ import annotations

import re
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
TEXT = {".py", ".js", ".mjs", ".css", ".json", ".md", ".html", ".sh", ".ps1", ".iss", ".swift", ".yml", ".toml", ".service"}
# The license names its holder; the training templates check that the name does not end up in generated data
NAMED = {"LICENSE", "tests/test_public.py", "tests/test_finetune_desktop.py", "tests/test_finetune_deutsch.py", "tests/test_finetune_osint.py"}


def tracked(*paths: str) -> list[str]:
    try:
        out = subprocess.run(["git", "ls-files", "-z", *paths], cwd=ROOT, capture_output=True, text=True, check=True).stdout
    except (OSError, subprocess.CalledProcessError):
        pytest.skip("not a git checkout")
    return [name for name in out.split("\0") if name and (ROOT / name).exists()]


def test_no_personal_names_or_quotes():
    found = []
    for name in tracked():
        if name in NAMED or Path(name).suffix not in TEXT:
            continue
        for number, line in enumerate((ROOT / name).read_text(encoding="utf-8", errors="replace").splitlines(), 1):
            if re.search(r"\bjamies?\b", line, re.IGNORECASE):
                found.append(f"{name}:{number}: {line.strip()[:120]}")
    assert not found, "Write 'the maintainer' or leave it out:\n" + "\n".join(found)


def test_every_screenshot_is_linked_in_the_documentation():
    pages = "".join((ROOT / name).read_text(encoding="utf-8") for name in tracked("*.md"))
    unused = [name for name in tracked("docs/screenshots") if Path(name).name not in pages]
    assert not unused, "Only commit screenshots a page links to:\n" + "\n".join(unused)


GERMAN = re.compile(r"\b(und|oder|nicht|kein|keine|mit|für|über|wird|werden|wenn|aber|noch|eine|einen|einer|dein|deine|ihre|"
                    r"Einstellungen|Aufgaben|Aufträge|Wissen|Recherche|Feintuning|Startseite|Mehr|Übernahme|Oberfläche|Bildschirmfotos?|"
                    r"Speichern|Abbrechen|Weiter|Fertig|Rechner|Werkzeuge|Benutzer|Nutzer)\b")
QUOTED = re.compile(r"`[^`]*`|“[^”]*”|„[^“]*“|\"[^\"]*\"|\]\([^)]*\)")  # code, examples in quotes and link targets
FILE_WORDS = {"handy", "feintuning", "uebersicht", "ki", "rechner", "einstellungen", "wissen", "aufgaben", "auftraege", "recherche",
              "beispiele", "entwurf", "mitteilungen", "werkzeuge", "datensatz", "bericht", "seite", "startseite", "lokal", "lokale",
              "und", "mit", "auf", "vom", "fertig", "anmeldung", "ergebnis", "auswahl", "neu", "neue", "gespeichert"}


def test_the_pages_on_github_are_in_english():
    """Menu names too: the pages call them what the English interface calls them."""
    found = []
    for name in tracked("*.md"):
        code = False
        for number, line in enumerate((ROOT / name).read_text(encoding="utf-8").splitlines(), 1):
            if line.lstrip().startswith("```"):
                code = not code
            elif not code and (hit := GERMAN.search(QUOTED.sub("", line))):
                found.append(f"{name}:{number}: {hit[0]} – {line.strip()[:120]}")
    assert not found, "German on a page of the repository:\n" + "\n".join(found)


def test_pictures_and_examples_have_english_file_names():
    names = tracked("docs/screenshots", "docs/examples", "docs/media")
    german = [name for name in names if FILE_WORDS & set(re.split(r"[-_.]", Path(name).name))]
    assert not german, "Take them with AEGIS_E2E_ENGLISH=1 (docs/testing.md) and give them English names:\n" + "\n".join(german)
