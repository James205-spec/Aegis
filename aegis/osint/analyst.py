"""KI-Analyse einer Recherche: Ein Sprachmodell sucht in den gesammelten Fakten nach Ungereimtheiten.

Die regelbasierten Prüfungen finden, was sich als Regel fassen lässt. Das Modell verbindet darüber hinaus Befunde
miteinander – zeitliche Zusammenhänge, Widersprüche zwischen Quellen, Unplausibles – und formuliert Rückfragen an
den Geschäftspartner.

Leitplanken:
- Das Modell bekommt nur die verdichteten Ergebnisse der Recherche (keine Rohdaten, keine Geburtsdaten) und darf
  nichts hinzuerfinden: Jede Aussage muss Belege nennen (Befund B…, Eckdatum E…). Aussagen ohne gültigen Beleg
  verwirft Ægis, bevor sie jemand sieht.
- Die KI-Analyse ändert die Risikobewertung nicht. Sie steht als eigener, gekennzeichneter Abschnitt im Bericht.
- Anbieter und Modell legt ein Administrator fest (Einstellungen → OSINT). Ohne eingerichteten Anbieter oder im
  Demo-Modus entfällt der Schritt.
"""
from __future__ import annotations

import datetime as dt
import json
import logging
import re
import time

from .report import Report

log = logging.getLogger("aegis.osint")

PROVIDERS = ("mistral", "openai", "anthropic", "custom")
WEIGHTS = ("hoch", "mittel", "niedrig")
MAX_ITEMS = 8

SYSTEM = """Du bist Analyst für Geschäftspartnerprüfungen (Due Diligence) in einem deutschen Unternehmen.
Du erhältst als JSON die Ergebnisse einer OSINT-Recherche aus öffentlichen Quellen: Eckdaten (E1, E2 …), Befunde
(B1, B2 …), Bilder der Website (F1, F2 … mit Beschreibung eines Bildmodells) und Auszüge aus Registern, Impressum,
Karte, EU-Ausschreibungen und Presse.

Deine Aufgabe: Finde Ungereimtheiten, die erst im Zusammenhang sichtbar werden. Achte besonders auf
- zeitliche Zusammenhänge (z. B. Wechsel der Geschäftsführung kurz vor einem Umsatzeinbruch, Umzug nach einer
  Negativmeldung, Namensänderung nach einem Verfahren),
- Widersprüche zwischen Quellen (Register, Impressum, LEI, Wikidata, Website, Bilder, Karte, Ausschreibungen, Presse),
- Bilder, die nicht zum Rest passen (gezeigtes Gebäude oder Büro passt nicht zum Gebäude am Sitz laut Karte, Siegel
  ohne Beleg, Stockfotos als Team, Text im Bild mit anderer Anschrift),
- Unplausibles (Umsatz, Mitarbeiter, Kapital, Gebäude, Alter und Auftreten passen nicht zusammen),
- Lücken: Angaben, die man bei einer solchen Firma erwarten würde und die fehlen.

Regeln:
1. Nutze ausschließlich die gelieferten Daten. Erfinde keine Fakten, Zahlen, Namen oder Quellen.
2. Jede Ungereimtheit braucht Belege: die Kennungen der Befunde, Eckdaten und Bilder, auf die sie sich stützt.
3. Wiederhole Befunde nicht einzeln – verbinde sie und erkläre, warum die Kombination auffällt.
4. Formuliere als Hinweis, nicht als Tatsache. Keine Vorwürfe, keine Aussagen über das Privatleben von Personen.
5. Wenn nichts auffällt, sage das und gib eine leere Liste zurück.
6. Antworte auf Deutsch und ausschließlich mit einem JSON-Objekt in genau dieser Form:
{"fazit": "zwei bis vier Sätze",
 "ungereimtheiten": [{"titel": "kurz", "erklaerung": "zwei bis drei Sätze", "belege": ["B1", "E3"],
                      "gewicht": "hoch|mittel|niedrig", "sicherheit": "hoch|mittel|niedrig"}],
 "fragen": ["Rückfrage an den Geschäftspartner"],
 "naechste_schritte": ["konkreter Prüfschritt"]}"""


def target_model(core) -> tuple[str, str] | None:
    """(Anbieter, Modell) für die Analyse – oder ``None``, wenn sie nicht laufen soll (aus oder Demo-Modus)."""
    from . import ai

    if not core.get_bool("osint_ai_enabled"):
        return None
    return ai.resolve(core, core.get("osint_ai_model"))


def _clip(value, limit: int = 300) -> str:
    text = " ".join(str(value or "").split())
    return text if len(text) <= limit else text[:limit - 1] + "…"


def dossier(report: Report, case: dict) -> tuple[dict, set[str]]:
    """Verdichtete Fassung der Recherche für das Modell und die Menge der gültigen Belegkennungen."""
    s = report.sections
    facts = [{"id": f"E{i}", "merkmal": f["label"], "wert": _clip(f["value"], 200)}
             for i, f in enumerate(report.facts, 1)]
    findings = [{"id": f"B{i}", "schwere": f["severity"], "bereich": f["area"], "titel": f["title"],
                 "detail": _clip(f["detail"], 360)} for i, f in enumerate(report.ordered_findings(), 1)]
    data: dict = {"ziel": case["target"], "art": case["kind"], "zweck": case.get("purpose", ""),
                  "stand": dt.date.today().isoformat(), "eckdaten": facts, "befunde": findings}
    reg = s.get("register") or {}
    if reg.get("found"):
        data["handelsregister"] = {
            "name": reg["name"], "rechtsform": reg["legal_form_label"], "status": reg["status_label"],
            "register": reg["register"], "sitz": reg["address"], "eingetragen_seit": reg["incorporated"],
            "kapital_eur": reg["capital"], "gegenstand": _clip(reg["purpose"], 400), "branche": reg["industry"],
            "vertretung": [{"name": p["name"], "rolle": p["role"], "seit": p["since"], "ort": p["city"]}
                           for p in reg["management"][:10]],
            "ausgeschieden": [{"name": p["name"], "rolle": p["role"], "von": p["since"], "bis": p["until"]}
                              for p in reg["former_management"][:10]],
            "gesellschafter": [{"name": o["name"], "art": o["kind"], "anteil_prozent": o["share"],
                                "land": o["country"], "seit": o["since"]} for o in reg["owners"][:12]],
            "fruehere_namen": reg["names"], "anschriften": reg["addresses"], "kapitalhistorie": reg["capitals"],
            "kennzahlen": [{k: r.get(k) for k in ("year", "revenue", "earnings", "equity", "total_assets",
                                                  "liabilities", "cash", "employees")} for r in reg["financials"]],
            "abschluesse": reg["reports"], "insolvenz": reg["insolvencies"], "website": reg["website"],
            "ergebnisabfuehrung_an": reg["profit_transfer"],
        }
    elif reg.get("candidates"):
        data["handelsregister"] = {"hinweis": "nicht eindeutig zugeordnet",
                                   "kandidaten": [f"{c['name']} ({c['register']}, {c['court']})"
                                                  for c in reg["candidates"][:5]]}
    lei = s.get("company")
    if lei:
        data["lei_register"] = {k: lei.get(k) for k in ("name", "lei", "address", "headquarters", "register_number",
                                                        "status", "lei_status_label", "created", "last_update")}
        relations = s.get("relations") or {}
        data["lei_register"]["mutter"] = (relations.get("parent") or {}).get("name")
        data["lei_register"]["konzernspitze"] = (relations.get("ultimate_parent") or {}).get("name")
    wd = s.get("wikidata") or {}
    if wd.get("found"):
        data["wikidata"] = {k: wd.get(k) for k in ("name", "description", "inception", "hq", "industry", "ceo",
                                                   "parent", "owner", "subsidiaries", "employees", "revenue",
                                                   "website") if wd.get(k)}
    if (s.get("consistency") or {}).get("rows"):
        data["quellenabgleich"] = [{"merkmal": r["field"], "urteil": r["status"],
                                    "werte": {c["source"]: c["value"] for c in r["values"]}}
                                   for r in s["consistency"]["rows"]]
    site = s.get("site") or {}
    if site.get("found"):
        data["standort"] = {"anschrift": site.get("address"), "gebaeude": site.get("hq"),
                            "gebaeude_im_umkreis": (site.get("counts") or {}).get("buildings")}
    news = (s.get("news") or {}).get("articles") or []
    if news:
        data["presse"] = [{"datum": a["date"], "titel": _clip(a["title"], 160), "hinweis": a.get("flags") or []}
                          for a in news[:12]]
    hits = (s.get("sanctions") or {}).get("hits") or []
    if hits:
        data["sanktionstreffer"] = [{"geprueft": h["query"], "rolle": h.get("role"), "eintrag": h["name"],
                                     "liste": h.get("list_label"), "aehnlichkeit": h["score"]} for h in hits[:6]]
    for key, label in (("registration", "domain_registrierung"), ("archive", "web_archiv"), ("vat", "ust_id")):
        if s.get(key):
            data[label] = {k: v for k, v in s[key].items() if isinstance(v, (str, int, float, bool)) and v != ""}
    if (s.get("breaches") or {}).get("items"):
        data["datenlecks"] = [{"dienst": b["title"], "datum": b["date"], "konten": b["count"]}
                              for b in s["breaches"]["items"][:5]]
    imp = s.get("imprint") or {}
    if imp.get("found"):
        data["impressum"] = {k: imp.get(k) for k in ("name", "street", "postal_code", "city", "co", "po_box",
                                                     "register_court", "register_type", "register_number", "vat_id",
                                                     "management", "email", "method") if imp.get(k)}
    social = s.get("social") or {}
    if social.get("profiles") or social.get("placeholders"):
        data["social_media"] = {"profile": [{"netzwerk": p["label"], "name": p["handle"], "passt_zum_namen": p.get("fits")}
                                            for p in social.get("profiles") or []][:10],
                                "platzhalter": [p["url"] for p in social.get("placeholders") or []][:4],
                                "wikidata": {k: v["handle"] for k, v in (social.get("wikidata") or {}).items()}}
    pictures = []
    for img in (s.get("images") or {}).get("items") or []:
        vision = img.get("vision") or {}
        entry = {"id": img["id"], "seite": img["page_kind"], "alt_text": _clip(img.get("alt"), 120)}
        if vision:
            entry.update(art=vision.get("kind_label"), beschreibung=vision.get("description"),
                         text_im_bild=vision.get("text"), siegel=vision.get("seals"), ortshinweise=vision.get("place_hints"),
                         wirkt_wie_stockfoto=vision.get("stock_look"))
        if img.get("stock"):
            entry["bildagentur"] = img["stock"]
        if (img.get("reverse") or {}).get("elsewhere"):
            entry["auch_auf"] = img["reverse"]["elsewhere"][:4]
        if img.get("gps_km") is not None:
            entry["gps_entfernung_zum_sitz_km"] = img["gps_km"]
        if img.get("exif"):
            entry["metadaten"] = img["exif"]
        pictures.append({k: v for k, v in entry.items() if v not in (None, "", [], {})})
    if pictures:
        data["bilder"] = pictures
    ted = s.get("tenders") or {}
    if ted.get("items"):
        data["ausschreibungen"] = [{"datum": i["date"], "rolle": i["role"], "auftraggeber": i["buyer"],
                                    "titel": _clip(i["title"], 140), "wert": i["value"], "waehrung": i["currency"],
                                    "ort_bieter": i["city"], "zugeordnet_ueber": i["matched_by"]} for i in ted["items"][:12]]
    if (s.get("site") or {}).get("address_source"):
        data.setdefault("standort", {})["anschrift_aus"] = s["site"]["address_source"]
    return data, {f["id"] for f in facts} | {f["id"] for f in findings} | {p["id"] for p in pictures}


def parse(text: str, valid: set[str]) -> dict:
    """Liest die Antwort des Modells und behält nur belegte Aussagen."""
    raw = text.strip()
    fenced = re.search(r"```(?:json)?\s*(\{.*\})\s*```", raw, re.S)
    if fenced:
        raw = fenced.group(1)
    elif not raw.startswith("{"):
        start, end = raw.find("{"), raw.rfind("}")
        raw = raw[start:end + 1] if 0 <= start < end else raw
    data = json.loads(raw)
    if not isinstance(data, dict):
        raise ValueError("kein JSON-Objekt")
    items, dropped = [], 0
    for item in data.get("ungereimtheiten") or []:
        if not isinstance(item, dict) or not str(item.get("titel") or "").strip():
            continue
        evidence = [str(e).strip().upper() for e in item.get("belege") or [] if isinstance(e, (str, int))]
        proven = [e for e in dict.fromkeys(evidence) if e in valid]
        if not proven:
            dropped += 1
            continue
        weight = str(item.get("gewicht") or "").lower()
        sure = str(item.get("sicherheit") or "").lower()
        items.append({"title": _clip(item["titel"], 140), "text": _clip(item.get("erklaerung"), 700),
                      "evidence": proven[:8], "weight": weight if weight in WEIGHTS else "niedrig",
                      "confidence": sure if sure in WEIGHTS else "niedrig"})
    items.sort(key=lambda i: WEIGHTS.index(i["weight"]))

    def texts(key: str) -> list[str]:
        return [_clip(x, 260) for x in data.get(key) or [] if isinstance(x, str) and x.strip()][:8]

    return {"summary": _clip(data.get("fazit"), 900), "items": items[:MAX_ITEMS], "questions": texts("fragen"),
            "steps": texts("naechste_schritte"), "dropped": dropped}


async def analyse(core, report: Report, case: dict) -> dict | None:
    """Führt die Analyse aus und legt sie unter ``sections["ai"]`` ab. Fehler brechen die Recherche nicht ab."""
    target = target_model(core)
    if target is None:
        return None
    from ..llm import LLMError, get_provider

    provider_id, model = target
    section: dict = {"model": model, "provider": provider_id}
    try:
        provider = get_provider(core, provider_id)
        section["provider_label"] = provider.label
        if not provider.configured:
            if not core.get("osint_ai_model").strip():
                return None  # nichts eingestellt und kein Schlüssel: Schritt entfällt still
            raise LLMError(f"Für {provider.label} ist kein API-Schlüssel hinterlegt – das eingestellte Modell „{model}“ "
                           "kann nicht laufen (Einstellungen → KI-Anbieter).")
        data, valid = dossier(report, case)
        if len(valid) < 3:
            return None  # zu wenig Material für eine sinnvolle Analyse
        started = time.monotonic()
        result = await provider.chat(model, [
            {"role": "system", "content": SYSTEM},
            {"role": "user", "content": json.dumps(data, ensure_ascii=False, default=str)}], temperature=0.1)
        section.update(parse(result.text or "", valid))
        labels = {f["id"]: ("befund", f["titel"]) for f in data["befunde"]}
        labels.update({f["id"]: ("eckdatum", f"{f['merkmal']}: {f['wert']}") for f in data["eckdaten"]})
        labels.update({p["id"]: ("bild", f"Bild {p['id']}: {p.get('beschreibung') or p.get('art') or p.get('alt_text') or p['seite']}")
                       for p in data.get("bilder") or []})
        for item in section["items"]:  # Kennungen sagen dem Leser nichts – Titel der Belege mitgeben
            item["refs"] = [{"id": e, "kind": labels[e][0], "label": labels[e][1][:120]} for e in item["evidence"]]
        section["ms"] = round((time.monotonic() - started) * 1000)
    except LLMError as exc:
        section["error"] = str(exc)[:300]
    except (ValueError, KeyError, TypeError) as exc:
        log.warning("KI-Analyse: Antwort nicht lesbar (%s)", exc)
        section["error"] = "Das Modell hat keine auswertbare Antwort geliefert."
    except Exception:  # noqa: BLE001 – die KI-Analyse ist Zugabe und darf den Bericht nie verhindern
        log.exception("KI-Analyse fehlgeschlagen")
        section["error"] = "Die KI-Analyse ist fehlgeschlagen."
    report.sections["ai"] = section
    if section.get("error"):
        report.errors.append({"source": "", "source_name": "KI-Analyse", "message": section["error"]})
    return section
