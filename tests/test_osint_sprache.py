"""OSINT findings in the user's language (nightly list L4e2): titles, details and advice of every check."""
from __future__ import annotations

import re

from aegis import servertext

from .test_osint import _pdf_parts, fx, osint, run  # noqa: F401 – the OSINT fixture and helpers

GERMAN = re.compile(r"\b(und|oder|nicht|ist|sind|wurde|werden|laut|seit|bei|der|die|das)\b")


def test_texts_put_together_are_translated_sentence_by_sentence():
    with servertext.using("en"):
        compose = servertext.compose
        # Two sentences, the second glued on in the code
        assert compose("Handelsregister: „A GmbH“ · Impressum: „B GmbH“. Die Website gehört womöglich einer "
                       "anderen Gesellschaft.") == ("Commercial register: “A GmbH” · imprint: “B GmbH”. The website "
                                                    "may belong to a different company.")
        # A list: the template for one item may not swallow the others
        assert compose("Jonas Brandt (seit 24.09.2026); Marta Lindqvist (seit 15.05.2025)") == (
            "Jonas Brandt (since 24.09.2026); Marta Lindqvist (since 15.05.2025)")
        # A label with a colon in front of a known message, and a label with a count
        assert compose("Alle Vertretungsberechtigten sind seit weniger als sechs Monaten im Amt: Rafael Mertens "
                       "(seit 19.08.2026).") == ("All authorised representatives have been in office for less than "
                                                 "six months: Rafael Mertens (since 19.08.2026).")
        assert compose("Themen: Betrug (2), Sanktionen (1).") == "Topics: Fraud (2), Sanctions (1)."
        # Names and values in between stay as they are
        assert compose("Polarstern Logistik GmbH, Hafenstraße 1") == "Polarstern Logistik GmbH, Hafenstraße 1"
    assert servertext.compose("Themen: Betrug (2).") == "Themen: Betrug (2)."  # German stays German


def test_findings_of_a_company_check_in_english(osint):  # noqa: F811
    osint.put("/api/settings", json={"openregister_api_key": fx.OPENREGISTER_KEY})
    case = run(osint, "company", "Polarstern Logistik GmbH", "lieferantenpruefung", domain="polarstern-logistik.example")
    german = osint.get(f"/api/osint/cases/{case['id']}").json()["result"]["findings"]
    english = osint.get(f"/api/osint/cases/{case['id']}", headers={"X-Aegis-Lang": "en"}).json()["result"]["findings"]
    assert len(german) == len(english) > 20
    assert any(f["title"] == "Möglicher Sanktionstreffer im Management: Viktor Eisenberg" for f in german)
    assert any(f["title"] == "Possible sanctions match in the management: Viktor Eisenberg" for f in english)
    assert [f["severity"] for f in german] == [f["severity"] for f in english]  # values for the program stay
    still_german = [f["title"] for f in english if GERMAN.search(f["title"])]
    assert not still_german, still_german
    advice = [f["advice"] for f in english if f["advice"] and GERMAN.search(f["advice"])]
    assert not advice, advice
    # The PDF shows the same findings in English
    info = osint.post(f"/api/osint/cases/{case['id']}/report", headers={"X-Aegis-Lang": "en"}).json()
    text = _pdf_parts(osint.get(info["url"]).content)[0]
    assert "Possible sanctions match in the management" in text and "Möglicher Sanktionstreffer" not in text
