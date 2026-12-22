"""Quellenabgleich: dieselbe Angabe aus mehreren öffentlichen Quellen nebeneinanderlegen und Widersprüche melden.

Eine einzelne Quelle kann veraltet oder falsch sein. Auffällig wird es, wenn Handelsregister, LEI-Register, VIES,
Wikidata, die Website und die Karte nicht zusammenpassen: anderer Name, anderer Sitz, andere Registernummer, eine
Website, die nicht zur Firma gehört, oder ein Firmensitz in einem Gebäude, das zur gemeldeten Größe nicht passt.

Das Ergebnis ist eine Tabelle (``sections["consistency"]``) mit jedem Merkmal, den Werten je Quelle und dem Urteil
„stimmt überein“, „weicht ab“ oder „nur eine Quelle“ – dazu Befunde für die Abweichungen, die für eine
Geschäftsentscheidung zählen.
"""
from __future__ import annotations

import re
from urllib.parse import urlparse

from . import finance, names
from .report import Report

TWO_PART_TLDS = {"co.uk", "org.uk", "ac.uk", "com.au", "co.at", "or.at", "co.nz", "com.br", "co.jp", "com.tr", "com.pl"}


def site(value: str) -> str:
    """„https://www.Firma.de/kontakt“ → „firma.de“ (registrierbare Domain)."""
    text = (value or "").strip().lower()
    if not text:
        return ""
    host = urlparse(text if "//" in text else f"//{text}").hostname or ""
    parts = [p for p in host.split(".") if p]
    if len(parts) < 2:
        return ""
    keep = 3 if ".".join(parts[-2:]) in TWO_PART_TLDS and len(parts) >= 3 else 2
    return ".".join(parts[-keep:])


def _digits(value: str) -> str:
    return re.sub(r"\D", "", value or "").lstrip("0")


def _year(value) -> int | None:
    match = re.search(r"(1[89]\d\d|20\d\d)", str(value or ""))
    return int(match.group(1)) if match else None


def _city(value: str) -> str:
    """Ortsname ohne Zusätze: „Hamburg (Altona)“, „20457 Hamburg“, „Frankfurt am Main“ → vergleichbarer Schlüssel."""
    text = re.sub(r"\(.*?\)|\d{4,5}", " ", value or "")
    return " ".join(names.tokens(text, keep_legal=True)[:3])


def _same_city(a: str, b: str) -> bool:
    ka, kb = _city(a), _city(b)
    if not ka or not kb:
        return True
    return ka == kb or ka in kb or kb in ka or ka.split()[0] == kb.split()[0]


def _city_in(address: str, city: str) -> bool:
    return bool(city) and _city(city).split()[0] in " ".join(names.tokens(address, keep_legal=True)) if _city(city) else True


class Matrix:
    def __init__(self) -> None:
        self.rows: list[dict] = []

    def add(self, field: str, values: list[tuple[str, str]], same, note: str = "") -> dict:
        """``same(a, b)`` vergleicht zwei Werte. Der erste Wert ist die Bezugsquelle."""
        values = [(source, str(value).strip()) for source, value in values if value not in (None, "", [])]
        if not values:
            return {}
        reference = values[0][1]
        cells = [{"source": source, "value": value[:160], "differs": index > 0 and not same(reference, value)}
                 for index, (source, value) in enumerate(values)]
        status = "einzeln" if len(cells) < 2 else "abweichung" if any(c["differs"] for c in cells) else "ok"
        row = {"field": field, "values": cells, "status": status, "note": note}
        self.rows.append(row)
        return row

    def differing(self, row: dict, source: str) -> str | None:
        return next((c["value"] for c in row.get("values") or [] if c["source"] == source and c["differs"]), None)


def check(report: Report, target: str, options: dict | None = None) -> dict:
    """Vergleicht die Abschnitte des Berichts und trägt Matrix und Befunde ein."""
    options = options or {}
    s = report.sections
    reg = s.get("register") if (s.get("register") or {}).get("found") else None
    lei = s.get("company")
    wd = s.get("wikidata") if (s.get("wikidata") or {}).get("found") else None
    vat = s.get("vat")
    scene = s.get("site") if (s.get("site") or {}).get("found") else None
    relations = s.get("relations") or {}
    imp = s.get("imprint") if (s.get("imprint") or {}).get("found") else {}
    imp_cite = imp.get("cite") if imp else None
    ted = [i for i in (s.get("tenders") or {}).get("items") or [] if i.get("role") == "Bieter" and i.get("city")]
    matrix = Matrix()

    # --- Name ---
    row = matrix.add("Firmenname", [("Handelsregister", (reg or {}).get("name")), ("LEI-Register", (lei or {}).get("name")),
                                    ("VIES", (vat or {}).get("name")), ("Wikidata", (wd or {}).get("name")),
                                    ("Impressum", imp.get("name")),
                                    ("Ihre Eingabe", target if not reg and not lei and not imp.get("name") else "")],
                     lambda a, b: names.match(a, b) >= 0.85 or names.key(a) == names.key(b))
    if reg and (other := matrix.differing(row, "LEI-Register")):
        report.add("niedrig", "Abgleich", "LEI-Register führt einen anderen Firmennamen",
                   f"Handelsregister: „{reg['name']}“ · LEI-Register: „{other}“. Meist wurde die Firma umbenannt und "
                   "die LEI nicht nachgezogen.", "Bei Wertpapier- und Bankgeschäften die LEI-Daten aktualisieren lassen.")
    if reg and (other := matrix.differing(row, "Impressum")):
        former = next((n["name"] for n in reg.get("names") or [] if names.match(other, n["name"]) >= 0.9), None)
        report.add("niedrig" if former else "mittel", "Impressum", "Impressum nennt einen anderen Firmennamen",
                   f"Handelsregister: „{reg['name']}“ · Impressum: „{other}“"
                   + (f" – das ist der frühere Name ({former}); das Impressum ist veraltet." if former else
                      ". Die Website gehört womöglich einer anderen Gesellschaft."),
                   "Klären, wer die Website betreibt und mit wem der Vertrag zustande kommt.", imp_cite)
    if reg and names.match(target, reg["name"]) < 0.85 and names.key(target) != names.key(reg["name"]):
        former = next((n["name"] for n in reg.get("names") or [] if names.match(target, n["name"]) >= 0.9), None)
        report.add("info", "Abgleich", "Eingegebener Name weicht vom Registernamen ab",
                   f"Gesucht: „{target}“ · eingetragen: „{reg['name']}“ (früherer Name: „{former}“)." if former
                   else f"Gesucht: „{target}“ · eingetragen: „{reg['name']}“.",
                   "In Verträgen und Rechnungen den eingetragenen Namen verwenden.")

    # --- Registernummer ---
    row = matrix.add("Registernummer", [("Handelsregister", f"{reg['register_type']} {reg['register_number']}" if reg else ""),
                                        ("LEI-Register", (lei or {}).get("register_number")),
                                        ("Impressum", f"{imp.get('register_type') or 'HRB'} {imp['register_number']}"
                                         if imp.get("register_number") else "")],
                     lambda a, b: _digits(a) == _digits(b))
    if reg and (other := matrix.differing(row, "Impressum")):
        report.add("hoch", "Impressum", "Impressum nennt eine andere Registernummer",
                   f"Handelsregister: {reg['register_type']} {reg['register_number']} ({reg['court']}) · Impressum: "
                   f"{other}" + (f" ({imp['register_court']})" if imp.get("register_court") else "")
                   + ". Entweder ist das Impressum falsch, oder die Website gibt sich als diese Firma aus.",
                   "Vor jeder Zahlung über einen unabhängig recherchierten Kontakt bestätigen lassen.", imp_cite)
    if matrix.differing(row, "LEI-Register"):
        report.add("mittel", "Abgleich", "LEI-Register nennt eine andere Registernummer",
                   f"Handelsregister: {reg['register_type']} {reg['register_number']} · LEI-Register: "
                   f"{lei['register_number']}. Die LEI gehört möglicherweise zu einem anderen Rechtsträger.",
                   "LEI beim Geschäftspartner bestätigen lassen.")

    # --- Sitz ---
    row = matrix.add("Sitz (Ort)", [("Handelsregister", (reg or {}).get("city")), ("LEI-Register", (lei or {}).get("city")),
                                    ("Wikidata", (wd or {}).get("hq")), ("Impressum", imp.get("city")),
                                    ("Ausschreibungen (TED)", ted[0]["city"] if ted else "")], _same_city)
    if reg and (other := matrix.differing(row, "Impressum")):
        report.add("niedrig", "Impressum", "Impressum nennt einen anderen Ort als das Handelsregister",
                   f"Handelsregister: {reg['city']} · Impressum: {other}. Möglich ist ein Büro an anderem Ort – oder "
                   "ein Sitz, der nur auf dem Papier besteht.", "Tatsächlichen Geschäftssitz erfragen.", imp_cite)
    if reg and (other := matrix.differing(row, "LEI-Register")):
        report.add("niedrig", "Abgleich", "Sitz laut LEI-Register weicht vom Handelsregister ab",
                   f"Handelsregister: {reg['city']} · LEI-Register: {other}.",
                   "Aktuelle Anschrift bestätigen lassen; Post an die Registeranschrift richten.")
    if reg and vat and vat.get("address") and reg.get("city") and not _city_in(vat["address"], reg["city"]):
        matrix.rows.append({"field": "Anschrift zur USt-IdNr.", "status": "abweichung", "note": "",
                            "values": [{"source": "Handelsregister", "value": reg["address"], "differs": False},
                                       {"source": "VIES", "value": vat["address"][:160], "differs": True}]})
        report.add("mittel", "Abgleich", "USt-IdNr. ist unter einer anderen Anschrift gemeldet",
                   f"Handelsregister: {reg['address']} · VIES: {vat['address']}.",
                   "Klären, ob die Nummer wirklich zu dieser Gesellschaft gehört (Organschaft, Schwesterfirma?).")
    if lei and lei.get("headquarters") and lei.get("address") and not _same_city(
            lei["address"].split(",")[-2] if lei["address"].count(",") >= 2 else lei["city"],
            lei["headquarters"].split(",")[-2] if lei["headquarters"].count(",") >= 2 else lei["city"]):
        report.add("info", "Abgleich", "Verwaltungssitz weicht vom Satzungssitz ab",
                   f"Satzungssitz: {lei['address']} · Verwaltung: {lei['headquarters']}.")

    # --- Anschrift (Straße und PLZ) ---
    def same_address(a: str, b: str) -> bool:
        pa, pb = re.findall(r"\b\d{4,5}\b", a), re.findall(r"\b\d{4,5}\b", b)
        street = lambda x: names.key(re.split(r"\d", x, maxsplit=1)[0])[:8]  # noqa: E731
        return (not pa or not pb or pa[-1] == pb[-1]) and street(a) == street(b)

    if imp.get("postal_code"):
        imp_address = f"{imp.get('street', '')}, {imp['postal_code']} {imp.get('city', '')}".strip(", ")
        reg_address = f"{reg.get('street', '')}, {reg.get('postal_code', '')} {reg.get('city', '')}".strip(", ") if reg else ""
        site_source = "Handelsregister" if reg_address.strip(", ") else ""
        row = matrix.add("Anschrift", [(site_source or "Handelsregister", reg_address if site_source else ""),
                                       ("Impressum", imp_address)], same_address)
        if reg and matrix.differing(row, "Impressum") and _same_city(reg.get("city", ""), imp.get("city", "")):
            report.add("info", "Impressum", "Impressum nennt eine andere Anschrift im selben Ort",
                       f"Handelsregister: {reg_address} · Impressum: {imp_address}. Häufig ein Umzug, der dem "
                       "Registergericht noch nicht gemeldet wurde.", "Aktuelle Anschrift bestätigen lassen.", imp_cite)

    # --- Gründung ---
    domain_reg = (s.get("registration") or {}).get("created") or ""
    archive_first = (s.get("archive") or {}).get("first") or ""
    row = matrix.add("Gründung / Eintragung", [("Handelsregister", (reg or {}).get("incorporated", "")[:4]),
                                               ("LEI-Register", str(_year((lei or {}).get("created")) or "")),
                                               ("Wikidata", str(_year((wd or {}).get("inception")) or ""))],
                     lambda a, b: abs(int(a) - int(b)) <= 1 if a.isdigit() and b.isdigit() else True)
    founded = _year((reg or {}).get("incorporated")) or _year((lei or {}).get("created"))
    wd_year = _year((wd or {}).get("inception"))
    if reg and matrix.differing(row, "LEI-Register"):
        report.add("niedrig", "Abgleich", "Gründungsjahr laut LEI-Register weicht ab",
                   f"Handelsregister: {reg['incorporated'][:4]} · LEI-Register: {_year(lei.get('created'))}.")
    if founded and wd_year and founded - wd_year >= 3:
        report.add("info", "Abgleich", "Rechtsträger ist jünger als das Unternehmen",
                   f"Das Unternehmen besteht laut Wikidata seit {wd_year}, die geprüfte Gesellschaft ist erst seit "
                   f"{founded} eingetragen – etwa nach einer Umwandlung oder Ausgliederung.",
                   "Verträge und Haftung hängen am Rechtsträger, nicht an der Marke.")
    web_year = _year(domain_reg) or _year(archive_first)
    if founded and web_year:
        matrix.add("Website seit", [("Handelsregister (Firma seit)", str(founded)), ("Domain / Archiv", str(web_year))],
                   lambda a, b: int(b) - int(a) <= 6 and int(a) - int(b) <= 3)
        if web_year - founded >= 7:
            report.add("niedrig", "Abgleich", "Website deutlich jünger als die Firma",
                       f"Die Gesellschaft besteht seit {founded}, die Domain erst seit {web_year}.",
                       "Fragen, unter welcher Adresse die Firma früher erreichbar war – und dort ebenfalls nachsehen.")
        elif founded - web_year >= 4:
            report.add("info", "Abgleich", "Website älter als die Gesellschaft",
                       f"Die Domain ist seit {web_year} in Benutzung, die Gesellschaft erst seit {founded} eingetragen "
                       "– die Adresse wurde vermutlich von einem Vorgänger übernommen.")

    # --- LEI, USt-IdNr., Website ---
    matrix.add("LEI", [("Handelsregister", (reg or {}).get("lei")), ("LEI-Register", (lei or {}).get("lei")),
                       ("Wikidata", (wd or {}).get("lei"))], lambda a, b: a.upper() == b.upper())
    given_vat = re.sub(r"[\s.\-]", "", str(options.get("vat_id") or "").upper())
    known_vat = re.sub(r"[\s.\-]", "", str((reg or {}).get("vat_id") or "").upper())
    imp_vat = re.sub(r"[\s.\-]", "", str(imp.get("vat_id") or "").upper())
    row = matrix.add("USt-IdNr.", [("Website (laut Register-Daten)", known_vat), ("Impressum", imp_vat),
                                   ("Ihre Angabe", given_vat)], lambda a, b: a == b)
    if given_vat and imp_vat and given_vat != imp_vat and not known_vat and not options.get("vat_from_register"):
        report.add("mittel", "Abgleich", "Angegebene USt-IdNr. passt nicht zum Impressum",
                   f"Im Impressum steht {imp_vat}, geprüft werden sollte {given_vat}.",
                   "Rechnung und Stammdaten vergleichen – eine fremde Nummer ist ein typisches Zeichen für "
                   "Rechnungsbetrug.", imp_cite)
    if known_vat and imp_vat and known_vat != imp_vat:
        report.add("niedrig", "Impressum", "Impressum und Registerdaten nennen verschiedene USt-IdNr.",
                   f"Registerdaten: {known_vat} · Impressum: {imp_vat}.", "Gültige Nummer bestätigen lassen.", imp_cite)
    if given_vat and known_vat and given_vat != known_vat and not options.get("vat_from_register"):
        report.add("mittel", "Abgleich", "Angegebene USt-IdNr. passt nicht zur Firma",
                   f"Im Impressum der Firma steht {known_vat}, geprüft werden sollte {given_vat}.",
                   "Rechnung und Stammdaten vergleichen – eine fremde Nummer ist ein typisches Zeichen für "
                   "Rechnungsbetrug.")
    if reg and reg.get("country") and (vat or {}).get("vat_id") and vat.get("valid") \
            and reg["country"][:2].upper() in ("DE", "GE") and not vat["vat_id"].startswith("DE"):
        report.add("niedrig", "Abgleich", "USt-IdNr. aus einem anderen Land als der Sitz",
                   f"Sitz in Deutschland, USt-IdNr. {vat['vat_id']}.", "Grund erfragen (Betriebsstätte, Fiskalvertreter).")
    given_site = site(str(options.get("domain") or "")) if not options.get("domain_from_register") else ""
    known_sites = [(src, site(v)) for src, v in (("Handelsregister-Daten", (reg or {}).get("website")),
                                                 ("Wikidata", (wd or {}).get("website"))) if site(v or "")]
    row = matrix.add("Website", [*known_sites, ("Ihre Angabe", given_site)], lambda a, b: a == b)
    if given_site and known_sites and all(given_site != value for _src, value in known_sites):
        known = " / ".join(dict.fromkeys(v for _s, v in known_sites))
        report.add("mittel", "Abgleich", "Angegebene Website gehört laut Quellen nicht zur Firma",
                   f"Geprüft werden sollte {given_site}; als Website der Firma bekannt ist {known}.",
                   "Nachahmer-Domains sind die häufigste Masche bei Fake-Shops und gefälschten Rechnungen: keine "
                   "Zahlung und keine Daten an diese Adresse, bevor die Firma sie über einen bekannten Kontakt "
                   "bestätigt hat.")

    # --- Größe ---
    rows = (reg or {}).get("financials") or []
    latest = rows[-1] if rows else {}
    wd_staff = ((wd or {}).get("employees") or {}).get("value")
    wd_revenue = ((wd or {}).get("revenue") or {}).get("value")

    def close(a: str, b: str) -> bool:
        x, y = float(a), float(b)
        return not x or not y or 1 / 3 <= x / y <= 3

    row = matrix.add("Mitarbeiter", [("Bundesanzeiger", str(latest.get("employees") or "")),
                                     ("Wikidata", str(round(wd_staff)) if wd_staff else "")], close)
    if row.get("status") == "abweichung":
        report.add("niedrig", "Abgleich", "Mitarbeiterzahl weicht stark ab",
                   f"Jahresabschluss {latest['year']}: {finance.de(latest['employees'])} · Wikidata: "
                   f"{finance.de(wd_staff)}. Wikidata zählt oft den ganzen Konzern.",
                   "Klären, ob die Gesellschaft oder der Konzern gemeint ist.")
    row = matrix.add("Umsatz", [("Bundesanzeiger", str(round(latest["revenue"])) if latest.get("revenue") else ""),
                                ("Wikidata", str(round(wd_revenue)) if wd_revenue else "")], close)
    for item in matrix.rows[-1:]:
        if item["field"] == "Umsatz":
            for cell in item["values"]:
                cell["value"] = finance.money(float(cell["value"]))
    if row.get("status") == "abweichung":
        report.add("niedrig", "Abgleich", "Umsatz weicht stark ab",
                   f"Jahresabschluss {latest['year']}: {finance.money(latest['revenue'])} · Wikidata: "
                   f"{finance.money(wd_revenue)}.", "Klären, ob Einzel- oder Konzernabschluss gemeint ist.")

    # --- Leitung und Konzern ---
    if reg and wd and wd.get("ceo") and reg.get("management"):
        missing = [n for n in wd["ceo"] if all(names.match(n, p["name"]) < 0.8 for p in reg["management"])]
        matrix.rows.append({"field": "Leitung", "status": "abweichung" if missing else "ok", "note": "",
                            "values": [{"source": "Handelsregister", "differs": False,
                                        "value": ", ".join(p["name"] for p in reg["management"][:4])},
                                       {"source": "Wikidata", "value": ", ".join(wd["ceo"]), "differs": bool(missing)}]})
        if missing:
            report.add("info", "Abgleich", "Leitung laut Wikidata steht nicht im Handelsregister",
                       f"{', '.join(missing)} – der Wikidata-Eintrag ist veraltet oder meint eine andere "
                       "Konzerngesellschaft.")
    if reg and imp.get("management") and (reg.get("management") or reg.get("former_management")):
        current = [p["name"] for p in reg.get("management") or []]
        former = [p["name"] for p in reg.get("former_management") or []]
        gone = [n for n in imp["management"] if all(names.match(n, c) < 0.8 for c in current)
                and any(names.match(n, f) >= 0.8 for f in former)]
        unknown = [n for n in imp["management"] if all(names.match(n, c) < 0.8 for c in current + former)]
        matrix.rows.append({"field": "Vertretung", "status": "abweichung" if gone or unknown else "ok", "note": "",
                            "values": [{"source": "Handelsregister", "differs": False, "value": ", ".join(current[:4])},
                                       {"source": "Impressum", "value": ", ".join(imp["management"][:4]),
                                        "differs": bool(gone or unknown)}]})
        if unknown:
            report.add("mittel", "Impressum", "Impressum nennt Vertreter, die nicht im Register stehen",
                       f"{', '.join(unknown)} – eingetragen sind {', '.join(current[:4]) or 'andere Personen'}.",
                       "Vertretungsbefugnis vor Vertragsschluss nachweisen lassen (aktueller Registerauszug).", imp_cite)
        if gone:
            report.add("niedrig", "Impressum", "Impressum nennt ausgeschiedene Geschäftsführer",
                       f"{', '.join(gone)} – laut Register nicht mehr im Amt. Das Impressum ist veraltet.",
                       "Nur mit den eingetragenen Vertretern Verträge schließen.", imp_cite)
    parent = relations.get("parent")
    if reg and parent and reg.get("owners"):
        owners = [o for o in reg["owners"] if o["kind"] == "organisation"]
        found = any(names.match(parent["name"], o["name"]) >= 0.85 for o in owners)
        matrix.rows.append({"field": "Muttergesellschaft", "status": "ok" if found else "abweichung", "note": "",
                            "values": [{"source": "Gesellschafterliste", "differs": False,
                                        "value": ", ".join(o["name"] for o in reg["owners"][:3])},
                                       {"source": "LEI-Register", "value": parent["name"], "differs": not found}]})
        if not found:
            report.add("niedrig", "Abgleich", "Konzernmutter laut LEI-Register ist kein eingetragener Gesellschafter",
                       f"LEI-Register: {parent['name']} · Gesellschafterliste: "
                       + ", ".join(o["name"] for o in reg["owners"][:3]) + ".",
                       "Beteiligungskette erfragen – eine der beiden Angaben ist veraltet oder es gibt eine "
                       "Zwischengesellschaft.")

    # --- Standort ---
    hq = (scene or {}).get("hq")
    staff = latest.get("employees") or 0
    where = {"Impressum": "Anschrift laut Impressum", "LEI-Register": "Anschrift laut LEI-Register"}.get(
        (scene or {}).get("address_source", ""), "Registeranschrift")
    if scene and hq is None:
        report.add("niedrig", "Standort", f"An der {where} ist kein Gebäude verzeichnet",
                   f"Die Karte zeigt bei „{scene['address']}“ kein Gebäude in 35 m Umkreis. Die Karte kann lückenhaft "
                   "sein – oder die Anschrift ist ein Grundstück, eine Baustelle oder frei erfunden.",
                   "Standort auf einem Luftbild ansehen oder vor Ort prüfen lassen.", scene.get("cite"))
    elif hq:
        floor_area = finance.de(hq["floor_area"])
        size = (f"{hq['kind_label']}, {hq['levels']} Geschosse, rund {floor_area} m² Geschossfläche"
                if hq["levels_known"] else
                f"{hq['kind_label']}, etwa {hq['levels']} Geschosse, rund {floor_area} m² Geschossfläche")
        if hq["ancillary"]:
            report.add("mittel", "Standort", f"Firmensitz ist laut Karte ein Nebengebäude ({hq['kind_label']})",
                       f"An der {where} steht: {size}.",
                       "Tatsächlichen Betriebsort erfragen; Briefkastenadresse nicht ausschließen.", scene.get("cite"))
        elif hq["residential"]:
            large = staff >= 15 or (latest.get("revenue") or 0) >= 3_000_000
            report.add("niedrig" if large else "info", "Standort", "Firmensitz in einem Wohngebäude",
                       f"An der {where} steht: {size}. "
                       + ((f"Gemeldet sind {finance.de(staff)} Mitarbeiter" if staff else
                           f"Gemeldet sind {finance.money(latest['revenue'])} Umsatz")
                          + " – der Betrieb findet vermutlich woanders statt." if large else
                          "Bei kleinen Firmen und Holdings ist das üblich; Lager, Werkstatt oder Büro mit "
                          "Publikumsverkehr sind dort nicht zu erwarten."),
                       "Betriebsstätte und Lager erfragen.", scene.get("cite"))
        elif staff >= 15 and hq["floor_area"] / staff < 4:
            report.add("niedrig", "Standort", "Gebäude zu klein für die gemeldete Belegschaft",
                       f"{size} für {finance.de(staff)} Mitarbeiter – weniger als 4 m² je Kopf.",
                       "Weitere Standorte erfragen.", scene.get("cite"))
        else:
            report.add("ok", "Standort", "Gebäude am Firmensitz passt zur Firmengröße", size + ".",
                       cite=scene.get("cite"))
        check = (report.sections.get("siteview") or {}).get("assessment") or {}
        seen = check.get("building") if check and not check.get("error") else ""
        if seen and seen not in ("unklar", "sonstiges"):
            same = building_matches(hq["kind"], seen)
            matrix.rows.append({"field": "Gebäude am Sitz", "status": "ok" if same else "abweichung",
                                "note": check.get("footprint_label", ""), "values": [
                                    {"source": "OpenStreetMap", "value": size, "differs": False},
                                    {"source": "Luftbild und Straßenfotos (KI)", "value": check["building_label"],
                                     "differs": not same}]})
        else:
            matrix.rows.append({"field": "Gebäude am Sitz", "status": "einzeln", "note": "", "values": [
                {"source": "OpenStreetMap", "value": size, "differs": False}]})

    compared = [r for r in matrix.rows if r["status"] != "einzeln"]
    differing = [r for r in compared if r["status"] == "abweichung"]
    section = {"rows": matrix.rows, "compared": len(compared), "differing": len(differing)}
    report.sections["consistency"] = section
    if len(compared) >= 2 and not differing:
        fields = ", ".join(r["field"] for r in compared)
        report.add("ok", "Abgleich", "Quellen stimmen überein",
                   f"{len(compared)} Merkmale in mehreren Quellen verglichen ({fields}) – keine Widersprüche.")
    if compared:
        report.fact("Quellenabgleich", f"{len(compared)} Merkmale verglichen, 1 Abweichung" if len(differing) == 1
                    else f"{len(compared)} Merkmale verglichen, {len(differing)} Abweichungen")
    return section


# Gebäudearten laut OpenStreetMap (building=*) und laut Bildmodell (siteview.BUILDINGS) in groben Gruppen
OSM_GROUP = {"house": "wohnen", "detached": "wohnen", "semidetached_house": "wohnen", "bungalow": "wohnen",
             "terrace": "wohnen", "residential": "wohnen", "apartments": "wohnen", "dormitory": "wohnen",
             "industrial": "halle", "warehouse": "halle", "hangar": "halle", "manufacture": "halle",
             "office": "buero", "commercial": "buero", "retail": "laden", "supermarket": "laden"}
SEEN_GROUP = {"wohnhaus": "wohnen", "mehrfamilienhaus": "wohnen", "gemischt": "wohnen buero laden",
              "halle": "halle", "lager": "halle", "produktion": "halle", "gewerbe": "halle buero laden",
              "buero": "buero", "laden": "laden"}


def building_matches(osm_kind: str, seen: str) -> bool:
    """Passt die Nutzung laut Karte zu dem, was das Bildmodell sieht? Unbekanntes zählt nicht als Widerspruch."""
    ours, theirs = OSM_GROUP.get(osm_kind), SEEN_GROUP.get(seen)
    if seen in ("unbebaut", "baustelle"):
        return False
    return not ours or not theirs or ours in theirs.split()
