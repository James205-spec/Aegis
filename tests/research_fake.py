"""Nachgestellte Welt für die Tiefenrecherche: Suchdienst (DuckDuckGo-HTML), Webseiten und passende Antworten des
lokalen Modells. Wird von ``tests/ollama_fake.py`` (Chat) und ``tests/test_localai_research.py`` genutzt, im
Browser-Test über ``e2e/serve_tiefenrecherche.py`` (Thema: Lieferantenprüfung Polarstern Logistik).
"""
from __future__ import annotations

import html
import json
import re
from urllib.parse import quote

import httpx

PAGES = {
    "https://www.logistik-heute.example/polarstern-rostock": (
        "Polarstern Logistik eröffnet Lager in Rostock",
        ["Die Polarstern Logistik GmbH hat im März 2026 ein neues Lager in Rostock mit 24.000 Quadratmetern eröffnet.",
         "Das Unternehmen investierte nach eigenen Angaben 8,5 Millionen Euro und schafft 140 Arbeitsplätze.",
         "Der Umsatz stieg 2025 laut Unternehmen um 12 Prozent auf 61 Millionen Euro."]),
    "https://www.vergabe-nord.example/zuschlag-2025-114": (
        "Zuschlag: Lagerlogistik Stadtwerke Kiel",
        ["Die Stadtwerke Kiel vergaben im Oktober 2025 die Lagerlogistik für 2,1 Millionen Euro an die Polarstern Logistik GmbH.",
         "Der Vertrag läuft 36 Monate mit Option auf Verlängerung um 24 Monate.",
         "Es hatten sich 4 Unternehmen beworben."]),
    "https://www.polarstern-gruppe.example/unternehmen": (
        "Polarstern Gruppe – Über uns",
        ["Die Polarstern Logistik GmbH wurde 2009 in Hamburg gegründet und betreibt heute 4 Standorte in Norddeutschland.",
         "Das Unternehmen ist nach ISO 9001 und ISO 14001 zertifiziert, zuletzt geprüft im Mai 2025."]),
    "https://www.bewertungen.example/firma/polarstern-logistik": (
        "Polarstern Logistik – Kundenbewertungen",
        ["Auf dem Portal bewerten 38 Kunden die Polarstern Logistik mit durchschnittlich 4,1 von 5 Sternen.",
         "In 6 Bewertungen aus 2025 klagen Kunden über verspätete Rechnungskorrekturen."]),
    "https://forum.example/thread/polarstern-zahlungen": (
        "Forum: Erfahrungen mit Polarstern Logistik als Auftraggeber",
        ["Zwei Subunternehmer berichten 2025 von Zahlungszielen über 45 Tage bei der Polarstern Logistik.",
         "Ein Nutzer schreibt, offene Rechnungen seien nach 2 Mahnungen vollständig bezahlt worden."]),
    "https://www.insolvenz-info.example/suche-polarstern": (
        "Insolvenzbekanntmachungen – Suchergebnis Polarstern",
        ["Zur Polarstern Logistik GmbH sind bis zum 13.11.2026 keine Insolvenzbekanntmachungen veröffentlicht.",
         "Die Suche umfasst die Bekanntmachungen aller 16 Bundesländer der letzten 10 Jahre."]),
    "https://www.zoll-register.example/aeo/polarstern": (
        "AEO-Bewilligungen: Polarstern Logistik GmbH",
        ["Die Polarstern Logistik GmbH ist seit 2025 als Zugelassener Wirtschaftsbeteiligter (AEO-F) registriert.",
         "Die Bewilligung umfasst Zollvereinfachungen und Sicherheit nach Artikel 38 des Zollkodex der Union."]),
    "https://www.hafen-nord.example/logistik-2026": (
        "Logistikbranche Norddeutschland 2026",
        ["Die Logistikbranche in Norddeutschland wuchs 2025 um 3,4 Prozent.",
         "Mittelständische Lagerdienstleister profitieren seit 2024 vom Ausbau der Häfen in Rostock und Kiel."]),
    "https://www.linkedin.com/company/polarstern-logistik": ("Polarstern Logistik – LinkedIn",
                                                             ["Profil mit 212 Beschäftigten und persönlichen Angaben."]),
}
ORDER = list(PAGES)


def page_html(url: str) -> str:
    title, paragraphs = PAGES[url]
    body = "".join(f"<p>{html.escape(p)}</p>" for p in paragraphs)
    filler = "<p>" + " ".join(["Weitere Hintergründe zur Einordnung folgen im Text."] * 4) + "</p>"
    return f"<html><head><title>{html.escape(title)}</title></head><body><main>{body}{filler}</main></body></html>"


def results_html(query: str) -> str:
    # Je nach Anfrage eine andere Reihenfolge – so liest jede Teilfrage andere Seiten.
    shift = sum(map(ord, query)) % len(ORDER)
    urls = ORDER[shift:] + ORDER[:shift]
    items = "".join(
        f'<div class="result"><h2><a class="result__a" href="//duckduckgo.com/l/?uddg={quote(u, safe="")}">'
        f'{html.escape(PAGES[u][0])}</a></h2><a class="result__snippet">{html.escape(PAGES[u][1][0][:120])}</a></div>'
        for u in urls)
    return f"<html><body>{items}</body></html>"


class ResearchWeb:
    def __init__(self):
        self.searches: list[str] = []
        self.fetched: list[str] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        if request.url.host == "html.duckduckgo.com":
            query = request.url.params.get("q", "")
            self.searches.append(query)
            return httpx.Response(200, text=results_html(query), headers={"content-type": "text/html"})
        if url in PAGES:
            self.fetched.append(url)
            return httpx.Response(200, text=page_html(url), headers={"content-type": "text/html; charset=utf-8"})
        return httpx.Response(404, text="nicht gefunden")


def _between(text: str, start: str, end: str = "\n") -> str:
    match = re.search(re.escape(start) + r"(.*?)" + re.escape(end), text, re.S)
    return match.group(1).strip() if match else ""


def reply(messages: list[dict]) -> str | None:
    """Antwort des nachgestellten lokalen Modells auf die Aufträge der Tiefenrecherche – sonst None."""
    system = next((m.get("content") or "" for m in messages if m["role"] == "system"), "")
    prompt = next((m.get("content") or "" for m in reversed(messages) if m["role"] == "user"), "")
    if system.startswith("Du schreibst für eine einzelne Person eine kurze, freundliche Einordnung"):
        return ("In den letzten Wochen klingen Ihre Nachrichten etwas schwerer als sonst, der Wert liegt knapp unter Ihrem "
                "üblichen Bereich. Gleichzeitig waren es die Wochen mit den meisten Arbeitsstunden.\n\n"
                "Das passt zu dem, was viele Menschen erleben: Wenn viel los ist, bleibt weniger Raum für Leichtes. "
                "Vielleicht hilft es, diese Woche bewusst einen Abend freizuhalten oder jemanden zu treffen, der Ihnen gut tut.\n\n"
                "Das ist keine Diagnose – nur ein Blick auf Ihre eigenen Zahlen.")
    if system.startswith("Du schreibst E-Mails im Namen von"):  # E-Mail-Entwurf vom lokalen Modell
        from .mail_fixtures import draft_answer

        return draft_answer(messages, local=True)
    if system.startswith("Du planst eine gründliche Internetrecherche"):
        return json.dumps(["Wie hat sich die Polarstern Logistik GmbH seit 2024 wirtschaftlich entwickelt?",
                           "Welche öffentlichen Aufträge und Zertifikate hat die Firma?",
                           "Gibt es Hinweise auf Zahlungsprobleme oder Rechtsstreit?"], ensure_ascii=False)
    if system.startswith("Du formulierst Suchanfragen"):
        part = _between(prompt, "Teilfrage:")
        words = [w for w in re.findall(r"[\wäöüÄÖÜß.]+", part) if len(w) > 3][:4]
        return "```json\n" + json.dumps([" ".join(words), " ".join(words[:2]) + " test 2026"], ensure_ascii=False) + "\n```"
    if system.startswith("Du liest eine Webseite"):
        page = _between(prompt, "\">\n", "\n</seite>")
        facts = [s.strip() for s in re.split(r"(?<=[.!?])\s+", page) if re.search(r"\d", s) and len(s) > 30]
        return "\n".join(f"- {f}" for f in facts[:4]) or "NICHTS"
    if system.startswith("Du prüfst den Stand"):
        if "Zahlungs" in _between(prompt, "Teilfrage:"):
            return json.dumps({"beantwortet": True,
                               "neue_fragen": ["Gibt es Insolvenzbekanntmachungen zur Polarstern Logistik GmbH?"]},
                              ensure_ascii=False)
        return '{"beantwortet": true, "neue_fragen": []}'
    if system.startswith("Du prüfst eine Recherche auf Lücken"):
        return "[]"
    if system.startswith("Du schreibst einen Abschnitt"):
        notes = re.findall(r"^- (.*)$", prompt, re.M)
        return " ".join(notes[:6])
    if system.startswith("Du fasst einen Recherchebericht"):
        cites = re.findall(r"\[(\d+)\]", prompt)
        first = cites[0] if cites else "1"
        second = cites[1] if len(cites) > 1 else first
        return (f"Die Polarstern Logistik GmbH wächst: Im März 2026 kam ein Lager in Rostock mit 140 Arbeitsplätzen hinzu "
                f"[{first}]. Öffentliche Aufträge wie die Lagerlogistik der Stadtwerke Kiel sprechen für einen etablierten "
                f"Dienstleister [{second}]. Insolvenzbekanntmachungen gibt es keine; vereinzelt berichten Subunternehmer "
                "von langen Zahlungszielen.\n---\n"
                "- Die Berichte über Zahlungsziele stammen aus einem Forum und sind nicht belegt.\n"
                "- Umsatzzahlen nennt nur das Unternehmen selbst.\n")
    return None


def kind(messages: list[dict]) -> str:
    """Welcher Auftrag der Tiefenrecherche ist das? (lesen, abschnitt, fazit, plan, suche, pruefen)"""
    system = messages[0]["content"] if messages and messages[0]["role"] == "system" else ""
    for key, start in (("lesen", "Du liest eine Webseite"), ("abschnitt", "Du schreibst einen Abschnitt"),
                       ("fazit", "Du fasst einen Recherchebericht"), ("plan", "Du planst"),
                       ("suche", "Du formulierst Suchanfragen"), ("pruefen", "Du prüfst")):
        if system.startswith(start):
            return key
    return ""


class SmallModel:
    """Verhält sich wie ein kleines lokales Modell (z. B. 8B) – so, wie es in der Praxis vorkam: Notizen mit Einleitung,
    Überschriften und Fettdruck; bei jeder dritten passenden Seite nur „NICHTS“; Abschnitte, die nur den ersten Fund
    aufgreifen; und beim Kurzfazit fällt der Rechner aus (``fail_summary``). Als ``FakeOllama.hook`` einsetzen."""

    def __init__(self, fail_summary: bool = True):
        self.reads = 0
        self.fail_summary = fail_summary

    def __call__(self, messages: list[dict], data: dict):
        what = kind(messages)
        if what == "lesen":
            self.reads += 1
            url = re.search(r'url="([^"]+)"', messages[-1]["content"]).group(1)
            paragraphs = PAGES.get(url, ("", []))[1]
            if self.reads % 3 == 0:
                return "NICHTS"
            return ("Hier sind die wichtigsten Fakten:\n\n**Ergebnisse:**\n"
                    + "\n".join(f"{i}. **Fakt {i}:** {p}" for i, p in enumerate(paragraphs, 1)))
        if what == "abschnitt":
            first = re.search(r"^- (.*)$", messages[-1]["content"], re.M).group(1)
            return f"### Abschnitt\nZusammengefasst: {first}"
        if what == "fazit" and self.fail_summary:
            return 500
        return None
