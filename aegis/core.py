"""Zentraler Anwendungskern: Schlüssel, Datenbank, Einstellungen, Protokoll."""
from __future__ import annotations

import json
import logging
from dataclasses import dataclass
from typing import Any

from .config import Config
from .crypto import KeyRing
from .db import MAIN_SCHEMA, Database, now
from .hintergrund import ErrorLog, Loops
from .migration import apply_pending
from .push import PushService
from .sync import SyncService, is_prepared

log = logging.getLogger("aegis")

DEFAULT_MODEL = "ministral-14b-2512"  # Standard für Chat und Telegram (Ministral 3 14B, seit 0.56.0)
# Quick picks of the traffic cameras: large cities. Installations from before 0.153.0 keep the list they had.
DEFAULT_CAMERA_PICKS = "Berlin\nHamburg\nMünchen\nKöln\nFrankfurt am Main\nStuttgart\nDüsseldorf\nLeipzig"
OLD_CAMERA_PICKS = (
    "München\nGroßraum München | Marienplatz, München | 25 km\nMünchen und Umland | Marienplatz, München | 50 km\n"
    "Mittlerer Ring | Petuelring, München | 5 km\nFlughafen München | Flughafen München | 5 km\nGarching bei München\n"
    "Freising\nErding\nDachau\nFürstenfeldbruck\nStarnberg\nEbersberg\nRosenheim")
OLD_DEFAULT_MODEL = "mistral-large-latest"  # bis 0.55: wer es nie geändert hatte, bekommt einmalig den neuen Standard


@dataclass(frozen=True)
class Setting:
    default: str = ""
    secret: bool = False
    kind: str = "text"  # text | bool | int | float | select | textarea
    group: str = "allgemein"
    label: str = ""
    help: str = ""
    options: tuple[str, ...] = ()


SETTINGS: dict[str, Setting] = {
    # Allgemein
    "company_name": Setting("Meine Firma", group="allgemein", label="Firmenname"),
    "public_base_url": Setting(
        "", group="allgemein", label="Öffentliche Adresse von Ægis",
        help="z. B. https://aegis.meine-firma.de – wird für Quellen-Links in Telegram verwendet.",
    ),
    "allow_registration": Setting(
        "0", kind="bool", group="allgemein", label="Selbstregistrierung erlauben",
        help="Neue Konten erhalten die Rolle Mitarbeiter.",
    ),
    "einrichtung": Setting("", group="intern"),  # guided first start (aegis/einrichtung.py): "", offen, fertig
    # KI-Modelle
    "llm_provider": Setting("mistral", kind="select", group="ki", label="Standard-Anbieter",
                            options=("mistral", "openai", "anthropic", "custom", "demo")),
    # Ministral 3 14B (2026-11-30): schnell, sehr günstig (0,20 $ je 1 Mio. Tokens), Werkzeuge und 256k Kontext
    "llm_model": Setting(DEFAULT_MODEL, group="ki", label="Standard-Modell",
                         help="Gilt im Chat und überall, wo kein eigenes Modell eingetragen ist. Standard: "
                              "ministral-14b-2512 (Ministral 3 14B)."),
    "model_default_migrated": Setting("", group="intern"),
    "camera_picks_migrated": Setting("", group="intern"),
    "geld_notaus": Setting("aus", group="intern"),  # Geldsperre (tresor/geldsperre.py): nur über /api/tresor/notaus
    "trading_config": Setting("{}", group="intern"),  # Trading-Seite (aegis/trading): Grenzen und Filter als JSON
    "trading_echt": Setting("aus", group="intern"),
    "trading_suche": Setting("null", group="intern"),  # letztes Ergebnis der Parameter-Suche (JSON)  # echter Handel: nur über /api/trading/echt mit Passwort
    "trading_jupiter_api_key": Setting("", secret=True, group="trading", label="Jupiter: API-Schlüssel",
                                       help="Für Käufe und Verkäufe von Solana-Token über Jupiter (portal.jup.ag)."),
    "trading_jupiter_url": Setting("https://api.jup.ag/swap/v1", group="trading", label="Jupiter: Adresse der Swap-API"),
    "trading_strom": Setting("an", group="trading", label="Trading: Echtzeit-Strom von PumpPortal (an/aus)"),
    "local_base_digests": Setting("{}", group="intern"),  # Ollama-Digest unberührter Basismodelle (frisch/trainiert)
    "telegram_model": Setting(DEFAULT_MODEL, group="ki", label="Modell für Telegram",
                              help="Womit Ægis Telegram-Nachrichten beantwortet – z. B. ministral-14b-2512 oder mit "
                                   "Anbieter davor mistral:mistral-large-latest. Leer = Standard-Modell. "
                                   "Sprachnachrichten denkt weiter das Denkmodell unter Sprache."),
    "temperature": Setting("0.3", kind="float", group="ki", label="Temperatur"),
    "agent_max_steps": Setting("8", kind="int", group="ki", label="Maximale Agenten-Schritte pro Antwort"),
    "agent_instructions": Setting(
        "", kind="textarea", group="ki", label="Zusätzliche Anweisungen für Ægis",
        help="Firmenspezifische Regeln, Tonfall, Besonderheiten.",
    ),
    # Systemprompt-Vorlagen (Einstellungen → Systemprompt, aegis/agent/runner.py PROMPT_VARIANTS). Leer = eingebaute
    # Vorlage. „intern“, weil die eigene Seite sie bearbeitet (mit Vorschau und Zurücksetzen), nicht die Formularliste.
    "prompt_template_full": Setting("", kind="textarea", group="intern"),
    "prompt_template_compact": Setting("", kind="textarea", group="intern"),
    "prompt_template_short": Setting("", kind="textarea", group="intern"),
    # Bausteine und Werkzeug-Beschreibungen ({id: Text}, aegis/agent/bausteine.py) – leer/fehlend = eingebauter Text
    "prompt_blocks": Setting("{}", group="intern"),
    "tool_descriptions": Setting("{}", group="intern"),
    "context_windows": Setting(
        "", kind="textarea", group="ki", label="Kontextfenster je Modell (optional)",
        help="Eine Zeile je Modell, z. B. mistral-large-latest=128000",
    ),
    # Lokale KI (aegis/localai)
    "ai_mode": Setting("standard", kind="select", group="lokal", label="KI-Modus", options=("standard", "lokal"),
                       help="Standard: der Cloud-Anbieter oben. Lokal: ein Sprachmodell auf dem eigenen Rechner – "
                            "keine Daten verlassen das Haus. Umschalten auch im Chat („Wechsle in den lokalen Modus“)."),
    "local_model": Setting("", group="lokal", label="Lokales Modell",
                           help="Ollama-Kennung, z. B. qwen3:8b. Auswahl und Download unter Lokale KI."),
    "ollama_url": Setting("http://127.0.0.1:11434", group="lokal", label="Ollama auf diesem Rechner",
                          help="Adresse der Laufzeit Ollama auf diesem Rechner. Gilt nur für dieses Gerät."),
    "local_share": Setting("1", kind="bool", group="lokal", label="Mac rechnet für iPhone und Pi",
                           help="Ist der Mac mit dem Pi gekoppelt, nutzen iPhone und Telegram sein lokales Modell, "
                                "solange der Mac an und Ægis geöffnet ist."),
    "local_node": Setting("auto", group="lokal", label="Rechner für das lokale Modell",
                          help="auto: der schnellste erreichbare Rechner mit dem Modell. verteilen: die Anfrage geht an "
                               "den Rechner, der gerade am wenigsten zu tun hat. Sonst ein fester Rechner (Auswahl "
                               "unter Lokale KI)."),
    "local_fallback": Setting("1", kind="bool", group="lokal", label="Ersatzrechner, wenn der gewählte fehlt",
                              help="Ist der gewählte Rechner aus, rechnet ein anderer eigener Rechner mit demselben "
                                   "Modell. Nie die Cloud."),
    "local_context": Setting("16384", kind="int", group="lokal", label="Kontextfenster lokaler Modelle (Token)",
                             help="Wie viel Gespräch, Werkzeuge und Wissen das lokale Modell auf einmal sieht. Mehr "
                                  "braucht mehr Arbeitsspeicher (rund 1–2 GB je 8.000 Token)."),
    "local_think": Setting("auto", kind="select", group="lokal", label="Nachdenken lokaler Modelle",
                           options=("auto", "aus", "an"),
                           help="Reasoning-Modelle wie Qwen 3 denken vor jeder Antwort nach – das kostet Zeit. Auto: "
                                "nur bei schwierigen Fragen (warum, vergleiche, plane …), kurze Nachrichten wie „Hallo“ "
                                "nie. Aus: am schnellsten. An: immer gründlich."),
    "local_keep_alive": Setting("immer", kind="select", group="lokal", label="Lokales Modell im Speicher halten",
                                options=("30m", "2h", "24h", "immer"),
                                help="Wie lange das Modell nach der letzten Frage im Grafik- bzw. Arbeitsspeicher "
                                     "bleibt. Immer: keine Ladezeit vor einer Antwort, belegt aber dauerhaft Speicher "
                                     "(vor einem Feintuning gibt Ægis ihn frei)."),
    "local_preload": Setting("1", kind="bool", group="lokal", label="Lokales Modell vorladen",
                             help="Lädt das Modell schon beim Öffnen des Chats, beim Wechsel in den Lokal-Modus und "
                                  "nach dem Start – die erste Antwort kommt ohne Ladezeit."),
    "local_routing": Setting("1", kind="bool", group="lokal", label="Modell-Routing",
                             help="Passt eine Frage deutlich besser zu einem anderen lokalen Modell (nach dessen "
                                  "Trainingsdaten, Namen und Einsatz im KI-Team), antwortet dieses – sichtbar im Chat."),
    "local_inbox_auto": Setting("1", kind="bool", group="lokal", label="Modellordner: neue Modelle selbst übernehmen",
                                help="Liegt eine fertig kopierte .gguf-Datei (oder ein Ordner mit Safetensors) im "
                                     "Modellordner, macht Ægis daraus von selbst ein Ollama-Modell."),
    "local_mirror": Setting("auto", kind="select", group="lokal", label="Modelle auf allen Geräten gleich halten",
                            options=("auto", "fragen", "aus"),
                            help="auto: Lädt ein anderes Gerät ein Modell oder legt ein Exemplar an, holt dieses Gerät es "
                                 "im Hintergrund nach (nur, was in Speicher und Platte passt). fragen: nur anbieten "
                                 "(Lokale KI, Chat). aus: nichts angleichen. Gilt nur für dieses Gerät."),
    "local_mirror_removed": Setting("{}", group="intern"),  # bewusst gelöschte Modelle: kein Gerät holt sie zurück
    "local_allow_web": Setting("0", kind="bool", group="lokal", label="Websuche im Lokal-Modus erlauben",
                               help="Aus: Im Lokal-Modus sucht Ægis nicht im Internet – Suchanfragen verließen sonst "
                                    "das Haus."),
    # Anbieter
    "mistral_api_key": Setting("", secret=True, group="mistral", label="API-Key"),
    "mistral_models": Setting(f"{DEFAULT_MODEL}, mistral-large-latest, mistral-medium-latest, mistral-small-latest",
                              group="mistral", label="Modelle im Chat"),
    "openai_api_key": Setting("", secret=True, group="openai", label="API-Key"),
    "openai_models": Setting("gpt-5, gpt-5-mini", group="openai", label="Modelle im Chat"),
    "anthropic_api_key": Setting("", secret=True, group="anthropic", label="API-Key"),
    "anthropic_models": Setting("claude-sonnet-5-5, claude-opus-5-5, claude-haiku-5-5",
                                group="anthropic", label="Modelle im Chat"),
    "custom_label": Setting("Eigener Anbieter", group="custom", label="Anzeigename"),
    "custom_base_url": Setting("", group="custom", label="Basis-URL (OpenAI-kompatibel)",
                               help="z. B. http://localhost:11434/v1 für Ollama"),
    "custom_api_key": Setting("", secret=True, group="custom", label="API-Key"),
    "custom_models": Setting("", group="custom", label="Modelle im Chat"),
    # Wissen
    "embed_provider": Setting("mistral", kind="select", group="wissen", label="Embedding-Anbieter",
                              options=("mistral", "openai", "custom", "lokal")),
    "embed_model": Setting("mistral-embed", group="wissen", label="Embedding-Modell"),
    "local_embed_model": Setting("qwen3-embedding:0.6b", group="wissen", label="Lokales Embedding-Modell",
                                 help="Für Datenbanken, die lokal indexiert werden (keine Daten an eine API). "
                                      "Vorschlag: Qwen3-Embedding – unter Lokale KI herunterladen."),
    "kb_default_indexing": Setting("api", kind="select", group="wissen", label="Neue Datenbanken indexieren",
                                   options=("api", "lokal"),
                                   help="api: über den Embedding-Anbieter oben. lokal: mit dem lokalen Embedding-Modell "
                                        "auf dem eigenen Rechner."),
    "local_kb_chat": Setting("auto", kind="select", group="wissen", label="Chat mit lokalen Datenbanken",
                             options=("auto", "ausblenden"),
                             help="auto: Betrifft eine Frage eine nur lokal indexierte Datenbank, antwortet das lokale "
                                  "Modell. ausblenden: Antworten über die API sehen lokale Datenbanken nie."),
    "ocr_mode": Setting("auto", kind="select", group="wissen", label="OCR",
                        options=("auto", "immer", "aus"),
                        help="auto: nur für gescannte Seiten ohne Textebene."),
    "ocr_model": Setting("mistral-ocr-latest", group="wissen", label="OCR-Modell (Mistral)"),
    "search_top_k": Setting("6", kind="int", group="wissen", label="Treffer pro Wissenssuche"),
    "local_rerank_model": Setting("", group="wissen", label="Treffer nachsortieren mit",
                                  help="Lokales Modell, das die besten Treffer noch einmal liest und sortiert, z. B. "
                                       "dengcao/Qwen3-Reranker-0.6B:Q8_0 – unter Lokale KI herunterladen. Rechnet nur "
                                       "auf eigenen Rechnern. Leer = aus."),
    "citation_check": Setting("auto", kind="select", group="wissen", label="Quellen prüfen",
                              options=("auto", "regeln", "genau", "aus"),
                              help="Jeder Satz mit Quellenmarke wird mit dem Text der Quelle verglichen. auto: feste "
                                   "Regeln, bei API-Modellen entscheidet das Modell die unklaren Sätze. genau: Das "
                                   "Modell liest jeden Satz nach, auch lokal (dauert länger)."),
    # Websuche
    "search_provider": Setting("duckduckgo", kind="select", group="web", label="Suchdienst",
                               options=("duckduckgo", "brave", "tavily", "searxng", "aus"),
                               help="Über diesen Dienst sucht Ægis im Internet. Suchanfragen verlassen dabei das Haus."),
    "search_api_key": Setting("", secret=True, group="web", label="API-Key (Brave oder Tavily)"),
    "search_base_url": Setting("", group="web", label="Adresse der SearXNG-Instanz",
                               help="z. B. https://suche.meine-firma.de – nur für SearXNG nötig."),
    # Sprache (Voxtral)
    "voice_enabled": Setting("1", kind="bool", group="sprache", label="Sprachfunktionen aktiv",
                             help="Mikrofon im Chat, Gesprächsmodus, Vorlesen und Sprachnachrichten in Telegram."),
    "stt_provider": Setting("mistral", kind="select", group="sprache", label="Spracherkennung",
                            options=("mistral", "openai", "aus")),
    "stt_model": Setting("voxtral-mini-latest", group="sprache", label="Modell für die Spracherkennung",
                         help="Voxtral Mini Transcribe. Für höchste Genauigkeit: voxtral-small-transcribe-3-0."),
    "stt_language": Setting("", group="sprache", label="Sprache der Aufnahmen (optional)",
                            help="Leer = automatisch erkennen. „de“ verbessert die Erkennung, wenn alle Deutsch sprechen."),
    "tts_provider": Setting("mistral", kind="select", group="sprache", label="Sprachausgabe",
                            options=("mistral", "openai", "lokal", "aus")),
    "local_voice": Setting("de_DE-thorsten-medium", group="intern"),  # lokale Stimme (aegis/stimme_lokal.py)
    "local_voice_speed": Setting("1", group="intern"),
    "tts_model": Setting("voxtral-mini-tts-3-0", group="sprache", label="Modell für die Sprachausgabe",
                         help="Voxtral TTS 3. Für OpenAI wird automatisch gpt-4o-mini-tts verwendet."),
    "tts_voice": Setting("voice_481", group="sprache", label="Stimme",
                         help="Voxtral-Stimme, z. B. voice_481 (Heidi, Deutsch) oder die ID einer eigenen Stimme."),
    "voice_provider": Setting("mistral", kind="select", group="sprache", label="Anbieter des Denkmodells",
                              options=("chat", "mistral", "openai", "anthropic", "custom"),
                              help="„Wie im Chat gewählt“: Das Modell aus dem Chat denkt auch im Gespräch."),
    "voice_model": Setting("magistral-medium-latest", group="sprache", label="Denkmodell im Gespräch",
                           help="Das Reasoning-Modell denkt und nutzt die Tools, Voxtral hört zu und spricht."),
    "telegram_voice_reply": Setting("1", kind="bool", group="sprache", label="Auf Sprachnachrichten in Telegram "
                                    "auch per Sprache antworten"),
    "telegram_stt_cloud": Setting("1", kind="bool", group="sprache", label="Telegram-Sprachnachrichten auch im "
                                  "Lokal-Modus über die API abhören",
                                  help="An: Voxtral (Mistral) schreibt Sprachnachrichten aus Telegram auch im "
                                       "Lokal-Modus mit – nur die Aufnahme geht an die API, die Antwort schreibt "
                                       "weiter das lokale Modell. Aus: Im Lokal-Modus bleiben Sprachnachrichten "
                                       "unbeantwortet."),
    # Telegram
    "telegram_enabled": Setting("0", kind="bool", group="telegram", label="Telegram-Bot aktiv"),
    "telegram_bot_token": Setting("", secret=True, group="telegram", label="Bot-Token"),
    "team_live_servers": Setting("1", kind="bool", group="ki", label="Projekte dürfen einen Testserver starten",
                                 help="„Localhost“ in Projekten: Ægis startet den Server einer App (z. B. server.py, "
                                      "npm start) nur auf diesem Rechner, ohne Schlüssel von Ægis, und reicht ihn in "
                                      "einem abgeschotteten Rahmen durch. Nach 30 Minuten ohne Zugriff hört er auf."),
    "team_code_exec": Setting("1", kind="bool", group="ki", label="KI-Mitarbeiter dürfen Code ausführen",
                              help="Der Coding-Agent testet seine Programme selbst: in einem eigenen, leeren Ordner, "
                                   "mit Zeitlimit, ohne Schlüssel von Ægis und unter Linux ohne Netzwerk. Aus: Er schreibt "
                                   "den Code nur."),
    "team_code_rounds": Setting("1", kind="bool", group="ki", label="Coding-Agent arbeitet in Runden",
                                help="Programmieraufträge laufen in Runden: Bauen, von Ægis prüfen lassen (Dateien da? "
                                     "Tests grün? Seite vollständig?), verbessern – bis das Zeitbudget fast um ist. Ohne "
                                     "echte Dateien im Projektordner gibt es keine Erfolgsmeldung."),
    "team_routing": Setting("1", kind="bool", group="telegram", label="Nachrichten an KI-Mitarbeiter verteilen",
                            help="Text- und Sprachnachrichten wie „Vera, finde Person X, du hast vier Stunden“ gehen "
                                 "an den passenden KI-Mitarbeiter (AI Team), alles andere an Ægis."),
    # Mitteilungen (Web-Push)
    "push_enabled": Setting("1", kind="bool", group="mitteilungen", label="Mitteilungen aufs Handy und an den Rechner",
                            help="Nutzer schalten sie unter Profil → Mitteilungen je Gerät ein. Inhalte sind "
                                 "Ende-zu-Ende-verschlüsselt; der Push-Dienst von Apple, Google oder Mozilla "
                                 "sieht sie nicht."),
    "push_preview": Setting("1", kind="bool", group="mitteilungen", label="Text in der Mitteilung anzeigen",
                            help="Aus: Auf dem Sperrbildschirm steht nur „Es gibt etwas Neues für Sie“, der Inhalt "
                                 "erscheint erst in Ægis."),
    # E-Mail
    # E-Mails lokal abrufen und verarbeiten (aegis/mail)
    "mail_enabled": Setting("1", kind="bool", group="email", label="E-Mails vom Rechner abrufen",
                            help="Ægis liest Mails aus Apple Mail, Thunderbird, Outlook (Windows) oder einem "
                                 "Eingangsordner auf dem Mac oder PC – ohne Anmeldung am Mailserver, nur lesend – und "
                                 "teilt sie in Rechnungen und Aufgaben auf. Einrichten unter E-Mails → Quellen."),
    "mail_days": Setting("60", kind="int", group="email", label="Zeitraum beim ersten Abruf (Tage)",
                         help="So weit zurück holt Ægis Mails beim Einrichten einer Quelle. Danach kommt nur Neues."),
    "mail_include_sent": Setting("0", kind="bool", group="email", label="Auch gesendete Mails lesen",
                                 help="Aus: Papierkorb, Spam, Entwürfe und Gesendet bleiben außen vor."),
    "mail_ai_enabled": Setting("1", kind="bool", group="email", label="Mails mit KI einordnen",
                               help="Ein Sprachmodell liest Mails, die nach Rechnung oder Aufgabe aussehen, und "
                                    "erkennt Betrag, Fälligkeit und Aufgaben genauer. Dazu gehen diese Mails an den "
                                    "KI-Anbieter (oder an das lokale Modell). Aus: nur feste Regeln, nichts verlässt "
                                    "den Rechner."),
    "mail_ai_model": Setting("", group="email", label="Modell zum Einordnen",
                             help="Leer: das Standardmodell des Chats, z. B. mistral:mistral-small-latest."),
    "mail_draft_model": Setting("", group="email", label="Modell für Entwürfe",
                                help="Schreibt Antworten und neue Mails vor. Leer: das Standardmodell des Chats. Im "
                                     "Lokal-Modus schreibt immer das lokale Modell – dann verlässt keine Mail den "
                                     "Rechner."),
    "mail_auto_todos": Setting("0", kind="bool", group="email", label="Aufgaben gleich ins Aufgaben-Board",
                               help="An: Jede erkannte Aufgabe landet sofort im Aufgaben-Board. Aus: Sie stehen unter "
                                    "E-Mails → Aufgaben und lassen sich mit einem Klick übernehmen."),
    # Plaud (aegis/plaud): recordings from a Plaud recorder
    "plaud_enabled": Setting("1", kind="bool", group="aufnahmen", label="Aufnahmen von Plaud",
                             help="Jeder Nutzer verbindet sein eigenes Plaud-Konto unter Aufnahmen. Ægis liest Mitschriften und "
                                  "Zusammenfassungen, ändert bei Plaud aber nichts."),
    "plaud_interval_min": Setting("15", kind="int", group="aufnahmen", label="Abstand zwischen zwei Abrufen (Minuten)",
                                  help="So oft fragt Ægis bei Plaud nach neuen Aufnahmen. Mindestens 5."),
    "plaud_ai_enabled": Setting("1", kind="bool", group="aufnahmen", label="Aufnahmen mit KI auswerten",
                                help="Ein Sprachmodell erkennt, ob du dir To-dos diktierst, telefonierst oder in einer Besprechung sitzt, "
                                     "findet Aufgaben und schreibt Gesprächsnotiz oder Protokoll. Dazu geht die Mitschrift an den KI-Anbieter (oder an das lokale Modell)."),
    "plaud_auto_board": Setting("1", kind="bool", group="aufnahmen", label="Eigene To-dos gleich ins Aufgaben-Board",
                                help="An: Was du dir selbst als To-do diktierst, steht sofort im Aufgaben-Board. Aufgaben aus Telefonaten und "
                                     "Besprechungen bleiben Vorschläge."),
    "plaud_topics": Setting("1", kind="bool", group="aufnahmen", label="Aufnahmen zu Themen zusammenführen",
                            help="An: Aufnahmen zum selben Projekt oder Gesprächsthema kommen von selbst in einen Ordner. Ægis ordnet die Gedanken "
                                 "darin als Gedankendiagramm und schlägt nächste Schritte vor."),
    "plaud_ai_model": Setting("", group="aufnahmen", label="Modell für Aufnahmen",
                              help="Leer: das Standardmodell des Chats, z. B. mistral:mistral-small-latest. Im Lokal-Modus liest das "
                                   "lokale Modell."),
    # Desktop-Zugriff (aegis/zugriff): Mac oder PC nur nach ausdrücklicher Erlaubnis bedienen
    "zugriff_telegram": Setting("1", kind="bool", group="zugriff", label="Auch in Telegram nachfragen",
                                help="An: Jede Zugriffsanfrage kommt zusätzlich mit „Erlauben“/„Ablehnen“ in Telegram – "
                                     "so geht es auch von unterwegs. Es gilt der erste Knopfdruck. Anfragen aus "
                                     "Telegram und von KI-Mitarbeitern im Hintergrund kommen immer dorthin."),
    # Sicherheits-Überschreibung (aegis/ueberschreibung.py): nur über Einstellungen → Sicherheit, nie im Chat änderbar
    "ueberschreibung_hash": Setting("", group="intern"),  # nur der Argon2id-Hash des Admin-Passworts
    "ueberschreibung_minuten": Setting("15", kind="int", group="intern"),
    "ueberschreibung_telegram": Setting("0", kind="bool", group="intern"),
    # Terminal (aegis/terminal): echte Shell für Admins an/aus – nur über das Terminal selbst, nicht über den Chat
    "terminal_shell": Setting("an", group="intern", options=("an", "aus")),
    "smtp_host": Setting("", group="email", label="SMTP-Server"),
    "smtp_port": Setting("587", kind="int", group="email", label="Port"),
    "smtp_user": Setting("", group="email", label="Benutzername"),
    "smtp_password": Setting("", secret=True, group="email", label="Passwort"),
    "smtp_from": Setting("", group="email", label="Absenderadresse"),
    # OSINT-Recherche
    "osint_enabled": Setting("1", kind="bool", group="osint", label="OSINT-Recherche aktiv",
                             help="Recherche in öffentlichen Quellen über die Seite „Recherche“, den Chat und Telegram."),
    "osint_roles": Setting("admin,manager", kind="select", group="osint", label="Wer darf recherchieren?",
                           options=("admin", "admin,manager", "admin,manager,mitarbeiter")),
    "osint_retention_days": Setting("90", kind="int", group="osint", label="Ergebnisse löschen nach (Tagen)",
                                    help="Speicherbegrenzung nach DSGVO: Recherchen und ihr Anfrageprotokoll werden "
                                         "danach automatisch gelöscht."),
    "osint_dns_resolver": Setting("google", kind="select", group="osint", label="DNS-Dienst",
                                  options=("google", "cloudflare"),
                                  help="Über diesen Dienst laufen alle DNS-Abfragen (DNS über HTTPS)."),
    "osint_match_threshold": Setting("88", kind="int", group="osint", label="Schwelle für Sanktions-Treffer (%)",
                                     help="Ab dieser Namensähnlichkeit meldet Ægis einen möglichen Treffer. "
                                          "Niedriger = mehr Treffer zum Prüfen."),
    "osint_dossier_retention_days": Setting("365", kind="int", group="osint",
                                            label="Recherche-Akten löschen nach (Tagen ohne Änderung)",
                                            help="Akten, an denen so lange niemand gearbeitet hat, löscht Ægis "
                                                 "automatisch (Speicherbegrenzung nach DSGVO)."),
    "openregister_api_key": Setting("", secret=True, group="osint", label="OpenRegister-API-Schlüssel",
                                    help="Für Handelsregister, Bilanzkennzahlen, Gesellschafter und Insolvenzen in der "
                                         "Firmenprüfung (openregister.de – 500 Abfragepunkte im Monat kostenlos). "
                                         "Ohne Schlüssel überspringt Ægis diese Quelle."),
    "osint_register_financials": Setting("1", kind="bool", group="osint", label="Vollständige Jahresabschlüsse abrufen",
                                         help="Lädt je Firma zusätzlich die Abschlüsse mit Offenlegungsdatum und "
                                              "Abschlussprüfer (10 Abfragepunkte mehr). Aus: nur die Kennzahlen des "
                                              "Registerauszugs."),
    "osint_followup": Setting("normal", kind="select", group="osint", label="Nachrecherche bei Funden",
                              options=("aus", "normal", "gruendlich"),
                              help="Ægis verfolgt Funde weiter: Gesellschaften hinter der Firma bis zu den Personen "
                                   "dahinter, weitere Firmen der Geschäftsführung, Firmen an derselben Anschrift – und "
                                   "nach einer Personenprüfung automatisch die Firmen der Person. Normal: bis zu 2 "
                                   "Gesellschafter-Auszüge, 2 Personen und 2 Firmenprüfungen (bis zu rund 100 Abfragepunkte "
                                   "zusätzlich je Firma). Gründlich: zwei Ebenen, 4 Personen, deren frühere Firmen im "
                                   "Detail und 4 Firmenprüfungen."),
    "osint_ai_enabled": Setting("1", kind="bool", group="osint", label="KI-Analyse der Recherche",
                                help="Ein Sprachmodell sucht in den Ergebnissen nach Ungereimtheiten und formuliert "
                                     "Rückfragen. Dazu gehen die verdichteten Ergebnisse an den KI-Anbieter. Jede "
                                     "Aussage braucht einen Beleg aus der Recherche; die Risikobewertung bleibt "
                                     "regelbasiert."),
    "osint_ai_model": Setting("", group="osint", label="Modell für die KI-Analyse",
                              help="Leer: das Standardmodell des Chats. Sonst die Modellkennung Ihres Anbieters, "
                                   "z. B. mistral-large-latest – oder mit Anbieter davor, z. B. mistral:magistral-"
                                   "medium-latest, custom:mein-modell."),
    "osint_scout": Setting("1", kind="bool", group="osint", label="KI-Ermittler (selbstständige Suche)",
                           help="Nach den festen Prüfungen plant Ægis die Suche selbst: Das Hauptmodell legt Aufträge "
                                "fest (Behörden und öffentliche Stellen im Suchradius, Stellenausschreibungen, "
                                "Veröffentlichungen, Vereine, Presse), Teil-Agenten arbeiten sie gleichzeitig in eigenen "
                                "kleinen Sitzungen ab, danach legt das Hauptmodell nach. Ohne KI läuft ein fester "
                                "Suchplan. Umfang über „Nachrecherche bei Funden“."),
    "osint_scout_model": Setting("", group="osint", label="Modell für den KI-Ermittler",
                                 help="Leer: das Modell der KI-Analyse bzw. das Standardmodell des Chats. Ein kleines, "
                                      "schnelles Modell reicht – die Teil-Agenten bekommen nur kurze Textstellen."),
    "osint_scout_agents": Setting("4", kind="int", group="osint", label="Teil-Agenten gleichzeitig",
                                  help="So viele Aufträge laufen parallel (1–8). Mehr ist schneller, belastet aber "
                                       "Suchdienst und KI-Anbieter stärker."),
    "osint_scout_radius_km": Setting("25", kind="int", group="osint", label="Suchradius bei Firmen (km)",
                                     help="Um den Firmensitz sucht der KI-Ermittler Gemeinde und Behörden (Ratsbeschlüsse, "
                                          "Bauvorhaben, Förderungen). Bei Personen gilt der Umkreis aus dem Auftrag."),
    "osint_jobs_client_id": Setting("jobboerse-jobsuche", group="osint", label="Kennung der Jobbörse (Bundesagentur)",
                                    help="Öffentlich dokumentierte Kennung der Jobsuche-Schnittstelle "
                                         "(jobsuche.api.bund.dev), kein persönlicher Schlüssel. Nur ändern, wenn die "
                                         "Bundesagentur sie ändert."),
    "osint_vision_enabled": Setting("1", kind="bool", group="osint", label="KI-Bildanalyse der Website",
                                    help="Ein Bildmodell beschreibt die Fotos der Firmen-Website (Büro, Gebäude, Team, "
                                         "Produkte, Siegel) und liest Text in Bildern. Dazu gehen die Bilder an den "
                                         "KI-Anbieter. Personen werden nie identifiziert. Im Demo-Modus aus."),
    "osint_vision_model": Setting("", group="osint", label="Modell für die Bildanalyse",
                                  help="Leer: bei Mistral mistral-medium-latest, sonst das Standardmodell des Chats. "
                                       "Das Modell muss Bilder verstehen – z. B. mistral-medium-latest, "
                                       "mistral-large-latest oder mistral-small-latest."),
    "google_vision_api_key": Setting("", secret=True, group="osint", label="Google-Cloud-Vision-API-Schlüssel",
                                     help="Für die Bilder-Rückwärtssuche: Wo kommen die Fotos der Website sonst im Netz "
                                          "vor (Stockfoto-Agenturen, fremde Websites)? 1.000 Bilder im Monat frei, "
                                          "danach kostenpflichtig. Ohne Schlüssel entfällt die Rückwärtssuche."),
    "osint_reverse_max": Setting("6", kind="int", group="osint", label="Bilder je Recherche für die Rückwärtssuche",
                                 help="Ægis wählt die aussagekräftigsten Fotos (Team, Büro, Gebäude) aus. Jedes Bild "
                                      "zählt als eine Abfrage bei Google Cloud Vision."),
    "mapillary_access_token": Setting("", secret=True, group="osint", label="Mapillary-Zugangsschlüssel",
                                      help="Für Straßenfotos am Firmensitz (mapillary.com → Developers → „Register "
                                           "application“, kostenlos; der Client-Token beginnt mit MLY|). Ohne "
                                           "Schlüssel nutzt Ægis nur Panoramax und das amtliche Luftbild."),
    "windy_webcams_api_key": Setting("", secret=True, group="osint", label="Windy-Webcams-Schlüssel",
                                     help="Für das Werkzeug „Verkehrskameras“: öffentliche Verkehrs-Webcams weltweit "
                                          "(api.windy.com/keys, kostenlos). Ohne Schlüssel zeigt Ægis nur Kameras der "
                                          "offenen Quellen (London, Finnland, Singapur, Hongkong, Kalifornien, New "
                                          "York, OpenStreetMap)."),
    "verkehrskameras_schnellwahl": Setting(
        DEFAULT_CAMERA_PICKS,
        kind="textarea", group="osint", label="Verkehrskameras: Schnellwahl",
        help="Orte, die das Werkzeug „Verkehrskameras“ als Knöpfe anbietet – eine Zeile je Ort. Nur ein Name sucht im "
             "ganzen Ort, „Name | Adresse | 10 km“ im Umkreis um die Adresse."),
    "trafikverket_api_key": Setting("", secret=True, group="osint", label="Trafikverket-Schlüssel (Schweden)",
                                    help="Für das Werkzeug „Verkehrskameras“: Verkehrskameras in ganz Schweden "
                                         "(data.trafikverket.se, kostenlos)."),
    "tfnsw_api_key": Setting("", secret=True, group="osint", label="Transport-for-NSW-Schlüssel (Sydney)",
                             help="Für das Werkzeug „Verkehrskameras“: Verkehrskameras in Sydney und New South Wales "
                                  "(opendata.transport.nsw.gov.au, kostenlos)."),
    "osint_orthophoto_wms": Setting("", kind="textarea", group="osint", label="Eigene Luftbild-Dienste (WMS)",
                                    help="Ersetzt oder ergänzt die hinterlegten Dienste der Länder, eine Zeile je "
                                         "Bundesland: „Bundesland: https://… | Ebene | Lizenz | Quellenvermerk“. Nur "
                                         "die Adresse ist Pflicht; die Ebene sucht Ægis sonst selbst aus."),
    "osint_regional_press": Setting("", kind="textarea", group="osint", label="Weitere Lokalzeitungen (Domains)",
                                    help="Für die Personenprüfung durchsucht Ægis die Regionalpresse rund um den "
                                         "angegebenen Ort (je Bundesland vorbelegt). Hier lassen sich weitere Zeitungen "
                                         "ergänzen, eine Domain je Zeile, optional mit Bundesland: "
                                         "„Schleswig-Holstein: husumer-nachrichten.de“."),
    # WhatsApp-Agent
    "social_enabled": Setting("1", kind="bool", group="whatsapp", label="WhatsApp-Agent aktiv",
                              help="Eigene WhatsApp-Chats aus dem offiziellen Export auswerten: Verhaltensprofil, "
                                   "Schreibstil, Social-Dashboard und Gespräche über Kontakte. Jede Person sieht "
                                   "nur ihre eigenen Chats – auch Administratoren nicht die anderer."),
    "social_roles": Setting("admin,manager,mitarbeiter", kind="select", group="whatsapp",
                            label="Wer darf den WhatsApp-Agenten nutzen?",
                            options=("admin", "admin,manager", "admin,manager,mitarbeiter")),
    "social_transcribe": Setting("1", kind="bool", group="whatsapp", label="Sprachnachrichten transkribieren",
                                 help="Voxtral (Einstellungen → Sprache) schreibt Sprachnachrichten und die Tonspur "
                                      "von Videos mit. Die Aufnahmen gehen dafür an den Anbieter und werden von Ægis "
                                      "nicht gespeichert – nur der Text."),
    "social_max_audio": Setting("300", kind="int", group="whatsapp", label="Sprachnachrichten je Import",
                                help="Die neuesten zuerst. Jede Aufnahme kostet beim Anbieter Rechenzeit."),
    "social_vision": Setting("1", kind="bool", group="whatsapp", label="Bilder beschreiben",
                             help="Ein Bildmodell beschreibt geteilte Fotos (Ort, Anlass, Text im Bild). Personen "
                                  "werden nie identifiziert. Dazu gehen die Bilder an den KI-Anbieter."),
    "social_vision_model": Setting("", group="whatsapp", label="Modell für Bilder",
                                   help="Leer: bei Mistral mistral-medium-latest (Pixtral-Nachfolger), sonst das "
                                        "Standardmodell des Chats. Mit Anbieter davor möglich, z. B. "
                                        "mistral:mistral-small-latest."),
    "social_max_images": Setting("120", kind="int", group="whatsapp", label="Bilder je Import",
                                 help="Die neuesten zuerst."),
    "social_keep_images": Setting("1", kind="bool", group="whatsapp", label="Kleine Vorschaubilder speichern",
                                  help="Verschlüsselt, höchstens 640 Pixel, ohne Metadaten. Aus: nur die Beschreibung "
                                       "bleibt."),
    "social_ai_enabled": Setting("1", kind="bool", group="whatsapp", label="KI-Einschätzung und Antwort-Entwürfe",
                                 help="Ein Sprachmodell beschreibt Kommunikationsstil und Schreibstil und schreibt "
                                      "Entwürfe. Dazu gehen Auszüge der Chats an den KI-Anbieter. Aus: nur die "
                                      "regelbasierten Auswertungen."),
    "social_ai_model": Setting("", group="whatsapp", label="Modell für Einschätzung und Entwürfe",
                               help="Leer: das Standardmodell des Chats. Für die beste Stilnachahmung ein großes "
                                    "Modell, z. B. mistral:mistral-large-latest."),
    "social_auto": Setting("1", kind="bool", group="whatsapp", label="Chats automatisch abgleichen",
                           help="Ægis liest neue Nachrichten selbst – aus der offiziellen App „WhatsApp für Mac“ "
                                "(lokale Datenbank, alle paar Minuten, solange die Ægis-App läuft), aus einem "
                                "unverschlüsselten iPhone-Backup (Finder, unter Windows „Apple-Geräte“/iTunes) oder "
                                "aus einem Eingangsordner für Exporte. WhatsApp für Windows findet Ægis selbst, dort "
                                "sind die Chats aber verschlüsselt. Ægis "
                                "verbindet sich dabei nie mit WhatsApp. Einrichten unter WhatsApp → Automatisch."),
    "social_wellbeing": Setting("1", kind="bool", group="whatsapp", label="Bereich „Befinden“ (Selbstbeobachtung)",
                                help="Wer möchte, lässt aus den eigenen Nachrichten einen Stimmungsverlauf rechnen und "
                                     "mit den eigenen Arbeitszeiten vergleichen. Nur nach ausdrücklicher Zustimmung der "
                                     "Person, nur für sie selbst sichtbar, ohne KI-Anbieter und jederzeit löschbar."),
    # KI-Radar
    "radar_enabled": Setting("1", kind="bool", group="radar", label="KI-Radar aktiv",
                             help="Ægis prüft laufend Modell-Listen der Anbieter, Hugging Face, GitHub, Blogs und "
                                  "Changelogs und meldet neue KI-Modelle, sobald sie auftauchen."),
    "radar_roles": Setting("admin,manager,mitarbeiter", kind="select", group="radar", label="Wer sieht das KI-Radar?",
                           options=("admin", "admin,manager", "admin,manager,mitarbeiter"),
                           help="Quellen verwalten dürfen Administratoren und Teamleitungen."),
    "radar_model_interval": Setting("120", kind="int", group="radar", label="Modell-Listen prüfen alle (Sekunden)",
                                    help="Die Modell-Listen der Anbieter sind das früheste Signal. Mindestens 60 "
                                         "Sekunden. Blogs, Hugging Face und GitHub laufen im eigenen Takt (siehe "
                                         "KI-Radar → Quellen)."),
    "radar_keywords": Setting("", kind="textarea", group="radar", label="Eigene Stichwörter (immer wichtig)",
                              help="Ein Begriff je Zeile, z. B. „Voxtral“ oder „Computer Use“. Einträge mit diesen "
                                   "Wörtern gelten als wichtig und lösen eine Mitteilung aus."),
    "radar_mute": Setting("", kind="textarea", group="radar", label="Stumm schalten",
                          help="Ein Begriff je Zeile. Einträge mit diesen Wörtern nimmt das Radar nicht auf, "
                               "z. B. „embedding“ oder „GGUF“."),
    "radar_retention_days": Setting("180", kind="int", group="radar", label="Einträge löschen nach (Tagen)",
                                    help="Gemerkte Einträge und bekannte Modelle bleiben erhalten."),
    "radar_github_token": Setting("", secret=True, group="radar", label="GitHub-Token (optional)",
                                  help="Ohne Token erlaubt GitHub 60 Abfragen je Stunde – das Radar streckt dann die "
                                       "Abstände. Ein Token ohne jede Berechtigung (github.com → Settings → Developer "
                                       "settings → Fine-grained token, „Public repositories“) hebt das auf 5.000."),
    "radar_google_api_key": Setting("", secret=True, group="radar", label="Google-Gemini-API-Schlüssel (optional)",
                                    help="Für die Modell-Liste von Google (aistudio.google.com, kostenlos)."),
    "radar_xai_api_key": Setting("", secret=True, group="radar", label="xAI-API-Schlüssel (optional)",
                                 help="Für die Modell-Liste von xAI (Grok)."),
    "radar_deepseek_api_key": Setting("", secret=True, group="radar", label="DeepSeek-API-Schlüssel (optional)",
                                      help="Für die Modell-Liste von DeepSeek."),
    "radar_x_bearer_token": Setting("", secret=True, group="radar", label="X-API: Bearer-Token",
                                    help="Aus dem X-Entwicklerportal (console.x.com). Ohne Token bleiben X-Profile "
                                         "pausiert – Ægis liest X ausschließlich über die offizielle API."),
    "radar_x_monthly_posts": Setting("1000", kind="int", group="radar", label="X-API: höchstens gelesene Beiträge je Monat",
                                     help="X rechnet je gelesenem Beitrag ab. Ist die Zahl erreicht, pausiert das "
                                          "Radar die X-Profile bis zum Monatsersten."),
    "radar_x_interval": Setting("15", kind="int", group="radar", label="X-Profile prüfen alle (Minuten)",
                                help="Mindestens 5 Minuten. Abfragen ohne neue Beiträge zählen nicht auf das Monatslimit."),
    "radar_instagram_token": Setting("", secret=True, group="radar", label="Instagram-API: Zugangsschlüssel",
                                     help="Facebook-Zugangsschlüssel mit instagram_basic, instagram_manage_insights und "
                                          "pages_read_engagement (developers.facebook.com). Ohne Schlüssel bleiben "
                                          "Instagram-Profile pausiert."),
    "radar_instagram_user_id": Setting("", group="radar", label="Instagram-API: Kennung Ihres eigenen Kontos",
                                       help="Die Instagram-Kennung (17841…) Ihres eigenen Business- oder Creator-Kontos, "
                                            "über das Ægis öffentliche Profile abfragt."),
    "radar_ai_enabled": Setting("1", kind="bool", group="radar", label="Wichtige Funde auf Deutsch zusammenfassen",
                                help="Ein Sprachmodell fasst wichtige Ankündigungen in einem Satz zusammen. Dazu gehen "
                                     "Titel und Anriss an den KI-Anbieter. Im Demo-Modus aus."),
    "radar_ai_model": Setting("", group="radar", label="Modell für die Zusammenfassung",
                              help="Leer: das Standardmodell des Chats. Ein kleines Modell genügt, z. B. "
                                   "mistral:mistral-small-latest."),
    "radar_digest_time": Setting("21:00", group="radar", label="Abendbericht: Uhrzeit (Standard)",
                                 help="Wann das Abend-PDF mit den KI-Neuigkeiten des Tages kommt (HH:MM). Jede Person "
                                      "kann im KI-Radar eine eigene Uhrzeit wählen."),
    "radar_digest_timezone": Setting("Europe/Berlin", group="radar", label="Abendbericht: Zeitzone",
                                     help="Zeitzone für die Uhrzeit des Abendberichts, z. B. Europe/Berlin."),
    "radar_compare_model": Setting("Claude Opus 5.5", group="radar", label="Abendbericht: Vergleichsmodell (Standard)",
                                   help="Neue Modelle werden im Abend-PDF mit diesem Modell verglichen. Jede Person kann "
                                        "im KI-Radar ein eigenes wählen. Für Claude Opus 5.5 kennt Ægis die "
                                        "offiziellen Werte; für andere Modelle sucht es die Werte selbst."),
    "radar_compare_url": Setting("", group="radar", label="Abendbericht: Seite mit den Vergleichswerten (optional)",
                                 help="Adresse der Ankündigung des Vergleichsmodells, falls Ægis sie nicht selbst "
                                      "findet. Die Werte müssen dort wörtlich stehen."),
    "radar_digest_images": Setting("1", kind="bool", group="radar", label="Abendbericht: Bilder der Blogs übernehmen",
                                   help="Ægis lädt das Vorschaubild der verlinkten Beiträge (nur wenn robots.txt den "
                                        "Abruf erlaubt) und zeigt es mit Quelle im PDF."),
    "radar_digest_search": Setting("1", kind="bool", group="radar", label="Abendbericht: nach Benchmarks suchen",
                                   help="Stehen in der Ankündigung eines neuen Modells keine Benchmark-Werte, sucht Ægis "
                                        "über die eingestellte Websuche danach (höchstens drei Modelle je Bericht)."),
    # Feintuning lokaler Modelle (aegis/finetune)
    "finetune_enabled": Setting("1", kind="bool", group="feintuning", label="Feintuning aktiv",
                                help="Eigene lokale Modelle mit Richtlinien, Firmenwissen oder einem Charakter "
                                     "trainieren (LoRA mit MLX auf einem Mac mit Apple Silicon)."),
    "finetune_roles": Setting("admin", kind="select", group="feintuning", label="Wer darf feintunen?",
                              options=("admin", "admin,manager", "admin,manager,mitarbeiter")),
    "finetune_spread": Setting("1", kind="bool", group="feintuning", label="Fertige Modelle auf allen Rechnern",
                               help="Ein fertig trainiertes Modell (LoRA) kommt automatisch auch auf den Mac, den PC und "
                                    "die gekoppelten KI-Rechner – auch ein neu trainiertes Exemplar, das es dort schon "
                                    "gibt. So steckt überall das neueste Training drin."),
    "finetune_night_start": Setting("22:00", group="feintuning", label="Nachtplan: Beginn",
                                    help="Ab dieser Uhrzeit laufen die Trainings aus dem Nachtplan nacheinander."),
    "finetune_night_end": Setting("06:00", group="feintuning", label="Nachtplan: Ende",
                                  help="Was dann nicht fertig ist, sichert seinen genauen Stand und geht in der nächsten Nacht weiter. "
                                       "Danach kommt der Nachtbericht."),
    "finetune_heat_limit": Setting("84", kind="int", group="feintuning", label="Training: Pause ab (°C Grafikkarte)",
                                   help="Wird die Grafikkarte so heiß, ruht das Training, bis sie abgekühlt ist. Ein Mac meldet statt Grad, "
                                        "ob er sich drosselt, dann ruht es auch. 0 = keine Temperaturwache."),
    "finetune_judge": Setting("", group="feintuning", label="Prüfer nach jedem Training",
                              help="Name eines lokalen Modells, das nach jedem Training die Antworten auf die Testfragen "
                                   "bewertet, zusätzlich zur Bewertung ohne KI. Läuft nur auf den eigenen Rechnern und "
                                   "wartet, bis kein Training mehr läuft. Leer = aus."),
    "ft_installed": Setting("{}", group="intern"),  # je Gerät: welches Training in welchem Modell steckt
    "huggingface_token": Setting("", secret=True, group="feintuning", label="Hugging-Face-Schlüssel",
                                 help="Optional: für gesperrte („gated“) Datensätze und Modelle von huggingface.co "
                                      "(Settings → Access Tokens, Leserechte genügen). Öffentliche Datensätze gehen "
                                      "ohne Schlüssel."),
    # Verbrauch & Kosten (aegis/usage.py) – eigene Seite #/verbrauch
    "usage_budget_eur": Setting("0", kind="float", group="intern"),
    "usage_budget_action": Setting("warnen", group="intern"),  # warnen | lokal (bei 100 % in den Lokal-Modus)
    "usage_budget_warned": Setting("", group="intern"),  # „2026-11:80“ – je Monat jede Stufe nur einmal
    "usage_prices": Setting("{}", group="intern"),  # eigene Preise je Modell: {"modell": [ein, aus]} € je 1 Mio.
    # intern
    "disabled_tools": Setting("[]", group="intern"),
    "team_seeded": Setting("0", group="intern"),  # Rechercheagentin Vera einmal angelegt (gelöscht bleibt gelöscht)
    "team_seeded_kai": Setting("0", group="intern"),  # Coding-Agent Kai einmal angelegt
    "team_upgrade": Setting("0", group="intern"),  # Stufe des Upgrades bestehender KI-Mitarbeiter (team/service.py)
    "team_code_secret": Setting("", secret=True, group="intern"),  # signiert die HTML-Vorschau des Coding-Agents
    "osint_disabled_sources": Setting("[]", group="intern"),
    "push_vapid_key": Setting("", secret=True, group="intern"),
}


class Core:
    def __init__(self, config: Config):
        self.config = config
        config.data_dir.mkdir(parents=True, exist_ok=True)
        self.keys = KeyRing.load(config.data_dir)
        imported = apply_pending(config.data_dir)  # nach einem Absturz mitten im Umzug: zu Ende bringen
        if imported:
            log.info("Übernommene Daten eingesetzt (Ægis %s).", imported.get("source_version", "?"))
        self.db = Database(config.data_dir / "aegis.db", self.keys.derive("db:main"), MAIN_SCHEMA)
        self._migrate()
        # Wird in app.py gesetzt (vermeidet Importzyklen)
        self.kb: Any = None
        self.telegram: Any = None
        self.push = PushService(self)
        self.sync = SyncService(self)  # Abgleich Mac ↔ Pi (aegis/sync.py)
        self.radar: Any = None  # KI-Radar (aegis/radar), in app.py gesetzt
        self.finetune: Any = None  # Feintuning lokaler Modelle (aegis/finetune), in app.py gesetzt
        self.loops = Loops()  # background loops with a pulse (aegis/hintergrund.py), started in app.py
        self.errors = ErrorLog()
        self.http_transport: Any = None  # Tests können hier einen Mock-Transport setzen

    def reopen(self, adopt: bool = False) -> None:
        """Datenbanken nach einem Umzug neu öffnen – ohne Neustart des Dienstes (aegis/migration.py).

        ``adopt``: Die neuen Daten stammen von einem anderen Gerät. Gleicht es ab, bekommt dieses Gerät eine eigene
        Kennung, bevor irgendetwas Neues entsteht – sonst vergäben beide dieselben Kennungen."""
        from .agent.skills import seed_skills

        store = type(self.kb) if self.kb is not None else None
        if self.kb is not None:
            self.kb.close()
        self.db.close()
        apply_pending(self.config.data_dir)
        self.db = Database(self.config.data_dir / "aegis.db", self.keys.derive("db:main"), MAIN_SCHEMA)
        self._migrate()
        self.push.reset()  # übernommene Daten bringen ihren eigenen Mitteilungs-Schlüssel mit
        if store is not None:
            self.kb = store(self)
        if adopt and is_prepared(self.db):
            self.sync.adopt()
        seed_skills(self)
        if self.radar is not None:
            self.radar.seed()

    def _migrate(self) -> None:
        """Spalten, die nach der ersten Version hinzugekommen sind, in bestehenden Datenbanken ergänzen."""
        columns = {row["name"] for row in self.db.q("PRAGMA table_info(trading_positionen)")}
        for name in ("strategie", "wal", "ersteller", "kette"):  # Trading 0.78.0: Einstiegsart, kopierte Wallet, Scan
            if columns and name not in columns:
                self.db.x(f"ALTER TABLE trading_positionen ADD COLUMN {name} TEXT NOT NULL DEFAULT ''")
        columns = {row["name"] for row in self.db.q("PRAGMA table_info(terminal_hosts)")}
        if columns and "password" not in columns:  # Server-Skills (0.74.0): Passwort, AES-256-GCM-verschlüsselt
            self.db.x("ALTER TABLE terminal_hosts ADD COLUMN password TEXT NOT NULL DEFAULT ''")
        columns = {row["name"] for row in self.db.q("PRAGMA table_info(skills)")}
        for name in ("kind", "config"):  # Server-Skills (0.74.0): Art des Skills und hinterlegte Befehle
            if columns and name not in columns:
                self.db.x(f"ALTER TABLE skills ADD COLUMN {name} TEXT NOT NULL DEFAULT ''")
        if columns and "extra" not in columns:  # Skill-Editor (0.75.0): Eingaben, Ressourcen, Konnektoren, Rechte …
            self.db.x("ALTER TABLE skills ADD COLUMN extra TEXT NOT NULL DEFAULT ''")
        if columns and "updated_at" not in columns:
            self.db.x("ALTER TABLE skills ADD COLUMN updated_at REAL NOT NULL DEFAULT 0")
        columns = {row["name"] for row in self.db.q("PRAGMA table_info(radar_prefs)")}
        for name, default in (("delivery", "''"), ("digest_time", "''"), ("compare", "''"), ("digest_day", "''")):
            if columns and name not in columns:  # KI-Radar-Abendbericht (0.84.0)
                self.db.x(f"ALTER TABLE radar_prefs ADD COLUMN {name} TEXT NOT NULL DEFAULT {default}")
        columns = {row["name"] for row in self.db.q("PRAGMA table_info(ui_prefs)")}
        if columns and "sprache" not in columns:  # Interface language per user (0.91.0, nightly list L1)
            self.db.x("ALTER TABLE ui_prefs ADD COLUMN sprache TEXT NOT NULL DEFAULT ''")
        if columns and "winter" not in columns:  # Winter look (0.161.0)
            self.db.x("ALTER TABLE ui_prefs ADD COLUMN winter TEXT NOT NULL DEFAULT 'an'")
        columns = {row["name"] for row in self.db.q("PRAGMA table_info(recordings)")}
        for name, default in (("kind", "''"), ("kind_by", "''"), ("kind_why", "''"), ("report", "'{}'"), ("topic_id", "''"), ("topic_by", "''")):
            if columns and name not in columns:  # Kinds of recordings (0.165.0), topics (0.166.0)
                self.db.x(f"ALTER TABLE recordings ADD COLUMN {name} TEXT NOT NULL DEFAULT {default}")
        if columns and "sorted" not in columns:
            self.db.x("ALTER TABLE recordings ADD COLUMN sorted INTEGER NOT NULL DEFAULT 0")
        columns = {row["name"] for row in self.db.q("PRAGMA table_info(recording_tasks)")}
        for name in ("mine", "auto"):
            if columns and name not in columns:
                self.db.x(f"ALTER TABLE recording_tasks ADD COLUMN {name} INTEGER NOT NULL DEFAULT 0")
        columns = {row["name"] for row in self.db.q("PRAGMA table_info(netz_kanten)")}
        if columns and "quelle" not in columns:  # Knowledge graph from WhatsApp chats (0.158.0)
            self.db.x("ALTER TABLE netz_kanten ADD COLUMN quelle TEXT NOT NULL DEFAULT ''")
        columns = {row["name"] for row in self.db.q("PRAGMA table_info(netz_prefs)")}
        for name, default in (("whatsapp", 0), ("wa_lauf", 0), ("wa_offen", 0), ("aufnahmen", 1), ("rec_alle", 0)):  # recordings: 0.167.0
            if columns and name not in columns:
                self.db.x(f"ALTER TABLE netz_prefs ADD COLUMN {name} INTEGER NOT NULL DEFAULT {default}")
        columns = {row["name"] for row in self.db.q("PRAGMA table_info(attachments)")}
        if "meta" not in columns:
            self.db.x("ALTER TABLE attachments ADD COLUMN meta TEXT NOT NULL DEFAULT ''")
        columns = {row["name"] for row in self.db.q("PRAGMA table_info(conversations)")}
        if "dossier_id" not in columns:  # Gespräche zu einer Recherche-Akte
            self.db.x("ALTER TABLE conversations ADD COLUMN dossier_id TEXT")
        if "social_contact_id" not in columns:  # Gespräche über einen WhatsApp-Kontakt
            self.db.x("ALTER TABLE conversations ADD COLUMN social_contact_id TEXT")
        if "kb_focus" not in columns:  # Datenbank-Routing: Person/Thema, um die es zuletzt ging
            self.db.x("ALTER TABLE conversations ADD COLUMN kb_focus TEXT NOT NULL DEFAULT ''")
        if "agent_id" not in columns:  # KI-Team (0.49.0): Gespräch mit einem KI-Mitarbeiter
            self.db.x("ALTER TABLE conversations ADD COLUMN agent_id TEXT NOT NULL DEFAULT ''")
        columns = {row["name"] for row in self.db.q("PRAGMA table_info(mail_messages)")}
        for name in ("reply_to", "refs"):  # E-Mail-Entwürfe: Antwortadresse und Verlauf
            if columns and name not in columns:
                self.db.x(f"ALTER TABLE mail_messages ADD COLUMN {name} TEXT NOT NULL DEFAULT ''")
        columns = {row["name"] for row in self.db.q("PRAGMA table_info(knowledge_bases)")}
        for name, ddl in (("persons", "TEXT NOT NULL DEFAULT '[]'"), ("keywords", "TEXT NOT NULL DEFAULT '[]'"),
                          ("scope", "TEXT NOT NULL DEFAULT 'auto'"), ("auto_file", "INTEGER NOT NULL DEFAULT 1")):
            if name not in columns:  # Datenbank-Routing (0.23.0)
                self.db.x(f"ALTER TABLE knowledge_bases ADD COLUMN {name} {ddl}")
        if "indexing" not in columns:  # Lokal oder per API indexieren (2026-11-28): bisher alles wie eingestellt
            self.db.x("ALTER TABLE knowledge_bases ADD COLUMN indexing TEXT NOT NULL DEFAULT 'api'")
        columns = {row["name"] for row in self.db.q("PRAGMA table_info(local_hosts)")}
        for name, ddl in (("kind", "TEXT NOT NULL DEFAULT 'ollama'"), ("token", "TEXT NOT NULL DEFAULT ''")):
            if columns and name not in columns:  # Ægis KI-Rechner (0.32.0): Art und Zugangsschlüssel (AES-256-GCM)
                self.db.x(f"ALTER TABLE local_hosts ADD COLUMN {name} {ddl}")
        columns = {row["name"] for row in self.db.q("PRAGMA table_info(ft_examples)")}
        if columns and "split" not in columns:  # Feintuning: Testfragen (0.26+)
            self.db.x("ALTER TABLE ft_examples ADD COLUMN split TEXT NOT NULL DEFAULT ''")
        if columns and "extra" not in columns:  # Feintuning: Werkzeug-Abläufe (Tool Calling, 0.44.0)
            self.db.x("ALTER TABLE ft_examples ADD COLUMN extra TEXT NOT NULL DEFAULT ''")
        self._migrate_default_model()
        self._migrate_camera_picks()
        # Frühere Firmenquellen (North Data, Eulerpool) gibt es nicht mehr – ihre Schlüssel werden nicht aufbewahrt
        self.db.x("DELETE FROM settings WHERE key IN ('northdata_api_key', 'eulerpool_api_key')")

    def _migrate_default_model(self) -> None:
        """Einmalig (0.56.0): Stand noch der alte Standard „mistral-large-latest“ bei Mistral, gilt jetzt Ministral 3 14B
        (2026-11-30). Eigene Wahl bleibt unangetastet."""
        if self.db.val("SELECT value FROM settings WHERE key = 'model_default_migrated'") is not None:
            return
        if self.db.val("SELECT value FROM settings WHERE key = 'llm_model'") == OLD_DEFAULT_MODEL \
                and (self.db.val("SELECT value FROM settings WHERE key = 'llm_provider'") or "mistral") == "mistral":
            self.set("llm_model", DEFAULT_MODEL)
            log.info("Standard-Modell auf %s umgestellt", DEFAULT_MODEL)
        listed = self.db.val("SELECT value FROM settings WHERE key = 'mistral_models'")
        if listed is not None and DEFAULT_MODEL not in listed:  # im Chat wählbar machen
            self.set("mistral_models", ", ".join([DEFAULT_MODEL] + [p.strip() for p in listed.split(",") if p.strip()]))
        self.set("model_default_migrated", "1")

    def _migrate_camera_picks(self) -> None:
        """Once (0.153.0): the default quick picks changed. An installation already in use that never edited them keeps
        the previous list as its own choice; a new one starts with the new default."""
        if self.db.val("SELECT value FROM settings WHERE key = 'camera_picks_migrated'") is not None:
            return
        if self.db.val("SELECT value FROM settings WHERE key = 'verkehrskameras_schnellwahl'") is None \
                and self.db.val("SELECT COUNT(*) FROM users"):
            self.set("verkehrskameras_schnellwahl", OLD_CAMERA_PICKS)
        self.set("camera_picks_migrated", "1")

    # --- Einstellungen ----------------------------------------------------
    def get(self, key: str) -> str:
        spec = SETTINGS[key]
        value = self.db.val("SELECT value FROM settings WHERE key = ?", (key,))
        if value is None:
            return spec.default
        if spec.secret and value:
            return self.keys.decrypt(value)
        return value

    def get_bool(self, key: str) -> bool:
        return self.get(key) == "1"

    def get_int(self, key: str, fallback: int = 0) -> int:
        try:
            return int(self.get(key))
        except ValueError:
            return fallback

    def get_float(self, key: str, fallback: float = 0.0) -> float:
        try:
            return float(self.get(key).replace(",", "."))
        except ValueError:
            return fallback

    def set(self, key: str, value: str, user_id: int | None = None) -> None:
        spec = SETTINGS[key]
        stored = self.keys.encrypt(value) if spec.secret and value else value
        self.db.x(
            "INSERT INTO settings(key, value, updated_at, updated_by) VALUES(?,?,?,?) "
            "ON CONFLICT(key) DO UPDATE SET value = excluded.value, "
            "updated_at = excluded.updated_at, updated_by = excluded.updated_by",
            (key, stored, now(), user_id),
        )

    def get_list(self, key: str) -> list[str]:
        return [p.strip() for p in self.get(key).replace("\n", ",").split(",") if p.strip()]

    def disabled_tools(self) -> set[str]:
        try:
            return set(json.loads(self.get("disabled_tools")))
        except (ValueError, TypeError):
            return set()

    def base_url(self) -> str:
        return self.get("public_base_url").rstrip("/")

    # --- Protokoll & Benachrichtigungen ------------------------------------
    def audit(self, action: str, detail: str = "", user: dict | None = None, ip: str = "") -> None:
        self.db.x(
            "INSERT INTO audit_log(ts, user_id, actor, action, detail, ip) VALUES(?,?,?,?,?,?)",
            (now(), user["id"] if user else None, user["email"] if user else "", action, detail[:500], ip),
        )

    def notify(self, user_id: int, text: str, link: str = "", push: bool = True, title: str = "Ægis",
               urgent: bool = False) -> None:
        """Benachrichtigung in Ægis (Glocke), als Mitteilung auf alle Geräte des Nutzers und – mit
        `push=True` – in Telegram (`push=False`, wenn Telegram die Nachricht ohnehin ausführlich bekommt)."""
        self.db.x(
            "INSERT INTO notifications(user_id, text, link, created_at) VALUES(?,?,?,?)",
            (user_id, text, link, now()),
        )
        try:
            self.push.send(user_id, text, link, title=title, urgent=urgent)
        except Exception:  # noqa: BLE001 – eine Mitteilung darf nie die eigentliche Aktion scheitern lassen
            log.exception("Mitteilung an Nutzer %s", user_id)
        if push and self.telegram is not None:
            self.telegram.push(user_id, text)

    # --- Nutzer -----------------------------------------------------------
    def user_by_id(self, user_id: int) -> dict | None:
        return self.db.one("SELECT * FROM users WHERE id = ?", (user_id,))

    def find_user(self, ref: str) -> dict | None:
        """Sucht aktive Nutzer per E-Mail oder (eindeutigem) Namen."""
        ref = (ref or "").strip()
        if not ref:
            return None
        user = self.db.one("SELECT * FROM users WHERE email = ? AND active = 1", (ref,))
        if user:
            return user
        rows = self.db.q(
            "SELECT * FROM users WHERE active = 1 AND lower(name) LIKE ?", (f"%{ref.lower()}%",)
        )
        return rows[0] if len(rows) == 1 else None

    def close(self) -> None:
        self.push.close()
        if self.kb is not None:
            self.kb.close()
        self.db.close()


def public_user(user: dict) -> dict:
    """Nutzerdaten ohne Passwort-Hash für API-Antworten."""
    return {
        "id": user["id"],
        "email": user["email"],
        "name": user["name"],
        "role": user["role"],
        "department": user.get("department", ""),
        "active": bool(user["active"]),
        "telegram_linked": bool(user.get("telegram_chat_id")),
        "telegram_username": user.get("telegram_username") or "",
        "created_at": user["created_at"],
        "last_login_at": user.get("last_login_at"),
    }
