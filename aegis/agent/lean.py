"""Schlanker Chat für lokale Modelle (Lokal-Modus).

Lokale Modelle lesen den ganzen Prompt bei jeder Antwort neu ein – auf einem Laptop oft nur einige hundert Token je
Sekunde, auf einem Pi noch weniger. Jedes Token im Prompt kostet also spürbar Zeit, und Reasoning-Modelle wie Qwen 3
denken vor jeder Antwort erst einmal nach, auch bei einem „Hallo“. Darum bekommt das lokale Modell nur, was die
Nachricht wirklich braucht:

- ``classify``: Kurze Nachrichten (Gruß, Dank, „Wie geht's?“) beantwortet es ohne Werkzeuge, mit einer kurzen
  Anweisung und ohne Denkphase – ein einziger, kleiner Modellaufruf.
- ``wants_thinking``: Nachdenken nur bei Fragen, die es brauchen (Einstellung ``local_think``: auto/aus/an).
- ``pick_tools``: Werkzeuge nach Thema der Nachricht. Alles andere steht als kurzer Katalog im Werkzeug
  ``werkzeuge_laden`` – das Modell lädt einen Bereich nach, wenn es ihn braucht (siehe ``LOAD_TOOL``).
- ``prefetch_knowledge``: Das Datenbank-Routing wählt die passenden Wissensdatenbanken ohne Sprachmodell; Ægis sucht
  darin vorab und gibt dem Modell die besten Stellen mit Quellenmarke mit. Der Umweg „Modell ruft search_knowledge
  auf, wartet, liest alles noch einmal ein“ entfällt.
"""
from __future__ import annotations

import re
from typing import TYPE_CHECKING, Any

from .tools import Tool, ToolContext, _obj

if TYPE_CHECKING:  # pragma: no cover
    from ..core import Core

# --- Art der Nachricht ----------------------------------------------------------------------------------------
_SMALLTALK = set("""
hallo hi hey heyho moin moinsen servus hallöchen huhu grüß gott grüezi guten gute morgen tag abend nabend mittag
nacht tschüss tschüs ciao bye adieu bis später dann bald gleich morgen
danke dankeschön vielen herzlichen dank merci thx thanks super toll klasse prima perfekt top cool nice spitze gut sehr
wunderbar schön prächtig okay ok okidoki alles klar passt läuft genau ja jo jep nein nö gerne bitte
wie gehts geht's geht es dir euch ihnen so und bei was machst du na lieber liebe ægis aegis
""".split())
_CONFIRM = {"ja", "jo", "jep", "nein", "nö", "ok", "okay", "okidoki", "gerne", "passt", "klar", "genau", "bitte",
            "mach", "los"}
_WORD = re.compile(r"[a-zäöüßæ']+")
MAX_SMALLTALK_WORDS = 8


def classify(text: str, history: list[dict], channel: str = "web", attachments: bool = False) -> str:
    """„kurz“ für Gruß, Dank und Plauderei ohne Auftrag – sonst „normal“."""
    clean = (text or "").strip().lower().replace("’", "'")
    if not clean or attachments or channel == "auftrag" or len(clean) > 80:
        return "normal"
    words = [w.strip("'") for w in _WORD.findall(clean)]
    words = [w.replace("'", "") if w not in _SMALLTALK else w for w in words if w]
    if not words or len(words) > MAX_SMALLTALK_WORDS or re.search(r"\d", clean):
        return "normal"
    if any(w not in _SMALLTALK for w in words):
        return "normal"
    last_answer = next((m.get("content") or "" for m in reversed(history) if m["role"] == "assistant"), "")
    if "?" in last_answer[-400:] and _CONFIRM & set(words):  # „Ja“ auf eine Rückfrage ist eine Zustimmung
        return "normal"
    return "kurz"


_HARD = re.compile(
    r"\b(warum|wieso|weshalb|begründ\w*|analysier\w*|analyse|vergleich\w*|bewert\w*|abwäg\w*|überleg\w*|"
    r"denk\w* (?:gründlich|genau|nach)|schritt für schritt|strategie\w*|konzept\w*|beweis\w*|herleit\w*|"
    r"berechne\w*|logik|rätsel\w*|optimier\w*|vor- und nachteile|pro und contra|plane?\b|planung)", re.I)


def wants_thinking(core: "Core", text: str, kind: str) -> bool | None:
    """Soll das lokale Modell vor der Antwort nachdenken? None = Modell entscheidet selbst (Einstellung „an“ heißt
    True). Modelle ohne Denkmodus ignorieren das Feld."""
    setting = (core.get("local_think") or "auto").strip().lower()
    if setting == "aus" or kind == "kurz":
        return False
    if setting == "an":
        return True
    return bool(len(text or "") > 600 or _HARD.search(text or ""))


def short_prompt(core: "Core", user: dict, channel: str, template: str | None = None) -> str:
    """Anweisung für kurze Nachrichten – rund 120 statt über 1.000 Token. Vorlage änderbar unter Einstellungen →
    Systemprompt (runner.PROMPT_VARIANTS["kurz"])."""
    from .runner import prompt_head

    lines = [prompt_head(core, user, channel, "kurz", template=template)]
    if channel == "telegram":
        lines.append("Kanal: Telegram.")
    memories = core.db.q("SELECT text FROM memories WHERE user_id = ? ORDER BY id DESC LIMIT 6", (user["id"],))
    if memories:
        lines.append(f"Was du über {user['name']} weißt: " + "; ".join(m["text"] for m in reversed(memories)))
    return "\n".join(lines)


# --- Werkzeuge nach Bedarf --------------------------------------------------------------------------------------
CATEGORIES = {  # kurz halten: der Katalog steht in jeder Anfrage
    "Aufgaben": "To-dos, Kollegen",
    "Büro": "Rechnen, Fristen, Dateien, Diagramme, Tabellen, Termine",
    "Wissen": "Dokumente ablegen, Datenbanken verwalten",
    "Gedächtnis": "Merken, Notizen, Erinnerungen, Wissensnetz, alte Gespräche, Überall-Suche",
    "Persönlich": "Mein Tag, Mitteilungen, Profil, Seitenleiste, Geschenkideen, Grüße, Adventskalender",
    "Automatisierung": "Geplante Aufträge",
    "OSINT": "Firmen, Domains, Personen prüfen, Tiefenrecherche",
    "WhatsApp": "Kontakte, Chats, Entwürfe",
    "E-Mails": "Mails vom Rechner, Rechnungen, Aufgaben aus Mails, Antworten vorformulieren",
    "Aufnahmen": "Plaud-Rekorder: Mitschriften von Gesprächen, Besprechungen, Aufgaben daraus, geordnet nach Themen",
    "Desktop": "Mac/PC bedienen: Bildschirmfoto, Programme öffnen, tippen, klicken (nur mit Erlaubnis)",
    "Server": "Server-Skills: hinterlegte Befehle auf gespeicherten Servern ausführen",
    "Konnektoren": "Gmail, Slack, Notion, GitHub, Home Assistant, Webhooks, eigene APIs",
    "Geld": "Ægis-Wallets und Konto: Kontostand, Zahlungen (mit Geldsperre), Notaus",
    "Kommunikation": "Telegram, E-Mail senden",
    "Web": "Internetsuche",
    "Lokale KI": "Modelle, KI-Modus",
    "Feintuning": "Modelle trainieren",
    "Verwaltung": "Einstellungen, Benutzer, Skills, Protokoll",
    "KI-Radar": "KI-Neuigkeiten",
    "Befinden": "Stimmung",
    "Skills": "Anleitungen",
    "System": "Systemstatus, Vorlesen, Verbrauch & Kosten",
    "Programmieren": "Dateien schreiben, Code ausführen, Projekte",
    "KI-Team": "KI-Mitarbeiter, Aufträge, Akten",
}
TRIGGERS = {
    "Aufgaben": r"aufgabe|to-?do|erledig|zuweis|kolleg",
    "Büro": r"datei|pdf|word|excel|csv|brief|tabelle|diagramm|termin|kalender|mail|rechne|prozent|summe|frist|"
            r"dokument|erstell|präsentation",
    "Wissen": r"wissensdatenbank|datenbank|ablegen|abspeichern|verknüpf",
    "Gedächtnis": r"merk|notiz|notier|vergiss|erinner|wissensnetz|weißt du noch|was weißt du (?:über|von)|wer (?:ist|war)|früher\w* gespräch|überall|wo (?:steht|stand|war|hatten)|"
                  r"find\w* alles",
    "Persönlich": r"mein tag|was steht (?:heute )?an|profil|mitteilung|benachrichtig|telegram|push|"
                  r"gespräch\w* (?:lösch|umbenenn|archivier)|seitenleiste|linke\w* (?:spalte|leiste)|navigation|startseite|widget|"
                  r"dashboard|weihnacht|advent|türchen|geschenk|schenken|\bgr(?:u|ü)(?:ß|ss)|gratulier|glückw",
    "Automatisierung": r"jeden|täglich|wöchentlich|monatlich|auftrag|aufträge|später|morgen früh|erinner",
    "OSINT": r"recherch|osint|firma|firmen|lieferant|domain|website|impressum|personenprüf|person (?:über)?prüf|"
             r"prüf\w* (?:die |den |das )?(?:person|ip)|\bakte|handelsregister|tiefen|stundenlang|deep ?research|"
             r"durchforst|sanktion",
    "WhatsApp": r"whatsapp|kontakt|nachricht|schreib\w* (?:mir |an )|entwurf|chat mit",
    "Aufnahmen": r"plaud|aufnahme|aufgenommen|mitschrift|mitschnitt|rekorder|transkript|besprechung|meeting|protokoll\w* (?:vom|von der|zum) |"
                 r"besprochen|gespräch vom|telefonat|gesprächsnotiz|diktier|gedankendiagramm|mind-?map|gedanken (?:sortier|ordne)",
    "E-Mails": r"e-?mails?\b|\bmails?\b|postfach|posteingang|rechnung|mahnung|apple mail|outlook|thunderbird|"
               r"\bbezahlt\b|überweis|vorformulier|(?:be)?antwort\w* (?:\w+ ){0,3}(?:auf|an)\b|zurückschreib|weiterleit",
    "Kommunikation": r"telegram|e-?mail|schick\w* .* an|sende",
    "Desktop": r"bildschirm|screenshot|desktop|auf (?:meinem|dem|meinen) (?:mac|pc|rechner|computer|laptop)|"
               r"\b(?:vom|am|beim) (?:mac|pc)\b|programm\w* (?:öffn|start|schließ|beend|lauf)|öffne\w* |starte\w* |"
               r"\bklick|tipp\w* .*\bein\b|tastenkombination|welche programme|fenster|zugriff",
    "Web": r"internet|\bweb|online|google|aktuell|nachrichten|preis",
    "Konnektoren": r"konnektor|gmail|slack|discord|notion|github|todoist|trello|home ?assistant|licht|kalender|termin|"
                   r"airtable|hubspot|shopify|stripe|zapier|\bmake\b|n8n|webhook|\bapi\b|posteingang",
    "Geld": r"wallet|konto|kontostand|guthaben|zahl|bezahl|überweis|krypto|usdc|\beth\b|ether|bunq|geld|notaus|ausgab",
    "Server": r"server|\bssh\b|befehl|kommando|konsole|terminal|deploy|neustart|neu starten|restart|backup|dienst|"
              r"systemctl|docker|\blog(?:s|datei)?\b",
    "Lokale KI": r"lokal|modell|ollama|herunterlad|download|tempo|offline|ki-rechner|koppel|verteil|windows-pc",
    "Feintuning": r"feintun|fein-tun|arena|blindtest|modelltest|werkzeug-?test|modelle? testen|finetun|fine-?tun|trainier|training|lora|dora|datensatz|umbenenn|benenn\w* .*\bum\b|scrap|vorlage|hugging ?face|datens(ä|ae)tze?\b",
    "Verwaltung": r"einstellung|prompt|grundanweisung|konto|benutzer|nutzer|schlüssel|skill|werkzeug|tool|protokoll|status|"
                  r"version|abgleich|"
                  r"update|aktualis|sicherheitsregel|überschreibung|ueberschreibung",
    "KI-Radar": r"radar|neue modelle|ankündigung",
    "Befinden": r"befinden|stimmung|wie geht es mir",
    "Skills": r"skill|anleitung",
    "System": r"system|vorles|kosten|gekostet|verbrauch|budget|token|ausgegeben|was kostet",
    "KI-Team": r"ki-?team|mitarbeiter|\bkai\b|\bvera\b|kolleg|\bakten?\b|abbrech|abschließ|mach\w* (?:jetzt )?fertig",
    "Programmieren": r"programmier|\bcode\b|\bhtml|webseite|\bapp\b|skript|script|python|javascript|projekt|localhost",
}
# Große Bereiche: Diese Werkzeuge kommen nur mit, wenn auch ihr eigenes Stichwort passt – sonst über werkzeuge_laden
NARROW = {
    "osint_person": r"person|herrn?\b|frau\b|geschäftsführer|inhaber|wer ist",
    "osint_domain": r"domain|website|webseite|internetseite|impressum|angriffsfläche|phishing|\w\.(?:de|com|eu|net|org)\b",
    "osint_ip": r"\bip\b|\d+\.\d+\.\d+\.\d+|server",
    "osint_sanctions": r"sanktion|embargo",
    "osint_file_metadata": r"metadaten|exif|foto|bild\b",
    "osint_clean_file": r"metadaten|bereinig|exif",
    "osint_report": r"bericht|pdf|report",
    "osint_dossiers": r"akte|dossier",
    "osint_dossier_read": r"akte|dossier",
    "osint_dossier_create": r"akte|dossier",
    "osint_dossier_add": r"akte|dossier",
    "osint_dossier_manage": r"akte|dossier",
    "osint_cases": r"recherchen|bisherig|verlauf|letzte\w* (?:prüfung|recherche)|liste",
    "osint_admin": r"einstellung|aufbewahr|osint-?rolle|wer darf",
    "deep_research": r"tiefen|stundenlang|stunden|deep|durchforst",
    "deep_research_status": r"tiefen|stundenlang|deep|durchforst",
    "deep_research_stop": r"tiefen|stundenlang|deep|durchforst",
    "deep_research_report": r"tiefen|stundenlang|deep|durchforst",
    "save_to_computer": r"ablegen|ordner|rechner|\bmac\b|auf (?:dem|meinem) computer|speicher\w* (?:auf|im|in)",
    "create_chart": r"diagramm|grafik|chart|schaubild|verlauf|visualis",
    "analyze_table": r"tabelle|excel|csv|auswert|summe",
    "create_calendar_event": r"termin|kalender|meeting|besprechung",
    "read_attachment": r"anhang|angehängt|datei",
    "whatsapp_manage_contact": r"alias|verknüpf|umbenenn|lösch|kontakt bearbeit",
    "whatsapp_auto": r"automatisch|auto-?abgleich",
    "whatsapp_chats": r"chats|importier|export",
    "whatsapp_sync": r"abgleich|sync|aktualisier|neue nachrichten",
}
CORE_KNOWLEDGE = ("search_knowledge", "read_document")  # Firmenwissen ist immer griffbereit, wenn es Datenbanken gibt
LOAD_NAME = "werkzeuge_laden"
# Kürzere Beschreibungen der Werkzeuge, die lokale Modelle fast immer bekommen (Handler nehmen dieselben Namen an)
SLIM = {
    "search_knowledge": {
        "name": "search_knowledge",
        "description": "Durchsucht das Firmenwissen und liefert Textstellen mit Quellennummern.",
        "parameters": _obj({"query": {"type": "string"},
                            "databases": {"type": "array", "items": {"type": "string"},
                                          "description": "Optional: nur diese Datenbanken"}}, ["query"])},
    "read_document": {
        "name": "read_document",
        "description": "Liest ein Dokument aus dem Firmenwissen seitenweise (z. B. zum Zusammenfassen).",
        "parameters": _obj({"document": {"type": "string", "description": "Dateiname oder Teil davon"},
                            "page_from": {"type": "integer"}, "page_to": {"type": "integer"}}, ["document"])},
}


def schema(tool: Tool) -> dict:
    return SLIM.get(tool.name) or tool.schema()


def triggered(text: str, history: str = "") -> set[str]:
    probe = f"{text}\n{history[-600:]}".lower()
    return {cat for cat, pattern in TRIGGERS.items() if re.search(pattern, probe)}


def lean_tools(tools: list[Tool], text: str, history: str = "", knowledge: bool = True) -> list[Tool]:
    """Die Werkzeuge der Bereiche, die zur Nachricht passen, plus Suche im Firmenwissen."""
    wanted = triggered(text, history)
    probe = f"{text}\n{history[-600:]}".lower()

    def fits(tool: Tool) -> bool:
        return tool.name not in NARROW or bool(re.search(NARROW[tool.name], probe))

    return [t for t in tools if (t.category in wanted and fits(t)) or (knowledge and t.name in CORE_KNOWLEDGE)]


def load_tool(available: list[Tool], loaded: list[Tool], skills: list[dict] | None = None) -> Tool | None:
    """Das Werkzeug ``werkzeuge_laden`` mit einem Katalog der Bereiche, die noch nicht geladen sind."""
    notes = dict(CATEGORIES)
    if skills:
        notes["Skills"] = "Anleitungen für " + ", ".join(s["slug"] for s in skills[:16])
    have = {t.name for t in loaded}
    missing: dict[str, int] = {}
    for tool in available:
        if tool.name not in have:
            missing[tool.category] = missing.get(tool.category, 0) + 1
    if not missing:
        return None
    order = [c for c in CATEGORIES if c in missing] + sorted(c for c in missing if c not in CATEGORIES)
    catalog = "; ".join(f"{c} ({notes[c]})" if c in notes else c for c in order)
    return Tool(LOAD_NAME, "Werkzeuge laden",
                f"Lädt Werkzeuge nach, die dir für die Bitte fehlen. Bereiche: {catalog}.",
                _obj({"bereiche": {"type": "array", "items": {"type": "string", "enum": order}}}, ["bereiche"]),
                _load_handler, "Werkzeuge")


async def _load_handler(ctx: ToolContext, bereiche: Any = None, **_: Any) -> dict:
    wanted = [bereiche] if isinstance(bereiche, str) else list(bereiche or [])
    known = {c.lower(): c for c in CATEGORIES}
    picked = [known.get(str(b).strip().lower(), str(b).strip()) for b in wanted if str(b).strip()]
    if not picked:
        return {"fehler": "Welcher Bereich? Gib mindestens einen Bereich aus der Liste an."}
    ctx.load_requests.extend(c for c in picked if c not in ctx.load_requests)
    return {"geladen": picked, "hinweis": "Die Werkzeuge stehen ab jetzt bereit. Rufe direkt das passende auf."}


def skill_hit(text: str, skills: list[dict]) -> bool:
    """Passt die Bitte zu einem Skill (z. B. „E-Mail“, „Protokoll“, „Präsentation“)? Dann gleich mitladen."""
    words = set(_WORD.findall((text or "").lower().replace("ä", "ae").replace("ö", "oe").replace("ü", "ue")
                              .replace("-", "")))
    return any(s["slug"].lower() in words for s in skills or [])


def extend_tools(available: list[Tool], tools: list[Tool], categories: list[str]) -> tuple[list[Tool], list[str]]:
    """Fügt die Werkzeuge der angeforderten Bereiche hinzu. Liefert (Werkzeuge, neu geladene Bereiche)."""
    have = {t.name for t in tools}
    added = [t for t in available if t.category in categories and t.name not in have]
    return tools + added, sorted({t.category for t in added})


# --- Firmenwissen vorab -----------------------------------------------------------------------------------------
_QUESTION = re.compile(
    r"\?|^\s*(was|wie|wann|wo|woher|wohin|wer|wen|wem|wessen|welche\w*|warum|wieso|weshalb|gibt es|gilt|darf|dürfen|"
    r"muss|müssen|kann|können|soll|sollen|steht|laut|erklär\w*|nenn\w*|zeig\w*|such\w*|find\w*|fass\w*|beschreib\w*)\b"
    r"|\b(laut|gemäß|handbuch|richtlinie|vertrag|regel\w*|vorgabe\w*|prozess\w*|ablauf)\b", re.I)
_NOT_KNOWLEDGE = {"OSINT", "WhatsApp", "E-Mails", "Lokale KI", "Feintuning", "Verwaltung", "KI-Radar", "Befinden",
                  "Automatisierung", "Kommunikation", "Aufgaben"}
PREFETCH_HITS = 3
PREFETCH_CHARS = 700


def wants_knowledge(text: str) -> bool:
    """Fragt die Nachricht nach Firmenwissen? (Fragen ja, Aufträge an andere Bereiche nein)"""
    if not _QUESTION.search(text or ""):
        return False
    return not (triggered(text) & _NOT_KNOWLEDGE)


async def prefetch_knowledge(ctx: ToolContext, text: str) -> dict | None:
    """Sucht in den vom Routing gewählten Datenbanken und liefert {section, output, tokens} oder None."""
    from ..llm import estimate_tokens
    from .tools import search_knowledge

    if not ctx.kb_ids:
        return None
    output = await search_knowledge(ctx, query=text, max_results=PREFETCH_HITS)
    hits = output.get("treffer") or []
    if not hits:
        return None
    from .bausteine import block

    lines = [block(ctx.core, "vorab_wissen")]
    for hit in hits:
        body = " ".join(str(hit["text"]).split())
        if len(body) > PREFETCH_CHARS:
            body = body[:PREFETCH_CHARS].rsplit(" ", 1)[0] + " …"
        lines.append(f"[{hit['quelle']}] {hit['dokument']} ({hit['stelle']}, {hit['datenbank']}): {body}")
    section = "\n".join(lines)
    return {"section": section, "output": output, "tokens": estimate_tokens(section)}


def think_flag(model: str, want: bool | None, core=None) -> bool | None:
    """Das Feld ``think`` nur für Modelle schicken, die denken können (bekannte ohne Denkmodus: weglassen). Mit
    ``core`` gilt das auch für eigene Exemplare und feingetunte Modelle (über das Basismodell im Register)."""
    from ..localai import catalog

    spec = catalog.BY_TAG.get(model or "")
    if spec is None and core is not None:
        from ..localai.models import spec as registry_spec

        spec = registry_spec(core, model or "")
    if spec is not None and not spec.thinking:
        return None
    return want


def forced_categories(core: "Core", conversation_id: str, route: Any) -> set[str]:
    """Bereiche, die das Gespräch selbst verlangt: Recherche-Akte → OSINT, WhatsApp-Kontakt → WhatsApp."""
    row = core.db.one("SELECT dossier_id, social_contact_id FROM conversations WHERE id = ?", (conversation_id,)) or {}
    out = set()
    if row.get("dossier_id"):
        out.add("OSINT")
    if row.get("social_contact_id") or any(f.get("contact_id") for f in (getattr(route, "focus", None) or [])):
        out.add("WhatsApp")
    return out
