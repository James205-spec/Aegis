"""Nachgestellte Quellen für die Personenprüfung – alle Personen, Firmen und Domains sind erfunden.

Szenario: „Hanna Wendelmoor“ gibt es dreimal im Handelsregister (Dörpstedt, München, Köln). Die Person aus dem Dorf
führt mit ihrem Bruder einen Landtechnik-Betrieb (laut Über-uns-Seite), im Nachbarort betreibt Peter Wendelmoor einen
Gasthof (gleicher Nachname, Website nennt Hanna als Schwester), die Lokalzeitung berichtet über den Betrieb.
"""
from __future__ import annotations

import io
import json
import math
import re
import zlib
from functools import lru_cache
from urllib.parse import parse_qs, quote, unquote

import httpx

from . import osint_fixtures as fx

NAME = "Hanna Wendelmoor"
P_DORF = "c1a7e0de-0001-4a00-9000-000000000001"
P_MUENCHEN = "c1a7e0de-0002-4a00-9000-000000000002"
P_KOELN = "c1a7e0de-0003-4a00-9000-000000000003"
ID_LANDTECHNIK = "DE-HRB-Y1601-4711"
ID_HOFLADEN = "DE-HRB-Y1601-5120"
ID_WINDPARK = "DE-HRA-Y1601-2210"
ID_AGRAR = "DE-HRB-Y1602-3307"
ID_GASTHOF = "DE-HRA-Y1601-1987"
ID_ISAR = "DE-HRB-D2601-90233"
ID_KONTOR = "DE-HRA-R1101-7741"
DORF = (54.4301, 9.3826)  # Dörpstedt (Kreis Schleswig-Flensburg)

PEOPLE = [
    {"id": P_DORF, "name": NAME, "city": "Dörpstedt", "date_of_birth": "1979-03-14", "active": True},
    {"id": P_MUENCHEN, "name": NAME, "city": "München", "date_of_birth": "1991-07-02", "active": True},
    {"id": P_KOELN, "name": NAME, "city": "Köln", "date_of_birth": "1964-11-30", "active": False},
    {"id": "c1a7e0de-0004-4a00-9000-000000000004", "name": "Hannes Wendel", "city": "Bremen",
     "date_of_birth": "1970-01-01", "active": True},
]


def _pos(company_id: str, company: str, code: str, label: str, start: str, end: str | None = None) -> dict:
    return {"register_id": company_id, "company_name": company, "role": code,
            "role_detail": {"code": code, "label_de": label, "label_de_short": label, "label_en": label,
                            "label_en_short": label}, "start_date": start, "end_date": end}


PERSONS = {
    P_DORF: {"id": P_DORF, "first_name": "Hanna", "last_name": "Wendelmoor", "date_of_birth": "1979-03-14", "age": 47,
             "city": "Dörpstedt", "management_positions": [
                 _pos(ID_LANDTECHNIK, "Wendelmoor Landtechnik GmbH", "DIRECTOR", "Geschäftsführerin", "2016-04-01"),
                 _pos(ID_HOFLADEN, "Hofladen Dörpstedt UG (haftungsbeschränkt)", "DIRECTOR", "Geschäftsführerin",
                      "2019-02-01", "2021-06-30"),
                 _pos(ID_AGRAR, "Treene Agrarhandel GmbH", "PROKURA", "Prokuristin", "2008-05-01", "2015-12-31")]},
    P_MUENCHEN: {"id": P_MUENCHEN, "first_name": "Hanna", "last_name": "Wendelmoor", "date_of_birth": "1991-07-02",
                 "age": 35, "city": "München", "management_positions": [
                     _pos(ID_ISAR, "Isar Analytics GmbH", "DIRECTOR", "Geschäftsführerin", "2022-09-01")]},
    P_KOELN: {"id": P_KOELN, "first_name": "Hanna", "last_name": "Wendelmoor", "date_of_birth": "1964-11-30", "age": 61,
              "city": "Köln", "management_positions": [
                  _pos(ID_KONTOR, "Rhein Kontor Wendelmoor KG", "PERSONAL_LIABLE_DIRECTOR", "Persönlich haftende "
                       "Gesellschafterin", "2001-03-01", "2015-08-31")]},
}
HOLDINGS = {
    P_DORF: [{"company_id": ID_LANDTECHNIK, "relation_type": "shareholder", "name": "Wendelmoor Landtechnik GmbH",
              "nominal_share": 25000, "percentage_share": 0.5, "start": "2016-04-01", "end": None},
             {"company_id": ID_WINDPARK, "relation_type": "limited_partner", "name": "Bürgerwindpark Treene GmbH & Co. KG",
              "nominal_share": 20000, "percentage_share": 0.04, "start": "2014-06-01", "end": None},
             {"company_id": ID_HOFLADEN, "relation_type": "shareholder", "name": "Hofladen Dörpstedt UG (haftungsbeschränkt)",
              "nominal_share": 1000, "percentage_share": 1.0, "start": "2019-02-01", "end": "2021-06-30"}],
    P_MUENCHEN: [{"company_id": ID_ISAR, "relation_type": "shareholder", "name": "Isar Analytics GmbH",
                  "nominal_share": 6250, "percentage_share": 0.25, "start": "2022-09-01", "end": None}],
    P_KOELN: [],
}


def _owner(name: str, share: float, city: str, born: str) -> dict:
    return {"id": re.sub(r"\W+", "-", name.lower()), "name": name, "type": "natural_person", "percentage_share": share,
            "nominal_share": 25_000 * share / 100, "start": "2016-04-01",
            "natural_person": {"city": city, "date_of_birth": born}}


def _register_companies() -> None:
    a = fx._address
    fx.OPENREGISTER.update({
        ID_LANDTECHNIK: {"company": fx._company(
            ID_LANDTECHNIK, "Wendelmoor Landtechnik GmbH", "Flensburg", "4711",
            a("Dorfstraße 12", "24869", "Dörpstedt", "2016-04-01"), "2016-04-01",
            "Handel, Vermietung und Reparatur von Landmaschinen.", capital=50_000,
            contact={"website_url": "https://www.wendelmoor-landtechnik.example", "vat_id": None},
            representation=[fx._rep(NAME, "2016-04-01", label="Geschäftsführerin", city="Dörpstedt", born="1979-03-14"),
                            fx._rep("Jens Wendelmoor", "2016-04-01", city="Dörpstedt", born="1976-08-22")]),
            "owners": {"owners": [_owner(NAME, 50, "Dörpstedt", "1979-03-14"),
                                  _owner("Jens Wendelmoor", 50, "Dörpstedt", "1976-08-22")]}},
        ID_HOFLADEN: {"company": fx._company(
            ID_HOFLADEN, "Hofladen Dörpstedt UG (haftungsbeschränkt)", "Flensburg", "5120",
            a("Dorfstraße 12", "24869", "Dörpstedt", "2019-02-01"), "2019-02-01", "Verkauf regionaler Lebensmittel.",
            capital=1_000, legal_form="ug", status="inactive",
            representation=[fx._rep(NAME, "2019-02-01", "2021-06-30", label="Geschäftsführerin", city="Dörpstedt",
                                    born="1979-03-14")])},
        ID_WINDPARK: {"company": fx._company(
            ID_WINDPARK, "Bürgerwindpark Treene GmbH & Co. KG", "Flensburg", "2210",
            a("Treeneweg 1", "24872", "Groß Rheide", "2014-06-01"), "2014-06-01",
            "Errichtung und Betrieb von Windenergieanlagen.", capital=2_500_000, legal_form="kg",
            register={"company_id": ID_WINDPARK, "register_type": "HRA", "register_number": "2210",
                      "register_court": "Flensburg"},
            representation=[fx._rep("Treene Windpark Verwaltungs GmbH", "2014-06-01", role="PERSONAL_LIABLE_DIRECTOR",
                                    label="Komplementärin", kind="legal_person")])},
        ID_AGRAR: {"company": fx._company(
            ID_AGRAR, "Treene Agrarhandel GmbH", "Flensburg", "3307", a("Am Markt 4", "24837", "Schleswig", "1995-01-10"),
            "1995-01-10", "Großhandel mit Futtermitteln und Saatgut.",
            representation=[fx._rep("Ole Thomsen", "1995-01-10", city="Schleswig", born="1960-02-02")])},
        ID_GASTHOF: {"company": fx._company(
            ID_GASTHOF, "Gasthof Wendelmoor KG", "Flensburg", "1987", a("Hauptstraße 3", "24876", "Hollingstedt",
                                                                       "1987-05-01"), "1987-05-01",
            "Betrieb einer Gastwirtschaft mit Fremdenzimmern.", legal_form="kg",
            register={"company_id": ID_GASTHOF, "register_type": "HRA", "register_number": "1987",
                      "register_court": "Flensburg"},
            contact={"website_url": "https://www.gasthof-wendelmoor.example", "vat_id": None},
            representation=[fx._rep("Peter Wendelmoor", "2003-01-01", role="PERSONAL_LIABLE_DIRECTOR",
                                    label="Persönlich haftender Gesellschafter", city="Hollingstedt", born="1973-12-05")])},
        ID_ISAR: {"company": fx._company(
            ID_ISAR, "Isar Analytics GmbH", "München", "90233", a("Sendlinger Straße 9", "80331", "München", "2022-09-01"),
            "2022-09-01", "Datenanalyse und Softwareentwicklung.",
            representation=[fx._rep(NAME, "2022-09-01", label="Geschäftsführerin", city="München", born="1991-07-02"),
                            fx._rep("Lukas Brenner", "2022-09-01", city="München", born="1989-04-17")])},
        ID_KONTOR: {"company": fx._company(
            ID_KONTOR, "Rhein Kontor Wendelmoor KG", "Köln", "7741", a("Rheinufer 2", "50668", "Köln", "2001-03-01"),
            "2001-03-01", "Handelsvertretung.", legal_form="kg", status="inactive",
            register={"company_id": ID_KONTOR, "register_type": "HRA", "register_number": "7741",
                      "register_court": "Köln"})},
    })


_register_companies()

# --- Nachrecherche: Personen hinter Firmen, Eigentümerkette, gleiche Anschrift ---------------------------------------
P_BRANDT = "c1a7e0de-0010-4a00-9000-000000000010"
P_FREYA = "c1a7e0de-0011-4a00-9000-000000000011"
P_OBER = "c1a7e0de-0012-4a00-9000-000000000012"
ID_ELBKAI = "DE-HRB-K1101-88001"
ID_BRANDT_KT = "DE-HRB-K1101-60412"
ID_FJORD = "DE-HRB-X1721-6001"
ID_FJORD_HOLD = "DE-HRB-X1721-5990"
ID_OBER = "DE-HRB-X1721-7310"


def _dig_fixtures() -> None:
    a = fx._address
    # Jonas Brandt (Geschäftsführer der Polarstern Logistik): weitere Firma, frühere Firma mit Insolvenz
    PEOPLE.append({"id": P_BRANDT, "name": "Jonas Brandt", "city": "Hamburg", "date_of_birth": "1980-02-11", "active": True})
    PERSONS[P_BRANDT] = {"id": P_BRANDT, "first_name": "Jonas", "last_name": "Brandt", "date_of_birth": "1980-02-11",
                         "age": 46, "city": "Hamburg", "management_positions": [
                             _pos(fx.ID_POLARSTERN, "Polarstern Logistik GmbH", "DIRECTOR", "Geschäftsführer", fx.ago(89)),
                             _pos(ID_ELBKAI, "Elbkai Lagerhaus GmbH", "DIRECTOR", "Geschäftsführer", "2023-02-01"),
                             _pos(ID_BRANDT_KT, "Brandt Kühltransporte GmbH", "DIRECTOR", "Geschäftsführer", "2014-05-01",
                                  "2022-03-31")]}
    HOLDINGS[P_BRANDT] = [{"company_id": ID_ELBKAI, "relation_type": "shareholder", "name": "Elbkai Lagerhaus GmbH",
                           "nominal_share": 7500, "percentage_share": 0.3, "start": "2023-02-01", "end": None}]
    # Die Namenssuche liefert die Person nur mit Titel und zweitem Vornamen
    PEOPLE.append({"id": P_OBER, "name": "Dr. Matthias Johann Oberländer", "city": "Flensburg",
                   "date_of_birth": "1968-09-09", "active": True})
    PERSONS[P_OBER] = {"id": P_OBER, "first_name": "Matthias Johann", "last_name": "Oberländer", "title": "Dr.",
                       "date_of_birth": "1968-09-09", "age": 58, "city": "Flensburg", "management_positions": [
                           _pos(ID_OBER, "Oberländer Bau GmbH", "DIRECTOR", "Geschäftsführer", "2004-01-15")]}
    HOLDINGS[P_OBER] = []
    # Freya Lindholm: Die Namenssuche kennt sie nicht – wohl aber der Auszug ihrer Firma
    PERSONS[P_FREYA] = {"id": P_FREYA, "first_name": "Freya", "last_name": "Lindholm", "date_of_birth": "1985-05-20",
                        "age": 41, "city": "Flensburg", "management_positions": [
                            _pos(ID_FJORD, "Fjordblick Immobilien GmbH", "DIRECTOR", "Geschäftsführerin", "2018-03-01")]}
    HOLDINGS[P_FREYA] = [{"company_id": ID_FJORD, "relation_type": "shareholder", "name": "Fjordblick Immobilien GmbH",
                          "nominal_share": 5000, "percentage_share": 0.2, "start": "2018-03-01", "end": None},
                         {"company_id": ID_FJORD_HOLD, "relation_type": "shareholder", "name": "Fjordblick Beteiligungs GmbH",
                          "nominal_share": 12500, "percentage_share": 0.5, "start": "2017-11-01", "end": None}]
    freya = fx._rep("Freya Lindholm", "2018-03-01", label="Geschäftsführerin", city="Flensburg", born="1985-05-20")
    freya["id"] = P_FREYA
    fx.OPENREGISTER.update({
        ID_ELBKAI: {"company": fx._company(
            ID_ELBKAI, "Elbkai Lagerhaus GmbH", "Hamburg", "88001", a("Am Elbkai 14", "20457", "Hamburg", "2023-02-01"),
            "2023-02-01", "Betrieb von Lagerhäusern.",
            representation=[fx._rep("Jonas Brandt", "2023-02-01", city="Hamburg", born="1980-02-11")])},
        ID_BRANDT_KT: {"company": fx._company(
            ID_BRANDT_KT, "Brandt Kühltransporte GmbH", "Hamburg", "60412", a("Billstraße 80", "20539", "Hamburg", "2014-05-01"),
            "2014-05-01", "Kühltransporte im Nah- und Fernverkehr.", status="inactive",
            insolvencies=[{"current_status": "opened", "court": "Amtsgericht Hamburg", "case_number": "67c IN 112/22",
                           "opened_at": "2022-04-12", "closed_at": None}],
            representation=[fx._rep("Jonas Brandt", "2014-05-01", "2022-03-31", city="Hamburg", born="1980-02-11")])},
        ID_FJORD: {"company": fx._company(
            ID_FJORD, "Fjordblick Immobilien GmbH", "Flensburg", "6001", a("Hafendamm 7", "24937", "Flensburg", "2018-03-01"),
            "2018-03-01", "Erwerb, Verwaltung und Vermietung von Immobilien.", representation=[freya]),
            "owners": {"owners": [
                {"id": ID_FJORD_HOLD, "name": "Fjordblick Beteiligungs GmbH", "type": "legal_person", "percentage_share": 80,
                 "nominal_share": 20_000, "start": "2018-03-01",
                 "legal_person": {"name": "Fjordblick Beteiligungs GmbH", "city": "Flensburg", "country": "DE"}},
                {"id": P_FREYA, "name": "Freya Lindholm", "type": "natural_person", "percentage_share": 20,
                 "nominal_share": 5_000, "start": "2018-03-01",
                 "natural_person": {"city": "Flensburg", "date_of_birth": "1985-05-20"}}]}},
        ID_FJORD_HOLD: {"company": fx._company(
            ID_FJORD_HOLD, "Fjordblick Beteiligungs GmbH", "Flensburg", "5990", a("Hafendamm 7", "24937", "Flensburg",
                                                                                   "2017-11-01"), "2017-11-01",
            "Halten und Verwalten von Beteiligungen.",
            representation=[fx._rep("Morten Falk", "2017-11-01", city="Glücksburg", born="1971-01-30")]),
            "owners": {"owners": [_owner("Morten Falk", 50, "Glücksburg", "1971-01-30"),
                                  {**_owner("Freya Lindholm", 50, "Flensburg", "1985-05-20"), "id": P_FREYA}]}},
        ID_OBER: {"company": fx._company(
            ID_OBER, "Oberländer Bau GmbH", "Flensburg", "7310", a("Werkhof 2", "24941", "Flensburg", "2004-01-15"),
            "2004-01-15", "Hoch- und Tiefbau.",
            representation=[fx._rep("Matthias Johann Oberländer", "2004-01-15", city="Flensburg", born="1968-09-09")])},
    })


_dig_fixtures()
# Der Büroservice im Gartenweg 3 (Sitz der Aurum Rohstoffhandel): viele Firmen, eine Anschrift
NEIGHBOURS = [{"company_id": f"DE-HRB-F1103-9{n:04d}", "name": name, "country": "DE", "legal_form": "gmbh", "active": True,
               "address": {"street": "Gartenweg 3", "postal_code": "10117", "city": "Berlin"}, "purpose": purpose}
              for n, (name, purpose) in enumerate((
                  ("Kranich Büroservice GmbH", "Vermietung von Geschäftsadressen und Postannahme."),
                  ("Silberpfeil Consulting UG (haftungsbeschränkt)", "Unternehmensberatung."),
                  ("Novum Trade GmbH", "Im- und Export von Waren aller Art."),
                  ("Baltic Crypto Ventures GmbH", "Beteiligung an Unternehmen."),
                  ("MK Vermögensverwaltung GmbH", "Verwaltung eigenen Vermögens."),
                  ("Orbis Marketing UG (haftungsbeschränkt)", "Online-Marketing."),
                  ("Tannenhof Projekt GmbH", "Projektentwicklung."),
                  ("Lumen Solar Vertrieb GmbH", "Vertrieb von Solaranlagen."),
                  ("Zenit Personal GmbH", "Personalvermittlung.")), start=1)]
COMPANY_SEARCH = {"wendelmoor": [ID_LANDTECHNIK, ID_GASTHOF, ID_KONTOR], "fjordblick immobilien": [ID_FJORD]}


def _company_hit(company_id: str) -> dict:
    company = fx.OPENREGISTER[company_id]["company"]
    return {"company_id": company_id, "name": company["name"]["name"], "country": "DE",
            "register_number": company["register"]["register_number"], "register_type": company["register"]["register_type"],
            "register_court": company["register"]["register_court"], "active": company["status"] == "active",
            "legal_form": company["legal_form"], "address": company["address"], "purpose": company["purpose"]["purpose"]}


def openregister(request: httpx.Request, path: str) -> httpx.Response | None:
    """Personensuche, Personenauskunft, Beteiligungen und erweiterte Firmensuche – ``None``: nicht zuständig."""
    if path == "/search/person" and request.method == "POST":
        body = json.loads(request.content or b"{}")
        text = str((body.get("query") or {}).get("value") or "").lower()
        words = [w for w in re.split(r"\W+", text) if len(w) > 2]
        results = [p for p in PEOPLE if words and all(w in p["name"].lower() for w in words[-1:])
                   and any(w in p["name"].lower() for w in words)]
        return httpx.Response(200, json={"results": results, "pagination": {"page": 1, "per_page": 25, "total_pages": 1,
                                                                            "total_results": len(results)}})
    if path == "/search/company" and request.method == "POST":
        body = json.loads(request.content or b"{}")
        text = str((body.get("query") or {}).get("value") or "").lower()
        filters = {f.get("field"): f for f in body.get("filters") or []}
        if "zip" in filters:  # Suche nach Anschrift: grob gefiltert wie die echte API (nur Postleitzahl)
            postal = str(filters["zip"].get("value") or "")
            hits = [_company_hit(i) for i, record in fx.OPENREGISTER.items()
                    if record["company"]["address"]["postal_code"] == postal and record["company"]["status"] == "active"]
            hits += [n for n in NEIGHBOURS if n["address"]["postal_code"] == postal]
            return httpx.Response(200, json={"results": hits, "pagination": {"page": 1, "per_page": 50, "total_pages": 1,
                                                                             "total_results": len(hits)}})
        ids = next((v for k, v in COMPANY_SEARCH.items() if k in text), [])
        location = body.get("location")
        city = next((f.get("value") for f in body.get("filters") or [] if f.get("field") == "city"), "")
        hits = [_company_hit(i) for i in ids]
        if location:  # Umkreissuche: Köln liegt weit weg
            hits = [h for h in hits if h["address"]["city"] != "Köln"]
        elif city:
            hits = [h for h in hits if h["address"]["city"].lower() == str(city).lower()]
        return httpx.Response(200, json={"results": hits, "pagination": {"page": 1, "per_page": 15, "total_pages": 1,
                                                                         "total_results": len(hits)}})
    parts = path.strip("/").split("/")
    if parts[0] == "person" and len(parts) >= 2:
        person_id = unquote(parts[1])
        if person_id not in PERSONS:
            return httpx.Response(404, json={"message": "Person not found"})
        if len(parts) == 3 and parts[2] == "holdings":
            return httpx.Response(200, json={"person_id": person_id, "holdings": HOLDINGS.get(person_id, [])})
        return httpx.Response(200, json=PERSONS[person_id])
    return None


# --- OpenStreetMap: Ortssuche und Kartenkacheln ---------------------------------------------------------------
PLACES = {
    "dörpstedt": ("Dörpstedt", 54.4301, 9.3826, "village", "Amt Kropp-Stapelholm", "Schleswig-Flensburg",
                  "Schleswig-Holstein", "24869"),
    "hollingstedt": ("Hollingstedt", 54.4547, 9.3369, "village", "", "Schleswig-Flensburg", "Schleswig-Holstein", "24876"),
    "münchen": ("München", 48.1371, 11.5754, "city", "", "", "Bayern", "80331"),
    "köln": ("Köln", 50.9384, 6.9599, "city", "", "", "Nordrhein-Westfalen", "50667"),
    "schleswig": ("Schleswig", 54.5153, 9.5653, "town", "", "Schleswig-Flensburg", "Schleswig-Holstein", "24837"),
}


def nominatim(request: httpx.Request) -> httpx.Response | None:
    query = parse_qs(request.url.query.decode())
    if (query.get("addressdetails") or ["0"])[0] != "1":
        return None
    text = (query.get("q") or [""])[0].lower()
    hits = [(k, v) for k, v in PLACES.items() if k in text or k.replace("ö", "oe").replace("ü", "ue") in text]
    out = []
    for _key, (name, lat, lon, kind, municipality, county, state, postcode) in hits[:5]:
        address = {kind: name, "county": county, "state": state, "postcode": postcode, "country": "Deutschland",
                   "country_code": "de"}
        if municipality:
            address["municipality"] = municipality
        out.append({"lat": str(lat), "lon": str(lon), "name": name, "addresstype": kind, "type": "administrative",
                    "display_name": ", ".join(x for x in (name, municipality, county, state, "Deutschland") if x),
                    "boundingbox": [str(lat - 0.02), str(lat + 0.02), str(lon - 0.03), str(lon + 0.03)],
                    "address": address})
    return httpx.Response(200, json=out)


@lru_cache(maxsize=256)
def tile(z: int, x: int, y: int) -> bytes:
    """Eine erfundene, ländliche Kartenkachel: Felder, Straßen, ein Fluss – genug, damit die Karte nach Karte aussieht."""
    from PIL import Image, ImageDraw

    img = Image.new("RGB", (256, 256), (242, 239, 233))
    d = ImageDraw.Draw(img)
    seed = (x * 73856093) ^ (y * 19349663) ^ z
    for i in range(6):
        s = (seed >> (i * 3)) & 0xFF
        fx0, fy0 = (s * 7) % 200, (s * 13) % 200
        d.rectangle([fx0, fy0, fx0 + 40 + s % 50, fy0 + 30 + s % 40], fill=(205, 235, 176) if i % 2 else (230, 224, 198))
    for k in range(3):
        off = (seed >> (k * 5)) % 256
        d.line([(0, off), (256, (off + 90) % 256)], fill=(255, 255, 255), width=5)
        d.line([(0, off), (256, (off + 90) % 256)], fill=(250, 210, 140), width=3)
    river = 128 + int(60 * math.sin((x * 256) / 300.0))
    d.line([(river - 80, 0), (river, 128), (river + 40, 256)], fill=(170, 211, 223), width=7)
    out = io.BytesIO()
    img.save(out, "PNG")
    return out.getvalue()


def tiles(request: httpx.Request) -> httpx.Response:
    match = re.match(r"^/(\d+)/(\d+)/(\d+)\.png$", request.url.path)
    if not match:
        return httpx.Response(404)
    if "aegis" not in request.headers.get("user-agent", "").lower():
        return httpx.Response(403, text="Tile Usage Policy: User-Agent fehlt")
    return httpx.Response(200, content=tile(*map(int, match.groups())), headers={"Content-Type": "image/png"})


# --- Presse (GDELT) und Lokalzeitung ----------------------------------------------------------------------------
ARTICLE_LOCAL = "https://www.shz.de/lokales/schleswig/artikel/doerpstedt-landtechnik-innovationspreis-48211"
ARTICLE_VILLAGE = "https://www.shz.de/lokales/schleswig/artikel/erntefest-doerpstedt-feuerwehr-ehrt-mitglieder-48377"
ARTICLE_ARCHIVE = "https://www.shz.de/lokales/schleswig/artikel/hofladen-doerpstedt-eroeffnet-21904"
ARTICLE_TRADE = "https://agrar-fachblatt.example/2026/landtechnik-ersatzteile-knapp"


def gdelt(request: httpx.Request) -> httpx.Response | None:
    query = parse_qs(request.url.query.decode())
    text = unquote((query.get("query") or [""])[0]).lower()
    if "wendelmoor" not in text:
        return None
    if (query.get("mode") or [""])[0] == "timelinevolraw":
        return httpx.Response(200, json={"timeline": []})
    articles = []
    regional = "domain:shz.de" in text
    if '"hanna wendelmoor"' in text and regional:
        articles.append({"url": ARTICLE_LOCAL, "title": "Dörpstedter Landtechnik-Betrieb gewinnt Innovationspreis des Kreises",
                         "seendate": "20260918T061500Z", "domain": "shz.de", "language": "German",
                         "sourcecountry": "Germany"})
    elif '"hanna wendelmoor"' in text:
        articles.append({"url": ARTICLE_TRADE, "title": "Landtechnik-Händler im Norden: Ersatzteile werden knapp",
                         "seendate": "20261002T090000Z", "domain": "agrar-fachblatt.example", "language": "German",
                         "sourcecountry": "Germany"})
        articles.append({"url": "https://isar-tech.example/hanna-wendelmoor-analytics-startup",
                         "title": "Münchner Start-up Isar Analytics sammelt Kapital ein", "seendate": "20260712T090000Z",
                         "domain": "isar-tech.example", "language": "German", "sourcecountry": "Germany"})
    if '"wendelmoor" "dörpstedt"' in text and regional:
        articles.append({"url": ARTICLE_VILLAGE, "title": "Erntefest in Dörpstedt: Feuerwehr ehrt langjährige Mitglieder",
                         "seendate": "20260830T070000Z", "domain": "shz.de", "language": "German",
                         "sourcecountry": "Germany"})
    return httpx.Response(200, json={"articles": articles} if articles else {})


def duckduckgo(request: httpx.Request) -> httpx.Response | None:
    query = (parse_qs(request.url.query.decode()).get("q") or [""])[0]
    if "aldag" in query.lower():  # Freiberuflerin ohne Registereintrag: nur ihr Impressum nennt sie
        hits = [("https://www.facebook.com/tomke.aldag", "Tomke Aldag | Facebook", "Tomke Aldag ist bei Facebook."),
                ("https://www.aldag-fotografie.example/", "Tomke Aldag Fotografie – Schleswig", "Hochzeiten, Porträts, Höfe.")]
        body = "".join(f'<div class="result"><h2><a class="result__a" href="//duckduckgo.com/l/?uddg={quote(u, safe="")}">'
                       f'{t}</a></h2><a class="result__snippet" href="#">{x}</a></div>' for u, t, x in hits)
        return httpx.Response(200, html=f"<html><body>{body}</body></html>")
    if "wendelmoor" not in query.lower():
        return httpx.Response(200, html="<html><body></body></html>")

    def result(url: str, title: str, text: str) -> str:
        return (f'<div class="result"><h2><a class="result__a" href="//duckduckgo.com/l/?uddg={quote(url, safe="")}">'
                f'{title}</a></h2><a class="result__snippet" href="#">{text}</a></div>')

    if "site:shz.de" in query:
        body = result(ARTICLE_ARCHIVE, "Neuer Hofladen in Dörpstedt eröffnet – shz.de",
                      "Hanna Wendelmoor verkauft künftig Kartoffeln, Eier und Honig direkt vom Hof …")
    elif '"Hanna Wendelmoor"' in query:
        body = "".join([
            result("https://www.linkedin.com/in/hanna-wendelmoor-1979", "Hanna Wendelmoor – LinkedIn", "Hanna Wendelmoor …"),
            result("https://www.dasoertliche.de/person/hanna-wendelmoor", "Hanna Wendelmoor in Dörpstedt – Das Örtliche",
                   "Telefon und Adresse von Hanna Wendelmoor"),
            result("https://www.landfrauen-treene.example/vorstand", "Vorstand – Landfrauenverein Treene",
                   "Kassenwartin: Hanna Wendelmoor (Dörpstedt)"),
        ])
    else:
        body = ""
    return httpx.Response(200, html=f"<html><body>{body}</body></html>")


# --- Websites -----------------------------------------------------------------------------------------------
def _page(title: str, body: str, nav: str = "", head: str = "") -> str:
    return (f"<!doctype html><html lang='de'><head><title>{title}</title>{head}</head><body><nav>{nav}</nav>"
            f"<main>{body}</main></body></html>")


NAV_LT = ("<a href='/'>Start</a> <a href='/ueber-uns'>Über uns</a> <a href='/team'>Team</a> "
          "<a href='/impressum'>Impressum</a>")
NAV_GH = "<a href='/'>Start</a> <a href='/ueber-uns'>Über uns</a> <a href='/impressum'>Impressum</a>"
SITES = {
    "wendelmoor-landtechnik.example": {
        "/": _page("Wendelmoor Landtechnik – Dörpstedt",
                   "<h1>Landtechnik aus Dörpstedt</h1><p>Verkauf, Vermietung und Werkstatt für Landmaschinen.</p>"
                   "<img src='/bilder/werkstatt.jpg' alt='Unsere Werkstatt in Dörpstedt' width='900'>", NAV_LT),
        "/ueber-uns": _page("Über uns", "<h1>Über uns</h1><p>Seit 1987 familiengeführt. Heute leiten Hanna Wendelmoor und "
                                         "ihr Bruder Jens Wendelmoor den Betrieb in zweiter Generation.</p>"
                                         "<p>Wir beschäftigen zwölf Mitarbeiterinnen und Mitarbeiter.</p>", NAV_LT),
        "/team": _page("Team", "<h1>Unser Team</h1><figure><img src='/bilder/hanna-wendelmoor.jpg' "
                               "alt='Hanna Wendelmoor, Geschäftsführerin' width='600'><figcaption>Hanna Wendelmoor, "
                               "Geschäftsführerin</figcaption></figure><p>Hanna Wendelmoor ist verheiratet und kümmert "
                               "sich um Vertrieb und Buchhaltung.</p><p>Jens Wendelmoor leitet die Werkstatt.</p>"
                               # Teamkarte ohne Alt-Text: gehört zu Jens, nicht zu Hanna
                               "<div class='card'><img src='/portraits/p-0201.jpg'><h3>Jens Wendelmoor</h3>"
                               "<p>Werkstattleitung</p></div>",
                       NAV_LT),
        "/impressum": _page("Impressum", "<h1>Impressum</h1><p>Wendelmoor Landtechnik GmbH<br>Dorfstraße 12<br>24869 Dörpstedt"
                                         "</p><p>Geschäftsführer: Hanna Wendelmoor, Jens Wendelmoor</p><p>Registergericht: "
                                         "Amtsgericht Flensburg<br>Registernummer: HRB 4711</p>", NAV_LT),
    },
    "gasthof-wendelmoor.example": {
        "/": _page("Gasthof Wendelmoor", "<h1>Gasthof Wendelmoor in Hollingstedt</h1><p>Regionale Küche seit 1952.</p>",
                   NAV_GH),
        "/ueber-uns": _page("Über uns", "<h1>Über uns</h1><p>Seit 1952 in Familienhand. Heute führt Peter Wendelmoor den "
                                         "Gasthof. Kartoffeln und Eier kommen vom Hof seiner Schwester Hanna Wendelmoor "
                                         "in Dörpstedt.</p>", NAV_GH),
        "/impressum": _page("Impressum", "<h1>Impressum</h1><p>Gasthof Wendelmoor KG<br>Hauptstraße 3<br>24876 Hollingstedt"
                                         "</p><p>Inhaber: Peter Wendelmoor</p><p>Amtsgericht Flensburg HRA 1987</p>", NAV_GH),
    },
    "aldag-fotografie.example": {
        "/": _page("Tomke Aldag Fotografie", "<h1>Fotografie aus Schleswig</h1><p>Hochzeiten, Porträts und Höfe.</p>",
                   "<a href='/'>Start</a> <a href='/impressum'>Impressum</a>"),
        "/impressum": _page("Impressum", "<h1>Impressum</h1><p>Tomke Aldag Fotografie<br>Inhaberin: Tomke Aldag<br>"
                                         "Mühlenweg 5<br>24837 Schleswig</p><p>Telefon: 04621 555010</p>"
                                         "<p>Umsatzsteuer-Identifikationsnummer: DE298765432</p>",
                            "<a href='/'>Start</a> <a href='/impressum'>Impressum</a>"),
    },
    "landfrauen-treene.example": {
        "/vorstand": _page("Vorstand", "<h1>Vorstand des Landfrauenvereins Treene</h1><p>Vorsitzende: Gesa Thomsen "
                                       "(Hollingstedt). Kassenwartin: Hanna Wendelmoor (Dörpstedt).</p>"),
    },
    # Gefunden über die Rückwärtssuche (dasselbe Foto wie auf der Teamseite)
    "agrar-netzwerk-nord.example": {
        "/mitglieder/wendelmoor": _page(
            "Hanna Wendelmoor – Agrarnetzwerk Nord",
            "<h1>Mitglieder im Porträt</h1><div class='card'><img src='/portraits/p-0193.jpg'><h3>Hanna Wendelmoor</h3>"
            "<p>Wendelmoor Landtechnik GmbH, Dörpstedt</p></div><div class='card'><img src='/portraits/p-0194.jpg'>"
            "<h3>Gesa Thomsen</h3><p>Hollingstedt</p></div><p>Hanna Wendelmoor ist seit 2018 Mitglied und leitet den "
            "Ausschuss Direktvermarktung. Sie spricht am 4. Dezember beim Netzwerktreffen in Rendsburg über "
            "Ersatzteil-Börsen.</p><img src='/bilder/hanna-wendelmoor.jpg' alt='Porträt'>"),
    },
    "frisuren-inspiration.example": {
        "/kurzhaar": _page("Kurzhaarfrisuren 2026", "<h1>Kurzhaarfrisuren für den Herbst</h1><p>Zwölf Ideen für "
                                                    "pflegeleichte Schnitte.</p><img src='/bilder/hanna-wendelmoor.jpg'>"),
    },
    "shz.de": {
        "/lokales/schleswig/artikel/doerpstedt-landtechnik-innovationspreis-48211": _page(
            "Innovationspreis für Dörpstedt", "<p>Der Kreis Schleswig-Flensburg hat die Wendelmoor Landtechnik GmbH aus "
                                              "Dörpstedt ausgezeichnet. Geschäftsführerin Hanna Wendelmoor nahm den Preis "
                                              "für eine Ersatzteil-Börse entgegen.</p><figure><img "
                                              "src='/fotos/preisverleihung-schleswig.jpg' alt='Landrat überreicht Hanna "
                                              "Wendelmoor den Innovationspreis'></figure>"),
        "/lokales/schleswig/artikel/erntefest-doerpstedt-feuerwehr-ehrt-mitglieder-48377": _page(
            "Erntefest in Dörpstedt", "<p>Beim Erntefest ehrte die Freiwillige Feuerwehr Dörpstedt Peter Wendelmoor für "
                                      "25 Jahre Mitgliedschaft.</p>"),
        "/lokales/schleswig/artikel/hofladen-doerpstedt-eroeffnet-21904": _page(
            "Hofladen eröffnet", "<p>Hanna Wendelmoor eröffnet in Dörpstedt einen Hofladen mit Produkten aus der "
                                 "Region.</p>"),
    },
}


PORTRAIT_SIZE = (600, 750)  # das Teamfoto von Hanna Wendelmoor – an dieser Größe erkennt die Rückwärtssuche es


def _photo(kind: str, variant: str = "") -> bytes:
    from PIL import Image, ImageDraw

    w, h = (900, 600) if kind == "werkstatt" else PORTRAIT_SIZE if not variant else (620 + len(variant) % 7 * 10, 780)
    img = Image.new("RGB", (w, h), (210, 225, 240))
    d = ImageDraw.Draw(img)
    if kind == "werkstatt":
        d.rectangle([0, h * .65, w, h], fill=(120, 140, 90))
        d.rectangle([w * .1, h * .3, w * .7, h * .72], fill=(170, 60, 50), outline=(90, 30, 25), width=6)
        d.polygon([(w * .08, h * .32), (w * .4, h * .14), (w * .72, h * .32)], fill=(110, 110, 120))
        d.rectangle([w * .3, h * .45, w * .5, h * .72], fill=(60, 60, 70))
        d.ellipse([w * .72, h * .55, w * .86, h * .8], fill=(40, 40, 40))
        d.rectangle([w * .7, h * .45, w * .92, h * .62], fill=(30, 130, 60))
        d.text((w * .18, h * .36), "WENDELMOOR LANDTECHNIK", fill=(255, 255, 255))
    else:  # neutrales Porträt-Platzhalterbild (Silhouette), Varianten mit eigener Farbe und eigenem Bild-Hash
        tone = zlib.crc32(variant.encode()) if variant else 0
        back = (225, 230, 236) if not variant else (180 + tone % 60, 200 + tone // 7 % 40, 170 + tone // 13 % 70)
        d.rectangle([0, 0, w, h], fill=back)
        if variant:  # Muster aus dem Namen: eigene Bildstruktur, also eigener Bild-Hash
            for i in range(8):
                if tone >> i & 1:
                    d.rectangle([w * i / 8, h * (0.05 + (tone >> (i + 8) & 3) * 0.2), w * (i + 1) / 8, h],
                                fill=(30 + 25 * i, 40, 60))
        d.ellipse([w * .32, h * .16, w * .68, h * .46], fill=(150, 160, 175))
        d.rounded_rectangle([w * .18, h * .5, w * .82, h * 1.05], 120, fill=(70, 90, 120) if not variant else
                            (60 + tone % 90, 70, 110))
    out = io.BytesIO()
    img.save(out, "JPEG", quality=85)
    return out.getvalue()


def website(request: httpx.Request) -> httpx.Response | None:
    host = request.url.host.removeprefix("www.")
    pages = SITES.get(host)
    if pages is None:
        return None
    if request.url.scheme == "http":
        return httpx.Response(301, headers={"Location": f"https://{request.url.host}/"})
    path = request.url.path.rstrip("/") or "/"
    if path.endswith(".jpg"):
        name = path.rsplit("/", 1)[-1].removesuffix(".jpg")
        variant = "" if name in ("werkstatt", "hanna-wendelmoor") else name
        return httpx.Response(200, content=_photo("werkstatt" if name == "werkstatt" else "portrait", variant),
                              headers={"Content-Type": "image/jpeg"})
    if path in pages:
        return httpx.Response(200, html=pages[path])
    return httpx.Response(404, text="Not Found")


def photo_with_gps(lat: float = 54.4268, lon: float = 9.3911) -> bytes:
    """Referenzbild mit Aufnahmeort (nahe Dörpstedt), Datum und Kamera – ohne erkennbare Person."""
    from PIL import Image, ImageDraw

    img = Image.new("RGB", (800, 600), (186, 210, 232))
    d = ImageDraw.Draw(img)
    d.rectangle([0, 380, 800, 600], fill=(130, 160, 90))
    d.rectangle([420, 250, 720, 420], fill=(160, 60, 48))
    d.polygon([(400, 255), (570, 160), (740, 255)], fill=(100, 100, 110))
    d.ellipse([80, 330, 200, 450], fill=(40, 40, 40))
    d.rectangle([60, 260, 300, 380], fill=(30, 130, 60))
    exif = Image.Exif()
    exif[0x010F], exif[0x0110], exif[0x0132] = "Apple", "iPhone 15", "2026:08:30 17:42:10"
    exif.get_ifd(0x8825).update({1: "N", 2: _dms(lat), 3: "E", 4: _dms(lon)})
    out = io.BytesIO()
    img.save(out, "JPEG", exif=exif.tobytes(), quality=88)
    return out.getvalue()


def _dms(value: float) -> tuple[float, float, float]:
    degrees = int(value)
    minutes = int((value - degrees) * 60)
    seconds = round(((value - degrees) * 60 - minutes) * 60, 2)
    return float(degrees), float(minutes), seconds


# --- Rückwärtssuche (Google Cloud Vision) für das Teamfoto -----------------------------------------------------
TEAM_PHOTO = "https://wendelmoor-landtechnik.example/bilder/hanna-wendelmoor.jpg"
PERSON_DETECTION = {
    "pagesWithMatchingImages": [
        {"url": "https://agrar-netzwerk-nord.example/mitglieder/wendelmoor",
         "pageTitle": "<b>Hanna Wendelmoor</b> – Agrarnetzwerk Nord",
         "fullMatchingImages": [{"url": "https://agrar-netzwerk-nord.example/bilder/hanna-wendelmoor.jpg"}]},
        {"url": "https://www.linkedin.com/in/hanna-wendelmoor-4711", "pageTitle": "Hanna Wendelmoor | LinkedIn",
         "fullMatchingImages": [{"url": "https://media.licdn.com/dms/image/hanna.jpg"}]},
        {"url": "https://frisuren-inspiration.example/kurzhaar", "pageTitle": "Kurzhaarfrisuren 2026",
         "partialMatchingImages": [{"url": "https://frisuren-inspiration.example/bilder/hanna-wendelmoor.jpg"}]},
        {"url": "https://www.shz.de/lokales/schleswig/artikel/doerpstedt-landtechnik-innovationspreis-48211",
         "pageTitle": "Innovationspreis für Dörpstedt", "fullMatchingImages": [{"url": "https://www.shz.de/img/1.jpg"}]},
        {"url": "https://wendelmoor-landtechnik.example/team", "pageTitle": "Team",
         "fullMatchingImages": [{"url": TEAM_PHOTO}]},
        {"url": "https://nur-aehnlich.example/seite", "pageTitle": "Ohne Bildübereinstimmung"},
    ],
    # dürfen nie übernommen werden: andere Menschen, die ähnlich aussehen, und von Google vermutete Namen
    "visuallySimilarImages": [{"url": "https://fremde-person.example/a.jpg"}, {"url": "https://fremde-person.example/b.jpg"}],
    "webEntities": [{"entityId": "/g/11x", "description": "Hanna Wendelmoor-Schulz", "score": 0.6}],
    "bestGuessLabels": [{"label": "geschäftsfrau porträt", "languageCode": "de"}],
}
VISION_PROBES: list[tuple[int, int]] = []


def google_vision(request: httpx.Request) -> httpx.Response | None:
    """Antwortet nur für das Teamfoto – alles andere übernimmt die Firmen-Fixture (osint_webfixtures)."""
    import base64

    from PIL import Image

    from . import osint_webfixtures as web

    if request.headers.get("x-goog-api-key") != web.GOOGLE_KEY:
        return None
    body = json.loads(request.content)
    size = Image.open(io.BytesIO(base64.b64decode(body["requests"][0]["image"]["content"]))).size
    VISION_PROBES.append(size)
    if size != PORTRAIT_SIZE:
        return None
    return httpx.Response(200, json={"responses": [{"webDetection": PERSON_DETECTION}]})


def handle(request: httpx.Request) -> httpx.Response | None:
    host = request.url.host
    if host == "vision.googleapis.com":
        return google_vision(request)
    if host == "tile.openstreetmap.org":
        return tiles(request)
    if host == "nominatim.openstreetmap.org":
        return nominatim(request)
    if host == "api.gdeltproject.org":
        return gdelt(request)
    if host == "html.duckduckgo.com":
        return duckduckgo(request)
    return website(request)


PUBLIC_HOSTS = ("shz.de", "www.shz.de")
