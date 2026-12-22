"""Personenprüfung: Wer ist diese Person geschäftlich – belegt aus öffentlichen, verlässlichen Quellen.

Ablauf
1. **Kandidaten finden:** Personensuche im Handelsregister (OpenRegister). Jede Person dort hat eine eindeutige
   Kennung, einen Wohnort laut Register und ein Geburtsjahr. Gleichnamige Personen werden nie vermischt.
2. **Zuordnen:** Wohnort laut Register gegen den angegebenen Standort (Entfernung in km), Aufnahmeort eines
   hochgeladenen Bildes (nur Metadaten), optional Geburtsjahr. Ohne Standort und Bild entstehen bis zu drei
   Kandidaten-Akten, sortiert nach Übereinstimmung.
3. **Schnelle Prüfung:** Funktionen (Geschäftsführung, Prokura, Vorstand …) und Beteiligungen aus dem Register,
   Sanktionslisten, Wikidata (nur öffentliche Personen mit Wikipedia-Artikel), Presse (GDELT).
4. **Tiefe Recherche:** Jede Firma der Person im Detail (Mitgeschäftsführer, Gesellschafter, Insolvenzen), deren
   Website (Impressum, Über uns, Team) nach dem Namen und nach ausdrücklichen Angaben durchsucht, Firmen mit dem
   Nachnamen im Umkreis (Familienunternehmen) und – falls eingerichtet – Erwähnungen über die Websuche.
5. **Personenbilder:** Fotos, die eine Seite selbst der Person zuordnet (Bildunterschrift, Teamkarte, Dateiname,
   Wikidata), und die Rückwärtssuche nach genau diesen Fotos (``personimages.py``). Fundstellen mit vollem Namen
   fließen als Erwähnungen und Spuren zurück.

Rechtlicher Rahmen (DSGVO): Die Prüfung braucht einen Zweck und einen Anlass, beides wird mit dem Namen der
prüfenden Person protokolliert. Jede Angabe trägt Quelle und Sicherheitsstufe. Familienstand und Verwandtschaft
werden nie aus Indizien abgeleitet: Sie erscheinen nur, wenn eine öffentliche Quelle sie ausdrücklich nennt – mit
wörtlichem Zitat. Gleicher Nachname in derselben Firma ist ein Hinweis („unbestätigt“), keine Feststellung.
Keine Gesichtserkennung (die Rückwärtssuche sucht nur dasselbe Foto, nie ähnliche Gesichter), kein Abruf sozialer Netzwerke, keine Personensuchmaschinen, keine Adressen oder
Telefonnummern von Privatpersonen.
"""
from __future__ import annotations

import asyncio
import datetime as dt
import logging
import re
import time
from typing import Any, Awaitable, Callable
from urllib.parse import quote, urlparse

from ..agent import charts as chart_service
from . import consistency, localpress, maps, names, news, personimages, register, sanctions, scout, webintel, wikidata
from .net import OsintHttp, Request, SourceDisabled, SourceError
from .report import Report

log = logging.getLogger("aegis.osint")

MODES = {"schnell": "Schnelle Prüfung", "tief": "Tiefe Recherche", "beides": "Schnell und tief"}
CONFIDENCE = {"amtlich": "Amtlich belegt", "selbst": "Selbstauskunft", "presse": "Presse", "wikidata": "Wikidata",
              "hinweis": "Hinweis, unbestätigt"}
CONF_RANK = {"amtlich": 4, "selbst": 3, "presse": 2, "wikidata": 2, "hinweis": 1}
MAX_CANDIDATES = 3
PER_PAGE = 50
MAX_COMPANIES = 8
MAX_SITES = 4
MAX_KNOWN_SITES = 6  # vom Auftraggeber genannte Websites
MIN_NAME = 0.85
PARTICLES = {"von", "van", "de", "der", "den", "zu", "vom", "zum", "di", "da", "le", "la", "ten", "ter"}
RELATION_LABEL = {"shareholder": "Gesellschafter", "stockholder": "Aktionär", "limited_partner": "Kommanditist",
                  "general_partner": "Komplementär"}
KINSHIP = {
    "bruder": "Bruder", "schwester": "Schwester", "vater": "Vater", "mutter": "Mutter", "sohn": "Sohn",
    "tochter": "Tochter", "ehemann": "Ehemann", "ehefrau": "Ehefrau", "ehepartner": "Ehepartner",
    "ehepartnerin": "Ehepartnerin", "gatte": "Ehemann", "gattin": "Ehefrau", "onkel": "Onkel", "tante": "Tante",
    "cousin": "Cousin", "cousine": "Cousine", "neffe": "Neffe", "nichte": "Nichte", "enkel": "Enkel",
    "enkelin": "Enkelin", "großvater": "Großvater", "großmutter": "Großmutter", "schwiegersohn": "Schwiegersohn",
    "schwiegertochter": "Schwiegertochter", "schwiegervater": "Schwiegervater", "schwiegermutter": "Schwiegermutter",
    "lebensgefährte": "Lebensgefährte", "lebensgefährtin": "Lebensgefährtin", "geschwister": "Geschwister",
    "eltern": "Eltern",
}
# Sagt die Quelle „… seiner Schwester Hanna W.“, ist der Sprecher aus Sicht von Hanna ihr Bruder bzw. Geschwister
INVERSE = {"Bruder": "Geschwister", "Schwester": "Geschwister", "Geschwister": "Geschwister", "Vater": "Kind",
           "Mutter": "Kind", "Eltern": "Kind", "Sohn": "Elternteil", "Tochter": "Elternteil", "Ehemann": "Ehepartner",
           "Ehefrau": "Ehepartner", "Ehepartner": "Ehepartner", "Ehepartnerin": "Ehepartner", "Onkel": "Neffe/Nichte",
           "Tante": "Neffe/Nichte", "Neffe": "Onkel/Tante", "Nichte": "Onkel/Tante", "Enkel": "Großelternteil",
           "Enkelin": "Großelternteil", "Großvater": "Enkelkind", "Großmutter": "Enkelkind", "Cousin": "Cousin/Cousine",
           "Cousine": "Cousin/Cousine", "Schwiegersohn": "Schwiegerfamilie", "Schwiegertochter": "Schwiegerfamilie",
           "Schwiegervater": "Schwiegerfamilie", "Schwiegermutter": "Schwiegerfamilie",
           "Lebensgefährte": "Lebensgefährte/-in", "Lebensgefährtin": "Lebensgefährte/-in"}
FAMILY = set(KINSHIP.values()) | set(INVERSE.values())
STOP_WORDS = {"der", "die", "das", "den", "dem", "des", "ein", "eine", "einen", "unser", "unsere", "unseren", "heute",
              "seit", "mit", "und", "von", "vom", "auf", "im", "in", "am", "an", "zum", "zur", "für", "bei", "als",
              "wir", "sie", "er", "es", "ihr", "ihre", "sein", "seine", "dieser", "diese", "auch", "nach", "aus"}
FULL_NAME_RE = re.compile(r"\b([A-ZÄÖÜ][a-zäöüß]+(?:-[A-ZÄÖÜ][a-zäöüß]+)?)\s+([A-ZÄÖÜ][a-zäöüß]+(?:-[A-ZÄÖÜ][a-zäöüß]+)?)\b")
KIN_RE = re.compile(r"\b(?:ihre[mnrs]?|seine[mnrs]?|deren|dessen|der|die|dem|den|mit|und)?\s*("
                    + "|".join(sorted(KINSHIP, key=len, reverse=True))
                    + r")\b[,]?\s+((?:[A-ZÄÖÜ][a-zäöüß]+(?:-[A-ZÄÖÜ][a-zäöüß]+)?)(?:\s+[A-ZÄÖÜ][a-zäöüß]+(?:-[A-ZÄÖÜ][a-zäöüß]+)?)?)",
                    re.I)
MARITAL_RE = re.compile(r"\b(verheiratet|verwitwet|geschieden|ledig|ehemann|ehefrau|ehepartner(?:in)?|gatte|gattin)\b",
                        re.I)
# Seiten, die Profile von Privatpersonen sammeln oder Anmeldung verlangen – werden nie abgerufen
BLOCKED_HOSTS = ("linkedin.", "xing.", "facebook.", "instagram.", "tiktok.", "twitter.", "x.com", "threads.net",
                 "pinterest.", "youtube.", "reddit.", "snapchat.", "vk.com", "ok.ru", "telegram.", "whatsapp.",
                 "dasoertliche.", "dastelefonbuch.", "11880.", "telefonbuch.", "yasni.", "spokeo.", "pipl.",
                 "radaris.", "peoplefinder", "personensuche", "stayfriends.", "123people", "truepeoplesearch",
                 "whitepages.", "intelius.", "beenverified.", "familysearch.", "ancestry.", "myheritage.",
                 "werkenntwen.", "kununu.", "northdata.", "firmenwissen.", "online-handelsregister.")
OMITTED = [
    ("Gesichtserkennung", "Ein hochgeladenes Bild wird nur über seine Metadaten (Aufnahmeort, -datum, Kamera) "
                          "abgeglichen. Personen werden nie über ihr Gesicht gesucht oder identifiziert (Art. 9 DSGVO, "
                          "biometrische Daten). Die Rückwärtssuche sucht nur Seiten mit demselben Foto – ähnlich "
                          "aussehende Gesichter und von Google vermutete Namen werden verworfen."),
    ("Soziale Netzwerke", "LinkedIn, Xing, Facebook, Instagram und Co. werden nicht abgerufen – deren Bedingungen "
                          "verbieten automatisierte Abrufe, und Privatprofile sind kein verlässlicher Beleg."),
    ("Familienstand aus Indizien", "Ehe, Partnerschaft und Verwandtschaft erscheinen nur, wenn eine öffentliche "
                                   "Quelle sie ausdrücklich nennt – mit Zitat. Gleicher Nachname ist nur ein Hinweis."),
    ("Privatanschrift und Telefon", "Wohnadresse, private Telefonnummer und E-Mail werden nicht gesucht. Der Wohnort "
                                    "kommt nur so, wie ihn das Handelsregister veröffentlicht."),
    ("Personensuchmaschinen", "Dienste, die Profile von Privatpersonen zusammentragen, sind gesperrt."),
    ("Sensible Daten", "Gesundheit, Religion, politische Meinung, Herkunft oder Sexualleben werden weder gesucht "
                       "noch abgeleitet (Art. 9 DSGVO)."),
    ("Vollständiges Geburtsdatum", "Aus dem Register bleibt nur das Geburtsjahr – es dient der Unterscheidung "
                                   "gleichnamiger Personen."),
]
PERSON_IMAGE_SYSTEM = """Du beschreibst die Umgebung auf einem Foto für eine geschäftliche Prüfung.
Antworte ausschließlich mit einem JSON-Objekt:
{"ort_art": "z. B. Büro, Werkstatt, Hofgelände, Messe, Straße, Innenraum", "beschreibung": "ein sachlicher Satz über
Ort und Umgebung", "ortshinweise": ["lesbare Schilder, Firmennamen, Wahrzeichen, Kennzeichen-Länderkennung"],
"text_im_bild": "lesbarer Text wörtlich, höchstens 200 Zeichen"}
Regeln: Identifiziere keine Personen und nenne keine Namen. Beschreibe keine Gesichter und schätze weder Alter,
Geschlecht, Herkunft, Gesundheit noch Gefühle. Beschreibe nur Ort, Gegenstände und lesbaren Text. Antworte auf Deutsch."""

Publish = Callable[[], Awaitable[None]]


class PersonError(Exception):
    pass


# --- Bausteine -------------------------------------------------------------------------------------------------
_GERMAN = str.maketrans({"ä": "ae", "ö": "oe", "ü": "ue", "Ä": "Ae", "Ö": "Oe", "Ü": "Ue"})
_GERMAN_LOWER = _GERMAN


def split_name(name: str) -> tuple[str, str]:
    """„Hanna Wendelmoor“ → ("Hanna", "Wendelmoor"); „Karl von Stein“ → ("Karl", "von Stein")."""
    parts = " ".join((name or "").replace(",", " ").split()).split(" ")
    if len(parts) < 2:
        return "", parts[0] if parts else ""
    last = [parts[-1]]
    index = len(parts) - 2
    while index > 0 and parts[index].lower() in PARTICLES:
        last.insert(0, parts[index])
        index -= 1
    return " ".join(parts[:index + 1]), " ".join(last)


def surname_key(name: str) -> str:
    return names.key(split_name(name)[1]).split(" ")[-1] if name else ""


_TITLE_RE = re.compile(r"(?i)(?<![\w-])(?:prof|dr|dipl|ing|med|jur|rer|nat|phil|pol|oec|habil|mag|priv|doz|h\.\s?c|"
                       r"e\.\s?h|kfm|kffr|betriebsw|wirt|inf|päd|psych|vet|dent|theol)\.(?:-| ?)")
_LEAD_RE = re.compile(r"(?i)^(?:(?:herr|frau|herrn|dr|prof|professor|doktor|dipl\.?-?(?:ing|kfm|kffr|inf|betriebsw)\w*)\.?\s+)+")
_TAIL_RE = re.compile(r"(?i)[,(]\s*(?:mba|m\.?\s?sc|b\.?\s?sc|m\.?\s?a|b\.?\s?a|ll\.?\s?m|ph\.?\s?d|msc|bsc)\.?\)?\s*$")
UUID_RE = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$", re.I)


def clean_name(name: str) -> str:
    """Titel, Anrede und Zusätze entfernen; „Nachname, Vorname“ umstellen. Das Register führt Namen ohne Titel."""
    text = " ".join((name or "").split())
    text = _TAIL_RE.sub("", text).strip()
    if text.count(",") == 1:
        last, first = (part.strip() for part in text.split(","))
        if first and last and len(first.split()) <= 3 and len(last.split()) <= 3:
            text = f"{first} {last}"
    text = _TITLE_RE.sub("", text)
    text = _LEAD_RE.sub("", text.strip())
    return " ".join(text.replace(",", " ").split())


def _name_parts(name: str) -> tuple[list[list[str]], list[list[str]]]:
    """(Vornamen, Nachnamen) – je einmal mit „ü“ als „u“ und als „ue“, ohne Adelsprädikate."""
    first, last = split_name(clean_name(name))
    out: tuple[list[list[str]], list[list[str]]] = ([], [])
    for index, part in enumerate((first, last)):
        for variant in (part, part.translate(_GERMAN_LOWER)):
            tokens = [t for t in names.tokens(variant, keep_legal=True) if t not in PARTICLES or index == 0]
            if tokens and tokens not in out[index]:
                out[index].append(tokens)
    return out


def _token_similarity(a: str, b: str, given: bool = True) -> float:
    if a == b:
        return 1.0
    if len(a) == 1 or len(b) == 1:  # Initiale: „H. Wendelmoor“
        return 0.86 if a[0] == b[0] else 0.0
    # Kurzformen gibt es nur bei Vornamen (Alex / Alexander) – „Wendel“ ist nicht „Wendelmoor“
    if given and min(len(a), len(b)) >= 4 and (a.startswith(b) or b.startswith(a)):
        return 0.88
    return names._similar(a, b)


def person_match(query: str, candidate: str) -> float:
    """Ähnlichkeit zweier Personennamen (0…1). Anders als bei Firmen zählt: Der Nachname muss passen und mindestens
    ein Vorname. Zweite Vornamen, Titel, Doppelnamen und die Reihenfolge dürfen abweichen – das Register führt
    „Hanna Marie Wendelmoor“, gesucht wird „Hanna Wendelmoor“ (oder umgekehrt)."""
    base = names.match(clean_name(query), clean_name(candidate))
    (q_first, q_last), (c_first, c_last) = _name_parts(query), _name_parts(candidate)
    if not q_last or not c_last:
        return base
    surname = max((_token_similarity(a, b, False) for qs in q_last for cs in c_last for a in qs for b in cs
                   if len(a) > 1 and len(b) > 1), default=0.0)
    if surname < 0.88:
        return base if base >= 0.95 else min(base, 0.8)
    if not q_first or not c_first:
        return max(base, 0.6)
    given = max((_token_similarity(a, b) for qs in q_first for cs in c_first for a in qs for b in cs), default=0.0)
    if given < 0.85:
        return min(base, 0.8)
    exact = surname == 1.0 and given == 1.0
    same_parts = any(qs == cs for qs in q_first for cs in c_first) and any(qs == cs for qs in q_last for cs in c_last)
    score = 1.0 if exact and same_parts else 0.93 if exact else round(0.86 + 0.06 * min(surname, given), 3)
    return round(max(base, score), 3)


def _norm(text: str) -> str:
    return " ".join((text or "").split()).lower()




def contains_name(text: str, name: str) -> bool:
    """Ganzer Name als Wortfolge im Text – auch mit Umlaut-Umschreibung (ü/ue)."""
    if not name:
        return False
    hay = {" " + " ".join(names.tokens(t, keep_legal=True)) + " " for t in (text or "", (text or "").translate(_GERMAN))}
    needles = {" ".join(names.tokens(n, keep_legal=True)) for n in (name, name.translate(_GERMAN))}
    return any(f" {n} " in h for n in needles if n for h in hay)


def snippet(text: str, name: str, width: int = 150) -> str:
    """Textstelle rund um den Namen – ab dem Absatz, in dem er steht (ohne Menüzeilen davor)."""
    lines = [" ".join(line.split()) for line in (text or "").splitlines() if line.strip()]
    hit = next((i for i, line in enumerate(lines) if name.lower() in line.lower()), None)
    if hit is None:
        last_name = split_name(name)[1].lower()
        hit = next((i for i, line in enumerate(lines) if last_name and last_name in line.lower()), None)
    if hit is not None:
        text = " ".join(lines[max(0, hit - 1) if len(lines[hit]) < 60 else hit:hit + 3])
    flat = " ".join((text or "").split())
    index = flat.lower().find(name.lower())
    if index < 0:
        last = split_name(name)[1]
        index = flat.lower().find(last.lower()) if last else -1
    if index < 0:
        return flat[:width * 2]
    start, end = max(0, index - width), min(len(flat), index + len(name) + width)
    return ("…" if start else "") + flat[start:end].strip() + ("…" if end < len(flat) else "")


def sentences(text: str) -> list[str]:
    """Sätze je Absatz – Menü- und Überschriftenzeilen bleiben eigene Einheiten."""
    out = []
    for line in (text or "").splitlines():
        flat = " ".join(line.split())
        out += [s.strip() for s in re.split(r"(?<=[.!?])\s+(?=[A-ZÄÖÜ„\"])", flat) if 12 <= len(s.strip()) <= 600]
    return out


def share_percent(value: Any) -> float | None:
    """OpenRegister nennt Beteiligungen einer Person als Bruchteil (0.5 = 50 %)."""
    if not isinstance(value, (int, float)):
        return None
    return round(value * 100 if value <= 1 else value, 2)


def _year(value: str) -> int | None:
    match = re.match(r"^(\d{4})", value or "")
    return int(match.group(1)) if match else None


def _auth(key: str) -> dict:
    return {"Authorization": f"Bearer {key}"}


# --- Handelsregister ----------------------------------------------------------------------------------------
async def search_people(http: OsintHttp, key: str, name: str, pages: int = 2) -> tuple[list[dict], str]:
    """Eine Suchanfrage (10 Abfragepunkte je Seite). Bei sehr häufigen Namen wird eine zweite Seite gelesen."""
    out: list[dict] = []
    for page in range(1, pages + 1):
        body = {"query": {"value": name}, "pagination": {"page": page, "per_page": PER_PAGE}}
        data = await http.post_json("openregister", f"{register.API}/search/person", body, headers=_auth(key),
                                    ok=(200, 404))
        items = (data or {}).get("results") or [] if isinstance(data, dict) else []
        for item in items:
            if not isinstance(item, dict) or not item.get("id") or not item.get("name"):
                continue
            out.append({"id": str(item["id"]), "name": str(item["name"]).strip()[:120],
                        "city": str(item.get("city") or "").strip()[:80],
                        "birth_year": str(item.get("date_of_birth") or "")[:4], "active": bool(item.get("active", True))})
        total = ((data or {}).get("pagination") or {}).get("total_pages") if isinstance(data, dict) else None
        if not items or not isinstance(total, int) or page >= total:
            break
    return out, f"{register.API}/search/person?query={quote(name)}"


def name_queries(name: str) -> list[str]:
    """Schreibweisen, mit denen nacheinander gesucht wird – die nächste nur, wenn die vorige nichts Passendes fand."""
    clean = clean_name(name)
    first, last = split_name(clean)
    given = first.split()
    out = [clean]
    if len(given) > 1:
        out.append(f"{given[0]} {last}")  # ohne zweiten Vornamen
    if "-" in last:
        out.append(f"{first} {last.split('-')[0]}".strip())  # Doppelname: erster Teil
    out.append(clean.translate(_GERMAN))  # Müller → Mueller
    umlaut = re.sub(r"ae", "ä", re.sub(r"oe", "ö", re.sub(r"(?<![aeq])ue", "ü", last)))
    out.append(f"{first} {umlaut}".strip())  # Mueller → Müller (nur im Nachnamen)
    if last and len(names.key(last)) >= 4:
        out.append(last)  # nur der Nachname – der Vorname wird danach abgeglichen
    seen: list[str] = []
    for query in out:
        if query and query.lower() not in [s.lower() for s in seen]:
            seen.append(query)
    return seen


async def find_people(http: OsintHttp, key: str, name: str, limit: int = 4) -> tuple[list[dict], str, list[str]]:
    """Personensuche mit Schreibvarianten. Liefert (Treffer, Adresse der ersten Suche, verwendete Suchbegriffe)."""
    found: dict[str, dict] = {}
    tried: list[str] = []
    first_url = ""
    for query in name_queries(name)[:limit]:
        hits, url = await search_people(http, key, query, 2 if not tried else 1)
        first_url = first_url or url
        tried.append(query)
        for hit in hits:
            found.setdefault(hit["id"], hit)
        if any(person_match(name, hit["name"]) >= MIN_NAME for hit in found.values()):
            break
    return list(found.values()), first_url, tried


def parse_person(detail: dict | None, holdings: dict | None) -> dict:
    detail = detail if isinstance(detail, dict) else {}
    positions = []
    for item in detail.get("management_positions") or []:
        if not isinstance(item, dict) or not item.get("company_name"):
            continue
        role = item.get("role_detail") or {}
        positions.append({"company_id": str(item.get("register_id") or ""), "company": str(item["company_name"])[:160],
                          "role": str(role.get("label_de") or item.get("role") or "Funktion")[:80],
                          "code": str(role.get("code") or item.get("role") or "")[:40],
                          "since": str(item.get("start_date") or "")[:10], "until": str(item.get("end_date") or "")[:10]})
    for p in positions:
        p["active"] = not p["until"]
    positions.sort(key=lambda p: (not p["active"], p["since"] or "0000"), reverse=False)
    stakes = []
    for item in (holdings or {}).get("holdings") or [] if isinstance(holdings, dict) else []:
        if not isinstance(item, dict) or not item.get("name"):
            continue
        stakes.append({"company_id": str(item.get("company_id") or ""), "company": str(item["name"])[:160],
                       "relation": RELATION_LABEL.get(str(item.get("relation_type") or ""), "Beteiligung"),
                       "share": share_percent(item.get("percentage_share")),
                       "nominal": item.get("nominal_share") if isinstance(item.get("nominal_share"), (int, float)) else None,
                       "since": str(item.get("start") or "")[:10], "until": str(item.get("end") or "")[:10]})
    for s in stakes:
        s["active"] = not s["until"]
    stakes.sort(key=lambda s: (not s["active"], -(s["share"] or 0)))
    return {"first_name": str(detail.get("first_name") or "")[:60], "last_name": str(detail.get("last_name") or "")[:80],
            "city": str(detail.get("city") or "")[:80], "birth_year": str(detail.get("date_of_birth") or "")[:4],
            "positions": positions[:30], "holdings": stakes[:30]}


async def fetch_person(http: OsintHttp, key: str, person_id: str) -> dict:
    base = f"{register.API}/person/{quote(person_id)}"
    detail, holdings = await asyncio.gather(
        http.json("openregister", base, headers=_auth(key), ok=(200, 404)),
        http.json("openregister", f"{base}/holdings", headers=_auth(key), ok=(200, 404)), return_exceptions=True)
    if isinstance(detail, BaseException):
        raise detail if isinstance(detail, SourceError) else SourceError("Personenauszug nicht lesbar.")
    return parse_person(detail, None if isinstance(holdings, BaseException) else holdings)


async def search_companies(http: OsintHttp, key: str, query: str, location: dict | None = None, city: str = "",
                           radius_km: float = 15) -> list[dict]:
    body: dict[str, Any] = {"query": {"value": query}, "pagination": {"page": 1, "per_page": 15}}
    if location:
        body["location"] = {"latitude": location["lat"], "longitude": location["lon"], "radius": max(5, radius_km)}
    elif city:
        body["filters"] = [{"field": "city", "value": city}]
    data = await http.post_json("openregister", f"{register.API}/search/company", body, headers=_auth(key),
                                ok=(200, 404))
    out = []
    for item in (data or {}).get("results") or [] if isinstance(data, dict) else []:
        if isinstance(item, dict) and item.get("company_id"):
            out.append(register.candidate(item, query))
    return out


# --- Wege über die Firma und das Impressum -----------------------------------------------------------------------
def _same_person(a: dict, b: dict) -> bool:
    """Derselbe Registereintrag? Gleicher Name und kein Widerspruch bei Wohnort oder Jahrgang."""
    if a["id"] == b["id"]:
        return True
    if person_match(a["name"], b["name"]) < 0.93:
        return False
    if a["birth_year"] and b["birth_year"] and a["birth_year"] != b["birth_year"]:
        return False
    if a["city"] and b["city"] and names.key(a["city"]) != names.key(b["city"]):
        return False
    return bool((a["birth_year"] and b["birth_year"]) or (a["city"] and b["city"]))


def merge_found(pool: list[dict], extra: list[dict]) -> list[dict]:
    """Fügt Funde aus Firmenauszügen und Impressen zu den Treffern der Personensuche – ohne Dubletten."""
    for item in extra:
        twin = next((p for p in pool if _same_person(p, item)), None)
        if twin is None:
            pool.append(item)
            continue
        twin.setdefault("via", item.get("via"))
        if item.get("via", {}).get("hint"):
            twin["via"] = item["via"]
        seed, other = twin.setdefault("seed", {"positions": [], "holdings": []}), item.get("seed") or {}
        for kind in ("positions", "holdings"):
            seed[kind] += [x for x in other.get(kind) or [] if x not in seed[kind]]
        twin["businesses"] = list(twin.get("businesses") or []) + list(item.get("businesses") or [])
        twin["city"], twin["birth_year"] = twin["city"] or item["city"], twin["birth_year"] or item["birth_year"]
    return pool


def people_in_company(data: dict, name: str, hint: bool = False) -> list[dict]:
    """Personen dieses Namens im Registerauszug einer Firma (Vertretung, frühere Vertretung, Gesellschafter)."""
    found: list[dict] = []
    entries = [("pos", p) for p in data["management"] + data["former_management"] if p["kind"] == "person"]
    entries += [("own", o) for o in data["owners"] if o["kind"] == "person"]
    for kind, entry in entries:
        if person_match(name, entry["name"]) < MIN_NAME:
            continue
        ident = str(entry.get("id") or "")
        role = entry.get("role") or entry.get("relation") or "Funktion"
        item = {"id": ident if UUID_RE.match(ident) else f"firma:{data['id']}:{names.key(entry['name'])}",
                "name": entry["name"], "city": entry.get("city") or "", "birth_year": entry.get("birth_year") or "",
                "active": not entry.get("until"), "seed": {"positions": [], "holdings": []},
                "via": {"kind": "firma", "company_id": data["id"], "company": data["name"], "role": role, "hint": hint}}
        if kind == "pos":
            item["seed"]["positions"].append({
                "company_id": data["id"], "company": data["name"], "role": role, "code": entry.get("code") or "",
                "since": entry.get("since") or "", "until": entry.get("until") or "", "active": not entry.get("until")})
        else:
            item["seed"]["holdings"].append({
                "company_id": data["id"], "company": data["name"], "relation": entry.get("relation") or "Beteiligung",
                "share": entry.get("share"), "nominal": entry.get("nominal"), "since": entry.get("since") or "",
                "until": "", "active": True})
        merge_found(found, [item])
    return found


async def via_companies(http: OsintHttp, key: str, report: Report, name: str, hint: str, location: dict | None,
                        cache: dict) -> tuple[list[dict], dict]:
    """Zweiter Weg zur Person: über die Firma. Entweder die angegebene Firma – oder Firmen, die den Nachnamen tragen.
    In deren Registerauszug stehen Geschäftsführung, Prokura und Gesellschafter mit Wohnort und Jahrgang."""
    last = split_name(clean_name(name))[1]
    last_key = surname_key(clean_name(name))
    info: dict = {"hint": hint, "checked": [], "found": 0}
    pool: list[dict] = []
    try:
        if hint:
            hits = await register.search(http, key, hint)
            pool = [c for c in hits if c["match"] >= 0.75][:3] or hits[:2]
        elif len(last_key) >= 3:
            hits = []
            if location:
                hits = await search_companies(http, key, last, location, "", float(location.get("radius_km") or 15))
            if not [h for h in hits if last_key in names.tokens(h["name"])]:
                hits = await search_companies(http, key, last)
            pool = [h for h in hits if last_key in names.tokens(h["name"])][:4]
    except SourceError as exc:
        report.error("openregister", str(exc))
        return [], info
    found: list[dict] = []
    for hit in pool:
        if hit["id"] not in cache:
            try:
                cache[hit["id"]] = await register.fetch(http, key, hit["id"], with_financials=False)
            except SourceError as exc:
                report.error("openregister", str(exc))
                cache[hit["id"]] = None
        data = cache[hit["id"]]
        if not data:
            continue
        people = people_in_company(data, name, bool(hint))
        info["checked"].append({"id": data["id"], "name": data["name"], "city": data["city"], "found": bool(people)})
        if people:
            report.cite("openregister", f"Registerauszug {data['name']} ({data['register']})", data["url"])
            merge_found(found, people)
    info["found"] = len(found)
    return found, info


RESPONSIBLE_RE = re.compile(r"(?i)(inhaber(?:in)?|geschäftsführ\w*|vertreten\s+durch|vertretungsberechtigt\w*|"
                            r"verantwortlich\w*|betreiber(?:in)?|angaben\s+gemäß|diensteanbieter(?:in)?|einzelunternehm\w*)")


def imprint_person(text: str, name: str) -> dict | None:
    """Steht die Person im Impressum als Verantwortliche? Liefert die gelesenen Angaben – sonst ``None``."""
    block = webintel._imprint_block(text)
    data = webintel.parse_imprint(block)
    named = any(person_match(name, m) >= 0.9 for m in data.get("management") or [])
    if not named and contains_name(block, name):
        flat = " ".join(block.split())
        spot = flat.lower().find(split_name(clean_name(name))[1].lower())
        named = spot >= 0 and (bool(RESPONSIBLE_RE.search(flat[max(0, spot - 220):spot])) or spot < 260)
    return data if named else None


async def via_imprint(core, http: OsintHttp, report: Report, name: str, location: dict | None, hint: str,
                      crawled: dict) -> tuple[list[dict], dict]:
    """Dritter Weg: Einzelunternehmen, Freiberufler und kleine Gesellschaften stehen nicht im Handelsregister –
    wohl aber im Impressum ihrer eigenen Website (Pflichtangabe nach § 5 DDG). Gesucht wird über den eingestellten
    Suchdienst; übernommen wird nur, was im Impressum steht. Soziale Netzwerke und Personensuchmaschinen bleiben
    gesperrt, eine Privatanschrift wird nicht übernommen (nur Postleitzahl und Ort des Geschäftssitzes)."""
    from ..agent.web import SearchError, search_ready, search_web

    info: dict = {"searched": False, "hosts": [], "found": 0}
    if not http.enabled("websearch") or not http.enabled("web") or search_ready(core):
        return [], info
    clean = clean_name(name)
    place = (location or {}).get("name") or ""
    query = f'"{clean}" Impressum {hint or place}'.strip()
    started = time.monotonic()
    try:
        hits = await search_web(core, query, 8)
        http.requests.append(Request("websearch", f"{core.get('search_provider')}: {query}", 200,
                                     round((time.monotonic() - started) * 1000)))
    except SearchError as exc:
        http.requests.append(Request("websearch", f"{core.get('search_provider')}: {query}", None,
                                     round((time.monotonic() - started) * 1000), str(exc)[:80]))
        report.error("websearch", str(exc))
        return [], info
    info["searched"] = True
    hosts: list[str] = []
    for hit in hits:
        host = (urlparse(hit["url"]).hostname or "").lower().removeprefix("www.")
        if host and host not in hosts and not any(b in host for b in BLOCKED_HOSTS):
            hosts.append(host)
    found = await _imprint_candidates(http, report, clean, hosts[:3], crawled, info)
    info["found"] = len(found)
    return found, info


async def _crawl(http: OsintHttp, report: Report, host: str, crawled: dict) -> dict:
    if host not in crawled:
        try:
            crawled[host] = await webintel.crawl(http, host)
        except SourceError as exc:
            report.error("web", str(exc))
            crawled[host] = {"reachable": False, "pages": []}
    return crawled[host]


async def _imprint_candidates(http: OsintHttp, report: Report, clean: str, hosts: list[str], crawled: dict,
                              info: dict, known: bool = False) -> list[dict]:
    """Liest das Impressum jeder Website: Nennt es die Person, wird daraus ein Kandidat (Geschäftssitz, nie die
    Privatanschrift)."""
    found: list[dict] = []
    for host in hosts:
        pages = (await _crawl(http, report, host, crawled)).get("pages") or []
        page = next((p for p in pages if p["kind"] == "imprint"), None)
        info["hosts"].append({"host": host, "imprint": bool(page)})
        data = imprint_person(page["parsed"].text(), clean) if page else None
        if not data:
            continue
        info["hosts"][-1]["named"] = True
        registered = bool(data.get("register_number")) or bool(re.search(webintel.LEGAL_FORM, data.get("name") or ""))
        title = next((p["parsed"].title for p in pages if p["kind"] == "home" and getattr(p["parsed"], "title", "")), "")
        business = {"name": data.get("name") or title[:80] or host, "host": host, "url": page["url"],
                    "postal_code": data.get("postal_code") or "", "city": data.get("city") or "",
                    "street": data.get("street") or "" if registered else "", "registered": registered,
                    "register": f"{data.get('register_type') or 'HRB'} {data['register_number']}"
                    + (f", {data['register_court']}" if data.get("register_court") else "")
                    if data.get("register_number") else "", "vat_id": data.get("vat_id") or ""}
        found.append({"id": f"impressum:{host}", "name": clean, "city": business["city"], "birth_year": "",
                      "active": True, "businesses": [business], "seed": {"positions": [], "holdings": []},
                      "via": {"kind": "impressum", "host": host, "company": business["name"], "role": "laut Impressum",
                              **({"known": True} if known else {})}})
    return found


def known_sites(options: dict) -> list[dict]:
    """Websites, auf denen die Person laut Auftraggeber öffentlich zu finden ist (Optionen ``domain`` und
    ``websites``). Soziale Netzwerke und Personensuchmaschinen fallen weg – die werden nie abgerufen."""
    raw = options.get("websites") or []
    raw = [raw] if isinstance(raw, str) else list(raw)
    hint = options.get("domain") or []
    raw += [hint] if isinstance(hint, str) else list(hint)
    out: list[dict] = []
    for value in raw:
        text = str(value or "").strip()
        if not text:
            continue
        url = text if re.match(r"^https?://", text, re.IGNORECASE) else f"https://{text}"
        parsed = urlparse(url)
        full = (parsed.hostname or "").lower().removeprefix("www.")
        host = consistency.site(url)
        if not host:
            continue
        entry = {"host": host, "url": url[:500], "page": parsed.path not in ("", "/"), "blocked":
                 any(b in full for b in BLOCKED_HOSTS)}
        if not any(e["url"] == entry["url"] for e in out):
            out.append(entry)
    return out[:MAX_KNOWN_SITES]


async def via_known_sites(http: OsintHttp, report: Report, name: str, sites: list[dict], crawled: dict,
                          have_candidates: bool) -> tuple[list[dict], dict]:
    """Vierter Weg: Websites, die der Auftraggeber nennt. Impressum lesen wie beim dritten Weg; eine genannte
    Unterseite (z. B. „/team“) wird zusätzlich geladen. Nennt die Seite die Person nur im Text und gibt es sonst
    keinen Kandidaten, entsteht ein Kandidat „laut genannter Website“ – ohne Ort, ohne Anschrift."""
    info: dict = {"hosts": [], "found": 0, "skipped": [s["host"] for s in sites if s["blocked"]]}
    usable = [s for s in sites if not s["blocked"]]
    if not usable or not http.enabled("web"):
        return [], info
    clean = clean_name(name)
    hosts = list(dict.fromkeys(s["host"] for s in usable))
    try:
        found = await _imprint_candidates(http, report, clean, hosts, crawled, info, known=True)
        for site in usable:
            data = crawled.setdefault(site["host"], {"reachable": False, "pages": []})
            if not site["page"] or any(p["url"].rstrip("/") == site["url"].rstrip("/") for p in data["pages"]):
                continue
            try:
                page = await webintel._fetch(http, site["url"])
            except SourceError as exc:
                report.error("web", str(exc))
                page = None
            if page:  # auch wenn die Startseite nicht erreichbar war: die genannte Seite zählt
                data["pages"].append({"kind": "genannte Seite", "url": page[0], "parsed": webintel.parse_html(page[1])})
                data["reachable"] = True
    except SourceDisabled:
        return [], info
    if not found and not have_candidates:
        for host in hosts:
            data = crawled.get(host) or {}
            page = next((p for p in data.get("pages") or [] if contains_name(p["parsed"].text(), clean)), None)
            if not page:
                continue
            title = next((p["parsed"].title for p in data["pages"] if p["kind"] == "home"
                          and getattr(p["parsed"], "title", "")), "") or host
            found.append({"id": f"website:{host}", "name": clean, "city": "", "birth_year": "", "active": True,
                          "businesses": [], "seed": {"positions": [], "holdings": []},
                          "via": {"kind": "website", "host": host, "company": title[:80], "url": page["url"],
                                  "role": "auf der genannten Website erwähnt", "known": True}})
            break
    info["found"] = len(found)
    return found, info


def apply_seed(report: Report, cand: dict) -> None:
    """Funktionen aus dem Firmenauszug und Angaben aus dem Impressum in die Akte übernehmen."""
    seed = cand.get("seed") or {}
    known = {(p["company_id"], p["role"]) for p in cand["positions"]}
    cand["positions"] += [p for p in seed.get("positions") or [] if (p["company_id"], p["role"]) not in known]
    held = {h["company_id"] for h in cand["holdings"]}
    cand["holdings"] += [h for h in seed.get("holdings") or [] if h["company_id"] not in held]
    root = _node(cand, f"p:{cand['n']}", cand["name"], "person", cand["city"])
    for business in cand.get("businesses") or []:
        cite = report.cite("web", f"Impressum {business['host']}", business["url"])
        business["source"] = cite
        where = " ".join(x for x in (business["postal_code"], business["city"]) if x)
        fact(cand, "Im Impressum genannt", f"{business['name']} ({business['host']})", "selbst", cite,
             "Als verantwortliche Person" + (f" · Geschäftssitz {where}" if where else ""))
        node = _node(cand, f"b:{business['host']}", business["name"], "company" if business["registered"] else "domain",
                     where)
        _edge(cand, root, node, "laut Impressum verantwortlich")


# --- Zuordnung ----------------------------------------------------------------------------------------------
def rank(raw: list[dict], query: str, location: dict | None, places: dict[str, dict], image_gps: dict | None,
         birth_year: str = "") -> list[dict]:
    """Bewertet jede gleichnamige Person: Name, Entfernung zum Standort, Bild-Aufnahmeort, Geburtsjahr."""
    out = []
    for item in raw:
        similarity = person_match(query, item["name"])
        if similarity < MIN_NAME:
            continue
        reasons = [f"Name stimmt zu {round(similarity * 100)} % überein"]
        score = similarity * 55
        via = item.get("via") or {}
        if via.get("kind") == "firma":
            score += 30 if via.get("hint") else 12
            reasons.append(f"im Registerauszug der {via['company']} als {via['role']} eingetragen"
                           + (" – die angegebene Firma" if via.get("hint") else ""))
        elif via.get("kind") == "impressum":
            score += 18 if via.get("known") else 10
            reasons.append(f"im Impressum von {via['host']} als verantwortliche Person genannt"
                           + (" – die angegebene Website" if via.get("known") else ""))
        elif via.get("kind") == "website":
            score += 15
            reasons.append(f"auf der angegebenen Website {via['host']} namentlich erwähnt")
        home = "Geschäftssitz laut Impressum" if via.get("kind") == "impressum" else "Wohnort laut Register"
        geo = places.get(names.key(item["city"])) if item["city"] else None
        distance = None
        if location:
            radius = float(location.get("radius_km") or 10)
            if item["city"] and names.key(item["city"]) == names.key(location.get("name") or ""):
                distance = 0.0
            elif geo:
                distance = maps.km(geo, location)
            if distance is None:
                reasons.append(f"{home} ließ sich nicht verorten" if item["city"] else "Kein Wohnort im Register")
            elif distance <= radius:
                score += 35
                reasons.append(f"{home} ({item['city']}) liegt im Umkreis"
                               + (f", {distance:.0f} km vom angegebenen Standort" if distance >= 1 else ""))
            elif distance <= radius * 3:
                score += 15
                reasons.append(f"{home} ({item['city']}) liegt {distance:.0f} km entfernt – nahe am Umkreis")
            else:
                score -= 15
                reasons.append(f"{home} ({item['city']}) liegt {distance:.0f} km entfernt")
        if image_gps and geo:
            photo_km = maps.km(geo, image_gps)
            if photo_km <= 25:
                score += 5
                reasons.append(f"Aufnahmeort des Bildes {photo_km:.0f} km vom {home}")
        if birth_year and item["birth_year"]:
            if birth_year == item["birth_year"]:
                score += 10
                reasons.append(f"Geburtsjahr {birth_year} stimmt")
            else:
                score -= 40
                reasons.append("Geburtsjahr weicht ab")
        if via.get("kind") == "impressum":
            reasons.append("nicht im Handelsregister – Angabe laut eigener Website")
        elif via.get("kind") == "website":
            reasons.append("nicht im Handelsregister gefunden – nur die Erwähnung auf der Website")
        elif item["active"]:
            score += 5
            reasons.append("aktuell im Handelsregister eingetragen")
        else:
            reasons.append("nur frühere Eintragungen")
        out.append({**item, "match": max(0, min(100, round(score))), "name_match": similarity, "reasons": reasons,
                    "distance_km": distance, "geo": {k: geo.get(k) for k in ("lat", "lon", "state", "county", "name")}
                    if geo else None})
    out.sort(key=lambda c: (-c["match"], c["distance_km"] if c["distance_km"] is not None else 9e9))
    return out


def new_candidate(n: int, item: dict) -> dict:
    return {"n": n, "id": item["id"], "name": item["name"], "city": item["city"], "birth_year": item["birth_year"],
            "active": item["active"], "match": item["match"], "reasons": item["reasons"],
            "distance_km": item["distance_km"], "geo": item["geo"], "via": item.get("via"), "seed": item.get("seed"),
            "businesses": list(item.get("businesses") or []), "positions": [], "holdings": [], "companies": [],
            "relations": [], "mentions": [], "images": [], "press": [], "wikidata": None,
            "family": {"status": "", "quote": "", "source": None, "confidence": ""}, "facts": [], "sanctions": [],
            "findings": [], "graph": {"nodes": [], "edges": [], "root": f"p:{n}"}, "charts": [], "timeline": []}


def fact(cand: dict, label: str, value: Any, confidence: str, cite: int | None, detail: str = "") -> None:
    if value in (None, "", [], {}):
        return
    if any(f["label"] == label and f["value"] == value for f in cand["facts"]):
        return
    cand["facts"].append({"label": label, "value": value, "confidence": confidence, "confidence_label":
                          CONFIDENCE[confidence], "source": cite, "detail": detail})


def relation(cand: dict, name: str, kind: str, basis: str, confidence: str, cite: int | None, quote_text: str = "",
             company: str = "") -> None:
    key = (names.key(name), kind)
    if kind in FAMILY and confidence != "hinweis":  # belegte Verwandtschaft ersetzt den bloßen Namenshinweis
        cand["relations"] = [r for r in cand["relations"] if not (names.key(r["name"]) == key[0]
                                                                 and r["relation"].startswith("gleicher Nachname"))]
    elif kind.startswith("gleicher Nachname") and any(names.key(r["name"]) == key[0] and r["relation"] in FAMILY
                                                     for r in cand["relations"]):
        return
    for item in cand["relations"]:
        if (names.key(item["name"]), item["relation"]) == key:
            if CONF_RANK[confidence] > CONF_RANK[item["confidence"]]:
                item.update(confidence=confidence, confidence_label=CONFIDENCE[confidence], basis=basis, source=cite,
                            quote=quote_text or item.get("quote", ""))
            return
    cand["relations"].append({"name": name, "relation": kind, "basis": basis, "confidence": confidence,
                              "confidence_label": CONFIDENCE[confidence], "source": cite, "quote": quote_text,
                              "company": company})


def finding(report: Report, cand: dict, severity: str, title: str, detail: str = "", advice: str = "",
            cite: int | list[int] | None = None, many: bool = False) -> None:
    cites = [cite] if isinstance(cite, int) else list(cite or [])
    cand["findings"].append({"severity": severity, "title": title, "detail": detail, "advice": advice, "sources": cites})
    report.add(severity, f"Kandidat {cand['n']}" if many else "Person", title, detail, advice, cites)


def _node(cand: dict, node_id: str, label: str, kind: str, detail: str = "") -> str:
    if not any(n["id"] == node_id for n in cand["graph"]["nodes"]):
        cand["graph"]["nodes"].append({"id": node_id, "label": label[:80], "kind": kind, "detail": detail[:160]})
    return node_id


def _edge(cand: dict, a: str, b: str, label: str) -> None:
    if a != b and not any({e["from"], e["to"]} == {a, b} for e in cand["graph"]["edges"]):
        cand["graph"]["edges"].append({"from": a, "to": b, "label": label[:80]})


# --- Schnelle Prüfung -----------------------------------------------------------------------------------------
def apply_register(report: Report, cand: dict, data: dict, cite: int) -> None:
    cand["positions"], cand["holdings"] = data["positions"], data["holdings"]
    if data.get("city") and not cand["city"]:
        cand["city"] = data["city"]
    fact(cand, "Wohnort laut Handelsregister", cand["city"], "amtlich", cite)
    fact(cand, "Jahrgang", cand["birth_year"], "amtlich", cite, "Nur das Jahr – zur Unterscheidung gleichnamiger Personen")
    active = [p for p in cand["positions"] if p["active"]]
    fact(cand, "Aktive Funktionen", len(active), "amtlich", cite)
    if cand["holdings"]:
        fact(cand, "Beteiligungen", len([h for h in cand["holdings"] if h["active"]]), "amtlich", cite)
    root = _node(cand, f"p:{cand['n']}", cand["name"], "person", cand["city"])
    for p in cand["positions"][:16]:
        node = _node(cand, f"c:{p['company_id'] or names.key(p['company'])}", p["company"], "company")
        _edge(cand, root, node, p["role"] + ("" if p["active"] else f" (bis {p['until'][:4]})"))
        cand["timeline"].append({"label": p["company"], "role": p["role"], "start": p["since"], "end": p["until"],
                                 "kind": "funktion"})
    for s in cand["holdings"][:16]:
        node = _node(cand, f"c:{s['company_id'] or names.key(s['company'])}", s["company"], "company")
        _edge(cand, root, node, f"{s['relation']}" + (f" {s['share']:g} %" if s["share"] is not None else ""))
        if s["since"]:
            cand["timeline"].append({"label": s["company"], "role": s["relation"], "start": s["since"],
                                     "end": s["until"], "kind": "beteiligung"})
    ended = [p for p in cand["positions"] if p["until"] and p["since"] and _year(p["until"]) and _year(p["since"])
             and (_year(p["until"]) or 0) - (_year(p["since"]) or 0) <= 1]
    if len(ended) >= 3:
        finding(report, cand, "niedrig", f"{len(ended)} Funktionen nach höchstens einem Jahr beendet",
                ", ".join(f"{p['company']} ({p['role']}, {p['since'][:4]}–{p['until'][:4]})" for p in ended[:5]),
                "Häufige kurze Amtszeiten können harmlos sein (Umstrukturierung) – im Gespräch nachfragen.", cite)


def screen(core, report: Report, cand: dict, many: bool) -> None:
    hits = sanctions.screen(core, cand["name"], "person", cand["birth_year"] or None)
    cand["sanctions"] = [{k: h.get(k) for k in ("name", "list", "list_label", "ref", "score", "strength", "programme",
                                                 "kind_label")} for h in hits[:6]]
    if hits:
        cand["graph"]["nodes"].append({"id": f"s:{cand['n']}", "label": hits[0]["name"], "kind": "sanction",
                                       "detail": f"{hits[0]['list_label']} {hits[0]['ref']}"})
        _edge(cand, f"p:{cand['n']}", f"s:{cand['n']}", f"Treffer {round(hits[0]['score'] * 100)} %")
        finding(report, cand, "hoch", "Möglicher Treffer in einer Sanktionsliste",
                "; ".join(f"{h['name']} ({h['list_label']} {h['ref']}, {round(h['score'] * 100)} %)" for h in hits[:3]),
                "Identität manuell prüfen (Geburtsdatum, Wohnort). Bestätigt sich der Treffer: keine Gelder bereitstellen "
                "und die Deutsche Bundesbank informieren.", None, many)
        report.forced_risk = "hoch"


def _qid_labels(entities: dict) -> dict[str, str]:
    return {qid: wikidata._label(e) for qid, e in (entities or {}).items()}


async def wikidata_people(http: OsintHttp, name: str) -> list[dict]:
    """Öffentliche Personen gleichen Namens – nur Einträge mit Wikipedia-Artikel (Personen des öffentlichen Lebens)."""
    found = await http.json("wikidata", wikidata.API, {"action": "wbsearchentities", "search": name[:120],
                                                       "language": "de", "uselang": "de", "type": "item", "limit": "7",
                                                       "format": "json"})
    order = [h["id"] for h in (found or {}).get("search", []) if str(h.get("id", "")).startswith("Q")]
    if not order:
        return []
    data = await http.json("wikidata", wikidata.API, {"action": "wbgetentities", "ids": "|".join(order),
                                                      "props": "labels|descriptions|claims|sitelinks/urls",
                                                      "languages": "de|en", "sitefilter": "dewiki|enwiki",
                                                      "format": "json"})
    people = []
    refs: list[str] = []
    for qid in order:
        entity = ((data or {}).get("entities") or {}).get(qid) or {}
        if "Q5" not in wikidata._all(entity, "P31", 20) or names.match(name, wikidata._label(entity)) < 0.95:
            continue
        links = entity.get("sitelinks") or {}
        if not links:
            continue
        born = wikidata._first(entity, "P569")
        item = {"id": qid, "label": wikidata._label(entity), "url": f"https://www.wikidata.org/wiki/{qid}",
                "wikipedia": next((links[k].get("url", "") for k in ("dewiki", "enwiki") if links.get(k)), ""),
                "description": ((entity.get("descriptions") or {}).get("de") or (entity.get("descriptions") or {}).get(
                    "en") or {}).get("value", "")[:200],
                "birth_year": str(born).lstrip("+")[:4] if isinstance(born, str) else "",
                "image": str(wikidata._first(entity, "P18") or "")[:200],
                "_refs": {prop: wikidata._all(entity, prop, 6) for prop in ("P106", "P108", "P39", "P26", "P551")}}
        refs += [q for values in item["_refs"].values() for q in values if isinstance(q, str) and q not in refs]
        people.append(item)
    labels: dict[str, str] = {}
    if refs:
        named = await http.json("wikidata", wikidata.API, {"action": "wbgetentities", "ids": "|".join(refs[:50]),
                                                           "props": "labels", "languages": "de|en", "format": "json"})
        labels = _qid_labels((named or {}).get("entities") or {})
    for item in people:
        refs_of = item.pop("_refs")
        item.update(occupation=[labels.get(q, "") for q in refs_of["P106"] if labels.get(q)],
                    employer=[labels.get(q, "") for q in refs_of["P108"] if labels.get(q)],
                    positions=[labels.get(q, "") for q in refs_of["P39"] if labels.get(q)],
                    spouse=[labels.get(q, "") for q in refs_of["P26"] if labels.get(q)],
                    residence=[labels.get(q, "") for q in refs_of["P551"] if labels.get(q)])
    return people


def apply_wikidata(report: Report, candidates: list[dict], people: list[dict]) -> list[dict]:
    """Ordnet einen Wikidata-Eintrag nur zu, wenn das Geburtsjahr übereinstimmt – sonst bleibt er „nicht zugeordnet“."""
    unassigned = []
    for person in people:
        cand = next((c for c in candidates if c["birth_year"] and c["birth_year"] == person["birth_year"]), None)
        if cand is None:
            unassigned.append(person)
            continue
        cite = report.cite("wikidata", f"Wikidata: {person['label']} ({person['id']})", person["url"])
        cand["wikidata"] = {**person, "source": cite}
        fact(cand, "Öffentliche Person", person["description"] or "Eintrag in Wikidata", "wikidata", cite)
        fact(cand, "Beruf laut Wikidata", ", ".join(person["occupation"][:3]), "wikidata", cite)
        fact(cand, "Arbeitgeber laut Wikidata", ", ".join(person["employer"][:3]), "wikidata", cite)
        if person["spouse"]:
            cand["family"] = {"status": f"verheiratet mit {', '.join(person['spouse'][:2])}", "quote":
                              f"Wikidata, Eigenschaft „Ehepartner“ (P26): {', '.join(person['spouse'][:2])}",
                              "source": cite, "confidence": "wikidata"}
            for spouse in person["spouse"][:2]:
                relation(cand, spouse, "Ehepartner", "Wikidata, Eigenschaft „Ehepartner“", "wikidata", cite)
    return unassigned


async def press(http: OsintHttp, report: Report, name: str, candidates: list[dict], many: bool) -> dict:
    phrase = name.replace('"', "")
    data, url = await news._query(http, {"query": f'"{phrase}"', "mode": "artlist", "maxrecords": 30, "format": "json",
                                         "timespan": "12months", "sort": "datedesc"})
    articles, unassigned = [], []
    for item in data.get("articles") or []:
        link = str(item.get("url") or "")
        title = str(item.get("title") or "").strip()
        if not link.startswith("http") or any(a["url"] == link for a in articles):
            continue
        article = {"title": title[:240], "url": link, "domain": str(item.get("domain") or ""),
                   "date": news._date(str(item.get("seendate") or "")), "flags": news.classify(title)}
        articles.append(article)
        owner = _owner(candidates, title + " " + link.replace("-", " ").replace("/", " "))
        if owner is not None:
            cite = report.cite("news", f"{title[:120]} ({article['domain']}, {article['date']})", link)
            owner["press"].append({**article, "source": cite, "confidence": "presse",
                                   "basis": "Titel nennt Wohnort oder Firma der Person"})
        else:
            unassigned.append(article)
    return {"query": phrase, "url": url, "total": len(articles), "unassigned": unassigned[:12]}


def evaluate_press(report: Report, candidates: list[dict], many: bool) -> None:
    for cand in candidates:
        flagged = [a for a in cand["press"] if a["flags"] and a.get("confidence") == "presse"]
        if flagged and not any(f["title"].endswith("Negativmeldung(en) in der Presse") for f in cand["findings"]):
            finding(report, cand, "mittel", f"{len(flagged)} mögliche Negativmeldung(en) in der Presse",
                    "; ".join(f"„{a['title'][:110]}“ ({a.get('paper') or a['domain']}, {a['date'] or 'ohne Datum'})"
                              for a in flagged[:3]),
                    "Artikel lesen und prüfen, ob wirklich diese Person gemeint ist.", [a["source"] for a in flagged[:3]],
                    many)


def _owner(candidates: list[dict], text: str) -> dict | None:
    """Kandidat, auf den Wohnort oder ein Firmenname im Text passen – nur bei Eindeutigkeit. Der Nachname selbst zählt
    nicht (Familienfirmen tragen ihn im Namen)."""
    flat = " " + " ".join(names.tokens(text, keep_legal=True)) + " "
    owners = []
    for c in candidates:
        last = surname_key(c["name"])
        words = {t for p in c["positions"] + c["holdings"] for t in names.tokens(p["company"]) if len(t) > 3 and t != last}
        if (c["city"] and f" {names.key(c['city'])} " in flat) or any(f" {w} " in flat for w in words):
            owners.append(c)
    return owners[0] if len(owners) == 1 else None


async def regional_press(core, http: OsintHttp, report: Report, name: str, candidates: list[dict],
                         location: dict | None, deep: bool) -> dict:
    """Lokalzeitungen rund um den Standort bzw. den Wohnort laut Register: voller Name und Nachname + Ort."""
    regions: dict[str, list[dict]] = {}
    radius = float((location or {}).get("radius_km") or 10)
    for cand in candidates:
        state = ""
        if location and location.get("state") and (cand["distance_km"] is None or cand["distance_km"] <= radius * 3):
            state = location["state"]
        elif (cand.get("geo") or {}).get("state"):
            state = cand["geo"]["state"]
        elif cand["city"] and http.enabled("osm"):
            try:
                geo = await maps.locate(http, cand["city"], "Deutschland")
            except SourceError:
                geo = None
            if geo:
                cand["geo"] = {k: geo.get(k) for k in ("lat", "lon", "state", "county", "name")}
                state = geo.get("state") or ""
        if state:
            regions.setdefault(state, []).append(cand)
    if location and location.get("state") and location["state"] not in regions:
        regions[location["state"]] = []
    last = split_name(name)[1]
    info: dict = {"regions": [], "found": 0}
    for state, members in regions.items():
        papers = localpress.papers_for(core, state)
        if not papers:
            continue
        info["regions"].append({"state": state, "papers": papers[:localpress.MAX_DOMAINS]})
        phrase = name.replace('"', "")
        queries = [(f'"{phrase}"', "voll", None)]
        for cand in members:
            if cand["city"] and last:
                queries.append((f'"{last}" "{cand["city"]}"', "ort", cand))
        if location and location.get("name") and last and not any(
                c["city"] and names.key(c["city"]) == names.key(location["name"]) for c in members):
            queries.append((f'"{last}" "{location["name"]}"', "ort", members[0] if len(members) == 1 else None))
        for query, kind, target in queries:
            items: list[dict] = []
            try:
                found, url = await localpress.gdelt(http, query, papers)
                items += found
            except SourceError as exc:
                report.error("news", str(exc))
            if deep:
                items += [a for a in await localpress.archive(core, http, query, papers)
                          if not any(a["url"] == b["url"] for b in items)]
            for article in items[:10]:
                text = f"{article['title']} {article['snippet']}"
                if deep and len(items) <= 10:
                    body = await localpress.verify(http, article)
                    if body:
                        article["snippet"] = snippet(body, name if contains_name(body, name) else last, 140)
                        text += " " + body
                full = contains_name(text, name)
                if kind == "voll" and not full and not contains_name(article["title"], last):
                    continue
                owner = target if kind == "ort" else (members[0] if len(members) == 1 else _owner(members or candidates, text))
                if owner is None:
                    continue
                if any(a["url"] == article["url"] for a in owner["press"]):
                    continue
                level = "presse" if full else "hinweis"
                cite = report.cite("news" if article["date"] else "websearch",
                                   f"{article['title'][:110]} ({article['paper']})", article["url"])
                owner["press"].append({**article, "source": cite, "confidence": level, "regional": True,
                                       "basis": f"Lokalpresse {state}: voller Name im Artikel" if full else
                                       f"Lokalpresse {state}: Nachname und Ort „{owner['city'] or (location or {}).get('name')}“ im "
                                       "Artikel – Bezug zur Person unbestätigt"})
                info["found"] += 1
    return info


# --- Tiefe Recherche ------------------------------------------------------------------------------------------
def _company_out(data: dict) -> dict:
    return {"id": data["id"], "name": data["name"], "legal_form": data["legal_form_label"], "status": data["status"],
            "status_label": data["status_label"], "register": data["register"], "address": data["address"],
            "city": data["city"], "website": data["website"], "purpose": data["purpose"][:260],
            "incorporated": data["incorporated"], "capital": data["capital"],
            "management": [{"name": p["name"], "role": p["role"], "since": p["since"], "kind": p["kind"]}
                           for p in data["management"][:12]],
            "owners": [{"name": o["name"], "share": o["share"], "kind": o["kind"], "relation": o["relation"]}
                       for o in data["owners"][:12]],
            "open_insolvency": any(i["open"] for i in data["insolvencies"]),
            "insolvencies": data["insolvencies"][:3], "url": data["url"]}


async def companies(http: OsintHttp, key: str, report: Report, cand: dict, cache: dict, many: bool) -> None:
    """Jede Firma der Person: Mitgeschäftsführer, Gesellschafter, Status – und Hinweise auf Familienunternehmen."""
    ids: list[str] = []
    for item in cand["positions"] + cand["holdings"]:
        if item["company_id"] and item["company_id"] not in ids and register.COMPANY_ID.match(item["company_id"]):
            ids.append(item["company_id"])
    first, last = split_name(cand["name"])
    last_key = surname_key(cand["name"])
    root = f"p:{cand['n']}"
    for company_id in ids[:MAX_COMPANIES]:
        if company_id not in cache:
            try:
                cache[company_id] = await register.fetch(http, key, company_id, with_financials=False)
            except SourceError as exc:
                report.error("openregister", str(exc))
                cache[company_id] = None
        data = cache[company_id]
        if not data:
            continue
        cite = report.cite("openregister", f"Registerauszug {data['name']} ({data['register']})", data["url"])
        out = _company_out(data)
        roles = [p["role"] for p in cand["positions"] if p["company_id"] == company_id]
        roles += [f"{h['relation']}" + (f" {h['share']:g} %" if h["share"] is not None else "")
                  for h in cand["holdings"] if h["company_id"] == company_id]
        out.update(roles=roles, source=cite)
        cand["companies"].append(out)
        node = _node(cand, f"c:{company_id}", data["name"], "company", data["city"])
        active_here = any(p["active"] for p in cand["positions"] if p["company_id"] == company_id)
        if out["open_insolvency"] and active_here:
            finding(report, cand, "mittel", f"Offenes Insolvenzverfahren bei {data['name']}",
                    "Die Person ist dort aktuell eingetragen. " + "; ".join(
                        f"{i['status_label']} ({i['court']} {i['case_number']})" for i in data["insolvencies"][:2]),
                    "Vor Vertragsabschluss Bonität und Rolle der Person klären.", cite, many)
        elif data["status"] in ("inactive", "liquidation") and active_here:
            finding(report, cand, "niedrig", f"{data['name']} ist {data['status_label']}",
                    "Die Funktion der Person ist im Register noch nicht beendet.", "", cite, many)
        people = [(p["name"], p["role"]) for p in data["management"] if p["kind"] == "person"]
        people += [(o["name"], o["relation"] + (f" {o['share']:g} %" if o["share"] is not None else ""))
                   for o in data["owners"] if o["kind"] == "person"]
        seen: set[str] = set()
        for other, role in people:
            if names.match(other, cand["name"]) >= 0.95 or names.key(other) in seen:
                continue
            seen.add(names.key(other))
            other_node = _node(cand, f"x:{names.key(other)}", other, "person")
            _edge(cand, node, other_node, role)
            if last_key and surname_key(other) == last_key:
                relation(cand, other, "gleicher Nachname, gleiche Firma",
                         f"{other} ist {role} bei {data['name']} – Verwandtschaft unbestätigt", "hinweis", cite,
                         company=data["name"])
            else:
                relation(cand, other, "geschäftlich verbunden", f"{role} bei {data['name']}", "amtlich", cite,
                         company=data["name"])
        _edge(cand, root, node, ", ".join(roles[:2]) or "verbunden")
    del first, last


def _page_label(kind: str) -> str:
    return {"imprint": "Impressum", "about": "Über uns", "team": "Team", "contact": "Kontakt", "home": "Startseite"}.get(
        kind, kind)


def about_person(sentence: str, cand: dict, position: int) -> bool:
    """Bezieht sich die Angabe an ``position`` auf die Person? Ihr Name (oder Vorname) muss davor stehen, ohne dass
    dazwischen eine andere Person genannt wird."""
    first = split_name(cand["name"])[0]
    before = sentence[:position]
    spots = [m.end() for m in re.finditer(rf"\b{re.escape(first)}\b", before)] if first else []
    if not spots:
        return False
    between = before[spots[-1]:]
    others = [m for m in FULL_NAME_RE.finditer(between) if m.group(1).lower() not in STOP_WORDS
              and names.match(f"{m.group(1)} {m.group(2)}", cand["name"]) < 0.9 and m.group(1) != split_name(cand["name"])[1]]
    return not others


def speaker_of(sentence: str, cand: dict) -> str:
    """Andere Person mit vollem Namen im selben Satz – bevorzugt bereits bekannte Namen."""
    found = []
    for match in FULL_NAME_RE.finditer(sentence):
        full = f"{match.group(1)} {match.group(2)}"
        if match.group(1).lower() in STOP_WORDS or match.group(1).lower() in KINSHIP or names.match(full, cand["name"]) >= 0.9:
            continue
        found.append(full)
    known = {names.key(r["name"]) for r in cand["relations"]}
    last = surname_key(cand["name"])
    for full in found:
        if names.key(full) in known:
            return full
    same = [f for f in found if surname_key(f) == last]
    return same[0] if len(same) == 1 else (found[0] if len(found) == 1 else "")


def scan_pages(report: Report, cand: dict, pages: list[dict], company: str, host: str) -> dict:
    """Sucht den Namen auf den Seiten und übernimmt ausdrückliche Angaben wörtlich (nie geschlussfolgert)."""
    first, last = split_name(cand["name"])
    found = {"mentioned": False, "imprint": False}
    for page in pages:
        text = page["parsed"].text()
        if not contains_name(text, cand["name"]) and not (last and last.lower() in text.lower()):
            continue
        cite = report.cite("web", f"{_page_label(page['kind'])} {host}", page["url"])
        if contains_name(text, cand["name"]):
            found["mentioned"] = True
            # Einzelunternehmen ohne Registereintrag: Im Impressum steht oft die Wohnanschrift – kein Textauszug
            private = page["kind"] in ("imprint", "contact") and any(
                not b["registered"] and b["host"] == host.removeprefix("www.") for b in cand.get("businesses") or [])
            cand["mentions"].append({"url": page["url"], "page": _page_label(page["kind"]), "host": host,
                                     "company": company, "source": cite,
                                     "snippet": "Als verantwortliche Person genannt (Anschrift nicht übernommen)."
                                     if private else snippet(text, cand["name"]),
                                     "confidence": "selbst", "confidence_label": CONFIDENCE["selbst"]})
        if page["kind"] == "imprint":
            managers = webintel.parse_imprint(webintel._imprint_block(text)).get("management") or []
            if any(names.match(cand["name"], m) >= 0.9 for m in managers):
                found["imprint"] = True
                fact(cand, "Im Impressum genannt", f"{company} ({host})", "selbst", cite,
                     "Als vertretungsberechtigte Person")
        parts = sentences(text)
        for index, sentence in enumerate(parts):
            context = (parts[index - 1] + " " if index else "") + sentence
            names_person = contains_name(sentence, cand["name"]) or (first and re.search(
                rf"\b{re.escape(first)}\b", sentence) and contains_name(text, cand["name"]))
            if not names_person:
                continue
            for match in KIN_RE.finditer(sentence):
                kin = KINSHIP[match.group(1).lower()]
                other = match.group(2).strip()
                if not names.tokens(other) or names.tokens(other)[0] in names.LEGAL_FORMS | STOP_WORDS:
                    continue
                basis = f"Wörtlich auf der Seite „{_page_label(page['kind'])}“ von {host}"
                if names.key(other) in (names.key(first), names.key(cand["name"])) or names.match(other, cand["name"]) >= 0.95:
                    speaker = speaker_of(context, cand)  # „… seiner Schwester Hanna“: die Person ist Angehörige des Sprechers
                    if speaker:
                        relation(cand, speaker, INVERSE.get(kin, kin), basis, "selbst", cite, sentence[:300], company)
                    continue
                if len(other.split()) == 1:
                    known = next((r["name"] for r in cand["relations"] if r["name"].split()[0].lower() == other.lower()),
                                 "")
                    other = known or (f"{other} {last}" if last and last.lower() in sentence.lower() else other)
                relation(cand, other, kin, basis, "selbst", cite, sentence[:300], company)
            marital = MARITAL_RE.search(sentence)
            if marital and not cand["family"]["status"] and about_person(sentence, cand, marital.start()):
                word = marital.group(1).lower()
                status = word if word in ("verheiratet", "verwitwet", "geschieden", "ledig") else "verheiratet"
                cand["family"] = {"status": f"{status} (laut {host})", "quote": sentence[:300], "source": cite,
                                  "confidence": "selbst"}
    return found


def scan_known_sites(report: Report, candidates: list[dict], sites: list[dict], crawled: dict) -> None:
    """Die vom Auftraggeber genannten Websites gleich nach der Zuordnung lesen – auch bei der schnellen Prüfung."""
    hosts = list(dict.fromkeys(x["host"] for x in sites if not x["blocked"]))
    for host in hosts:
        data = crawled.get(host) or {}
        if not data.get("reachable"):
            continue
        title = next((p["parsed"].title for p in data["pages"] if p["kind"] == "home"
                      and getattr(p["parsed"], "title", "")), "") or host
        for cand in candidates:
            result = scan_pages(report, cand, data["pages"], title[:80], host)
            cand.setdefault("known_sites", []).append({"host": host, "mentioned": result["mentioned"]})
            if result["mentioned"]:
                fact(cand, "Auf der angegebenen Website genannt", host, "selbst",
                     next((m["source"] for m in cand["mentions"] if m["host"] == host), None))
            else:
                cand["findings"].append({"severity": "info", "title": f"Name auf {host} nicht gefunden",
                                         "detail": "Die angegebene Website wurde gelesen (Startseite, Impressum, "
                                                   "Kontakt, Über uns, Team und die genannte Seite).",
                                         "advice": "", "sources": []})


async def websites(core, http: OsintHttp, report: Report, cand: dict, crawled: dict, many: bool,
                   skip: set[str] | None = None) -> None:
    """Impressum, Über uns und Team der Firmen-Websites: Wird die Person genannt? Was steht dort ausdrücklich?"""
    from . import images as image_module

    sites = []
    for company in cand["companies"]:
        host = consistency.site(company.get("website") or "")
        if host and host not in [s[0] for s in sites]:
            sites.append((host, company["name"]))
    for business in cand.get("businesses") or []:
        if business["host"] not in [s[0] for s in sites]:
            sites.append((business["host"], business["name"]))
    sites = [x for x in sites if x[0] not in (skip or set())]  # vom Auftraggeber genannt: schon gelesen
    last = surname_key(cand["name"])
    for host, company in sites[:MAX_SITES]:
        if host not in crawled:
            try:
                crawled[host] = await webintel.crawl(http, host)
            except SourceDisabled:
                return
            except SourceError as exc:
                report.error("web", str(exc))
                crawled[host] = {"reachable": False, "pages": []}
        data = crawled[host]
        if not data.get("reachable"):
            continue
        result = scan_pages(report, cand, data["pages"], company, host)
        for c in cand["companies"]:
            if consistency.site(c.get("website") or "") == host:
                c["website_checked"] = True
                c["website_mentions_person"] = result["mentioned"]
        await collect_images(http, report, cand, data["pages"], host, company, last, image_module)
    if sites and not cand["mentions"]:
        cand["findings"].append({"severity": "info", "title": "Name auf den Firmen-Websites nicht gefunden",
                                 "detail": ", ".join(h for h, _ in sites[:MAX_SITES]), "advice": "", "sources": []})


async def collect_images(http: OsintHttp, report: Report, cand: dict, pages: list[dict], host: str, company: str,
                         last: str, image_module) -> None:
    """Bilder, die die Website selbst der Person zuordnet (Bildunterschrift, Teamkarte, Dateiname), und Bilder des
    Arbeitsorts. Die Personenbilder gehen danach in die Rückwärtssuche (``personimages``)."""
    named: list[dict] = []
    for page in pages:
        named += [i for i in personimages.person_images(page, cand["name"]) if i["url"] not in [n["url"] for n in named]]
    own = {host.removeprefix("www.")}
    await personimages.add_images(http, report, cand, named, own, company=company)
    taken = {i["url"] for i in named}
    pool = image_module.candidates(pages)
    places = [i for i in pool if i["url"] not in taken and i["page_kind"] in ("home", "about", "contact")][:3]
    loaded = await asyncio.gather(*(image_module._download(http, item) for item in places), return_exceptions=True)
    hashes = {img.get("hash") for img in cand["images"]}
    for item, img in zip(places, loaded):
        if not isinstance(img, dict) or img["hash"] in hashes:
            continue
        hashes.add(img["hash"])
        cite = report.cite("web", f"Bild auf {host} ({_page_label(item['page_kind'])})", item["page_url"])
        cand["images"].append({"id": f"B{len(cand['images']) + 1}", "kind": "arbeitsort",
                               "kind_label": f"Arbeitsort: {company}", "url": img["url"], "page_url": img["page_url"],
                               "alt": img["alt"], "thumb": img["thumb"], "exif": img["exif"], "host": host,
                               "width": img["width"], "height": img["height"], "hash": img["hash"], "source": cite,
                               "confidence": "selbst", "confidence_label": CONFIDENCE["selbst"]})
    del last


async def surname_companies(http: OsintHttp, key: str, report: Report, candidates: list[dict], location: dict | None,
                            cache: dict, crawled: dict) -> list[dict]:
    """Firmen mit dem Nachnamen im Namen (im Umkreis bzw. am Wohnort) – typische Familienunternehmen auf dem Land.
    Gefunden? Registerauszug, dann Impressum und Über-uns-Seite nach dem vollen Namen durchsuchen."""
    name = candidates[0]["name"]
    last = split_name(name)[1]
    last_key = surname_key(name)
    if len(last_key) < 3:
        return []
    known = {c["id"] for cand in candidates for c in cand["companies"]}
    found: list[dict] = []
    searches = [(location, "")] if location else [(None, c["city"]) for c in candidates if c["city"]][:3]
    for loc, city in searches:
        try:
            hits = await search_companies(http, key, last, loc, city, float((location or {}).get("radius_km") or 15))
        except SourceError as exc:
            report.error("openregister", str(exc))
            continue
        for hit in hits:
            if last_key in names.tokens(hit["name"]) and hit["id"] not in known and hit["id"] not in [f["id"] for f in found]:
                found.append(hit)
    out = []
    for hit in found[:4]:
        if hit["id"] not in cache:
            try:
                cache[hit["id"]] = await register.fetch(http, key, hit["id"], with_financials=False)
            except SourceError as exc:
                report.error("openregister", str(exc))
                cache[hit["id"]] = None
        data = cache[hit["id"]]
        if not data:
            continue
        cite = report.cite("openregister", f"Registerauszug {data['name']} ({data['register']})", data["url"])
        same = [(p["name"], p["role"]) for p in data["management"] if p["kind"] == "person" and surname_key(p["name"]) == last_key]
        same += [(o["name"], o["relation"]) for o in data["owners"] if o["kind"] == "person" and surname_key(o["name"]) == last_key
                 and names.key(o["name"]) not in [names.key(n) for n, _ in same]]
        entry = {"id": data["id"], "name": data["name"], "city": data["city"], "address": data["address"],
                 "register": data["register"], "status_label": data["status_label"], "website": data["website"],
                 "people": [{"name": n, "role": r} for n, r in same], "source": cite, "mentions": [],
                 "distance_km": None}
        if location and data["city"]:
            try:
                geo = await maps.locate(http, f"{data['postal_code']} {data['city']}".strip(), "Deutschland")
                entry["distance_km"] = maps.km(geo, location) if geo else None
            except SourceError:
                pass
        host = consistency.site(data["website"] or "")
        if host:
            if host not in crawled:
                try:
                    crawled[host] = await webintel.crawl(http, host)
                except SourceError as exc:
                    report.error("web", str(exc))
                    crawled[host] = {"reachable": False, "pages": []}
            pages = crawled[host].get("pages") or []
            text = " ".join(p["parsed"].text() for p in pages)
            readers = candidates if len(candidates) == 1 else [c for c in [_owner(candidates, text)] if c]
            for cand in readers:  # gleichnamige Kandidaten: nur der, dessen Wohnort/Firma die Seite nennt
                if crawled[host].get("reachable"):
                    result = scan_pages(report, cand, pages, data["name"], host)
                    if result["mentioned"]:
                        entry["mentions"].append(cand["n"])
                        relation(cand, data["name"], "auf der Website genannt",
                                 f"Die Website {host} nennt {cand['name']} namentlich", "selbst",
                                 report.cite("web", f"Website {host}", f"https://{host}/"), company=data["name"])
            entry["website_checked"] = bool(crawled[host].get("reachable"))
        radius = float((location or {}).get("radius_km") or 10)
        for cand in candidates:
            cand_near = cand["distance_km"] is not None and cand["distance_km"] <= radius * 3
            near = (location and cand_near and entry["distance_km"] is not None and entry["distance_km"] <= max(
                15, radius * 2)) or (cand["city"] and names.key(cand["city"]) == names.key(data["city"]))
            if not near and cand["n"] not in entry["mentions"]:
                continue
            node = _node(cand, f"c:{data['id']}", data["name"], "company", data["city"])
            _edge(cand, f"p:{cand['n']}", node, "Website nennt die Person" if cand["n"] in entry["mentions"]
                  else "gleicher Nachname im Umkreis")
            for other, role in same:
                if names.match(other, cand["name"]) >= 0.95:
                    continue
                relation(cand, other, "gleicher Nachname, Firma im Umkreis",
                         f"{role} bei {data['name']} ({data['city']}" + (f", {entry['distance_km']:.0f} km" if entry[
                             "distance_km"] is not None else "") + ") – keine Verbindung belegt", "hinweis", cite,
                         company=data["name"])
                _edge(cand, node, _node(cand, f"x:{names.key(other)}", other, "person"), role)
        out.append(entry)
    return out


async def web_mentions(core, http: OsintHttp, report: Report, cand: dict, known_hosts: set[str]) -> int:
    """Erwähnungen über den eingestellten Suchdienst – nur Seiten, die den vollen Namen und Ort oder Firma nennen.
    Soziale Netzwerke und Personensuchmaschinen werden verworfen, ohne sie aufzurufen."""
    from ..agent.web import SearchError, search_ready, search_web

    if not http.enabled("websearch") or search_ready(core):
        return 0
    context = cand["city"] or (cand["companies"][0]["name"] if cand["companies"] else "")
    query = f'"{cand["name"]}" {context}'.strip()
    started = time.monotonic()
    try:
        hits = await search_web(core, query, 8)
        http.requests.append(Request("websearch", f"{core.get('search_provider')}: {query}", 200,
                                     round((time.monotonic() - started) * 1000)))
    except SearchError as exc:
        http.requests.append(Request("websearch", f"{core.get('search_provider')}: {query}", None,
                                     round((time.monotonic() - started) * 1000), str(exc)[:80]))
        report.error("websearch", str(exc))
        return 0
    taken = 0
    for hit in hits:
        host = (urlparse(hit["url"]).hostname or "").lower().removeprefix("www.")
        if not host or any(b in host for b in BLOCKED_HOSTS) or any(m["url"] == hit["url"] for m in cand["mentions"]):
            continue
        if not contains_name(f"{hit['title']} {hit['snippet']}", cand["name"]) or taken >= 3:
            continue
        try:
            response = await http.get("web", hit["url"], allow_any_public=True, max_redirects=3, timeout=15)
        except SourceError:
            continue
        if "html" not in response.headers.get("content-type", "html"):
            continue
        text = webintel.parse_html(response.text[:webintel.MAX_HTML]).text()
        anchors = [cand["city"]] + [c["name"] for c in cand["companies"]]
        if not contains_name(text, cand["name"]) or not any(a and names.key(a).split(" ")[0] in " ".join(names.tokens(text))
                                                          for a in anchors):
            continue
        own = any(host == h or host.endswith("." + h) for h in known_hosts)
        cite = report.cite("websearch" if not own else "web", f"{hit['title'][:120]} ({host})", hit["url"])
        level = "selbst" if own else "hinweis"
        cand["mentions"].append({"url": hit["url"], "page": hit["title"][:120], "host": host, "company": "",
                                 "snippet": snippet(text, cand["name"]), "source": cite, "confidence": level,
                                 "confidence_label": CONFIDENCE[level]})
        taken += 1
    return taken


async def describe_image(core, probe: bytes) -> dict | None:
    from ..llm import LLMError
    from . import ai

    target = ai.vision_model(core)
    if not target or not probe:
        return None
    content = [{"type": "text", "text": "Foto, das der Nutzer zur Prüfung hochgeladen hat."},
               ai.image_part(target[0], probe, "image/jpeg")]
    try:
        answer, _label = await ai.ask(core, target, [{"role": "system", "content": PERSON_IMAGE_SYSTEM},
                                                     {"role": "user", "content": content}])
        data = ai.json_from(answer)
    except (LLMError, ValueError, TypeError):
        return None
    clip = lambda v, n=240: " ".join(str(v or "").split())[:n]  # noqa: E731
    return {"model": target[1], "place": clip(data.get("ort_art"), 80), "description": clip(data.get("beschreibung")),
            "hints": [clip(h, 100) for h in data.get("ortshinweise") or [] if isinstance(h, str) and h.strip()][:6],
            "text": clip(data.get("text_im_bild"), 200)}


# --- Weiter graben: Folgeprüfungen und Spuren ---------------------------------------------------------------------
def company_followups(candidates: list[dict], limit: int) -> list[dict]:
    """Firmen, die nach der Personenprüfung automatisch als Firmenprüfung laufen: zuerst die aktiven Funktionen und
    Beteiligungen des besten Kandidaten. Weitere Kandidaten nur, wenn sie gut passen (sonst prüft Ægis Firmen
    fremder Namensvettern)."""
    out: list[dict] = []
    for index, cand in enumerate(candidates):
        if index and cand["match"] < 70:
            continue
        rows = [(p["company_id"], p["company"], p["role"], p["active"]) for p in cand["positions"]]
        rows += [(h["company_id"], h["company"], h["relation"] + (f" {h['share']:g} %" if h["share"] is not None else ""),
                  h["active"]) for h in cand["holdings"]]
        for company_id, company, role, active in sorted(rows, key=lambda r: not r[3]):
            if not active or not register.COMPANY_ID.match(company_id or "") or any(o["company_id"] == company_id for o in out):
                continue
            out.append({"company_id": company_id, "name": company, "candidate": cand["n"],
                        "reason": f"{cand['name']} ist dort {role}"})
    return out[:max(0, limit)]


def leads(section: dict) -> list[dict]:
    """Spuren, denen sich nachzugehen lohnt – jede mit Grund. Die Oberfläche bietet sie als nächsten Schritt an."""
    out: list[dict] = []
    planned = {c["company_id"] for c in section.get("company_checks") or []}

    def add(kind: str, target: str, reason: str, **extra) -> None:
        if target and not any(o["kind"] == kind and names.key(o["target"]) == names.key(target) for o in out):
            out.append({"kind": kind, "target": target, "reason": reason, **extra})

    for cand in section.get("candidates") or []:
        tag = f" (Kandidat {cand['n']})" if len(section["candidates"]) > 1 else ""
        for p in cand["positions"] + cand["holdings"]:
            if p["company_id"] and p["company_id"] not in planned and register.COMPANY_ID.match(p["company_id"]):
                role = p.get("role") or p.get("relation") or "beteiligt"
                add("company", p["company"], f"{role}{'' if p['active'] else ' (früher)'}{tag}", register_id=p["company_id"])
        for business in cand.get("businesses") or []:
            add("domain", business["host"], f"Website mit {cand['name']} im Impressum{tag}")
        for host, reason in personimages.trail_leads(cand):
            add("domain", host, f"{reason}{tag}")
        for rel in cand["relations"]:
            if rel["relation"] in ("geschäftlich verbunden", "gleicher Nachname, gleiche Firma") and len(rel["name"].split()) >= 2:
                add("personcheck", rel["name"], f"{rel['basis']}{tag}", company=rel.get("company") or "")
    for company in section.get("surname_companies") or []:
        add("company", company["name"], f"trägt den Nachnamen, Sitz {company['city']}", register_id=company["id"])
    return out[:14]


# --- Diagramme ---------------------------------------------------------------------------------------------------
def chart_specs(cand: dict) -> list[dict]:
    specs = []
    stakes = [h for h in cand["holdings"] if h["active"] and h["share"] is not None][:8]
    if stakes:
        specs.append({"key": "beteiligungen", "title": "Beteiligungen in Prozent", "type": "balken",
                      "labels": [h["company"][:40] for h in stakes],
                      "series": [{"name": "Anteil", "values": [h["share"] for h in stakes]}], "unit": "%"})
    years = sorted({y for p in cand["positions"] for y in (_year(p["since"]), _year(p["until"])) if y})
    if years:
        now = dt.date.today().year
        start = max(min(years), now - 14)
        labels = list(range(start, now + 1))
        counts = []
        for year in labels:
            counts.append(sum(1 for p in cand["positions"] if (_year(p["since"]) or 0) <= year
                              and (not p["until"] or (_year(p["until"]) or 9999) >= year)))
        if any(counts):
            specs.append({"key": "funktionen", "title": "Funktionen im Handelsregister je Jahr", "type": "saeulen",
                          "labels": [str(y) for y in labels], "series": [{"name": "Funktionen", "values": counts}],
                          "unit": ""})
    levels: dict[str, int] = {}
    for item in cand["facts"] + cand["relations"] + cand["mentions"] + cand["press"] + cand["images"]:
        level = item.get("confidence")
        if level:
            levels[level] = levels.get(level, 0) + 1
    levels["amtlich"] = levels.get("amtlich", 0) + len(cand["positions"]) + len(cand["holdings"])
    ordered = [(CONFIDENCE[k], levels[k]) for k in ("amtlich", "selbst", "presse", "wikidata", "hinweis") if levels.get(k)]
    if len(ordered) >= 2:
        specs.append({"key": "sicherheit", "title": "Belege nach Sicherheitsstufe", "type": "anteile",
                      "labels": [k for k, _ in ordered], "series": [{"name": "Belege", "values": [v for _, v in ordered]}],
                      "unit": ""})
    cand["confidence_counts"] = {k: levels.get(k, 0) for k in CONFIDENCE}
    return specs


def render_charts(specs: list[dict]) -> list[dict]:
    out = []
    for raw in specs:
        try:
            spec = chart_service.normalize(raw["title"], raw["type"], raw["labels"], raw["series"], raw.get("unit", ""))
            scene = chart_service.layout(spec)
        except chart_service.ChartError as exc:
            log.warning("Diagramm %s: %s", raw.get("key"), exc)
            continue
        out.append({"key": raw["key"], "spec": spec, "svg": chart_service.to_svg(scene, spec["title"]),
                    "table": chart_service.table_rows(spec)})
    return out


def finalize(cand: dict) -> None:
    for img in cand["images"]:
        img.pop("_probe", None)  # Rohdaten für die Rückwärtssuche gehören nicht in den Bericht
    cand["charts"] = render_charts(chart_specs(cand))
    cand["relations"].sort(key=lambda r: (r["relation"] not in FAMILY, -CONF_RANK[r["confidence"]],
                                          r["relation"] == "geschäftlich verbunden"))
    cand["timeline"] = sorted([t for t in cand["timeline"] if t["start"]], key=lambda t: t["start"])[:16]
    if not cand["family"]["status"]:
        cand["family"] = {"status": "", "quote": "", "source": None, "confidence": "",
                          "note": "Keine öffentliche Quelle nennt den Familienstand ausdrücklich. Ægis leitet ihn nicht "
                                  "aus Indizien ab (z. B. gleicher Nachname)."}


# --- Ablauf ---------------------------------------------------------------------------------------------------
def image_section(image: dict | None, location: dict | None) -> dict | None:
    if not image:
        return None
    out = {k: image.get(k) for k in ("name", "thumb", "taken", "camera", "gps", "software") if image.get(k)}
    if image.get("gps") and location:
        out["distance_km"] = maps.km(image["gps"], location)
    return out


async def investigate(core, case: dict, report: Report, http: OsintHttp, options: dict, mark: Callable[[str], None],
                      publish: Publish, probe: bytes | None = None,
                      scout_progress: Callable[[dict], None] | None = None) -> None:
    name, mode = case["target"], options.get("mode") or "beides"
    location = options.get("location") or None
    image = options.get("image") or None
    image_gps = (image or {}).get("gps") or None
    key = core.get(register.KEY_SETTING)
    place_hint = " ".join(str(options.get("city") or "").split())[:120]
    place_missing = False
    if not location and place_hint and http.enabled("osm"):
        # Ort als Text (Chat, Telegram, KI-Team): per OpenStreetMap zum Standort mit passendem Umkreis
        try:
            found_places = await maps.places(http, place_hint, 1)
        except SourceError as exc:
            report.error("osm", str(exc))
            found_places = []
        if found_places:
            spot = found_places[0]
            location = {**{k: spot.get(k, "") for k in ("label", "name", "county", "state", "country")},
                        "lat": spot["lat"], "lon": spot["lon"], "from_text": place_hint,
                        "radius_km": float(max(10, min(spot.get("extent_km") or 10, 100)))}
        else:
            place_missing = True
    sites = known_sites(options)
    section: dict[str, Any] = {
        "query": name, "mode": mode, "mode_label": MODES.get(mode, mode), "phase": "schnell", "location": location,
        "image": image_section(image, location), "candidates": [], "considered": 0, "unassigned_press": [],
        "public_namesakes": [], "surname_companies": [], "omitted": [{"title": t, "text": x} for t, x in OMITTED],
        "register": bool(key) and http.enabled("openregister"), "confidence_labels": CONFIDENCE,
        "place_hint": place_hint, "known_sites": sites,
    }
    if place_missing:
        report.add("info", "Standort", f"Ort „{place_hint}“ nicht gefunden",
                   "Der angegebene Ort ließ sich auf der Karte nicht finden – die Zuordnung läuft ohne Entfernung.",
                   "Ort mit Postleitzahl oder Landkreis angeben.")
    for site in sites:
        if site["blocked"]:
            report.add("info", "Websites", f"{site['host']} nicht abgerufen",
                       "Soziale Netzwerke und Personensuchmaschinen ruft Ægis bei Personen grundsätzlich nicht ab.",
                       "Eine Firmen-, Vereins- oder Behördenseite angeben, auf der die Person genannt wird.")
    report.sections["person"] = section
    report.root = report.node("p:1", name, "person", "Geprüfte Person")

    raw: list[dict] = []
    cache: dict[str, dict | None] = {}
    crawled: dict[str, dict] = {}
    hint = " ".join(str(options.get("company") or "").split())[:160]
    section["company_hint"] = hint
    section["searched"] = {"queries": [], "companies": None, "imprint": None}
    if not section["register"]:
        report.add("info", "Handelsregister", "Handelsregister nicht eingerichtet",
                   "Ohne OpenRegister-Schlüssel lassen sich Funktionen und Beteiligungen nicht nachweisen – die Prüfung "
                   "stützt sich dann nur auf Impressen, Wikidata, Presse und Sanktionslisten.",
                   "Administrator: Einstellungen → OSINT → OpenRegister-Schlüssel hinterlegen.")
    else:
        try:
            raw, url, tried = await find_people(http, key, name)
            section["searched"]["queries"] = tried
            section["search_source"] = report.cite("openregister", f"Personensuche Handelsregister „{tried[0]}“"
                                                   + (f" (auch: {', '.join(tried[1:])})" if len(tried) > 1 else ""), url)
        except SourceError as exc:
            report.error("openregister", str(exc))
        # Zweiter Weg: über die Firma – die angegebene, oder (wenn die Personensuche nichts fand) Firmen mit dem Nachnamen
        if hint or not any(person_match(name, r["name"]) >= MIN_NAME for r in raw):
            extra, info = await via_companies(http, key, report, name, hint, location, cache)
            section["searched"]["companies"] = info
            merge_found(raw, extra)
    # Vierter Weg zuerst, weil am verlässlichsten: Websites, die der Auftraggeber kennt
    if sites:
        extra, info = await via_known_sites(http, report, name, sites, crawled,
                                            any(person_match(name, r["name"]) >= MIN_NAME for r in raw))
        section["searched"]["known"] = info
        merge_found(raw, extra)
    # Dritter Weg: nicht eingetragene Unternehmen (Einzelunternehmen, Freiberufler) über das Impressum ihrer Website
    if not any(person_match(name, r["name"]) >= MIN_NAME for r in raw):
        extra, info = await via_imprint(core, http, report, name, location, hint, crawled)
        section["searched"]["imprint"] = info
        merge_found(raw, extra)
    mark("register")

    places: dict[str, dict] = {}
    plausible = [r for r in raw if person_match(name, r["name"]) >= MIN_NAME]
    section["considered"] = len(plausible)
    if (location or image_gps) and http.enabled("osm"):
        cities = []
        for item in sorted(plausible, key=lambda r: -person_match(name, r["name"])):
            if item["city"] and names.key(item["city"]) not in cities:
                cities.append(names.key(item["city"]))
                if len(cities) >= 8:
                    break
        lookup = {names.key(r["city"]): r["city"] for r in plausible if r["city"]}
        for city_key in cities:
            try:
                geo = await maps.locate(http, lookup[city_key], (location or {}).get("country_name") or "Deutschland")
            except SourceError as exc:
                report.error("osm", str(exc))
                break
            if geo:
                places[city_key] = geo
    mark("location")
    if image:
        mark("image")

    ranked = rank(plausible, name, location, places, image_gps, str(options.get("birth_year") or ""))
    chosen = ranked[:MAX_CANDIDATES]
    many = len(chosen) > 1
    candidates = [new_candidate(i + 1, item) for i, item in enumerate(chosen)]
    section["candidates"] = candidates
    scan_known_sites(report, candidates, sites, crawled)
    section["alternatives"] = [{k: r[k] for k in ("name", "city", "birth_year", "match", "distance_km")}
                               for r in ranked[MAX_CANDIDATES:MAX_CANDIDATES + 6]]
    if not candidates:
        done = section["searched"]
        steps = []
        if done["queries"]:
            steps.append("Personensuche im Handelsregister mit " + ", ".join(f"„{q}“" for q in done["queries"]))
        if done["companies"] is not None:
            checked = done["companies"]["checked"]
            steps.append((f"Registerauszug der angegebenen Firma „{hint}“" if hint else "Firmen mit dem Nachnamen")
                         + (": " + ", ".join(c["name"] for c in checked[:4]) if checked else " – keine gefunden"))
        if done["imprint"] is not None and done["imprint"]["searched"]:
            hosts = done["imprint"]["hosts"]
            steps.append("Impressen im Netz" + (": " + ", ".join(h["host"] for h in hosts[:3]) if hosts else
                                                " – keine passende Seite"))
        elif done["imprint"] is not None:
            steps.append("Impressen im Netz nicht durchsucht (Websuche ist nicht eingerichtet)")
        report.add("info", "Handelsregister", "Keine Person dieses Namens gefunden",
                   f"Für „{name}“ gibt es weder eine Geschäftsführung, Prokura oder Beteiligung im Register noch ein "
                   f"Impressum, das die Person nennt. Geprüft: {'; '.join(steps)}. Das ist bei Privatpersonen und "
                   "Angestellten normal.",
                   "Schreibweise prüfen (Doppelnamen, Umlaute) – oder die Firma der Person mit angeben: Dann liest Ægis "
                   "deren Registerauszug und findet die Person dort." if not hint else
                   "Schreibweise von Name und Firma prüfen oder die Registernummer der Firma mit angeben "
                   "(z. B. „Muster GmbH HRB 12345“).",
                   section.get("search_source"))
    if many and not location and not image_gps:
        report.add("info", "Zuordnung", f"{len(ranked)} Personen dieses Namens im Handelsregister",
                   "Ohne Standort und Bild lässt sich nicht sagen, welche gemeint ist. Ægis legt deshalb die "
                   f"{len(candidates)} wahrscheinlichsten Kandidaten als eigene Akten vor.",
                   "Ungefähren Wohn- oder Arbeitsort angeben – dann ordnet Ægis über die Entfernung zu.",
                   section.get("search_source"))

    async def profile(cand: dict) -> None:
        data = {"positions": [], "holdings": [], "city": "", "birth_year": ""}
        cite = None
        if UUID_RE.match(cand["id"]) and section["register"]:
            try:
                data = await fetch_person(http, key, cand["id"])
                cite = report.cite("openregister", f"Registerauskunft Person {cand['name']} ({cand['city'] or 'ohne Ort'})",
                                   f"{register.API}/person/{quote(cand['id'])}")
            except SourceError as exc:
                report.error("openregister", str(exc))
        via = cand.get("via") or {}
        if cite is None and via.get("kind") == "firma":
            cite = report.cite("openregister", f"Registerauszug {via['company']}",
                               f"{register.API}/company/{quote(via['company_id'])}")
        cand["positions"], cand["holdings"] = data["positions"], data["holdings"]
        apply_seed(report, cand)
        if cite is not None:
            apply_register(report, cand, {**data, "positions": cand["positions"], "holdings": cand["holdings"]}, cite)

    await asyncio.gather(*(profile(c) for c in candidates))
    mark("profiles")
    for cand in candidates:
        screen(core, report, cand, many)
    if not candidates:
        hits = sanctions.screen(core, name, "person", str(options.get("birth_year") or "") or None)
        section["name_sanctions"] = [{k: h.get(k) for k in ("name", "list_label", "ref", "score")} for h in hits[:5]]
        if hits:
            report.add("hoch", "Sanktionen", "Möglicher Treffer in einer Sanktionsliste",
                       "; ".join(f"{h['name']} ({h['list_label']} {h['ref']})" for h in hits[:3]),
                       "Identität manuell prüfen.")
            report.forced_risk = "hoch"
    mark("sanctions")

    if http.enabled("wikidata"):
        try:
            people = await wikidata_people(http, name)
            section["public_namesakes"] = apply_wikidata(report, candidates, people)
        except SourceError as exc:
            report.error("wikidata", str(exc))
    if http.enabled("news"):
        try:
            info = await press(http, report, name, candidates, many)
            section["unassigned_press"] = info["unassigned"]
            section["press_total"] = info["total"]
        except SourceError as exc:
            report.error("news", str(exc))
        if candidates:
            section["local_press"] = await regional_press(core, http, report, name, candidates, location, False)
        evaluate_press(report, candidates, many)
    mark("public")
    _summary(report, section)
    for cand in candidates:
        finalize(cand)
    section["leads"] = leads(section)

    if mode == "schnell":
        return
    if mode == "beides":
        await publish()

    section["phase"] = "tief"
    if section["register"]:
        for cand in candidates:
            await companies(http, key, report, cand, cache, many)
    mark("companies")
    if http.enabled("web"):
        for cand in candidates:
            await websites(core, http, report, cand, crawled, many, skip={x["host"] for x in sites})
    mark("websites")
    if section["register"] and candidates:
        section["surname_companies"] = await surname_companies(http, key, report, candidates, location, cache, crawled)
    mark("surname")
    hosts = {consistency.site(c.get("website") or "") for cand in candidates for c in cand["companies"]} - {""}
    for cand in candidates[:2]:
        await web_mentions(core, http, report, cand, hosts)
    if http.enabled("news") and candidates:
        deep_press = await regional_press(core, http, report, name, candidates, location, True)
        section["local_press"] = {**deep_press, "found": sum(1 for c in candidates for a in c["press"] if a.get("regional"))}
        evaluate_press(report, candidates, many)
    mark("websearch")
    await run_scout(core, http, report, section, options, candidates, sites, scout_progress)
    mark("scout")
    own = {consistency.site(c.get("website") or "") for cand in candidates for c in cand["companies"]}
    own |= {b["host"] for cand in candidates for b in cand.get("businesses") or []}
    budget = [max(0, min(core.get_int("osint_reverse_max", 6), 8))]
    for cand in candidates:
        await personimages.investigate(core, http, report, cand, own - {""}, budget, many)
    mark("images")
    if probe and section["image"] is not None:
        described = await describe_image(core, probe)
        if described:
            section["image"]["vision"] = described
    for cand in candidates:
        if cand["mentions"]:
            fact(cand, "Erwähnungen auf Websites", len(cand["mentions"]), "selbst", cand["mentions"][0]["source"])
        relatives = [r for r in cand["relations"] if r["relation"] in FAMILY and r["confidence"] != "hinweis"]
        if relatives:
            report.add("info", f"Kandidat {cand['n']}" if many else "Person",
                       "Ausdrücklich genannte Angehörige", "; ".join(
                           f"{r['name']} ({r['relation']}, {r['basis']})" for r in relatives[:4]),
                       "Wörtlich so in der Quelle – bitte im Zusammenhang lesen.", [r["source"] for r in relatives[:3]
                                                                                   if r["source"]])
        finalize(cand)
    section["leads"] = leads(section)
    _summary(report, section)
    mark("check")


async def run_scout(core, http: OsintHttp, report: Report, section: dict, options: dict, candidates: list[dict],
                    sites: list[dict], progress: Callable[[dict], None] | None) -> None:
    """KI-Ermittler: eigener Suchplan, Teil-Agenten, Suchradius – auch wenn das Register niemanden kennt (Beamte,
    Angestellte, Ehrenamtliche stehen dort nicht)."""
    if not core.get_bool("osint_scout"):
        return
    location = section.get("location") or None
    companies = []
    for cand in candidates[:2]:
        for item in cand["companies"][:4]:
            if item["name"] not in companies:
                companies.append(item["name"])
        for business in cand.get("businesses") or []:
            if business.get("name") and business["name"] not in companies:
                companies.append(business["name"])
    own = {consistency.site(c.get("website") or "") for cand in candidates for c in cand["companies"]}
    own |= {b["host"] for cand in candidates for b in cand.get("businesses") or []}
    known = []
    for cand in candidates[:2]:
        known += [f"{p['role']} bei {p['company']}" for p in cand["positions"][:4]]
        known += [f"Erwähnt auf {m['host']}" for m in cand["mentions"][:3]]
    subject = {"kind": "person", "name": section["query"], "location": location,
               "city": section.get("place_hint") or (location or {}).get("name") or "",
               "role": " ".join(str(options.get("role") or "").split())[:160],
               "employer": section.get("company_hint") or "", "companies": companies[:6],
               "own_hosts": sorted(own - {""}), "known_hosts": [x["host"] for x in sites if not x["blocked"]],
               "known": known}
    try:
        result = await scout.investigate(core, http, report, subject, progress)
    except Exception:  # noqa: BLE001 – Zugabe, darf die Prüfung nie verhindern
        log.exception("KI-Ermittler fehlgeschlagen")
        return
    if not result:
        return
    # Eindeutiger Kandidat (oder Standort angegeben): belegte Fundstellen mit Bezug wandern in seine Akte
    if candidates and (len(candidates) == 1 or location):
        cand = candidates[0]
        for item in result["facts"]:
            if item["relation"] == "unklar" or item["host"] == "openalex.org" \
                    or any(m["url"] == item["url"] for m in cand["mentions"]):
                continue
            level = "selbst" if any(item["host"] == h or item["host"].endswith("." + h) for h in own if h) else "hinweis"
            cand["mentions"].append({"url": item["url"], "page": item["title"][:120], "host": item["host"],
                                     "company": "", "snippet": item["quote"], "source": item["source"],
                                     "confidence": level, "confidence_label": CONFIDENCE[level], "via": "ki-ermittler"})


def _summary(report: Report, section: dict) -> None:
    """Eckdaten und Graph des besten Kandidaten im Kopf des Berichts."""
    report.facts = []
    candidates = section["candidates"]
    report.fact("Kandidaten", f"{len(candidates)} von {section['considered']} gleichnamigen Einträgen"
                if section["considered"] else "keine im Handelsregister", section.get("search_source"))
    if section.get("location"):
        loc = section["location"]
        report.fact("Angegebener Standort", f"{loc.get('name') or loc.get('label')} (Umkreis {loc.get('radius_km', 10):g} km)")
    if not candidates:
        return
    best = candidates[0]
    report.fact("Beste Übereinstimmung", f"{best['name']}, {best['city'] or 'ohne Ort'} – {best['match']} %")
    via = best.get("via") or {}
    if via.get("kind") == "firma":
        report.fact("Gefunden über", f"Registerauszug {via['company']} ({via['role']})")
    elif via.get("kind") == "impressum":
        report.fact("Gefunden über", f"Impressum von {via['host']}")
    elif via.get("kind") == "website":
        report.fact("Gefunden über", f"Angegebene Website {via['host']}")
    for f in best["facts"][:6]:
        report.fact(f["label"], f["value"], f["source"])
    report.nodes = {n["id"]: {"id": n["id"], "label": n["label"], "kind": n["kind"], "detail": n["detail"]}
                    for n in best["graph"]["nodes"]}
    report.edges = list(best["graph"]["edges"])
    report.root = best["graph"]["root"]


def candidate_markdown(case: dict, cand: dict, sources: list[dict]) -> str:
    """Eine Kandidaten-Akte als Markdown – für die Recherche-Akte und den Chat."""
    by_n = {s["n"]: s for s in sources}

    def ref(n):
        return f" [{n}]({by_n[n]['url']})" if n in by_n else ""

    imprint = (cand.get("via") or {}).get("kind") == "impressum"
    lines = [f"## {cand['name']} – Kandidat {cand['n']}", "",
             f"**Übereinstimmung:** {cand['match']} % · **{'Geschäftssitz laut Impressum' if imprint else 'Wohnort laut Register'}:** "
             f"{cand['city'] or '–'} · **Jahrgang:** {cand['birth_year'] or '–'}", "", "*" + "; ".join(cand["reasons"]) + "*", ""]
    if cand.get("businesses"):
        lines += ["### Unternehmen laut Impressum", ""]
        lines += [f"- **{b['name']}** ({b['host']})" + (f", {b['postal_code']} {b['city']}".rstrip() if b["city"] else "")
                  + (f", {b['register']}" if b["register"] else " – nicht im Handelsregister") + ref(b.get("source"))
                  for b in cand["businesses"]]
        lines.append("")
    if cand["positions"]:
        lines += ["### Funktionen (Handelsregister)", ""]
        lines += [f"- {p['role']} bei **{p['company']}**" + (f" seit {p['since']}" if p["since"] and p["active"] else "")
                  + (f" ({p['since'][:4]}–{p['until'][:4]})" if not p["active"] else "") for p in cand["positions"][:12]]
        lines.append("")
    if cand["holdings"]:
        lines += ["### Beteiligungen (Handelsregister)", ""]
        lines += [f"- {h['relation']} **{h['company']}**" + (f" – {h['share']:g} %" if h["share"] is not None else "")
                  for h in cand["holdings"][:12]]
        lines.append("")
    if cand["relations"]:
        lines += ["### Verbindungen", ""]
        lines += [f"- {r['name']} – {r['relation']} ({r['confidence_label']}): {r['basis']}{ref(r['source'])}"
                  + (f"\n  > {r['quote']}" if r.get("quote") else "") for r in cand["relations"][:12]]
        lines.append("")
    fam = cand["family"]
    lines += ["### Familienstand", "", (f"{fam['status']} – „{fam['quote']}“{ref(fam['source'])}" if fam.get("status")
                                         else fam.get("note") or "Nicht öffentlich belegt."), ""]
    if cand["mentions"]:
        lines += ["### Erwähnungen", ""] + [f"- {m['host']} ({m['page']}): {m['snippet'][:200]}{ref(m['source'])}"
                                           for m in cand["mentions"][:8]] + [""]
    if cand["press"]:
        lines += ["### Presse", ""] + [f"- {a['date']} · {a['domain']}: {a['title']}{ref(a['source'])}"
                                       for a in cand["press"][:8]] + [""]
    lines += personimages.markdown(cand, ref)
    lines += ["### Sanktionslisten", "", "Möglicher Treffer: " + "; ".join(
        f"{h['name']} ({h['list_label']} {h['ref']})" for h in cand["sanctions"]) if cand["sanctions"] else
        "Kein Treffer.", ""]
    lines.append(f"Vollständige Akte: /#/recherche/{case['id']}?kandidat={cand['n']}")
    return "\n".join(lines)
