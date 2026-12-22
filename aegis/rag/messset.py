"""Measured test set for the knowledge search (roadmap R1).

A small, fully invented company ("Nordlicht GmbH") with documents that are easy to mix up on purpose: three office
rules, four rental contracts, old and new versions, similar products. Each question names the document and a piece of
text the right passage must contain, so the measurement stays valid when the chunking changes.

Kinds of questions:
  ``wort``   uses the words of the text                ``sinn``   paraphrased, hardly any shared word
  ``teil``   German compounds and inflected forms       ``nummer`` numbers, article and contract IDs
  ``verwechslung`` several documents nearly fit         ``tippfehler`` with typing errors
  ``english`` English question, German document (or the other way round)
"""
from __future__ import annotations

DOCUMENTS: dict[str, str] = {
    "Urlaubsregelung Hamburg.md": """# Urlaubsregelung Standort Hamburg

Mitarbeitende am Standort Hamburg erhalten 30 Tage Urlaub im Kalenderjahr. Nicht genommene Tage verfallen am 31. März des Folgejahres.

Der Antrag wird mindestens drei Wochen vorher im Personalportal gestellt. Über Brückentage entscheidet die Teamleitung nach Dienstalter.

Für den eigenen Umzug gibt es einen zusätzlichen freien Tag, für die eigene Hochzeit zwei.""",
    "Urlaubsregelung München.md": """# Urlaubsregelung Standort München

Mitarbeitende am Standort München erhalten 28 Tage Urlaub im Kalenderjahr, dazu kommen die bayerischen Feiertage. Nicht genommene Tage verfallen am 30. Juni des Folgejahres.

Der Antrag wird mindestens zwei Wochen vorher per E-Mail an die Personalabteilung gestellt.

Zum Oktoberfest gilt für den Vertrieb eine Urlaubssperre.""",
    "Urlaubsregelung Wien.md": """# Urlaubsregelung Standort Wien

Mitarbeitende am Standort Wien erhalten 25 Arbeitstage Urlaub, ab dem 26. Dienstjahr 30 Arbeitstage. Der Anspruch verjährt zwei Jahre nach Ende des Urlaubsjahres.

Der Antrag wird formlos bei der Büroleitung gestellt.""",
    "Arbeitszeit und Homeoffice.md": """# Arbeitszeit und Homeoffice

Die regelmäßige Wochenarbeitszeit beträgt 38,5 Stunden. Die Kernzeit liegt zwischen 10 und 15 Uhr, davor und danach teilt sich jeder die Zeit frei ein.

Bis zu drei Tage pro Woche dürfen von zu Hause aus gearbeitet werden. Montags ist für alle Teams Anwesenheit im Büro vorgesehen.

Überstunden werden innerhalb von drei Monaten durch Freizeit ausgeglichen. Eine Auszahlung ist nur mit Zustimmung der Geschäftsführung möglich.""",
    "Krankmeldung.md": """# Krankmeldung

Wer krank ist, sagt vor 9 Uhr der Teamleitung Bescheid. Eine ärztliche Bescheinigung ist ab dem dritten Kalendertag nötig.

Bei einem Arbeitsunfall wird zusätzlich der Unfallbogen ausgefüllt und an die Berufsgenossenschaft geschickt. Das gilt auch auf dem Weg zur Arbeit.

Ist das eigene Kind krank, gibt es bis zu zehn freie Tage im Jahr, Alleinerziehende bekommen zwanzig.""",
    "Reisekosten.md": """# Reisekostenrichtlinie

Bahnfahrten werden in der zweiten Klasse erstattet, ab vier Stunden Fahrzeit in der ersten Klasse. Flüge sind nur erlaubt, wenn die Bahnfahrt länger als sechs Stunden dauert.

Für Mahlzeiten gilt eine Pauschale von 14 Euro ab acht Stunden Abwesenheit und 28 Euro für volle Tage. Belege für das Essen sind nicht nötig.

Hotelzimmer dürfen höchstens 130 Euro pro Nacht kosten, in München und Hamburg 160 Euro.

Mit dem eigenen Auto werden 0,30 Euro je Kilometer erstattet. Abgerechnet wird bis zum Zehnten des Folgemonats.""",
    "Dienstwagen.md": """# Dienstwagenordnung

Einen Firmenwagen erhalten Außendienst und Bereichsleitung. Die private Nutzung ist erlaubt und wird mit einem Prozent des Listenpreises versteuert.

Schäden werden sofort der Fuhrparkleitung gemeldet, auch kleine Kratzer. Bei Unfällen mit anderen Beteiligten kommt immer die Polizei dazu.

Elektroautos laden an den Säulen in der Tiefgarage kostenlos. Tankkarten gelten nur in Deutschland und Österreich.""",
    "IT-Sicherheit.md": """# IT-Sicherheitsrichtlinie

Kennwörter haben mindestens vierzehn Zeichen und werden im Passwortmanager gespeichert. Ein Wechsel ist nur nach einem Vorfall nötig.

Fremde USB-Sticks dürfen nicht an Firmenrechner angeschlossen werden. Gefundene Datenträger gehen an die IT.

Verdächtige E-Mails werden nicht geöffnet, sondern über den Knopf „Phishing melden“ weitergeleitet. Wer schon geklickt hat, ruft sofort unter der Durchwahl 4711 an.

Laptops werden beim Verlassen des Platzes gesperrt. Ein verlorenes Gerät wird innerhalb einer Stunde gemeldet, damit es aus der Ferne gelöscht werden kann.""",
    "WLAN und Drucker.txt": """Das Gäste-WLAN heißt Nordlicht-Gast. Den Zugangscode gibt der Empfang aus, er gilt 24 Stunden.

Der Farbdrucker im zweiten Stock heißt DRU-2-FARBE. Papierstau: Klappe B öffnen, Blatt nach links herausziehen, Klappe schließen.

Neuer Toner liegt im Materialraum 0.14. Die leere Kartusche kommt in die grüne Kiste daneben.""",
    "Mietvertrag Hafenstraße.md": """# Mietvertrag MV-2021-017, Hafenstraße 12, Hamburg

Vermieter ist die Elbkontor Immobilien GmbH. Die monatliche Kaltmiete beträgt 6.400 Euro, die Nebenkosten 1.150 Euro.

Das Mietverhältnis läuft bis zum 31. Dezember 2028 und verlängert sich um jeweils ein Jahr, wenn nicht zwölf Monate vorher gekündigt wird.

Die Kaution beträgt drei Monatsmieten und liegt auf einem Treuhandkonto.""",
    "Mietvertrag Lindenallee.md": """# Mietvertrag MV-2019-004, Lindenallee 3, München

Vermieterin ist Frau Dr. Rosalinde Achternbusch. Die monatliche Kaltmiete beträgt 4.950 Euro, die Nebenkosten 820 Euro.

Der Vertrag ist unbefristet. Die Kündigungsfrist beträgt sechs Monate zum Quartalsende.

Umbauten brauchen die schriftliche Zustimmung der Vermieterin. Haustiere sind in den Büroräumen nicht gestattet.""",
    "Mietvertrag Lager Billbrook.md": """# Mietvertrag MV-2022-031, Lagerhalle Billbrook

Vermieter ist die Hansa Logistikpark AG. Die monatliche Miete beträgt 3.200 Euro einschließlich Nebenkosten.

Der Vertrag endet am 30. Juni 2027 ohne Verlängerung. Die Halle hat 850 Quadratmeter, zwei Rampen und eine Sprinkleranlage.

Gefahrgut darf dort nicht gelagert werden.""",
    "Mietvertrag Kopierer.md": """# Mietvertrag Kopiergeräte, Vertrag KG-88120

Die Bürotechnik Sommer KG stellt drei Kopiergeräte. Die Miete beträgt 189 Euro im Monat, 5.000 Seiten sind enthalten, jede weitere Seite kostet 0,9 Cent.

Bei einer Störung kommt der Techniker am nächsten Werktag. Die Laufzeit beträgt 48 Monate ab April 2025.""",
    "Preisliste 2025.csv": """Artikelnummer;Bezeichnung;Preis netto
NL-1001;Schreibtischleuchte Polar, weiß;89,00 Euro
NL-1002;Schreibtischleuchte Polar, schwarz;94,00 Euro
NL-2040;Deckenleuchte Fjord 40 Watt;219,00 Euro
NL-2060;Deckenleuchte Fjord 60 Watt;259,00 Euro
NL-3300;Stehleuchte Birke;349,00 Euro
NL-9001;Ersatznetzteil 24 Volt;29,00 Euro""",
    "Preisliste 2026.csv": """Artikelnummer;Bezeichnung;Preis netto
NL-1001;Schreibtischleuchte Polar, weiß;92,00 Euro
NL-1002;Schreibtischleuchte Polar, schwarz;97,00 Euro
NL-2040;Deckenleuchte Fjord 40 Watt;229,00 Euro
NL-2060;Deckenleuchte Fjord 60 Watt;269,00 Euro
NL-3310;Stehleuchte Birke mit Dimmer;389,00 Euro
NL-9001;Ersatznetzteil 24 Volt;31,00 Euro""",
    "Handbuch Leuchte Polar.md": """# Bedienungsanleitung Schreibtischleuchte Polar

Zum Einschalten den Sensor am Fuß kurz berühren. Langes Berühren ändert die Helligkeit, zweimaliges Tippen die Lichtfarbe von warm zu kalt.

Blinkt die Leuchte dreimal rot, ist das Netzteil überlastet. Dann den Stecker ziehen und zehn Minuten warten.

Das Gehäuse nur mit einem trockenen Tuch reinigen. Die Leuchtdioden sind fest verbaut und halten etwa 50.000 Stunden.""",
    "Handbuch Leuchte Fjord.md": """# Montageanleitung Deckenleuchte Fjord

Vor der Montage die Sicherung ausschalten und gegen Wiedereinschalten sichern. Die Halterung wird mit vier Dübeln S8 in der Decke befestigt.

Der Anschluss ans Stromnetz ist Sache einer Elektrofachkraft. Blauer Draht an N, brauner an L, grün-gelber an die Erdung.

Flackert das Licht, passt der Dimmer nicht. Freigegeben sind Phasenabschnittdimmer mit mindestens 20 Watt.""",
    "Garantie und Rückgabe.md": """# Garantie und Rückgabe

Auf alle Leuchten geben wir fünf Jahre Garantie ab Kaufdatum, auf Netzteile zwei Jahre. Ausgenommen sind Schäden durch Feuchtigkeit und Sturz.

Privatkunden können Ware innerhalb von 30 Tagen zurückschicken, Geschäftskunden innerhalb von 14 Tagen und nur originalverpackt.

Das Geld kommt innerhalb von zehn Werktagen auf demselben Zahlungsweg zurück. Die Rücksendung ist ab 50 Euro Warenwert kostenlos.""",
    "Zahlungsbedingungen.md": """# Zahlungsbedingungen für Geschäftskunden

Rechnungen sind innerhalb von 30 Tagen ohne Abzug fällig. Bei Zahlung innerhalb von 10 Tagen gewähren wir zwei Prozent Skonto.

Nach der zweiten Mahnung berechnen wir 40 Euro Verzugspauschale. Neukunden liefern wir bis zu einem Umsatz von 2.000 Euro nur gegen Vorkasse.

Die Ware bleibt bis zur vollständigen Bezahlung unser Eigentum.""",
    "Lieferanten.md": """# Lieferantenverzeichnis

Glaswerk Oberlausitz: Lampenschirme, Lieferzeit vier Wochen, Ansprechpartnerin Jolanta Wieczorek.

Shenlux Components: Leuchtdioden und Netzteile, Lieferzeit neun Wochen per Schiff, zwei Wochen per Luftfracht.

Tischlerei Brandt: Holzfüße aus Birke, Mindestmenge 200 Stück.

Kartonagen Vogt: Verpackungen, Nachbestellung spätestens dienstags für Lieferung am Freitag.""",
    "Protokoll Teamrunde Januar.md": """# Protokoll Teamrunde vom 14. Januar

Anwesend: Leonie Hartwig, Tarek Aziz, Birgit Sörensen.

Der Start des neuen Onlineshops wird vom 1. März auf den 15. April verschoben, weil die Schnittstelle zur Lagerverwaltung fehlt. Tarek kümmert sich darum.

Birgit holt drei Angebote für den Messestand in Frankfurt ein. Budget: 18.000 Euro.""",
    "Protokoll Teamrunde Februar.md": """# Protokoll Teamrunde vom 11. Februar

Anwesend: Leonie Hartwig, Tarek Aziz, Birgit Sörensen, neu dabei: Milan Kovač (Einkauf).

Die Schnittstelle zur Lagerverwaltung läuft im Testbetrieb. Der Onlineshop startet wie geplant am 15. April.

Für den Messestand fiel die Wahl auf die Firma Expowerk, Kosten 16.700 Euro. Leonie bucht die Hotelzimmer.""",
    "Protokoll Geschäftsführung.md": """# Protokoll der Geschäftsführung vom 3. Februar

Der Umsatz des vergangenen Jahres lag bei 7,8 Millionen Euro, ein Plus von sechs Prozent. Der Gewinn sank wegen höherer Frachtkosten auf 410.000 Euro.

Beschlossen wurde, 2026 keinen neuen Standort zu eröffnen. Stattdessen werden 250.000 Euro in die Fertigung investiert.

Die Bonuszahlung für alle Beschäftigten beträgt dieses Jahr 600 Euro und kommt mit dem Aprilgehalt.""",
    "Brandschutz.md": """# Brandschutzordnung

Bei Feuer: Ruhe bewahren, Notruf 112 wählen, Kollegen warnen, Fenster schließen, über das Treppenhaus ins Freie gehen. Aufzüge nicht benutzen.

Der Sammelplatz ist der Parkplatz vor Gebäude C. Dort zählt die Teamleitung durch.

Feuerlöscher hängen auf jeder Etage neben dem Aufzug. Brandschutzhelfer sind Birgit Sörensen und Ole Petersen. Rettungswege bleiben immer frei, auch von Kartons.""",
    "Erste Hilfe.md": """# Erste Hilfe

Der Verbandskasten hängt in der Teeküche jeder Etage, der Defibrillator am Empfang im Erdgeschoss.

Ersthelferinnen sind Leonie Hartwig (Etage 2) und Gesine Paulsen (Lager). Jede Verletzung kommt ins Verbandbuch, auch ein Schnitt in den Finger.""",
    "Kantine und Küche.txt": """Mittagessen gibt es von 11:30 bis 13:45 Uhr. Das Tagesgericht kostet 6,50 Euro, das vegetarische 5,90 Euro. Bezahlt wird mit dem Hausausweis.

Der Kühlschrank in der Teeküche wird jeden Freitag um 16 Uhr geleert. Was keinen Namen trägt, kommt weg.

Kaffeebohnen bestellt der Empfang. Die Maschine wird abends mit dem Reinigungsprogramm 2 gespült.""",
    "Zutritt und Schlüssel.md": """# Zutritt und Schlüssel

Das Gebäude ist werktags von 6 bis 21 Uhr mit dem Hausausweis zugänglich. Am Wochenende braucht es eine Freischaltung durch den Empfang.

Ein verlorener Ausweis wird sofort gesperrt, der Ersatz kostet 15 Euro. Besucher tragen ein Namensschild und werden am Empfang abgeholt.

Die Alarmanlage schaltet sich um 22 Uhr scharf. Der Wachdienst Argus ist unter 040 555 0199 erreichbar.""",
    "Onboarding.md": """# Checkliste für neue Kolleginnen und Kollegen

Am ersten Tag: Hausausweis am Empfang abholen, Laptop bei der IT, Rundgang mit der Patin oder dem Paten.

In der ersten Woche: Datenschutzschulung, Brandschutzunterweisung, Einrichtung des Passwortmanagers.

Nach drei Monaten findet ein Zwischengespräch statt, die Probezeit endet nach sechs Monaten. In dieser Zeit gilt eine Kündigungsfrist von zwei Wochen.""",
    "Weiterbildung.md": """# Weiterbildung

Jede Person hat im Jahr 1.200 Euro und fünf Arbeitstage für Kurse, Bücher oder Konferenzen. Nicht verbrauchtes Budget verfällt zum Jahresende.

Bei Kursen über 3.000 Euro wird eine Bindung von zwölf Monaten vereinbart. Wer früher geht, zahlt anteilig zurück.

Sprachkurse in Deutsch und Englisch übernimmt die Firma vollständig.""",
    "Betriebliche Altersvorsorge.md": """# Betriebliche Altersvorsorge

Die Firma legt auf jeden Euro, den Beschäftigte in die Direktversicherung einzahlen, 25 Cent drauf, höchstens 80 Euro im Monat.

Anmelden kann man sich nach der Probezeit bei Gesine Paulsen. Beim Wechsel des Arbeitgebers lässt sich der Vertrag mitnehmen.""",
    "Datenschutz.md": """# Datenschutzhinweise

Kundendaten liegen ausschließlich auf Servern in Deutschland. Nach Ende der Geschäftsbeziehung werden sie nach zehn Jahren gelöscht, Bewerbungen nach sechs Monaten.

Auskunftsanfragen beantwortet die Datenschutzbeauftragte Henrike Osterkamp innerhalb eines Monats.

Fotos von Beschäftigten kommen nur mit schriftlicher Einwilligung auf die Webseite.""",
    "Lagerordnung.md": """# Lagerordnung

Warenannahme ist montags bis donnerstags von 7 bis 14 Uhr, freitags bis 12 Uhr. Jede Lieferung wird sofort gezählt und mit dem Lieferschein verglichen.

Im Lager gilt Schuhpflicht mit Stahlkappe. Gabelstapler fährt nur, wer den Schein hat und jährlich unterwiesen wurde.

Regalplätze tragen Kennungen wie A-12-3: Gang, Feld, Ebene. Glas steht immer unten. Die Inventur findet in der letzten Dezemberwoche statt.""",
    "Reklamation Hotel Seestern.md": """# Reklamation Hotel Seestern, Vorgang RK-5521

Das Hotel meldet am 9. Oktober, dass 14 von 60 Deckenleuchten flackern. Ursache sind ungeeignete Dimmer im Altbau.

Wir liefern 60 passende Dimmer auf Kulanz, Wert 1.140 Euro. Ansprechpartner im Hotel ist der Haustechniker Jannis Thode.

Der Vorgang ist seit dem 2. November abgeschlossen.""",
    "Reklamation Praxis Dr. Yilmaz.md": """# Reklamation Praxis Dr. Yilmaz, Vorgang RK-5534

Bei zwei Stehleuchten Birke ist der Holzfuß gerissen. Die Praxis bekommt zwei neue Leuchten, die alten holt der Paketdienst ab.

Die Tischlerei Brandt übernimmt die Kosten, weil das Holz zu feucht verarbeitet wurde.""",
    "Angebot Stadtbibliothek.md": """# Angebot AN-2026-118 für die Stadtbibliothek Lüneburg

Wir bieten 85 Schreibtischleuchten Polar und 24 Deckenleuchten Fjord 60 Watt zum Gesamtpreis von 12.480 Euro netto an, Montage inbegriffen.

Das Angebot gilt bis zum 30. April. Die Lieferung erfolgt sechs Wochen nach Bestellung. Ansprechpartnerin bei uns ist Leonie Hartwig.""",
    "Warranty terms.md": """# Warranty terms for international customers

The warranty period is three years from the date of delivery. It covers defects in material and workmanship but not wear, moisture or improper installation.

Customers outside the European Union pay the return freight themselves. Spare parts are available for at least eight years.

Claims are sent to support@nordlicht.example with the serial number and a photo of the defect.""",
    "Export and customs.md": """# Export and customs

Shipments to Switzerland and Norway need a commercial invoice in three copies and the customs tariff number 9405.

Our EORI number is DE4711008815. Goods worth more than 6,000 euros also need a certificate of origin from the chamber of commerce.

Deliveries to the United Kingdom go through the forwarder Channel Freight in Dover.""",
    "Umwelt und Entsorgung.md": """# Umwelt und Entsorgung

Alte Leuchten nehmen wir kostenlos zurück und geben sie an einen zertifizierten Entsorger. Leuchtstoffröhren enthalten Quecksilber und kommen in den Behälter im Hof.

Batterien sammelt der Empfang. Papier mit Kundendaten gehört in die verschlossene Aktentonne, nicht in den Papierkorb.

Seit 2024 kommt der Strom an allen Standorten aus Windkraft.""",
    "Betriebsrat.md": """# Betriebsrat

Der Betriebsrat besteht aus fünf Mitgliedern, Vorsitzender ist Ole Petersen. Die Sprechstunde ist mittwochs von 13 bis 15 Uhr in Raum 1.08.

Vor jeder Kündigung wird der Betriebsrat angehört. Die nächste Wahl findet im Mai 2026 statt.""",
    "Feste und Geschenke.md": """# Feste und Geschenke

Das Sommerfest findet am zweiten Freitag im Juli statt, die Weihnachtsfeier am ersten Donnerstag im Dezember. Partner sind nur im Sommer eingeladen.

Geschenke von Kunden dürfen bis 35 Euro angenommen werden. Alles darüber wird der Geschäftsführung gemeldet und für einen guten Zweck verlost.""",
}

# (Frage, Dokument, Textstelle, Art)
QUESTIONS: list[tuple[str, str, str, str]] = [
    ("Wie viele Tage Urlaub gibt es in Hamburg?", "Urlaubsregelung Hamburg.md", "30 Tage Urlaub", "verwechslung"),
    ("Wie viele Tage Urlaub gibt es in München?", "Urlaubsregelung München.md", "28 Tage Urlaub", "verwechslung"),
    ("Wann verfällt der Resturlaub in München?", "Urlaubsregelung München.md", "30. Juni", "verwechslung"),
    ("Bis wann muss ich in Hamburg den alten Urlaub genommen haben?", "Urlaubsregelung Hamburg.md", "31. März", "verwechslung"),
    ("Wie beantrage ich in Wien Urlaub?", "Urlaubsregelung Wien.md", "formlos", "verwechslung"),
    ("Bekomme ich frei, wenn ich heirate?", "Urlaubsregelung Hamburg.md", "Hochzeit", "sinn"),
    ("Homeoffice Tage pro Woche", "Arbeitszeit und Homeoffice.md", "drei Tage pro Woche", "wort"),
    ("Muss ich an einem bestimmten Wochentag in die Firma kommen?", "Arbeitszeit und Homeoffice.md", "Montags", "sinn"),
    ("Werden Mehrarbeit und Extrastunden bezahlt?", "Arbeitszeit und Homeoffice.md", "Überstunden", "sinn"),
    ("Ab wann brauche ich ein Attest?", "Krankmeldung.md", "ärztliche Bescheinigung", "sinn"),
    ("Meine Tochter hat Fieber, darf ich zu Hause bleiben?", "Krankmeldung.md", "Kind krank", "sinn"),
    ("Was tun bei einem Wegeunfall?", "Krankmeldung.md", "Weg zur Arbeit", "teil"),
    ("Kilometergeld privates Auto", "Reisekosten.md", "0,30 Euro", "sinn"),
    ("Wie teuer darf die Übernachtung sein?", "Reisekosten.md", "Hotelzimmer", "sinn"),
    ("Verpflegungspauschale ganzer Tag", "Reisekosten.md", "28 Euro", "teil"),
    ("Darf ich zum Kunden fliegen?", "Reisekosten.md", "Flüge", "teil"),
    ("Wer bekommt einen Dienstwagen?", "Dienstwagen.md", "Außendienst", "sinn"),
    ("Kann ich mein E-Auto in der Firma aufladen?", "Dienstwagen.md", "Elektroautos", "teil"),
    ("Wem melde ich eine Beule am Firmenauto?", "Dienstwagen.md", "Fuhrparkleitung", "sinn"),
    ("Wie lang muss ein Passwort sein?", "IT-Sicherheit.md", "vierzehn Zeichen", "teil"),
    ("Ich habe auf einen komischen Link in einer Mail geklickt", "IT-Sicherheit.md", "4711", "sinn"),
    ("Laptop im Zug liegen gelassen", "IT-Sicherheit.md", "verlorenes Gerät", "sinn"),
    ("USB Stick gefunden", "IT-Sicherheit.md", "USB-Sticks", "wort"),
    ("Internetzugang für Besucher", "WLAN und Drucker.txt", "Gäste-WLAN", "sinn"),
    ("Wo finde ich eine neue Druckerpatrone?", "WLAN und Drucker.txt", "Toner", "sinn"),
    ("DRU-2-FARBE", "WLAN und Drucker.txt", "DRU-2-FARBE", "nummer"),
    ("Kaltmiete Hafenstraße", "Mietvertrag Hafenstraße.md", "6.400 Euro", "verwechslung"),
    ("Kaltmiete Lindenallee", "Mietvertrag Lindenallee.md", "4.950 Euro", "verwechslung"),
    ("Kündigungsfrist Büro München", "Mietvertrag Lindenallee.md", "sechs Monate zum Quartalsende", "verwechslung"),
    ("Wann läuft der Vertrag für die Lagerhalle aus?", "Mietvertrag Lager Billbrook.md", "30. Juni 2027", "verwechslung"),
    ("MV-2021-017", "Mietvertrag Hafenstraße.md", "Elbkontor", "nummer"),
    ("Was kostet das Kopieren über das Kontingent hinaus?", "Mietvertrag Kopierer.md", "0,9 Cent", "sinn"),
    ("Darf ich meinen Hund mit ins Münchner Büro bringen?", "Mietvertrag Lindenallee.md", "Haustiere", "sinn"),
    ("Was kostet NL-3310?", "Preisliste 2026.csv", "NL-3310", "nummer"),
    ("NL-3300 Preis", "Preisliste 2025.csv", "NL-3300", "nummer"),
    ("Preis Deckenleuchte Fjord 60 Watt 2026", "Preisliste 2026.csv", "269,00", "verwechslung"),
    ("Schreibtischlampe blinkt rot", "Handbuch Leuchte Polar.md", "dreimal rot", "teil"),
    ("Wie stelle ich das Licht wärmer ein?", "Handbuch Leuchte Polar.md", "Lichtfarbe", "sinn"),
    ("Welche Dübel für die Deckenlampe?", "Handbuch Leuchte Fjord.md", "Dübeln S8", "teil"),
    ("Welches Kabel kommt an die Erde?", "Handbuch Leuchte Fjord.md", "grün-gelber", "sinn"),
    ("Garantiezeit Netzteil", "Garantie und Rückgabe.md", "Netzteile zwei Jahre", "teil"),
    ("Wie lange kann eine Firma Ware zurückgeben?", "Garantie und Rückgabe.md", "14 Tagen", "teil"),
    ("Wann bekomme ich mein Geld zurück?", "Garantie und Rückgabe.md", "zehn Werktagen", "wort"),
    ("Wie viel Rabatt bei schneller Zahlung?", "Zahlungsbedingungen.md", "Skonto", "sinn"),
    ("Mahngebühr", "Zahlungsbedingungen.md", "Mahnung", "teil"),
    ("Müssen neue Kunden im Voraus bezahlen?", "Zahlungsbedingungen.md", "Vorkasse", "sinn"),
    ("Woher kommen unsere LEDs?", "Lieferanten.md", "Shenlux", "sinn"),
    ("Wer liefert die Kartons?", "Lieferanten.md", "Kartonagen Vogt", "teil"),
    ("Warum wurde der Onlineshop verschoben?", "Protokoll Teamrunde Januar.md", "verschoben", "verwechslung"),
    ("Wer baut den Messestand?", "Protokoll Teamrunde Februar.md", "Expowerk", "verwechslung"),
    ("Wer ist neu im Einkauf?", "Protokoll Teamrunde Februar.md", "Milan Kovač", "wort"),
    ("Wie hoch war der Jahresumsatz?", "Protokoll Geschäftsführung.md", "7,8 Millionen", "teil"),
    ("Gibt es dieses Jahr eine Prämie?", "Protokoll Geschäftsführung.md", "Bonuszahlung", "sinn"),
    ("Es brennt, wohin sollen wir gehen?", "Brandschutz.md", "Sammelplatz", "sinn"),
    ("Wo ist der Defibrilator?", "Erste Hilfe.md", "Defibrillator", "tippfehler"),
    ("Wer kann im Lager bei Verletzungen helfen?", "Erste Hilfe.md", "Gesine Paulsen (Lager)", "sinn"),
    ("Was kostet das Essen ohne Fleisch?", "Kantine und Küche.txt", "vegetarische", "sinn"),
    ("Wann wird der Kühlschrank ausgeräumt?", "Kantine und Küche.txt", "Freitag um 16 Uhr", "sinn"),
    ("Hausausweis verloren", "Zutritt und Schlüssel.md", "verlorener Ausweis", "teil"),
    ("Telefonnummer Sicherheitsdienst", "Zutritt und Schlüssel.md", "Argus", "sinn"),
    ("Kündigungsfrist in der Probezeit", "Onboarding.md", "zwei Wochen", "verwechslung"),
    ("Fortbildungsbudget", "Weiterbildung.md", "1.200 Euro", "sinn"),
    ("Zahlt die Firma einen Englischkurs?", "Weiterbildung.md", "Sprachkurse", "teil"),
    ("Zuschuss zur Rente", "Betriebliche Altersvorsorge.md", "25 Cent", "sinn"),
    ("Wie lange werden Bewerbungsunterlagen aufgehoben?", "Datenschutz.md", "sechs Monaten", "teil"),
    ("Datenschutzbeauftragte Name", "Datenschutz.md", "Henrike Osterkamp", "wort"),
    ("Wann kann der Lkw abladen?", "Lagerordnung.md", "Warenannahme", "sinn"),
    ("Inventurtermin", "Lagerordnung.md", "Inventur", "teil"),
    ("RK-5534", "Reklamation Praxis Dr. Yilmaz.md", "Holzfuß", "nummer"),
    ("Warum flackerten die Lampen im Hotel?", "Reklamation Hotel Seestern.md", "Dimmer", "verwechslung"),
    ("Was haben wir der Bücherei angeboten?", "Angebot Stadtbibliothek.md", "12.480 Euro", "sinn"),
    ("Wie lange gilt das Angebot AN-2026-118?", "Angebot Stadtbibliothek.md", "30. April", "nummer"),
    ("Wie lange gibt es im Ausland Garantie?", "Warranty terms.md", "three years", "english"),
    ("Ersatzteile verfügbar wie viele Jahre", "Warranty terms.md", "eight years", "english"),
    ("Welche Papiere brauche ich für eine Lieferung in die Schweiz?", "Export and customs.md", "Switzerland", "english"),
    ("How many vacation days do employees in Vienna get?", "Urlaubsregelung Wien.md", "25 Arbeitstage", "english"),
    ("Where is the assembly point in case of fire?", "Brandschutz.md", "Sammelplatz", "english"),
    ("When is the summer party?", "Feste und Geschenke.md", "Sommerfest", "english"),
    ("Wohin mit alten Neonröhren?", "Umwelt und Entsorgung.md", "Leuchtstoffröhren", "teil"),
    ("Darf ich vom Kunden eine Flasche Wein annehmen?", "Feste und Geschenke.md", "35 Euro", "sinn"),
    ("Sprechzeiten Betriebsrat", "Betriebsrat.md", "mittwochs", "teil"),
    ("Kündigungsfirst Mietvertrag Lindenalee", "Mietvertrag Lindenallee.md", "Kündigungsfrist", "tippfehler"),
    ("Reisekostenabrehcnung bis wann", "Reisekosten.md", "Zehnten des Folgemonats", "tippfehler"),
    ("Umsazt letztes Jahr", "Protokoll Geschäftsführung.md", "7,8 Millionen", "tippfehler"),
]

# Written after the weights of the search had been set with the questions above. They show whether an improvement also
# holds for questions nobody tuned for – so never adjust the search to these.
CHECK_QUESTIONS: list[tuple[str, str, str, str]] = [
    ("Ab wann dürfen Beschäftigte in Wien 30 Tage nehmen?", "Urlaubsregelung Wien.md", "26. Dienstjahr", "verwechslung"),
    ("Kernarbeitszeit", "Arbeitszeit und Homeoffice.md", "10 und 15 Uhr", "teil"),
    ("Muss ich Essensquittungen aufheben?", "Reisekosten.md", "Belege für das Essen", "sinn"),
    ("Erste Klasse im Zug", "Reisekosten.md", "ersten Klasse", "wort"),
    ("Darf ich mit dem Dienstwagen in Italien tanken?", "Dienstwagen.md", "Tankkarten", "teil"),
    ("Wo speichere ich meine Zugangsdaten?", "IT-Sicherheit.md", "Passwortmanager", "sinn"),
    ("Drucker klemmt", "WLAN und Drucker.txt", "Papierstau", "sinn"),
    ("Kaution Hafenstraße", "Mietvertrag Hafenstraße.md", "drei Monatsmieten", "wort"),
    ("Darf ich in der Halle Lack und Benzin lagern?", "Mietvertrag Lager Billbrook.md", "Gefahrgut", "sinn"),
    ("KG-88120 Laufzeit", "Mietvertrag Kopierer.md", "48 Monate", "nummer"),
    ("Lebensdauer der Lampe Polar", "Handbuch Leuchte Polar.md", "50.000 Stunden", "sinn"),
    ("Rückversand kostenlos ab welchem Betrag", "Garantie und Rückgabe.md", "50 Euro Warenwert", "teil"),
    ("Wem gehört die Ware, solange nicht bezahlt ist?", "Zahlungsbedingungen.md", "unser Eigentum", "sinn"),
    ("Lieferzeit Lampenschirme", "Lieferanten.md", "Glaswerk Oberlausitz", "wort"),
    ("Wie viel darf der Messestand kosten?", "Protokoll Teamrunde Januar.md", "18.000 Euro", "verwechslung"),
    ("Eröffnen wir eine neue Niederlassung?", "Protokoll Geschäftsführung.md", "keinen neuen Standort", "sinn"),
    ("Wer ist Brandschutzhelfer?", "Brandschutz.md", "Brandschutzhelfer", "wort"),
    ("Wo hängen die Pflaster?", "Erste Hilfe.md", "Verbandskasten", "sinn"),
    ("Kann ich samstags ins Büro?", "Zutritt und Schlüssel.md", "Wochenende", "sinn"),
    ("Wie lange dauert die Probezeit?", "Onboarding.md", "sechs Monaten", "wort"),
    ("Rückzahlung Fortbildung bei Kündigung", "Weiterbildung.md", "anteilig", "teil"),
    ("Brauche ich Sicherheitsschuhe?", "Lagerordnung.md", "Stahlkappe", "sinn"),
    ("customs tariff number for lamps", "Export and customs.md", "9405", "english"),
    ("Wohin mit leeren Akkus?", "Umwelt und Entsorgung.md", "Batterien", "sinn"),
    ("Wann ist die Betriebsratswahl?", "Betriebsrat.md", "Mai 2026", "teil"),
    ("Weihnahctsfeier Termin", "Feste und Geschenke.md", "Weihnachtsfeier", "tippfehler"),
    ("What do I do when I am sick?", "Krankmeldung.md", "Teamleitung Bescheid", "english"),
    ("Fotos von mir auf der Homepage", "Datenschutz.md", "Einwilligung", "sinn"),
]

KINDS = {"wort": "Gleiche Wörter", "sinn": "Umschrieben", "teil": "Zusammengesetzte Wörter",
         "nummer": "Nummern und Kennungen", "verwechslung": "Ähnliche Dokumente", "tippfehler": "Tippfehler",
         "english": "Andere Sprache"}

# Statements for the citation check (belege.py): (sentence, cited document, does the document say that?)
CLAIMS: list[tuple[str, str, bool]] = [
    ("In Hamburg gibt es 30 Tage Urlaub im Jahr.", "Urlaubsregelung Hamburg.md", True),
    ("In Hamburg gibt es 28 Tage Urlaub im Jahr.", "Urlaubsregelung Hamburg.md", False),
    ("Für die eigene Hochzeit bekommen Sie zwei freie Tage.", "Urlaubsregelung Hamburg.md", True),
    ("Für die eigene Hochzeit bekommen Sie drei freie Tage.", "Urlaubsregelung Hamburg.md", False),
    ("Den Antrag stellen Sie mindestens 2 Wochen vorher per E-Mail.", "Urlaubsregelung München.md", True),
    ("Der Vertrieb darf zum Oktoberfest keinen Urlaub nehmen.", "Urlaubsregelung München.md", True),
    ("Der Vertrieb darf zum Oktoberfest Urlaub nehmen.", "Urlaubsregelung München.md", False),
    ("Die Wochenarbeitszeit beträgt 38,5 Stunden.", "Arbeitszeit und Homeoffice.md", True),
    ("Die Wochenarbeitszeit beträgt 40 Stunden.", "Arbeitszeit und Homeoffice.md", False),
    ("Montags sollen alle Teams im Büro sein.", "Arbeitszeit und Homeoffice.md", True),
    ("Ein Attest brauchen Sie ab dem dritten Tag.", "Krankmeldung.md", True),
    ("Ein Attest brauchen Sie ab dem ersten Tag.", "Krankmeldung.md", False),
    ("Alleinerziehende bekommen 20 Kinderkrankentage.", "Krankmeldung.md", True),
    ("Mit dem Privatauto gibt es 0,30 € pro Kilometer.", "Reisekosten.md", True),
    ("Mit dem Privatauto gibt es 0,42 € pro Kilometer.", "Reisekosten.md", False),
    ("Hotels in München dürfen bis zu 160 Euro kosten.", "Reisekosten.md", True),
    ("Belege für Mahlzeiten müssen eingereicht werden.", "Reisekosten.md", False),
    ("Kennwörter brauchen mindestens 14 Zeichen.", "IT-Sicherheit.md", True),
    ("Kennwörter müssen alle 90 Tage geändert werden.", "IT-Sicherheit.md", False),
    ("Gefundene USB-Sticks dürfen Sie an den Firmenrechner anschließen.", "IT-Sicherheit.md", False),
    ("Die Kaltmiete in der Hafenstraße beträgt 6.400 Euro im Monat.", "Mietvertrag Hafenstraße.md", True),
    ("Die Nebenkosten in der Hafenstraße betragen 6.400 Euro im Monat.", "Mietvertrag Hafenstraße.md", False),
    ("Warm kostet die Hafenstraße zusammen 7.550 Euro im Monat.", "Mietvertrag Hafenstraße.md", True),
    ("Der Mietvertrag läuft bis 31.12.2028.", "Mietvertrag Hafenstraße.md", True),
    ("Haustiere sind im Büro Lindenallee erlaubt.", "Mietvertrag Lindenallee.md", False),
    ("Haustiere sind im Büro Lindenallee nicht erlaubt.", "Mietvertrag Lindenallee.md", True),
    ("In der Halle in Billbrook darf Gefahrgut gelagert werden.", "Mietvertrag Lager Billbrook.md", False),
    ("Auf Leuchten geben wir fünf Jahre Garantie, auf Netzteile zwei.", "Garantie und Rückgabe.md", True),
    ("Auf Netzteile geben wir fünf Jahre Garantie.", "Garantie und Rückgabe.md", False),
    ("Wer in 10 Tagen zahlt, bekommt 2 % Skonto.", "Zahlungsbedingungen.md", True),
    ("Der Onlineshop startet am 15. April.", "Protokoll Teamrunde Februar.md", True),
    ("Der Onlineshop startet am 1. März.", "Protokoll Teamrunde Februar.md", False),
    ("Der Umsatz lag bei 7,8 Mio. Euro.", "Protokoll Geschäftsführung.md", True),
    ("Der Gewinn ist gestiegen.", "Protokoll Geschäftsführung.md", False),
    ("2026 eröffnet das Unternehmen einen neuen Standort.", "Protokoll Geschäftsführung.md", False),
    ("Bei Feuer treffen sich alle auf dem Parkplatz vor Gebäude C.", "Brandschutz.md", True),
    ("Bei Feuer nehmen Sie den Aufzug.", "Brandschutz.md", False),
    ("Die internationale Garantie gilt drei Jahre ab Lieferung.", "Warranty terms.md", True),
    ("Die internationale Garantie gilt fünf Jahre ab Lieferung.", "Warranty terms.md", False),
    ("Außerhalb der EU zahlen Kunden die Rücksendung selbst.", "Warranty terms.md", True),
    ("Employees in Vienna get 25 working days of vacation.", "Urlaubsregelung Wien.md", True),
    ("Employees in Vienna get 30 days from the first year.", "Urlaubsregelung Wien.md", False),
    ("Das Sommerfest ist am zweiten Freitag im Juli.", "Feste und Geschenke.md", True),
    ("Geschenke bis 50 Euro dürfen angenommen werden.", "Feste und Geschenke.md", False),
]

# Written after the rules had been set with the statements above, on documents that do not occur there. Never tune on them.
CHECK_CLAIMS: list[tuple[str, str, bool]] = [
    ("Der Firmenwagen darf privat genutzt werden.", "Dienstwagen.md", True),
    ("Tankkarten gelten auch in Italien.", "Dienstwagen.md", False),
    ("Der Zugangscode für das Gäste-WLAN gilt 24 Stunden.", "WLAN und Drucker.txt", True),
    ("Der Zugangscode für das Gäste-WLAN gilt 48 Stunden.", "WLAN und Drucker.txt", False),
    ("Die Miete für die Kopierer beträgt 189 Euro im Monat.", "Mietvertrag Kopierer.md", True),
    ("Jede weitere Seite kostet 189 Euro.", "Mietvertrag Kopierer.md", False),
    ("Die Schreibtischleuchte Polar in Schwarz kostet 97 Euro.", "Preisliste 2026.csv", True),
    ("Die Schreibtischleuchte Polar in Weiß kostet 97 Euro.", "Preisliste 2026.csv", False),
    ("Die Schreibtischleuchte Polar in Schwarz kostet 97 Euro.", "Preisliste 2025.csv", False),
    ("Die Leuchtdioden halten rund 50.000 Stunden.", "Handbuch Leuchte Polar.md", True),
    ("Die Leuchtdioden lassen sich austauschen.", "Handbuch Leuchte Polar.md", False),
    ("Das Glaswerk Oberlausitz liefert in vier Wochen.", "Lieferanten.md", True),
    ("Shenlux liefert per Schiff in zwei Wochen.", "Lieferanten.md", False),
    ("Der Onlineshop startet erst am 15. April.", "Protokoll Teamrunde Januar.md", True),
    ("Das vegetarische Gericht kostet 6,50 Euro.", "Kantine und Küche.txt", False),
    ("Das Tagesgericht kostet 6,50 Euro.", "Kantine und Küche.txt", True),
    ("Für einen verlorenen Ausweis zahlen Sie 15 Euro.", "Zutritt und Schlüssel.md", True),
    ("Am Wochenende ist das Gebäude ohne Freischaltung zugänglich.", "Zutritt und Schlüssel.md", False),
    ("Die Probezeit endet nach sechs Monaten.", "Onboarding.md", True),
    ("Die Probezeit endet nach drei Monaten.", "Onboarding.md", False),
    ("Jede Person hat 1.200 Euro im Jahr für Weiterbildung.", "Weiterbildung.md", True),
    ("Nicht verbrauchtes Budget wird ins nächste Jahr übertragen.", "Weiterbildung.md", False),
    ("Die Firma zahlt höchstens 80 Euro im Monat dazu.", "Betriebliche Altersvorsorge.md", True),
    ("Kundendaten liegen auch auf Servern in den USA.", "Datenschutz.md", False),
    ("Bewerbungen werden nach sechs Monaten gelöscht.", "Datenschutz.md", True),
    ("Bewerbungen werden nach zehn Jahren gelöscht.", "Datenschutz.md", False),
    ("Freitags nimmt das Lager bis 12 Uhr Ware an.", "Lagerordnung.md", True),
    ("Im Hotel Seestern flackerten 14 von 60 Deckenleuchten.", "Reklamation Hotel Seestern.md", True),
    ("Das Angebot an die Stadtbibliothek beträgt 12.480 Euro netto.", "Angebot Stadtbibliothek.md", True),
    ("Das Angebot an die Stadtbibliothek gilt bis zum 30. Juni.", "Angebot Stadtbibliothek.md", False),
    ("Ab 6.000 Euro Warenwert braucht es ein Ursprungszeugnis.", "Export and customs.md", True),
    ("Papier mit Kundendaten gehört in den Papierkorb.", "Umwelt und Entsorgung.md", False),
    ("Vorsitzender des Betriebsrats ist Ole Petersen.", "Betriebsrat.md", True),
    ("Vorsitzende des Betriebsrats ist Gesine Paulsen.", "Betriebsrat.md", False),
]
