"""WhatsApp-Agent: Chats aus dem offiziellen WhatsApp-Export auswerten.

Bausteine:

* ``parser`` liest den Export („Chat exportieren“ als ZIP mit oder ohne Medien, oder die reine Textdatei) –
  iPhone- und Android-Format, deutsch und englisch, mit Sprachnachrichten, Bildern, Videos und Dokumenten.
* ``store`` legt Kontakte, Chats und Nachrichten in der verschlüsselten Datenbank ab (je Nutzer getrennt) und
  löscht auf Wunsch alles zu einem Kontakt.
* ``stats`` rechnet regelbasiert: Antwortzeiten, wer sich meldet, Tageszeiten, Themenwörter, Emojis,
  Kontaktrhythmus und die soziale Bilanz.
* ``style`` beschreibt den eigenen Schreibstil aus den eigenen Nachrichten.
* ``ai`` holt optional die KI-Einschätzung (Kommunikationsprofil, Schreibstil in Worten, Antwort-Entwürfe) und
  wertet Medien aus: Voxtral transkribiert Sprachnachrichten, ein Bildmodell beschreibt Fotos.
* ``pdf`` gestaltet die Berichte.

Grundsätze: Chats kommen nur über den offiziellen Export ins System. Ægis sendet nie selbst eine Nachricht –
Entwürfe gibt der Nutzer einzeln frei und schickt sie in WhatsApp selbst ab. Einschätzungen über andere Personen
beschreiben nur das Kommunikationsverhalten im Chat; Gesundheit, Religion, Politik, Sexualität und Herkunft
leitet Ægis nie ab.
"""
