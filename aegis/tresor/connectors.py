"""Konnektoren (2026-12-10).

Ein Konnektor verbindet Ægis mit einem Dienst. Die Zugangsdaten (Passwort, Token, Webhook-Adresse) liegen im Tresor
(``vault.py``), alles andere (Adresse, Server, Standard-Kanal) in ``connectors.config``. Der Agent ruft einen
Konnektor über das Werkzeug ``konnektor`` mit einer der hier beschriebenen Aktionen auf – die Zugangsdaten setzt erst
dieses Modul in die Anfrage ein, das Modell sieht sie nie.

Aktionen sind deklarativ beschrieben (``http``: Methode, Pfad, Abfrage, JSON-Körper mit ``{platzhaltern}``); Gmail und
E-Mail laufen über IMAP/SMTP. „Eigene API“ erlaubt beliebige Anfragen – aber nur an die eingetragene Adresse.
Schreibende Aktionen (``write``) fragen vorher zurück, solange „Vor dem Senden nachfragen“ an ist.
"""
from __future__ import annotations

import asyncio
import email
import email.policy
import imaplib
import json
import re
import secrets
import smtplib
import ssl
from email.message import EmailMessage
from typing import Any
from urllib.parse import quote, urlparse

import httpx

from ..core import Core
from ..db import now
from . import vault

MAX_RESULT = 7000


class ConnectorError(Exception):
    pass


def _f(key: str, label: str, secret: bool = False, placeholder: str = "", help: str = "", kind: str = "text",
       required: bool = True, options: list | None = None, default: Any = None) -> dict:
    out = {"key": key, "label": label, "secret": secret, "placeholder": placeholder, "help": help, "type": kind,
           "required": required}
    if options:
        out["options"] = options
    if default is not None:
        out["default"] = default
    return out


def _p(desc: str, required: bool = False, kind: str = "string") -> dict:
    return {"type": kind, "description": desc, "required": required}


_MAIL_ACTIONS = [
    {"id": "posteingang", "label": "Posteingang ansehen", "desc": "Die neuesten E-Mails (Absender, Betreff, Datum).",
     "params": {"anzahl": _p("Wie viele (1–25, Standard 10)", kind="integer"), "nur_ungelesen": _p("Nur ungelesene", kind="boolean"),
                "ordner": _p("Ordner, Standard INBOX")}},
    {"id": "suchen", "label": "E-Mails suchen", "desc": "Suche nach Absender, Betreff oder Text.",
     "params": {"suche": _p("Suchbegriff, bei Gmail auch Gmail-Suche wie from:anna has:attachment", True),
                "anzahl": _p("Wie viele (1–25)", kind="integer")}},
    {"id": "lesen", "label": "E-Mail lesen", "desc": "Den Text einer E-Mail (Nummer aus Posteingang/Suche).",
     "params": {"nummer": _p("Nummer (uid) der E-Mail", True)}},
    {"id": "senden", "label": "E-Mail senden", "desc": "Eine E-Mail verschicken.", "write": True,
     "params": {"an": _p("Empfänger (mehrere mit Komma)", True), "betreff": _p("Betreff", True), "text": _p("Text", True),
                "cc": _p("Kopie an")}},
]

CATALOG: list[dict] = [
    {"type": "gmail", "name": "Gmail", "icon": "gmail", "category": "Kommunikation",
     "description": "E-Mails lesen, suchen und senden – mit einem App-Passwort, ohne Google-Cloud-Projekt.",
     "fields": [_f("email", "Gmail-Adresse", placeholder="name@gmail.com"),
                _f("app_password", "App-Passwort", True, "abcd efgh ijkl mnop",
                   "Google-Konto → Sicherheit → Bestätigung in zwei Schritten → App-Passwörter. 16 Zeichen.")],
     "help_url": "https://myaccount.google.com/apppasswords", "mail": {"imap": "imap.gmail.com", "smtp": "smtp.gmail.com"},
     "actions": _MAIL_ACTIONS, "test": "posteingang"},
    {"type": "email", "name": "E-Mail (IMAP/SMTP)", "icon": "email", "category": "Kommunikation",
     "description": "Jedes Postfach mit IMAP und SMTP – GMX, Web.de, iCloud, IONOS, eigener Server.",
     "fields": [_f("email", "E-Mail-Adresse", placeholder="ich@firma.de"),
                _f("imap_host", "IMAP-Server", placeholder="imap.gmx.net"),
                _f("smtp_host", "SMTP-Server", placeholder="mail.gmx.net"),
                _f("smtp_port", "SMTP-Port", placeholder="587", required=False, default="587"),
                _f("username", "Benutzername (falls anders als die Adresse)", required=False),
                _f("password", "Passwort / App-Passwort", True)],
     "mail": True, "actions": _MAIL_ACTIONS, "test": "posteingang"},
    {"type": "slack", "name": "Slack", "icon": "slack", "category": "Kommunikation",
     "description": "Nachrichten in Kanäle schreiben und Kanäle lesen – mit einem Bot-Token.",
     "fields": [_f("token", "Bot-Token", True, "xoxb-…", "api.slack.com/apps → App anlegen → OAuth & Permissions → "
                   "Scopes chat:write, channels:read, channels:history → installieren."),
                _f("channel", "Standard-Kanal", placeholder="#allgemein", required=False)],
     "help_url": "https://api.slack.com/apps", "base": "https://slack.com/api", "auth": {"type": "bearer", "field": "token"},
     "ok_field": "ok",
     "actions": [
         {"id": "nachricht", "label": "Nachricht senden", "write": True, "desc": "Eine Nachricht in einen Kanal schreiben.",
          "params": {"kanal": _p("Kanal-ID oder #name, sonst Standard-Kanal"), "text": _p("Nachricht", True)},
          "http": {"method": "POST", "path": "/chat.postMessage", "json": {"channel": "{kanal|channel}", "text": "{text}"}}},
         {"id": "kanaele", "label": "Kanäle auflisten", "desc": "Öffentliche Kanäle des Arbeitsbereichs.",
          "params": {}, "http": {"method": "GET", "path": "/conversations.list", "query": {"limit": "100", "exclude_archived": "true"}},
          "pick": {"channels": ["id", "name", "num_members"]}},
         {"id": "verlauf", "label": "Kanal lesen", "desc": "Die letzten Nachrichten eines Kanals (Kanal-ID).",
          "params": {"kanal": _p("Kanal-ID, z. B. C0123ABC", True), "anzahl": _p("Wie viele (Standard 20)", kind="integer")},
          "http": {"method": "GET", "path": "/conversations.history", "query": {"channel": "{kanal}", "limit": "{anzahl|20}"}},
          "pick": {"messages": ["user", "text", "ts"]}}], "test": "kanaele"},
    {"type": "discord", "name": "Discord", "icon": "discord", "category": "Kommunikation",
     "description": "Nachrichten über einen Webhook in einen Discord-Kanal schicken.",
     "fields": [_f("webhook", "Webhook-Adresse", True, "https://discord.com/api/webhooks/…",
                   "Kanal-Einstellungen → Integrationen → Webhooks → Neuer Webhook → URL kopieren.")],
     "auth": {"type": "url", "field": "webhook"},
     "actions": [{"id": "nachricht", "label": "Nachricht senden", "write": True, "desc": "Nachricht in den Kanal.",
                  "params": {"text": _p("Nachricht (bis 2000 Zeichen)", True), "name": _p("Absendername, Standard Ægis")},
                  "http": {"method": "POST", "path": "", "json": {"content": "{text}", "username": "{name|Ægis}"}}}]},
    {"type": "notion", "name": "Notion", "icon": "notion", "category": "Produktivität",
     "description": "Seiten und Datenbanken durchsuchen, lesen und neue Seiten anlegen.",
     "fields": [_f("token", "Integrations-Token", True, "ntn_…", "notion.so/my-integrations → Neue Integration → "
                   "Token kopieren. Danach die Seiten mit der Integration teilen (… → Verbindungen).")],
     "help_url": "https://www.notion.so/my-integrations", "base": "https://api.notion.com/v1",
     "auth": {"type": "bearer", "field": "token"}, "headers": {"Notion-Version": "2022-06-28"},
     "actions": [
         {"id": "suchen", "label": "Suchen", "desc": "Seiten und Datenbanken finden.", "params": {"suche": _p("Suchbegriff")},
          "http": {"method": "POST", "path": "/search", "json": {"query": "{suche|}", "page_size": 10}},
          "pick": {"results": ["id", "object", "url", "properties.title", "properties.Name"]}},
         {"id": "seite_lesen", "label": "Seite lesen", "desc": "Inhalt (Blöcke) einer Seite.",
          "params": {"seite": _p("Seiten-ID", True)}, "http": {"method": "GET", "path": "/blocks/{seite}/children",
                                                                "query": {"page_size": "100"}}},
         {"id": "seite_anlegen", "label": "Seite anlegen", "write": True, "desc": "Neue Unterseite mit Text.",
          "params": {"eltern": _p("ID der übergeordneten Seite", True), "titel": _p("Titel", True), "text": _p("Inhalt")},
          "http": {"method": "POST", "path": "/pages", "json": {
              "parent": {"page_id": "{eltern}"},
              "properties": {"title": {"title": [{"text": {"content": "{titel}"}}]}},
              "children": [{"object": "block", "type": "paragraph",
                            "paragraph": {"rich_text": [{"type": "text", "text": {"content": "{text|}"}}]}}]}},
          "pick": {"": ["id", "url"]}}], "test": "suchen"},
    {"type": "github", "name": "GitHub", "icon": "github", "category": "Entwicklung",
     "description": "Repositories und Issues ansehen, Issues anlegen.",
     "fields": [_f("token", "Persönliches Zugangs-Token", True, "github_pat_…",
                   "github.com/settings/tokens → Fine-grained token, nur die nötigen Repositories und Rechte.")],
     "help_url": "https://github.com/settings/personal-access-tokens", "base": "https://api.github.com",
     "auth": {"type": "bearer", "field": "token"},
     "headers": {"Accept": "application/vnd.github+json", "X-GitHub-Api-Version": "2022-11-28"},
     "actions": [
         {"id": "repos", "label": "Repositories", "desc": "Eigene Repositories.", "params": {},
          "http": {"method": "GET", "path": "/user/repos", "query": {"per_page": "30", "sort": "updated"}},
          "pick": {"": ["full_name", "private", "open_issues_count", "updated_at"]}},
         {"id": "issues", "label": "Issues", "desc": "Offene Issues eines Repositories.",
          "params": {"repo": _p("besitzer/name", True)},
          "http": {"method": "GET", "path": "/repos/{repo}/issues", "query": {"state": "open", "per_page": "20"}},
          "pick": {"": ["number", "title", "user.login", "created_at", "html_url"]}},
         {"id": "issue_anlegen", "label": "Issue anlegen", "write": True, "desc": "Neues Issue.",
          "params": {"repo": _p("besitzer/name", True), "titel": _p("Titel", True), "text": _p("Beschreibung")},
          "http": {"method": "POST", "path": "/repos/{repo}/issues", "json": {"title": "{titel}", "body": "{text|}"}},
          "pick": {"": ["number", "html_url"]}}], "test": "repos"},
    {"type": "todoist", "name": "Todoist", "icon": "todoist", "category": "Produktivität",
     "description": "Aufgaben ansehen und anlegen.",
     "fields": [_f("token", "API-Token", True, "", "Todoist → Einstellungen → Integrationen → Entwickler → API-Token.")],
     "base": "https://api.todoist.com/api/v1", "auth": {"type": "bearer", "field": "token"},
     "actions": [
         {"id": "aufgaben", "label": "Aufgaben", "desc": "Offene Aufgaben.", "params": {"filter": _p("Filter, z. B. today")},
          "http": {"method": "GET", "path": "/tasks", "query": {"filter": "{filter|}"}},
          "pick": {"results": ["id", "content", "due.string", "priority"]}},
         {"id": "aufgabe_anlegen", "label": "Aufgabe anlegen", "write": True, "desc": "Neue Aufgabe.",
          "params": {"inhalt": _p("Aufgabe", True), "faellig": _p("Fälligkeit in Worten, z. B. morgen 9 Uhr")},
          "http": {"method": "POST", "path": "/tasks", "json": {"content": "{inhalt}", "due_string": "{faellig|}",
                                                                 "due_lang": "de"}}, "pick": {"": ["id", "content", "url"]}}],
     "test": "aufgaben"},
    {"type": "trello", "name": "Trello", "icon": "trello", "category": "Produktivität",
     "description": "Boards ansehen und Karten anlegen.",
     "fields": [_f("key", "API-Key", True), _f("token", "Token", True, help="trello.com/power-ups/admin → API-Key, "
                                                                            "dort auch den Token erzeugen.")],
     "base": "https://api.trello.com/1", "auth": {"type": "query", "params": {"key": "key", "token": "token"}},
     "actions": [
         {"id": "boards", "label": "Boards", "desc": "Eigene Boards.", "params": {},
          "http": {"method": "GET", "path": "/members/me/boards", "query": {"fields": "name,url"}}},
         {"id": "listen", "label": "Listen eines Boards", "desc": "Listen (Spalten) eines Boards.",
          "params": {"board": _p("Board-ID", True)}, "http": {"method": "GET", "path": "/boards/{board}/lists"},
          "pick": {"": ["id", "name"]}},
         {"id": "karte_anlegen", "label": "Karte anlegen", "write": True, "desc": "Neue Karte in einer Liste.",
          "params": {"liste": _p("Listen-ID", True), "titel": _p("Titel", True), "text": _p("Beschreibung")},
          "http": {"method": "POST", "path": "/cards", "query": {"idList": "{liste}", "name": "{titel}", "desc": "{text|}"}},
          "pick": {"": ["id", "shortUrl"]}}], "test": "boards"},
    {"type": "homeassistant", "name": "Home Assistant", "icon": "homeassistant", "category": "Zuhause",
     "description": "Zustände abfragen und Geräte schalten (Licht, Heizung, Szenen …).",
     "fields": [_f("url", "Adresse", placeholder="http://homeassistant.local:8123"),
                _f("token", "Langlebiges Zugangs-Token", True, help="Home Assistant → Profil → Sicherheit → "
                                                                    "Langlebige Zugangs-Tokens.")],
     "base": "{url}/api", "auth": {"type": "bearer", "field": "token"},
     "actions": [
         {"id": "zustand", "label": "Zustand abfragen", "desc": "Zustand einer Entität, z. B. light.wohnzimmer.",
          "params": {"entitaet": _p("Entitäts-ID", True)}, "http": {"method": "GET", "path": "/states/{entitaet}"},
          "pick": {"": ["entity_id", "state", "attributes.friendly_name", "last_changed"]}},
         {"id": "entitaeten", "label": "Entitäten auflisten", "desc": "Alle Entitäten mit Zustand.",
          "params": {"bereich": _p("Nur dieser Bereich, z. B. light, sensor")},
          "http": {"method": "GET", "path": "/states"}, "pick": {"": ["entity_id", "state", "attributes.friendly_name"]},
          "filter_prefix": "bereich"},
         {"id": "dienst", "label": "Dienst ausführen", "write": True, "desc": "Z. B. light/turn_on für light.flur.",
          "params": {"dienst": _p("bereich/dienst, z. B. light/turn_on", True), "entitaet": _p("Entitäts-ID", True)},
          "http": {"method": "POST", "path": "/services/{dienst}", "json": {"entity_id": "{entitaet}"}, "raw_path": True}}],
     "test": "entitaeten"},
    {"type": "kalender", "name": "Google Kalender (iCal)", "icon": "googlecalendar", "category": "Produktivität",
     "description": "Termine lesen – über die geheime iCal-Adresse eines Kalenders (nur lesen).",
     "fields": [_f("ical", "Geheime Adresse im iCal-Format", True, "https://calendar.google.com/calendar/ical/…/basic.ics",
                   "Google Kalender → Einstellungen des Kalenders → Kalender integrieren → Geheime Adresse im iCal-Format.")],
     "actions": [{"id": "termine", "label": "Termine", "desc": "Kommende Termine.",
                  "params": {"tage": _p("Wie viele Tage voraus (Standard 7)", kind="integer")}}], "test": "termine"},
    {"type": "airtable", "name": "Airtable", "icon": "airtable", "category": "Produktivität",
     "description": "Datensätze einer Tabelle lesen und anlegen.",
     "fields": [_f("token", "Persönliches Zugangs-Token", True, "pat…"), _f("base", "Base-ID", placeholder="app…")],
     "base": "https://api.airtable.com/v0/{base}", "auth": {"type": "bearer", "field": "token"},
     "actions": [
         {"id": "datensaetze", "label": "Datensätze", "desc": "Datensätze einer Tabelle.",
          "params": {"tabelle": _p("Tabellenname", True), "anzahl": _p("Wie viele (Standard 20)", kind="integer")},
          "http": {"method": "GET", "path": "/{tabelle}", "query": {"maxRecords": "{anzahl|20}"}}},
         {"id": "anlegen", "label": "Datensatz anlegen", "write": True, "desc": "Neuer Datensatz (Felder als Objekt).",
          "params": {"tabelle": _p("Tabellenname", True), "felder": _p("Felder, z. B. {\"Name\": \"Anna\"}", True, "object")},
          "http": {"method": "POST", "path": "/{tabelle}", "json": {"fields": "{felder}"}}}], "test": None},
    {"type": "hubspot", "name": "HubSpot", "icon": "hubspot", "category": "Vertrieb",
     "description": "Kontakte im CRM ansehen und anlegen.",
     "fields": [_f("token", "Private-App-Token", True, "pat-eu1-…")],
     "base": "https://api.hubapi.com", "auth": {"type": "bearer", "field": "token"},
     "actions": [
         {"id": "kontakte", "label": "Kontakte", "desc": "Die neuesten Kontakte.", "params": {},
          "http": {"method": "GET", "path": "/crm/v3/objects/contacts", "query": {"limit": "20",
                                                                                  "properties": "firstname,lastname,email,company"}},
          "pick": {"results": ["id", "properties.firstname", "properties.lastname", "properties.email", "properties.company"]}},
         {"id": "kontakt_anlegen", "label": "Kontakt anlegen", "write": True, "desc": "Neuer Kontakt.",
          "params": {"email": _p("E-Mail", True), "vorname": _p("Vorname"), "nachname": _p("Nachname"), "firma": _p("Firma")},
          "http": {"method": "POST", "path": "/crm/v3/objects/contacts", "json": {"properties": {
              "email": "{email}", "firstname": "{vorname|}", "lastname": "{nachname|}", "company": "{firma|}"}}}}],
     "test": "kontakte"},
    {"type": "shopify", "name": "Shopify", "icon": "shopify", "category": "Vertrieb",
     "description": "Bestellungen und Produkte des eigenen Shops ansehen.",
     "fields": [_f("shop", "Shop-Adresse", placeholder="mein-shop.myshopify.com"),
                _f("token", "Admin-API-Zugriffstoken", True, "shpat_…")],
     "base": "https://{shop}/admin/api/2024-10", "auth": {"type": "header", "name": "X-Shopify-Access-Token", "field": "token"},
     "actions": [
         {"id": "bestellungen", "label": "Bestellungen", "desc": "Die neuesten Bestellungen.", "params": {},
          "http": {"method": "GET", "path": "/orders.json", "query": {"limit": "15", "status": "any"}},
          "pick": {"orders": ["name", "created_at", "total_price", "currency", "financial_status", "fulfillment_status"]}},
         {"id": "produkte", "label": "Produkte", "desc": "Produkte mit Bestand.", "params": {},
          "http": {"method": "GET", "path": "/products.json", "query": {"limit": "25"}},
          "pick": {"products": ["id", "title", "status"]}}], "test": "bestellungen"},
    {"type": "stripe", "name": "Stripe", "icon": "stripe", "category": "Geld",
     "description": "Guthaben und eingegangene Zahlungen ansehen (nur lesen, eingeschränkter Schlüssel empfohlen).",
     "fields": [_f("key", "Eingeschränkter Schlüssel", True, "rk_live_…", "Stripe → Entwickler → API-Schlüssel → "
                   "Eingeschränkten Schlüssel erstellen (nur Lesen: Balance, Charges).")],
     "base": "https://api.stripe.com/v1", "auth": {"type": "bearer", "field": "key"},
     "actions": [
         {"id": "guthaben", "label": "Guthaben", "desc": "Verfügbares und ausstehendes Guthaben.", "params": {},
          "http": {"method": "GET", "path": "/balance"}},
         {"id": "zahlungen", "label": "Zahlungen", "desc": "Die letzten Zahlungen.", "params": {},
          "http": {"method": "GET", "path": "/charges", "query": {"limit": "15"}},
          "pick": {"data": ["amount", "currency", "status", "description", "created", "billing_details.name"]}}],
     "test": "guthaben"},
    # --- Erweiterung 0.76.0 (2026-12-10) ---------
    {"type": "teams", "name": "Microsoft Teams", "icon": "teams", "category": "Kommunikation",
     "description": "Nachrichten in einen Teams-Kanal schicken – über einen Workflow-Webhook, ohne Azure-App.",
     "fields": [_f("webhook", "Workflow-Webhook-Adresse", True, "https://….logic.azure.com/workflows/…",
                   "Kanal → … → Workflows → „Beim Empfang einer Webhookanforderung in einem Kanal posten“ → Adresse kopieren.")],
     "help_url": "https://support.microsoft.com/office/8ae491c7-0394-4861-ba59-055e33f75498",
     "auth": {"type": "url", "field": "webhook"},
     "actions": [{"id": "nachricht", "label": "Nachricht senden", "write": True, "desc": "Nachricht als Karte in den Kanal.",
                  "params": {"text": _p("Nachricht (Markdown erlaubt)", True)},
                  "http": {"method": "POST", "path": "", "json": {"type": "message", "attachments": [{
                      "contentType": "application/vnd.microsoft.card.adaptive",
                      "content": {"$schema": "http://adaptivecards.io/schemas/adaptive-card.json", "type": "AdaptiveCard",
                                  "version": "1.4", "body": [{"type": "TextBlock", "text": "{text}", "wrap": True}]}}]}}}]},
    {"type": "mattermost", "name": "Mattermost", "icon": "mattermost", "category": "Kommunikation",
     "description": "Nachrichten über einen eingehenden Webhook in Mattermost (auch selbst gehostet).",
     "fields": [_f("webhook", "Webhook-Adresse", True, "https://chat.firma.de/hooks/…",
                   "Integrationen → Eingehende Webhooks → Hinzufügen → Adresse kopieren.")],
     "auth": {"type": "url", "field": "webhook"},
     "actions": [{"id": "nachricht", "label": "Nachricht senden", "write": True, "desc": "Nachricht in den Kanal des Webhooks.",
                  "params": {"text": _p("Nachricht (Markdown erlaubt)", True), "kanal": _p("Anderer Kanal, z. B. town-square"),
                             "name": _p("Absendername, Standard Ægis")},
                  "http": {"method": "POST", "path": "", "json": {"text": "{text}", "channel": "{kanal|}",
                                                                 "username": "{name|Ægis}"}}}]},
    {"type": "matrix", "name": "Matrix / Element", "icon": "matrix", "category": "Kommunikation",
     "description": "Räume lesen und Nachrichten schreiben – auf matrix.org oder dem eigenen Homeserver.",
     "fields": [_f("url", "Homeserver", placeholder="https://matrix.org"),
                _f("token", "Zugangs-Token", True, "syt_…", "Element → Einstellungen → Hilfe & Info → Zugangs-Token. "
                   "Am besten ein eigenes Konto für Ægis anlegen und in die Räume einladen."),
                _f("room", "Standard-Raum (ID)", placeholder="!abc123:matrix.org", required=False)],
     "base": "{url}/_matrix/client/v3", "auth": {"type": "bearer", "field": "token"},
     "actions": [
         {"id": "raeume", "label": "Räume", "desc": "Räume, in denen Ægis Mitglied ist.", "params": {},
          "http": {"method": "GET", "path": "/joined_rooms"}},
         {"id": "nachricht", "label": "Nachricht senden", "write": True, "desc": "Textnachricht in einen Raum.",
          "params": {"raum": _p("Raum-ID, sonst Standard-Raum"), "text": _p("Nachricht", True)},
          "http": {"method": "PUT", "path": "/rooms/{raum|room}/send/m.room.message/{txn}",
                   "json": {"msgtype": "m.text", "body": "{text}"}}, "pick": {"": ["event_id"]}},
         {"id": "lesen", "label": "Raum lesen", "desc": "Die letzten Nachrichten eines Raums.",
          "params": {"raum": _p("Raum-ID, sonst Standard-Raum"), "anzahl": _p("Wie viele (Standard 20)", kind="integer")},
          "http": {"method": "GET", "path": "/rooms/{raum|room}/messages", "query": {"dir": "b", "limit": "{anzahl|20}"}},
          "pick": {"chunk": ["sender", "content.body", "origin_server_ts"]}}], "test": "raeume"},
    {"type": "signal", "name": "Signal", "icon": "signal", "category": "Kommunikation",
     "description": "Signal-Nachrichten senden und empfangen – über eine eigene signal-cli-rest-api (z. B. auf dem Pi).",
     "fields": [_f("url", "Adresse der signal-cli-rest-api", placeholder="http://raspberrypi.local:8080",
                   help="Docker-Container bbernhard/signal-cli-rest-api, eigene Nummer einmal per QR-Code verknüpfen."),
                _f("number", "Eigene Signal-Nummer", placeholder="+4915112345678")],
     "help_url": "https://github.com/bbernhard/signal-cli-rest-api", "base": "{url}", "auth": {},
     "actions": [
         {"id": "senden", "label": "Nachricht senden", "write": True, "desc": "Nachricht an eine Nummer oder Gruppe.",
          "params": {"an": _p("Empfänger: Nummer wie +49151… oder Gruppen-ID", True), "text": _p("Nachricht", True)},
          "http": {"method": "POST", "path": "/v2/send", "json": {"message": "{text}", "number": "{number}",
                                                                 "recipients": ["{an}"]}}},
         {"id": "empfangen", "label": "Neue Nachrichten", "desc": "Holt neu eingegangene Nachrichten ab.", "params": {},
          "http": {"method": "GET", "path": "/v1/receive/{number}"},
          "pick": {"": ["envelope.sourceName", "envelope.source", "envelope.dataMessage.message", "envelope.timestamp"]}},
         {"id": "status", "label": "Status", "desc": "Version und Betriebsart des Dienstes.", "params": {},
          "http": {"method": "GET", "path": "/v1/about"}}], "test": "status"},
    {"type": "ntfy", "name": "ntfy", "icon": "ntfy", "category": "Kommunikation",
     "description": "Push-Mitteilungen aufs Handy – über ntfy.sh oder den eigenen ntfy-Server.",
     "fields": [_f("url", "Server", placeholder="https://ntfy.sh", default="https://ntfy.sh", required=False),
                _f("topic", "Thema", placeholder="aegis-7f3k9", help="Ein schwer zu erratender Name – wer ihn kennt, liest mit."),
                _f("token", "Zugangs-Token (nur bei geschützten Themen)", True, "tk_…", required=False)],
     "help_url": "https://docs.ntfy.sh/publish/", "base": "{url|https://ntfy.sh}",
     "auth": {"type": "bearer", "field": "token", "optional": True},
     "actions": [{"id": "mitteilung", "label": "Mitteilung senden", "write": True, "desc": "Push-Mitteilung aufs Handy.",
                  "params": {"text": _p("Text", True), "titel": _p("Titel"), "prioritaet": _p("1 (leise) bis 5 (dringend), Standard 3", kind="integer"),
                             "link": _p("Adresse, die beim Antippen öffnet"), "thema": _p("Anderes Thema")},
                  "http": {"method": "POST", "path": "", "json": {"topic": "{thema|topic}", "message": "{text}",
                                                                 "title": "{titel|}", "priority": "{prioritaet|3}",
                                                                 "click": "{link|}"}},
                  "pick": {"": ["id", "topic", "time"]}}], "test": None},
    {"type": "pushover", "name": "Pushover", "icon": "pushover", "category": "Kommunikation",
     "description": "Push-Mitteilungen auf iPhone, Android und Desktop über Pushover.",
     "fields": [_f("user_key", "Benutzer-Schlüssel", True, "uQiRzpo4DXghDmr9QzzfQu27cmVRsG",
                   "pushover.net → oben rechts „Your User Key“."),
                _f("app_token", "API-Token der Anwendung", True, "azGDORePK8gMaC0QOYAMyEEuzJnyUi",
                   "pushover.net → Your Applications → Create an Application → API Token.")],
     "help_url": "https://pushover.net/apps/build", "base": "https://api.pushover.net/1",
     "auth": {"type": "body", "params": {"token": "app_token", "user": "user_key"}},
     "actions": [
         {"id": "mitteilung", "label": "Mitteilung senden", "write": True, "desc": "Push-Mitteilung auf alle Geräte.",
          "params": {"text": _p("Text", True), "titel": _p("Titel"), "prioritaet": _p("-2 bis 2, Standard 0", kind="integer")},
          "http": {"method": "POST", "path": "/messages.json", "form": True,
                   "json": {"message": "{text}", "title": "{titel|}", "priority": "{prioritaet|}"}}},
         {"id": "pruefen", "label": "Zugang prüfen", "desc": "Prüft Benutzer-Schlüssel und Token, ohne zu senden.",
          "params": {}, "http": {"method": "POST", "path": "/users/validate.json", "form": True, "json": {}}}],
     "ok_field": "status", "test": "pruefen"},
    {"type": "twilio", "name": "Twilio (SMS)", "icon": "twilio", "category": "Kommunikation",
     "description": "SMS verschicken und eingegangene SMS ansehen – über eine Twilio-Nummer.",
     "fields": [_f("account_sid", "Account SID", placeholder="AC…"),
                _f("auth_token", "Auth Token", True, help="console.twilio.com → Account Info."),
                _f("from_number", "Absender-Nummer", placeholder="+4915735990000")],
     "help_url": "https://console.twilio.com", "base": "https://api.twilio.com/2010-04-01/Accounts/{account_sid}",
     "auth": {"type": "basic", "user": "account_sid", "field": "auth_token"},
     "actions": [
         {"id": "sms", "label": "SMS senden", "write": True, "desc": "Eine SMS verschicken.",
          "params": {"an": _p("Nummer im Format +49…", True), "text": _p("Text", True)},
          "http": {"method": "POST", "path": "/Messages.json", "form": True,
                   "json": {"To": "{an}", "From": "{absender|from_number}", "Body": "{text}"}},
          "pick": {"": ["sid", "status", "to"]}},
         {"id": "nachrichten", "label": "Letzte SMS", "desc": "Gesendete und empfangene SMS.", "params": {},
          "http": {"method": "GET", "path": "/Messages.json", "query": {"PageSize": "15"}},
          "pick": {"messages": ["from", "to", "body", "status", "direction", "date_sent"]}},
         {"id": "konto", "label": "Konto", "desc": "Name und Zustand des Kontos.", "params": {},
          "http": {"method": "GET", "path": ".json"}, "pick": {"": ["friendly_name", "status"]}}], "test": "konto"},
    {"type": "brevo", "name": "Brevo", "icon": "brevo", "category": "Kommunikation",
     "description": "E-Mails über Brevo (früher Sendinblue) verschicken und Kontakte ansehen – Server in der EU.",
     "fields": [_f("key", "API-Schlüssel", True, "xkeysib-…", "app.brevo.com → SMTP & API → API-Schlüssel."),
                _f("sender_email", "Absender-Adresse (in Brevo bestätigt)", placeholder="info@firma.de"),
                _f("sender_name", "Absender-Name", placeholder="Firma GmbH", required=False)],
     "help_url": "https://app.brevo.com/settings/keys/api", "base": "https://api.brevo.com/v3",
     "auth": {"type": "header", "name": "api-key", "field": "key"},
     "actions": [
         {"id": "email_senden", "label": "E-Mail senden", "write": True, "desc": "Eine E-Mail an eine Adresse.",
          "params": {"an": _p("Empfänger-Adresse", True), "betreff": _p("Betreff", True), "text": _p("Text", True)},
          "http": {"method": "POST", "path": "/smtp/email", "json": {
              "sender": {"email": "{sender_email}", "name": "{sender_name|Ægis}"}, "to": [{"email": "{an}"}],
              "subject": "{betreff}", "textContent": "{text}"}}},
         {"id": "kontakte", "label": "Kontakte", "desc": "Die neuesten Kontakte.", "params": {},
          "http": {"method": "GET", "path": "/contacts", "query": {"limit": "20", "sort": "desc"}},
          "pick": {"contacts": ["email", "attributes.VORNAME", "attributes.NACHNAME", "attributes.FIRSTNAME",
                                "attributes.LASTNAME", "listIds"]}},
         {"id": "konto", "label": "Konto", "desc": "Konto und Tarif.", "params": {},
          "http": {"method": "GET", "path": "/account"}, "pick": {"": ["email", "companyName", "plan"]}}], "test": "konto"},
    {"type": "mastodon", "name": "Mastodon", "icon": "mastodon", "category": "Kommunikation",
     "description": "Beiträge veröffentlichen, Startseite und Mitteilungen lesen – auf jeder Mastodon-Instanz.",
     "fields": [_f("url", "Instanz", placeholder="https://mastodon.social"),
                _f("token", "Zugangs-Token", True, help="Einstellungen → Entwicklung → Neue Anwendung "
                   "(read, write:statuses) → „Dein Zugangs-Token“.")],
     "base": "{url}/api/v1", "auth": {"type": "bearer", "field": "token"},
     "actions": [
         {"id": "posten", "label": "Beitrag veröffentlichen", "write": True, "desc": "Neuer Beitrag (Toot).",
          "params": {"text": _p("Text (bis 500 Zeichen)", True),
                     "sichtbarkeit": _p("public, unlisted, private oder direct – Standard public")},
          "http": {"method": "POST", "path": "/statuses", "json": {"status": "{text}", "visibility": "{sichtbarkeit|public}",
                                                                  "language": "de"}},
          "pick": {"": ["id", "url", "visibility"]}},
         {"id": "startseite", "label": "Startseite", "desc": "Neueste Beiträge der gefolgten Konten.", "params": {},
          "http": {"method": "GET", "path": "/timelines/home", "query": {"limit": "20"}},
          "pick": {"": ["account.acct", "content", "created_at", "url"]}},
         {"id": "mitteilungen", "label": "Mitteilungen", "desc": "Erwähnungen, Antworten, neue Folgende.", "params": {},
          "http": {"method": "GET", "path": "/notifications", "query": {"limit": "15"}},
          "pick": {"": ["type", "account.acct", "status.content", "created_at"]}},
         {"id": "ich", "label": "Konto", "desc": "Das eigene Konto.", "params": {},
          "http": {"method": "GET", "path": "/accounts/verify_credentials"},
          "pick": {"": ["acct", "display_name", "followers_count", "statuses_count"]}}], "test": "ich"},
    {"type": "nextcloud", "name": "Nextcloud", "icon": "nextcloud", "category": "Dateien", "webdav": True,
     "description": "Dateien in der eigenen Nextcloud auflisten, Textdateien lesen und ablegen (WebDAV).",
     "fields": [_f("url", "Adresse", placeholder="https://cloud.firma.de"),
                _f("username", "Benutzername"),
                _f("app_password", "App-Passwort", True, help="Nextcloud → Persönliche Einstellungen → Sicherheit → "
                   "Geräte & Sitzungen → „Neues App-Passwort erstellen“.")],
     "actions": [
         {"id": "dateien", "label": "Ordner ansehen", "desc": "Dateien und Unterordner eines Ordners.",
          "params": {"ordner": _p("Ordner, z. B. Dokumente/Angebote – leer = oberste Ebene")}},
         {"id": "lesen", "label": "Datei lesen", "desc": "Inhalt einer Textdatei (txt, md, csv, json …).",
          "params": {"pfad": _p("Pfad der Datei, z. B. Dokumente/notiz.md", True)}},
         {"id": "ablegen", "label": "Datei ablegen", "write": True, "desc": "Textdatei anlegen oder überschreiben.",
          "params": {"pfad": _p("Pfad der Datei, z. B. Ægis/Bericht.md", True), "text": _p("Inhalt", True)}}],
     "test": "dateien"},
    {"type": "paperless", "name": "Paperless-ngx", "icon": "paperlessngx", "category": "Dateien",
     "description": "Das papierlose Archiv durchsuchen: Rechnungen, Verträge, Briefe – mit erkanntem Text.",
     "fields": [_f("url", "Adresse", placeholder="http://paperless.local:8000"),
                _f("token", "API-Token", True, help="Paperless → Profil (oben rechts) → API-Token erzeugen.")],
     "help_url": "https://docs.paperless-ngx.com/api/", "base": "{url}/api",
     "auth": {"type": "header", "name": "Authorization", "field": "token", "prefix": "Token "},
     "headers": {"Accept": "application/json; version=5"},
     "actions": [
         {"id": "suchen", "label": "Dokumente suchen", "desc": "Volltextsuche über alle Dokumente.",
          "params": {"suche": _p("Suchbegriff, z. B. Stadtwerke 2026")},
          "http": {"method": "GET", "path": "/documents/", "query": {"query": "{suche|}", "page_size": "10",
                                                                     "ordering": "-created"}},
          "pick": {"results": ["id", "title", "created", "correspondent", "document_type", "tags"]}},
         {"id": "lesen", "label": "Dokument lesen", "desc": "Erkannter Text und Angaben eines Dokuments.",
          "params": {"dokument": _p("Dokument-ID aus der Suche", True)},
          "http": {"method": "GET", "path": "/documents/{dokument}/"},
          "pick": {"": ["id", "title", "created", "correspondent", "tags", "content"]}},
         {"id": "schlagworte", "label": "Schlagworte", "desc": "Alle Schlagworte mit Anzahl der Dokumente.", "params": {},
          "http": {"method": "GET", "path": "/tags/", "query": {"page_size": "100"}},
          "pick": {"results": ["id", "name", "document_count"]}}], "test": "schlagworte"},
    {"type": "lexware", "name": "Lexware Office", "icon": "lexware", "category": "Geld",
     "description": "Buchhaltung aus Lexware Office (früher lexoffice): Kontakte, offene Rechnungen, Belege – nur lesen.",
     "fields": [_f("key", "API-Schlüssel", True, help="app.lexware.de/addons/public-api → Schlüssel erzeugen.")],
     "help_url": "https://app.lexware.de/addons/public-api", "base": "https://api.lexware.io/v1",
     "auth": {"type": "bearer", "field": "key"}, "headers": {"Accept": "application/json"},
     "actions": [
         {"id": "belege", "label": "Belege", "desc": "Rechnungen und andere Belege, Standard: offene und überfällige Rechnungen.",
          "params": {"art": _p("invoice, salesinvoice, purchaseinvoice, quotation, creditnote … oder any"),
                     "status": _p("open, overdue, paid, draft, voided … mehrere mit Komma, Standard open,overdue")},
          "http": {"method": "GET", "path": "/voucherlist", "query": {
              "voucherType": "{art|invoice}", "voucherStatus": "{status|open,overdue}", "size": "25",
              "sort": "voucherDate,DESC"}},
          "pick": {"content": ["id", "voucherType", "voucherNumber", "voucherDate", "dueDate", "contactName",
                               "totalAmount", "openAmount", "currency", "voucherStatus"]}},
         {"id": "rechnung", "label": "Rechnung lesen", "desc": "Eine Rechnung mit Positionen (ID aus „Belege“).",
          "params": {"id": _p("Rechnungs-ID", True)}, "http": {"method": "GET", "path": "/invoices/{id}"},
          "pick": {"": ["voucherNumber", "voucherDate", "voucherStatus", "address.name", "lineItems",
                        "totalPrice.totalGrossAmount", "totalPrice.currency"]}},
         {"id": "kontakte", "label": "Kontakte", "desc": "Kunden und Lieferanten.",
          "params": {"suche": _p("Name (mindestens 3 Zeichen)")},
          "http": {"method": "GET", "path": "/contacts", "query": {"name": "{suche|}", "size": "25"}},
          "pick": {"content": ["id", "company.name", "person.firstName", "person.lastName", "emailAddresses",
                               "roles"]}},
         {"id": "profil", "label": "Firmenprofil", "desc": "Name der Firma im Konto.", "params": {},
          "http": {"method": "GET", "path": "/profile"}, "pick": {"": ["companyName", "organizationId"]}}],
     "test": "profil"},
    {"type": "sevdesk", "name": "sevDesk", "icon": "sevdesk", "category": "Geld",
     "description": "Buchhaltung aus sevDesk: Kontakte und Rechnungen ansehen – nur lesen.",
     "fields": [_f("token", "API-Token", True, help="sevDesk → Einstellungen → Benutzer → API-Token.")],
     "help_url": "https://api.sevdesk.de/", "base": "https://my.sevdesk.de/api/v1",
     "auth": {"type": "header", "name": "Authorization", "field": "token"},
     "actions": [
         {"id": "rechnungen", "label": "Rechnungen", "desc": "Die neuesten Rechnungen.",
          "params": {"status": _p("100 = Entwurf, 200 = offen, 1000 = bezahlt – leer = alle")},
          "http": {"method": "GET", "path": "/Invoice", "query": {"limit": "20", "embed": "contact", "status": "{status|}"}},
          "pick": {"objects": ["id", "invoiceNumber", "invoiceDate", "status", "sumGross", "currency", "contact.name"]}},
         {"id": "kontakte", "label": "Kontakte", "desc": "Kunden und Lieferanten.", "params": {},
          "http": {"method": "GET", "path": "/Contact", "query": {"depth": "1", "limit": "25"}},
          "pick": {"objects": ["id", "name", "surename", "familyname", "customerNumber"]}}], "test": "kontakte"},
    {"type": "pipedrive", "name": "Pipedrive", "icon": "pipedrive", "category": "Vertrieb",
     "description": "Deals und Personen im CRM ansehen, Deals suchen und anlegen.",
     "fields": [_f("firma", "Firmen-Adresse", placeholder="meinefirma", help="Der Teil vor .pipedrive.com."),
                _f("token", "API-Token", True, help="Pipedrive → Profil → Persönliche Einstellungen → API.")],
     "help_url": "https://pipedrive.readme.io/docs/how-to-find-the-api-token",
     "base": "https://{firma}.pipedrive.com/api/v2", "auth": {"type": "header", "name": "x-api-token", "field": "token"},
     "actions": [
         {"id": "deals", "label": "Deals", "desc": "Deals, Standard: offene.",
          "params": {"status": _p("open, won, lost – Standard open")},
          "http": {"method": "GET", "path": "/deals", "query": {"limit": "20", "status": "{status|open}"}},
          "pick": {"data": ["id", "title", "value", "currency", "status", "stage_id", "expected_close_date"]}},
         {"id": "suchen", "label": "Deals suchen", "desc": "Deals nach Titel, Notiz oder Kontakt suchen.",
          "params": {"suche": _p("Suchbegriff (mindestens 2 Zeichen)", True)},
          "http": {"method": "GET", "path": "/deals/search", "query": {"term": "{suche}", "limit": "15"}},
          "pick": {"data.items": ["item.id", "item.title", "item.value", "item.currency", "item.status",
                                  "item.person.name", "item.organization.name"]}},
         {"id": "personen", "label": "Personen", "desc": "Kontaktpersonen.", "params": {},
          "http": {"method": "GET", "path": "/persons", "query": {"limit": "20"}},
          "pick": {"data": ["id", "name", "emails", "phones", "org_id"]}},
         {"id": "deal_anlegen", "label": "Deal anlegen", "write": True, "desc": "Neuer Deal.",
          "params": {"titel": _p("Titel", True), "wert": _p("Wert", kind="number"), "waehrung": _p("Währung, Standard EUR")},
          "http": {"method": "POST", "path": "/deals", "json": {"title": "{titel}", "value": "{wert|}",
                                                               "currency": "{waehrung|EUR}"}},
          "pick": {"data": ["id", "title", "value", "currency"]}}], "test": "deals"},
    {"type": "woocommerce", "name": "WooCommerce", "icon": "woocommerce", "category": "Vertrieb",
     "description": "Bestellungen und Produkte des eigenen WordPress-Shops ansehen.",
     "fields": [_f("url", "Shop-Adresse", placeholder="https://shop.firma.de"),
                _f("consumer_key", "Consumer Key", True, "ck_…", "WooCommerce → Einstellungen → Erweitert → REST-API → "
                   "Schlüssel hinzufügen (Berechtigung: Lesen)."),
                _f("consumer_secret", "Consumer Secret", True, "cs_…")],
     "base": "{url}/wp-json/wc/v3", "auth": {"type": "basic", "user": "consumer_key", "field": "consumer_secret"},
     "actions": [
         {"id": "bestellungen", "label": "Bestellungen", "desc": "Die neuesten Bestellungen.",
          "params": {"status": _p("processing, on-hold, completed … – leer = alle")},
          "http": {"method": "GET", "path": "/orders", "query": {"per_page": "15", "status": "{status|}"}},
          "pick": {"": ["number", "status", "total", "currency", "date_created", "billing.first_name",
                        "billing.last_name"]}},
         {"id": "produkte", "label": "Produkte", "desc": "Produkte mit Preis und Bestand.",
          "params": {"suche": _p("Suchbegriff")},
          "http": {"method": "GET", "path": "/products", "query": {"per_page": "25", "search": "{suche|}"}},
          "pick": {"": ["id", "name", "price", "stock_status", "stock_quantity", "status"]}}], "test": "bestellungen"},
    {"type": "jira", "name": "Jira", "icon": "jira", "category": "Entwicklung",
     "description": "Vorgänge per JQL suchen, lesen und anlegen (Jira Cloud).",
     "fields": [_f("site", "Jira-Adresse", placeholder="firma.atlassian.net"),
                _f("email", "E-Mail des Kontos", placeholder="ich@firma.de"),
                _f("token", "API-Token", True, help="id.atlassian.com/manage-profile/security/api-tokens → API-Token erstellen.")],
     "help_url": "https://id.atlassian.com/manage-profile/security/api-tokens", "base": "https://{site}/rest/api/3",
     "auth": {"type": "basic", "user": "email", "field": "token"}, "headers": {"Accept": "application/json"},
     "actions": [
         {"id": "suchen", "label": "Vorgänge suchen", "desc": "Suche mit JQL, Standard: meine offenen Vorgänge.",
          "params": {"jql": _p("JQL, z. B. project = WEB AND status = \"In Arbeit\"")},
          "http": {"method": "GET", "path": "/search/jql", "query": {
              "jql": "{jql|assignee = currentUser() AND statusCategory != Done ORDER BY updated DESC}",
              "fields": "summary,status,assignee,priority,duedate", "maxResults": "20"}},
          "pick": {"issues": ["key", "fields.summary", "fields.status.name", "fields.assignee.displayName",
                              "fields.priority.name", "fields.duedate"]}},
         {"id": "vorgang", "label": "Vorgang lesen", "desc": "Ein Vorgang, z. B. WEB-42.",
          "params": {"schluessel": _p("Schlüssel, z. B. WEB-42", True)},
          "http": {"method": "GET", "path": "/issue/{schluessel}", "query": {"fields": "summary,status,assignee,description,comment"}},
          "pick": {"": ["key", "fields.summary", "fields.status.name", "fields.assignee.displayName",
                        "fields.description", "fields.comment.comments"]}},
         {"id": "anlegen", "label": "Vorgang anlegen", "write": True, "desc": "Neuer Vorgang in einem Projekt.",
          "params": {"projekt": _p("Projekt-Schlüssel, z. B. WEB", True), "titel": _p("Zusammenfassung", True),
                     "typ": _p("Vorgangstyp, Standard Task (deutsch oft „Aufgabe“)")},
          "http": {"method": "POST", "path": "/issue", "json": {"fields": {
              "project": {"key": "{projekt}"}, "summary": "{titel}", "issuetype": {"name": "{typ|Task}"}}}},
          "pick": {"": ["key", "self"]}},
         {"id": "ich", "label": "Konto", "desc": "Mit welchem Konto Ægis angemeldet ist.", "params": {},
          "http": {"method": "GET", "path": "/myself"}, "pick": {"": ["displayName", "emailAddress"]}}], "test": "ich"},
    {"type": "linear", "name": "Linear", "icon": "linear", "category": "Entwicklung", "graphql": True,
     "description": "Eigene Linear-Issues ansehen und neue anlegen.",
     "fields": [_f("key", "Persönlicher API-Schlüssel", True, "lin_api_…", "Linear → Einstellungen → Sicherheit & Zugang → "
                   "Persönliche API-Schlüssel."),
                _f("team_id", "Standard-Team (ID, optional)", required=False)],
     "help_url": "https://linear.app/settings/account/security", "base": "https://api.linear.app",
     "auth": {"type": "header", "name": "Authorization", "field": "key"},
     "actions": [
         {"id": "issues", "label": "Meine Issues", "desc": "Mir zugewiesene, nicht erledigte Issues.",
          "params": {"anzahl": _p("Wie viele (Standard 20)", kind="integer")},
          "http": {"method": "POST", "path": "/graphql", "json": {
              "query": "query($n: Int) { viewer { assignedIssues(first: $n, filter: { state: { type: { nin: "
                       "[\"completed\", \"canceled\"] } } }) { nodes { identifier title url priorityLabel dueDate "
                       "state { name } } } } }", "variables": {"n": "{anzahl|20}"}}},
          "pick": {"data.viewer.assignedIssues.nodes": ["identifier", "title", "state.name", "priorityLabel", "dueDate",
                                                        "url"]}},
         {"id": "teams", "label": "Teams", "desc": "Teams mit ID (für neue Issues).", "params": {},
          "http": {"method": "POST", "path": "/graphql", "json": {"query": "query { teams { nodes { id key name } } }"}},
          "pick": {"data.teams.nodes": ["id", "key", "name"]}},
         {"id": "issue_anlegen", "label": "Issue anlegen", "write": True, "desc": "Neues Issue in einem Team.",
          "params": {"team": _p("Team-ID aus „Teams“, sonst Standard-Team"), "titel": _p("Titel", True),
                     "text": _p("Beschreibung (Markdown)")},
          "http": {"method": "POST", "path": "/graphql", "json": {
              "query": "mutation($t: String!, $title: String!, $d: String) { issueCreate(input: { teamId: $t, "
                       "title: $title, description: $d }) { success issue { identifier url } } }",
              "variables": {"t": "{team|team_id}", "title": "{titel}", "d": "{text|}"}}},
          "pick": {"data.issueCreate": ["success", "issue.identifier", "issue.url"]}}], "test": "teams"},
    {"type": "gitlab", "name": "GitLab", "icon": "gitlab", "category": "Entwicklung",
     "description": "Projekte und Issues ansehen, Issues anlegen – gitlab.com oder eigene Instanz.",
     "fields": [_f("url", "Adresse", placeholder="https://gitlab.com", default="https://gitlab.com", required=False),
                _f("token", "Persönliches Zugangs-Token", True, "glpat-…", "GitLab → Einstellungen → Zugangs-Tokens "
                   "(Bereich api oder read_api).")],
     "base": "{url|https://gitlab.com}/api/v4", "auth": {"type": "header", "name": "PRIVATE-TOKEN", "field": "token"},
     "actions": [
         {"id": "projekte", "label": "Projekte", "desc": "Projekte, in denen ich Mitglied bin.", "params": {},
          "http": {"method": "GET", "path": "/projects", "query": {"membership": "true", "per_page": "30",
                                                                   "order_by": "last_activity_at"}},
          "pick": {"": ["path_with_namespace", "open_issues_count", "last_activity_at", "web_url"]}},
         {"id": "issues", "label": "Issues", "desc": "Offene Issues eines Projekts.",
          "params": {"projekt": _p("gruppe/projekt", True)},
          "http": {"method": "GET", "path": "/projects/{projekt}/issues", "query": {"state": "opened", "per_page": "20"}},
          "pick": {"": ["iid", "title", "author.username", "created_at", "web_url"]}},
         {"id": "issue_anlegen", "label": "Issue anlegen", "write": True, "desc": "Neues Issue.",
          "params": {"projekt": _p("gruppe/projekt", True), "titel": _p("Titel", True), "text": _p("Beschreibung")},
          "http": {"method": "POST", "path": "/projects/{projekt}/issues", "json": {"title": "{titel}",
                                                                                   "description": "{text|}"}},
          "pick": {"": ["iid", "web_url"]}}], "test": "projekte"},
    {"type": "asana", "name": "Asana", "icon": "asana", "category": "Produktivität",
     "description": "Eigene Aufgaben ansehen und neue anlegen.",
     "fields": [_f("token", "Persönliches Zugangs-Token", True, help="app.asana.com/0/my-apps → Persönliches Zugangs-Token."),
                _f("workspace", "Arbeitsbereich (ID)", placeholder="1200000000000000",
                   help="Steht nach dem Prüfen unter „Arbeitsbereiche“.", required=False)],
     "help_url": "https://app.asana.com/0/my-apps", "base": "https://app.asana.com/api/1.0",
     "auth": {"type": "bearer", "field": "token"},
     "actions": [
         {"id": "arbeitsbereiche", "label": "Arbeitsbereiche", "desc": "Arbeitsbereiche mit ID.", "params": {},
          "http": {"method": "GET", "path": "/workspaces"}, "pick": {"data": ["gid", "name"]}},
         {"id": "aufgaben", "label": "Meine Aufgaben", "desc": "Offene Aufgaben, die mir zugewiesen sind.", "params": {},
          "http": {"method": "GET", "path": "/tasks", "query": {"assignee": "me", "workspace": "{workspace}",
                                                                "completed_since": "now", "limit": "25",
                                                                "opt_fields": "name,due_on,permalink_url"}},
          "pick": {"data": ["gid", "name", "due_on", "permalink_url"]}},
         {"id": "aufgabe_anlegen", "label": "Aufgabe anlegen", "write": True, "desc": "Neue Aufgabe für mich.",
          "params": {"titel": _p("Aufgabe", True), "text": _p("Notizen")},
          "http": {"method": "POST", "path": "/tasks", "json": {"data": {"name": "{titel}", "notes": "{text|}",
                                                                         "workspace": "{workspace}", "assignee": "me"}}},
          "pick": {"data": ["gid", "name", "permalink_url"]}}], "test": "arbeitsbereiche"},
    {"type": "deepl", "name": "DeepL", "icon": "deepl", "category": "Produktivität",
     "description": "Texte übersetzen mit DeepL – Server in der EU, auch mit dem kostenlosen Zugang.",
     "fields": [_f("key", "Authentifizierungsschlüssel", True, "…:fx", "deepl.com/your-account/keys"),
                _f("host", "Zugang", kind="select", default="api-free.deepl.com",
                   options=[["api-free.deepl.com", "DeepL API Free (Schlüssel endet auf :fx)"], ["api.deepl.com", "DeepL API Pro"]])],
     "help_url": "https://www.deepl.com/your-account/keys", "base": "https://{host}/v2",
     "auth": {"type": "header", "name": "Authorization", "field": "key", "prefix": "DeepL-Auth-Key "},
     "actions": [
         {"id": "uebersetzen", "label": "Übersetzen", "desc": "Text in eine andere Sprache übersetzen.",
          "params": {"text": _p("Text", True), "ziel": _p("Zielsprache: DE, EN-GB, EN-US, FR, ES, IT, PL … Standard DE"),
                     "quelle": _p("Ausgangssprache, leer = erkennen")},
          "http": {"method": "POST", "path": "/translate", "json": {"text": ["{text}"], "target_lang": "{ziel|DE}",
                                                                   "source_lang": "{quelle|}"}},
          "pick": {"translations": ["detected_source_language", "text"]}},
         {"id": "nutzung", "label": "Verbrauch", "desc": "Übersetzte Zeichen im Abrechnungszeitraum.", "params": {},
          "http": {"method": "GET", "path": "/usage"}}], "test": "nutzung"},
    {"type": "zapier", "name": "Zapier", "icon": "zapier", "category": "Automatisierung", "webhook": True,
     "description": "Einen Zap auslösen („Webhooks by Zapier“ → Catch Hook).",
     "fields": [_f("webhook", "Catch-Hook-Adresse", True, "https://hooks.zapier.com/hooks/catch/…")],
     "auth": {"type": "url", "field": "webhook"}, "actions": []},
    {"type": "make", "name": "Make", "icon": "make", "category": "Automatisierung", "webhook": True,
     "description": "Ein Szenario über einen Custom Webhook starten.",
     "fields": [_f("webhook", "Webhook-Adresse", True, "https://hook.eu1.make.com/…")],
     "auth": {"type": "url", "field": "webhook"}, "actions": []},
    {"type": "n8n", "name": "n8n", "icon": "n8n", "category": "Automatisierung", "webhook": True,
     "description": "Einen n8n-Workflow über seinen Webhook-Knoten starten (auch selbst gehostet).",
     "fields": [_f("webhook", "Webhook-Adresse", True, "https://n8n.example.de/webhook/…")],
     "auth": {"type": "url", "field": "webhook"}, "actions": []},
    {"type": "webhook", "name": "Webhook", "icon": "webhook", "category": "Automatisierung", "webhook": True,
     "description": "Beliebige Adresse per POST mit JSON aufrufen – für alles, was Webhooks versteht.",
     "fields": [_f("webhook", "Adresse", True, "https://…"),
                _f("secret_header", "Geheimer Kopfzeilen-Wert (optional)", True, required=False,
                   help="Wird als „X-Aegis-Secret“ mitgeschickt, damit der Empfänger Ægis erkennt.")],
     "auth": {"type": "url", "field": "webhook"}, "actions": []},
    {"type": "rest", "name": "Eigene API", "icon": "rest", "category": "Eigene", "rest": True,
     "description": "Jede REST-API: Ægis darf Anfragen an genau diese Adresse stellen, der Schlüssel bleibt im Tresor.",
     "fields": [_f("base_url", "Basis-Adresse", placeholder="https://api.beispiel.de/v1"),
                _f("auth_type", "Anmeldung", kind="select", default="bearer",
                   options=[["bearer", "Bearer-Token"], ["header", "Eigene Kopfzeile"], ["query", "Abfrage-Parameter"],
                            ["basic", "Benutzer + Passwort"], ["none", "Keine"]]),
                _f("auth_name", "Name der Kopfzeile / des Parameters", placeholder="X-API-Key", required=False),
                _f("username", "Benutzer (bei Benutzer + Passwort)", required=False),
                _f("secret", "Schlüssel / Token / Passwort", True, required=False),
                _f("methods", "Erlaubt", kind="select", default="lesen",
                   options=[["lesen", "Nur lesen (GET)"], ["alles", "Lesen und schreiben (GET, POST, PUT, PATCH, DELETE)"]]),
                _f("doc", "Kurzanleitung für Ægis (optional)", kind="textarea", required=False,
                   placeholder="GET /kunden?suche=… liefert Kunden, POST /notizen legt eine Notiz an …")],
     "actions": [{"id": "anfrage", "label": "Anfrage", "desc": "Anfrage an die API (Pfad relativ zur Basis-Adresse).",
                  "params": {"methode": _p("GET, POST, PUT, PATCH oder DELETE"), "pfad": _p("z. B. /kunden", True),
                             "abfrage": _p("Abfrage-Parameter als Objekt", kind="object"),
                             "daten": _p("JSON-Körper als Objekt", kind="object")}}], "test": None},
]
for _spec in CATALOG:  # Webhook-Dienste haben alle dieselbe Aktion
    if _spec.get("webhook"):
        _spec["actions"] = [{"id": "ausloesen", "label": "Auslösen", "write": True,
                             "desc": "Ruft den Webhook mit den Daten als JSON auf.",
                             "params": {"daten": _p("Daten als Objekt, z. B. {\"betreff\": …}", kind="object")}}]
        _spec["test"] = None
CATALOG_BY_TYPE = {spec["type"]: spec for spec in CATALOG}
CATEGORIES = ["Kommunikation", "Produktivität", "Dateien", "Zuhause", "Vertrieb", "Geld", "Entwicklung",
              "Automatisierung", "Eigene"]


# --- Verwaltung ----------------------------------------------------------------------------------------------------
def catalog_public() -> list[dict]:
    return [{k: v for k, v in spec.items() if k not in ("http",)} | {
        "actions": [{k: a[k] for k in ("id", "label", "desc", "params") if k in a} | {"write": bool(a.get("write"))}
                    for a in spec["actions"]]} for spec in CATALOG]


def _split(spec: dict, values: dict) -> tuple[dict, dict]:
    config, secret = {}, {}
    for field in spec["fields"]:
        raw = values.get(field["key"])
        value = raw.strip() if isinstance(raw, str) else raw
        if field["secret"]:
            if value:
                secret[field["key"]] = value
        else:
            config[field["key"]] = value if value not in (None, "") else field.get("default", "")
    for key in ("url", "base_url"):
        if isinstance(config.get(key), str):
            config[key] = config[key].rstrip("/")
    for key in ("site", "shop", "firma"):  # nur der Rechnername: „https://firma.atlassian.net/“ → „firma.atlassian.net“
        if isinstance(config.get(key), str):
            config[key] = re.sub(r"^https?://", "", config[key]).split("/")[0]
    if isinstance(config.get("firma"), str):
        config["firma"] = config["firma"].removesuffix(".pipedrive.com")
    return config, secret


def _validate(spec: dict, config: dict, secret_keys: set[str]) -> None:
    for field in spec["fields"]:
        if not field["required"]:
            continue
        if field["secret"] and field["key"] not in secret_keys:
            raise ConnectorError(f"Bitte „{field['label']}“ eintragen.")
        if not field["secret"] and not config.get(field["key"]):
            raise ConnectorError(f"Bitte „{field['label']}“ eintragen.")
    for key in ("url", "base_url", "webhook"):
        value = config.get(key)
        if value and urlparse(value).scheme not in ("http", "https"):
            raise ConnectorError("Die Adresse muss mit http:// oder https:// beginnen.")


def public(core: Core, row: dict) -> dict:
    spec = CATALOG_BY_TYPE.get(row["type"], {})
    out = {k: row[k] for k in ("id", "type", "name", "enabled", "everyone", "telegram", "confirm_writes", "status",
                               "status_text", "checked_at", "created_at", "last_used")}
    out["config"] = json.loads(row["config"] or "{}")
    out["icon"] = spec.get("icon", "rest")
    out["category"] = spec.get("category", "Eigene")
    out["type_name"] = spec.get("name", row["type"])
    meta = vault.meta(core, f"konnektor:{row['id']}")
    out["secrets"] = {"fields": meta["fields"], "hint": meta["hint"], "updated_at": meta["updated_at"],
                      "last_used": meta["last_used"]} if meta else {"fields": [], "hint": ""}
    out["actions"] = [{"id": a["id"], "label": a["label"], "write": bool(a.get("write"))} for a in spec.get("actions", [])]
    return out


def create(core: Core, user: dict, body: dict) -> dict:
    spec = CATALOG_BY_TYPE.get(body.get("type") or "")
    if not spec:
        raise ConnectorError("Diesen Konnektor gibt es nicht.")
    config, secret = _split(spec, body.get("values") or {})
    _validate(spec, config, set(secret))
    connector_id = secrets.token_hex(6)
    name = str(body.get("name") or spec["name"]).strip()[:80]
    core.db.x("INSERT INTO connectors(id, type, name, config, enabled, everyone, telegram, confirm_writes, created_at, "
              "created_by) VALUES(?,?,?,?,?,?,?,?,?,?)",
              (connector_id, spec["type"], name, json.dumps(config, ensure_ascii=False), int(body.get("enabled", True)),
               int(bool(body.get("everyone"))), int(body.get("telegram", True)), int(body.get("confirm_writes", True)),
               now(), user["id"]))
    if secret:
        vault.put(core, f"konnektor:{connector_id}", secret, name=name, user=user,
                  secret_keys={f["key"] for f in spec["fields"] if f["secret"]})
    core.audit("konnektor_angelegt", f"{name} ({spec['name']})", user)
    return core.db.one("SELECT * FROM connectors WHERE id = ?", (connector_id,))


def update(core: Core, user: dict, row: dict, body: dict) -> dict:
    spec = CATALOG_BY_TYPE[row["type"]]
    config, secret = _split(spec, body.get("values") or {})
    owner = f"konnektor:{row['id']}"
    have = set(vault.keys_of(core, owner)) | set(secret)
    for key in body.get("forget") or []:
        have.discard(key)
    _validate(spec, config, have)
    name = str(body.get("name") or row["name"]).strip()[:80]
    core.db.x("UPDATE connectors SET name = ?, config = ?, enabled = ?, everyone = ?, telegram = ?, confirm_writes = ?, "
              "status = '' WHERE id = ?",
              (name, json.dumps(config, ensure_ascii=False), int(body.get("enabled", row["enabled"])),
               int(body.get("everyone", row["everyone"])), int(body.get("telegram", row["telegram"])),
               int(body.get("confirm_writes", row["confirm_writes"])), row["id"]))
    changes = {**secret, **{k: None for k in body.get("forget") or []}}
    if changes:
        vault.put(core, owner, changes, name=name, user=user, secret_keys={f["key"] for f in spec["fields"] if f["secret"]})
    core.audit("konnektor_geaendert", name + (" – Zugangsdaten neu" if secret else ""), user)
    return core.db.one("SELECT * FROM connectors WHERE id = ?", (row["id"],))


def remove(core: Core, user: dict, row: dict) -> None:
    core.db.x("DELETE FROM connectors WHERE id = ?", (row["id"],))
    vault.remove(core, f"konnektor:{row['id']}", user)
    core.audit("konnektor_geloescht", row["name"], user)


def find(core: Core, ref: str) -> dict | None:
    text = (ref or "").strip().lower()
    rows = core.db.q("SELECT * FROM connectors ORDER BY created_at")
    for row in rows:
        if text in (row["id"], row["name"].lower(), row["type"]):
            return row
    hits = [r for r in rows if text and text in r["name"].lower()]
    return hits[0] if len(hits) == 1 else None


def may_use(row: dict, user: dict, channel: str) -> str:
    """Leer = erlaubt, sonst der Grund."""
    if not row["enabled"]:
        return f"„{row['name']}“ ist ausgeschaltet."
    if user.get("role") != "admin" and not row["everyone"]:
        return f"„{row['name']}“ dürfen nur Admins verwenden."
    if channel == "telegram" and not row["telegram"]:
        return f"„{row['name']}“ ist über Telegram nicht freigegeben."
    return ""


def describe_for_model(core: Core, rows: list[dict]) -> list[dict]:
    out = []
    for row in rows:
        spec = CATALOG_BY_TYPE.get(row["type"])
        if not spec:
            continue
        config = json.loads(row["config"] or "{}")
        item = {"konnektor": row["name"], "dienst": spec["name"],
                "aktionen": [{"befehl": a["id"], "was": a["desc"], "werte": {k: v["description"] for k, v in a["params"].items()},
                              **({"schreibt": True} if a.get("write") else {})} for a in spec["actions"]]}
        if spec.get("rest"):
            item["basis"] = config.get("base_url")
            item["erlaubt"] = "GET, POST, PUT, PATCH, DELETE" if config.get("methods") == "alles" else "nur GET"
            if config.get("doc"):
                item["anleitung"] = config["doc"][:3000]
        out.append(item)
    return out


# --- Ausführen -----------------------------------------------------------------------------------------------------
def action_of(spec: dict, action_id: str) -> dict:
    for action in spec["actions"]:
        if action["id"] == (action_id or "").strip():
            return action
    raise ConnectorError(f"„{spec['name']}“ kennt die Aktion „{action_id}“ nicht. Möglich: "
                         + ", ".join(a["id"] for a in spec["actions"]))


def is_write(spec: dict, action: dict, params: dict, config: dict) -> bool:
    if spec.get("rest"):
        return str(params.get("methode") or "GET").upper() != "GET"
    return bool(action.get("write"))


_TOKEN = re.compile(r"\{([a-z_]+)(?:\|([^}]*))?\}")


def _fill(template: Any, params: dict, config: dict, url: bool = False) -> Any:
    """Setzt {wert} bzw. {wert|alternative} ein. Ganze Platzhalter behalten den Typ (Objekte, Zahlen)."""
    if isinstance(template, dict):
        return {k: _fill(v, params, config, url) for k, v in template.items()}
    if isinstance(template, list):
        return [_fill(v, params, config, url) for v in template]
    if not isinstance(template, str):
        return template

    whole = _TOKEN.fullmatch(template)

    def lookup(name: str, fallback: str | None) -> Any:
        if params.get(name) not in (None, ""):
            return params[name]
        if config.get(name) not in (None, ""):
            return config[name]
        if fallback is not None:
            if fallback in config and config[fallback]:
                return config[fallback]
            return int(fallback) if fallback.isdigit() and whole else fallback
        raise ConnectorError(f"Es fehlt der Wert „{name}“.")

    if whole:
        value = lookup(whole.group(1), whole.group(2))
        return quote(str(value), safe="") if url else value
    return _TOKEN.sub(lambda m: quote(str(lookup(m.group(1), m.group(2))), safe="") if url
                      else str(lookup(m.group(1), m.group(2))), template)


def _dig(item: Any, path: str) -> Any:
    for part in path.split("."):
        if isinstance(item, dict):
            item = item.get(part)
        else:
            return None
    if isinstance(item, dict) and "title" in item and isinstance(item["title"], list):  # Notion-Titel
        return "".join(t.get("plain_text", "") for t in item["title"])
    return item


def _pick(data: Any, pick: dict | None) -> Any:
    if not pick:
        return data
    for key, fields in pick.items():
        target = data if key == "" else _dig(data, key) if isinstance(data, dict) else None
        if target is None:
            continue
        items = target if isinstance(target, list) else [target]
        slim = [{f: _dig(i, f) for f in fields if _dig(i, f) not in (None, "")} for i in items]
        return slim if isinstance(target, list) else slim[0]
    return data


def _shrink(data: Any) -> Any:
    text = json.dumps(data, ensure_ascii=False, default=str)
    if len(text) <= MAX_RESULT:
        return data
    if isinstance(data, list):
        while data and len(json.dumps(data, ensure_ascii=False, default=str)) > MAX_RESULT:
            data = data[: max(1, len(data) * 2 // 3)] if len(data) > 1 else data
            if len(data) == 1:
                break
        if len(json.dumps(data, ensure_ascii=False, default=str)) <= MAX_RESULT:
            return {"eintraege": data, "hinweis": "gekürzt"}
    return {"auszug": text[:MAX_RESULT], "hinweis": "gekürzt"}


def _auth(spec: dict, secret: dict, config: dict) -> tuple[dict, dict, Any, dict]:
    headers, query, auth = dict(spec.get("headers") or {}), {}, None
    rule = spec.get("auth") or {}
    if spec.get("rest"):
        kind = config.get("auth_type") or "bearer"
        token = secret.get("secret", "")
        name = config.get("auth_name") or ("X-API-Key" if kind == "header" else "api_key")
        rule = {"type": kind, "name": name, "field": "secret"}
        if kind == "basic":
            auth = (config.get("username") or "", token)
        if kind == "none":
            rule = {}
    kind = rule.get("type")
    extra: dict = {}
    if kind == "bearer" and (secret.get(rule["field"]) or not rule.get("optional")):
        headers["Authorization"] = f"Bearer {secret.get(rule['field'], '')}"
    elif kind == "header":
        headers[rule["name"]] = rule.get("prefix", "") + secret.get(rule["field"], "")
    elif kind == "query" and "params" in rule:
        query.update({k: secret.get(v, "") for k, v in rule["params"].items()})
    elif kind == "query":
        query[rule["name"]] = secret.get(rule["field"], "")
    elif kind == "basic" and not spec.get("rest"):
        user = secret.get(rule["user"]) or config.get(rule["user"]) or ""
        auth = (user, secret.get(rule["field"], ""))
    elif kind == "body":  # z. B. Pushover: Schlüssel gehören in den Körper
        extra = {k: secret.get(v, "") for k, v in rule["params"].items()}
    return headers, query, auth, extra


async def _http(core: Core, spec: dict, action: dict, params: dict, config: dict, secret: dict) -> Any:
    headers, query, auth, extra = _auth(spec, secret, config)
    form = False
    if spec.get("rest"):
        method = str(params.get("methode") or "GET").upper()
        if method not in ("GET", "POST", "PUT", "PATCH", "DELETE"):
            raise ConnectorError("Methode muss GET, POST, PUT, PATCH oder DELETE sein.")
        if method != "GET" and config.get("methods") != "alles":
            raise ConnectorError("Für diese API ist nur Lesen (GET) freigegeben.")
        path = str(params.get("pfad") or "/")
        if "://" in path or not path.startswith("/") or path.startswith("//") or ".." in path.split("?")[0].split("/") or "@" in path:
            raise ConnectorError("Der Pfad muss mit / beginnen und darf nicht auf eine andere Adresse zeigen.")
        base = config["base_url"].rstrip("/")
        url = base + path
        if urlparse(url).netloc != urlparse(base).netloc:
            raise ConnectorError("Nur Anfragen an die eingetragene Adresse sind erlaubt.")
        query.update({str(k): str(v) for k, v in (params.get("abfrage") or {}).items()})
        body = params.get("daten")
    elif spec.get("webhook"):
        method, url, body = "POST", secret.get("webhook", ""), params.get("daten") or {}
        if secret.get("secret_header"):
            headers["X-Aegis-Secret"] = secret["secret_header"]
    else:
        http = action["http"]
        method = http["method"]
        form = bool(http.get("form"))
        if "{txn}" in http["path"]:  # Matrix verlangt je Nachricht eine eindeutige Kennung
            params = {**params, "txn": secrets.token_hex(8)}
        base = (secret.get(spec["auth"]["field"]) if (spec.get("auth") or {}).get("type") == "url"
                else _fill(spec["base"], {}, config)).rstrip("/")
        path = http["path"]
        if http.get("raw_path"):
            path = _TOKEN.sub(lambda m: re.sub(r"[^\w./-]", "", str(params.get(m.group(1)) or "")), path)
        else:
            path = _fill(path, params, config, url=True)
        url = base + path
        for key, value in (http.get("query") or {}).items():
            filled = _fill(value, params, config)
            if filled not in (None, ""):
                query[key] = str(filled)
        body = _fill(http["json"], params, config) if "json" in http else None
        if isinstance(body, dict):
            body = {k: v for k, v in body.items() if v not in ("", None)}
        if extra:
            body = {**(body or {}), **extra}
    async with httpx.AsyncClient(timeout=25, transport=core.http_transport, follow_redirects=False) as client:
        send = body if body is not None and method != "GET" else None
        response = await client.request(method, url, params=query or None, json=None if form else send,
                                        data=send if form else None, headers=headers, auth=auth)
    try:
        data = response.json()
    except ValueError:
        data = {"text": response.text[:3000]} if response.text else {}
    if response.status_code >= 400:
        message = data.get("message") or data.get("error") or data.get("text") if isinstance(data, dict) else ""
        raise ConnectorError(f"{spec['name']} antwortet mit Fehler {response.status_code}"
                             + (f": {str(message)[:300]}" if message else "."))
    if spec.get("graphql") and isinstance(data, dict) and data.get("errors"):
        first = data["errors"][0] if isinstance(data["errors"], list) and data["errors"] else data["errors"]
        raise ConnectorError(f"{spec['name']}: {str(first.get('message') if isinstance(first, dict) else first)[:300]}")
    if spec.get("ok_field") and isinstance(data, dict) and not data.get(spec["ok_field"]):
        raise ConnectorError(f"{spec['name']}: {data.get('error', 'abgelehnt')}")
    if action.get("filter_prefix") and params.get(action["filter_prefix"]) and isinstance(data, list):
        prefix = str(params[action["filter_prefix"]]).rstrip(".") + "."
        data = [d for d in data if str(d.get("entity_id", "")).startswith(prefix)]
    return _pick(data, action.get("pick"))


# --- E-Mail über IMAP/SMTP -------------------------------------------------------------------------------------------
def _mail_conf(spec: dict, config: dict, secret: dict) -> dict:
    if spec["type"] == "gmail":
        return {"imap": "imap.gmail.com", "smtp": "smtp.gmail.com", "port": 587, "user": config["email"],
                "password": secret.get("app_password", "").replace(" ", ""), "from": config["email"], "gmail": True}
    return {"imap": config["imap_host"], "smtp": config["smtp_host"], "port": int(config.get("smtp_port") or 587),
            "user": config.get("username") or config["email"], "password": secret.get("password", ""),
            "from": config["email"], "gmail": False}


def _decode(value: str | None) -> str:
    if not value:
        return ""
    return str(email.header.make_header(email.header.decode_header(value)))


def _mail_sync(conf: dict, action: str, params: dict) -> Any:
    if action == "senden":
        msg = EmailMessage()
        msg["From"], msg["To"], msg["Subject"] = conf["from"], params["an"], params["betreff"]
        if params.get("cc"):
            msg["Cc"] = params["cc"]
        msg.set_content(params["text"])
        with smtplib.SMTP(conf["smtp"], conf["port"], timeout=25) as smtp:
            smtp.starttls(context=ssl.create_default_context())
            smtp.login(conf["user"], conf["password"])
            smtp.send_message(msg)
        return {"gesendet": True, "an": params["an"], "betreff": params["betreff"]}
    imap = imaplib.IMAP4_SSL(conf["imap"], 993, ssl_context=ssl.create_default_context(), timeout=25)
    try:
        imap.login(conf["user"], conf["password"])
        imap.select(params.get("ordner") or "INBOX", readonly=True)
        if action == "lesen":
            uid = re.sub(r"\D", "", str(params.get("nummer") or ""))
            if not uid:
                raise ConnectorError("Welche E-Mail? (nummer aus Posteingang oder Suche)")
            _, data = imap.uid("FETCH", uid, "(RFC822)")
            raw = next((part[1] for part in data if isinstance(part, tuple)), None)
            if not raw:
                raise ConnectorError("Diese E-Mail gibt es nicht (mehr).")
            msg = email.message_from_bytes(raw, policy=email.policy.default)
            body = msg.get_body(preferencelist=("plain", "html"))
            text = body.get_content() if body else ""
            if body is not None and body.get_content_type() == "text/html":
                text = re.sub(r"<[^>]+>", " ", text)
            return {"von": str(msg["from"]), "an": str(msg["to"]), "betreff": str(msg["subject"]), "datum": str(msg["date"]),
                    "text": re.sub(r"\n{3,}", "\n\n", text).strip()[:6000],
                    "anhaenge": [p.get_filename() for p in msg.iter_attachments() if p.get_filename()]}
        count = max(1, min(int(params.get("anzahl") or 10), 25))
        if action == "suchen":
            query = str(params.get("suche") or "").replace('"', "")
            if conf["gmail"]:
                _, data = imap.uid("SEARCH", "X-GM-RAW", f'"{query}"')
            else:
                imap._mode_utf8 = False  # noqa: SLF001
                _, data = imap.uid("SEARCH", "CHARSET", "UTF-8", "TEXT", f'"{query}"'.encode())
        else:
            _, data = imap.uid("SEARCH", "UNSEEN" if params.get("nur_ungelesen") else "ALL")
        uids = (data[0] or b"").split()[-count:][::-1]
        items = []
        for uid in uids:
            _, parts = imap.uid("FETCH", uid, "(FLAGS BODY.PEEK[HEADER.FIELDS (FROM SUBJECT DATE)])")
            header = next((p[1] for p in parts if isinstance(p, tuple)), b"")
            flags = b" ".join(p[0] if isinstance(p, tuple) else p for p in parts if p)
            msg = email.message_from_bytes(header)
            items.append({"nummer": uid.decode(), "von": _decode(msg["from"]), "betreff": _decode(msg["subject"]),
                          "datum": msg["date"] or "", "gelesen": b"\\Seen" in flags})
        return {"emails": items, "anzahl": len(items)}
    except imaplib.IMAP4.error as exc:
        raise ConnectorError(f"Anmeldung oder Abruf abgelehnt: {exc}") from exc
    finally:
        try:
            imap.logout()
        except Exception:  # noqa: BLE001
            pass


# --- Nextcloud (WebDAV) -------------------------------------------------------------------------------------------
_TEXT_TYPES = ("text/", "application/json", "application/xml", "application/x-yaml", "application/csv")


def _dav_path(raw: str, file: bool) -> str:
    parts = [p for p in str(raw or "").replace("\\", "/").split("/") if p not in ("", ".")]
    if any(p == ".." for p in parts):
        raise ConnectorError("Der Pfad darf nicht mit .. aus dem eigenen Bereich herausführen.")
    if file and not parts:
        raise ConnectorError("Welche Datei? (pfad)")
    return "/".join(quote(p, safe="") for p in parts)


async def _webdav(core: Core, action: str, params: dict, config: dict, secret: dict) -> Any:
    import xml.etree.ElementTree as ET
    from urllib.parse import unquote

    user = config.get("username") or ""
    root = f"{config['url'].rstrip('/')}/remote.php/dav/files/{quote(user, safe='')}"
    auth = (user, secret.get("app_password", ""))
    async with httpx.AsyncClient(timeout=25, transport=core.http_transport, follow_redirects=False) as client:
        if action == "dateien":
            folder = _dav_path(params.get("ordner"), False)
            body = ('<?xml version="1.0"?><d:propfind xmlns:d="DAV:"><d:prop><d:resourcetype/><d:getcontentlength/>'
                    '<d:getlastmodified/><d:getcontenttype/></d:prop></d:propfind>')
            response = await client.request("PROPFIND", f"{root}/{folder}", content=body, auth=auth,
                                            headers={"Depth": "1", "Content-Type": "application/xml"})
            if response.status_code == 401:
                raise ConnectorError("Nextcloud lehnt die Anmeldung ab – Benutzername oder App-Passwort stimmt nicht.")
            if response.status_code == 404:
                raise ConnectorError(f"Den Ordner „{params.get('ordner')}“ gibt es nicht.")
            if response.status_code != 207:
                raise ConnectorError(f"Nextcloud antwortet mit Fehler {response.status_code}.")
            ns = {"d": "DAV:"}
            base_path = urlparse(f"{root}/{folder}").path.rstrip("/")
            items = []
            for node in ET.fromstring(response.content).findall("d:response", ns):
                href = unquote(urlparse(node.findtext("d:href", "", ns)).path).rstrip("/")
                if href == unquote(base_path):
                    continue
                prop = node.find("d:propstat/d:prop", ns)
                is_dir = prop is not None and prop.find("d:resourcetype/d:collection", ns) is not None
                item = {"name": href.rsplit("/", 1)[-1] + ("/" if is_dir else ""), "ordner": is_dir}
                if prop is not None and not is_dir:
                    size = prop.findtext("d:getcontentlength", "", ns)
                    item["groesse"] = int(size) if size.isdigit() else None
                    item["typ"] = prop.findtext("d:getcontenttype", "", ns)
                if prop is not None:
                    item["geaendert"] = prop.findtext("d:getlastmodified", "", ns)
                items.append(item)
            items.sort(key=lambda i: (not i["ordner"], i["name"].lower()))
            return {"ordner": "/" + unquote(folder), "eintraege": items[:200], "anzahl": len(items)}
        path = _dav_path(params.get("pfad"), True)
        if action == "lesen":
            response = await client.get(f"{root}/{path}", auth=auth)
            if response.status_code == 404:
                raise ConnectorError(f"Die Datei „{params.get('pfad')}“ gibt es nicht.")
            if response.status_code >= 400:
                raise ConnectorError(f"Nextcloud antwortet mit Fehler {response.status_code}.")
            kind = response.headers.get("content-type", "")
            if not kind.startswith(_TEXT_TYPES) and not re.search(r"\.(txt|md|csv|json|xml|ya?ml|log|ini|html?)$", path, re.I):
                return {"pfad": params["pfad"], "typ": kind, "groesse": len(response.content),
                        "hinweis": "Keine Textdatei – Inhalt nicht angezeigt."}
            text = response.content.decode("utf-8", errors="replace")
            return {"pfad": params["pfad"], "text": text[:6000], **({"hinweis": "gekürzt"} if len(text) > 6000 else {})}
        # ablegen: fehlende Ordner anlegen, dann schreiben
        folders = path.split("/")[:-1]
        for i in range(1, len(folders) + 1):
            await client.request("MKCOL", f"{root}/{'/'.join(folders[:i])}", auth=auth)
        response = await client.put(f"{root}/{path}", content=str(params.get("text") or "").encode(), auth=auth,
                                    headers={"Content-Type": "text/plain; charset=utf-8"})
        if response.status_code not in (200, 201, 204):
            raise ConnectorError(f"Nextcloud antwortet mit Fehler {response.status_code}.")
        return {"abgelegt": True, "pfad": params["pfad"], "neu": response.status_code == 201}


# --- Kalender (iCal) -----------------------------------------------------------------------------------------------
_WOCHENTAG = ("Mo", "Di", "Mi", "Do", "Fr", "Sa", "So")


def _ical_events(text: str, days: int) -> list[dict]:
    import datetime as dt

    text = re.sub(r"\r?\n[ \t]", "", text)
    out = []
    start_window = dt.datetime.now()
    end_window = start_window + dt.timedelta(days=days)
    for block in text.split("BEGIN:VEVENT")[1:]:
        block = block.split("END:VEVENT")[0]
        fields: dict[str, str] = {}
        for line in block.splitlines():
            key, _, value = line.partition(":")
            fields.setdefault(key.split(";")[0], value.replace("\\,", ",").replace("\\n", " ").strip())
        raw = fields.get("DTSTART", "")
        try:
            when = dt.datetime.strptime(raw[:15], "%Y%m%dT%H%M%S") if "T" in raw else dt.datetime.strptime(raw[:8], "%Y%m%d")
        except ValueError:
            continue
        if raw.endswith("Z"):
            when = when.replace(tzinfo=dt.timezone.utc).astimezone().replace(tzinfo=None)
        if start_window - dt.timedelta(hours=1) <= when <= end_window:
            out.append({"wann": _WOCHENTAG[when.weekday()] + when.strftime(" %d.%m. %H:%M" if "T" in raw else " %d.%m. ganztägig"),
                        "_t": when.timestamp(), "titel": fields.get("SUMMARY", ""), "ort": fields.get("LOCATION", ""),
                        **({"wiederholt": True} if "RRULE" in fields else {})})
    out.sort(key=lambda e: e["_t"])
    for e in out:
        e.pop("_t")
    return out[:50]


async def run(core: Core, user: dict, row: dict, action_id: str, params: dict | None, channel: str = "web") -> dict:
    """Eine Aktion eines Konnektors ausführen (Rechte prüft der Aufrufer bzw. ``may_use``)."""
    spec = CATALOG_BY_TYPE.get(row["type"])
    if not spec:
        raise ConnectorError("Unbekannter Konnektor.")
    action = action_of(spec, action_id)
    params = {k: v for k, v in (params or {}).items() if v not in (None, "")}
    missing = [k for k, v in action["params"].items() if v.get("required") and k not in params]
    if missing:
        raise ConnectorError("Es fehlt: " + ", ".join(missing))
    config = json.loads(row["config"] or "{}")
    secret = vault.reveal(core, f"konnektor:{row['id']}", f"{spec['type']}.{action['id']}")
    try:
        if spec.get("mail"):
            result = await asyncio.to_thread(_mail_sync, _mail_conf(spec, config, secret), action["id"], params)
        elif spec.get("webdav"):
            result = await _webdav(core, action["id"], params, config, secret)
        elif spec["type"] == "kalender":
            async with httpx.AsyncClient(timeout=25, transport=core.http_transport, follow_redirects=True) as client:
                response = await client.get(secret.get("ical", ""))
                response.raise_for_status()
            result = {"termine": _ical_events(response.text, max(1, min(int(params.get("tage") or 7), 60)))}
        else:
            result = await _http(core, spec, action, params, config, secret)
    except ConnectorError:
        raise
    except (httpx.HTTPError, OSError, smtplib.SMTPException) as exc:
        raise ConnectorError(f"{spec['name']} ist nicht erreichbar: {exc.__class__.__name__}") from exc
    finally:
        secret.clear()
    core.db.x("UPDATE connectors SET last_used = ? WHERE id = ?", (now(), row["id"]))
    core.audit("konnektor_aktion", f"{row['name']}: {action['label']} ({channel})", user)
    return {"konnektor": row["name"], "aktion": action["label"], "ergebnis": _shrink(result)}


async def check(core: Core, user: dict, row: dict) -> dict:
    spec = CATALOG_BY_TYPE[row["type"]]
    test = spec.get("test")
    if not test:
        status, text = "gesetzt", "Gespeichert – dieser Dienst lässt sich nicht ohne Auslösen prüfen."
    else:
        try:
            await run(core, user, row, test, {}, "pruefung")
            status, text = "ok", "Verbunden."
        except (ConnectorError, vault.VaultError) as exc:
            status, text = "fehler", str(exc)
    core.db.x("UPDATE connectors SET status = ?, status_text = ?, checked_at = ? WHERE id = ?",
              (status, text[:300], now(), row["id"]))
    return {"status": status, "text": text}
