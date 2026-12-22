"""PDF reports in the user's language (nightly list L4e): frame, headings and fixed texts of every report."""
from __future__ import annotations

from aegis import servertext
from aegis.reports import design as D

from .test_osint import _pdf_parts, fx, osint, run  # noqa: F401 – the OSINT fixture and helpers


def test_report_texts_follow_the_language_of_the_request_or_job():
    assert D.tr("Rechtlicher Hinweis") == "Rechtlicher Hinweis" and D.date(1766400000, False) == "22.12.2025"
    with servertext.using("en"):
        assert D.tr("Rechtlicher Hinweis") == "Legal notice"
        assert D.tr("erstellt") == "created"  # a single-word label too
        assert D.tr("Polarstern Logistik GmbH") == "Polarstern Logistik GmbH"  # names stay as they are
        assert D.Paragraph("Sanktionslisten", D.S["body"]).text == "Sanctions lists"
        assert D.date(1766400000, False) == "2025-12-22"
    assert servertext.LANG.get() == "de"


def test_osint_report_in_english(osint):  # noqa: F811
    osint.put("/api/settings", json={"openregister_api_key": fx.OPENREGISTER_KEY})
    case = run(osint, "company", "Polarstern Logistik GmbH", "lieferantenpruefung", domain="polarstern-logistik.example")
    info = osint.post(f"/api/osint/cases/{case['id']}/report", headers={"X-Aegis-Lang": "en"}).json()
    text, _, pages = _pdf_parts(osint.get(info["url"]).content)
    for part in ("OSINT REPORT · COMPANY CHECK", "THE ESSENTIALS IN BRIEF", "PROFILE · A CLICK ON [n] OPENS THE SOURCE",
                 f"Page 1 of {pages}", "Methodology and legal notice", "This report is based solely on publicly",
                 "Sanctions lists", "Polarstern Logistik GmbH"):
        assert part in text, part
    for part in ("Seite 1 von", "DAS WICHTIGSTE IN KÜRZE", "Methodik und rechtlicher Hinweis", "OSINT-BERICHT"):
        assert part not in text, part
