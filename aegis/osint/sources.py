"""Verzeichnis der Quellen: wer betreibt sie, was wird abgefragt, was verlässt dabei das Haus.

Administratoren können jede Quelle einzeln abschalten (Einstellungen → OSINT). Ægis fragt nur Hosts ab,
die hier eingetragen sind; die einzige Ausnahme sind RDAP-Server aus dem offiziellen IANA-Verzeichnis und
die Website des Ziels selbst (beides nur im öffentlichen Internet).
"""
from __future__ import annotations

from dataclasses import dataclass

from .orthophotos import ORTHOPHOTO_HOSTS


@dataclass(frozen=True)
class Source:
    id: str
    name: str
    provider: str
    purpose: str
    sends: str
    basis: str
    url: str
    hosts: tuple[str, ...] = ()
    group: str = "Technik"
    key_setting: str = ""  # Einstellung mit dem API-Schlüssel; ohne Schlüssel bleibt die Quelle aus


SOURCES: tuple[Source, ...] = (
    Source("dns", "DNS über HTTPS", "Google Public DNS oder Cloudflare (einstellbar)",
           "DNS-Einträge (A, AAAA, MX, NS, TXT, CAA, SOA), DNSSEC, SPF, DMARC, MTA-STS.",
           "Den abgefragten Domainnamen.",
           "Öffentliche DNS-Auskunft, frei abrufbar.",
           "https://developers.google.com/speed/public-dns/docs/doh/json",
           ("dns.google", "cloudflare-dns.com")),
    Source("rdap", "RDAP (Registrierungsdaten)", "Domain- und IP-Registries, Verzeichnis der IANA",
           "Registrierungs- und Ablaufdatum, Registrar, Status, Netzbetreiber einer IP-Adresse.",
           "Den Domainnamen bzw. die IP-Adresse.",
           "Von ICANN vorgeschriebener Nachfolger von WHOIS. Personenbezogene Angaben verwirft Ægis.",
           "https://about.rdap.org/",
           ("data.iana.org",)),
    Source("ct", "Zertifikatstransparenz", "crt.sh (Sectigo), Ausweichquelle Cert Spotter (SSLMate)",
           "Ausgestellte TLS-Zertifikate und daraus öffentlich bekannte Subdomains.",
           "Den Domainnamen.",
           "Öffentliche Logs nach RFC 6962 – jede Zertifizierungsstelle muss dort veröffentlichen.",
           "https://crt.sh/",
           ("crt.sh", "api.certspotter.com")),
    Source("web", "Website des Ziels", "Der Betreiber der Domain",
           "Startseite (HTTPS-Weiterleitung, Sicherheits-Header), security.txt (RFC 9116), Impressum, Kontakt- und "
           "Über-uns-Seite; daraus Anschrift, Registernummer, USt-IdNr., Vertretung, verlinkte Social-Media-Profile "
           "und die Bilder der Website (Metadaten, Bildanalyse).",
           "Gewöhnliche Seitenaufrufe, wie sie jeder Browser macht.",
           "Öffentlich abrufbare Seiten des Ziels, höchstens acht Seiten und sechzehn Bilder je Recherche, keine "
           "Formulare, keine Anmeldung. Das Impressum ist nach § 5 DDG gerade zur Information Dritter bestimmt.",
           "https://www.rfc-editor.org/rfc/rfc9116"),
    Source("archive", "Internet Archive (Wayback Machine)", "Internet Archive, San Francisco",
           "Seit wann es eine Website gibt und wie oft sie archiviert wurde.",
           "Den Domainnamen.",
           "Öffentliche CDX-Schnittstelle des Archivs.",
           "https://archive.org/developers/wayback-cdx-server.html",
           ("web.archive.org",)),
    Source("breaches", "Have I Been Pwned (bekannte Datenlecks)", "Troy Hunt / Have I Been Pwned",
           "Ob der Online-Dienst unter der Domain selbst gehackt wurde, wann und welche Datenarten abgeflossen sind.",
           "Den Domainnamen – keine E-Mail-Adressen.",
           "Öffentliche Breach-Liste ohne Schlüssel, Daten unter CC BY 4.0 (Quelle wird genannt). Die Suche nach "
           "einzelnen Adressen bleibt dem verifizierten Domaininhaber vorbehalten und wird nicht genutzt.",
           "https://haveibeenpwned.com/API/v3#AllBreaches",
           ("haveibeenpwned.com",)),
    Source("gleif", "GLEIF (LEI-Register)", "Global Legal Entity Identifier Foundation, Basel",
           "Rechtsträger mit LEI: Name, Sitz, Register und Nummer, Status, Mutter- und Tochtergesellschaften.",
           "Den Firmennamen bzw. die LEI.",
           "Offene Daten unter CC0, öffentliche API.",
           "https://www.gleif.org/en/lei-data/gleif-api",
           ("api.gleif.org",), "Unternehmen"),
    Source("vies", "VIES (USt-IdNr.)", "Europäische Kommission",
           "Gültigkeit einer Umsatzsteuer-Identifikationsnummer.",
           "Die USt-IdNr.",
           "Offizielle Prüfschnittstelle der EU-Kommission.",
           "https://ec.europa.eu/taxation_customs/vies/",
           ("ec.europa.eu",), "Unternehmen"),
    Source("openregister", "Handelsregister (OpenRegister-API)", "OpenRegister (openregister.de)",
           "Registerauszug mit eindeutiger Kennung: Firma, Sitz, Kapital, Unternehmensgegenstand, Vertretung und "
           "Gesellschafter mit Historie, Bilanzkennzahlen aus dem Bundesanzeiger, Insolvenzbekanntmachungen.",
           "Den Firmennamen bzw. die Registerkennung – sowie den API-Schlüssel Ihres Kontos (im Header, nie in der "
           "Adresse).",
           "Offizielle API mit eigenem Schlüssel; Inhalte aus öffentlichen Registern (Handelsregister, "
           "Bundesanzeiger, Insolvenzbekanntmachungen). Kein Abruf von Websites (kein Scraping). Von Personen nur "
           "die Registerangaben zu Vertretung und Beteiligung.",
           "https://docs.openregister.de",
           ("api.openregister.de",), "Unternehmen", "openregister_api_key"),
    Source("osm", "OpenStreetMap (Standort und Gebäude)", "OpenStreetMap Foundation · Nominatim und Overpass-API",
           "Koordinate der Firmenanschrift, Gebäudegrundrisse mit Höhe und Nutzung, Straßen, Wasser- und "
           "Grünflächen im Umkreis – daraus entsteht das 3D-Modell des Firmensitzes. Für die Personenprüfung: "
           "Ortssuche und eine kleine Kartenansicht (Kartenkacheln) zum angegebenen Standort.",
           "Die Firmenanschrift bzw. den Ortsnamen (Nominatim), die Koordinate (Overpass, Kartenkacheln).",
           "Offene Daten unter der Open Database License; Quelle wird genannt (© OpenStreetMap-Mitwirkende). "
           "Höchstens eine Anfrage je Sekunde, Ergebnisse 30 Tage zwischengespeichert. Ist die Overpass-API "
           "überlastet, fragt Ægis einen ihrer öffentlichen Spiegel (kumi.systems, private.coffee). OpenStreetMap selbst "
           "liefert keine Fotos und keine Personendaten.",
           "https://www.openstreetmap.org/copyright",
           ("nominatim.openstreetmap.org", "overpass-api.de", "overpass.kumi.systems", "overpass.private.coffee",
            "tile.openstreetmap.org"), "Unternehmen"),
    Source("mapillary", "Straßenfotos (Mapillary)", "Mapillary (Meta Platforms)",
           "Straßenfotos rund um den Firmensitz mit Aufnahmedatum und Blickrichtung – für den Abgleich, ob an der "
           "Anschrift wirklich ein Betrieb steht.",
           "Die Koordinate des Firmensitzes (als kleiner Kartenausschnitt) – sowie den Zugangsschlüssel Ihres "
           "Mapillary-Kontos (im Header).",
           "Offizielle Graph-API mit eigenem, kostenlosem Schlüssel. Fotos unter CC BY-SA 4.0 (Urheber wird genannt); "
           "Gesichter und Kennzeichen macht Mapillary selbst unkenntlich. Höchstens vier Vorschaubilder je Recherche, "
           "keine Live-Bilder, keine Gesichtserkennung.",
           "https://www.mapillary.com/developer/api-documentation",
           ("graph.mapillary.com",), "Unternehmen", "mapillary_access_token"),
    Source("panoramax", "Straßenfotos (Panoramax)", "Panoramax (OpenStreetMap France, IGN und Partner)",
           "Offene Straßenfotos rund um den Firmensitz – ergänzt Mapillary und braucht keinen Schlüssel.",
           "Die Koordinate des Firmensitzes (als kleiner Kartenausschnitt).",
           "Offene Such-API (STAC) des föderierten Katalogs; Fotos unter offenen Lizenzen, Gesichter und Kennzeichen "
           "sind unkenntlich gemacht. Höchstens vier Vorschaubilder je Recherche, keine Gesichtserkennung.",
           "https://docs.panoramax.fr/",
           ("api.panoramax.xyz",), "Unternehmen"),
    Source("orthophoto", "Amtliche Luftbilder (Länder)", "Vermessungsverwaltungen der Bundesländer",
           "Senkrechtes Luftbild (Orthophoto) des Firmensitzes und seiner Umgebung, rund 220 × 220 m, mit dem "
           "Gebäude laut Karte eingezeichnet.",
           "Die Koordinate des Firmensitzes (als Kartenausschnitt an den WMS-Dienst des Landes).",
           "Freie Geobasisdaten der Länder (Datenlizenz Deutschland oder CC BY 4.0, Quelle wird genannt) über deren "
           "öffentliche WMS-Dienste. Luftbilder zeigen keine erkennbaren Personen.",
           "https://www.geoportal.de/",
           ORTHOPHOTO_HOSTS, "Unternehmen"),
    Source("ted", "TED – EU-Ausschreibungen", "Amt für Veröffentlichungen der Europäischen Union",
           "Öffentliche Aufträge aus dem Supplement zum Amtsblatt der EU: Zuschläge an die Firma (als Bieter) und "
           "Ausschreibungen der Firma (als Auftraggeber) mit Auftraggeber, Datum, Wert und Bekanntmachung.",
           "Den Firmennamen bzw. die USt-IdNr. als Suchbegriff.",
           "Amtliche Veröffentlichung über die offene Such-API von TED (ohne Schlüssel); Wiederverwendung nach "
           "Beschluss 2011/833/EU erlaubt.",
           "https://docs.ted.europa.eu/api/latest/index.html",
           ("api.ted.europa.eu",), "Unternehmen"),
    Source("reverse_image", "Bilder-Rückwärtssuche (Google Cloud Vision)", "Google Cloud (Vision API, Web Detection)",
           "Wo die Fotos der Firmen-Website sonst im Netz vorkommen – etwa bei Bildagenturen (Stockfotos) oder auf "
           "fremden Websites.",
           "Die Bilder von der Website des Ziels (verkleinert) – sowie den API-Schlüssel Ihres Google-Cloud-Kontos "
           "(im Header).",
           "Offizielle, kostenpflichtige Schnittstelle mit eigenem Schlüssel (1.000 Bilder im Monat frei). Ausgewertet "
           "werden nur die Fundstellen (Adressen); Ægis lässt keine Personen erkennen oder benennen.",
           "https://cloud.google.com/vision/docs/detecting-web",
           ("vision.googleapis.com",), "Unternehmen", "google_vision_api_key"),
    Source("wikidata", "Wikidata", "Wikimedia Foundation (gemeinschaftlich gepflegt)",
           "Steckbrief eines Unternehmens: Gründung, Hauptsitz, Branche, Website, Mutter, Eigentümer, Töchter, "
           "Leitung, Mitarbeiter und Umsatz – soweit gepflegt.",
           "Den Firmennamen als Suchbegriff.",
           "Offene Daten unter CC0 über die offizielle MediaWiki-API. Nur Organisationen, keine Personeneinträge.",
           "https://www.wikidata.org/wiki/Wikidata:Data_access",
           ("www.wikidata.org",), "Unternehmen"),
    Source("news", "GDELT (Presse)", "The GDELT Project",
           "Weltweite Online-Nachrichten der letzten Monate, Negativmeldungen, Berichtsvolumen.",
           "Den Firmennamen als Suchbegriff.",
           "Offene Nachrichtendatenbank mit öffentlicher API.",
           "https://blog.gdeltproject.org/gdelt-doc-2-0-api-debuts/",
           ("api.gdeltproject.org",), "Unternehmen"),
    Source("websearch", "Websuche (eingestellter Suchdienst)", "Der unter Einstellungen → Websuche gewählte Dienst",
           "Personenprüfung (tiefe Recherche): Erwähnungen des vollen Namens auf frei zugänglichen Seiten und im "
           "Archiv der Lokalzeitungen rund um den Wohnort. KI-Ermittler: die Suchanfragen der Teil-Agenten "
           "(Behörden im Umkreis, Stellenausschreibungen, Veröffentlichungen, Vereine, Presse).",
           "Den Namen in Anführungszeichen mit Wohnort, Firma oder Stichwort, bei Websites mit site:-Filter.",
           "Übernommen werden nur Seiten, die den vollen Namen und Ort oder Firma nennen. Soziale Netzwerke und "
           "Personensuchmaschinen werden verworfen, ohne sie aufzurufen. Treffer gelten als Hinweis.",
           "https://www.bfdi.bund.de/", (), "Personen"),
    Source("jobs", "Jobbörse der Bundesagentur für Arbeit", "Bundesagentur für Arbeit, Nürnberg",
           "Firmenprüfung (KI-Ermittler): Stellenangebote der Firma – Anzahl, Berufe, Arbeitsorte und Datum. Zeigt "
           "Wachstum, Standorte und Schwerpunkte.",
           "Den Firmennamen als Arbeitgeber- bzw. Suchbegriff.",
           "Öffentliche Schnittstelle der Jobbörse ohne Anmeldung (dokumentiert unter jobsuche.api.bund.dev); die "
           "Kennung im Header ist öffentlich und steht unter Einstellungen → OSINT.",
           "https://jobsuche.api.bund.dev/", ("rest.arbeitsagentur.de",), "Unternehmen"),
    Source("openalex", "OpenAlex (wissenschaftliche Veröffentlichungen)", "OurResearch (gemeinnützig)",
           "Personenprüfung (KI-Ermittler): Autorenprofil mit Einrichtung, Fachgebieten und den neuesten Werken – etwa "
           "bei Beschäftigten von Hochschulen, Forschung und Behörden mit Fachveröffentlichungen.",
           "Den Namen der Person.",
           "Offener Katalog wissenschaftlicher Werke (CC0). Übernommen wird ein Profil nur, wenn die Einrichtung im "
           "Suchradius liegt bzw. kein Standort angegeben ist.",
           "https://docs.openalex.org/", ("api.openalex.org",), "Personen"),
    Source("windy", "Verkehrskameras: Windy Webcams", "Windy.com (Windyty SE, Prag)",
           "Werkzeug „Verkehrskameras“: öffentliche Webcams der Kategorie Verkehr weltweit rund um einen Ort – Name, "
           "Standort und das aktuelle Vorschaubild.",
           "Die Koordinate des gesuchten Orts mit dem Umkreis – sowie den Schlüssel Ihres Windy-Kontos (im Header).",
           "Offizielle Webcams-API mit eigenem, kostenlosem Schlüssel. Gezeigt werden nur Kameras, deren Betreiber "
           "sie bei Windy veröffentlicht haben. Ægis holt das Bild selbst ab; der Schlüssel verlässt den Server nicht.",
           "https://api.windy.com/webcams/docs", ("api.windy.com", "images-webcams.windy.com"), "Verkehrskameras",
           "windy_webcams_api_key"),
    Source("autobahn", "Verkehrskameras: Autobahn GmbH", "Die Autobahn GmbH des Bundes",
           "Werkzeug „Verkehrskameras“: Webcams an deutschen Autobahnen mit Standort und Bild. Seit März 2022 "
           "veröffentlicht die Autobahn GmbH keine Bilder mehr – erscheinen sie wieder, zeigt Ægis sie sofort.",
           "Nichts über den Ort – geladen wird die Liste aller Autobahnen und ihrer Kameras (eine Stunde "
           "zwischengespeichert).",
           "Offene Verkehrs-API des Bundes (dokumentiert unter autobahn.api.bund.dev), ohne Anmeldung.",
           "https://autobahn.api.bund.dev/", ("verkehr.autobahn.de",), "Verkehrskameras"),
    Source("tfl", "Verkehrskameras: TfL JamCams (London)", "Transport for London",
           "Werkzeug „Verkehrskameras“: rund 900 Verkehrskameras in London mit aktuellem Bild und kurzem Video.",
           "Nichts über den Ort – die Liste wird als Ganzes geladen (nur wenn das Gebiet in London liegt).",
           "Offene Daten von TfL (Unified API), ohne Anmeldung; Quelle wird genannt.",
           "https://api.tfl.gov.uk/", ("api.tfl.gov.uk", "s3-eu-west-1.amazonaws.com"), "Verkehrskameras"),
    Source("digitraffic", "Verkehrskameras: Fintraffic Digitraffic (Finnland)", "Fintraffic (finnische "
           "Verkehrsbehörde)",
           "Werkzeug „Verkehrskameras“: Straßenwetterkameras an finnischen Straßen mit aktuellem Bild.",
           "Nichts über den Ort – die Liste wird als Ganzes geladen (nur wenn das Gebiet in Finnland liegt).",
           "Offene Daten unter CC BY 4.0, ohne Anmeldung.",
           "https://www.digitraffic.fi/en/road-traffic/", ("tie.digitraffic.fi", "weathercam.digitraffic.fi"),
           "Verkehrskameras"),
    Source("hamburg_cams", "Verkehrskameras: Verkehrsleitzentrale Hamburg", "Freie und Hansestadt Hamburg, Behörde "
           "für Verkehr und Mobilitätswende",
           "Werkzeug „Verkehrskameras“: Standorte der Verkehrskameras der Hamburger Verkehrsleitzentrale. Die Stadt "
           "veröffentlicht nur den Standort, keine Bilder – Ægis zeigt die Punkte als „nur Standort“.",
           "Nichts über den Ort – die Liste wird als Ganzes geladen (nur wenn das Gebiet in Hamburg liegt).",
           "Offener Geodienst (WFS) unter Datenlizenz Deutschland – Namensnennung 2.0, ohne Anmeldung.",
           "https://geodienste.hamburg.de/wfs_verkehrskameras?Service=WFS&Request=GetCapabilities",
           ("geodienste.hamburg.de",), "Verkehrskameras"),
    Source("trafikverket", "Verkehrskameras: Trafikverket (Schweden)", "Trafikverket (schwedische Verkehrsbehörde)",
           "Werkzeug „Verkehrskameras“: rund 2.000 Straßen- und Verkehrsflusskameras in ganz Schweden mit aktuellem "
           "Bild.",
           "Nichts über den Ort – die Liste wird als Ganzes geladen (nur wenn das Gebiet in Schweden liegt). Dazu der Schlüssel Ihres Trafikverket-Kontos.",
           "Offene API von Trafikverket mit eigenem, kostenlosem Schlüssel.",
           "https://data.trafikverket.se/", ("api.trafikinfo.trafikverket.se",), "Verkehrskameras",
           "trafikverket_api_key"),
    Source("lta", "Verkehrskameras: LTA Singapur", "Land Transport Authority Singapur (über data.gov.sg)",
           "Werkzeug „Verkehrskameras“: Verkehrskameras an Singapurs Schnellstraßen, Bild jede Minute neu.",
           "Nichts über den Ort – die Liste wird als Ganzes geladen (nur wenn das Gebiet in Singapur liegt).",
           "Offene Daten der Regierung Singapurs (Singapore Open Data Licence), ohne Anmeldung.",
           "https://data.gov.sg/datasets/d_6cdb6b405b25aaaacbaf7689bcc6fae0/view",
           ("api.data.gov.sg", "images.data.gov.sg"), "Verkehrskameras"),
    Source("hk_td", "Verkehrskameras: Transport Department Hongkong", "Transport Department, Hongkong (data.gov.hk)",
           "Werkzeug „Verkehrskameras“: Verkehrskameras in ganz Hongkong mit aktuellem Bild.",
           "Nichts über den Ort – die Liste wird als Ganzes geladen (nur wenn das Gebiet in Hongkong liegt).",
           "Offene Daten der Regierung Hongkongs (DATA.GOV.HK), ohne Anmeldung.",
           "https://data.gov.hk/en-data/dataset/hk-td-tis_2-traffic-snapshot-images",
           ("static.data.gov.hk", "tdcctv.data.one.gov.hk"), "Verkehrskameras"),
    Source("caltrans", "Verkehrskameras: Caltrans (Kalifornien)", "California Department of Transportation",
           "Werkzeug „Verkehrskameras“: rund 3.000 Verkehrskameras an kalifornischen Highways mit aktuellem Bild.",
           "Nichts über den Ort – die Liste wird als Ganzes geladen (nur wenn das Gebiet in Kalifornien liegt).",
           "Offene Daten von Caltrans (CWWP2), ohne Anmeldung.",
           "https://cwwp2.dot.ca.gov/documentation/cctv/cctv.htm", ("cwwp2.dot.ca.gov",), "Verkehrskameras"),
    Source("nyc_dot", "Verkehrskameras: NYC DOT (New York City)", "New York City Department of Transportation",
           "Werkzeug „Verkehrskameras“: rund 900 Verkehrskameras der Stadt New York mit aktuellem Bild.",
           "Nichts über den Ort – die Liste wird als Ganzes geladen (nur wenn das Gebiet in New York City liegt).",
           "Öffentliche Kameraseite der Stadt New York (webcams.nyctmc.org), ohne Anmeldung.",
           "https://webcams.nyctmc.org/", ("webcams.nyctmc.org",), "Verkehrskameras"),
    Source("tfnsw", "Verkehrskameras: Transport for NSW (Sydney)", "Transport for New South Wales",
           "Werkzeug „Verkehrskameras“: Verkehrskameras in Sydney und New South Wales mit aktuellem Bild.",
           "Nichts über den Ort – die Liste wird als Ganzes geladen (nur wenn das Gebiet in New South Wales liegt). Dazu der Schlüssel Ihres Open-Data-Kontos.",
           "Offene Daten von Transport for NSW (CC BY 4.0) mit eigenem, kostenlosem Schlüssel.",
           "https://opendata.transport.nsw.gov.au/dataset/live-traffic-cameras",
           ("api.transport.nsw.gov.au", "webcams.transport.nsw.gov.au"), "Verkehrskameras", "tfnsw_api_key"),
    Source("sanctions_eu", "EU-Finanzsanktionsliste", "Europäische Kommission (FISMA)",
           "Konsolidierte Liste der Personen und Organisationen mit EU-Finanzsanktionen.",
           "Nichts – die Liste wird als Ganzes geladen, der Abgleich läuft lokal.",
           "Amtliche Veröffentlichung; Prüfpflicht nach den EU-Sanktionsverordnungen.",
           "https://data.europa.eu/data/datasets/consolidated-list-of-persons-groups-and-entities-subject-to-eu-financial-sanctions",
           ("webgate.ec.europa.eu",), "Sanktionen"),
    Source("sanctions_un", "UN-Sanktionsliste", "Sicherheitsrat der Vereinten Nationen",
           "Konsolidierte Sanktionsliste des UN-Sicherheitsrats.",
           "Nichts – die Liste wird als Ganzes geladen, der Abgleich läuft lokal.",
           "Amtliche Veröffentlichung.",
           "https://main.un.org/securitycouncil/en/content/un-sc-consolidated-list",
           ("scsanctions.un.org",), "Sanktionen"),
    Source("sanctions_ofac", "OFAC-SDN-Liste (USA)", "US-Finanzministerium (OFAC)",
           "Specially Designated Nationals – wichtig bei Geschäften mit US-Bezug.",
           "Nichts – die Liste wird als Ganzes geladen, der Abgleich läuft lokal.",
           "Amtliche Veröffentlichung (gemeinfrei).",
           "https://ofac.treasury.gov/specially-designated-nationals-and-blocked-persons-list-sdn-human-readable-lists",
           ("www.treasury.gov", "sanctionslistservice.ofac.treas.gov"), "Sanktionen"),
)

SOURCES_BY_ID = {source.id: source for source in SOURCES}
SANCTION_SOURCES = ("sanctions_eu", "sanctions_un", "sanctions_ofac")


def source_out(source: Source, enabled: bool, key_set: bool = True) -> dict:
    return {"id": source.id, "name": source.name, "provider": source.provider, "purpose": source.purpose,
            "sends": source.sends, "basis": source.basis, "url": source.url, "group": source.group,
            "enabled": enabled and key_set, "switched_on": enabled, "needs_key": bool(source.key_setting),
            "key_set": key_set}
