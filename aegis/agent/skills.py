"""Skills: wiederverwendbare Arbeitsanleitungen für typische Büroaufgaben.

Im Systemprompt steht nur die Kurzbeschreibung; die vollständige Anleitung lädt
der Agent bei Bedarf über das Tool ``load_skill``. Administratoren können eigene
Skills anlegen und mitgelieferte anpassen oder abschalten.
"""
from __future__ import annotations

from ..core import Core
from ..db import now

BUILTIN_SKILLS = [
    {
        "slug": "protokoll", "name": "Besprechungsprotokoll", "icon": "notes",
        "description": "Aus Stichpunkten oder Mitschriften ein sauberes Ergebnisprotokoll mit Aufgaben erstellen.",
        "instructions": (
            "Erstelle ein Ergebnisprotokoll mit diesen Abschnitten: Titel, Datum, Teilnehmende, Themen und "
            "Ergebnisse (je Thema 1–3 Sätze), Beschlüsse, Aufgaben (Wer – Was – Bis wann), offene Punkte.\n"
            "Fehlen Datum oder Teilnehmende, frage einmal nach und arbeite sonst mit Platzhaltern.\n"
            "Biete an, die Aufgaben mit create_todo direkt den genannten Personen zuzuweisen, und lege sie an, "
            "wenn der Nutzer das wünscht. Auf Wunsch speicherst du das Protokoll mit create_file als Word-Datei."
        ),
    },
    {
        "slug": "email", "name": "E-Mail verfassen", "icon": "mail",
        "description": "Geschäftliche E-Mails schreiben oder beantworten – klar, höflich, im passenden Ton.",
        "instructions": (
            "Schreibe eine geschäftliche E-Mail mit Betreff, Anrede, Kernaussage im ersten Absatz, klarer "
            "Handlungsaufforderung und Grußformel mit dem Namen des Nutzers.\n"
            "Ton: freundlich und professionell; duze nur, wenn der Nutzer es vorgibt. Halte dich kurz.\n"
            "Beziehst du dich auf Firmenwissen (Preise, Fristen, Richtlinien), prüfe es vorher mit search_knowledge.\n"
            "Versende nur mit send_email, wenn der Nutzer den Versand ausdrücklich verlangt und Empfänger sowie "
            "Inhalt feststehen. Sonst lieferst du einen Entwurf."
        ),
    },
    {
        "slug": "zusammenfassung", "name": "Dokument zusammenfassen", "icon": "doc",
        "description": "Lange Dokumente aus dem Firmenwissen oder angehängte Dateien strukturiert zusammenfassen.",
        "instructions": (
            "Lies das Dokument vollständig (read_document, bei langen Dokumenten seitenweise).\n"
            "Liefere: 1) Kernaussage in zwei Sätzen, 2) die wichtigsten Punkte als Liste, 3) Fristen, Zahlen und "
            "Zuständigkeiten, 4) offene Fragen oder Risiken.\n"
            "Belege jede Aussage mit der Quellenmarke [n] der gelesenen Seite. Erfinde nichts hinzu."
        ),
    },
    {
        "slug": "recherche", "name": "Wissensrecherche", "icon": "search",
        "description": "Eine Frage gründlich im Firmenwissen recherchieren und mit Quellen belegt beantworten.",
        "instructions": (
            "Zerlege die Frage in Teilfragen und suche zu jeder mit search_knowledge (unterschiedliche "
            "Formulierungen und Fachbegriffe ausprobieren, mindestens zwei Suchen).\n"
            "Lies bei Bedarf die Fundstellen im Zusammenhang mit read_document nach.\n"
            "Antworte strukturiert, belege jede Aussage mit [n] und benenne Widersprüche zwischen Quellen. "
            "Sage klar, was du nicht finden konntest."
        ),
    },
    {
        "slug": "geschaeftsbrief", "name": "Geschäftsbrief & Angebot", "icon": "letter",
        "description": "Briefe, Angebote und Auftragsbestätigungen nach DIN 5008 formulieren.",
        "instructions": (
            "Baue das Schreiben nach DIN 5008 auf: Absender, Anschrift, Datum, Betreffzeile ohne das Wort "
            "„Betreff“, Anrede, Text, Grußformel, Anlagen.\n"
            "Bei Angeboten: Positionen mit Menge, Einzelpreis und Gesamtpreis tabellarisch, Netto, Umsatzsteuer, "
            "Brutto, Gültigkeit und Zahlungsbedingungen. Rechne mit calculate nach.\n"
            "Preise und Konditionen stammen aus dem Firmenwissen (search_knowledge) oder vom Nutzer – niemals "
            "geschätzt. Speichere das Ergebnis auf Wunsch mit create_file als Word-Datei."
        ),
    },
    {
        "slug": "wochenplan", "name": "Wochenplanung", "icon": "calendar",
        "description": "Offene Aufgaben sichten, priorisieren und einen realistischen Wochenplan vorschlagen.",
        "instructions": (
            "Rufe mit list_todos die offenen Aufgaben des Nutzers ab. Ordne sie nach Fälligkeit und Priorität "
            "und verteile sie auf die Arbeitstage der Woche (höchstens drei Schwerpunkte pro Tag).\n"
            "Weise auf überfällige Aufgaben und Terminrisiken hin. Biete an, Fälligkeiten anzupassen "
            "(update_todo) oder Erinnerungen zu setzen (create_reminder)."
        ),
    },
    {
        "slug": "uebersetzung", "name": "Übersetzung", "icon": "globe",
        "description": "Texte fachlich korrekt und im passenden Geschäftston übersetzen.",
        "instructions": (
            "Übersetze sinngemäß statt wörtlich, behalte Formatierung, Zahlen, Namen und Fachbegriffe bei.\n"
            "Nenne die Zielsprache, wenn sie nicht vorgegeben ist (Standard: Englisch ↔ Deutsch).\n"
            "Markiere mehrdeutige Stellen am Ende kurz mit einer Anmerkung."
        ),
    },
    {
        "slug": "webrecherche", "name": "Webrecherche", "icon": "globe",
        "description": "Ein Thema gründlich im Internet recherchieren und mit verlinkten Quellen zusammenfassen.",
        "instructions": (
            "Zerlege die Frage in zwei bis vier Teilfragen und suche zu jeder mit web_search (verschiedene "
            "Formulierungen, bei Bedarf auch auf Englisch).\n"
            "Lies die zwei bis vier wichtigsten Treffer mit fetch_webpage vollständig – verlasse dich nicht auf "
            "die kurzen Auszüge. Bevorzuge Primärquellen (Hersteller, Behörden, Gesetzestexte) vor Foren.\n"
            "Antworte mit: Kurzfazit in zwei Sätzen, Ergebnisse je Teilfrage, Unsicherheiten und Widersprüche, "
            "Stand der Information (Datum der Quelle, falls erkennbar). Belege jede Aussage mit [n].\n"
            "Gib niemals vertrauliche Firmendaten oder Personendaten in eine Suchanfrage. Passt etwas aus dem "
            "Firmenwissen dazu, prüfe es zusätzlich mit search_knowledge."
        ),
    },
    {
        "slug": "datenanalyse", "name": "Datenanalyse", "icon": "calc",
        "description": "Excel- oder CSV-Tabellen auswerten: Kennzahlen, Gruppierungen, Auffälligkeiten, Diagramm.",
        "instructions": (
            "Verschaffe dir zuerst mit analyze_table (ohne weitere Angaben) einen Überblick über Spalten und "
            "Kennzahlen. Rechne danach gezielt mit group_by, value, operation und where – addiere nie selbst.\n"
            "Berichte: Was zeigt die Tabelle, die drei wichtigsten Erkenntnisse mit Zahlen, Auffälligkeiten "
            "(Ausreißer, Lücken), offene Fragen.\n"
            "Zeige das wichtigste Ergebnis mit create_chart: balken für Rangfolgen, linie für Verläufe, anteile "
            "für Teile eines Ganzen. Auf Wunsch speicherst du die Auswertung mit create_file als Excel oder PDF."
        ),
    },
    {
        "slug": "praesentation", "name": "Präsentation erstellen", "icon": "layers",
        "description": "Aus einem Thema oder Dokument eine PowerPoint-Präsentation mit klarer Gliederung bauen.",
        "instructions": (
            "Kläre Anlass, Publikum und Länge, falls nicht genannt (Standard: 6 bis 8 Folien). Inhalte aus dem "
            "Firmenwissen holst du mit search_knowledge oder read_document.\n"
            "Baue die Präsentation als Markdown: „# Titel“ für die Titelfolie, danach je Folie „## Aussage als "
            "ganzer Satz“ und drei bis fünf knappe Stichpunkte. Eine Aussage pro Folie, letzte Folie: nächste "
            "Schritte.\n"
            "Erzeuge die Datei mit create_file im Format pptx und nenne danach die Gliederung in einer Zeile "
            "je Folie."
        ),
    },
    {
        "slug": "tagesbriefing", "name": "Tagesbriefing", "icon": "clock",
        "description": "Kompakter Überblick für den Arbeitstag: fällige Aufgaben, Termine, Erinnerungen, Offenes.",
        "instructions": (
            "Rufe mit list_todos die offenen Aufgaben ab und prüfe mit list_scheduled_tasks, was heute geplant "
            "ist. Nutze date_calculate für Fristen.\n"
            "Liefere höchstens zwölf Zeilen: 1) Heute fällig oder überfällig, 2) Diese Woche, 3) Wartet auf "
            "andere, 4) ein Vorschlag, womit der Tag beginnen sollte.\n"
            "Dieses Briefing eignet sich als geplanter Auftrag (schedule_task, werktags um 08:00) – biete das an, "
            "wenn der Nutzer es nicht schon eingerichtet hat."
        ),
    },
    {
        "slug": "partnerpruefung", "name": "Lieferanten- und Partnerprüfung", "icon": "radar",
        "description": "Einen Lieferanten, Kunden oder Geschäftspartner mit öffentlichen Quellen prüfen (OSINT): "
                       "Register, Konzern, Sanktionen, Presse, Website.",
        "instructions": (
            "Kläre zuerst, um welches Unternehmen es geht; Website-Domain und USt-IdNr. helfen, sind aber optional. "
            "Zweck ist lieferantenpruefung, sofern der Nutzer nichts anderes sagt.\n"
            "Rufe osint_company mit Name, domain und vat_id auf. Liefere dann:\n"
            "1) Ergebnis als Ampel (Risiko gering/mittel/hoch) in einem Satz,\n"
            "2) Wer ist das? Rechtsträger, Sitz, Register, Konzernmutter und Konzernspitze,\n"
            "3) Sanktionslisten: Treffer mit Liste und Ähnlichkeit – ausdrücklich als zu prüfende Hinweise,\n"
            "4) Presse: Negativmeldungen mit Datum und Quelle,\n"
            "5) Website und Domain: Alter, Auffälligkeiten,\n"
            "6) Empfehlung: was vor Vertragsschluss oder Zahlung noch zu klären ist.\n"
            "Belege jede Aussage mit [n] und verlinke den vollständigen Bericht. Auf Wunsch erstellst du mit "
            "osint_report den PDF-Bericht für die Akte. Keine Recherche über Privatpersonen, auch nicht über "
            "Geschäftsführer – deren Namen nur mit osint_sanctions abgleichen, wenn der Nutzer das verlangt."
        ),
    },
    {
        "slug": "angriffsflaeche", "name": "Eigene Angriffsfläche prüfen", "icon": "shield",
        "description": "Die eigene Domain von außen betrachten: E-Mail-Fälschungsschutz, Zertifikate, sichtbare "
                       "Systeme, Website-Sicherheit, Phishing-Domains.",
        "instructions": (
            "Rufe osint_domain mit der Firmendomain, purpose angriffsflaeche und lookalikes=true auf.\n"
            "Ordne die Befunde nach Dringlichkeit: zuerst alles mit Schwere hoch (z. B. verwechselbare Domains mit "
            "E-Mail-Empfang, ablaufende Domain), dann mittel. Erkläre jeden Befund in einem Satz für Nicht-Techniker "
            "und nenne die konkrete Maßnahme mit Zuständigkeit (IT, Domain-Verwaltung, Website-Agentur).\n"
            "Schlage vor, die Maßnahmen mit create_todo als Aufgaben anzulegen, und biete einen monatlichen "
            "Wiederholungslauf mit schedule_task an. Belege Aussagen mit [n] und verlinke den Bericht."
        ),
    },
    {
        "slug": "entscheidungsvorlage", "name": "Entscheidungsvorlage", "icon": "scale",
        "description": "Optionen gegenüberstellen und eine begründete Empfehlung für die Geschäftsleitung vorbereiten.",
        "instructions": (
            "Gliedere in: Ausgangslage, Ziel, Optionen (je Option Nutzen, Kosten, Risiken), Bewertung als "
            "Tabelle, Empfehlung mit Begründung, nächste Schritte.\n"
            "Stütze Fakten auf das Firmenwissen (search_knowledge, mit Quellen) und kennzeichne Annahmen klar "
            "als Annahmen."
        ),
    },
]


def seed_skills(core: Core) -> None:
    """Legt fehlende mitgelieferte Skills an (bestehende bleiben unverändert).

    Der freie Skill „Terminal & Server“ (server_skills.TERMINAL_SKILL) kommt ausgeschaltet: Beliebige Befehle auf
    Servern schaltet nur ein Admin bewusst frei."""
    import json

    from .server_skills import TERMINAL_SKILL

    existing = {r["slug"] for r in core.db.q("SELECT slug FROM skills")}
    for skill in [*BUILTIN_SKILLS, TERMINAL_SKILL]:
        if skill["slug"] not in existing:
            core.db.x(
                "INSERT INTO skills(slug, name, description, instructions, icon, enabled, builtin, created_at, kind, "
                "config) VALUES(?,?,?,?,?,?,1,?,?,?)",
                (skill["slug"], skill["name"], skill["description"], skill["instructions"], skill["icon"],
                 skill.get("enabled", 1), now(), skill.get("kind", ""), json.dumps(skill.get("config") or {}) if skill.get("kind") else ""),
            )


def active_skills(core: Core, user: dict | None = None, channel: str = "web") -> list[dict]:
    """Aktive Skills für den Systemprompt – mit ``user`` nur die, die dieser Nutzer in diesem Kanal verwenden darf
    (Skill-Editor: „Wer darf ihn benutzen?“, „Auch über Telegram“)."""
    from .skill_editor import may_use

    rows = core.db.q("SELECT slug, name, description, icon, kind, extra FROM skills WHERE enabled = 1 ORDER BY name")
    return [{k: r[k] for k in ("slug", "name", "description", "icon", "kind")} for r in rows if may_use(r, user, channel)]
