"""Aufträge aus freiem Text verstehen – ohne Sprachmodell, damit „Finde Person X, du hast vier Stunden“ per Telegram
oder Sprachnachricht zuverlässig beim richtigen KI-Mitarbeiter landet.

``parse_mission`` erkennt Art (Person, Firma, Domain, IP), Gegenstand, Zeitbudget und – falls genannt – den Anlass.
``parse_minutes`` versteht Zahlen und Zahlwörter („vier Stunden“, „anderthalb Stunden“, „90 Minuten“, „einen Tag“).
"""
from __future__ import annotations

import ipaddress
import re
from dataclasses import dataclass

MAX_MINUTES = 720  # wie die Tiefenrecherche: höchstens zwölf Stunden am Stück

NUMBER_WORDS = {"ein": 1, "eine": 1, "einen": 1, "einer": 1, "zwei": 2, "drei": 3, "vier": 4, "fünf": 5, "fuenf": 5,
                "sechs": 6, "sieben": 7, "acht": 8, "neun": 9, "zehn": 10, "elf": 11, "zwölf": 12, "zwoelf": 12,
                "fünfzehn": 15, "zwanzig": 20, "dreißig": 30, "dreissig": 30, "vierzig": 40, "fünfzig": 50,
                "neunzig": 90, "anderthalb": 1.5, "eineinhalb": 1.5, "zweieinhalb": 2.5, "halbe": 0.5, "halben": 0.5}
_NUM = r"(\d+(?:[.,]\d+)?|" + "|".join(sorted(NUMBER_WORDS, key=len, reverse=True)) + r")"
_UNIT = r"(stunden|stunde|std\.?|h|minuten|minute|min\.?|tage|tag)"
_DURATION = re.compile(rf"(?:eine\s+)?{_NUM}\s*{_UNIT}\b", re.IGNORECASE)
_DURATION_PHRASE = re.compile(
    rf"[,;.–-]?\s*(?:und\s+)?(?:du\s+hast|du\s+hast\s+zeit|zeit(?:budget)?:?|nimm\s+dir|maximal|höchstens|"
    rf"für|in|innerhalb\s+von)?\s*(?:eine\s+)?{_NUM}\s*{_UNIT}\b(?:\s+zeit)?", re.IGNORECASE)

_VERBS = (r"(?:finde|find|such(?:e)?|recherchier(?:e)?|prüf(?:e)?|pruef(?:e)?|check(?:e)?|durchleuchte|ermittle|"
          r"schau\s+(?:dir\s+)?(?:mal\s+)?an|überprüf(?:e)?|untersuch(?:e)?|was\s+(?:weißt|findest)\s+du\s+über|"
          r"wer\s+ist|behalte?)")
_KINDS = {
    "person": r"(?:die\s+|der\s+|eine\s+|einen\s+)?(?:person|personen|herrn?|frau|mensch(?:en)?)",
    "firma": r"(?:die\s+|der\s+|das\s+|eine\s+|ein\s+)?(?:firma|unternehmen|gesellschaft|lieferanten?|"
             r"geschäftspartner|dienstleister)",
    "domain": r"(?:die\s+|eine\s+)?(?:domain|website|webseite|seite)",
    "ip": r"(?:die\s+|eine\s+)?(?:ip(?:-|\s)?adresse|ip)",
}
_COMPANY_FORMS = re.compile(r"\b(GmbH|AG|UG|KG|OHG|GbR|SE|e\.\s?K\.|e\.V\.|mbH|Ltd\.?|Inc\.?|LLC|S\.A\.|B\.V\.|"
                            r"Co\.\s?KG)\b", re.IGNORECASE)
_DOMAIN = re.compile(r"\b((?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,24})\b", re.IGNORECASE)
_IPV4 = re.compile(r"\b(?:\d{1,3}\.){3}\d{1,3}\b")
_IPV6 = re.compile(r"\b[0-9a-f]{0,4}(?::[0-9a-f]{0,4}){2,7}\b", re.IGNORECASE)
_NOTE = re.compile(r"(?:\banlass\s*:|\bzweck\s*:|\bwegen\b|\bweil\b|\bfür\s+(?:den|die|das|unseren|unsere|einen|eine|"
                   r"ein|meinen|meine)\b|\bim\s+rahmen\b|\bvor\s+(?:dem|der)\b)\s*(.+)$", re.IGNORECASE)
_WATCH = re.compile(r"\b(?:behalte?|behalt)\b.*\bim\s+blick\b|\bim\s+blick\s+behalten\b|\bbeobachte\b", re.IGNORECASE)
_STOP = re.compile(r"\s*(?:[,;]|\s[–-]\s|\.\s|\bdu\s+hast\b|\bnimm\s+dir\b|\bund\s+(?:schick|sende|melde|gib|behalt)|\s+raus\b|\s+heraus\b|"
                   r"\bbis\s+(?:heute|morgen)|$)", re.IGNORECASE)

KIND_LABELS = {"person": "Person", "firma": "Firma", "domain": "Domain", "ip": "IP-Adresse"}


_QUICK = re.compile(r"\bkurze?[rn]?\s+(?:suche|prüfung|pruefung|recherche|check|blick)\s+reicht\b|\bkurz\s+reicht\b|"
                    r"\bnur\s+(?:ganz\s+)?(?:kurz|schnell|grob|oberflächlich)\b|\bschnelle[rn]?\s+(?:check|prüfung|suche)\b|"
                    r"\b(?:ohne|keine)\s+tiefenrecherche\b|\bnur\s+(?:die\s+)?standardprüfung\b|\bkurzcheck\b",
                    re.IGNORECASE)
_PLACE = re.compile(r"\s+(?:aus|in|bei|wohnhaft\s+in|ansässig\s+in)\s+((?:[A-ZÄÖÜ][\wäöüß.-]+)(?:[\s-](?:an\s+der\s+|am\s+|im\s+)?"
                    r"[A-ZÄÖÜ][\wäöüß.-]+){0,2})\s*$")
_URL = re.compile(r"\b(?:https?://[^\s,;]+|www\.[^\s,;]+)", re.IGNORECASE)


@dataclass
class Mission:
    kind: str
    target: str
    minutes: int | None = None
    note: str = ""
    watch: bool = False
    quick: bool = False
    hints: dict | None = None


def wants_quick(text: str) -> bool:
    """„Eine kurze Suche reicht“, „nur kurz“, „ohne Tiefenrecherche“ – dann ohne Tiefenrecherche."""
    return bool(_QUICK.search(text or ""))


def parse_hints(text: str) -> dict:
    """Anhaltspunkte aus freiem Text (Antwort auf Veras Rückfrage): Websites, Ort („in Kiel“, „aus Dörpstedt“), Rest."""
    text = " ".join((text or "").split())
    out: dict = {}
    sites = [m.group(0).rstrip(".)") for m in _URL.finditer(text)]
    rest = _URL.sub(" ", text)
    for match in _DOMAIN.finditer(rest):
        if "@" not in rest[max(0, match.start() - 1):match.start()] and "." in match.group(1) \
                and not re.fullmatch(r"\d+(?:\.\d+)+", match.group(1)):
            path = re.match(r"/[^\s,;]*", rest[match.end():])  # Profil-Pfad gehört dazu (linkedin.com/in/…)
            sites.append(match.group(1) + (path.group(0).rstrip(".)") if path else ""))
    if sites:
        out["websites"] = list(dict.fromkeys(sites))[:8]
        for site in sites:
            rest = rest.replace(site, " ")
    place = re.search(r"\b(?:in|aus|bei|um|nahe|raum|region|ort:?|wohnt\s+in|arbeitet\s+in)\s+"
                      r"([A-ZÄÖÜ][\wäöüß.-]+(?:[\s-][A-ZÄÖÜ][\wäöüß.-]+){0,2})", rest)
    if place:
        out["ort"] = place.group(1).strip(" .,")
    firm = _COMPANY_FORMS.search(rest)
    if firm:
        start = rest.rfind(" bei ", 0, firm.start())
        if start == -1:
            start = max(0, rest.rfind(",", 0, firm.start()) + 1)
        out["firma"] = rest[start:firm.end()].replace(" bei ", "").strip(" ,.")[:120]
    year = re.search(r"\b(?:jahrgang|geboren|geb\.?|\*)\s*(19\d{2}|20\d{2})\b", rest, re.IGNORECASE)
    if year:
        out["geburtsjahr"] = year.group(1)
    leftover = " ".join(re.sub(r"[,;]+", " ", rest).split())
    if leftover and len(leftover) > 3 and not out and not NO_HINTS.match(leftover):
        out["weitere"] = leftover[:300]
    return out


NO_HINTS = re.compile(r"^\s*(?:nein|nö|ne|nee|keine?|nichts|weiß\s+ich\s+nicht|weiss\s+ich\s+nicht|unbekannt|weiter|"
                      r"leider\s+nicht|nicht\s+bekannt|k\.?\s*a\.?|-)\b", re.IGNORECASE)


def parse_minutes(text: str) -> int | None:
    """„du hast vier Stunden“ → 240, „eine halbe Stunde“ → 30, „90 min“ → 90, „einen Tag“ → 720 (Obergrenze)."""
    match = _DURATION.search(text or "")
    if not match:
        if re.search(r"\b(?:eine\s+)?halbe\s+stunde\b", text or "", re.IGNORECASE):
            return 30
        return None
    raw, unit = match.group(1).lower(), match.group(2).lower()
    if raw in NUMBER_WORDS:
        value = float(NUMBER_WORDS[raw])
    else:
        value = float(raw.replace(",", "."))
    if unit.startswith(("stunde", "std", "h")):
        minutes = value * 60
    elif unit.startswith("tag"):
        minutes = value * 24 * 60
    else:
        minutes = value
    if minutes <= 0:
        return None
    return int(max(5, min(MAX_MINUTES, round(minutes))))


def _strip_duration(text: str) -> str:
    return _DURATION_PHRASE.sub("", text).strip(" ,;.–-")


def _clean_target(raw: str) -> str:
    target = _STOP.split(raw.strip(), maxsplit=1)[0].strip()
    target = re.sub(r"^(?:nach|über|zu|von)\s+", "", target, flags=re.IGNORECASE)
    target = re.sub(r"^(?:der|die|das|dem|den|des)\s+(?=\S)", "", target, flags=re.IGNORECASE)
    target = re.sub(r"^(?i:lieferanten|kunden|partner|geschäftspartner|dienstleister|bewerber(?:in)?|vermieter(?:in)?|"
                    r"mieter(?:in)?|interessenten)\s+(?=[A-ZÄÖÜ0-9])", "", target)
    target = re.sub(r"\s+(?:heraus|raus|für\s+mich|bitte|mal|doch)$", "", target, flags=re.IGNORECASE)
    return target.strip(" „“\"'.!?:")


def _ip(text: str) -> str:
    for match in list(_IPV4.finditer(text)) + list(_IPV6.finditer(text)):
        try:
            return str(ipaddress.ip_address(match.group(0)))
        except ValueError:
            continue
    return ""


def parse_mission(text: str) -> Mission | None:
    """Erkennt einen Rechercheauftrag. Ohne Auftragsverb (finde, prüfe, recherchiere …) gibt es keinen."""
    original = " ".join((text or "").split())
    if not original or len(original) > 600:
        return None
    minutes = parse_minutes(original)
    quick = wants_quick(original)
    body = _QUICK.sub("", _strip_duration(original)).strip(" ,;.–-")
    body = re.sub(r"[,;–-]\s*(?:eine\s+)?$", "", body).strip(" ,;.–-")
    body = re.sub(r"^(?:hey|hallo|hi|ok(?:ay)?)\b[,!]?\s*", "", body, flags=re.IGNORECASE)
    verb = re.search(_VERBS + r"\b", body, re.IGNORECASE)
    if not verb:
        return None
    rest = body[verb.end():].strip(" ,:")
    rest = re.sub(r"^(?:mir\s+|bitte\s+|mal\s+|alles\s+(?:über|zu)\s+|heraus,?\s+wer\s+)", "", rest, flags=re.IGNORECASE)
    note = ""
    note_match = _NOTE.search(rest)
    if note_match:
        note = note_match.group(1).strip(" .")
        rest = rest[:note_match.start()].strip(" ,;–-")
    watch = bool(_WATCH.search(original))
    kind = ""
    for name, pattern in _KINDS.items():
        match = re.match(pattern + r"\b\s*", rest, re.IGNORECASE)
        if match:
            kind, rest = name, rest[match.end():]
            break
    ip = _ip(rest) or (_ip(original) if kind == "ip" else "")
    if ip:
        return Mission("ip", ip, minutes, note, watch, quick)
    hints: dict = {}
    sites = [m.group(0).rstrip(".)") for m in _URL.finditer(rest)]
    if sites and kind != "domain":
        hints["websites"] = sites[:5]
        rest = _URL.sub(" ", rest).strip()
    target = _clean_target(rest)
    if watch:
        target = re.sub(r"\s+im\s+blick.*$", "", target, flags=re.IGNORECASE).strip()
    if not target or len(target) < 2:
        return None
    if not kind:
        place = _PLACE.search(target)
        if place and re.fullmatch(r"(?:[A-ZÄÖÜ][a-zäöüß'-]+\s+){1,3}[A-ZÄÖÜ][a-zäöüß'-]+", target[:place.start()].strip()):
            hints["ort"] = place.group(1)
            target = target[:place.start()].strip()
        if _COMPANY_FORMS.search(target):
            kind = "firma"
        elif _DOMAIN.fullmatch(target.lower()):
            kind = "domain"
        elif re.fullmatch(r"(?:[A-ZÄÖÜ][a-zäöüß'-]+\s+){1,3}[A-ZÄÖÜ][a-zäöüß'-]+", target):
            kind = "person"  # „Finde Hanna Wendelmoor“ – zwei bis vier großgeschriebene Wörter
        else:
            return None
    if kind == "domain":
        found = _DOMAIN.search(target)
        if not found:
            return None
        target = found.group(1).lower()
    if kind in ("person", "firma"):
        place = _PLACE.search(target)
        if place and (kind == "person" or not _COMPANY_FORMS.search(place.group(1))):
            hints["ort"] = place.group(1)
            target = target[:place.start()].strip()
    if kind == "person" and (len(target.split()) < 2 or any(ch.isdigit() for ch in target) or "@" in target):
        return None
    return Mission(kind, target[:160], minutes, note[:400], watch, quick, hints or None)


_YES = re.compile(r"^\s*(?:ja|jap|jo|jawohl|klar|gern(?:e)?|ok(?:ay)?|mach(?:\s+das)?|bitte|yes|unbedingt|"
                  r"auf\s+jeden\s+fall|sicher|passt|👍)\b", re.IGNORECASE)
_NO = re.compile(r"^\s*(?:nein|nö|ne|nee|lass(?:\s+mal)?|nicht\s+nötig|no|danke,?\s+nein|stopp?|abbrechen|"
                 r"brauchst\s+du\s+nicht|👎)\b", re.IGNORECASE)


def yes(text: str) -> bool:
    return bool(_YES.match(text or "")) and not no(text)


def no(text: str) -> bool:
    return bool(_NO.match(text or ""))


def addressed(text: str, names: list[str]) -> tuple[str, str] | None:
    """„Vera, …“, „@Vera …“, „Hey Vera: …“, „An Vera: …“ → (Name, Rest). Groß-/Kleinschreibung egal."""
    stripped = (text or "").strip()
    for name in sorted(names, key=len, reverse=True):
        pattern = (rf"^(?:@|hey\s+|hallo\s+|hi\s+|an\s+|liebe\s+|lieber\s+)?{re.escape(name)}\b\s*[,:!–-]?\s*(.*)$")
        match = re.match(pattern, stripped, re.IGNORECASE | re.DOTALL)
        if match:
            return name, match.group(1).strip()
    return None
