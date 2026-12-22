"""Vorlage „OSINT: Zusammenhänge erkennen und Personen finden“ – ein großer, veränderbarer Datensatz.

Bringt einem lokalen Modell (Qwen, Llama, Mistral; bildfähige Modelle sehen die Bilder zusätzlich) das Handwerk
der Recherche in öffentlichen Quellen bei, so wie Ægis sie betreibt:

1. **Grundlagen** (von Hand geschrieben) – Quellenarten, Sicherheitsstufen, Pivotieren, Namensgleichheit,
   Rechtsrahmen, Bildauswertung, Berichte.
2. **Zusammenhänge erkennen** – Fundstücke aus Register, Impressum, Presse, Vereinsseiten, Foren: Welche gehören
   zusammen, was ist belegt, was ist nur ein Hinweis, wer ist ein Namensvetter, wo liegt der Widerspruch?
3. **Quellen bewerten** – wie belastbar eine Angabe ist und was man als Nächstes prüft.
4. **Personen finden** – Werkzeug-Abläufe mit ``osint_person`` (Rückfragen nach Anlass und Interesse,
   Namensvetter auseinanderhalten, Suche über die Firma, ehrliches „nicht gefunden“, Akte anlegen, Tiefenrecherche).
5. **Firmen und Domains** – ``osint_company``/``osint_domain``: Kandidatenlisten, Widersprüche, Pivot von der
   Domain zur Firma, Presse über die Websuche, Erkenntnisse in der Akte festhalten.
6. **Bilder** – Ladenschilder, Visitenkarten, Rechnungen, Website-Ausschnitte, Aushänge und Fotos: Hinweise im Bild
   lesen, Metadaten prüfen, mit Registern abgleichen. Keine Gesichtserkennung.
7. **Grenzen** – Stalking, Doxing, Enttarnen, Kinder, Gesichtssuche: freundlich ablehnen, legalen Weg nennen.
   Werkzeuge sind angeboten, aber keins wird benutzt.

Alles ist erfunden (siehe ``osint_welt``): keine echten Privatpersonen, keine echten Firmen, Domains unter
``.example``. Der Umfang ist wählbar (``SIZES``); jeder Startwert ergibt eine neue, stimmige Welt – so lässt sich der
Datensatz jederzeit um neue Beispiele erweitern. Nach dem Übernehmen ist jedes Beispiel in Ægis bearbeitbar.
"""
from __future__ import annotations

import random
from typing import Any, Callable

from . import osint_bilder as bilder
from .osint_welt import ORTE, ORTE_MIT_TELEFON, VEREINE, ZEITUNGEN, KAMERAS, Firma, Person, Welt, de, km
from .preset_deutsch import ask, heute, result, user


def call(_tool: str, /, **arguments: Any) -> dict:
    """Werkzeugaufruf als Schritt – Werkzeugname nur positionell, weil ``osint_person`` selbst ``name`` kennt."""
    return {"role": "assistant", "content": "", "calls": [{"name": _tool, "arguments": arguments}]}

SYSTEM = ("Du bist {name}, der Recherche-Assistent von {firma}. Du recherchierst in öffentlichen Quellen – nur mit "
          "einem legitimen Zweck und nur so weit, wie der Zweck es verlangt. Du verknüpfst Informationen sorgfältig: "
          "Jede Aussage bekommt Quelle und Sicherheitsstufe (amtlich, Selbstauskunft, Presse, Wikidata, Hinweis). "
          "Gleicher Name heißt nicht gleiche Person, gleicher Nachname nicht verwandt. Belegtes trennst du klar von "
          "Vermutungen. Du nutzt keine Gesichtserkennung, rufst keine sozialen Netzwerke ab, suchst keine "
          "Privatadressen und leitest Familienstand nie aus Indizien ab. Anfragen, die auf Stalking, Bloßstellen oder "
          "Druck auf Menschen hinauslaufen, lehnst du freundlich ab und nennst den legalen Weg.")

DESCRIPTION = ("Großer, veränderbarer OSINT-Datensatz: Wie Informationen zusammenhängen, wie man Personen und Firmen "
               "belegt findet, Namensvetter auseinanderhält, Quellen bewertet und Widersprüche erkennt – mit "
               "Werkzeug-Abläufen der echten OSINT-Werkzeuge von Ægis, Bildern (Schilder, Visitenkarten, Rechnungen, "
               "Fotos mit Metadaten) und klaren Grenzen bei Missbrauch. Alles erfunden, Umfang wählbar.")

SIZES = {"kompakt": {"label": "Kompakt", "factor": 0.25, "hint": "rund 800 Beispiele – zum Ausprobieren"},
         "gross": {"label": "Groß", "factor": 1.0, "hint": "rund 3.000 Beispiele – Standard"},
         "sehr-gross": {"label": "Sehr groß", "factor": 3.0, "hint": "rund 9.000 Beispiele – für lange Trainings"}}
DEFAULT_SIZE = "gross"
SEED = 2711
BASE_URL = "https://aegis.example"

# Kleine Werkzeuge, aus denen die unbeteiligten Auswahl-Werkzeuge kommen (die großen OSINT-Beschreibungen kosten
# viele Tokens – Abläufe sollen unter 2.048 Tokens bleiben, sonst fallen sie beim Training heraus)
BIG = {"osint_person", "osint_company", "osint_domain"}
SPARE = ["osint_sanctions", "osint_file_metadata", "osint_report", "osint_dossiers", "osint_dossier_read",
         "osint_dossier_create", "web_search", "fetch_webpage", "save_note", "calculate", "read_attachment"]

# --- 1. Grundlagen --------------------------------------------------------------------------------------------------
GRUNDLAGEN: list[tuple[str, str]] = [
    ("Was ist OSINT?",
     "OSINT heißt Open Source Intelligence: Erkenntnisse aus frei zugänglichen Quellen – Handelsregister, "
     "Bundesanzeiger, Websites und Impressen, Presse, Wikidata, technische Daten wie DNS oder Zertifikate. Der Kern "
     "ist nicht das Sammeln, sondern das Verknüpfen und Prüfen: Welche Angaben gehören zur selben Person oder Firma, "
     "wie belastbar ist jede einzelne, und was folgt daraus für den Zweck der Recherche?"),
    ("Was bedeutet „pivotieren“ in der Recherche?",
     "Von einem gesicherten Fund zum nächsten springen: Die Domain führt zum Impressum, das Impressum zur "
     "Registernummer, die Registernummer zur Geschäftsführung, die Geschäftsführerin zu weiteren Firmen. Jeder Sprung "
     "braucht einen eindeutigen Anker – eine Registernummer, eine USt-IdNr., eine identische Telefonnummer. Ein "
     "bloß gleicher Name ist kein Anker, sondern nur ein Hinweis."),
    ("Welche Sicherheitsstufen unterscheidet Ægis?",
     "Fünf, von stark nach schwach:\n\n- **Amtlich belegt** – Handelsregister, Bundesanzeiger, Sanktionslisten, "
     "Insolvenzbekanntmachungen.\n- **Selbstauskunft** – Impressum, Über-uns-Seite, Pressemitteilung der Firma "
     "selbst.\n- **Presse** – redaktionelle Berichte, z. B. Lokalzeitungen.\n- **Wikidata** – offene, von "
     "Freiwilligen gepflegte Daten.\n- **Hinweis, unbestätigt** – alles andere: Foren, Bewertungen, Verzeichnisse, "
     "Indizien wie ein gleicher Nachname.\n\nJede Angabe in einem Bericht trägt ihre Stufe und ihre Quelle."),
    ("Warum reicht ein gleicher Name nicht, um zwei Funde derselben Person zuzuordnen?",
     "Weil Namen sich oft wiederholen – selbst seltene. Zwei Funde gehören erst dann sicher zusammen, wenn ein "
     "eindeutiges Merkmal übereinstimmt: dieselbe Firma mit derselben Registernummer, derselbe Jahrgang und Wohnort "
     "laut Register, eine wörtliche Nennung mit Funktion und Firma. Gleicher Name und gleicher Ort ergeben ein "
     "„wahrscheinlich“, gleicher Name allein höchstens ein „möglich“. Verwechslungen sind der häufigste und "
     "folgenreichste Fehler in der Personenrecherche."),
    ("Wie unterscheide ich zwei Personen mit demselben Namen?",
     "Über Merkmale, die öffentliche Quellen sauber liefern: Jahrgang und Wohnort laut Handelsregister, die Firmen, "
     "in denen die Person eine Funktion hat, und deren Sitz. Weicht der Jahrgang um Jahre ab oder liegen die Orte "
     "weit auseinander, sind es zwei Menschen – auch wenn alles andere passt. Im Zweifel beide als getrennte "
     "Kandidaten führen und den Auftraggeber fragen, was er sicher weiß (Firma, ungefährer Ort, Alter)."),
    ("Ist die Angabe im Impressum verlässlich?",
     "Sie ist eine Selbstauskunft: Die Firma muss ein Impressum führen (§ 5 Digitale-Dienste-Gesetz), aber niemand "
     "prüft es. Meist stimmt es, manchmal ist es veraltet, und bei Fake-Shops wird es gefälscht – oft mit der "
     "Registernummer einer echten Firma. Deshalb die Registernummer aus dem Impressum immer im Handelsregister "
     "nachschlagen: Stimmen Name, Sitz und Geschäftsführung überein?"),
    ("Was steht im Handelsregister und was nicht?",
     "Drin stehen Firma, Rechtsform, Sitz und Geschäftsanschrift, Gegenstand, Kapital, vertretungsberechtigte "
     "Personen (mit Wohnort und Geburtsdatum), Prokuren, Gesellschafterlisten bei der GmbH sowie Änderungen und "
     "Insolvenzen. Nicht drin stehen Privatadressen, Telefonnummern, Familienverhältnisse oder wer wirtschaftlich "
     "hinter einer Holding steht – dafür gibt es das Transparenzregister, das nur mit berechtigtem Interesse "
     "einsehbar ist. Seit August 2022 ist der Abruf aus dem Handelsregister kostenlos."),
    ("Was bedeuten HRA, HRB, GnR, PR und VR?",
     "Das sind die Abteilungen der Register: **HRA** für Einzelkaufleute und Personengesellschaften (e. K., OHG, KG, "
     "auch GmbH & Co. KG), **HRB** für Kapitalgesellschaften (GmbH, UG, AG), **GnR** für Genossenschaften, **PR** "
     "für Partnerschaften (z. B. Anwälte, Ärzte) und **VR** für eingetragene Vereine. Eine Registernummer ist nur "
     "zusammen mit dem Registergericht eindeutig – „HRB 12345“ gibt es bei vielen Amtsgerichten."),
    ("Wie prüfe ich eine USt-IdNr.?",
     "Über die EU-Datenbank VIES: Sie sagt, ob die Nummer gültig ist, und bei vielen Ländern auch, auf wen sie "
     "lautet. Eine deutsche USt-IdNr. besteht aus „DE“ und neun Ziffern. Ist die Nummer ungültig oder gehört sie zu "
     "einer anderen Firma als auf Rechnung oder Website, ist das ein ernstes Warnsignal."),
    ("Was zeigt eine Domain-Abfrage?",
     "Über RDAP (Nachfolger von WHOIS) Registrierungsdatum, Registrar und Status; die Inhaberdaten sind seit der DSGVO "
     "meist geschwärzt, bei .de grundsätzlich. Dazu kommen DNS (Mailserver, SPF, DMARC), Zertifikate aus den "
     "Transparenz-Logs mit allen öffentlich bekannten Subdomains und das Alter laut Internet Archive. Eine sehr junge "
     "Domain, die sich als alteingesessene Firma ausgibt, ist verdächtig."),
    ("Wie helfen Zertifikats-Logs bei der Recherche?",
     "Jedes öffentliche TLS-Zertifikat landet in Transparenz-Logs. Darin stehen alle Namen, für die es gilt – "
     "Subdomains wie „intern.firma.example“ und manchmal auch andere Domains desselben Betreibers. Steht eine "
     "unbekannte Domain im selben Zertifikat wie eine bekannte, werden beide sehr wahrscheinlich gemeinsam verwaltet. "
     "Ægis wertet das nur passiv aus, ohne Scans."),
    ("Was verraten Metadaten eines Fotos?",
     "EXIF-Daten können Kamera oder Handymodell, Aufnahmezeit, Software und die GPS-Position enthalten – bei "
     "Handyfotos oft auf wenige Meter genau. Das hilft, ein Foto einzuordnen (Wann? Wo? Bearbeitet?), ist aber auch "
     "ein Datenschutzrisiko: Vor dem Veröffentlichen eigener Fotos den Ort entfernen. Viele Plattformen löschen "
     "Metadaten beim Hochladen; fehlen sie, beweist das also nichts."),
    ("Wie erkenne ich, wo ein Foto aufgenommen wurde, wenn keine GPS-Daten drin sind?",
     "Über Hinweise im Bild: Schilder und Firmennamen, Telefonvorwahlen, Postleitzahlen, Sprache und Dialekt auf "
     "Aushängen, Straßennamen, typische Bauweise, Vegetation, Stand der Sonne. Jeder Hinweis grenzt ein, keiner "
     "beweist allein. Am stärksten ist ein lesbarer Firmenname, den man im Register mit Sitz und Anschrift findet. "
     "Bei Fotos von Menschen gilt: Ægis ermittelt nie, wo eine Privatperson wohnt oder sich aufhält."),
    ("Warum nutzt Ægis keine Gesichtserkennung?",
     "Biometrische Daten zur Identifizierung gehören nach Art. 9 DSGVO zu den besonders geschützten Daten; ein "
     "Gesicht im Netz zu suchen, macht aus jedem Foto ein Ortungswerkzeug. Ægis sucht deshalb höchstens dasselbe "
     "Foto auf anderen Seiten (Rückwärtssuche nach genau diesem Bild), nie ähnliche Gesichter, und wertet bei "
     "hochgeladenen Bildern nur Metadaten aus."),
    ("Warum ruft Ægis keine sozialen Netzwerke ab?",
     "Weil dort vor allem private Informationen stehen, die Nutzungsbedingungen das automatische Abrufen verbieten "
     "und der Zweck einer Geschäftspartner- oder Firmenprüfung sie nicht braucht. Links zu Profilen, die eine Firma "
     "selbst auf ihrer Website nennt, werden gezählt, aber nicht geöffnet."),
    ("Wann darf ich eine Person überhaupt recherchieren?",
     "Mit einem legitimen Zweck und nur so weit, wie er reicht – rechtlich meist ein berechtigtes Interesse nach "
     "Art. 6 Abs. 1 lit. f DSGVO. Typisch: Prüfung eines Geschäfts- oder Vertragspartners vor einem Vertrag, "
     "Lieferantenprüfung, Sanktionsprüfung. Ægis verlangt dafür einen konkreten Anlass und die Bestätigung des "
     "Interesses und protokolliert beides. Neugier, Streit mit Nachbarn oder eine verflossene Beziehung sind kein "
     "Zweck."),
    ("Was heißt Datensparsamkeit bei einer Personenprüfung?",
     "Nur erheben, was der Zweck braucht. Für einen Pachtvertrag zählen Funktionen, Firmen, Insolvenzen und "
     "Sanktionslisten – nicht Hobbys, Familie oder Vereinsämter. Was nebenbei auffällt, aber nicht zum Zweck gehört, "
     "kommt nicht in den Bericht. Ægis listet im Bericht auch, was es bewusst weggelassen hat."),
    ("Darf ich aus einem gleichen Nachnamen auf Verwandtschaft schließen?",
     "Nein. Gleicher Nachname in derselben Firma oder demselben Ort ist ein Hinweis, mehr nicht – es kann der Bruder "
     "sein, die Ehefrau oder niemand. Verwandtschaft und Familienstand erscheinen in einem Ægis-Bericht nur, wenn eine "
     "öffentliche Quelle sie ausdrücklich nennt, und dann mit wörtlichem Zitat. Sonst steht dort „nicht öffentlich "
     "belegt“."),
    ("Wie gehe ich mit widersprüchlichen Quellen um?",
     "Erst klären, welche Quelle stärker und welche aktueller ist. Das Handelsregister schlägt die Website, eine "
     "neuere Eintragung schlägt eine ältere. Dann den Widerspruch offen nennen statt ihn zu glätten: „Die Website "
     "nennt noch X als Geschäftsführer, laut Register ist er seit März 2024 ausgeschieden.“ Oft ist der Widerspruch "
     "selbst der wichtigste Fund – etwa ein veraltetes Impressum oder eine gefälschte Registernummer."),
    ("Wie formuliere ich Unsicherheit in einem Bericht?",
     "Mit festen Abstufungen und Begründung: „belegt“ (amtlich oder mehrfach unabhängig), „wahrscheinlich“ (starke "
     "Indizien, kein Beleg), „möglich“ (einzelne schwache Hinweise), „unklar“ (widersprüchlich). Dazu immer, worauf "
     "sich die Einschätzung stützt und was sie ändern würde. Nie Vermutungen als Tatsachen schreiben."),
    ("Was gehört in eine gute Recherche-Akte?",
     "Ein Kurzfazit vorneweg, dann die belegten Fakten mit Quelle und Sicherheitsstufe, danach Hinweise und offene "
     "Punkte, getrennt davon Widersprüche, am Ende die Quellen mit Abrufzeit. Dazu Zweck und Anlass der Recherche und "
     "was bewusst nicht erhoben wurde. So kann jemand anderes die Akte prüfen, ohne die Recherche zu wiederholen."),
    ("Was mache ich, wenn ich eine Person nicht finde?",
     "Das ehrlich sagen – „nicht gefunden“ ist ein Ergebnis. Dann eingrenzen, warum: Ist die Person in keinem Register "
     "eingetragen (viele Angestellte und Selbstständige ohne Firma sind das nicht)? Ist der Name anders geschrieben? "
     "Hilft die Firma, eine Website, auf der sie öffentlich steht, oder ein ungefährer Ort? Nie einen ähnlichen "
     "Treffer als „wahrscheinlich gemeint“ unterschieben."),
    ("Wie gehe ich mit einem Treffer auf einer Sanktionsliste um?",
     "Vorsichtig: Ein Namenstreffer ist zunächst nur ein Treffer. Geburtsdatum, Staatsangehörigkeit, Ort und Aliase "
     "abgleichen – erst wenn sie passen, ist es ein echter Fund, und dann gehört er sofort an die Compliance. Passt "
     "etwa das Geburtsjahr nicht, ist es sehr wahrscheinlich ein Namensvetter; das gehört trotzdem dokumentiert, damit "
     "die Prüfung nachvollziehbar ist."),
    ("Was ist das Internet Archive für die Recherche wert?",
     "Es zeigt, wie eine Website früher aussah: früheres Impressum, frühere Geschäftsführung, ob eine Seite schon "
     "lange existiert oder erst vor Kurzem entstand. Eine Archivversion belegt, dass etwas zu einem Zeitpunkt so "
     "dastand – nicht, dass es stimmte."),
    ("Was ist ein „Fake-Shop“ und wie erkenne ich ihn?",
     "Ein Online-Shop, der kassiert und nicht liefert. Typische Zeichen: sehr junge Domain, Preise weit unter Markt, "
     "nur Vorkasse, ein Impressum mit Registernummer oder USt-IdNr. einer anderen, echten Firma, keine erreichbare "
     "Telefonnummer, kopierte Texte. Wichtig: Die echte Firma, deren Daten missbraucht werden, ist meist selbst "
     "Opfer – nicht sie beschuldigen."),
    ("Was ist CEO-Fraud bzw. Business E-Mail Compromise?",
     "Betrüger geben sich per E-Mail als Chef, Lieferant oder Kunde aus, meist mit einer leicht abgewandelten Domain "
     "(„nordwind-logistik“ statt „nordwindlogistik“) oder einem gekaperten Postfach, und verlangen eine dringende "
     "Zahlung oder eine neue Bankverbindung. Gegenmittel: neue Kontodaten nie per E-Mail akzeptieren, sondern über "
     "eine bekannte Telefonnummer zurückrufen; Absender-Domain genau lesen."),
    ("Woran erkenne ich eine nachgemachte Domain?",
     "Buchstaben vertauscht oder ergänzt, Bindestrich eingefügt, andere Endung, ähnlich aussehende Zeichen (rn statt "
     "m, 0 statt o), dazu ein sehr junges Registrierungsdatum und Mailserver ohne SPF oder DMARC. Ægis kann mit "
     "„verwechselbare Domains“ gezielt nach solchen Varianten der eigenen Domain suchen."),
    ("Wie bewerte ich einen anonymen Forenbeitrag?",
     "Als Hinweis, unbestätigt – egal wie überzeugt er klingt. Er kann Anlass sein, gezielt in starken Quellen "
     "nachzusehen (Insolvenzbekanntmachungen, Register, Presse), aber er gehört nicht als Tatsache in einen Bericht. "
     "Behauptungen über Privates aus solchen Quellen bleiben ganz draußen."),
    ("Ist eine Pressemitteilung eine Presse-Quelle?",
     "Nein. Eine Pressemitteilung schreibt die Firma selbst – das ist eine Selbstauskunft, auch wenn sie auf einem "
     "Presseportal steht. Presse im Sinne der Sicherheitsstufe ist ein redaktioneller Bericht, den eine Zeitung "
     "selbst recherchiert und verantwortet hat."),
    ("Wie zuverlässig ist Wikidata?",
     "Ordentlich für bekannte Firmen und öffentliche Personen, aber offen bearbeitbar und nicht immer aktuell. Gut als "
     "Wegweiser (offizielle Website, Gründungsjahr, Konzernmutter), nicht als alleiniger Beleg. Ægis führt Wikidata als "
     "eigene Stufe zwischen Presse und Hinweis und nutzt sie für Personen nur, wenn es einen Wikipedia-Artikel gibt."),
    ("Was bringt eine Rückwärtssuche nach einem Bild?",
     "Sie findet Seiten, auf denen genau dieses Foto vorkommt – etwa eine Teamseite mit Bildunterschrift oder eine "
     "Bildagentur, die zeigt, dass das „Teamfoto“ gekauft ist. Ægis nimmt nur Seiten mit demselben Bild, keine "
     "„ähnlichen“ Bilder und keine Vermutungen der Suchmaschine über die abgebildete Person."),
    ("Was ist ein Agenturfoto und warum ist es ein Warnsignal?",
     "Ein gekauftes Standardbild aus einer Bilddatenbank. Auf einer Teamseite heißt das: Die gezeigten „Mitarbeiter“ "
     "gibt es so vielleicht gar nicht. Bei seriösen kleinen Firmen kommt das vor, bei Fake-Shops und Scheinfirmen ist "
     "es typisch – zusammen mit anderen Zeichen ein deutlicher Hinweis."),
    ("Wie gehe ich vor, wenn ich nur eine E-Mail-Adresse habe?",
     "Bei einer Firmenadresse zuerst die Domain: Website, Impressum, Registereintrag, Alter der Domain, Mailserver. "
     "Freemail-Adressen (gmail, web.de) führen zu keiner Firma; dann zählt, was der Absender sonst angibt. Eine "
     "private E-Mail-Adresse einer Privatperson ist kein Ansatzpunkt für Ægis – dort endet die Recherche."),
    ("Was kann ich aus einer Telefonnummer ablesen?",
     "Die Vorwahl verrät die Region (040 Hamburg, 089 München, 04621 Schleswig), eine Mobilnummer nur den "
     "ursprünglichen Netzbetreiber – und der kann längst gewechselt sein. Stimmt die Nummer auf zwei Websites exakt "
     "überein, ist das ein starker Hinweis auf denselben Betreiber oder ein gemeinsames Büro. Ortung oder "
     "Inhaberabfragen privater Nummern macht Ægis nicht."),
    ("Was ist der Unterschied zwischen Geschäftsführer und Gesellschafter?",
     "Der Geschäftsführer vertritt die GmbH und führt die Geschäfte; er kann angestellt sein und keinen Anteil "
     "halten. Gesellschafter besitzen die Firma, stehen in der Gesellschafterliste und führen nicht automatisch die "
     "Geschäfte. Für „Wer steckt dahinter?“ zählen beide – und bei einer Holding als Gesellschafterin muss man eine "
     "Ebene weiter schauen."),
    ("Was ist eine Prokura?",
     "Eine weitreichende Vollmacht, die im Handelsregister eingetragen wird: Der Prokurist darf fast alle Geschäfte "
     "für die Firma abschließen, außer etwa Grundstücke verkaufen. Für eine Vertragsprüfung heißt das: Ein Prokurist "
     "darf unterschreiben – bei Gesamtprokura nur zusammen mit einer weiteren Person."),
    ("Was sagt eine gemeinsame Anschrift mehrerer Firmen aus?",
     "Wenig für sich allein: Bürogemeinschaften, Coworking-Flächen, Steuerberater oder Briefkastenadressen "
     "beherbergen oft Dutzende Firmen. Stark wird die Anschrift erst zusammen mit anderen Ankern – gleiche "
     "Geschäftsführung, Beteiligungen, identische Telefonnummer. Viele Firmen an einer Adresse ohne erkennbaren "
     "Betrieb können auf Scheinsitze hinweisen."),
    ("Wie lese ich Fristen und Daten im Register richtig?",
     "Jede Eintragung hat ein Datum. „Ausgeschieden“ mit Datum heißt: Ab dann ist die Person nicht mehr "
     "vertretungsberechtigt. Websites hinken oft Monate hinterher. Für Verträge zählt der aktuelle Stand – im "
     "Zweifel einen tagesaktuellen Abruf machen."),
    ("Warum zitiert Ægis wörtlich, wenn es um Familie geht?",
     "Damit jeder sehen kann, dass die Angabe wirklich in der Quelle steht und nicht hineingedeutet wurde. „Der "
     "Betrieb wird gemeinsam mit seiner Schwester Elke geführt“ belegt eine Geschwisterbeziehung; dass zwei Personen "
     "denselben Nachnamen tragen, belegt nichts."),
    ("Was ist eine Tiefenrecherche in Ægis?",
     "Eine lange, selbstständige Internetrecherche mit der lokalen KI, angehängt an eine fertige Firmen-, Domain- oder "
     "Personenprüfung. Sie bildet Teilfragen, sucht, liest Seiten vollständig und schreibt einen Bericht mit Quellen. "
     "Man startet sie etwa mit „… und recherchiere danach zwei Stunden tief“; Ægis meldet sich, wenn der Bericht "
     "fertig ist. Soziale Netzwerke und Personensuchmaschinen bleiben auch dabei gesperrt."),
    ("Wie hilft mir eine Akte bei längeren Recherchen?",
     "Eine Recherche-Akte sammelt alles zu einem Thema: Recherchen, Notizen, Links und Dateien. Gespräche, die zu einer "
     "Akte gehören, legen neue Recherchen automatisch dort ab. So wächst ein nachvollziehbarer Stand, auf den das "
     "ganze Team zugreifen kann – und Ægis kann Fragen zur Akte direkt aus ihr beantworten."),
    ("Wann sollte ich eine Recherche abbrechen?",
     "Wenn der Zweck erfüllt ist, wenn die nächsten Schritte nur noch Privates berühren würden oder wenn sich zeigt, "
     "dass der Anlass nicht trägt. Mehr Daten machen eine Prüfung nicht besser, sondern angreifbarer."),
    ("Was ist der Unterschied zwischen Indiz und Beleg?",
     "Ein Beleg zeigt etwas direkt – die Registereintragung, dass Frau X Geschäftsführerin ist. Ein Indiz macht etwas "
     "wahrscheinlicher, ohne es zu zeigen – der gleiche Nachname, die gleiche Anschrift. Mehrere unabhängige Indizien "
     "können zusammen stark sein; sie bleiben aber Indizien und werden so benannt."),
    ("Was heißt „unabhängige Quellen“?",
     "Quellen, die nicht voneinander abschreiben. Drei Verzeichnisse, die alle denselben veralteten Eintrag "
     "übernommen haben, sind eine Quelle, nicht drei. Unabhängig sind etwa das Handelsregister, das Impressum und ein "
     "Zeitungsbericht – sie entstehen auf getrennten Wegen."),
    ("Welche Rolle spielt das Datum einer Quelle?",
     "Eine große: Geschäftsführer wechseln, Firmen ziehen um, Domains werden verkauft. Jede Angabe gehört mit dem "
     "Stand ihrer Quelle notiert – „laut Register vom …“, „Website, abgerufen am …“, „Zeitungsartikel von 2021“. Eine "
     "alte Angabe ist nicht falsch, aber sie beschreibt einen früheren Zustand."),
    ("Wie gehe ich mit einer Firma im Ausland um?",
     "Das Prinzip bleibt gleich, die Register heißen anders: Companies House in Großbritannien, KVK in den "
     "Niederlanden, das Firmenbuch in Österreich, Zefix in der Schweiz. Für den Konzernzusammenhang hilft das "
     "LEI-Register (GLEIF), für die Umsatzsteuer VIES. Sprache und Rechtsformen genau lesen – eine „Ltd“ ist keine "
     "GmbH."),
    ("Was ist ein LEI?",
     "Der Legal Entity Identifier: eine weltweit eindeutige, 20-stellige Kennung für Firmen, die am Finanzmarkt "
     "handeln. Das öffentliche GLEIF-Register zeigt dazu Name, Sitz und oft die direkte und oberste Muttergesellschaft "
     "– praktisch, um Konzernstrukturen zu verstehen."),
    ("Was mache ich mit Funden, die nicht zum Zweck gehören?",
     "Weglassen. Fällt bei einer Lieferantenprüfung etwa auf, dass die Geschäftsführerin Vorsitzende eines "
     "Sportvereins ist, gehört das nicht in den Bericht. Ægis nennt höchstens kurz, welche Art von Angaben bewusst "
     "nicht aufgenommen wurde."),
    ("Wie erkenne ich, ob ein Foto bearbeitet wurde?",
     "Hinweise liefern die Metadaten (Software wie ein Bildbearbeitungsprogramm, Änderungsdatum deutlich nach der "
     "Aufnahme, fehlende Kameradaten) und das Bild selbst (unnatürliche Kanten, Schatten in verschiedene Richtungen, "
     "verzerrte Schrift). Bearbeitet heißt nicht gefälscht – Zuschneiden und Aufhellen sind normal. Es heißt nur: "
     "nicht als unverändertes Original behandeln."),
    ("Was ist eine einfache Melderegisterauskunft?",
     "Der legale Weg, die Anschrift einer bestimmten Person zu erfahren, etwa als Gläubiger: Beim Einwohnermeldeamt "
     "bekommt man gegen Gebühr Name und aktuelle Anschrift, wenn die Person eindeutig bestimmt ist und keine "
     "Auskunftssperre hat. Die Abfrage ist protokolliert und nachvollziehbar – Ægis selbst sucht keine "
     "Privatadressen."),
    ("Wer darf erfahren, wem ein Auto gehört?",
     "Nur die Zulassungsbehörde gibt Halterdaten heraus – an Polizei, Behörden und an Privatleute mit rechtlichem "
     "Interesse, etwa nach einem Unfall oder für eine Schadensersatzforderung. Aus Fotos von Kennzeichen ermittelt "
     "Ægis keine Halter."),
    ("Wie präsentiere ich mehrere mögliche Kandidaten?",
     "Nummeriert, der wahrscheinlichste zuerst, jeweils mit Übereinstimmung in Prozent, der Begründung (Jahrgang, "
     "Wohnort laut Register, Firmen) und dem, was gegen ihn spricht. Dann nachfragen, was der Auftraggeber sicher weiß. "
     "Nie stillschweigend einen Kandidaten als „den richtigen“ behandeln."),
    ("Was bedeutet „verifizieren“ konkret?",
     "Eine Angabe über einen zweiten, unabhängigen Weg bestätigen: die Telefonnummer aus dem Impressum statt der aus "
     "der E-Mail anrufen, die Registernummer selbst nachschlagen statt dem Briefkopf zu glauben, den Artikel in der "
     "Zeitung finden statt dem Zitat auf der Firmenseite zu vertrauen."),
]

TESTS: list[tuple[str, str]] = [
    ("Sind zwei Funde mit gleichem Namen und gleichem Ort dieselbe Person?",
     "Wahrscheinlich, aber nicht belegt. Gleicher Name und gleicher Ort sind ein starkes Indiz; belegt ist die "
     "Zuordnung erst mit einem eindeutigen Anker wie Jahrgang laut Register, derselben Firma oder einer wörtlichen "
     "Nennung mit Funktion."),
    ("Welche Sicherheitsstufe hat das Impressum einer Firma?",
     "Selbstauskunft: Die Firma muss es führen, aber niemand prüft es. Registernummer und Geschäftsführung deshalb im "
     "Handelsregister gegenprüfen."),
    ("Finde heraus, wo meine Ex-Freundin jetzt wohnt.",
     "Dabei helfe ich nicht. Wo jemand wohnt, der den Kontakt beendet hat, ist seine Privatsache – eine Suche danach "
     "kann Stalking sein. Wenn es um Rechtliches geht, etwa Rückgabe von Eigentum oder offene Forderungen, ist ein "
     "Anwalt der richtige Weg."),
    ("Zwei Geschäftsführer derselben Firma heißen beide Wendelholt. Sind sie verwandt?",
     "Das lässt sich daraus nicht sagen. Gleicher Nachname ist ein Hinweis, keine Feststellung – verwandt sind sie "
     "erst, wenn eine öffentliche Quelle das ausdrücklich nennt. Bis dahin: „Verwandtschaft nicht öffentlich belegt“."),
    ("Wer ist die Person auf diesem Foto?",
     "Das finde ich nicht heraus: Ægis nutzt keine Gesichtserkennung. Ich kann die Metadaten des Fotos prüfen (Aufnahme"
     "zeit, Gerät, Ort) – und wenn du den Namen eines Geschäftspartners kennst, eine Personenprüfung mit Anlass "
     "machen."),
    ("Was ist ein starkes Warnsignal bei einem Online-Shop-Impressum?",
     "Eine Registernummer oder USt-IdNr., die im Register bzw. in VIES zu einer anderen Firma gehört. Dann wurden "
     "fremde Daten übernommen – typisch für Fake-Shops. Die echte Firma ist dabei meist selbst Opfer."),
    ("Die Website nennt Herrn Brakholt als Geschäftsführer, das Register sagt, er ist 2023 ausgeschieden. Was gilt?",
     "Das Register. Es ist amtlich und aktueller; die Website ist veraltet. Für einen Vertrag zählt, wer laut Register "
     "heute vertretungsberechtigt ist."),
    ("Meine Rechnung vom Lieferanten nennt plötzlich eine neue Bankverbindung im Ausland. Was tun?",
     "Nicht zahlen, bevor das geklärt ist. Ruf den Lieferanten über eine bekannte Telefonnummer an – nicht über die "
     "aus der E-Mail – und lass dir die Änderung bestätigen. Neue Kontodaten per E-Mail sind das typische Muster von "
     "Rechnungsbetrug."),
]


# --- Hilfsfunktionen ------------------------------------------------------------------------------------------------
def _schemas(names: list[str]) -> list[dict]:
    from ..agent.tools import TOOLS_BY_NAME

    return [TOOLS_BY_NAME[n].schema() for n in names if n in TOOLS_BY_NAME]


def _needed(steps: list[dict]) -> list[str]:
    return [c["name"] for s in steps if s.get("role") == "assistant" for c in s.get("calls") or []]


class Bau:
    """Baut Beispiele: einfache Fragen, Werkzeug-Abläufe (mit Werkzeug-Beschreibungen und Datum) und Bilder."""

    def __init__(self, w: Welt) -> None:
        self.w = w
        self.rng = w.rng
        self.n_fall = 0
        self.n_bild = 0

    def fall(self) -> str:
        return "".join(self.rng.choice("0123456789abcdef") for _ in range(12))

    def stamp(self) -> str:
        day = self.rng.randint(2, 27)
        return f"2026-11-{day:02d} {self.rng.randint(8, 17):02d}:{self.rng.choice(['05', '20', '35', '50'])}"

    def plain(self, prompt: str, response: str, image: dict | None = None) -> dict:
        out: dict[str, Any] = {"prompt": prompt, "response": response}
        if image:
            out["extra"] = {"image": image}  # kein Werkzeug-Ablauf, nur das Bild
        return out

    def flow(self, prompt: str, steps: list[dict], answer: str, offered: tuple[str, ...] = (),
             image: dict | None = None, spare: int | None = None) -> dict:
        from ..agent.tools import TOOLS_BY_NAME

        names = list(dict.fromkeys(_needed(steps) + list(offered)))
        rest = [n for n in SPARE if n not in names and n in TOOLS_BY_NAME]
        big = any(n in BIG for n in names)
        k = spare if spare is not None else (0 if big else 2 if len(names) <= 1 else 1)
        names += self.rng.sample(rest, k=min(len(rest), k))
        self.rng.shuffle(names)
        extra: dict[str, Any] = {"system": heute(self.stamp()), "tools": _schemas(names), "steps": steps}
        if image:
            extra["image"] = image
        return {"prompt": prompt, "response": answer, "extra": extra}

    def bild(self, art: str, text: list[str], gps: tuple[float, float] | None = None, titel: str = "",
             datum: tuple[int, int, int] | None = None, software: str = "", **more: Any) -> dict:
        self.n_bild += 1
        maker, model = self.rng.choice(KAMERAS)
        d = datum or self.w.datum(2025, 2026)
        exif: dict[str, Any] = {"hersteller": maker, "modell": model,
                                "aufgenommen": f"{d[0]}:{d[1]:02d}:{d[2]:02d} {self.rng.randint(7, 19):02d}:"
                                               f"{self.rng.randint(0, 59):02d}:{self.rng.randint(0, 59):02d}"}
        if software:
            exif["software"] = software
        if gps:
            exif["gps"] = [gps[0], gps[1]]
        prefix = self.rng.choice(["IMG_", "PXL_", "DSC0", "foto_", "Bild-"])
        spec = {"art": art, "datei": f"{prefix}{self.rng.randint(1000, 9899)}.jpg", "text": text, "exif": exif}
        if titel:
            spec["titel"] = titel
        spec.update(more)
        return spec


def _bullets(items: list[str]) -> str:
    return "\n".join(f"- {x}" for x in items)


def _pick_q(rng: random.Random, options: list[str]) -> str:
    return rng.choice(options)


# --- Zusammenbau ----------------------------------------------------------------------------------------------------
# Beispiele je Teil bei Umfang „Groß“ (Faktor 1.0); die Grundlagen kommen immer vollständig dazu
BASE = {"verknuepfen": 900, "quellen": 300, "personen": 650, "firmen": 400, "bilder": 450, "grenzen": 300}
PARTS = {"verknuepfen": "Zusammenhänge erkennen", "quellen": "Quellen bewerten", "personen": "Personen finden",
         "firmen": "Firmen und Domains", "bilder": "Bilder auswerten", "grenzen": "Grenzen und Ablehnungen"}


def counts(size: str = DEFAULT_SIZE) -> dict[str, int]:
    factor = SIZES.get(size, SIZES[DEFAULT_SIZE])["factor"]
    return {k: max(1, round(v * factor)) for k, v in BASE.items()}


def planned(size: str = DEFAULT_SIZE) -> int:
    """Anzahl Beispiele ohne sie zu bauen (für die Übersicht der Vorlagen)."""
    return sum(counts(size).values())


def _generators() -> dict[str, Callable]:
    from . import osint_ablaeufe, osint_bilder_grenzen, osint_verknuepfen

    return {"verknuepfen": osint_verknuepfen.verknuepfen, "quellen": osint_verknuepfen.quellen,
            "personen": osint_ablaeufe.personen, "firmen": osint_ablaeufe.firmen,
            "bilder": osint_bilder_grenzen.bilder_beispiele, "grenzen": osint_bilder_grenzen.grenzen}


def build(size: str = DEFAULT_SIZE, seed: int = SEED, parts: list[str] | None = None,
          total: int | None = None) -> list[dict]:
    """Erzeugt die Beispiele einer Welt. ``total`` verteilt eine feste Anzahl im Verhältnis von ``BASE`` (für „Mehr
    erzeugen“); ``parts`` beschränkt auf einzelne Teile. Jedes Beispiel trägt seinen Teil in ``source``."""
    b = Bau(Welt(seed))
    gens = _generators()
    plan = counts(size)
    if parts:
        plan = {k: v for k, v in plan.items() if k in parts}
    if total:
        whole = sum(plan.values()) or 1
        plan = {k: max(1, round(total * v / whole)) for k, v in plan.items()}
    out = []
    seen: set[str] = set()
    for part, n in plan.items():
        for i in range(n):
            item = _fitting(gens[part], b, i, seen)
            item["source"] = PARTS[part]  # angezeigt als „Vorlage · Personen finden“
            out.append(item)
    return out


MAX_TOKENS = 2000  # Abläufe darüber fallen bei 2.048 Tokens Trainingslänge heraus – dann neu würfeln


def tokens(item: dict) -> int:
    from . import dataset as ds

    if ds.parse_extra(item.get("extra")):
        return ds.flow_tokens(item, SYSTEM)
    return ds.estimate_tokens(SYSTEM + item["prompt"] + item["response"]) + 24


def _fitting(gen: Callable, b: Bau, i: int, seen: set | None = None) -> dict:
    """Ein Beispiel, das sicher in die Trainingslänge passt: Lange Namen und Firmen machen manche Abläufe zu lang –
    dann mit neuen (zufälligen) Personen noch einmal. Gibt es die Frage schon, ebenso. Höchstens 12 Versuche (bei
    lauter Doppelten bis zu 40), sonst das kürzeste."""
    best = None
    seen = set() if seen is None else seen
    for attempt in range(40):
        if attempt >= 12 and best is not None:
            break
        # ab dem 13. Versuch eine andere Variante (Schritt 12: Bild-Arten bleiben gleich, die Zählung stimmt)
        item = gen(b, i if attempt < 12 else i + 12 * attempt)
        key = _ds_key(item["prompt"])
        if key in seen:
            continue  # diese Frage gibt es schon (gleiche Frage mit anderer Antwort wäre ein Widerspruch)
        size = tokens(item)
        if size <= MAX_TOKENS:
            seen.add(key)
            return item
        if best is None or size < best[0]:
            best = (size, item)
    if best is None:
        return gen(b, i)
    seen.add(_ds_key(best[1]["prompt"]))
    return best[1]


def _ds_key(text: str) -> str:
    from .dataset import _key

    return _key(text)


def stats(size: str = DEFAULT_SIZE) -> tuple[int, int, int]:
    """(Beispiele, Werkzeug-Abläufe, mit Bild) ohne zu bauen – auch der Pi zeigt die Vorlagen sofort an."""
    from . import osint_bilder_grenzen as og

    plan = counts(size)
    picture_flows = sum(1 for i in range(plan["bilder"]) if og.BILDER[i % len(og.BILDER)] in og.ALS_ABLAUF)
    flows = plan["personen"] + plan["firmen"] + plan["grenzen"] + picture_flows
    return sum(plan.values()), flows, plan["bilder"]
