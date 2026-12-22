"""Trainingsbeispiele bauen: aus Wissensdatenbanken, eingefügtem Text (z. B. Sicherheitsrichtlinien) und Charakterzügen.

Ein Beispiel ist ein Paar aus Frage und Antwort (Chat-Format). Ægis erzeugt sie auf zwei Wegen:

- **Mit einem Lehrer-Modell** (lokal über Ollama oder ein Cloud-Modell): Es liest jeden Abschnitt und schreibt
  abwechslungsreiche Fragen mit Antworten, die sich streng an den Text halten – plus Grenzfälle, bei denen das
  Modell sagen soll, dass die Richtlinie dazu nichts sagt.
- **Ohne KI** (Regeln): Überschriften und Regel-Sätze („… müssen …“, „… ist verboten“) werden zu Fragen. Das geht
  offline und mit sensiblen Daten, ergibt aber weniger und gleichförmigere Beispiele.

Der Nutzer prüft alles danach in der Oberfläche; nur freigegebene Beispiele gehen ins Training.
"""
from __future__ import annotations

import csv
import io
import json
import random
import re
import unicodedata
from typing import Any, Awaitable, Callable

from ..llm.base import estimate_tokens

KINDS = {
    "richtlinien": {
        "label": "Richtlinien & Regeln",
        "icon": "shield",
        "hint": "Sicherheitsrichtlinien, Arbeitsanweisungen, Compliance – das Modell antwortet nach Ihren Regeln.",
        "system": "Du bist der Sicherheitsassistent von {firma}. Du beantwortest Fragen genau nach den internen "
                  "Richtlinien, nennst die passende Regel und sagst offen, wenn eine Richtlinie etwas nicht regelt.",
    },
    "charakter": {
        "label": "Charakter & Tonfall",
        "icon": "spark",
        "hint": "Persönlichkeit, Haltung und Sprache – z. B. ein knapper, freundlicher Assistent mit Humor.",
        "system": "Du bist {name}.",
    },
    "wissen": {
        "label": "Firmenwissen",
        "icon": "book",
        "hint": "Produkte, Abläufe, Ansprechpartner – Fragen und Antworten aus Ihren Wissensdatenbanken.",
        "system": "Du bist der Assistent von {firma} und beantwortest Fragen zu Produkten und Abläufen der Firma.",
    },
    "schreibstil": {
        "label": "Mein Schreibstil",
        "icon": "chat",
        "hint": "Aus Ihren eigenen WhatsApp-Antworten: Das Modell schreibt wie Sie. Bleibt immer auf dem Gerät.",
        "system": "Du antwortest im persönlichen Schreibstil von {name}: gleiche Länge, gleicher Ton, gleiche Emojis.",
    },
    "frei": {
        "label": "Eigener Datensatz",
        "icon": "edit",
        "hint": "Sie schreiben oder importieren die Beispiele selbst (JSONL im Chat-Format).",
        "system": "",
    },
}

MAX_PASSAGES = 400
PASSAGE_CHARS = 1400
_HEADING = re.compile(r"^\s*(?:#{1,6}\s+|§\s*\d+[a-z]?\s+|\d+(?:\.\d+)*\.?\s+)(.{3,90})$")
_RULE = re.compile(r"\b(muss|müssen|darf|dürfen|soll|sollen|ist (?:verboten|untersagt|erlaubt|Pflicht)|"
                   r"sind (?:verboten|untersagt|erlaubt|zu)|nie|niemals|immer|verpflichtet|unzulässig|zulässig|"
                   r"spätestens|mindestens|höchstens)\b", re.I)
_SENT = re.compile(r"(?<=[.!?])\s+(?=[A-ZÄÖÜ0-9„\"])")
_STOP = {"Der", "Die", "Das", "Ein", "Eine", "Alle", "Jeder", "Jede", "Jedes", "Wir", "Sie", "Es", "Bei", "Für", "Im",
         "In", "Am", "An", "Auf", "Nach", "Vor", "Ohne", "Mit", "Zum", "Zur", "Wenn", "Falls", "Auch", "Nur", "Bitte",
         "Mitarbeitende", "Mitarbeiter", "Beschäftigte"}


class DatasetError(Exception):
    pass


# --- Abschnitte sammeln ------------------------------------------------------------------------------
def split_text(text: str, source: str) -> list[dict]:
    """Text in Abschnitte mit Überschrift zerlegen (Markdown, nummerierte Gliederung, §)."""
    passages: list[dict] = []
    heading, buf = "", []

    def flush() -> None:
        body = "\n".join(buf).strip()
        if len(body) >= 40:
            for start in range(0, len(body), PASSAGE_CHARS):
                passages.append({"heading": heading, "text": body[start:start + PASSAGE_CHARS], "source": source})
        buf.clear()

    for line in (text or "").splitlines():
        match = _HEADING.match(line)
        if match and len(line.strip()) <= 100 and not line.strip().endswith((".", ",", ";")):
            flush()
            heading = match.group(1).strip(" :#")
            continue
        buf.append(line)
    flush()
    return passages


def kb_passages(core: Any, user: dict, kb_ids: list[str], doc_ids: list[int] | None = None) -> list[dict]:
    """Abschnitte aus Wissensdatenbanken (nur fertig eingelesene Dokumente, Rechte wie in der Oberfläche)."""
    out: list[dict] = []
    for kb_id in kb_ids:
        kb = core.kb.require(kb_id, user)
        for doc in core.kb.documents(kb_id):
            if doc.get("status") != "indexiert" or (doc_ids and doc["id"] not in doc_ids):
                continue
            chunks = core.kb.chunks(kb_id, doc["id"])
            text = "\n".join(c["text"] for c in chunks)
            for passage in split_text(text, f"{kb['name']} › {doc['filename']}"):
                out.append(passage)
                if len(out) >= MAX_PASSAGES:
                    return out
    return out


# --- Ohne KI: Regeln ------------------------------------------------------------------------------
def _subject(sentence: str) -> str:
    words = re.findall(r"[A-ZÄÖÜ][\wäöüß\-]{2,}", sentence)
    words = [w for w in words if w not in _STOP]
    return words[0] if words else ""


def rule_examples(passage: dict, system_hint: str = "") -> list[dict]:
    """Einfache, aber verlässliche Beispiele ohne Sprachmodell."""
    text = re.sub(r"\s+", " ", passage["text"]).strip()
    heading = passage.get("heading") or ""
    sentences = [s.strip() for s in _SENT.split(text) if 25 <= len(s.strip()) <= 400]
    rules = [s for s in sentences if _RULE.search(s)]
    examples: list[dict] = []
    ref = f" (Abschnitt „{heading}“)" if heading else ""
    if heading and (rules or sentences):
        body = " ".join((rules or sentences)[:5])
        examples.append({"prompt": f"Was regelt unsere Richtlinie zum Thema {heading}?",
                         "response": f"Zum Thema {heading} gilt: {body}", "source": passage["source"]})
    for sentence in rules[:6]:
        subject = _subject(sentence)
        if not subject:
            continue
        question = random.Random(sentence).choice([
            f"Was gilt bei uns für {subject}?", f"Was muss ich bei {subject} beachten?",
            f"Gibt es eine Regel zu {subject}?", f"Wie ist {subject} bei uns geregelt?",
        ])
        examples.append({"prompt": question, "response": f"{sentence}{ref}", "source": passage["source"]})
    return examples


# --- Mit Lehrer-Modell -------------------------------------------------------------------------------
QA_PROMPT = """Du erstellst Trainingsdaten für ein internes KI-Modell.
Lies den Abschnitt und schreibe {n} unterschiedliche Fragen, wie Mitarbeitende sie im Alltag stellen würden, jeweils mit
der richtigen Antwort. Regeln:
- Antworten NUR mit dem, was im Abschnitt steht. Nichts erfinden. Konkrete Zahlen, Fristen und Zuständige übernehmen.
- Unterschiedliche Formulierungen: direkt, umgangssprachlich, als Situation („Mir ist gerade … passiert, was jetzt?“).
- Eine der Fragen soll etwas fragen, das der Abschnitt NICHT regelt; die Antwort sagt das ehrlich und verweist auf die
  zuständige Stelle, falls genannt.
- Deutsch, Antworten 1–5 Sätze, im Stil: {stil}
Antworte ausschließlich mit JSON: [{{"frage": "...", "antwort": "..."}}, ...]

Abschnitt{titel}:
<<<
{text}
>>>"""

CHAR_PROMPT = """Du erstellst Trainingsdaten, die einem KI-Modell einen Charakter beibringen.
Charakter:
{charakter}

Schreibe {n} kurze Gesprächsbeispiele zu ganz unterschiedlichen Anlässen ({themen}). Der Nutzer schreibt eine
Nachricht, der Charakter antwortet – genau in seinem Tonfall, mit seinen Eigenschaften, ohne seine Tabus zu brechen.
Antworte ausschließlich mit JSON: [{{"frage": "...", "antwort": "..."}}, ...]"""

CHAR_TOPICS = ["Begrüßung und Smalltalk", "eine fachliche Frage", "Kritik oder Beschwerde", "eine Bitte, die gegen die "
               "Tabus verstößt", "Stress oder schlechte Laune des Nutzers", "eine kreative Aufgabe",
               "eine Rückfrage, weil etwas unklar ist", "ein Lob", "eine Frage zur Firma", "Feierabend und Wochenende"]


def parse_pairs(text: str) -> list[dict]:
    """JSON-Liste aus einer Modellantwort holen – auch mit ```json-Zaun oder Text drumherum."""
    text = (text or "").strip()
    match = re.search(r"\[.*\]", text, re.S)
    if not match:
        return []
    try:
        data = json.loads(match.group(0))
    except ValueError:
        return []
    out = []
    for item in data if isinstance(data, list) else []:
        if not isinstance(item, dict):
            continue
        q = str(item.get("frage") or item.get("question") or item.get("prompt") or "").strip()
        a = str(item.get("antwort") or item.get("answer") or item.get("response") or item.get("completion") or "").strip()
        if 3 <= len(q) <= 1500 and 2 <= len(a) <= 4000:
            out.append({"prompt": q, "response": a})
    return out


def character_text(traits: dict) -> str:
    lines = [f"Name: {traits.get('name') or 'Ægis'}"]
    if traits.get("beschreibung"):
        lines.append(f"Beschreibung: {traits['beschreibung']}")
    if traits.get("eigenschaften"):
        lines.append("Eigenschaften: " + ", ".join(traits["eigenschaften"]))
    if traits.get("tonfall"):
        lines.append(f"Tonfall: {traits['tonfall']}")
    if traits.get("tabus"):
        lines.append("Tabus (tut der Charakter nie): " + ", ".join(traits["tabus"]))
    return "\n".join(lines)


def system_prompt(kind: str, company: str, traits: dict | None = None) -> str:
    template = KINDS.get(kind, KINDS["frei"])["system"]
    traits = traits or {}
    text = template.format(firma=company or "der Firma", name=traits.get("name") or "Ægis")
    if kind == "charakter":
        extra = character_text(traits).split("\n", 1)[1:] if traits else []
        text = (text + " " + " ".join(extra).replace("\n", " ")).strip()
    return text


Teacher = Callable[[list[dict]], Awaitable[str]]


async def build(passages: list[dict], kind: str, per_passage: int, style: str, teacher: Teacher | None,
                traits: dict | None = None, target: int = 60,
                progress: Callable[[int, int, int], Awaitable[None]] | None = None) -> list[dict]:
    """Beispiele erzeugen. ``teacher`` = None → nur Regeln. ``progress(fertig, gesamt, beispiele)``."""
    examples: list[dict] = []
    if kind == "charakter":
        traits = traits or {}
        for ex in traits.get("beispiele") or []:
            if ex.get("frage") and ex.get("antwort"):
                examples.append({"prompt": ex["frage"], "response": ex["antwort"], "source": "Eigenes Beispiel",
                                 "origin": "manuell"})
        if teacher is None:
            if progress:
                await progress(1, 1, len(examples))
            return examples
        rounds = max(1, -(-max(target - len(examples), 1) // 8))
        for i in range(rounds):
            topics = ", ".join(random.Random(i).sample(CHAR_TOPICS, 4))
            prompt = CHAR_PROMPT.format(charakter=character_text(traits), n=8, themen=topics)
            for pair in parse_pairs(await teacher([{"role": "user", "content": prompt}])):
                examples.append({**pair, "source": "Charakter", "origin": "generiert"})
            if progress:
                await progress(i + 1, rounds, len(examples))
        return examples

    total = len(passages)
    for i, passage in enumerate(passages):
        if teacher is None:
            examples.extend({**ex, "origin": "regel"} for ex in rule_examples(passage))
        else:
            title = f" „{passage['heading']}“" if passage.get("heading") else ""
            prompt = QA_PROMPT.format(n=per_passage, stil=style or "sachlich, freundlich, klar", titel=title,
                                      text=passage["text"])
            pairs = parse_pairs(await teacher([{"role": "user", "content": prompt}]))
            if not pairs:  # Lehrer hat kein JSON geliefert → wenigstens die Regel-Beispiele
                pairs = [{"prompt": e["prompt"], "response": e["response"]} for e in rule_examples(passage)]
            examples.extend({**p, "source": passage["source"] + (f" › {passage['heading']}" if passage.get("heading")
                                                                  else ""), "origin": "generiert"} for p in pairs)
        if progress:
            await progress(i + 1, total, len(examples))
    return examples


# --- Export ----------------------------------------------------------------------------------------
def to_chat(example: dict, system: str, merge_system: bool = False, marks: bool = False) -> dict:
    """Ein Beispiel im Chat-Format von mlx-lm. Gemma kennt keine System-Rolle → vor die Frage setzen.

    Werkzeug-Abläufe (``extra`` mit ``steps``) werden zu einem vollständigen Verlauf im OpenAI-/Hugging-Face-Format:
    Frage → Werkzeugaufruf(e) → Ergebnis(se) → Antwort, dazu ``tools`` mit den Werkzeug-Beschreibungen. Die
    Chat-Vorlage des Basismodells macht daraus genau die Schreibweise, die Ollama später wieder erkennt."""
    flow = parse_extra(example.get("extra"))
    if flow:
        return _flow_chat(example, flow, system, merge_system, marks)
    messages = []
    prompt = example["prompt"]
    if system and merge_system:
        prompt = f"{system}\n\n{prompt}"
    elif system:
        messages.append({"role": "system", "content": system})
    messages += [{"role": "user", "content": prompt}, {"role": "assistant", "content": example["response"]}]
    return {"messages": messages}


# --- Werkzeug-Abläufe (Tool Calling) ------------------------------------------------------------------------
def parse_extra(value: Any) -> dict | None:
    """``ft_examples.extra`` lesen: ``{"system": "Heute ist …", "tools": [Schema …], "steps": [...]}`` oder nichts."""
    if not value:
        return None
    if isinstance(value, str):
        try:
            value = json.loads(value)
        except ValueError:
            return None
    if not isinstance(value, dict) or not isinstance(value.get("steps"), list):
        return None
    if not value["steps"] and not value.get("tools"):
        return None  # ohne Schritte und ohne Werkzeuge ist es ein gewöhnliches Beispiel
    return value


def extra_dict(value: Any) -> dict:
    if isinstance(value, dict):
        return value
    if isinstance(value, str) and value:
        try:
            parsed = json.loads(value)
        except ValueError:
            return {}
        return parsed if isinstance(parsed, dict) else {}
    return {}


def extra_image(value: Any) -> dict | None:
    """Bild eines Beispiels (``extra.image``): gezeichnete Beschreibung oder eigenes Foto – sonst ``None``."""
    image = extra_dict(value).get("image")
    return image if isinstance(image, dict) and (image.get("art") or image.get("data")) else None


def extra_click(value: Any) -> dict | None:
    """Click example (roadmap T16): ``{"box", "name", "grund"}`` of the target on the drawn screen, otherwise ``None``."""
    click = extra_dict(value).get("klick") if value and "klick" in value else None
    return click if isinstance(click, dict) else None


def picture_key(example: dict) -> str:
    """The same short instruction on another screen is another example."""
    return "\x00" + str(example.get("extra")) if extra_click(example.get("extra")) else ""


def plain_tokens(example: dict, system: str = "") -> int:
    from .klicks import image_tokens

    picture = extra_image(example.get("extra")) if extra_click(example.get("extra")) else None
    return estimate_tokens(system) + estimate_tokens(example["prompt"]) + estimate_tokens(example["response"]) + 12 \
        + (image_tokens(picture) if picture else 0)


def keeps_extra(value: Any) -> bool:
    """Ob ``extra`` gespeichert wird: Werkzeug-Ablauf, Bild oder abgelehnte Antwort aus dem Chat-Feedback."""
    return parse_extra(value) is not None or extra_image(value) is not None or bool(rejected_answer(value))


def rejected_answer(value: Any) -> str:
    """Chat feedback (nightly list T1): the answer the user turned down for this example – a ready DPO pair."""
    text = extra_dict(value).get("abgelehnt")
    return text.strip() if isinstance(text, str) else ""


def clean_steps(steps: Any, open_end: bool = False) -> list[dict]:
    """Bearbeitete Schritte eines Werkzeug-Ablaufs prüfen: Aufrufe mit Namen und Angaben als Objekt, Ergebnisse mit
    Werkzeugnamen, Zwischenfragen und -antworten als Text. Wirft ``DatasetError`` mit verständlicher Meldung.
    ``open_end``: Der Ablauf endet mit einem Aufruf ohne Ergebnis (``endet_mit_aufruf``, z. B. aus xLAM)."""
    if not isinstance(steps, list):
        raise DatasetError("Die Schritte müssen eine Liste sein.")
    out: list[dict] = []
    pending: list[str] = []  # Aufrufe, deren Ergebnis noch fehlt
    for n, step in enumerate(steps, 1):
        if not isinstance(step, dict):
            raise DatasetError(f"Schritt {n} ist kein Objekt.")
        if pending and step.get("role") != "tool":
            raise DatasetError(f"Schritt {n}: Erst muss das Ergebnis von {pending[0]} folgen.")
        role = step.get("role")
        if role == "assistant" and step.get("calls"):
            calls = []
            for call in step["calls"]:
                if not isinstance(call, dict) or not str(call.get("name") or "").strip():
                    raise DatasetError(f"Schritt {n}: Jeder Aufruf braucht den Namen des Werkzeugs.")
                args = call.get("arguments") or {}
                if isinstance(args, str):
                    try:
                        args = json.loads(args or "{}")
                    except ValueError as exc:
                        raise DatasetError(f"Schritt {n}: Die Angaben sind kein gültiges JSON ({exc}).") from None
                if not isinstance(args, dict):
                    raise DatasetError(f"Schritt {n}: Die Angaben müssen ein JSON-Objekt sein.")
                calls.append({"name": str(call["name"]).strip(), "arguments": args})
                pending.append(calls[-1]["name"])
            out.append({"role": "assistant", "content": str(step.get("content") or ""), "calls": calls})
        elif role == "tool":
            content = step.get("content")
            if isinstance(content, str):
                try:
                    parsed = json.loads(content)
                    content = parsed if isinstance(parsed, (dict, list)) else content
                except ValueError:
                    pass
            name = str(step.get("name") or "").strip() or (pending[0] if pending else "")
            if not pending:
                raise DatasetError(f"Schritt {n}: Ein Ergebnis braucht vorher einen Aufruf des Werkzeugs.")
            if name != pending[0]:
                raise DatasetError(f"Schritt {n}: Das Ergebnis gehört zu {name}, erwartet wird {pending[0]}.")
            pending.pop(0)
            out.append({"role": "tool", "name": name, "content": content})
        elif role in ("user", "assistant"):
            text = str(step.get("content") or "").strip()
            if not text:
                raise DatasetError(f"Schritt {n}: Der Text darf nicht leer sein.")
            item = {"role": role, "content": text}
            for flag in MARKS:  # vorgegeben: kommt von Ægis selbst (z. B. Ergebnis des Desktop-Zugriffs), nicht lernen
                if step.get(flag):
                    item[flag] = True
            out.append(item)
        else:
            raise DatasetError(f"Schritt {n}: unbekannte Rolle „{role}“.")
    if pending and not (open_end and out and out[-1].get("calls")):
        raise DatasetError(f"Zum Aufruf von {pending[0]} fehlt das Ergebnis.")
    return out


def is_flow(example: dict) -> bool:
    return parse_extra(example.get("extra")) is not None


def call_id(n: int) -> str:
    """Kennung eines Werkzeugaufrufs: genau 9 Zeichen aus Buchstaben und Ziffern – Mistral verlangt das, andere
    Modelle ignorieren sie."""
    return f"call{n:05d}"


# Markierungen an Zwischen-Nachrichten eines Ablaufs: „vorgegeben“ = schreibt Ægis selbst ins Gespräch (etwa das
# Ergebnis eines Desktop-Zugriffs) – das Modell sieht sie, lernt sie aber nicht als eigene Antwort; „bild“ = zu dieser
# Nachricht gehört das Bild des Beispiels (Export für bildfähige Modelle)
MARKS = ("vorgegeben", "bild")


def _flow_chat(example: dict, flow: dict, system: str, merge_system: bool, marks: bool = False) -> dict:
    sys_text = "\n\n".join(t for t in (system, str(flow.get("system") or "").strip()) if t)
    messages: list[dict] = []
    prompt = example["prompt"]
    if sys_text and merge_system:
        prompt = f"{sys_text}\n\n{prompt}"
    elif sys_text:
        messages.append({"role": "system", "content": sys_text})
    messages.append({"role": "user", "content": prompt})
    counter = 0
    open_calls: list[tuple[str, str]] = []  # (Name, Kennung) – Ergebnisse gehören zum passenden Aufruf
    for step in flow["steps"]:
        role = step.get("role")
        if role == "assistant" and step.get("calls"):
            calls = []
            for call in step["calls"]:
                counter += 1
                ident = call_id(counter)
                open_calls.append((call["name"], ident))
                calls.append({"id": ident, "type": "function",
                              "function": {"name": call["name"], "arguments": call.get("arguments") or {}}})
            messages.append({"role": "assistant", "content": str(step.get("content") or ""), "tool_calls": calls})
        elif role == "tool":
            name = step.get("name", "")
            match = next((c for c in open_calls if c[0] == name), open_calls[0] if open_calls else (name, call_id(0)))
            if match in open_calls:
                open_calls.remove(match)
            content = step.get("content")
            if not isinstance(content, str):
                content = json.dumps(content, ensure_ascii=False, default=str)  # wie der Runner von Ægis
            messages.append({"role": "tool", "tool_call_id": match[1], "name": name, "content": content})
        elif role in ("user", "assistant"):
            message = {"role": role, "content": str(step.get("content") or "")}
            if marks:
                message.update({f"_{flag}": True for flag in MARKS if step.get(flag)})
            messages.append(message)
    if not flow.get("endet_mit_aufruf"):  # sonst ist der letzte Aufruf selbst die Antwort, die das Modell lernt
        messages.append({"role": "assistant", "content": example["response"]})
    out: dict = {"messages": messages}
    tools = [t for t in flow.get("tools") or [] if isinstance(t, dict) and t.get("name")]
    if tools:
        out["tools"] = [{"type": "function", "function": t} for t in tools]
    return out


def flow_from_messages(messages: list, tools: Any = None) -> dict | None:
    """Umkehrung von ``to_chat``: einen Verlauf mit ``tool_calls`` und ``role: tool`` (OpenAI-/Hugging-Face-Format)
    als Beispiel mit ``extra`` übernehmen. Gibt ``None`` zurück, wenn der Verlauf keine Werkzeuge enthält oder nicht
    mit einer Antwort des Modells in Textform endet."""
    msgs = [m for m in messages if isinstance(m, dict)]
    offered = isinstance(tools, list) and bool(tools)  # Werkzeuge angeboten, aber keins nötig: lehrt Zurückhaltung
    if not offered and not any(m.get("tool_calls") or m.get("role") in ("tool", "ipython") for m in msgs):
        return None
    system = "\n\n".join(str(m.get("content") or "").strip() for m in msgs if m.get("role") == "system").strip()
    body = [m for m in msgs if m.get("role") != "system"]
    while body and not (body[-1].get("role") == "assistant" and not body[-1].get("tool_calls")
                        and str(body[-1].get("content") or "").strip()):
        body.pop()  # endet mit einem Aufruf oder Ergebnis: bis zur letzten echten Antwort kürzen
    if len(body) < 2 or body[0].get("role") != "user" or not str(body[0].get("content") or "").strip():
        return None
    names: dict[str, str] = {}
    steps: list[dict] = []
    for m in body[1:-1]:
        role = m.get("role")
        if role == "assistant" and m.get("tool_calls"):
            calls = []
            for c in m["tool_calls"]:
                fn = c.get("function") if isinstance(c.get("function"), dict) else c
                args = fn.get("arguments", fn.get("parameters")) or {}
                if isinstance(args, str):
                    try:
                        args = json.loads(args or "{}")
                    except ValueError:
                        return None
                if not fn.get("name") or not isinstance(args, dict):
                    return None
                names[str(c.get("id") or "")] = fn["name"]
                calls.append({"name": fn["name"], "arguments": args})
            steps.append({"role": "assistant", "content": str(m.get("content") or ""), "calls": calls})
        elif role in ("tool", "ipython"):
            name = m.get("name") or names.get(str(m.get("tool_call_id") or ""), "")
            steps.append({"role": "tool", "name": name, "content": str(m.get("content") or "")})
        elif role in ("user", "assistant"):
            steps.append({"role": role, "content": str(m.get("content") or "")})
    schemas = []
    for t in tools if isinstance(tools, list) else []:
        fn = t.get("function") if isinstance(t, dict) and isinstance(t.get("function"), dict) else t
        if isinstance(fn, dict) and fn.get("name"):
            schemas.append({"name": fn["name"], "description": fn.get("description", ""),
                            "parameters": fn.get("parameters") or {"type": "object", "properties": {}}})
    extra: dict = {"tools": schemas, "steps": steps}
    if system:
        extra["system"] = system
    return {"prompt": str(body[0]["content"]), "response": str(body[-1]["content"]), "extra": extra}


def to_chats(example: dict, system: str, merge_system: bool = False, expand: bool = False) -> list[dict]:
    """Wie ``to_chat``, aber ein Werkzeug-Ablauf wird mit ``expand`` in eine Zeile je Antwort des Modells zerlegt.

    Grund: Mit „nur Antworten lernen“ (mask_prompt) zählt beim Training nur die *letzte* Nachricht. Ohne Zerlegen
    lernte das Modell also nur die Schlussantwort – nicht den Werkzeugaufruf selbst, um den es eigentlich geht."""
    chat = to_chat(example, system, merge_system, marks=True)
    given = [bool(m.get("_vorgegeben")) for m in chat["messages"]]
    messages = [unmark(m) for m in chat["messages"]]
    chat["messages"] = messages
    if not expand or not is_flow(example):
        return [chat]
    rows = []
    for i, message in enumerate(messages):
        if message["role"] == "assistant" and i > 0 and not given[i]:  # Vorgegebenes nie als Antwort lernen
            row = {"messages": messages[:i + 1]}
            if chat.get("tools"):
                row["tools"] = chat["tools"]
            rows.append(row)
    return rows


def unmark(message: dict) -> dict:
    return {k: v for k, v in message.items() if not k.startswith("_")}


def flow_tokens(example: dict, system: str = "") -> int:
    """Geschätzte Länge eines Beispiels samt Werkzeug-Beschreibungen und Zwischenschritten."""
    chat = to_chat(example, system)
    text = json.dumps(chat.get("tools") or [], ensure_ascii=False)
    for m in chat["messages"]:
        text += " " + str(m.get("content") or "")
        for call in m.get("tool_calls") or []:
            text += " " + json.dumps(call["function"], ensure_ascii=False)
    return estimate_tokens(text) + 8 * len(chat["messages"])


def flow_summary(example: dict) -> list[dict]:
    """Kurzfassung für die Oberfläche: welche Werkzeuge mit welchen Angaben, was zurückkam."""
    flow = parse_extra(example.get("extra"))
    if not flow:
        return []
    out = []
    for step in flow["steps"]:
        if step.get("role") == "assistant" and step.get("calls"):
            for call in step["calls"]:
                args = ", ".join(f"{k}: {json.dumps(v, ensure_ascii=False)}" for k, v in (call.get("arguments") or {}).items())
                out.append({"kind": "call", "name": call["name"], "text": args[:300]})
        elif step.get("role") == "tool":
            content = step.get("content")
            text = content if isinstance(content, str) else json.dumps(content, ensure_ascii=False, default=str)
            out.append({"kind": "result", "name": step.get("name", ""), "text": text[:300]})
        elif step.get("role") in ("user", "assistant"):
            out.append({"kind": "vorgegeben" if step.get("vorgegeben") else step["role"], "name": "",
                        "text": str(step.get("content") or "")[:300]})
    return out


def tool_names(example: dict) -> list[str]:
    flow = parse_extra(example.get("extra")) or {}
    return [c["name"] for s in flow.get("steps", []) if s.get("role") == "assistant" for c in s.get("calls") or []]


# --- Aufbereiten fürs Training -------------------------------------------------------------------------------
_TAGS = re.compile(r"</?(?:p|br|div|span|li|ul|ol|b|i|strong|em|h[1-6]|table|tr|td|th|a)(?:\s[^>]*)?/?>", re.I)
_INVISIBLE = re.compile("[\u200b-\u200f\u2028\u2029\u2060\ufeff\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")
_SENTENCE_END = re.compile(r"(?<=[.!?…:])\s+|\n+")
MIN_RESPONSE_TOKENS = 12


def clean_text(text: str) -> str:
    """Einheitliche Form: Zeilenenden, unsichtbare Zeichen, HTML-Reste (aus Web und Hugging Face), Leerraum."""
    import html
    text = str(text or "").replace("\r\n", "\n").replace("\r", "\n")
    if "&" in text and re.search(r"&(?:[a-z]+|#\d+);", text):
        text = html.unescape(text)
    if "<" in text and _TAGS.search(text):
        text = re.sub(r"<br\s*/?>|</p>|</li>|</h[1-6]>", "\n", text, flags=re.I)
        text = _TAGS.sub("", text)
    text = _INVISIBLE.sub("", unicodedata.normalize("NFC", text))
    text = re.sub(r"[ \t\u00a0]+", " ", text)
    text = re.sub(r" *\n *", "\n", text)
    return re.sub(r"\n{3,}", "\n\n", text).strip()


def _cut_tokens(text: str, tokens: int, keep_end: bool = False) -> str:
    """Text auf etwa ``tokens`` kürzen, an einer Satzgrenze. ``keep_end``: Anfang und Schluss behalten (z. B. langer
    Kontext mit der eigentlichen Frage am Ende)."""
    chars = max(40, int(tokens * 3.6))
    if len(text) <= chars:
        return text
    if keep_end:
        head, tail = text[:int(chars * 0.6)], text[-int(chars * 0.35):]
        head = head[:max(head.rfind("\n"), head.rfind(". ") + 1, len(head) // 2)].rstrip()
        cut = tail.find("\n")
        tail = tail[cut + 1:] if 0 <= cut < len(tail) // 2 else tail
        return f"{head}\n[…]\n{tail.lstrip()}"
    part = text[:chars]
    ends = [m.start() for m in _SENTENCE_END.finditer(part)]
    stop = max((e for e in ends if e >= chars * 0.5), default=0)
    return (part[:stop] if stop else part[:part.rfind(" ")] if " " in part else part).rstrip()


# Long context (roadmap T20)
SHORT_TOKENS = 2048      # what a training takes without looking at memory first
LONG_TOKENS = 16_384     # as far as a training goes on its own where the memory allows it; also what the local chat reads
MAX_TOKENS = 32_768      # by hand in the expert settings
MAX_CHARS = 120_000      # question or answer of one example


def wanted_length(examples: list[dict], system: str = "", cap: int = LONG_TOKENS) -> tuple[int, int]:
    """(tokens per example a training should allow, number of examples longer than ``SHORT_TOKENS``). One example in a
    hundred may still be cut: a few outliers must not make every step expensive."""
    tokens = sorted((flow_tokens(e, system) if is_flow(e) else plain_tokens(e, system) for e in examples), reverse=True)
    long = sum(n > SHORT_TOKENS for n in tokens)
    if not long:
        return SHORT_TOKENS, 0
    needed = tokens[len(tokens) // 100]
    # 6 % on top: the count is an estimate, and the answer must not lose its end
    return max(SHORT_TOKENS, min(cap, -(-int(needed * 1.06) // 256) * 256)), long


def prepare(examples: list[dict], system: str = "", max_tokens: int = 2048) -> tuple[list[dict], dict]:
    """Beispiele so aufbereiten, dass jedes in ein Training passt – egal ob aus Hugging Face, dem Web, einem Import
    oder der KI: einheitlich säubern, Leeres und Doppeltes entfernen und zu lange Beispiele kürzen, statt sie das
    Modell abschneiden zu lassen (dann fehlt das Ende der Antwort – oder die Grafikkarte läuft über).

    Gibt die aufbereiteten Beispiele und einen Bericht zurück; die Eingabe bleibt unverändert."""
    out: list[dict] = []
    seen: set[str] = set()
    report = {"before": len(examples), "after": 0, "cleaned": 0, "empty": 0, "duplicates": 0, "shortened": 0,
              "too_long": 0, "max_tokens": 0, "limit": int(max_tokens)}
    base = estimate_tokens(system) + 12
    for example in examples:
        prompt, response = clean_text(example["prompt"]), clean_text(example["response"])
        if prompt != example["prompt"] or response != example["response"]:
            report["cleaned"] += 1
        if not prompt or not re.search(r"\w", response):
            report["empty"] += 1
            continue
        if is_flow(example):  # Werkzeug-Ablauf: nie kürzen (ein halber Aufruf lehrt Falsches) – passt er nicht, raus
            key = _key(prompt) + "\x00" + _key(response) + "\x00" + str(example.get("extra"))
            if key in seen:
                report["duplicates"] += 1
                continue
            seen.add(key)
            total = flow_tokens({**example, "prompt": prompt, "response": response}, system)
            if total > max_tokens:
                report["too_long"] += 1
                continue
            report["max_tokens"] = max(report["max_tokens"], total)
            out.append({**example, "prompt": prompt, "response": response})
            continue
        key = _key(prompt) + "\x00" + _key(response) + picture_key(example)
        if key in seen:
            report["duplicates"] += 1
            continue
        seen.add(key)
        if extra_click(example.get("extra")):  # one line of JSON – never cut
            total = plain_tokens({**example, "prompt": prompt, "response": response}, system)
            if total > max_tokens:
                report["too_long"] += 1
                continue
            report["max_tokens"] = max(report["max_tokens"], total)
            out.append({**example, "prompt": prompt, "response": response})
            continue
        total = base + estimate_tokens(prompt) + estimate_tokens(response)
        if total > max_tokens:
            budget = max_tokens - base
            if estimate_tokens(prompt) > budget * 0.6:
                prompt = _cut_tokens(prompt, int(budget * 0.6), keep_end=True)
            room = budget - estimate_tokens(prompt)
            if room < MIN_RESPONSE_TOKENS:
                report["too_long"] += 1
                continue
            cut = _cut_tokens(response, room)
            response, was_cut = cut, cut != response
            if was_cut and estimate_tokens(response) < MIN_RESPONSE_TOKENS:
                report["too_long"] += 1
                continue
            report["shortened"] += 1
            total = base + estimate_tokens(prompt) + estimate_tokens(response)
        report["max_tokens"] = max(report["max_tokens"], total)
        out.append({**example, "prompt": prompt, "response": response})
    report["after"] = len(out)
    return out, report


def prepare_summary(report: dict) -> str:
    """Kurzer Satz für Plan und Oberfläche – leer, wenn nichts zu tun war."""
    def say(n: int, one: str, many: str) -> str:
        return f"{n} {one if n == 1 else many}"

    parts = []
    if report.get("shortened"):
        parts.append(say(report["shortened"], "langes Beispiel gekürzt", "lange Beispiele gekürzt"))
    if report.get("duplicates"):
        parts.append(say(report["duplicates"], "doppeltes entfernt", "doppelte entfernt"))
    if report.get("empty"):
        parts.append(say(report["empty"], "leeres entfernt", "leere entfernt"))
    if report.get("too_long"):
        parts.append(say(report["too_long"], "zu langes ausgelassen", "zu lange ausgelassen"))
    if report.get("cleaned") and not parts:
        parts.append(f"{report['cleaned']} Beispiele gesäubert (Leerzeichen, HTML-Reste)")
    return ", ".join(parts)


def valid_count(total: int, batch_size: int = 1) -> int:
    """~10 % zur Überprüfung – mindestens 2 und mindestens eine Batch (verlangt mlx-lm), höchstens 200."""
    return max(2, batch_size, min(200, round(total * 0.1)))


def split(examples: list[dict], seed: int = 7, batch_size: int = 1) -> tuple[list[dict], list[dict]]:
    """Prüf- und Trainingsbeispiele trennen – reproduzierbar."""
    items = list(examples)
    random.Random(seed).shuffle(items)
    n_valid = valid_count(len(items), batch_size)
    return items[n_valid:], items[:n_valid]


def stats(examples: list[dict], system: str) -> dict:
    tokens = [flow_tokens(e, system) if is_flow(e) else plain_tokens(e, system) for e in examples]
    return {"count": len(examples), "tokens": sum(tokens), "avg_tokens": round(sum(tokens) / len(tokens)) if tokens
            else 0, "max_tokens": max(tokens, default=0)}


def parse_jsonl(text: str, options: dict | None = None) -> list[dict]:
    """Import: JSONL im Chat-Format ({"messages": [...]}) oder {"prompt","completion"} / {"frage","antwort"} – und
    seit 0.58 alle Formate, die ``hf_formate`` kennt (Hermes, xLAM, ToolACE, Glaive, Toucan, Recherche-Tags …)."""
    rows = []
    for n, line in enumerate((text or "").splitlines(), 1):
        line = line.strip()
        if not line:
            continue
        try:
            rows.append(json.loads(line))
        except ValueError as exc:
            raise DatasetError(f"Zeile {n} ist kein gültiges JSON.") from exc
    return parse_rows(rows, options)


def parse_rows(rows: list, options: dict | None = None) -> list[dict]:
    from . import hf_formate

    found = hf_formate.parse_rows([r for r in rows if isinstance(r, dict)], options)
    if found:
        return found
    out = []
    for row in rows:
        if isinstance(row, dict) and isinstance(row.get("messages"), list):
            flow = flow_from_messages(row["messages"], row.get("tools"))
            if flow:  # Werkzeug-Ablauf (OpenAI-/Hugging-Face-Format mit tool_calls) – auch der eigene Export
                out.append(flow)
                continue
            user = next((m.get("content") for m in row["messages"] if m.get("role") == "user"), "")
            answer = next((m.get("content") for m in reversed(row["messages"]) if m.get("role") == "assistant"), "")
            if user and answer:
                out.append({"prompt": user, "response": answer})
            continue
        pairs = parse_pairs(json.dumps([row]))
        out.extend(pairs)
    return out



# --- Import: JSONL, JSON, CSV, Markdown/Text ---------------------------------------------------------
_QA_LINE = re.compile(r"^\s*(?:\*\*)?(frage|f|q|question|antwort|a|answer)(?:\*\*)?\s*[:：]\s*(?:\*\*)?\s*(.*)$", re.I)


def parse_import(text: str, filename: str = "", options: dict | None = None) -> list[dict]:
    """Beispiele aus einer Datei: JSONL (Chat-Format, Werkzeug-Abläufe in allen üblichen Formaten oder Frage/Antwort),
    JSON-Liste, CSV/TSV (zwei Spalten oder Kopfzeile frage/antwort, prompt/completion …) oder Text mit „Frage:“/
    „Antwort:“ (auch Q:/A:, Markdown)."""
    text = (text or "").lstrip("\ufeff")
    name = filename.lower()
    stripped = text.strip()
    if not stripped:
        return []
    if name.endswith(".jsonl") or (stripped.startswith("{") and "\n{" in stripped):
        return parse_jsonl(text, options)
    if name.endswith(".json") or stripped.startswith("[") or stripped.startswith("{"):
        try:
            data = json.loads(stripped)
        except ValueError:
            pairs = parse_pairs(stripped)
            if pairs:
                return pairs
            raise DatasetError("Die JSON-Datei ließ sich nicht lesen.") from None
        if isinstance(data, dict):  # {"data": [...]} oder {"train": [...]}
            data = next((v for v in data.values() if isinstance(v, list)), [data])
        return parse_rows(data if isinstance(data, list) else [], options) or parse_pairs(stripped)
    if name.endswith((".csv", ".tsv")) or (not _QA_LINE.search(stripped.splitlines()[0]) and
                                          stripped.splitlines()[0].count(";") + stripped.splitlines()[0].count("\t")
                                          + stripped.splitlines()[0].count(",") >= 1 and not name.endswith((".md", ".txt"))):
        return parse_csv(text)
    return parse_qa_text(text)


def parse_csv(text: str) -> list[dict]:
    sample = text[:4000]
    try:
        dialect = csv.Sniffer().sniff(sample, delimiters=";,\t|")
    except csv.Error:
        dialect = csv.excel
        dialect.delimiter = ";" if sample.count(";") > sample.count(",") else ","
    rows = [r for r in csv.reader(io.StringIO(text), dialect) if any(c.strip() for c in r)]
    if not rows:
        return []
    head = [c.strip().lower() for c in rows[0]]
    q_names = ("frage", "question", "prompt", "input", "nutzer", "user", "f", "q")
    a_names = ("antwort", "answer", "response", "completion", "output", "assistant", "a")
    qi = next((i for i, c in enumerate(head) if c in q_names), None)
    ai = next((i for i, c in enumerate(head) if c in a_names), None)
    if qi is not None and ai is not None:
        rows = rows[1:]
    else:
        qi, ai = 0, 1
    out = []
    for row in rows:
        if len(row) > max(qi, ai):
            q, a = row[qi].strip(), row[ai].strip()
            if 3 <= len(q) <= MAX_CHARS and 2 <= len(a) <= MAX_CHARS:
                out.append({"prompt": q, "response": a})
    if not out:
        raise DatasetError("In der CSV-Datei wurden keine Paare aus Frage und Antwort gefunden (zwei Spalten).")
    return out


def parse_qa_text(text: str) -> list[dict]:
    out: list[dict] = []
    current: dict[str, list[str]] = {}
    field = ""

    def flush() -> None:
        q, a = " ".join(current.get("q", [])).strip(), "\n".join(current.get("a", [])).strip()
        if len(q) >= 3 and len(a) >= 2:
            out.append({"prompt": q, "response": a})
        current.clear()

    for line in text.splitlines():
        match = _QA_LINE.match(line)
        if match:
            kind = "q" if match.group(1).lower() in ("frage", "f", "q", "question") else "a"
            if kind == "q" and current.get("a"):
                flush()
            field = kind
            current.setdefault(kind, []).append(match.group(2).strip())
        elif re.match(r"^\s*#{2,6}\s+.+\?\s*$", line):  # Markdown: „## Wie …?“ und darunter die Antwort
            if current.get("a"):
                flush()
            field = "a"
            current["q"] = [line.strip(" #")]
        elif field and line.strip():
            current.setdefault(field, []).append(line.strip())
        elif not line.strip() and field == "a":
            current.setdefault("a", []).append("")
    flush()
    if not out:
        raise DatasetError("Keine Beispiele gefunden. Erwartet: Zeilen mit „Frage:“ und „Antwort:“, JSONL oder CSV.")
    return out


# --- Weitere Quellen: eigene Chats mit Ægis, eigener WhatsApp-Schreibstil -----------------------------
def chat_pairs(core: Any, user: dict, conversation_ids: list[str] | None = None, limit: int = 400) -> list[dict]:
    """Frage/Antwort-Paare aus den eigenen Gesprächen mit Ægis (nur eigene, nur Text, ohne Werkzeug-Ausgaben)."""
    params: list[Any] = [user["id"]]
    where = "c.user_id = ?"
    if conversation_ids:
        where += f" AND c.id IN ({','.join('?' * len(conversation_ids))})"
        params += list(conversation_ids)
    rows = core.db.q(f"SELECT m.conversation_id, m.role, m.content, c.title FROM messages m JOIN conversations c "
                     f"ON c.id = m.conversation_id WHERE {where} AND m.role IN ('user', 'assistant') "
                     f"ORDER BY m.conversation_id, m.id", tuple(params))
    out: list[dict] = []
    last: dict | None = None
    for row in rows:
        text = (row["content"] or "").strip()
        if row["role"] == "user":
            last = row if 3 <= len(text) <= 1500 else None
        elif last is not None and last["conversation_id"] == row["conversation_id"] and 2 <= len(text) <= 4000:
            out.append({"prompt": last["content"].strip(), "response": text, "source": f"Chat › {row['title']}"})
            last = None
            if len(out) >= limit:
                break
    return out


def whatsapp_pairs(core: Any, user: dict, contact_ids: list[str] | None = None, limit: int = 600,
                   gap: float = 6 * 3600) -> list[dict]:
    """Eigener Schreibstil: Nachricht(en) des Gegenübers → die eigene Antwort darauf (nur Einzelchats, nur Text).

    Mehrere Nachrichten am Stück werden zusammengefasst. Liegt zwischen Nachricht und Antwort mehr als ``gap``, ist es
    keine Antwort, sondern ein neues Gespräch – das Paar wird übersprungen."""
    params: list[Any] = [user["id"]]
    where = "c.user_id = ? AND c.kind = 'einzel'"
    if contact_ids:
        where += f" AND c.contact_id IN ({','.join('?' * len(contact_ids))})"
        params += list(contact_ids)
    rows = core.db.q(f"SELECT m.chat_id, m.ts, m.is_me, m.kind, m.text, m.transcript, c.title FROM social_messages m "
                     f"JOIN social_chats c ON c.id = m.chat_id WHERE {where} ORDER BY m.chat_id, m.ts, m.id",
                     tuple(params))
    out: list[dict] = []
    incoming: list[str] = []
    mine: list[str] = []
    chat, last_in, title = "", 0.0, ""

    def flush() -> None:
        if incoming and mine:
            q, a = "\n".join(incoming)[-1200:], "\n".join(mine)[:1500]
            if len(q) >= 2 and len(a) >= 2:
                out.append({"prompt": q, "response": a, "source": f"WhatsApp › {title}"})
        mine.clear()

    for row in rows:
        text = (row["text"] or row["transcript"] or "").strip()
        if row["chat_id"] != chat:
            flush()
            incoming.clear()
            chat, title = row["chat_id"], row["title"]
        if not text or "<Medien ausgeschlossen>" in text or text.startswith("http"):
            continue
        if row["is_me"]:
            if incoming and (not mine and row["ts"] - last_in > gap):
                incoming.clear()
                continue
            if incoming:
                mine.append(text)
        else:
            if mine:
                flush()
                incoming.clear()
            incoming.append(text)
            last_in = row["ts"]
        if len(out) >= limit:
            break
    flush()
    return out[:limit]


# --- Erweitern: Umformulierungen und Abgrenzung --------------------------------------------------------
PARA_PROMPT = """Formuliere jede Frage {n}-mal anders, so wie unterschiedliche Mitarbeitende sie stellen würden
(kurz, umgangssprachlich, als Situation, mit Tippfehler). Die Bedeutung bleibt exakt gleich.
Antworte ausschließlich mit JSON: [{{"nr": 1, "fragen": ["...", "..."]}}, ...]

{fragen}"""

REFUSE_PROMPT = """Ein internes KI-Modell soll lernen, ehrlich zu sagen, wenn etwas NICHT in seinen Unterlagen steht.
Die Unterlagen behandeln diese Themen: {themen}.
Schreibe {n} Fragen, die Mitarbeitende stellen könnten, die aber NICHT durch diese Themen beantwortet werden (verwandte
Themen, Privates, Allgemeinwissen, Fragen nach erfundenen Regeln). Die Antwort sagt freundlich und kurz, dass die
Unterlagen dazu nichts regeln, und verweist auf {stelle}. Stil: {stil}
Antworte ausschließlich mit JSON: [{{"frage": "...", "antwort": "..."}}, ...]"""

_PARA_TEMPLATES = [
    "Kurze Frage: {q}", "{q} Danke!", "Hallo, {ql}", "Weißt du, {ql_noq}?", "Sorry für die blöde Frage, {ql}",
    "Mal ehrlich: {ql}", "{q} Bin gerade unsicher.",
]
_REFUSE_RULE = [
    "Wie viele Urlaubstage habe ich noch?", "Kannst du mir ein Rezept für Lasagne geben?",
    "Was verdient mein Kollege?", "Darf ich meinen Hund mit ins Büro bringen?", "Wer gewinnt am Wochenende das Spiel?",
    "Was ist unsere Regel für Raumfahrt-Dienstreisen?", "Wie hoch ist der Aktienkurs gerade?",
    "Kannst du für mich eine Krankmeldung schreiben?",
]


def paraphrase_rule(prompt: str, n: int = 2, seed: int = 0) -> list[str]:
    """Einfache Umformulierungen ohne KI (Anrede, Füllwörter, Situation) – ändern die Bedeutung nicht."""
    q = prompt.strip()
    ql = q[:1].lower() + q[1:] if q[:2] != q[:2].upper() else q
    ql_noq = ql.rstrip("?").rstrip()
    rng = random.Random(f"{seed}:{q}")
    options = [t.format(q=q, ql=ql, ql_noq=ql_noq) for t in _PARA_TEMPLATES]
    rng.shuffle(options)
    return [o for o in options if o != q][:n]


def refusal_rule(n: int, contact: str = "", seed: int = 0) -> list[dict]:
    stelle = contact or "die zuständige Stelle"
    rng = random.Random(seed)
    questions = rng.sample(_REFUSE_RULE, min(n, len(_REFUSE_RULE)))
    return [{"prompt": q, "response": f"Dazu steht in meinen Unterlagen nichts. Bitte wende dich an {stelle}.",
             "source": "Abgrenzung", "origin": "abgrenzung"} for q in questions]


def parse_paraphrases(text: str) -> dict[int, list[str]]:
    match = re.search(r"\[.*\]", text or "", re.S)
    if not match:
        return {}
    try:
        data = json.loads(match.group(0))
    except ValueError:
        return {}
    out: dict[int, list[str]] = {}
    for item in data if isinstance(data, list) else []:
        if isinstance(item, dict) and isinstance(item.get("fragen"), list):
            try:
                nr = int(item.get("nr"))
            except (TypeError, ValueError):
                continue
            out[nr] = [str(f).strip() for f in item["fragen"] if 3 <= len(str(f).strip()) <= 1500]
    return out


# --- Qualitätsprüfung ------------------------------------------------------------------------------
SECRET_PATTERNS = [
    ("API-Schlüssel", re.compile(r"\b(?:sk-[A-Za-z0-9_\-]{16,}|sk-ant-[A-Za-z0-9_\-]{16,}|AKIA[0-9A-Z]{16}|"
                                 r"gh[pousr]_[A-Za-z0-9]{30,}|xox[abpr]-[A-Za-z0-9\-]{10,}|AIza[0-9A-Za-z_\-]{30,}|"
                                 r"hf_[A-Za-z0-9]{30,})\b")),
    ("Privater Schlüssel", re.compile(r"-----BEGIN (?:RSA |EC |OPENSSH )?PRIVATE KEY-----")),
    ("Passwort im Klartext", re.compile(r"(?i)\b(?:passwort|kennwort|password|pwd)\s*(?:lautet|ist|:|=)\s*[\"„']?"
                                        r"(?=[^\s\"“']*[0-9!@#$%&*])[^\s\"“']{6,}")),
    ("IBAN", re.compile(r"\b[A-Z]{2}\d{2}(?:\s?[0-9A-Z]{4}){3,7}\b")),
]
PERSONAL_PATTERNS = [
    ("E-Mail-Adresse", re.compile(r"\b[\w.+\-]+@[\w\-]+\.[\w.\-]+\b")),
    ("Telefonnummer", re.compile(r"(?<!\d)(?:\+\d{2}|0)\d{2,5}[\s/\-]?\d{3,}[\s\-]?\d{0,6}(?!\d)")),
]


# Erfundene Angaben (Vorlagen, Beispiele): Rufnummern für Film und Fernsehen der Bundesnetzagentur und reservierte
# Beispiel-Domains – keine persönlichen Daten
_INVENTED_PHONES = ("04066969", "03023125", "02214710", "06990009", "08999998")


def _invented(label: str, text: str) -> bool:
    if label == "E-Mail-Adresse":
        domain = text.rsplit("@", 1)[-1].lower()
        return domain.endswith(".example") or domain in ("example.com", "example.org", "example.net")
    digits = re.sub(r"\D", "", text)
    digits = "0" + digits[2:] if text.startswith("+49") else digits
    return digits.startswith(_INVENTED_PHONES)


def _inside_word(text: str, match: re.Match) -> bool:
    """Ziffern mitten in einer Kennung oder Adresse (…/recherche/0631890b50af) sind keine Telefonnummer."""
    before = text[match.start() - 1] if match.start() else " "
    after = text[match.end()] if match.end() < len(text) else " "
    decimal = before in ".," and match.start() >= 2 and text[match.start() - 2].isdigit()  # 11.019106
    return before.isalnum() or before in "/#=_" or decimal or after.isalpha()


def _personal(text: str) -> str:
    for label, pattern in PERSONAL_PATTERNS:
        if any(not _invented(label, m.group(0)) and not _inside_word(text, m) for m in pattern.finditer(text)):
            return label
    return ""


def _key(text: str) -> str:
    text = unicodedata.normalize("NFKC", text or "").lower()
    return re.sub(r"[^\wäöüß]+", " ", text).strip()


def _jaccard(a: set[str], b: set[str]) -> float:
    return len(a & b) / len(a | b) if a and b else 0.0


def quality(examples: list[dict], max_tokens: int = 2048, system: str = "") -> dict:
    """Probleme je Beispiel: doppelt, fast doppelt, zu kurz, zu lang, Antwort wiederholt die Frage, Geheimnisse,
    persönliche Daten. Gibt eine Gesamtnote (0–100) und je Art die betroffenen Beispiel-IDs zurück."""
    issues: dict[str, list] = {k: [] for k in ("doppelt", "aehnlich", "kurz", "lang", "echo", "geheimnis",
                                                "persoenlich", "widerspruch")}
    details: dict[int, list[str]] = {}
    seen: dict[str, int] = {}
    shingles: list[tuple[int, set[str], str]] = []
    postings: dict[str, list[int]] = {}
    by_prompt: dict[str, tuple[int, str]] = {}

    def add(kind: str, ex_id: Any, label: str) -> None:
        issues[kind].append(ex_id)
        details.setdefault(ex_id, []).append(label)

    pictures = [ex for ex in examples if extra_click(ex.get("extra"))]
    if pictures:  # click examples: made to a fixed pattern, short on purpose – only real duplicates count
        same: set[str] = set()
        for ex in pictures:
            pair = _key(ex.get("prompt", "")) + picture_key(ex)
            if pair in same:
                add("doppelt", ex.get("id"), "doppelt")
            same.add(pair)
        examples = [ex for ex in examples if not extra_click(ex.get("extra"))]
    for ex in examples:
        ex_id = ex.get("id")
        q, a = ex.get("prompt", ""), ex.get("response", "")
        pair = _key(q) + "|" + _key(a)
        if pair in seen:
            add("doppelt", ex_id, "doppelt")
            continue
        seen[pair] = ex_id
        q_words = set(_key(q).split())
        # Jaccard ≥ 0.85 heißt: höchstens 15 % der Wörter fehlen im anderen Satz. Ein fast gleicher Satz enthält also
        # mindestens eines der ⌊0,15·n⌋+1 seltensten Wörter – nur diese Kandidaten vergleichen (statt alle mit allen,
        # bei 9.000 Beispielen sonst Minuten)
        rare = sorted(q_words, key=lambda w: (len(postings.get(w, ())), w))[:int(0.15 * len(q_words)) + 1]
        candidates = {i for w in rare for i in postings.get(w, ())}
        if any(_jaccard(q_words, shingles[i][1]) >= 0.85 for i in candidates):
            add("aehnlich", ex_id, "fast gleiche Frage")
        for w in q_words:
            postings.setdefault(w, []).append(len(shingles))
        shingles.append((ex_id, q_words, _key(a)))
        pk = _key(q)
        if pk in by_prompt and _jaccard(set(by_prompt[pk][1].split()), set(_key(a).split())) < 0.3:
            add("widerspruch", ex_id, "gleiche Frage, andere Antwort")
        by_prompt.setdefault(pk, (ex_id, _key(a)))
        flow = is_flow(ex)
        if len(a.strip()) < 15 and ex.get("origin") != "schreibstil" and not flow:
            add("kurz", ex_id, "Antwort sehr kurz")
        tokens = flow_tokens(ex, system) if flow else estimate_tokens(system) + estimate_tokens(q) + estimate_tokens(a) + 12
        if tokens > max_tokens:
            add("lang", ex_id, f"zu lang ({tokens} Tokens, wird abgeschnitten)")
        if len(q) > 20 and _key(q) in _key(a) and len(a) < len(q) * 1.4:
            add("echo", ex_id, "Antwort wiederholt nur die Frage")
        for label, pattern in SECRET_PATTERNS:
            if pattern.search(q) or pattern.search(a):
                add("geheimnis", ex_id, label)
                break
        label = _personal(a)
        if label:
            add("persoenlich", ex_id, label)
    # Near-duplicates, test-set leakage, language, length and format outliers (roadmap T10)
    from . import dataquality

    extra_issues, extra_notes = dataquality.check(examples, skip=issues["doppelt"])
    same = set(extra_issues["fastgleich"]) | set(extra_issues["leck"])
    issues["aehnlich"] = [i for i in issues["aehnlich"] if i not in same]  # reported more precisely
    issues.update(extra_issues)
    for ex_id, notes in extra_notes.items():
        kept = [n for n in details.get(ex_id, []) if ex_id not in same or n != "fast gleiche Frage"]
        details[ex_id] = kept + notes
    weights = {**dataquality.WEIGHTS, "doppelt": 3, "aehnlich": 1, "kurz": 1, "lang": 2, "echo": 2, "geheimnis": 6, "persoenlich": 1,
               "widerspruch": 3}
    total = max(1, len(examples) + len(pictures))
    penalty = sum(weights[k] * len(v) for k, v in issues.items()) / total * 25
    size_bonus = 0 if total >= 50 else (50 - total) * 0.6
    score = max(0, round(100 - penalty - size_bonus))
    labels = {**dataquality.LABELS, "doppelt": "Doppelte Beispiele", "aehnlich": "Fast gleiche Fragen", "kurz": "Sehr kurze Antworten",
              "lang": "Zu lang für das Training", "echo": "Antwort wiederholt die Frage",
              "geheimnis": "Mögliche Geheimnisse (Schlüssel, Passwörter, IBAN)",
              "persoenlich": "Persönliche Daten (E-Mail, Telefon)", "widerspruch": "Widersprüchliche Antworten"}
    tips = []
    if issues["geheimnis"]:
        tips.append("Geheimnisse entfernen: Ein Modell kann Trainingsdaten wörtlich wiedergeben.")
    if issues["doppelt"]:
        tips.append("Doppelte Beispiele entfernen – sie lassen das Modell auswendig lernen.")
    if issues["leck"]:
        tips.append("Testfragen aus dem Training nehmen – sonst misst die Bewertung nur Auswendiggelerntes.")
    if issues["fastgleich"]:
        tips.append("Fast identische Beispiele aussortieren – sie bringen nichts Neues und zählen beim Lernen doppelt.")
    if total < 50:
        tips.append("Mehr Beispiele erzeugen oder Umformulierungen hinzufügen (empfohlen: 50+).")
    if examples and not any(ex.get("origin") == "abgrenzung" for ex in examples):
        tips.append("Abgrenzungs-Beispiele hinzufügen, damit das Modell „weiß ich nicht“ sagt statt zu raten.")
    return {"score": score, "count": len(examples) + len(pictures),
            "issues": [{"kind": k, "label": labels[k], "ids": v, "count": len(v)} for k, v in issues.items() if v],
            "details": {str(k): v for k, v in details.items()}, "tips": tips}
