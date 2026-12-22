"""Translation framework (nightly list L1, 0.91.0): catalogs, keys used in the web app, the language choice per user."""
from __future__ import annotations

import json
import re
from pathlib import Path

from aegis import navigation, sprache

WEB = Path(__file__).resolve().parents[1] / "aegis" / "web"
CATALOGS = {path.stem: json.loads(path.read_text(encoding="utf-8")) for path in (WEB / "i18n").glob("*.json")}
# t('key' …) or t(`prefix.${…}` …) in the JS code
T_CALL = re.compile(r"""\b(?:t|tNodes)\(\s*(['"])([\w.-]+)\1""")
# tn('key', n) – needs key.one and key.other
TN_CALL = re.compile(r"""\btn\(\s*(['"])([\w.-]+)\1""")
T_DYNAMIC = re.compile(r"""\bt\(\s*`([\w.-]+)\.\$\{""")
# Files that promise to have no German text outside the catalog (marker comment at the top)
MARKER = "// i18n: all texts from the catalog"
GERMAN = re.compile(r"""(['"`])(?:(?!\1).)*(?:[äöüßÄÖÜ]|\b(?:und|oder|nicht|bitte|Sie|ist|wird|mit|für)\b)(?:(?!\1).)*\1""")


def _js_files():
    return sorted((WEB / "js").rglob("*.js"))


def test_every_language_of_the_server_has_a_catalog_and_the_same_keys():
    assert set(CATALOGS) == set(sprache.LANGUAGES)
    source = CATALOGS[sprache.SOURCE]
    for code, catalog in CATALOGS.items():
        assert set(catalog) == set(source), f"{code}: missing {set(source) - set(catalog)}, extra {set(catalog) - set(source)}"
        for key, text in catalog.items():
            assert isinstance(text, str) and text.strip(), f"{code}:{key} is empty"
            assert set(re.findall(r"\{(\w+)\}", text)) == set(re.findall(r"\{(\w+)\}", source[key])), \
                f"{code}:{key} has other placeholders than German"


def test_the_client_knows_the_same_languages():
    code = (WEB / "js" / "i18n.js").read_text(encoding="utf-8")
    block = code.split("export const LANGUAGES = {")[1].split("};")[0]
    assert set(re.findall(r"^\s*(\w+): \{", block, re.M)) == set(sprache.LANGUAGES)


def test_every_key_used_in_the_web_app_is_in_the_catalog():
    source = CATALOGS[sprache.SOURCE]
    used, prefixes = set(), set()
    for path in _js_files():
        text = path.read_text(encoding="utf-8")
        used |= {m.group(2) for m in T_CALL.finditer(text)}
        used |= {f"{m.group(2)}.{form}" for m in TN_CALL.finditer(text) for form in ("one", "other")}
        prefixes |= {m.group(1) for m in T_DYNAMIC.finditer(text)}
    assert used, "no t('…') calls found"
    assert sorted(used - set(source)) == []
    for prefix in prefixes:  # t(`nav.${id}`) – at least one key with that prefix
        assert any(key.startswith(prefix + ".") for key in source), prefix


def test_navigation_is_fully_translated():
    source = CATALOGS[sprache.SOURCE]
    for entry in navigation.CATALOG:
        assert source[f"nav.{entry.id}"] == entry.label  # German stays exactly what the server sends
        assert CATALOGS["en"][f"nav.{entry.id}"] != "" and not re.search("[äöüß]", CATALOGS["en"][f"nav.{entry.id}"])
        assert source[f"navdesc.{entry.id}"] == entry.description  # shown as sent when the wording changes
    for category in navigation.CATEGORIES:
        assert f"navcat.{category}" in source


def test_files_marked_as_translated_have_no_german_literals():
    marked = [p for p in _js_files() if MARKER in p.read_text(encoding="utf-8")]
    assert marked, "at least i18n.js carries the marker"
    for path in marked:
        for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
            code = line.split("//")[0]
            assert not GERMAN.search(code), f"{path.name}:{number}: {line.strip()}"
            # Numbers and dates follow the chosen language: locale() instead of a fixed 'de-DE'
            assert path.name == "i18n.js" or ("'de-DE'" not in code and '"de-DE"' not in code), f"{path.name}:{number}: {line.strip()}"


def test_english_catalog_contains_no_german_leftovers():
    for key, text in CATALOGS["en"].items():
        if key.startswith("lang.") and "Deutsch" in text:
            continue
        assert not re.search(r"[äöüß]", text), f"en:{key} = {text}"


def test_language_choice_is_stored_per_user_and_reported_at_start(admin):
    client = admin
    assert client.get("/api/auth/status").json()["sprache"] == ""
    data = client.get("/api/sprache").json()
    assert data["current"] == "" and [lang["code"] for lang in data["languages"]] == ["de", "en"]
    assert client.put("/api/sprache", json={"sprache": "Englisch"}).json()["current"] == "en"
    assert client.get("/api/auth/status").json()["sprache"] == "en"
    assert client.put("/api/sprache", json={"sprache": "Klingonisch"}).status_code == 400
    assert client.put("/api/sprache", json={"sprache": ""}).json()["current"] == ""


def test_find_and_text():
    assert sprache.find("English") == "en" and sprache.find("englisch") == "en" and sprache.find("de-DE") == "de"
    assert sprache.find("automatisch") == "" and sprache.find("Latein") is None
    text = sprache.as_text({"current": "en", "languages": [
        {"code": "de", "label": "Deutsch", "current": False}, {"code": "en", "label": "English", "current": True}]})
    assert "● English" in text and "○ Automatisch" in text


def test_every_tool_and_category_has_an_english_name():
    """Chat steps and the abilities list show tool names from the catalog (0.95.0); German stays the server's label."""
    from aegis.agent import tools

    de, en = CATALOGS["de"], CATALOGS["en"]
    for tool in tools.TOOLS:
        assert de.get(f"tool.{tool.name}") == tool.label, f"tool.{tool.name}: catalog differs from the server label"
        assert en[f"tool.{tool.name}"] and not re.search("[äöüß]", en[f"tool.{tool.name}"])
        assert de.get(f"toolcat.{tool.category}") == tool.category
    names = {tool.name for tool in tools.TOOLS}
    stale = [key for key in de if key.startswith("tool.") and key[5:] not in names]
    assert stale == [], f"catalog keys for tools that no longer exist: {stale}"


def test_every_setting_has_an_english_label_and_help():
    """Settings pages show labels and help texts from the catalog (0.96.0); German stays the server's text."""
    from aegis import core

    de, en = CATALOGS["de"], CATALOGS["en"]
    shown = {key: spec for key, spec in core.SETTINGS.items() if spec.group != "intern"}
    for key, spec in shown.items():
        assert de.get(f"setting.{key}") == spec.label, f"setting.{key}: catalog differs from the server label"
        assert en[f"setting.{key}"] and not re.search("[äöüß]", en[f"setting.{key}"])
        if spec.help:
            assert de.get(f"setting.{key}.help") == spec.help, f"setting.{key}.help: catalog differs from the server text"
        else:
            assert f"setting.{key}.help" not in de
    stale = [key for key in de if key.startswith("setting.") and key.split(".")[1] not in shown]
    assert stale == [], f"catalog keys for settings that no longer exist: {stale}"


def test_count_texts_have_both_forms():
    for code, catalog in CATALOGS.items():
        for key in catalog:
            if key.endswith(".one"):
                assert key[:-4] + ".other" in catalog, f"{code}:{key} without .other"
            if key.endswith(".other"):
                assert key[:-6] + ".one" in catalog, f"{code}:{key} without .one"


def test_widget_catalog_german_matches_the_server():
    """The start page translates the server's widget catalog by key; German must stay exactly what the server sends."""
    from aegis import dashboard

    source, en = CATALOGS["de"], CATALOGS["en"]
    expected = {}
    for w in dashboard.CATALOG:
        expected[f"wid.{w.id}"], expected[f"widdesc.{w.id}"] = w.title, w.description
        expected.update({f"widvar.{k}": v for k, v in w.variants})
    expected.update({"widcat." + re.sub(r"[^a-z0-9]", "", c.lower()): c for c in dashboard.CATEGORIES})
    expected.update({f"widsize.{k}": v for k, v in dashboard.SIZE_LABELS.items()})
    expected.update({f"widcolor.{k}": v for k, v in dashboard.WIDGET_COLORS.items()})
    for k, p in dashboard.PRESETS.items():
        expected[f"widpreset.{k}"], expected[f"widpresetdesc.{k}"] = p["label"], p["description"]
    for key, text in expected.items():
        assert source.get(key) == text, key
        assert en.get(key) and not re.search("[äöüßÄÖÜ]", en[key]), key


def test_whatsapp_status_and_rule_dimensions_german_matches_the_server():
    """The WhatsApp pages translate status badges and rule-based dimensions by key; German must stay the server's."""
    from aegis.social import stats

    source, en = CATALOGS["de"], CATALOGS["en"]
    expected = {f"wa.status.{s['key']}": s["label"] for s in (stats.rhythm_status(d, 30, None) for d in (1, 40, 100, 200))}
    pair = {"them": {"avg_words": 8.0, "emoji_share": 20, "question_share": 10}, "reply_them": 600.0,
            "initiated_me": 40, "sessions": 5}
    expected.update({f"wa.dim.{d['key']}": d["label"] for d in stats.rule_dimensions(pair)})
    assert len(expected) == 9
    for key, text in expected.items():
        assert source.get(key) == text, key
        assert en.get(key) and not re.search("[äöüßÄÖÜ]", en[key]), key


def test_mail_and_whatsapp_labels_german_match_the_server():
    """Mail and WhatsApp pages translate the server's label tables by key; German must stay the server's wording."""
    from aegis.mail import einordnen, entwurf, quellen
    from aegis.social import autosync, service, store

    tables = {"mailinvkind": einordnen.INVOICE_KINDS, "mailinvstatus": einordnen.INVOICE_STATUS,
              "mailtaskstatus": einordnen.TASK_STATUS, "maildraftkind": entwurf.KINDS, "maildraftstatus": entwurf.STATUS,
              "mailsource": quellen.KINDS, "warel": store.RELATIONS, "wadraftstatus": service.DRAFT_STATUS,
              "wasource": autosync.KINDS}
    source, en = CATALOGS["de"], CATALOGS["en"]
    for prefix, table in tables.items():
        for key, text in table.items():
            assert source.get(f"{prefix}.{key}") == text, f"{prefix}.{key}"
            assert en.get(f"{prefix}.{key}") and not re.search("[äöüßÄÖÜ]", en[f"{prefix}.{key}"]), f"{prefix}.{key}"


def test_wellbeing_helplines_german_match_the_server():
    """Helplines and the wellbeing note are translated only while the server's German wording is unchanged."""
    from aegis.social import wellbeing

    source, en = CATALOGS["de"], CATALOGS["en"]
    expected = {"wellbeing.serverNote": wellbeing.NOTE}
    for item in wellbeing.HELP:
        expected[f"wellbeing.help.{item['tel']}.name"] = item["name"]
        expected[f"wellbeing.help.{item['tel']}.text"] = item["text"]
    for key, text in expected.items():
        assert source.get(key) == text, key
        assert en.get(key), key


def test_mail_draft_hints_german_match_the_server():
    """The draft page translates the server's fixed model hints; their German must be a sentence the server sends."""
    import ast

    from aegis.mail import entwurf

    tree = ast.parse(Path(entwurf.__file__).read_text(encoding="utf-8"))
    texts = {n.value for n in ast.walk(tree) if isinstance(n, ast.Constant) and isinstance(n.value, str)}
    texts |= {"".join(p.value if isinstance(p, ast.Constant) else "{provider}" for p in n.values)
              for n in ast.walk(tree) if isinstance(n, ast.JoinedStr)}
    for key in ("localReady", "localMissing", "apiMissing", "apiReady"):
        assert CATALOGS["de"][f"maildraft.hint.{key}"] in texts, key


def test_osint_and_radar_labels_german_match_the_server():
    """Research and radar pages translate the server's kinds, built-in source names and fixed hints."""
    from aegis.localai import research
    from aegis.osint import service as osint_service
    from aegis.radar import catalog, classify, digest
    from aegis.radar import service as radar_service

    source, en = CATALOGS["de"], CATALOGS["en"]
    expected = {f"osintkind.{k}": v for k, v in osint_service.KINDS.items()}
    expected.update({f"osintpurpose.{k}": v for k, v in osint_service.PURPOSES.items()})
    expected.update({f"radarkind.{k}": v for k, v in catalog.KINDS.items()})
    expected.update({f"radaritem.{k}": v for k, v in classify.KIND_LABELS.items()})
    for key, text in source.items():
        if key.startswith("radarsrc."):
            names = {d.name for d in catalog.DEFAULTS}
            assert text in names and key == "radarsrc." + re.sub(r"[^a-z0-9]", "", text.lower()), key
    for key, text in expected.items():
        assert source.get(key) == text, key
        assert en.get(key) and not re.search("[äöüßÄÖÜ]", en[key]), key
    code = Path(research.__file__).read_text(encoding="utf-8") + Path(digest.__file__).read_text(encoding="utf-8")
    assert source["osintdeep.reason.noLocalModel"] in code
    assert '"kommt in Kürze"' in code and 'f"{day} um {moment.strftime(\'%H:%M\')} Uhr"' in code
    tables = {"radar.notify": radar_service.NOTIFY, "radar.delivery": digest.DELIVERY,
              "radar.deliveryHelp": digest.DELIVERY_HELP}
    for prefix, table in tables.items():
        for k, v in table.items():
            assert source.get(f"{prefix}.{k}") == v, f"{prefix}.{k}"


def test_this_computer_names_german_match_the_server():
    """Local AI shows the server's name for the computer Ægis runs on in the user's language."""
    from aegis.localai import service

    code = Path(service.__file__).read_text(encoding="utf-8")
    for key in ("lokal.thisMac", "lokal.thisPc", "lokal.thisPi", "lokal.thisComputer"):
        assert f'return "{CATALOGS["de"][key]}"' in code, key


def test_fine_tuning_levels_methods_and_durations_german_match_the_server():
    """The training page translates the server's levels, methods and durations by key (L3h)."""
    from aegis.finetune import catalog, service

    source = CATALOGS[sprache.SOURCE]
    for key, preset in service.PRESETS.items():
        assert source.get(f"ftpreset.{key}") == preset["label"], key
        assert source.get(f"ftpreset.{key}.hint") == preset["hint"], key
    for key, method in catalog.METHODS.items():
        assert source.get(f"ftmethod.{key}") == method["label"], key
        assert source.get(f"ftmethod.{key}.hint") == method["hint"], key
    for minutes, label in service.DURATIONS.items():
        assert source.get(f"ftduration.{minutes}") == label, minutes
    for key, label in service.STATUS_LABELS.items():
        assert source.get(f"ftstatus.{key}") == label, key
    for key, label in service.PHASE_LABELS.items():
        assert source.get(f"ftphase.{key}") == label, key
    from aegis.finetune import autopilot
    for key, label in autopilot.STATUS_LABELS.items():  # the autopilot shares the state words of a training
        assert source.get(f"ftstatus.{key}") == label, key
