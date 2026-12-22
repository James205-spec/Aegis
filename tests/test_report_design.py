"""Gemeinsames Berichtsdesign (aegis.reports): Seitenrahmen, Belegmarken, Diagramme, Markdown-Dokumente."""
import io

from pypdf import PdfReader
from reportlab.platypus import Paragraph, Spacer

from aegis.agent.documents import markdown_to_pdf
from aegis.reports import charts
from aegis.reports import design as D


def _text(pdf: bytes) -> tuple[PdfReader, str]:
    reader = PdfReader(io.BytesIO(pdf))
    return reader, "\n".join(page.extract_text() or "" for page in reader.pages)


def _build(story, **kwargs) -> bytes:
    buf = io.BytesIO()
    doc = D.ReportDoc(buf, "Testbericht · Ægis", "Musterfirma GmbH", "Untertitel", "Meta", "Kopfzeile",
                      meta=[("Erstellt", "18.11.2026"), ("Quellen", "3")], **kwargs)
    doc.build_story(story)
    return buf.getvalue()


def test_fonts_are_plex_with_fallback_for_rare_glyphs():
    D.register_fonts()
    from reportlab.pdfbase import pdfmetrics
    assert "IBMPlexSans" in pdfmetrics.getRegisteredFontNames() or D.SANS in pdfmetrics.getRegisteredFontNames()
    # Zeichen, die Plex nicht hat, laufen über die Ersatzschrift statt als Kästchen
    out = D.t("Prüfung ✓ → Ægis")
    assert "Ægis" in out and "Prüfung" in out


def test_report_doc_has_cover_toc_page_numbers_and_bookmarks():
    D.begin_document([1, 2])
    sec = D.Sections()
    story = [D.contents()]
    for title in ("Zusammenfassung", "Befunde", "Quellen"):
        story += sec.head(title)
        story += [D.p("Inhalt " * 900)]
    pdf = _build(story)
    reader, text = _text(pdf)
    pages = len(reader.pages)
    assert pages >= 4
    assert f"Seite 2 von {pages}" in text
    assert "KAPITEL 1" in text and "KAPITEL 3" in text
    assert "VERTRAULICH" in text.upper()
    titles = " ".join(o.title for o in reader.outline if not isinstance(o, list))
    assert "Zusammenfassung" in titles and "Quellen" in titles


def test_evidence_marks_link_only_to_known_sources():
    D.begin_document([1, 3])
    linked, unknown = D.ref([1]), D.ref([7])
    assert 'href="#quelle-1"' in linked
    assert "href" not in unknown and "[7]" in unknown
    assert D.ref(None) == ""
    # Im PDF werden daraus interne Sprungziele
    story = [Paragraph(D.t("Befund") + D.ref([1, 3]), D.S["body"]), Spacer(1, 400),
             D.sources_table([{"n": 1, "title": "Handelsregister", "url": "https://example.org/a",
                               "source_name": "OpenRegister"},
                              {"n": 3, "title": "Presse", "url": "https://example.org/b"}])]
    reader, text = _text(_build(story))
    assert "Handelsregister" in text
    links = [a.get_object() for page in reader.pages for a in (page.get("/Annots") or [])]
    assert any(link.get("/Dest") or (link.get("/A") or {}).get("/S") == "/GoTo" for link in links)


def test_figures_are_numbered_per_document():
    D.begin_document()
    first = D.figure(D.p("A"), "Erste Grafik", source="Test")
    second = D.figure(D.p("B"), "Zweite Grafik")
    texts = [f.text for block in (first, second) for f in _flatten(block) if isinstance(f, Paragraph)]
    assert any("Abb. 1" in s for s in texts) and any("Abb. 2" in s for s in texts)
    D.begin_document()
    again = D.figure(D.p("C"), "Neu")
    assert any("Abb. 1" in f.text for f in _flatten(again) if isinstance(f, Paragraph))


def _flatten(block):
    if isinstance(block, list):
        for item in block:
            yield from _flatten(item)
    elif hasattr(block, "_content"):
        yield from _flatten(block._content)
    elif hasattr(block, "_cellvalues"):
        for row in block._cellvalues:
            for cell in row:
                yield from _flatten(cell)
    else:
        yield block


def test_vector_charts_render_every_type():
    specs = [
        {"type": "säulen", "labels": ["2022", "2023", "2024"], "unit": "€",
         "series": [{"name": "Umsatz", "values": [1_200_000, 1_450_000, 980_000]}]},
        {"type": "linie", "labels": ["Jan", "Feb", "Mär", "Apr"], "unit": "",
         "series": [{"name": "A", "values": [1, 4, 2, 5]}, {"name": "B", "values": [2, 2, 3, 1]}]},
        {"type": "balken", "labels": ["Presse", "Register"], "unit": "",
         "series": [{"name": "Treffer", "values": [12, 4]}]},
        {"type": "anteile", "labels": ["hoch", "mittel", "niedrig"], "unit": "",
         "series": [{"name": "Befunde", "values": [2, 3, 5]}]},
    ]
    for spec in specs:
        drawing = charts.draw(spec, width=160 * 2.83, height=60 * 2.83)
        assert drawing.width > 0 and drawing.contents
    assert charts.compact(1_450_000) in ("1,45 Mio.", "1,5 Mio.", "1,4 Mio.") or "Mio" in charts.compact(1_450_000)


def test_verdict_panel_and_findings_register_show_words_not_only_colors():
    D.begin_document()
    findings = [{"severity": "hoch", "title": "Sanktionstreffer", "detail": "Name auf EU-Liste", "sources": [1]},
                {"severity": "info", "title": "Domain alt", "detail": "Seit 2004 registriert"}]
    story = [D.verdict_panel(42, "hoch", "Zwei Auffälligkeiten.", "Hinweis"),
             *D.findings_register(findings), D.finding_matrix(findings) or Spacer(1, 1)]
    _, text = _text(_build(story))
    assert "Sanktionstreffer" in text and "42" in text
    assert "HOCH" in text.upper()


def test_markdown_document_uses_report_style_with_numeric_columns():
    md = "# Quartalsbericht\n\nEinleitung mit **fett**.\n\n## Zahlen\n\n| Posten | Betrag |\n|---|---|\n" \
         "| Umsatz | 1.200 € |\n| Kosten | 800 € |\n\n- Punkt eins\n- Punkt zwei\n"
    pdf = markdown_to_pdf(md, "Quartalsbericht")
    reader, text = _text(pdf)
    assert "Quartalsbericht" in text and "Umsatz" in text and "Punkt zwei" in text
    assert "Seite 1 von 1" in text
    names = " ".join(str(page["/Resources"]["/Font"][k].get_object().get("/BaseFont"))
                     for page in reader.pages for k in page["/Resources"]["/Font"])
    assert "Inter" in names
