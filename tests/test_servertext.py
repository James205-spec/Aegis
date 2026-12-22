"""Server texts in the user's language (nightly list L4): catalog, matching and the API's error messages."""
from __future__ import annotations

import json
import re
from pathlib import Path

from aegis import servertext

ROOT = Path(__file__).resolve().parents[1]
AEGIS = ROOT / "aegis"
CATALOG = json.loads((AEGIS / "i18n" / "en.json").read_text(encoding="utf-8"))
# Every module: each message it raises needs an English text
COVERED = sorted(AEGIS.rglob("*.py"))
# Texts the server sends without raising them, or that are inserted into other messages
EXTRA = {"Anfrage von fremdem Ursprung abgelehnt.", "Spracherkennung", "Sprachausgabe", "ist gerade nicht erreichbar",
         "ist von diesem Gerät aus nicht erreichbar", "hat das Modell „{model}“ nicht",
         "Ein Ersatzrechner ist unter Lokale KI ausgeschaltet.",
         # labels in front of a list ("Nach Anbieter: Mistral 1,20 €, …"), translated piece by piece in messages
         "Nach Anbieter", "Nach Bereich", "Vorlagen"}
# Messages that read the same in both languages (a product name and a placeholder)
SAME = {"Binance: {data_get_msg_if_isinstan}", "DevTools {path}: {reply_status}",
        "Google Cloud Vision: {clip_response_error_get_}", "Jupiter: {data_get_error_or_kein_t}",
        "Jupiter: {data_get_error_or_respon}", "Mistral OCR", "Ollama: {str_event_error_300}", "Ollama: {text_300}",
        "PumpPortal: {response_text_120_or_res}", "bunq: {errors}", "format", "stand:{have}",
        "unknown adapter weight {name}", "{len_open_parts} adapter matrices have no counterpart in the base model"}


def _placeholders(text: str) -> list[str]:
    return sorted(servertext.PLACEHOLDER.findall(text))


def test_every_raised_message_of_the_covered_modules_has_an_english_text():
    missing = [f"{Path(path).name}: {text}" for text, path in servertext.raised_texts(COVERED).items()
               if text not in CATALOG and text not in SAME and not re.fullmatch(r"[A-Za-z ]+", text)]
    assert not missing, "\n".join(missing)


def test_catalog_entries_keep_their_placeholders_and_are_english():
    for german, english in CATALOG.items():
        assert _placeholders(german) == _placeholders(english), german
        assert not re.search("[äöüßÄÖÜ]", english), english
        assert english != german, german


def test_every_catalog_entry_still_exists_in_the_code():
    known = servertext.code_texts(sorted(AEGIS.rglob("*.py"))) | EXTRA
    stale = [german for german in [*CATALOG, *SAME] if german not in known]
    assert not stale, "\n".join(stale)


def test_translate_exact_templates_nested_and_unknown():
    assert servertext.translate("Skill nicht gefunden.", "en") == "Skill not found."
    assert servertext.translate("Skill nicht gefunden.", "de") == "Skill nicht gefunden."
    assert servertext.translate("Unbekannte Einstellung: radar_enabled", "en") == "Unknown setting: radar_enabled"
    assert servertext.translate("Tiefenrecherche nicht möglich: Wallet nicht gefunden.", "en") \
        == "Deep research not possible: Wallet not found."
    assert servertext.translate("Etwas ganz anderes.", "en") == "Etwas ganz anderes."
    assert servertext.translate("", "en") == "" and servertext.translate(None, "en") is None
    # a captured value is translated too, when the catalog knows it
    assert servertext.translate("Die Sprachausgabe ist ausgeschaltet (Einstellungen → Sprache).", "en") \
        == "Speech output is switched off (Settings → Voice)."
    assert servertext.translate("Der Kopplungscode stimmt nicht (noch 2 Versuche).", "en") \
        == "The pairing code is wrong (2 attempts left)."
    # parts of a sentence, an empty one included, and spaces around a part
    assert servertext.translate("Gewählt ist „Mac“ – der hat das Modell „qwen3:8b“ nicht. Ein Ersatzrechner ist unter "
                                "Lokale KI ausgeschaltet. Im Lokal-Modus schickt Ægis nichts in die Cloud.", "en") \
        == ("“Mac” is chosen – it doesn't have the model “qwen3:8b”. A substitute computer is switched off under Local "
            "AI. In local mode Ægis sends nothing to the cloud.")
    assert servertext.translate("Gewählt ist „Mac“ – der ist gerade nicht erreichbar. Im Lokal-Modus schickt Ægis "
                                "nichts in die Cloud.", "en") \
        == "“Mac” is chosen – it can't be reached right now. In local mode Ægis sends nothing to the cloud."


def test_language_of_a_request():
    assert servertext.language_of({"x-aegis-lang": "en"}) == "en"
    assert servertext.language_of({"x-aegis-lang": "fr", "accept-language": "en-US,en;q=0.9"}) == "en"
    assert servertext.language_of({"accept-language": "de-DE,de;q=0.9,en;q=0.8"}) == "de"
    assert servertext.language_of({}) == "de"


def test_api_errors_follow_the_language_the_web_app_sends(admin):
    url = "/api/conversations/gibt-es-nicht"
    assert admin.get(url).json()["detail"] == "Unterhaltung nicht gefunden."
    assert admin.get(url, headers={"X-Aegis-Lang": "en"}).json()["detail"] == "Conversation not found."
    assert admin.get(url, headers={"Accept-Language": "en-GB,en"}).json()["detail"] == "Conversation not found."
    assert admin.get(url, headers={"X-Aegis-Lang": "de", "Accept-Language": "en"}).json()["detail"] \
        == "Unterhaltung nicht gefunden."


def test_json_responses_translate_labels_but_not_values():
    data = {"status": "abgebrochen", "status_label": "Abgebrochen", "kind": "Firmenwissen", "path": "Firmenwissen",
            "kinds": {"wissen": {"label": "Firmenwissen", "hint": "Produkte, Abläufe, Ansprechpartner – Fragen und "
                                 "Antworten aus Ihren Wissensdatenbanken.", "icon": "book"}},
            "notes": ["Tipp: Einige Beispiele als Testfragen markieren – dann bewertet Ægis das Ergebnis an Fragen, die "
                      "das Modell beim Training nie gesehen hat.", "abgebrochen", "Etwas Eigenes"],
            "n": 3, "ok": True}
    out = servertext.translate_json(data, "en")
    assert out["status"] == "abgebrochen" and out["kind"] == "Firmenwissen" and out["path"] == "Firmenwissen"
    assert out["status_label"] == "Cancelled"
    assert out["kinds"]["wissen"]["label"] == "Company knowledge"
    assert out["kinds"]["wissen"]["hint"].startswith("Products, processes, contacts")
    assert out["kinds"]["wissen"]["icon"] == "book"
    assert out["notes"][0].startswith("Tip: mark some examples") and out["notes"][1:] == ["abgebrochen", "Etwas Eigenes"]
    assert out["n"] == 3 and out["ok"] is True
    assert servertext.translate_json(data, "de") is data


def test_api_answers_carry_server_texts_in_the_users_language(admin):
    german = admin.get("/api/finetune/meta").json()
    english = admin.get("/api/finetune/meta", headers={"X-Aegis-Lang": "en"}).json()
    assert german["kinds"]["richtlinien"]["label"] == "Richtlinien & Regeln"
    assert english["kinds"]["richtlinien"]["label"] == "Policies & rules"
    assert set(english["kinds"]) == set(german["kinds"])  # keys the web app relies on stay as they are


def test_built_in_skills_team_roles_and_connectors_reach_english_users():
    skills = servertext.translate_json([{"slug": "email", "name": "E-Mail verfassen"}], "en")
    assert skills[0] == {"slug": "email", "name": "Write email"}
    role = servertext.translate_json({"label": "Recherche", "role": "Rechercheagentin", "names": ["Vera"]}, "en")
    assert role == {"label": "Research", "role": "Research agent", "names": ["Vera"]}
    option = servertext.translate_json({"options": [["lesen", "Nur lesen (GET)"]]}, "en")
    assert option == {"options": [["lesen", "Read only (GET)"]]}
    assert servertext.translate_json({"state": "läuft", "note": "läuft"}, "en") == {"state": "läuft", "note": "läuft"}


def test_a_template_with_a_single_fixed_word_does_not_swallow_a_phrase():
    assert servertext.translate("Modell qwen3:8b", "en") == "Model qwen3:8b"
    assert servertext.translate("Modell für Telegram", "en") == "Modell für Telegram"
