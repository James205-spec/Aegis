"""Lokale Anbieter ohne externe API.

* ``LocalEmbedder`` – Feature-Hashing über Wörter und Zeichen-Trigramme. Deutlich
  schwächer als ein echtes Embedding-Modell, aber vollständig offline nutzbar.
* ``DemoProvider`` – regelbasierter Ersatz für ein Sprachmodell. Er dient zum
  Ausprobieren der Oberfläche und für automatisierte Tests, ersetzt aber kein LLM.
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import math
import re
import time

from .. import servertext
from .base import ChatResult, OnDelta, Provider, ToolCall, estimate_tokens

LOCAL_DIM = 384
_WORD = re.compile(r"[\wäöüÄÖÜß]+", re.UNICODE)
_STOP = {
    "der", "die", "das", "und", "oder", "ein", "eine", "einen", "einem", "ist", "sind", "im", "in", "am", "an",
    "zu", "zum", "zur", "von", "vom", "mit", "für", "auf", "wie", "was", "wer", "wo", "wann", "ich", "wir", "es",
    "den", "dem", "des", "bei", "nach", "aus", "als", "auch", "nicht", "sich", "man", "kann", "the", "a", "of",
    "to", "and", "is", "viele", "viel", "gibt", "habe", "haben", "hat", "bitte", "mir", "uns", "unser", "unsere",
}


def tokenize(text: str) -> list[str]:
    return [w for w in (m.group(0).lower() for m in _WORD.finditer(text)) if w not in _STOP and len(w) > 1]


def _bucket(feature: str) -> tuple[int, float]:
    digest = hashlib.blake2b(feature.encode(), digest_size=8).digest()
    value = int.from_bytes(digest, "big")
    return value % LOCAL_DIM, 1.0 if (value >> 40) & 1 else -1.0


def local_embedding(text: str) -> list[float]:
    vec = [0.0] * LOCAL_DIM
    for word in tokenize(text):
        index, sign = _bucket("w:" + word)
        vec[index] += 2.0 * sign
        padded = f"^{word}$"
        for i in range(len(padded) - 2):
            index, sign = _bucket("t:" + padded[i:i + 3])
            vec[index] += 0.5 * sign
    norm = math.sqrt(sum(v * v for v in vec)) or 1.0
    return [v / norm for v in vec]


class LocalEmbedder(Provider):
    id = "lokal"
    label = "Lokal (offline, ohne API)"
    supports_embeddings = True

    @property
    def configured(self) -> bool:
        return True

    async def embed(self, model: str, texts: list[str]) -> list[list[float]]:
        return [local_embedding(t) for t in texts]

    async def list_models(self) -> list[str]:
        return ["hash-384"]


_TODO_RE = re.compile(
    r"(?:erstell\w*|leg\w*|mach\w*|neue[sr]?|notier\w*)\s+(?:mir\s+|bitte\s+)*(?:ein(?:e|en)?\s+)?"
    r"(?:todo|to-do|aufgabe)\s*(?:an|:|für mich:?)?\s*(.+)", re.IGNORECASE | re.DOTALL)
_LIST_RE = re.compile(r"\b(meine|offene[n]?|welche|zeig\w*|liste)\b.*\b(todos?|to-dos?|aufgaben)\b", re.IGNORECASE)


_WEB_RE = re.compile(r"\b(?:im|aus dem)\s+(?:web|internet|netz)\b|\bonline\b|\bwebsuche\b|\bgoogle\w*\b", re.IGNORECASE)
_WEB_STRIP = re.compile(r"\b(?:bitte|such\w*|recherchier\w*|finde|schau\w*|mal|nach|im web|im internet|im netz|"
                        r"aus dem web|aus dem internet|online|websuche|google\w*)\b[:,]?", re.IGNORECASE)
_DROP_RE = re.compile(r"(?i)\b(?:leg\w*|speicher\w*)\b.*\bauf\s+(?:meinem|meinen|dem|den)\s+(?:rechner|mac|computer|laptop|pc)\b")
_DROP_TITLE_RE = re.compile(r"[„\"“]([^“\"”]{1,60})[“\"”]")
_REMEMBER_RE = re.compile(r"\bmerk\w*\s+dir\b(?:\s+bitte)?[:,]?\s*(?:dass\s+)?(.+)", re.IGNORECASE | re.DOTALL)
_SCHEDULE_RE = re.compile(r"\b(jeden\s+(?:tag|morgen|montag|dienstag|mittwoch|donnerstag|freitag|samstag|sonntag|"
                          r"werktag|monat)|täglich|werktags|wöchentlich|monatlich)\b", re.IGNORECASE)
_TIME_RE = re.compile(r"\bum\s+(\d{1,2})(?:[:.](\d{2}))?\s*(?:uhr)?", re.IGNORECASE)
_CHART_RE = re.compile(r"\b(diagramm|grafik|chart|schaubild)\b", re.IGNORECASE)
_PAIR_RE = re.compile(r"\b([A-Za-zÄÖÜäöüß][\wÄÖÜäöüß.\-/]{0,28})(?:\s*[:=]\s*|\s+)(-?\d+(?:[.,]\d+)?)(?![\w.])")
# English prompts the demo model understands: each is rewritten to the German wording the patterns below know.
# Values (a task title, a search query, a company name) stay as the user typed them.
_ENGLISH_PROMPTS = [
    (re.compile(r"^(?:please\s+)?(?:search|look)\s+(?:online|on\s+the\s+web|the\s+web|the\s+internet)\s+(?:for\s+)?(.+)", re.I | re.S),
     r"Suche online nach \1"),
    (re.compile(r"^(?:please\s+)?(?:add|create|make|note)\s+(?:me\s+)?(?:a\s+)?(?:new\s+)?(?:task|to-?do)\s*(?::|for\s+me:?)?\s*(.+)", re.I | re.S),
     r"Erstelle eine Aufgabe: \1"),
    (re.compile(r"^(?:please\s+)?remember(?:\s+that)?[:,]?\s+(.+)", re.I | re.S), r"Merk dir, dass \1"),
    (re.compile(r"^(?:please\s+)?(?:show|list)\s+(?:me\s+)?(?:my\s+)?(?:open\s+)?(?:tasks|to-?dos)\b.*|"
                r"^what\s+are\s+my\s+(?:open\s+)?(?:tasks|to-?dos)\b.*", re.I | re.S), "Zeig meine Aufgaben"),
    (re.compile(r"^(?:please\s+)?check\s+(?:the\s+)?(?:company|supplier|partner|customer)\s+(.+)", re.I | re.S),
     r"Prüfe die Firma \1"),
    (re.compile(r"^(?:please\s+)?check\s+(?:the\s+)?(?:domain|website)\s+(.+)", re.I | re.S), r"Prüfe die Domain \1"),
    (re.compile(r"^(?:please\s+)?create\s+(?:a\s+)?(?:research\s+file|dossier)\s+(?:on\s+|for\s+)?(.+)", re.I | re.S),
     r"Lege eine Akte an: \1"),
    (re.compile(r"^(?:what\s+do\s+you\s+know|tell\s+me)\s+about\s+(.+)", re.I | re.S), r"Was weißt du über \1"),
    # Desktop access (clips for the GitHub page): "Open Calculator on my Mac and type 12*7="
    (re.compile(r"^(?:please\s+)?(?:open|start)\s+(.+?)\s+on\s+my\s+(mac|pc|computer)\b(?:\s+and\s+type\s+(.+?))?\s*[.!]?$",
                re.I | re.S),
     lambda m: f"Öffne {m.group(1)} auf meinem {m.group(2)}" + (f" und tippe {m.group(3)} ein" if m.group(3) else "")),
    (re.compile(r"^(?:please\s+)?click\s+(?:on\s+)?[\"“](.+?)[\"”]\s+on\s+my\s+(mac|pc|computer)\b.*", re.I | re.S),
     r"Klicke auf „\1“ auf meinem \2"),
    (re.compile(r"^(?:which|what)\s+(?:apps|programs)\s+are\s+(?:running|open)\s+on\s+my\s+(mac|pc|computer)\b.*", re.I | re.S),
     r"Welche Programme laufen auf meinem \1?"),
]
# Question words that say nothing about the topic – left out when the demo picks sentences from a source
_STOP_EN = {"how", "many", "much", "what", "when", "where", "which", "who", "why", "do", "does", "did", "i", "you",
            "we", "my", "our", "your", "have", "has", "can", "could", "would", "should", "be", "are", "was", "were",
            "it", "on", "in", "for", "with", "at", "by", "about", "there", "this", "that", "and", "or", "the", "a",
            "an", "of", "to", "is", "me", "us", "please", "tell", "know", "get"}


# "What do you know about X?" – answered from the knowledge graph (aegis/netz) when something about it is remembered
_MEMORY_RE = re.compile(r"was wei(?:ß|ss)t du (?:alles )?(?:über|von|zu)\b|\bwer (?:ist|war)\b|\berinnerst du dich\b", re.IGNORECASE)


def _from_english(question: str) -> str:
    """``question`` in the German wording the demo patterns know, if it is one of the English prompts above."""
    text = question.strip()
    for pattern, german in _ENGLISH_PROMPTS:
        if pattern.match(text):
            return pattern.sub(german, text, count=1)
    return question


_OSINT_COMPANY_RE = re.compile(r"\bprüf\w*\s+(?:bitte\s+)?(?:den\s+lieferanten|die\s+firma|das\s+unternehmen|den\s+"
                               r"(?:geschäfts)?partner|den\s+kunden)\s+(.+?)[.!?]*$", re.IGNORECASE)
_OSINT_PERSON_RE = re.compile(r"\b(?:prüf\w*|such\w*|recherchier\w*)\s+(?:bitte\s+)?(?:mir\s+)?(?:die\s+person|nach\s+der\s+person|"
                              r"person)\s+([A-ZÄÖÜ][\wäöüß\-]+(?:\s+[A-ZÄÖÜ][\wäöüß\-]+)+?)(?=\s+aus\s|\s+in\s|\s+ohne\s|"
                              r"\s*[–,.:-]|$)(?:\s+(?:aus|in)\s+([A-ZÄÖÜ][\wäöüß\-]+(?:\s[A-ZÄÖÜ][\wäöüß\-]+)?))?",
                              re.IGNORECASE)
_OSINT_ANLASS_RE = re.compile(r"anlass\s*:\s*([^.–\n]+?)(?:[,.;]\s*(?:berechtigt\w*\s+interesse.*)?)?$",
                              re.IGNORECASE)
_OSINT_DOMAIN_RE = re.compile(r"\bprüf\w*\s+(?:bitte\s+)?(?:die\s+)?(?:domain|website|webseite)\s+(\S+?)[.!?]*$", re.IGNORECASE)
_DOSSIER_CREATE_RE = re.compile(r"\bleg\w*\s+(?:bitte\s+)?(?:eine\s+)?(?:recherche-?)?akte\s+(?:an\b\s*[:–-]?\s*)?[„\"]?"
                                r"(.+?)[“\"]?(?:\s+an)?[.!]*$", re.IGNORECASE)
_DOSSIER_NOTE_RE = re.compile(r"^(?:bitte\s+)?(?:halte\s+(?:in\s+der\s+akte\s+)?fest|notiere\s+(?:in\s+der\s+akte)?|"
                              r"ergänze\s+(?:die\s+akte)?)[:,]?\s+(?:dass\s+)?(.+)$", re.IGNORECASE | re.DOTALL)
_WA_DRAFT_RE = re.compile(r"\b(?:schreib\w*|formulier\w*|entwirf)\s+(?:mir\s+)?(?:bitte\s+)?(?:eine[n]?\s+)?(?:whatsapp-?)?"
                          r"(?:entwurf|nachricht|antwort)(?:\s+(?:an|für)\s+([A-ZÄÖÜ][\wäöüß]+(?:\s+[A-ZÄÖÜ][\wäöüß]+)?))?"
                          r"\s*[:,–-]?\s*(.*)$", re.IGNORECASE)
_FILE_RE = re.compile(r"\b(?:erstell\w*|schreib\w*|mach\w*)\s+(?:mir\s+)?(?:bitte\s+)?(?:ein(?:e|en)?\s+)?"
                      r"(word-?dokument|dokument|brief|zusammenfassung|notiz|pdf)\b\s*(.*)", re.IGNORECASE | re.DOTALL)
_KB_LINK_RE = re.compile(r"\bverkn[üu]pf\w*\s+(?:bitte\s+)?(?:den\s+kontakt\s+)?(.+?)\s+mit\s+(?:der\s+)?"
                         r"(?:wissens)?datenbank\s+[„\"]?([^“\"”.!?]+)", re.IGNORECASE)
_WA_OVERVIEW_RE = re.compile(r"\b(?:mal\s+wieder\s+melden|kontakt-?bilanz|genug\s+kontakt|eingeschlafen|soziale\s+bilanz)\b", re.IGNORECASE)
_WA_PROFILE_RE = re.compile(r"\b(?:mein\w*\s+schreibstil|wie\s+schreibe\s+ich|mein\w*\s+(?:whatsapp-?|verhaltens)?profil)\b", re.IGNORECASE)
_DAYS = ["montag", "dienstag", "mittwoch", "donnerstag", "freitag", "samstag", "sonntag"]

# Ægis im Chat steuern (aegis/agent/control.py) – ein paar Muster, damit Demo und Oberflächentests es zeigen können.
_UPDATE_RE = re.compile(r"\b(?:updates?|aktualisier\w*|aktuell)\b.*\b(?:pi|server)\b|\b(?:pi|server)\b.*\b(?:updates?|aktualisier\w*|aktuell)\b",
                        re.IGNORECASE)
_UPDATE_NOW_RE = re.compile(r"\b(?:jetzt|sofort|such\w*|prüf\w*)\b", re.IGNORECASE)
_SYNC_FULL_RE = re.compile(r"\balles\s+nachholen\b|\b(?:hol\w*|bring\w*)\b.*\b(?:alles|fehlende\w*)\b.*\b(?:nach|pi|server)\b",
                           re.IGNORECASE)
_STATUS_RE = re.compile(r"\b(?:system-?status|welche\s+version|wie\s+läuft\s+ægis)\b", re.IGNORECASE)
_FT_OVERVIEW_RE = re.compile(r"(feintun|fine-?tun)\w*.*\b(mac|rechner|hardware|modell)|welche\w* modell\w* (passt|passen|laufen)"
                             r".*(training|feintun)", re.I)
_FT_START_RE = re.compile(r"trainier\w*\s+(?:ein\s+)?(?:lokales\s+)?modell\s+(?:mit|aus)\s+(?:dem\s+)?datensatz\s+[„\"]?"
                          r"([^“\"]+?)[“\"]?(?:\s+mit\s+([\w .\-]+?))?\s*[.!?]?$", re.I)
_FT_REVIEW_RE = re.compile(r"wie\s+(?:lief|war|ist)\s+das\s+training\s+[„\"]?(.+?)[“\"]?\s*\??$", re.I)
_FT_AUGMENT_RE = re.compile(r"erweiter\w*\s+(?:den\s+)?datensatz\s+[„\"]?([^“\"]+?)[“\"]?\s+(?:um|mit)\b", re.I)
_FT_VARIANTS_RE = re.compile(r"vergleich\w*\s+(?:\w+\s+)?varianten\s+(?:für|von|mit)\s+(?:de[mn]\s+)?datensatz\s+[„\"]?"
                             r"([^“\"]+?)[“\"]?(?:\s+(?:auf|mit)\s+([\w .\-]+?))?\s*[.!?]?$", re.I)
_FT_RENAME_RE = re.compile(r"benenn\w*\s+(?:bitte\s+)?(?:das\s+)?(?:lokale\s+)?modell\s+[„\"]?(.+?)[“\"]?\s+(?:in|zu)\s+[„\"]?"
                           r"(.+?)[“\"]?\s+um\b", re.I)
_FT_PRESET_RE = re.compile(r"übernimm\w*\s+(?:bitte\s+)?(?:die\s+)?(?:fertige\s+)?(?:vorlage|datensatz)\s+[„\"]?(.+?)[“\"]?"
                           r"\s*[.!]?$", re.I)
_FT_WEB_RE = re.compile(r"\b(?:lies|lese|hol\w*)\s+(?:bitte\s+)?(?:die\s+)?(?:ganze\s+)?(?:webseite|website|seite|seiten)\s+"
                        r"(\S+\.\S+)(.*?)\s+(?:in|für)\s+(?:den\s+)?datensatz\s+[„\"]?([^“\"]+?)[“\"]?(?:\s+ein)?\s*[.!]?$", re.I)
_FT_HUB_RE = re.compile(r"\b(?:such\w*|find\w*)\s+(?:mir\s+)?(?:bitte\s+)?(?:auf\s+hugging\s?face\s+)?(?:öffentliche\s+)?"
                        r"(?:datensätze|datensatz|trainingsdaten)\s+(?:auf\s+hugging\s?face\s+)?(?:zu|für|über|zum|zur)\s+"
                        r"[„\"]?(.+?)[“\"]?\s*[.!?]?$", re.I)
# „Welche Hugging-Face-Datensätze eignen sich für Werkzeuge/OSINT/Recherche?“ → geprüfte Empfehlungen (0.58)
_FT_HUB_TIPS_RE = re.compile(r"\b(?:welche|empfiehl\w*|empfehlung\w*)\b.*\b(?:datensätze|datensatz|trainingsdaten)\b.*"
                             r"\b(?:werkzeug\w*|tools?|tool\s?calling|osint|recherche\w*)\b", re.I)
_FT_PREPARE_RE = re.compile(r"\bbereite\s+(?:bitte\s+)?(?:den\s+)?datensatz\s+[„\"]?(.+?)[“\"]?\s+(?:fürs|für\s+das|zum)\s+"
                            r"training\s+auf\b", re.I)
_PRESET_WORDS = (("desktop", "desktop-bedienen"), ("mac und windows", "desktop-bedienen"),
                 ("bedienen", "desktop-bedienen"), ("osint", "osint-recherche"), ("personen finden", "osint-recherche"), ("werkzeug", "deutsch-werkzeuge"), ("tool", "deutsch-werkzeuge"), ("deutsch", "deutsch-werkzeuge"),
                 ("identit", "aegis-identitaet"), ("ægis", "aegis-identitaet"), ("sicherheit", "it-sicherheit"),
                 ("datenschutz", "datenschutz"), ("dsgvo", "datenschutz"), ("kunden", "kundenservice"))
_SETTINGS_SHOW_RE = re.compile(r"\bzeig\w*\s+(?:mir\s+)?(?:bitte\s+)?(?:die\s+)?einstellungen\s+(?:zu[mr]?|für|von|"
                               r"im\s+bereich)\s+([\wäöüß-]+)", re.IGNORECASE)
_SETTINGS_SET_RE = re.compile(r"\b(?:setz\w*|änder\w*|stell\w*)\s+(?:bitte\s+)?(?:den\s+|die\s+)?(firmenname[n]?|temperatur)"
                              r"\s+(?:auf|in|zu)\s+[„\"]?(.+?)[“\"]?\s*(?:um)?[.!]?$", re.IGNORECASE)
_USER_CREATE_RE = re.compile(r"\bleg\w*\s+(?:bitte\s+)?(?:ein\s+)?(?:neues\s+)?konto\s+(?:an\s+)?für\s+(.+?)\s*\(([^)\s]+@[^)\s]+)\)"
                             r"(?:\s+(?:als|mit\s+der\s+rolle)\s+([\wäöü]+))?", re.IGNORECASE)
_TODO_DELETE_RE = re.compile(r"\blösch\w*\s+(?:bitte\s+)?(?:die\s+)?aufgabe\s+(?:nr\.?\s*)?(\d+)", re.IGNORECASE)
_KEYS_RE = re.compile(r"\b(?:welche\s+(?:api-?)?schlüssel|schlüssel\s*(?:&|und)\s*zugänge|zustand\s+der\s+schlüssel)\b",
                      re.IGNORECASE)
_RADAR_PAUSE_RE = re.compile(r"\bpausier\w*\s+(?:bitte\s+)?(?:die\s+)?(?:radar-?)?quelle\s+[„\"]?(.+?)[“\"]?[.!]?$", re.IGNORECASE)
_YES_RE = re.compile(r"^\s*(?:ja|jap|jo|ok(?:ay)?|genau|mach(?:\s+das)?|bitte|ja,?\s+bitte|ja,?\s+mach\s+das|"
                     r"einverstanden|los)\s*[.!]*\s*$", re.IGNORECASE)


_DESK_DEVICE = r"(?:(?:vo[nm]|auf|am)\s+(?:meinem|meinen|dem|den)?\s*)?(mac|pc|rechner|computer)\b"
# Any steps as JSON – for trying out and for the e2e flows: „Desktop-Schritte auf dem Mac: [{"aktion": "bildschirm"}]“
_DESK_STEPS_RE = re.compile(r"^\s*desktop-schritte\b.*?" + _DESK_DEVICE + r"\s*:\s*(\[.*\])\s*$", re.IGNORECASE | re.DOTALL)
_DESK_SHOT_RE = re.compile(r"\b(?:bildschirmfoto|screenshot)\b.*?" + _DESK_DEVICE, re.IGNORECASE)
_DESK_LIST_RE = re.compile(r"\bwelche\s+programme\s+(?:laufen|sind\s+offen|sind\s+geöffnet)\b.*?" + _DESK_DEVICE,
                           re.IGNORECASE)
_DESK_OPEN_RE = re.compile(r"\b(?:öffne|starte)\s+(?:bitte\s+)?(?:das\s+programm\s+|die\s+app\s+)?[„\"]?(.+?)[“\"]?\s+"
                           r"auf\s+(?:meinem|dem)\s+(mac|pc|rechner|computer)\b(?:\s+und\s+tipp\w*\s+[„\"]?(.+?)[“\"]?"
                           r"(?:\s+ein)?)?\s*[.!]?$", re.IGNORECASE)

_DESK_CLICK_RE = re.compile(r"\bklick\w*\s+(?:bitte\s+)?auf\s+[„\"](.+?)[“\"]\s+auf\s+(?:meinem|dem)\s+"
                            r"(mac|pc|rechner|computer)\b", re.IGNORECASE)


_DESK_FLOW_RE = re.compile(r"\b(speicher\w*|merk\w*|starte|wiederhole)\s+(?:dir\s+)?(?:bitte\s+)?(?:das\s+|den\s+)?(?:als\s+)?"
                           r"ablauf\s+[„\"](.+?)[“\"]", re.IGNORECASE)


def _desktop_call(question: str, names: set[str]) -> ToolCall | None:
    """Desktop-Zugriff im Demo-Modus: „Mach ein Bildschirmfoto vom Mac“, „Öffne Rechner auf meinem PC und tippe 12*7= ein“."""
    if "desktop_zugriff" not in names:
        return None
    if (match := _DESK_FLOW_RE.search(question)) and "desktop_ablauf" in names:  # recorded workflow (nightly list D16)
        return ToolCall("demo00065", "desktop_ablauf", {
            "action": "speichern" if match.group(1).lower()[:4] in ("spei", "merk") else "starten", "name": match.group(2)})
    device = lambda word: "" if word.lower() in ("rechner", "computer") else word.lower()  # noqa: E731
    match = _DESK_STEPS_RE.search(question)
    if match:
        try:
            steps = json.loads(match.group(2))
        except ValueError:
            steps = []
        return ToolCall("demo00064", "desktop_zugriff", {"action": "anfragen", "geraet": device(match.group(1)),
                                                         "schritte": steps, "anlass": "Schritte aus dem Chat"})
    match = _DESK_OPEN_RE.search(question)
    if match:
        steps = [{"aktion": "oeffnen", "programm": match.group(1).strip()}]
        if match.group(3):
            steps.append({"aktion": "tippen", "text": match.group(3).strip()})
        steps.append({"aktion": "bildschirm"})
        return ToolCall("demo00060", "desktop_zugriff", {"action": "anfragen", "geraet": device(match.group(2)),
                                                         "schritte": steps, "anlass": question.strip()[:200]})
    match = _DESK_CLICK_RE.search(question)
    if match:  # click by name (nightly list D6): no coordinates, the computer finds the button itself
        return ToolCall("demo00063", "desktop_zugriff", {"action": "anfragen", "geraet": device(match.group(2)),
                                                         "schritte": [{"aktion": "klicken", "element": match.group(1)}],
                                                         "anlass": question.strip()[:200]})
    match = _DESK_SHOT_RE.search(question)
    if match:
        return ToolCall("demo00061", "desktop_zugriff", {"action": "anfragen", "geraet": device(match.group(1)),
                                                         "schritte": [{"aktion": "bildschirm"}, {"aktion": "fenster"}],
                                                         "anlass": question.strip()[:200]})
    match = _DESK_LIST_RE.search(question)
    if match:
        return ToolCall("demo00062", "desktop_zugriff", {"action": "anfragen", "geraet": device(match.group(1)),
                                                         "schritte": [{"aktion": "fenster"}],
                                                         "anlass": question.strip()[:200]})
    return None


_SERVER_SKILL_RE = re.compile(r"(?:führ\w*|start\w*|lass)\s+(?:den\s+)?(?:server-?)?skill\s+[„\"/]?([\w-]+)[“\"]?"
                              r"(?:\s+aus)?(?:\s+(?:mit|für)\s+(\w+)\s*=\s*([\w.,:@%+=/-]+))?", re.I)
_SERVER_FREE_RE = re.compile(r"(?:führ\w*|lass)\s+auf\s+[„\"]?([\w.-]+)[“\"]?\s+(?:den befehl\s+)?[„\"`](.+?)[“\"`]\s+aus", re.I)


_WALLET_PAY_RE = re.compile(r"(?:zahl\w*|überweis\w*|schick\w*)\s+([\d.,]+)\s*(usdc|eth|pol|eur|€|euro)?\s+(?:an|zu)\s+"
                            r"(0x[0-9a-fA-F]{40}|[A-Z]{2}\d{2}[A-Z0-9 ]{10,30})(?:\s+(?:für|wegen)\s+(.+))?", re.I)
_WALLET_INFO_RE = re.compile(r"\b(?:wallet|kontostand|guthaben|ægis-konto|geldsperre)\b", re.I)
_CALENDAR_RE = re.compile(r"\b(?:kalender|termine)\b", re.I)


def _de_eur(value) -> str:
    """Euro in deutscher Schreibweise: 1234.5 → „1.234,50“."""
    return f"{float(value or 0):,.2f}".replace(",", " ").replace(".", ",").replace(" ", ".")


def _tresor_call(question: str, names: set[str]) -> ToolCall | None:
    """Konnektoren und Wallets (2026-12-10): „Zahl 5 USDC an 0x… für Domain“, „Wie ist der Kontostand der Wallet?“,
    „Was steht im Kalender?“"""
    match = _WALLET_PAY_RE.search(question)
    if match and "wallet" in names:
        asset = (match.group(2) or "").upper().replace("€", "EUR").replace("EURO", "EUR")
        args = {"aktion": "zahlen", "betrag": match.group(1), "waehrung": asset, "empfaenger": match.group(3).strip(),
                "zweck": (match.group(4) or "").strip(" .")}
        return ToolCall("demo00080", "wallet", args)
    if _WALLET_INFO_RE.search(question) and "wallet" in names:
        return ToolCall("demo00081", "wallet", {"aktion": "kontostand" if re.search(r"kontostand|guthaben", question, re.I)
                                                else "liste"})
    if _CALENDAR_RE.search(question) and "konnektor" in names:
        return ToolCall("demo00082", "konnektor", {"aktion": "ausfuehren", "konnektor": "kalender", "befehl": "termine",
                                                   "werte": {"tage": 7}})
    return None


def _server_call(question: str, names: set[str]) -> ToolCall | None:
    """Server-Skills (0.74.0): „Führe den Skill pi-status aus“, „Führe auf pi „uptime“ aus“."""
    match = _SERVER_SKILL_RE.search(question)
    if match and "server_skill" in names:
        args: dict = {"skill": match.group(1).lower()}
        if match.group(2):
            args["werte"] = {match.group(2).lower(): match.group(3)}
        return ToolCall("demo00070", "server_skill", args)
    match = _SERVER_FREE_RE.search(question)
    if match and "server_befehl" in names:
        return ToolCall("demo00071", "server_befehl", {"server": match.group(1), "befehl": match.group(2)})
    return None


def _control_call(question: str, names: set[str]) -> ToolCall | None:
    """Werkzeugaufruf für eine Bitte, Ægis selbst zu bedienen."""
    server = _server_call(question, names) or _tresor_call(question, names)
    if server:
        return server
    desk = _desktop_call(question, names)
    if desk:
        return desk
    match = _SETTINGS_SET_RE.search(question)
    if match and "change_settings" in names:
        key = "temperature" if match.group(1).lower().startswith("temp") else "company_name"
        value = match.group(2).strip().replace(",", ".") if key == "temperature" else match.group(2).strip()
        return ToolCall("demo00040", "change_settings", {"values": {key: value}})
    match = _USER_CREATE_RE.search(question)
    if match and "manage_users" in names:
        args = {"action": "anlegen", "name": match.group(1).strip(" „“\""), "email": match.group(2).strip()}
        if match.group(3):
            args["role"] = match.group(3)
        return ToolCall("demo00041", "manage_users", args)
    match = _TODO_DELETE_RE.search(question)
    if match and "delete_todo" in names:
        return ToolCall("demo00042", "delete_todo", {"id": int(match.group(1))})
    match = _RADAR_PAUSE_RE.search(question)
    if match and "ai_radar_manage" in names:
        return ToolCall("demo00043", "ai_radar_manage", {"action": "pausieren", "source": match.group(1).strip()})
    match = _SETTINGS_SHOW_RE.search(question)
    if match and "show_settings" in names:
        return ToolCall("demo00044", "show_settings", {"group": match.group(1).lower()})
    if _KEYS_RE.search(question) and "api_keys" in names:
        return ToolCall("demo00045", "api_keys", {})
    if _SYNC_FULL_RE.search(question) and "sync_control" in names:
        return ToolCall("demo00055", "sync_control", {"action": "alles_nachholen"})
    if _UPDATE_RE.search(question) and "server_update" in names:
        return ToolCall("demo00049", "server_update",
                        {"action": "jetzt_pruefen" if _UPDATE_NOW_RE.search(question) else "status"})
    if _STATUS_RE.search(question) and "system_status" in names:
        return ToolCall("demo00046", "system_status", {})
    match = _FT_START_RE.search(question)
    if match and "finetune_train" in names:
        args = {"action": "starten", "dataset": match.group(1).strip()}
        if match.group(2):
            args["base_model"] = match.group(2).strip()
        return ToolCall("demo00047", "finetune_train", args)
    if _FT_OVERVIEW_RE.search(question) and "finetune_overview" in names:
        return ToolCall("demo00048", "finetune_overview", {})
    match = _FT_REVIEW_RE.search(question)
    if match and "finetune_train" in names:
        return ToolCall("demo00056", "finetune_train", {"action": "status", "training": match.group(1).strip()})
    match = _FT_AUGMENT_RE.search(question)
    if match and "finetune_dataset" in names:
        return ToolCall("demo00049", "finetune_dataset", {"action": "erweitern", "dataset": match.group(1).strip(),
                                                          "umformulierungen": 2, "abgrenzung": 8,
                                                          "zustaendig": "die IT-Hotline"})
    match = _FT_RENAME_RE.search(question)
    if match and "finetune_rename_model" in names:
        return ToolCall("demo00051", "finetune_rename_model", {"modell": match.group(1).strip(),
                                                               "neuer_name": match.group(2).strip()})
    match = _FT_PRESET_RE.search(question)
    if match and "finetune_dataset" in names:
        wanted = match.group(1).lower()
        key = next((k for word, k in _PRESET_WORDS if word in wanted), "")
        if key:
            args = {"action": "vorlage", "vorlage": key}
            if key in ("osint-recherche", "desktop-bedienen"):  # Umfang aus der Bitte: „kompakt“, „sehr groß“
                size = "kompakt" if "kompakt" in wanted or "klein" in wanted else "sehr-gross" \
                    if re.search(r"sehr\s+gro(?:ß|ss)", wanted) else ""
                if size:
                    args["umfang"] = size
            return ToolCall("demo00052", "finetune_dataset", args)
    match = _FT_WEB_RE.search(question)
    if match and "finetune_dataset" in names:
        whole = "ganze" in question.lower() or "bereich" in match.group(2).lower()
        return ToolCall("demo00053", "finetune_dataset", {"action": "aus_web", "dataset": match.group(3).strip(),
                                                          "adressen": [match.group(1).strip()],
                                                          "bereich": "bereich" if whole else "seiten"})
    match = _FT_PREPARE_RE.search(question)
    if match and "finetune_dataset" in names:
        return ToolCall("demo00055", "finetune_dataset", {"action": "aufbereiten", "dataset": match.group(1).strip()})
    if _FT_HUB_TIPS_RE.search(question) and "finetune_dataset" in names:
        return ToolCall("demo00057", "finetune_dataset", {"action": "hf_empfehlungen"})
    match = _FT_HUB_RE.search(question)
    if match and "finetune_dataset" in names:
        return ToolCall("demo00054", "finetune_dataset", {"action": "hf_suchen", "suche": match.group(1).strip()})
    match = _FT_VARIANTS_RE.search(question)
    if match and "finetune_train" in names:
        args = {"action": "varianten", "dataset": match.group(1).strip()}
        if match.group(2):
            args["base_model"] = match.group(2).strip()
        return ToolCall("demo00050", "finetune_train", args)
    return None


def _confirmed_call(messages: list[dict], names: set[str]) -> ToolCall | None:
    """„Ja“ auf eine Rückfrage: dieselbe Bitte wie zuvor noch einmal, jetzt mit Bestätigung."""
    if len(messages) < 3 or not _YES_RE.match(messages[-1].get("content") or ""):
        return None
    previous, before = messages[-2], messages[-3]
    if previous["role"] != "assistant" or "**Rückfrage:**" not in (previous.get("content") or "") \
            or before["role"] != "user":
        return None
    call = _control_call(before.get("content") or "", names)
    if call:
        call.arguments["bestaetigung"] = True
    return call


_CONTROL_NAMES = {"change_settings", "manage_users", "delete_todo", "ai_radar_manage", "show_settings", "api_keys",
                  "system_status", "server_update", "sync_control", "finetune_overview", "finetune_train", "finetune_dataset", "finetune_rename_model",
                  "desktop_zugriff", "desktop_ablauf"}


_LIVE_SEEN_RE = re.compile(r"Live-Bild von „(.+?)“ – (?:Bildschirm, vorne: (.+?)|Webseite im Browser von Ægis), (\d+) × (\d+) Punkte")


def _live_seen(note: str) -> str:
    """What the demo says about the live picture of a desktop session – one whole sentence per case."""
    match = _LIVE_SEEN_RE.search(note)
    if not match:
        return "Ich sehe live zu."
    name, program, width, height = match.groups()
    if program is None:
        return f"Ich sehe live zu: Bild von „{name}“ – Webseite im Browser von Ægis, {width} × {height} Punkte."
    return f"Ich sehe live zu: Bild von „{name}“ – Bildschirm, vorne: {program}, {width} × {height} Punkte."


def _kurz(result: object) -> str:
    """A short one-line step result (e.g. which button was clicked) – lists stay out of the demo answer."""
    text = str(result or "")
    if text.startswith("\n") and ("Geändert seit" in text or "Keine Änderung" in text or "Text der Webseite" in text):
        lines = text.strip().splitlines()[:8 if "Text der Webseite" not in text else 20]  # change list (D7), page (D11)
        return "\n" + "\n".join(f"   {line}" for line in lines)
    if text.startswith("\n"):  # kopierter Text
        return f" – „{text.strip()}“" if 0 < len(text.strip()) <= 120 and "\n" not in text.strip() else ""
    return f" – {text}" if text and len(text) <= 120 else ""


def _control_answer(name: str, data: dict) -> str | None:
    if name == "desktop_ablauf" and data.get("gespeichert"):
        steps = "\n".join(f"{n}. {s}" for n, s in enumerate(data.get("schritte") or [], 1))
        return (f"Gespeichert als Ablauf **{data['gespeichert']}** für {data.get('rechner')}:\n\n{steps}\n\n"
                f"Zum Wiederholen genügt: „Starte den Ablauf „{data['gespeichert']}““. Erlauben müssen Sie es dann wieder.")
    if name == "desktop_ablauf":
        name = "desktop_zugriff"  # started: a request like any other
    rechner = data.get("rechner") or "Ihrem Rechner"
    if name == "desktop_zugriff" and data.get("wartet_auf_erlaubnis"):
        steps = "\n".join(f"{n}. {s}" for n, s in enumerate(data.get("schritte") or [], 1))
        return (f"Dafür muss ich auf **{rechner}** zugreifen:\n\n{steps}\n\n"
                "Noch ist nichts passiert. Tippen Sie auf **Erlauben**, dann lege ich los – das Ergebnis erscheint "
                "danach hier im Gespräch.")
    if name == "desktop_zugriff" and data.get("erlaubt") and data.get("zugriff_id"):
        live = data.get("durch") == "die Live-Sitzung"
        if data.get("fertig"):  # Ergebnis kam im selben Zug zurück (Live-Sitzung oder Überschreibung)
            lines = "\n".join(f"{n}. {'✓' if s.get('ok') else '✗'} {s.get('schritt')}" + _kurz(s.get("ergebnis"))
                              for n, s in enumerate(data.get("schritte") or [], 1))
            # whole sentences, so that each one has its own translation
            head = (f"Erledigt – in der Live-Sitzung ohne neue Rückfrage auf **{rechner}**:" if live else
                    f"Erledigt – durch die Sicherheits-Überschreibung ohne Rückfrage auf **{rechner}**:")
            return (f"{head}\n\n{lines}" + (f"\n\n{data['fehler']}" if data.get("fehler") else "") +
                    ("\n\nSagen Sie einfach, was als Nächstes passieren soll." if live else ""))
        steps = "\n".join(f"{n}. {s}" for n, s in enumerate(data.get("schritte") or [], 1))
        intro = (f"Die Live-Sitzung läuft – ich greife ohne Rückfrage auf **{rechner}** zu:" if live else
                 f"Die Sicherheits-Überschreibung ist aktiv – ich greife ohne Rückfrage auf **{rechner}** zu:")
        return f"{intro}\n\n{steps}\n\nDas Ergebnis erscheint gleich hier."
    if data.get("ausgefuehrt") is False and data.get("rueckfrage"):
        return f"**Rückfrage:** {data['rueckfrage']}\n\nAntworten Sie mit „ja“, dann führe ich es aus."
    if data.get("abgebrochen"):
        return "In Ordnung, ich habe nichts geändert."
    if data.get("fehler"):
        return f"Das geht so nicht: {data['fehler']}"
    if name == "manage_users" and data.get("angelegt"):
        return (f"Erledigt – das Konto **{data['angelegt']}** ({data.get('rolle')}) ist angelegt. Das Startpasswort steht "
                "nur in der angehängten Datei; bitte sicher weitergeben. Nach der ersten Anmeldung setzt die Person ein "
                "eigenes Passwort.")
    if name == "change_settings":
        changed = data.get("geaendert") or []
        return ("Erledigt – geändert: **" + ", ".join(changed) + "**.") if changed else (data.get("hinweis") or "Nichts geändert.")
    if name == "show_settings":
        rows = data.get("einstellungen") or []
        lines = ["| Einstellung | Wert |", "|---|---|"]
        lines += [f"| {r['name']} | {r['wert'] if r['wert'] != '' else '–'} |" for r in rows[:14]]
        return "Das ist eingestellt:\n\n" + "\n".join(lines) + "\n\nÄndern kann ich das hier im Chat – sagen Sie einfach, was."
    if name == "api_keys":
        counts = data.get("zaehlung") or {}
        lines = [f"Von {sum(counts.values())} Schlüsseln sind **{counts.get('ok', 0)} geprüft und in Ordnung**, "
                 f"{counts.get('gesetzt', 0)} hinterlegt (noch nicht geprüft), {counts.get('fehler', 0)} fehlerhaft und "
                 f"{counts.get('fehlt', 0)} fehlen.", ""]
        lines += [f"- **{k['dienst']}** – {k['zustand']}" for k in (data.get("schluessel") or [])[:10]]
        lines += ["", "Werte zeige ich nie an, und neue Schlüssel nehme ich im Chat nicht an – die trägt ein Admin unter "
                      "Einstellungen → Schlüssel & Zugänge ein. Prüfen kann ich sie hier."]
        return "\n".join(lines)
    if name == "system_status":
        tg = data.get("telegram") or {}
        return "\n".join([f"**Ægis {data.get('version')}** läuft als {data.get('betrieb')} für {data.get('firma')}.", "",
                          f"- KI-Anbieter: {data.get('ki_anbieter')}" + (f" ({data['modell']})" if data.get("modell") else ""),
                          f"- Telegram: {'aktiv' if tg.get('aktiv') else 'aus'}",
                          f"- Mitteilungen: {'an' if data.get('mitteilungen') else 'aus'}",
                          f"- Abgleich: {(data.get('abgleich') or {}).get('rolle')}"])
    if name == "sync_control" and "an_den_server" in data:
        names = {"social_messages": "WhatsApp-Nachrichten", "social_chats": "WhatsApp-Chats", "social_contacts":
                 "WhatsApp-Kontakte", "social_media": "WhatsApp-Bilder", "documents": "Dokumente",
                 "knowledge_bases": "Wissensdatenbanken", "messages": "Chat-Nachrichten", "audit_log": "Protokolleinträge"}
        lines = [f"**{data['erledigt']}**", "",
                 f"- An den Server nachgeliefert: **{data['an_den_server']:,}**".replace(",", ".")]
        lines += [f"  - {names.get(t, t)}: {n:,}".replace(",", ".") for t, n in sorted((data.get("tabellen") or {}).items(),
                                                                                    key=lambda x: -x[1])]
        lines += [f"- Vom Server geholt: **{data['vom_server']:,}**".replace(",", "."), "",
                  "Einmal am Tag prüft Ægis das ab jetzt von selbst."]
        return "\n".join(lines)
    if name == "server_update":
        if not data.get("eingerichtet"):
            return data.get("hinweis") or "Automatische Updates sind hier nicht eingerichtet."
        lines = [f"**{data.get('erledigt') or data.get('meldung')}**", "",
                 f"- Installiert {data.get('wo')}: **{data.get('installiert')}**"
                 + (f" (neueste: {data['neueste_version']})" if data.get("neueste_version") else ""),
                 f"- Zuletzt geprüft: {data.get('zuletzt_geprueft') or '–'}"
                 + (f", nächste Prüfung {data['naechste_pruefung']}" if data.get("naechste_pruefung") else ""),
                 f"- Automatisch: {'pausiert' if data.get('pausiert') else 'an (alle 15 Minuten)'}"]
        if data.get("letztes_update"):
            lines.append(f"- Letztes Update: {data['letztes_update']}")
        if data.get("verlauf"):
            lines += ["", "Verlauf:"] + [f"- {v}" for v in data["verlauf"]]
        return "\n".join(lines)
    if name == "finetune_overview":
        here = data.get("dieser_rechner") or {}
        fits = [m for m in data.get("basismodelle") or [] if not m["passt"].startswith("zu groß")]
        lines = [(f"**Ja – {here.get('chip')} mit {here.get('arbeitsspeicher_gb')} GB kann feintunen.** " if here.get("kann_feintunen")
                  else f"**Dieser Rechner kann selbst nicht feintunen:** {here.get('grund')} ") +
                 f"Empfehlung: **{next((m['name'] for m in fits if m['empfohlen']), '–')}**.", "",
                 "| Basismodell | Passt | Tempo im Training |", "|---|---|---|"]
        lines += [f"| {m['name']} | {m['passt']} | ~{m['trainings_tokens_pro_sekunde']} Tokens/s |" for m in fits]
        lines += ["", data.get("hinweis") or ""]
        return "\n".join(lines)
    if name == "finetune_dataset" and "abgrenzungsbeispiele" in data:
        return (f"Erledigt – **{data['hinzugefuegt']} neue Beispiele**: {data['umformulierungen']} Umformulierungen und "
                f"{data['abgrenzungsbeispiele']} Abgrenzungs-Beispiele ({data['lehrer']}). Der Datensatz hat jetzt "
                f"{data['beispiele_jetzt']} Beispiele.")
    if name == "finetune_rename_model" and data.get("umbenannt"):
        text = f"Erledigt – das Modell heißt jetzt **{data['anzeigename']}** (Kennung `{data['kennung']}`, vorher `{data['vorher']}`)."
        return text + "".join(f"\n\n{n}" for n in data.get("hinweise") or [])
    if name == "finetune_dataset" and data.get("testfragen") is not None and data.get("angelegt"):
        flows = (f" – darunter {data['werkzeug_ablaeufe']} Werkzeug-Abläufe" if data.get("werkzeug_ablaeufe") else "")
        if data.get("mit_bild"):
            flows += f" und {data['mit_bild']} Beispiele mit Bild"
        return (f"Übernommen – **{data['name']}** mit {data['beispiele']} Beispielen{flows}, davon {data['testfragen']} "
                f"als Testfragen beiseitegelegt. Er ist sofort trainierbar: [Datensatz öffnen]({data['link']}). "
                f"{data.get('hinweis', '')}")
    if name == "finetune_dataset" and data.get("adressen"):
        where = "die Seite und verlinkte Seiten im selben Bereich" if data.get("bereich") == "bereich" else "die Seite"
        return (f"Ich lese jetzt {where} ({', '.join(data['adressen'])}) und mache daraus Beispiele – Fragen und "
                f"Antworten direkt, den übrigen Text über die normale Erzeugung. {data.get('hinweis', '')} "
                f"Fortschritt: [Datensatz öffnen]({data['link']}).")
    if name == "finetune_dataset" and data.get("aufbereitet"):
        return (f"Erledigt – **{data['name']}** ist fürs Training aufbereitet: {data['ergebnis']}. Der Datensatz hat "
                f"jetzt {data['beispiele_jetzt']} Beispiele: [Datensatz öffnen]({data['link']}).")
    if name == "finetune_dataset" and data.get("empfehlungen"):
        lines = ["Diese Hugging-Face-Datensätze habe ich auf Format und Lizenz geprüft:", "",
                 "| Datensatz | Wofür | Umfang | Lizenz |", "|---|---|---|---|"]
        lines += [f"| {e['titel']}{' 🔒' if e.get('gesperrt') else ''} | {e['gruppe']} | {e['umfang']} | {e['lizenz']} |"
                  for e in data["empfehlungen"][:10]]
        lines += ["", "Werkzeug- und Recherche-Abläufe übernehme ich mit Werkzeug-Zuordnung – dann rufen sie die "
                      "echten Ægis-Werkzeuge auf (Websuche, Webseite abrufen, OSINT). Einen großen OSINT-Ablauf-Datensatz "
                      "gibt es auf Hugging Face nicht, dafür nehme ich die Vorlage „OSINT“ dazu. "
                      f"Alle ansehen: [Feintuning → Öffentliche Datensätze]({data.get('link', '#/feintuning')})."]
        return "\n".join(lines)
    if name == "finetune_dataset" and "treffer" in data:
        if not data["treffer"]:
            return f"Auf Hugging Face habe ich zu „{data['suche']}“ nichts Passendes gefunden – vielleicht ohne „nur Deutsch“ oder englisch suchen."
        lines = [f"Auf Hugging Face gefunden zu „{data['suche']}“{' (nur Deutsch)' if data['nur_deutsch'] else ''}:", "",
                 "| Datensatz | Downloads | Größe | Lizenz |", "|---|---|---|---|"]
        lines += [f"| {t['kennung']}{' 🔒' if t['gesperrt'] else ''} | {t['downloads']:,} | {t['groesse'] or '–'} | "
                  f"{t['lizenz'] or '–'} |".replace(",", ".") for t in data["treffer"][:8]]
        lines += ["", f"Sagen Sie mir, welchen ich übernehmen soll – oder durchsuchen Sie sie selbst unter "
                      f"[Feintuning → Öffentliche Datensätze]({data['link']})."
                      + (" 🔒 = gesperrt, braucht einen Hugging-Face-Schlüssel (Einstellungen → Schlüssel & Zugänge)."
                         if "Schlüssel" in data.get("hinweis", "") and any(t["gesperrt"] for t in data["treffer"]) else "")]
        return "\n".join(lines)
    if name == "finetune_dataset" and data.get("quelle") and data.get("gestartet"):
        return (f"Ich übernehme jetzt bis zu {data['zeilen']} Zeilen aus **{data['quelle']}** ({data['format']}) in "
                f"„{data['name']}“. {data.get('hinweis', '')} Fortschritt: [Datensatz öffnen]({data['link']}).")
    if name == "finetune_train" and data.get("gruppe"):
        lines = [f"Gestartet – **{len(data['trainings'])} Varianten** laufen nacheinander:", ""]
        lines += [f"- {t['name']} ({t['methode']})" for t in data["trainings"]]
        lines += ["", f"Danach vergleiche ich sie an denselben Testfragen: [Vergleich öffnen]({data['link']})."]
        return "\n".join(lines)
    if name == "finetune_train" and data.get("status") == "Fertig" and (data.get("beratung") or data.get("bewertung")):
        lines = [f"**{data['name']}** ({data.get('basismodell')}) ist fertig."]
        ev = data.get("bewertung") or {}
        if ev:
            lines.append(f"- Bewertung an {ev.get('gemessen_an')}: {ev.get('vorher')} → **{ev.get('nachher')} Punkte**")
        tools = data.get("werkzeuge") or {}
        if tools:
            lines.append(f"- Werkzeuge: {tools['vorher']} → **{tools['nachher']} Punkte** ({tools['richtig']} Aufrufen "
                         f"ganz richtig) – {tools['fazit']}")
        probe = data.get("probelauf") or {}
        if probe:
            lines.append(f"- Probelauf im Lokal-Modus: {probe.get('hinweis')}"
                         + (f", Werkzeuge: {probe['werkzeuge']['hinweis']}" if probe.get("werkzeuge") else ""))
        advice = data.get("beratung") or {}
        if advice:
            lines += ["", f"**Meine Einschätzung:** {advice['fazit']}"]
            lines += [f"- **{t['titel']}** – {t['text']}" + (f" → *{t['umsetzen']}*" if t.get("umsetzen") else "")
                      for t in advice["tipps"]]
        lines += ["", f"[Training öffnen]({data.get('link')})"]
        return "\n".join(lines)
    if name == "finetune_train" and data.get("gestartet"):
        return (f"Gestartet – **{data.get('name')}** auf {data.get('basismodell')}, Dauer {data.get('dauer')}. "
                f"Fortschritt und Lernkurve: [Training öffnen]({data.get('link')}). Danach steht es als "
                f"`ollama:{data.get('modellname')}` im Lokal-Modus bereit.")
    if data.get("erledigt"):
        return f"Erledigt – {data['erledigt']}"
    return None



def _schedule_args(question: str) -> dict:
    """Leitet aus einem Satz wie „Fasse mir jeden Montag um 8 Uhr … zusammen“ den Rhythmus ab."""
    lowered = question.lower()
    time = _TIME_RE.search(question)
    args: dict = {"time": f"{int(time.group(1)):02d}:{time.group(2) or '00'}" if time else "08:00"}
    day = next((d for d in _DAYS if f"jeden {d}" in lowered), None)
    if day:
        args.update(rhythm="woechentlich", weekday=day.capitalize())
    elif "werktag" in lowered:
        args["rhythm"] = "werktags"
    elif "monat" in lowered:
        args.update(rhythm="monatlich", day=1)
    else:
        args["rhythm"] = "taeglich"
    prompt = _TIME_RE.sub("", _SCHEDULE_RE.sub("", question))
    prompt = re.sub(r"\s+", " ", prompt).strip(" ,.")
    prompt = re.sub(r"^(?:erstelle|plane|lege)\s+(?:mir\s+)?(?:bitte\s+)?einen\s+auftrag(?:\s+an)?\s*[:,]?\s*", "", prompt,
                    flags=re.IGNORECASE).strip(" ,.")
    args["prompt"] = prompt[0].upper() + prompt[1:] if prompt else question
    args["title"] = (args["prompt"][:57] + "…") if len(args["prompt"]) > 58 else args["prompt"]
    return args


def _overlap(query_words: set[str], text: str) -> int:
    """Zählt Suchwörter, die im Text vorkommen – auch gebeugt oder zusammengesetzt (gemeinsamer Wortanfang)."""
    words = set(tokenize(text))
    return sum(1 for q in query_words if any(q == w or (min(len(q), len(w)) >= 5 and q[:5] == w[:5]) for w in words))


def _best_sentences(text: str, query_words: set[str], limit: int = 2) -> tuple[str, int]:
    """Wählt die zur Frage passendsten Sätze eines Abschnitts. Liefert (Text, Trefferzahl)."""
    parts: list[str] = []
    for line in re.split(r"\n+", text):
        parts += re.split(r"(?<![0-9])(?<=[.!?])\s+", line)
    sentences = [s.strip() for s in parts if len(s.strip()) > 25 and s.strip()[-1] in ".!?"]
    if not sentences:
        return text.strip()[:280], _overlap(query_words, text)
    scored = sorted(((-_overlap(query_words, s), i, s) for i, s in enumerate(sentences)))[:limit]
    best = [item for item in scored if item[0] < 0] or scored[:1]
    return " ".join(s for _, _, s in sorted(best, key=lambda item: item[1]))[:420], -best[0][0]


class DemoProvider(Provider):
    id = "demo"
    label = "Demo-Modus (offline, ohne Sprachmodell)"

    def __init__(self, delay: float = 0.0):
        super().__init__()
        self.delay = delay

    @property
    def configured(self) -> bool:
        return True

    async def list_models(self) -> list[str]:
        return ["aegis-demo"]

    async def _say(self, text: str, on_delta: OnDelta) -> None:
        if not on_delta:
            return
        for part in re.findall(r"\S+\s*", text):
            await on_delta(part)
            if self.delay:
                await asyncio.sleep(self.delay)

    async def chat(self, model: str, messages: list[dict], tools: list[dict] | None = None,
                   on_delta: OnDelta = None, temperature: float = 0.3) -> ChatResult:
        names = {t["name"] for t in tools or []}
        seen = ""  # live picture of a desktop session (aegis/zugriff/live.py): the demo model only says that it came
        for i, m in enumerate(messages):
            if isinstance(m.get("content"), list):
                texts = [p.get("text", "") for p in m["content"] if p.get("type") == "text"]
                seen = next((t.strip() for t in texts if "[Live-Bild von" in t), "")
                messages = [*messages[:i], {**m, "content": "".join(t for t in texts if "[Live-Bild von" not in t)}, *messages[i + 1:]]
        last = messages[-1]
        question = next((m["content"] for m in reversed(messages) if m["role"] == "user"), "")
        # Angehängte Dateien gehören nicht zur eigentlichen Frage.
        question = question.split("\n\n--- Angehängte Datei", 1)[0].strip()
        # Like a real model, the demo follows the note on the answer language (servertext.with_language_note):
        # it understands a few English prompts and answers through the server's English catalog.
        language = servertext.noted_language(messages)
        asked = question
        if language == "en":
            question = _from_english(question)
        prompt_tokens = sum(estimate_tokens(m.get("content") or "") for m in messages)
        result = ChatResult(prompt_tokens=prompt_tokens)

        in_dossier = any(m["role"] == "system" and "<akte>" in (m.get("content") or "") for m in messages)
        system_text = next((m.get("content") or "" for m in messages if m["role"] == "system"), "")
        in_social = "<kontakt>" in system_text
        # Im normalen Chat erwähnter Kontakt ohne eigene Wissensdatenbank: Demo liest dessen WhatsApp-Akte
        in_social = in_social or ('quelle="erwaehnt"' in system_text
                                  and ("gibt es keine eigene Wissensdatenbank" in system_text
                                       or "## Datenbank-Auswahl" not in system_text))
        control = (_confirmed_call(messages, names) or _control_call(question, names)) if last["role"] == "user" else None
        if control and asked != question and control.arguments.get("anlass") == question.strip()[:200]:
            control.arguments["anlass"] = asked.strip()[:200]  # the reason in the user's own words
        if control:
            result.tool_calls.append(control)
        elif last["role"] == "user":
            osint = self._osint_call(question, names, in_dossier, in_social)
            match = _TODO_RE.search(question)
            remember = _REMEMBER_RE.search(question)
            found = list(_PAIR_RE.finditer(question)) if _CHART_RE.search(question) else []
            pairs = [(m.group(1), m.group(2)) for m in found]
            file_match = _FILE_RE.search(question)
            link_match = _KB_LINK_RE.search(question)
            if link_match and "link_knowledge" in names:
                result.tool_calls.append(ToolCall("demo00031", "link_knowledge", {
                    "contact": link_match.group(1).strip(" „“\""), "database": link_match.group(2).strip()}))
            elif osint:
                result.tool_calls.append(osint)
            elif _MEMORY_RE.search(question) and "<gedaechtnis>" in system_text:
                known = system_text.split("<gedaechtnis>", 1)[1].split("</gedaechtnis>", 1)[0].strip().split("\n")
                result.text = "Daran erinnere ich mich:\n\n" + "\n".join(
                    line if line.startswith("- ") else f"\n**{line}**" for line in known)
            elif file_match and "create_file" in names and not _DROP_RE.search(question):
                kind, rest = file_match.group(1), file_match.group(2).strip(" .:!")
                title = re.sub(r"(?i)^(?:über|zu|zum|zur|für|an)\s+", "", rest)[:60].strip() or kind.capitalize()
                title = title[0].upper() + title[1:]
                fmt = "pdf" if kind.lower() == "pdf" else "docx"
                result.tool_calls.append(ToolCall("demo00030", "create_file", {
                    "filename": f"{kind.capitalize()} {title}"[:80], "format": fmt,
                    "content": f"# {kind.capitalize()}: {title}\n\nErstellt von Ægis am {time.strftime('%d.%m.%Y')}.\n\n"
                               f"{question}\n"}))
            elif _DROP_RE.search(question) and "save_to_computer" in names:
                body = question.split(":", 1)[1].strip() if ":" in question else question
                title = _DROP_TITLE_RE.search(question)
                result.tool_calls.append(ToolCall("demo00008", "save_to_computer", {
                    "content": f"# {title.group(1) if title else 'Notiz'}\n\n{body}\n",
                    "filename": f"{title.group(1) if title else 'Notiz'}.md"}))
            elif remember and "remember" in names:
                result.tool_calls.append(ToolCall("demo00004", "remember",
                                                  {"fact": remember.group(1).strip().rstrip(".!")}))
            elif len(pairs) >= 2 and "create_chart" in names:
                head = question[:found[0].start()]
                title = re.sub(r"(?i)\b(erstell\w*|zeichne\w*|mach\w*|bitte|mir|ein(?:e|en)?|diagramm|grafik|chart|"
                               r"schaubild|als|zu|zum|zur|von|für|den|die|das|der)\b", " ", head)
                title = re.sub(r"\s+", " ", title).strip(" :,.–—-") or "Diagramm"
                unit_match = re.search(r"\s+in\s+(T?€|Mio\.? ?€|%|Stück|Std\.?|kg|t)$", title)
                unit = unit_match.group(1) if unit_match else ""
                title = title[:unit_match.start()] if unit_match else title
                result.tool_calls.append(ToolCall("demo00005", "create_chart", {
                    "title": title[0].upper() + title[1:], "type": "linie" if "verlauf" in question.lower() else
                    "anteile" if "anteil" in question.lower() else "balken",
                    "labels": [label.strip() for label, _ in pairs],
                    "series": [{"name": "Wert", "values": [float(v.replace(",", ".")) for _, v in pairs]}],
                    "unit": unit}))
            elif _SCHEDULE_RE.search(question) and "schedule_task" in names:
                result.tool_calls.append(ToolCall("demo00006", "schedule_task", _schedule_args(question)))
            elif _WEB_RE.search(question) and "web_search" in names:
                query = re.sub(r"\s+", " ", _WEB_STRIP.sub(" ", question)).strip(" ?.!,:") or question
                result.tool_calls.append(ToolCall("demo00007", "web_search", {"query": query}))
            elif match and "create_todo" in names:
                title = match.group(1).strip().rstrip(".!").strip()[:120] or "Neue Aufgabe"
                result.tool_calls.append(ToolCall("demo00001", "create_todo", {"title": title[0].upper() + title[1:]}))
            elif _LIST_RE.search(question) and "list_todos" in names:
                result.tool_calls.append(ToolCall("demo00002", "list_todos", {}))
            elif "search_knowledge" in names and len(tokenize(question)) >= 2:
                result.tool_calls.append(ToolCall("demo00003", "search_knowledge", {"query": asked}))
            else:
                result.text = (
                    "Hallo! Ich bin Ægis im **Demo-Modus** – ohne angebundenes Sprachmodell. "
                    "Ich kann trotzdem Ihre Wissensdatenbanken durchsuchen, im Web suchen, Aufgaben anlegen, "
                    "mir Dinge merken, Aufträge einplanen und Diagramme zeichnen. "
                    "Für echte Antworten hinterlegt ein Administrator unter *Einstellungen → Schlüssel & Zugänge* "
                    "einen API-Key, zum Beispiel für Mistral."
                )
        else:
            result.text = self._answer_from_tool(last, asked)
            if seen and last.get("name") == "desktop_zugriff":
                result.text += "\n\n" + _live_seen(seen)

        if result.text and language != servertext.SOURCE:
            result.text = servertext.translate_message(result.text, language)
        if result.text:
            await self._say(result.text, on_delta)
        result.completion_tokens = estimate_tokens(result.text) + 12 * len(result.tool_calls)
        return result

    @staticmethod
    def _osint_call(question: str, names: set[str], in_dossier: bool, in_social: bool = False) -> ToolCall | None:
        """OSINT und Recherche-Akten im Demo-Modus: einfache Muster statt Sprachverständnis."""
        if (m := _WA_DRAFT_RE.search(question)) and "whatsapp_draft" in names and (m.group(1) or in_social):
            return ToolCall("demo00020", "whatsapp_draft", {"contact": m.group(1) or "", "instruction": (m.group(2) or "").strip()})
        if _WA_OVERVIEW_RE.search(question) and "whatsapp_overview" in names:
            return ToolCall("demo00021", "whatsapp_overview", {})
        if _WA_PROFILE_RE.search(question) and "whatsapp_my_profile" in names:
            return ToolCall("demo00022", "whatsapp_my_profile", {})
        if in_social and "whatsapp_contact" in names:
            return ToolCall("demo00023", "whatsapp_contact", {})
        if (m := _DOSSIER_NOTE_RE.search(question)) and in_dossier and "osint_dossier_add" in names:
            text = m.group(1).strip().rstrip(".!")
            text = text[0].upper() + text[1:]
            words = text.split()
            title = " ".join(words[:6]) + (" …" if len(words) > 6 else "")
            return ToolCall("demo00010", "osint_dossier_add", {"content": text + ".", "title": title})
        if (m := _OSINT_PERSON_RE.search(question)) and "osint_person" in names:
            anlass = _OSINT_ANLASS_RE.search(question)
            args = {"name": m.group(1).strip(), "purpose": "geschaeftspartner"}
            if m.group(2):
                args["ort"] = m.group(2).strip()
            if anlass:
                args.update(anlass=anlass.group(1).strip(), berechtigtes_interesse="interesse" in question.lower())
            if re.search(r"ohne\s+(?:ort|standort)", question, re.IGNORECASE):
                args["ohne_standort_und_bild"] = True
            return ToolCall("demo00015", "osint_person", args)
        if (m := _OSINT_COMPANY_RE.search(question)) and "osint_company" in names:
            return ToolCall("demo00011", "osint_company", {"name": m.group(1).strip(" „“\""),
                                                            "purpose": "lieferantenpruefung"})
        if (m := _OSINT_DOMAIN_RE.search(question)) and "osint_domain" in names:
            return ToolCall("demo00012", "osint_domain", {"domain": m.group(1), "purpose": "angriffsflaeche"})
        if (m := _DOSSIER_CREATE_RE.search(question)) and "osint_dossier_create" in names:
            return ToolCall("demo00013", "osint_dossier_create", {"title": m.group(1).strip(" „“\"")})
        if in_dossier and "osint_dossier_read" in names:
            return ToolCall("demo00014", "osint_dossier_read", {})
        return None

    def _answer_from_tool(self, message: dict, question: str) -> str:
        try:
            data = json.loads(message["content"])
        except ValueError:
            data = {}
        name = message.get("name")
        if name == "search_knowledge":
            hits = data.get("treffer") or []
            if not hits:
                return ("Dazu habe ich in den freigegebenen Wissensdatenbanken **nichts gefunden**. "
                        "Bitte formulieren Sie die Frage anders oder lassen Sie das passende Dokument hochladen.")
            words = set(tokenize(question)) - _STOP_EN
            picked = [(hit, *_best_sentences(hit["text"], words)) for hit in hits]
            relevant = [item for item in picked if item[2] > 0][:3] or picked[:1]
            lines = ["Dazu habe ich in den Unterlagen Folgendes gefunden:", ""]
            for hit, sentences, _ in relevant:
                lines.append(f"- {sentences} [{hit['quelle']}]")
            lines += ["", "*Demo-Modus: Die Passagen stammen wörtlich aus den Quellen – "
                          "ein Sprachmodell würde sie zu einer Antwort zusammenfassen.*"]
            return "\n".join(lines)
        control_text = _control_answer(name, data) if name in _CONTROL_NAMES else None
        if control_text:
            return control_text
        if data.get("fehler") and name != "create_todo":
            return f"Das hat nicht geklappt: {data['fehler']}"
        if name == "wallet":
            if data.get("rueckfrage"):
                return "**Rückfrage:** " + data["rueckfrage"].rstrip("?") + "?"
            if data.get("fehler"):
                return ("**Geldsperre:** " if data.get("gesperrt") else "Das hat nicht geklappt: ") + data["fehler"]
            if data.get("ok") and data.get("transaktion"):
                return (f"Erledigt: **{data['betrag']}** (≈ {_de_eur(data['eur'])} €) an {data['empfaenger']}"
                        + (f" für „{data['zweck']}“" if data.get("zweck") else "") + f". Heute noch frei: {_de_eur(data['noch_heute'])} €."
                        + (f" [Transaktion ansehen]({data['link']})" if data.get("link") else ""))
            if "kontostand" in data:
                k = data["kontostand"]
                parts = ", ".join(f"{p['amount']} {p['asset']}" for p in k.get("posten", []))
                return (f"**{data['wallet']}**: {parts} (≈ {_de_eur(k.get('eur', 0))} €). Heute ausgegeben "
                        f"{_de_eur(data['ausgegeben_eur']['heute'])} € von {_de_eur(data['grenzen_eur']['tag'])} €.")
            items = data.get("wallets") or []
            return "Deine Wallets:\n\n" + "\n".join(
                f"- **{w['wallet']}** ({w['netz']}): heute {_de_eur(w['ausgegeben_eur']['heute'])} € von {_de_eur(w['grenzen_eur']['tag'])} €"
                + (" – **gesperrt**" if w.get("gesperrt") else "") for w in items)
        if name == "konnektor":
            if data.get("rueckfrage"):
                return "**Rückfrage:** " + data["rueckfrage"].rstrip("?") + "?"
            result = data.get("ergebnis") or {}
            if "termine" in result:
                rows = result["termine"]
                return (f"In **{data['konnektor']}** stehen {len(rows)} Termine an:\n\n"
                        + "\n".join(f"- {t['wann']} – **{t['titel']}**" + (f" ({t['ort']})" if t.get("ort") else "") for t in rows))
            return f"**{data.get('konnektor')}** – {data.get('aktion')}:\n\n```json\n{json.dumps(result, ensure_ascii=False, indent=1)[:1500]}\n```"
        if name in ("server_skill", "server_befehl"):
            if data.get("rueckfrage"):
                return f"{data['rueckfrage']}?" if not data["rueckfrage"].endswith("?") else data["rueckfrage"]
            steps = data.get("schritte") or ([data] if "exit" in data else [])
            head = (f"Skill **{data.get('skill')}** auf **{data.get('server')}** ({data.get('ziel')}): "
                    + ("alles erfolgreich." if data.get("erfolgreich") else "nicht alles ging durch.")
                    if name == "server_skill" else f"Auf **{data.get('server')}** ausgeführt:")
            lines = [head, ""]
            for step in steps:
                output = (step.get("ausgabe") or "").strip().splitlines()
                lines.append(f"**Schritt {step.get('schritt', 1)}:** `{step.get('befehl')}` → Exit {step.get('exit')}"
                             + (f" – {step['fehler']}" if step.get("fehler") else ""))
                if output:
                    lines += ["", "```", *output[:8], "```"]
                lines.append("")
            if data.get("nicht_ausgefuehrt"):
                lines.append(f"Nicht ausgeführt (nach dem Fehler angehalten): {data['nicht_ausgefuehrt']}")
            return "\n".join(lines)
        if name == "web_search":
            hits = data.get("treffer") or []
            if not hits:
                return "Die Websuche hat **keine Treffer** geliefert. Bitte versuchen Sie eine andere Formulierung."
            lines = ["Das habe ich im Web gefunden:", ""]
            lines += [f"- **{hit['titel']}** – {hit['auszug']} [{hit['quelle']}]" for hit in hits[:4]]
            lines += ["", "*Demo-Modus: Ein Sprachmodell würde die Treffer lesen und zu einer Antwort "
                          "zusammenfassen.*"]
            return "\n".join(lines)
        if name == "remember":
            return (f"Gemerkt: **{data.get('gemerkt', '')}**. Das berücksichtige ich ab jetzt in jedem Gespräch – "
                    "auch in Telegram.")
        if name == "schedule_task":
            return (f"Eingeplant: **{data.get('auftrag', '')}** – {data.get('wann', '')}. "
                    f"Der nächste Lauf ist am {data.get('naechster_lauf', '')}. "
                    f"Zustellung: {data.get('zustellung', '')}.")
        if name == "save_to_computer":
            if data.get("pfad"):
                return f"Erledigt – die Datei liegt auf Ihrem Rechner: **{data['pfad']}**"
            return (f"Die Datei **{data.get('bereit_zum_ablegen')}** ist bereit. Sie landet im Ordner "
                    f"**{data.get('ziel')}**, sobald Ægis auf Ihrem Mac offen ist – im Browser speichern Sie sie "
                    "mit einem Klick.")
        if name == "create_chart":
            return f"Hier ist das Diagramm **{data.get('diagramm', '')}** ({data.get('typ', '')})."
        if name == "osint_person":
            if data.get("rueckfrage"):
                return ("Gern – damit ich die richtige Person finde und die Prüfung sauber dokumentiert ist, brauche ich "
                        "noch kurz:\n\n- **Anlass** der Prüfung (z. B. Vertrag, Termin)\n- den **ungefähren Wohn- oder "
                        "Arbeitsort** – und, falls vorhanden, ein **Foto** (ich werte nur Aufnahmeort und -datum aus, "
                        "keine Gesichter)\n- deine Bestätigung, dass ein **berechtigtes geschäftliches Interesse** "
                        "besteht\n\nHast du weder Ort noch Bild, lege ich dir bis zu drei Kandidaten-Akten vor.")
            people = data.get("kandidaten") or []
            if not people:
                return (f"Zu **{data.get('name')}** gibt es keinen Eintrag im Handelsregister – bei Privatpersonen und "
                        f"Angestellten ist das normal. [Personenprüfung]({data.get('bericht')})")
            lines = [f"**Personenprüfung {data.get('name')}** – {len(people)} "
                     f"{'Kandidat' if len(people) == 1 else 'Kandidaten'} aus {data.get('gleichnamige_eintraege')} "
                     "gleichnamigen Einträgen im Handelsregister:", ""]
            for p in people:
                lines.append(f"**{p['kandidat']}. {p['name']}, {p.get('wohnort_laut_register') or 'ohne Ort'}** "
                             f"(Jahrgang {p.get('jahrgang') or '–'}) – Übereinstimmung **{p['uebereinstimmung_prozent']} %**")
                lines += [f"   - {f}" for f in (p.get("funktionen") or [])[:3]]
                fam = p.get("familienstand")
                if isinstance(fam, dict):
                    lines.append(f"   - Familienstand: {fam['angabe']} (Selbstauskunft, wörtlich zitiert)")
                for r in (p.get("verbindungen") or [])[:2]:
                    lines.append(f"   - {r['name']}: {r['beziehung']} ({r['sicherheit']})")
                lines.append(f"   - [Akte öffnen]({p['akte']})")
            if data.get("personen_akten"):
                lines += ["", "Ich habe für jeden Kandidaten eine **Personen-Akte** angelegt: "
                          + ", ".join(f"[{d['titel']}]({d['link']})" for d in data["personen_akten"]) + "."]
            lines += ["", "Bewusst weggelassen: Gesichtserkennung, soziale Netzwerke, Familienstand aus Indizien, "
                          f"Privatanschriften. [Vollständiger Bericht]({data.get('bericht')})"]
            return "\n".join(lines)
        if name in ("osint_company", "osint_domain", "osint_ip", "osint_sanctions"):
            findings = [f for f in data.get("befunde") or [] if f["schwere"] != "ok"]
            lines = [f"**{data.get('art')}: {data.get('ziel')}** – Risiko **{data.get('risiko')}** "
                     f"({data.get('punkte')} von 100 Punkten).", ""]
            if findings:
                lines.append("Die wichtigsten Befunde:")
                lines += [f"- **{f['titel']}** ({f['schwere']})" + "".join(f" [{n}]" for n in f["quellen"][:2])
                          for f in findings[:6]]
            else:
                lines.append("Keine Auffälligkeiten in den öffentlichen Quellen.")
            reg = data.get("handelsregister") or {}
            if reg.get("kandidaten"):
                lines += ["", "Im Handelsregister gibt es mehrere passende Firmen – welche ist gemeint?"]
                lines += [f"- {c['firma']}, {c['register']} ({c['gericht']})" for c in reg["kandidaten"][:5]]
            elif reg.get("kennzahlen_eur"):
                last = reg["kennzahlen_eur"][-1]
                revenue = f"{last['revenue'] / 1e6:.1f}".replace(".", ",") if last.get("revenue") else "–"
                lines += ["", f"Laut Handelsregister ({reg['register']}) lag der Umsatz {last['year']} bei {revenue} "
                              f"Mio. € mit {int(last['employees'] or 0)} Mitarbeitern – die Entwicklung zeigen die "
                              "Diagramme."]
            check = data.get("quellenabgleich") or {}
            if check.get("abweichungen"):
                lines += ["", f"Der Quellenabgleich zeigt {check['abweichungen']} Abweichungen: "
                              + ", ".join(w["merkmal"] for w in check["widersprueche"][:5]) + "."]
            if (data.get("standort") or {}).get("bild"):
                lines += ["", f"Firmensitz: {data['standort']['gebaeude']} – das 3D-Modell hängt an."]
            lines += ["", f"[Vollständiger OSINT-Bericht]({data.get('bericht')})"]
            if data.get("akte"):
                lines.append(f"*{data['akte']}*")
            lines += ["", "*Treffer und Befunde sind Hinweise aus öffentlichen Quellen und müssen geprüft werden.*"]
            return "\n".join(lines)
        if name == "osint_dossier_read":
            titles = re.findall(r"^## \d+\. (.+)$", data.get("inhalt", ""), re.MULTILINE)
            risks = re.findall(r"Risiko (\w+) \((\d+)/100\)", data.get("inhalt", ""))
            lines = [f"Die Akte **{data.get('titel')}** enthält {data.get('eintraege')} Einträge, davon "
                     f"{data.get('recherchen')} Recherchen:", ""]
            lines += [f"- {t}" for t in titles[-8:]]
            if risks:
                lines += ["", "Bewertungen der Recherchen: " + ", ".join(f"Risiko {r} ({p}/100)" for r, p in risks)]
            lines += ["", "*Demo-Modus: Ein Sprachmodell würde die Einträge lesen und Ihre Frage gezielt "
                          "beantworten.*"]
            return "\n".join(lines)
        if name == "osint_dossier_add":
            return f"Festgehalten in der Akte **{data.get('akte')}**: {data.get('inhalt') or data.get('eintrag')}"
        if name == "osint_dossier_create":
            return (f"Ich habe die Recherche-Akte [{data.get('titel')}]({data.get('link')}) angelegt. "
                    "Dort sammeln Sie Recherchen, Notizen und Links – und können mir Fragen dazu stellen.")
        if name == "whatsapp_overview":
            lines = [f"Ihre Kontakt-Bilanz liegt bei **{data.get('soziale_bilanz')} von 100**.", ""]
            lines += [f"- **{r['beziehung']}**: {r['im_rhythmus']} von {r['kontakte']} im Rhythmus, "
                      f"{r['kontakttage_30']} Kontakttage in 30 Tagen" for r in data.get("nach_beziehung") or []]
            if data.get("hinweise"):
                lines += ["", "Vorschläge:"] + [f"- **{h['titel']}** – {h['text']}" for h in data["hinweise"][:4]]
            lines += ["", f"Details: [Übersicht]({data.get('link')})"]
            return "\n".join(lines)
        if name == "whatsapp_my_profile":
            rules = data.get("schreibstil") or []
            return "\n".join([f"Sie sind eher **{data.get('tagestyp')}** (am aktivsten um {data.get('aktivste_stunde')}), antworten "
                              f"im Median nach {data.get('antwortzeit_median')} und beginnen {data.get('gespraeche_begonnen_prozent')} % "
                              "der Gespräche.", "", "Ihr Schreibstil:"] + [f"- {r}" for r in rules[:6]]
                             + ["", f"Mehr in [Mein Profil]({data.get('link')})."])
        if name == "whatsapp_contact":
            akte = data.get("akte", "")
            keep = [line for line in akte.splitlines() if line.startswith("- ") and "–" in line or line.startswith("- Gespräche")
                    or line.startswith("- Antwortzeit") or line.startswith("- Letzter Kontakt")][:8]
            return "\n".join([f"Das weiß ich über **{data.get('kontakt')}** aus Ihren Chats:", ""] + keep
                              + ["", "*KI-Einschätzung des Kommunikationsverhaltens, keine Diagnose. Demo-Modus: Ein Sprachmodell "
                                 "würde Ihre Frage gezielt beantworten.*", "", f"[Kontakt öffnen]({data.get('link')})"])
        if name == "whatsapp_draft":
            drafts = data.get("entwuerfe") or []
            lines = [f"Hier sind drei Entwürfe an **{data.get('kontakt')}** in Ihrem Stil:", ""]
            lines += [f"{i}. „{text}“ (Stil {score} %)" for i, (text, score) in
                      enumerate(zip(drafts, data.get("stil_treffer") or [0] * len(drafts)), 1)]
            lines += ["", f"Ich sende nichts. [Entwurf prüfen und freigeben]({data.get('freigabe')}) – dann kopieren oder in "
                          "WhatsApp öffnen und selbst senden."]
            return "\n".join(lines)
        if name == "create_file":
            text = f"Fertig – **{data.get('datei')}** steht unten zum Herunterladen bereit."
            if data.get("abgelegt_in_datenbank"):
                text += (f" Außerdem habe ich das Dokument in der Wissensdatenbank **{data['abgelegt_in_datenbank']}** "
                         "im Ordner „Von Ægis“ abgelegt – dort finden Sie es jederzeit wieder.")
            return text
        if name == "link_knowledge":
            return (f"Erledigt: {'; '.join(data.get('erledigt', []))} – Datenbank **{data.get('datenbank')}**. "
                    "Ab jetzt nutze ich sie nur, wenn es im Chat um diese Person geht.")
        if name == "save_to_knowledge":
            return f"Abgelegt: **{data.get('abgelegt')}** in der Wissensdatenbank **{data.get('datenbank')}**."
        if name == "create_todo":
            if data.get("fehler"):
                return f"Die Aufgabe konnte nicht angelegt werden: {data['fehler']}"
            return f"Erledigt – ich habe die Aufgabe **{data.get('titel', '')}** (Nr. {data.get('id')}) angelegt."
        if name == "list_todos":
            todos = data.get("todos") or []
            if not todos:
                return "Es gibt aktuell keine offenen Aufgaben."
            lines = [f"Hier sind die Aufgaben ({len(todos)}):", ""]
            status = {"offen": "offen", "in_arbeit": "in Arbeit", "erledigt": "erledigt"}
            lines += [f"- **{t['titel']}** – {status.get(t['status'], t['status'])}, fällig {t['faellig']}" if t.get("faellig")
                      else f"- **{t['titel']}** – {status.get(t['status'], t['status'])}" for t in todos]
            return "\n".join(lines)
        return "Der Schritt wurde ausgeführt."
