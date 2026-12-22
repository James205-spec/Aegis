"""Nachgestellte Quellen für den KI-Ermittler: eine Beamtin, die nicht im Handelsregister steht.

Jorinde Haverkamp leitet (erfunden) den Fachdienst Bauaufsicht der Kreisverwaltung Treeneland in Treenburg. Sie steht
in keinem Register – finden lässt sie sich nur über die Website der Verwaltung, ein Organigramm als PDF, eine
Stellenausschreibung, die Niederschrift des Bauausschusses und die Vereinsseite. Eine gleichnamige Galeristin in
München liegt außerhalb des Suchradius und darf nicht übernommen werden. Alle Namen, Orte und Domains sind erfunden
(.example nach RFC 2606).
"""
from __future__ import annotations

import io
import json
import re
from urllib.parse import parse_qs, quote, unquote

import httpx

NAME = "Jorinde Haverkamp"
CENTER = (54.512, 9.481)  # „Treenburg“ – erfunden, irgendwo zwischen Schleswig und Husum
LOCATION = {"lat": CENTER[0], "lon": CENTER[1], "radius_km": 25, "label": "Treenburg, Kreis Treeneland",
            "name": "Treenburg", "county": "Kreis Treeneland", "state": "Schleswig-Holstein", "country": "Deutschland"}
KREIS = "kreis-treeneland.example"
FINANZAMT = "finanzamt-treenburg.example"
RATSINFO = "ratsinfo-treeneland.example"
CLUB = "segelclub-treenburg.example"
PHONE = "04621 87-301"
MAIL = "j.haverkamp@kreis-treeneland.example"
SEARCHES: list[str] = []
JOB_QUERIES: list[dict] = []
LLM_CALLS: list[str] = []


def _off(dlat: float, dlon: float) -> tuple[float, float]:
    return round(CENTER[0] + dlat, 5), round(CENTER[1] + dlon, 5)


def _node(i: int, lat: float, lon: float, **tags) -> dict:
    return {"type": "node", "id": 9100 + i, "lat": lat, "lon": lon, "tags": tags}


def area_elements(lat: float, lon: float) -> list[dict]:
    if abs(lat - CENTER[0]) < 0.05 and abs(lon - CENTER[1]) < 0.05:
        return [
            _node(1, *CENTER, place="town", name="Treenburg"),
            _node(2, *_off(0.07, 0.02), place="village", name="Süderholm"),
            _node(3, *_off(-0.09, 0.08), place="village", name="Nordwik"),
            _node(4, *_off(0.01, 0.01), amenity="townhall", name="Kreisverwaltung Treeneland",
                  website=f"https://www.{KREIS}/"),
            _node(5, *_off(-0.01, 0.02), office="government", government="tax", name="Finanzamt Treenburg",
                  website=f"https://{FINANZAMT}"),
            _node(6, *_off(0.02, -0.03), amenity="courthouse", name="Amtsgericht Treenburg"),
            _node(7, *_off(0.03, 0.03), amenity="school", name="Gymnasium Treenburg",
                  **{"contact:website": "https://gymnasium-treenburg.example"}),
            # weit draußen: liegt außerhalb des Umkreises und wird verworfen
            {"type": "way", "id": 9199, "center": {"lat": CENTER[0] + 0.9, "lon": CENTER[1]},
             "tags": {"amenity": "townhall", "name": "Rathaus Fernstadt", "website": "https://fernstadt.example"}},
        ]
    return [_node(20, lat, lon, place="suburb", name="Nordhafen"),
            _node(21, lat + 0.01, lon + 0.01, amenity="townhall", name="Rathaus Nordhafen",
                  website="https://rathaus-nordhafen.example")]


def overpass(request: httpx.Request) -> httpx.Response | None:
    data = (parse_qs(request.url.query.decode()).get("data") or [""])[0]
    if '"place"~' not in data:
        return None
    match = re.search(r"around:(\d+),([\d.\-]+),([\d.\-]+)", data)
    lat, lon = float(match.group(2)), float(match.group(3))
    return httpx.Response(200, json={"elements": area_elements(lat, lon)})


def organigram_pdf() -> bytes:
    from reportlab.lib.pagesizes import A4
    from reportlab.pdfgen import canvas

    out = io.BytesIO()
    pdf = canvas.Canvas(out, pagesize=A4)
    pdf.drawString(72, 800, "Organigramm der Kreisverwaltung Treeneland, Stand Oktober 2026")
    pdf.drawString(72, 770, "Fachdienst 63 Bauaufsicht und Denkmalschutz: Jorinde Haverkamp (Leitung).")
    pdf.drawString(72, 750, "Fachdienst 64 Umwelt: Bernd Okken.")
    pdf.save()
    return out.getvalue()


def minutes_pdf() -> bytes:
    from reportlab.lib.pagesizes import A4
    from reportlab.pdfgen import canvas

    out = io.BytesIO()
    pdf = canvas.Canvas(out, pagesize=A4)
    pdf.drawString(72, 800, "Niederschrift der Sitzung des Bauausschusses vom 12.09.2026 in Treenburg")
    pdf.drawString(72, 770, "TOP 4: Jorinde Haverkamp berichtet über den Stand der Genehmigungsverfahren.")
    pdf.save()
    return out.getvalue()


def _page(title: str, body: str, nav: str = "") -> str:
    return (f"<!doctype html><html lang='de'><head><title>{title}</title></head><body><nav>{nav}</nav>"
            f"<main>{body}</main></body></html>")


NAV_KREIS = ("<a href='/'>Start</a> <a href='/verwaltung/fachdienste'>Verwaltung und Fachdienste</a> "
             "<a href='/organigramm.pdf'>Organigramm</a> <a href='/aktuelles'>Aktuelles</a> "
             "<a href='/impressum'>Impressum</a>")
SITES: dict[str, dict[str, tuple[str, str] | bytes]] = {
    KREIS: {
        "/": ("text/html", _page("Kreis Treeneland – Startseite", "<h1>Willkommen beim Kreis Treeneland</h1>"
                                 "<p>Ihre Kreisverwaltung in Treenburg.</p>", NAV_KREIS)),
        "/verwaltung/fachdienste": ("text/html", _page("Fachdienste – Kreis Treeneland", (
            "<h1>Fachdienste</h1><h2>Fachdienst Bauaufsicht</h2>"
            "<p>Leitung: Oberregierungsrätin Jorinde Haverkamp, Telefon " + PHONE + ", E-Mail " + MAIL + ".</p>"
            "<p>Der Fachdienst Bauaufsicht ist zuständig für Baugenehmigungen im Kreis Treeneland.</p>"
            "<h2>Fachdienst Umwelt</h2><p>Leitung: Bernd Okken.</p>"), NAV_KREIS)),
        "/organigramm.pdf": organigram_pdf(),
        "/aktuelles": ("text/html", _page("Aktuelles – Kreis Treeneland", "<p>Neue Sprechzeiten im Bürgerservice.</p>",
                                          NAV_KREIS)),
        "/stellen/bauingenieur-2026": ("text/html", _page(
            "Stellenausschreibung Bauingenieur (m/w/d) – Kreis Treeneland",
            "<h1>Bauingenieur (m/w/d) für den Fachdienst Bauaufsicht</h1><p>Der Kreis Treeneland sucht zum 1. Januar "
            "2027 eine Bauingenieurin oder einen Bauingenieur.</p><p>Für Fragen steht Ihnen die Leiterin des "
            "Fachdienstes Bauaufsicht, Frau Jorinde Haverkamp, zur Verfügung.</p>", NAV_KREIS)),
    },
    FINANZAMT: {"/": ("text/html", _page("Finanzamt Treenburg", "<p>Öffnungszeiten und Formulare.</p>"
                                         "<a href='/kontakt'>Kontakt</a>")),
                "/kontakt": ("text/html", _page("Kontakt – Finanzamt Treenburg", "<p>Vorsteher: Uwe Brodersen.</p>"))},
    RATSINFO: {"/": ("text/html", _page("Ratsinformationssystem Kreis Treeneland",
                                        "<a href='/sitzungen'>Sitzungen</a>")),
               "/sitzungen": ("text/html", _page("Sitzungen – Ratsinformationssystem Treeneland",
                                                 "<p>Bauausschuss 12.09.2026: Bericht der Fachdienstleiterin Jorinde "
                                                 "Haverkamp zur Bauaufsicht in Treenburg.</p>")),
               "/niederschrift-bauausschuss-2026-09.pdf": minutes_pdf()},
    CLUB: {"/vorstand": ("text/html", _page("Vorstand – Segelclub Treenburg e. V.",
                                            "<h1>Unser Vorstand</h1><p>2. Vorsitzende: Jorinde Haverkamp.</p>"
                                            "<p>Der Segelclub Treenburg trainiert auf der Treene bei Süderholm.</p>"))},
    "muenchen-blatt.example": {"/haverkamp-galerie": ("text/html", _page(
        "Jorinde Haverkamp eröffnet Galerie – München-Blatt",
        "<p>Die Künstlerin Jorinde Haverkamp eröffnet in München-Schwabing eine Galerie.</p>"))},
}


def website(request: httpx.Request) -> httpx.Response | None:
    host = request.url.host.removeprefix("www.")
    pages = SITES.get(host)
    if pages is None:
        return None
    item = pages.get(request.url.path.rstrip("/") or "/") or pages.get(request.url.path)
    if item is None:
        return httpx.Response(404, html="<html><body>Nicht gefunden</body></html>")
    if isinstance(item, bytes):
        return httpx.Response(200, content=item, headers={"Content-Type": "application/pdf"})
    return httpx.Response(200, content=item[1].encode(), headers={"Content-Type": f"{item[0]}; charset=utf-8"})


def _hit(url: str, title: str, text: str) -> str:
    return (f'<div class="result"><h2><a class="result__a" href="//duckduckgo.com/l/?uddg={quote(url, safe="")}">'
            f'{title}</a></h2><a class="result__snippet" href="#">{text}</a></div>')


def duckduckgo(request: httpx.Request) -> httpx.Response | None:
    query = (parse_qs(request.url.query.decode()).get("q") or [""])[0]
    low = query.lower()
    if "haverkamp" not in low and "nordlicht" not in low:
        return None
    SEARCHES.append(query)
    hits: list[tuple[str, str, str]] = []
    if "haverkamp" in low:
        if "stellenausschreibung" in low:
            hits = [(f"https://www.{KREIS}/stellen/bauingenieur-2026", "Stellenausschreibung Bauingenieur (m/w/d)",
                     "… die Leiterin des Fachdienstes Bauaufsicht, Frau Jorinde Haverkamp …"),
                    ("https://www.linkedin.com/in/jorinde-haverkamp", "Jorinde Haverkamp – LinkedIn", "Jorinde Haverkamp")]
        elif "niederschrift" in low or "filetype:pdf" in low:
            hits = [(f"https://{RATSINFO}/niederschrift-bauausschuss-2026-09.pdf", "Niederschrift Bauausschuss",
                     "Jorinde Haverkamp berichtet über den Stand der Genehmigungsverfahren")]
        elif "verein" in low or "vorstand" in low:
            hits = [(f"https://{CLUB}/vorstand", "Vorstand – Segelclub Treenburg", "2. Vorsitzende: Jorinde Haverkamp"),
                    ("https://www.dastelefonbuch.de/Haverkamp", "Haverkamp im Telefonbuch", "Jorinde Haverkamp Telefon")]
        elif "site:" not in low:
            hits = [("https://muenchen-blatt.example/haverkamp-galerie", "Jorinde Haverkamp eröffnet Galerie",
                     "Die Künstlerin Jorinde Haverkamp eröffnet in München eine Galerie.")]
    elif "nordlicht" in low and "pressemitteilung" in low:
        hits = [("https://nordlicht.example/presse/neues-lager", "Nordlicht eröffnet neues Lager",
                 "Die Nordlicht GmbH eröffnet ein Lager.")]
    return httpx.Response(200, html="<html><body>" + "".join(_hit(*h) for h in hits) + "</body></html>")


def openalex(request: httpx.Request) -> httpx.Response | None:
    if request.url.host != "api.openalex.org":
        return None
    query = parse_qs(request.url.query.decode())
    if request.url.path == "/authors":
        if "haverkamp" not in (query.get("search") or [""])[0].lower():
            return httpx.Response(200, json={"results": []})
        return httpx.Response(200, json={"results": [
            {"id": "https://openalex.org/A5000000001", "display_name": NAME, "works_count": 4, "cited_by_count": 11,
             "last_known_institutions": [{"display_name": "Fachhochschule Treenburg", "country_code": "DE"}],
             "topics": [{"display_name": "Bauordnungsrecht"}, {"display_name": "Denkmalschutz"}]},
            {"id": "https://openalex.org/A5000000002", "display_name": "J. Haverkamp-Lindqvist", "works_count": 80,
             "last_known_institutions": [{"display_name": "Uppsala University", "country_code": "SE"}]}]})
    if request.url.path == "/works":
        return httpx.Response(200, json={"results": [
            {"display_name": "Digitale Bauantragsverfahren in Landkreisen", "publication_year": 2025,
             "doi": "https://doi.org/10.0000/bau.2025.1", "primary_location": {"source": {"display_name": "Bauamt heute"}}},
            {"display_name": "Denkmalschutz im ländlichen Raum", "publication_year": 2022, "doi": None,
             "id": "https://openalex.org/W1", "primary_location": None}]})
    return httpx.Response(404, json={})


JOB_OFFERS = [
    {"titel": "Fachkraft für Lagerlogistik (m/w/d)", "beruf": "Fachkraft - Lagerlogistik", "refnr": "10000-1001-S",
     "arbeitgeber": "Nordlicht GmbH", "aktuelleVeroeffentlichungsdatum": "2026-11-20",
     "arbeitsort": {"plz": "20457", "ort": "Hamburg", "region": "Hamburg", "land": "Deutschland",
                    "koordinaten": {"lat": 53.54, "lon": 9.99}}},
    {"titel": "Berufskraftfahrer CE (m/w/d)", "beruf": "Berufskraftfahrer/in", "refnr": "10000-1002-S",
     "arbeitgeber": "Nordlicht GmbH", "aktuelleVeroeffentlichungsdatum": "2026-11-02",
     "arbeitsort": {"plz": "20457", "ort": "Hamburg", "region": "Hamburg", "koordinaten": {"lat": 53.54, "lon": 9.99}}},
    {"titel": "Disponent (m/w/d) Standort Leipzig", "beruf": "Speditionskaufmann/-frau", "refnr": "10000-1003-S",
     "arbeitgeber": "Nordlicht GmbH", "aktuelleVeroeffentlichungsdatum": "2026-09-15",
     "arbeitsort": {"plz": "04109", "ort": "Leipzig", "region": "Sachsen", "koordinaten": {"lat": 51.34, "lon": 12.37}}},
    {"titel": "Lagerhelfer (m/w/d)", "beruf": "Helfer/in - Lager", "refnr": "10000-1004-S",
     "arbeitgeber": "Nordlichter Events UG", "aktuelleVeroeffentlichungsdatum": "2026-11-01",
     "arbeitsort": {"plz": "50667", "ort": "Köln", "koordinaten": {"lat": 50.94, "lon": 6.96}}},
]


def jobs(request: httpx.Request) -> httpx.Response | None:
    if request.url.host != "rest.arbeitsagentur.de":
        return None
    if request.headers.get("X-API-Key") != "jobboerse-jobsuche":
        return httpx.Response(403, json={"message": "Forbidden"})
    query = {k: v[0] for k, v in parse_qs(request.url.query.decode()).items()}
    JOB_QUERIES.append(query)
    probe = (query.get("arbeitgeber") or query.get("was") or "").lower()
    if "nordlicht" not in probe:
        return httpx.Response(200, json={"maxErgebnisse": 0, "stellenangebote": []})
    return httpx.Response(200, json={"maxErgebnisse": len(JOB_OFFERS), "page": 1, "size": 50,
                                     "stellenangebote": JOB_OFFERS})


def handle(request: httpx.Request) -> httpx.Response | None:
    host = request.url.host
    if host in ("overpass-api.de", "overpass.kumi.systems", "overpass.private.coffee"):
        return overpass(request)
    if host == "html.duckduckgo.com":
        return duckduckgo(request)
    if host == "api.openalex.org":
        return openalex(request)
    if host == "rest.arbeitsagentur.de":
        return jobs(request)
    return website(request)


# --- Nachgestelltes Sprachmodell: Hauptmodell (Plan, Auswertung, Fazit) und Teil-Agenten ------------------------
def llm_answer(body: dict) -> str | None:
    messages = body.get("messages") or []
    system = messages[0]["content"] if messages and isinstance(messages[0].get("content"), str) else ""
    user = messages[-1]["content"] if messages and isinstance(messages[-1].get("content"), str) else ""
    if "verteilst die Suche auf Teil-Agenten" in system:
        LLM_CALLS.append("plan")
        data = json.loads(user)
        if "Haverkamp" not in data["lagebild"]["name"]:
            return json.dumps({"auftraege": []})
        sites = [s["website"] for s in data["lagebild"]["oeffentliche_stellen_im_radius"]
                 if s["art"] in ("Rathaus / Verwaltung", "Behörde")]
        n = f'"{NAME}"'
        return json.dumps({"hinweis": "Beamtin: zuerst Kreisverwaltung und Finanzamt im Umkreis, dann Dokumente.",
                           "auftraege": [
                               {"art": "behoerden", "titel": "Kreisverwaltung und Finanzamt", "grund": "Beamtin im Umkreis",
                                "suchen": [], "websites": sites},
                               {"art": "stellen", "titel": "Ausschreibungen mit ihr als Ansprechpartnerin",
                                "grund": "Ansprechpartner stehen mit Funktion drin", "suchen": [f"{n} Stellenausschreibung"]},
                               {"art": "veroeffentlichungen", "titel": "Sitzungsniederschriften",
                                "grund": "Fachdienste berichten im Ausschuss", "suchen": [f"{n} Niederschrift Sitzung"]},
                               {"art": "vereine", "titel": "Vereine in Treenburg", "grund": "Ehrenamt",
                                "suchen": [f"{n} Verein Treenburg"]},
                               {"art": "presse", "titel": "Presse", "grund": "Artikel", "suchen": [f"{n} Treenburg"]},
                               {"art": "facebook", "titel": "Profil", "suchen": [f"{n} facebook"]},
                               {"art": "netz", "titel": "Ohne Namen", "grund": "unzulässig",
                                "suchen": ["Bauaufsicht Treenburg Leitung"]},
                           ]}, ensure_ascii=False)
    if "Teil-Agent einer OSINT-Recherche" in system:
        LLM_CALLS.append("agent")
        funde, spuren = [], []
        blocks = re.split(r"\[Seite (\d+)\]", user)
        for i in range(1, len(blocks) - 1, 2):
            n, text = int(blocks[i]), blocks[i + 1]
            if "Leitung: Oberregierungsrätin Jorinde Haverkamp" in text:
                funde.append({"seite": n, "angabe": "Leitet den Fachdienst Bauaufsicht der Kreisverwaltung Treeneland",
                              "zitat": "Leitung: Oberregierungsrätin Jorinde Haverkamp, Telefon " + PHONE + ", E-Mail "
                                       + MAIL + ".", "art": "rolle", "bezug": "sicher"})
                funde.append({"seite": n, "angabe": "Ist Abteilungsleiterin seit 2019", "art": "rolle", "bezug": "sicher",
                              "zitat": "Jorinde Haverkamp ist seit 2019 Abteilungsleiterin."})  # steht nirgends
                spuren.append({"website": RATSINFO, "grund": "Ausschuss-Unterlagen des Kreises"})
            if "Frau Jorinde Haverkamp, zur Verfügung" in text:
                funde.append({"seite": n, "angabe": "Ansprechpartnerin in der Stellenausschreibung Bauingenieur",
                              "zitat": "Für Fragen steht Ihnen die Leiterin des Fachdienstes Bauaufsicht, Frau Jorinde "
                                       "Haverkamp, zur Verfügung.", "art": "stelle", "bezug": "sicher"})
            if "Bericht der Fachdienstleiterin Jorinde Haverkamp" in text:
                # Modell gibt die Stelle nicht zeichengenau wieder („am“, Gedankenstrich, typografische Zeichen)
                funde.append({"seite": n, "angabe": "Berichtet im Bauausschuss über die Bauaufsicht",
                              "zitat": "„Bauausschuss am 12.09.2026 – Bericht der Fachdienstleiterin Jorinde Haverkamp "
                                       "zur Bauaufsicht“", "art": "veroeffentlichung", "bezug": "wahrscheinlich"})
            if "2. Vorsitzende: Jorinde Haverkamp" in text:
                funde.append({"seite": n, "angabe": "Zweite Vorsitzende des Segelclubs Treenburg",
                              "zitat": "2. Vorsitzende: Jorinde Haverkamp.", "art": "ehrenamt", "bezug": "wahrscheinlich"})
        return json.dumps({"funde": funde, "spuren": spuren}, ensure_ascii=False)
    if "wertest die Funde der Teil-Agenten aus" in system:
        LLM_CALLS.append("review")
        data = json.loads(user)
        if "Haverkamp" not in data["lagebild"]["name"] or RATSINFO in data["erledigt"]["websites"]:
            return json.dumps({"auftraege": []})
        return json.dumps({"auftraege": [{"art": "websites", "titel": "Ratsinformationssystem des Kreises",
                                          "grund": "Spur aus der Kreisverwaltung: Ausschuss-Unterlagen",
                                          "suchen": [], "websites": [RATSINFO]}]}, ensure_ascii=False)
    if "fasst die belegten Funde einer OSINT-Recherche zusammen" in system:
        LLM_CALLS.append("summary")
        data = json.loads(user)
        ids = [f["id"] for f in data["funde"]]
        return json.dumps({"fazit": "Jorinde Haverkamp leitet den Fachdienst Bauaufsicht der Kreisverwaltung "
                                    "Treeneland; das belegen die Website der Verwaltung und eine Stellenausschreibung.",
                           "punkte": [{"text": "Leitung des Fachdienstes Bauaufsicht", "funde": ids[:2]},
                                      {"text": "Ohne Beleg", "funde": ["F99"]}]}, ensure_ascii=False)
    return None


# What a model writes for people when the system prompt carries the English language note (the tour video and the
# English screenshots); quotes stay as they stand on the German pages
ENGLISH = {
    "Beamtin: zuerst Kreisverwaltung und Finanzamt im Umkreis, dann Dokumente.":
        "Civil servant: first the district administration and the tax office nearby, then documents.",
    "Kreisverwaltung und Finanzamt": "District administration and tax office",
    "Beamtin im Umkreis": "Civil servant in the area",
    "Ausschreibungen mit ihr als Ansprechpartnerin": "Job postings naming her as the contact",
    "Ansprechpartner stehen mit Funktion drin": "Postings name the contact and their role",
    "Sitzungsniederschriften": "Committee minutes",
    "Fachdienste berichten im Ausschuss": "Departments report to the committee",
    "Vereine in Treenburg": "Clubs in Treenburg",
    "Ehrenamt": "Volunteering",
    "Presse": "Press",
    "Artikel": "Articles",
    "Profil": "Profile",
    "Ohne Namen": "Without a name",
    "unzulässig": "not allowed",
    "Leitet den Fachdienst Bauaufsicht der Kreisverwaltung Treeneland":
        "Heads the building control department of the Treeneland district administration",
    "Ist Abteilungsleiterin seit 2019": "Head of department since 2019",
    "Ausschuss-Unterlagen des Kreises": "Committee papers of the district",
    "Ansprechpartnerin in der Stellenausschreibung Bauingenieur": "Named as the contact in a job posting for a civil engineer",
    "Berichtet im Bauausschuss über die Bauaufsicht": "Reports to the building committee on building control",
    "Zweite Vorsitzende des Segelclubs Treenburg": "Vice-chair of the Treenburg sailing club",
    "Ratsinformationssystem des Kreises": "Council information system of the district",
    "Spur aus der Kreisverwaltung: Ausschuss-Unterlagen": "Lead from the district administration: committee papers",
    "Jorinde Haverkamp leitet den Fachdienst Bauaufsicht der Kreisverwaltung Treeneland; das belegen die Website der "
    "Verwaltung und eine Stellenausschreibung.":
        "Jorinde Haverkamp heads the building control department of the Treeneland district administration – backed by "
        "the administration's website and a job posting.",
    "Leitung des Fachdienstes Bauaufsicht": "Head of the building control department",
    "Ohne Beleg": "Without evidence",
}


def in_english(body: dict, answer: str) -> str:
    """The fixture answer as a model would write it for an English-speaking user: whole JSON strings swapped."""
    messages = body.get("messages") or []
    system = messages[0].get("content") if messages else ""
    if not isinstance(system, str) or "Language: the user has chosen English" not in system:
        return answer
    for german, english in ENGLISH.items():
        answer = answer.replace(json.dumps(german, ensure_ascii=False), json.dumps(english, ensure_ascii=False))
    return answer


__all__ = ["NAME", "LOCATION", "handle", "llm_answer", "in_english", "SEARCHES", "JOB_QUERIES", "LLM_CALLS", "unquote"]
