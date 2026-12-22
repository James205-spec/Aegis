"""Gängige Datensatz-Formate (vor allem von Hugging Face) in Ægis-Beispiele umwandeln – auch Werkzeug-Abläufe.

Bis 0.57 kannte der Import nur Frage/Antwort. Werkzeugaufrufe und Recherche-Verläufe gingen verloren, obwohl gerade
sie einem Modell beibringen, Werkzeuge zu benutzen und selbstständig zu recherchieren. Dieses Modul versteht die
verbreiteten Schreibweisen und macht daraus dieselben Werkzeug-Abläufe (``ft_examples.extra``), die auch die
Vorlagen „Deutsch und Werkzeuge“ und „OSINT“ erzeugen:

* **Chat-Verläufe** (``messages``/``conversations``) in jeder üblichen Mundart: OpenAI (``tool_calls``, Rolle
  ``tool``), altes OpenAI (``function_call``, Rolle ``function`` – z. B. Toucan), ShareGPT (``from``/``value`` mit
  ``function_call``/``observation`` – APIGen-MT), Hermes (``<tool_call>{…}</tool_call>`` im Text,
  ``<tool_response>`` als Ergebnis), Python-Schreibweise ``[suche(query="…")]`` (ToolACE, Dolci), NVIDIA
  ``<TOOLCALL>[…]</TOOLCALL>`` und ReAct-Text (``Action: web_search`` / ``Action Input: …``).
* **xLAM/APIGen** (``query``/``tools``/``answers``): eine Frage, die richtigen Aufrufe – ohne Ergebnis. Daraus wird
  ein Ablauf, der mit dem Aufruf endet (``endet_mit_aufruf``): Das Modell lernt genau die Wahl des Werkzeugs.
* **Glaive-Text** (``system``/``chat`` mit ``USER:``, ``ASSISTANT: <functioncall>``, ``FUNCTION RESPONSE:``).
* **Recherche mit Tags** (``<web_search>…</web_search><observation>…</observation>…<answer>…</answer>`` – AFM,
  Search-R1 mit ``<search>``/``<information>``).
* **Frage → Antwort** in vielen Spaltennamen (wie bisher).

Dazu kommt die **Zuordnung** fremder Werkzeugnamen zu Ægis-Werkzeugen (``web_search`` → ``web_search``,
``crawl_page`` → ``fetch_webpage`` …): Die Angaben werden umbenannt, die echte Ægis-Beschreibung ersetzt die fremde –
das Modell lernt also die Werkzeuge, die es später in Ægis wirklich aufruft.
"""
from __future__ import annotations

import ast
import json
import re
from typing import Any

from . import toolcalls
from ..llm.base import estimate_tokens

_DEC = json.JSONDecoder()

SYSTEM_ROLES = {"system", "developer"}
USER_ROLES = {"user", "human", "prompter", "nutzer", "benutzer", "customer", "client", "frage"}
BOT_ROLES = {"assistant", "gpt", "bot", "model", "chatbot", "ai", "agent", "assistent", "antwort"}
TOOL_ROLES = {"tool", "function", "observation", "ipython", "environment", "tool_response", "function_response",
              "tool_result", "tool_output", "obs", "funktion", "ergebnis"}
CALL_ROLES = {"function_call", "tool_call", "tool_calls", "action"}

CHAT_COLUMNS = ("messages", "conversations", "conversation", "dialog", "dialogue", "chat", "turns", "trajectory_messages")
TOOL_COLUMNS = ("tools", "available_tools", "functions", "tool_schemas", "apis", "tool_list", "werkzeuge")
SYSTEM_COLUMNS = ("system", "system_prompt", "systemprompt", "system_message")
OBS_TAGS = ("observation", "information", "result", "tool_response", "obs", "search_result", "results", "ergebnis")
THOUGHT_TAGS = ("think", "thinking", "plan", "reflection", "double_check", "suggested_answer", "reasoning",
                "analysis", "reflect", "verify")
ANSWER_TAGS = ("answer", "final_answer", "antwort")
# Frage-Spalten für Tag-Verläufe und xLAM
PROMPT_COLUMNS = ("input", "question", "query", "prompt", "instruction", "task", "frage", "user")
OUTPUT_COLUMNS = ("output", "response", "completion", "answer", "trajectory", "solution", "antwort")

KIND_LABELS = {
    "chat": "Chat-Verlauf",
    "xlam": "Werkzeugaufrufe (Frage → Aufruf)",
    "glaive": "Glaive-Text mit Werkzeugaufrufen",
    "tags": "Recherche-Verlauf mit Tags",
    "pair": "Frage → Antwort",
}

# --- Ægis-Werkzeuge, auf die fremde Namen abgebildet werden können -----------------------------------------------
# (Ziel, Schlüsselwörter im fremden Namen, Angaben-Umbenennung, feste Angaben für Pflichtfelder)
TARGETS: list[tuple[str, tuple[str, ...], dict[str, tuple[str, ...]], dict]] = [
    ("osint_sanctions", ("sanction", "sanktion", "ofac"),
     {"name": ("name", "person", "entity", "query", "input")}, {}),
    ("osint_person", ("person_search", "people_search", "person_lookup", "personensuche"),
     {"name": ("name", "person", "full_name", "query", "input")}, {}),
    ("osint_company", ("company_info", "company_lookup", "company_search", "company_research", "company_register",
                       "company_registry", "firma", "handelsregister", "opencorporates", "business_info",
                       "company_profile"),
     {"name": ("name", "company", "company_name", "organization", "organisation", "query", "input")}, {}),
    ("osint_ip", ("ip_lookup", "geoip", "ip_info", "ipinfo", "ip_address", "ip_geo", "lookup_ip"),
     {"ip": ("ip", "ip_address", "ipaddress", "address", "input", "query")}, {"purpose": "sonstiges"}),
    ("osint_domain", ("whois", "domain", "dns"),
     {"domain": ("domain", "domain_name", "hostname", "host", "url", "website", "input", "query")},
     {"purpose": "sonstiges"}),
    ("search_knowledge", ("knowledge_base", "retriev", "rag_search", "vector_search", "document_search",
                          "wissenssuche"),
     {"query": ("query", "q", "question", "input", "text")}, {}),
    ("calculate", ("calculat", "calculator", "math", "rechner", "compute", "evaluate_expression"),
     {"expression": ("expression", "expr", "formula", "input", "query", "equation")}, {}),
    ("fetch_webpage", ("crawl", "fetch", "browse", "visit", "scrape", "open_url", "read_url", "get_page", "webpage",
                       "web_page", "open_page", "read_page", "url_content", "jina_reader", "page_content"),
     {"url": ("url", "urls", "link", "links", "page", "website", "target", "uri", "href", "input", "address")}, {}),
    ("web_search", ("search", "google", "bing", "duckduckgo", "serp", "tavily", "brave", "websearch", "googlesearch",
                    "searchweb", "searx", "websuche",
                    "suche", "lookup_web"),
     {"query": ("query", "q", "search_query", "searchquery", "keywords", "keyword", "term", "search_term", "text",
                "input", "question", "queries", "suchbegriff", "anfrage"),
      "max_results": ("max_results", "num", "numresults", "num_results", "count", "top_k", "k", "limit", "n")}, {}),
]
TARGET_NAMES = [t[0] for t in TARGETS] + ["date_calculate", "deep_research"]
_TARGET = {t[0]: t for t in TARGETS}


def _aegis_schemas() -> dict[str, dict]:
    try:  # spät importieren: das Werkzeug-Modul ist groß und braucht den Rest von Ægis
        from ..agent.tools import TOOLS_BY_NAME
    except Exception:  # noqa: BLE001 – ohne Werkzeuge (z. B. im Worker) gibt es keine Ægis-Beschreibungen
        return {}
    return {name: TOOLS_BY_NAME[name].schema() for name in TARGET_NAMES if name in TOOLS_BY_NAME}


def suggest(name: str) -> str:
    """Passendes Ægis-Werkzeug für einen fremden Werkzeugnamen – oder ``""``."""
    low = re.sub(r"[\s\-.]+", "_", str(name or "").lower())
    if low in _TARGET or low in TARGET_NAMES:
        return low
    padded = f"_{low}"
    for target, words, _args, _fixed in TARGETS:
        if any(f"_{w}" in padded for w in words):  # nur am Wortanfang: „ship_info“ ist kein „ip_info“
            return target
    return ""


def suggest_mapping(names: list[str]) -> dict[str, str]:
    return {n: suggest(n) for n in names}


# --- kleine Helfer ------------------------------------------------------------------------------------------------
def _loads(value: Any) -> Any:
    if isinstance(value, str):
        text = value.strip()
        if text[:1] in "[{":
            try:
                return json.loads(text)
            except ValueError:
                return value
    return value


def _json_values(text: str) -> list[Any]:
    """Alle JSON-Objekte und -Listen in einem Text, in der Reihenfolge ihres Auftretens."""
    out, i = [], 0
    while i < len(text):
        if text[i] not in "{[":
            i += 1
            continue
        try:
            value, end = _DEC.raw_decode(text, i)
        except ValueError:
            i += 1
            continue
        out.append(value)
        i = end
    return out


def _content(turn: dict) -> str:
    value = turn.get("content")
    if value is None:
        value = turn.get("value", turn.get("text", turn.get("message")))
    if isinstance(value, list):  # [{"type": "text", "text": "…"}]
        parts = [p.get("text") or p.get("content") or "" if isinstance(p, dict) else str(p) for p in value]
        value = "\n".join(str(p) for p in parts if p)
    if isinstance(value, dict):
        return json.dumps(value, ensure_ascii=False)
    return "" if value is None else str(value)


_THINK = re.compile(r"<(think|thinking)>.*?</\1>\s*", re.S | re.I)


def strip_thoughts(text: str, keep: bool = False) -> str:
    text = str(text or "")
    if keep:
        return text.strip()
    text = _THINK.sub("", text)
    if "</think>" in text:  # Gedanken ohne öffnendes Tag (Vorlage setzt es selbst)
        text = text.split("</think>", 1)[1]
    return text.replace("<|endoftext|>", "").strip()


# --- Werkzeug-Beschreibungen -------------------------------------------------------------------------------------
_TYPES = {"str": "string", "string": "string", "text": "string", "int": "integer", "integer": "integer",
          "float": "number", "number": "number", "double": "number", "decimal": "number", "bool": "boolean",
          "boolean": "boolean", "list": "array", "array": "array", "tuple": "array", "set": "array",
          "dict": "object", "object": "object", "any": "string", "none": "string"}


def _prop(value: Any) -> dict:
    prop = dict(value) if isinstance(value, dict) else {"type": "string"}
    typ = prop.get("type")
    if isinstance(typ, str) and typ not in ("string", "integer", "number", "boolean", "array", "object", "null"):
        base = typ.split(",")[0].strip().lower()
        if base.startswith(("list", "array", "tuple", "set", "sequence")):
            prop["type"] = "array"
        elif base.startswith(("dict", "mapping", "object")):
            prop["type"] = "object"
        else:
            prop["type"] = _TYPES.get(re.sub(r"\[.*", "", base), "string")
    elif typ is None:
        prop["type"] = "string"
    for key in ("title", "$schema", "additionalProperties"):
        prop.pop(key, None)
    if prop.get("type") == "object" and isinstance(prop.get("properties"), dict):
        prop["properties"] = {k: _prop(v) for k, v in prop["properties"].items()}
    return prop


def schema(value: Any) -> dict | None:
    """Werkzeug-Beschreibung in einheitlicher Form ``{name, description, parameters: JSON-Schema}``."""
    value = _loads(value)
    if not isinstance(value, dict):
        return None
    fn = value.get("function") if isinstance(value.get("function"), dict) else value
    name = str(fn.get("name") or "").strip()
    if not name:
        return None
    params = _loads(fn.get("parameters", fn.get("params", fn.get("input_schema", fn.get("parameter")))) or {})
    if not isinstance(params, dict):
        params = {}
    if "properties" in params or params.get("type") in ("dict", "object"):
        props = params.get("properties") if isinstance(params.get("properties"), dict) else {}
        properties = {k: _prop(v) for k, v in props.items()}
        required = [r for r in params.get("required") or [] if r in properties] if isinstance(
            params.get("required"), list) else []
    else:  # xLAM: {"angabe": {"type": "str, optional", "description": …, "default": …}}
        properties, required = {}, []
        for key, spec in params.items():
            if not isinstance(spec, dict):
                continue
            properties[key] = _prop(spec)
            if "optional" not in str(spec.get("type", "")).lower() and "default" not in spec:
                required.append(key)
    return {"name": name, "description": str(fn.get("description") or "").strip()[:1500],
            "parameters": {"type": "object", "properties": properties, "required": required}}


def _schemas(value: Any) -> list[dict]:
    value = _loads(value)
    if isinstance(value, dict):
        value = [value]
    out: list[dict] = []
    for item in value if isinstance(value, list) else []:
        if isinstance(item, list):
            out += _schemas(item)
            continue
        found = schema(item)
        if found and found["name"] not in {s["name"] for s in out}:
            out.append(found)
    return out


def schemas_in_text(text: str) -> list[dict]:
    """Werkzeug-Beschreibungen aus einem Systemtext (``<tools>[…]</tools>``, JSON-Liste oder einzelne Objekte)."""
    text = str(text or "")
    block = re.search(r"<tools>(.*?)</tools>", text, re.S)
    found: list[dict] = []
    for value in _json_values(block.group(1) if block else text):
        for item in value if isinstance(value, list) else [value]:
            fn = item.get("function") if isinstance(item, dict) and isinstance(item.get("function"), dict) else item
            if isinstance(fn, dict) and fn.get("name") and ("parameters" in fn or "description" in fn):
                s = schema(item)
                if s and s["name"] not in {x["name"] for x in found}:
                    found.append(s)
    return found


# --- Aufrufe erkennen ----------------------------------------------------------------------------------------------
_TOOL_CALL = re.compile(r"<tool_call>\s*(.*?)\s*(?:</tool_call>|$)", re.S | re.I)
_NV_CALL = re.compile(r"<TOOLCALL>\s*(.*?)\s*</TOOLCALL>", re.S)
_GLAIVE_CALL = re.compile(r"<functioncall>\s*(.*)", re.S | re.I)
_REACT = re.compile(r"(?:^|\n)\s*Action\s*:\s*([^\n]+?)\s*\n\s*(?:Action[ _]Input|Query|Input|Arguments)\s*:\s*(.+)$",
                    re.S | re.I)


def _calls_from(values: list[Any]) -> list[dict]:
    calls: list[dict] = []
    for value in values:
        for item in value if isinstance(value, list) else [value]:
            call = toolcalls._call(item)
            if call:
                calls.append(call)
    return calls


def _glaive_json(text: str) -> list[dict]:
    # Glaive schreibt die Angaben als Text in einfachen Anführungszeichen: "arguments": '{"a": 1}'
    fixed = re.sub(r"'(\{.*\})'", lambda m: m.group(1), text.replace("<|endoftext|>", ""), flags=re.S)
    return _calls_from(_json_values(fixed)[:1])


def _literal(node: ast.AST) -> Any:
    if isinstance(node, ast.Name):
        names = {"true": True, "false": False, "null": None, "none": None}
        if node.id.lower() in names:
            return names[node.id.lower()]
        raise ValueError(node.id)
    if isinstance(node, (ast.List, ast.Tuple)):
        return [_literal(e) for e in node.elts]
    if isinstance(node, ast.Dict):
        return {_literal(k): _literal(v) for k, v in zip(node.keys, node.values)}
    return ast.literal_eval(node)


def _dotted(node: ast.AST) -> str:
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute):
        return f"{_dotted(node.value)}.{node.attr}"
    raise ValueError("kein Name")


def python_calls(text: str, known: set[str]) -> list[dict] | None:
    """``[func(a=1, b="x"), g()]`` oder eine Zeile je Aufruf (ToolACE, Dolci). Namen mit Leerzeichen gehen, wenn sie
    unter den angebotenen Werkzeugen stehen. ``None``, wenn der Text keine reine Aufrufliste ist."""
    source = str(text or "").strip()
    if not source or "(" not in source or not source.rstrip("]").endswith(")"):
        return None
    if source.startswith("[") and source.endswith("]"):
        source = source[1:-1]
    placeholders: dict[str, str] = {}
    for i, name in enumerate(sorted(known, key=len, reverse=True)):
        if f"{name}(" in source:
            ph = f"__aegis_t{i}__"
            source = source.replace(f"{name}(", f"{ph}(")
            placeholders[ph] = name
    try:
        tree = ast.parse("[" + re.sub(r"\)\s*\n\s*", "), ", source) + "]", mode="eval")
    except SyntaxError:
        return None
    calls = []
    for node in tree.body.elts:  # type: ignore[attr-defined]
        if not isinstance(node, ast.Call) or node.args:
            return None
        try:
            name = _dotted(node.func)
            args = {kw.arg: _literal(kw.value) for kw in node.keywords if kw.arg}
        except (ValueError, SyntaxError, TypeError):
            return None
        name = placeholders.get(name, name)
        if known and name not in known:
            return None
        calls.append({"name": name, "arguments": args})
    return calls or None


def calls_in_text(text: str, known: set[str]) -> tuple[list[dict], str, bool]:
    """Aufrufe in einem Antworttext → (Aufrufe, übriger Text, ReAct?)."""
    text = str(text or "")
    if "<tool_call>" in text.lower():
        calls = _calls_from([v for block in _TOOL_CALL.findall(text) for v in _json_values(block)])
        if calls:
            return calls, re.split(r"<tool_call>", text, maxsplit=1, flags=re.I)[0], False
    match = _NV_CALL.search(text)
    if match:
        calls = _calls_from(_json_values(match.group(1)))
        if calls:
            return calls, text[:match.start()], False
    match = _GLAIVE_CALL.search(text)
    if match:
        calls = _glaive_json(match.group(1))
        if calls:
            return calls, text[:match.start()], False
    stripped = strip_thoughts(text)
    calls = python_calls(stripped, known) if known else None
    if calls:
        return calls, "", False
    if stripped[:1] in "[{":
        values = _json_values(stripped)
        calls = _calls_from(values)
        if calls and len(values) == 1 and (not known or all(c["name"] in known for c in calls)):
            return calls, "", False
    match = _REACT.search(text)
    if match:
        name, raw = match.group(1).strip().strip("`"), match.group(2).strip()
        if re.fullmatch(r"[\w.\- ]{1,60}", name) and name.lower() not in ("final answer", "finish", "antwort"):
            value = _loads(raw)
            args = value if isinstance(value, dict) else {"query" if "search" in name.lower() else "input": raw}
            return [{"name": name, "arguments": args}], text[:match.start()], True
    return [], text, False


def _turn_calls(turn: dict, text: str, known: set[str]) -> tuple[list[dict], str, bool]:
    raw = turn.get("tool_calls")
    raw = _loads(raw)
    if isinstance(raw, list) and raw:
        return _calls_from(raw), text, False
    raw = _loads(turn.get("function_call"))
    if isinstance(raw, dict) and raw.get("name"):
        return _calls_from([raw]), text, False
    raw = turn.get("function_calls")
    if isinstance(raw, str) and raw.strip():
        calls = python_calls(raw, known) or _calls_from(_json_values(raw))
        if calls:
            return calls, text, False
    if isinstance(raw, list) and raw:
        return _calls_from(raw), text, False
    return calls_in_text(text, known)


def split_results(content: Any, count: int) -> list[Any]:
    """Ein Ergebnis-Text für mehrere Aufrufe → ein Ergebnis je Aufruf (Hermes, ToolACE, Dolci)."""
    text = content if isinstance(content, str) else json.dumps(content, ensure_ascii=False)
    blocks = re.findall(r"<tool_response>\s*(.*?)\s*(?:</tool_response>|$)", text, re.S)
    if blocks:
        out = []
        for block in blocks:
            value = _loads(block)
            if isinstance(value, dict) and "content" in value and set(value) <= {"name", "content", "tool_call_id"}:
                value = value["content"]
            out.append(value)
        return out
    value = _loads(text)
    if count > 1 and isinstance(value, list) and len(value) == count and all(isinstance(v, dict) for v in value):
        return [v.get("results", v.get("content", v)) if set(v) <= {"name", "results", "content"} else v for v in value]
    if count == 1 and isinstance(value, list) and len(value) == 1 and isinstance(value[0], dict) and \
            set(value[0]) <= {"name", "results", "content"} and value[0].get("name"):
        return [value[0].get("results", value[0].get("content"))]
    lines = [line for line in text.split("\n") if line.strip()]
    if count > 1 and len(lines) == count:
        return [_loads(line) for line in lines]
    return [value if isinstance(value, (dict, list)) else text]


# --- Verläufe vereinheitlichen -------------------------------------------------------------------------------------
def normalize(turns: Any, known: set[str], keep_thoughts: bool = False) -> list[dict]:
    """Beliebige Mundart → Nachrichten im OpenAI-Format (system/user/assistant mit ``tool_calls``/tool)."""
    turns = _loads(turns)
    if not isinstance(turns, list):
        return []
    msgs: list[dict] = []
    react_open = False
    for turn in turns:
        if not isinstance(turn, dict):
            continue
        role = str(turn.get("role") or turn.get("from") or turn.get("speaker") or turn.get("author") or "").strip().lower()
        text = _content(turn)
        if role in SYSTEM_ROLES:
            msgs.append({"role": "system", "content": text.strip(), "_functions": turn.get("functions") or turn.get("tools")})
        elif role in USER_ROLES:
            if react_open:  # ReAct: das Ergebnis steht als nächste Nutzer-Nachricht im Verlauf
                msgs.append({"role": "tool", "content": text})
            else:
                msgs.append({"role": "user", "content": text.strip()})
            react_open = False
        elif role in CALL_ROLES:
            calls = _calls_from(_json_values(text)) or _turn_calls(turn, "", known)[0]
            if calls:
                msgs.append({"role": "assistant", "content": "", "tool_calls": calls})
        elif role in TOOL_ROLES:
            msgs.append({"role": "tool", "content": text, "name": str(turn.get("name") or "")})
            react_open = False
        elif role in BOT_ROLES:
            calls, rest, react = _turn_calls(turn, text, known)
            content = strip_thoughts(rest, keep_thoughts)
            if calls:
                msgs.append({"role": "assistant", "content": content, "tool_calls": calls})
                react_open = react
            elif content:
                msgs.append({"role": "assistant", "content": content})
    # aufeinanderfolgende Antworten zusammenfassen (Toucan: erst Text, dann der Aufruf als eigene Nachricht)
    merged: list[dict] = []
    for m in msgs:
        last = merged[-1] if merged else None
        if last and last["role"] == m["role"] == "assistant" and not last.get("tool_calls"):
            last["content"] = "\n\n".join(t for t in (last["content"], m["content"]) if t)
            if m.get("tool_calls"):
                last["tool_calls"] = m["tool_calls"]
            continue
        merged.append(m)
    return merged


def _summary(calls: list[dict]) -> str:
    parts = []
    for c in calls:
        args = ", ".join(f"{k}={json.dumps(v, ensure_ascii=False)}" for k, v in (c.get("arguments") or {}).items())
        parts.append(f"{c['name']}({args})")
    return "Aufruf: " + "; ".join(parts)


def flow_from(msgs: list[dict], tools: list[dict], system_policy: str = "auto") -> dict | None:
    """Vereinheitlichte Nachrichten → Ægis-Beispiel mit Werkzeug-Ablauf (``extra``) oder ``None`` (kein Ablauf)."""
    tool_names = {t["name"] for t in tools}
    functions = [s for m in msgs if m["role"] == "system" for s in _schemas(m.get("_functions"))]
    systems = [m["content"] for m in msgs if m["role"] == "system" and m["content"]]
    in_text = [s for text in systems for s in schemas_in_text(text)]
    for extra_schema in functions + in_text:
        if extra_schema["name"] not in tool_names:
            tools = tools + [extra_schema]
            tool_names.add(extra_schema["name"])
    has_calls = any(m.get("tool_calls") for m in msgs)
    if not has_calls and not tools:
        return None
    system = "\n\n".join(systems).strip()
    if system_policy == "weg" or (system_policy == "auto" and system and (
            in_text or "<tools>" in system or "tool_declare" in system or re.search(
                r"(functions?|tools?)\s+(in json format|you can (use|invoke|call))|function signatures|"
                r"access to the following functions|function[- ]calling (ai|assistant|model)", system, re.I))):
        system = ""  # die Werkzeugliste steckt im Systemtext – Ægis gibt sie selbst über die Chat-Vorlage mit
    body = [m for m in msgs if m["role"] != "system"]
    while body and body[0]["role"] != "user":
        body.pop(0)
    while body and body[-1]["role"] == "tool":  # endet mit Ergebnis: bis zum Aufruf kürzen
        body.pop()
    if len(body) < 2 or not body[0]["content"]:
        return None
    ends_with_call = bool(body[-1].get("tool_calls"))
    if body[-1]["role"] != "assistant" or (not ends_with_call and not body[-1]["content"].strip()):
        return None
    steps: list[dict] = []
    pending: list[str] = []
    for m in body[1:] if ends_with_call else body[1:-1]:
        if m["role"] == "tool":
            if not pending:
                continue  # Ergebnis ohne Aufruf (doppelt) – weglassen
            for result in split_results(m["content"], len(pending))[:len(pending)]:
                steps.append({"role": "tool", "name": pending.pop(0), "content": _loads(result)})
            continue
        if pending:
            # nicht jedes Ergebnis kam zurück: die übrigen Aufrufe bekommen einen Hinweis statt eines Lochs
            for name in list(pending):
                steps.append({"role": "tool", "name": name, "content": {"hinweis": "kein Ergebnis im Datensatz"}})
            pending.clear()
        if m.get("tool_calls"):
            calls = [{"name": c["name"], "arguments": c.get("arguments") or {}} for c in m["tool_calls"]]
            steps.append({"role": "assistant", "content": m.get("content") or "", "calls": calls})
            if not (ends_with_call and m is body[-1]):
                pending += [c["name"] for c in calls]
        elif m["content"].strip():
            steps.append({"role": m["role"], "content": m["content"].strip()})
    if pending and not ends_with_call:
        for name in pending:
            steps.append({"role": "tool", "name": name, "content": {"hinweis": "kein Ergebnis im Datensatz"}})
    extra: dict = {"tools": tools, "steps": steps}
    if system:
        extra["system"] = system
    if ends_with_call:
        extra["endet_mit_aufruf"] = True
        response = _summary(steps[-1]["calls"])
    else:
        response = body[-1]["content"].strip()
    return {"prompt": body[0]["content"], "response": response, "extra": extra}


def pairs_from(msgs: list[dict]) -> list[dict]:
    """Verlauf ohne Werkzeuge → ein Frage-Antwort-Paar je Antwort (wie bisher)."""
    system = "\n\n".join(m["content"] for m in msgs if m["role"] == "system" and m["content"])
    out, last_user = [], ""
    for m in msgs:
        if m["role"] == "user":
            last_user = m["content"]
        elif m["role"] == "assistant" and not m.get("tool_calls") and last_user and m["content"]:
            out.append({"prompt": last_user, "response": m["content"], **({"system": system} if system else {})})
            last_user = ""
    return out


# --- Glaive-Text und Recherche-Tags --------------------------------------------------------------------------------
_GLAIVE_SPLIT = re.compile(r"(?:^|\n)\s*(USER|BENUTZER|ASSISTANT|ASSISTENT|FUNCTION RESPONSE|FUNKTIONSANTWORT)\s*:",
                           re.I)


def glaive_turns(chat: str) -> list[dict]:
    parts = _GLAIVE_SPLIT.split(str(chat or ""))
    turns = []
    for i in range(1, len(parts) - 1, 2):
        marker, text = parts[i].upper(), parts[i + 1].replace("<|endoftext|>", "").strip()
        role = "user" if marker in ("USER", "BENUTZER") else "tool" if "FUNCTION" in marker or "FUNKTION" in marker \
            else "assistant"
        turns.append({"role": role, "content": text})
    return turns


_TAG = re.compile(r"<([a-z_]{2,30})>(.*?)</\1>", re.S)


def _tag_args(tag: str, body: str) -> dict:
    body = body.strip()
    value = _loads(body)
    if isinstance(value, dict):
        return value
    low = tag.lower()
    if any(w in low for w in ("crawl", "visit", "browse", "fetch", "page", "url", "open")):
        urls = [u.strip() for u in re.split(r"\s*\|\s*|\s*,\s*(?=https?://)|\s+(?=https?://)", body) if u.strip()]
        return {"url": urls[0]} if len(urls) == 1 else {"urls": urls}
    if "search" in low or "suche" in low:
        return {"query": body}
    return {"input": body}


def tags_flow(prompt: str, output: str, keep_thoughts: bool = False) -> dict | None:
    """``<web_search>…</web_search><observation>…</observation> … <answer>…</answer>`` → Werkzeug-Ablauf."""
    segments = [(m.group(1).lower(), m.group(2)) for m in _TAG.finditer(str(output or ""))]
    steps: list[dict] = []
    thoughts: list[str] = []
    answer = ""
    tools: dict[str, dict] = {}
    i = 0
    while i < len(segments):
        tag, body = segments[i]
        nxt = segments[i + 1][0] if i + 1 < len(segments) else ""
        if tag in ANSWER_TAGS:
            answer = body.strip()
        elif nxt in OBS_TAGS and tag not in OBS_TAGS and tag not in THOUGHT_TAGS:
            args = _tag_args(tag, body)
            steps.append({"role": "assistant", "content": "\n\n".join(thoughts) if keep_thoughts else "",
                          "calls": [{"name": tag, "arguments": args}]})
            steps.append({"role": "tool", "name": tag, "content": segments[i + 1][1].strip()})
            tools.setdefault(tag, {"name": tag, "description": "", "parameters": {
                "type": "object", "properties": {k: {"type": "array" if isinstance(v, list) else "string"}
                                                 for k, v in args.items()}, "required": list(args)[:1]}})
            thoughts = []
            i += 2
            continue
        elif tag in THOUGHT_TAGS:
            thoughts.append(body.strip())
        i += 1
    if not answer or not str(prompt or "").strip():
        return None
    final = ("\n\n".join(thoughts) + "\n\n" + answer).strip() if keep_thoughts and thoughts else answer
    if not steps:
        return {"prompt": str(prompt).strip(), "response": final}
    return {"prompt": str(prompt).strip(), "response": final, "extra": {"tools": list(tools.values()), "steps": steps}}


# --- Format erkennen -------------------------------------------------------------------------------------------------
PAIRS = [("instruction", "output"), ("instruction", "response"), ("prompt", "response"), ("prompt", "completion"),
         ("prompt", "chosen"), ("question", "answer"), ("question", "response"), ("query", "answer"),
         ("query", "response"), ("query", "golden_answer"), ("question", "golden_answer"), ("input", "output"),
         ("input", "target"), ("source", "target"), ("frage", "antwort"), ("anweisung", "ausgabe"),
         ("anweisung", "antwort"), ("user", "assistant"), ("human", "gpt"), ("context", "response"),
         ("problem", "solution"), ("task", "answer")]


def _first(lower: dict[str, str], names: tuple[str, ...]) -> str | None:
    return next((lower[n] for n in names if n in lower), None)


def detect(columns: list[str], rows: list[dict] | None = None) -> dict:
    """Welches Format? → ``{"kind", "label", …Spalten}`` oder ``{"kind": ""}``. ``rows``: ein paar Zeilen zum Prüfen."""
    lower = {c.lower(): c for c in columns}
    rows = [r for r in rows or [] if isinstance(r, dict)][:20]
    tools_col = _first(lower, TOOL_COLUMNS)
    system_col = _first(lower, SYSTEM_COLUMNS)

    def sample(col: str) -> list[Any]:
        return [r.get(col) for r in rows if r.get(col) not in (None, "")]

    chat_col = _first(lower, CHAT_COLUMNS)
    if chat_col:
        values = sample(chat_col)
        if values and all(isinstance(v, str) and not v.strip().startswith("[") for v in values) and \
                any(_GLAIVE_SPLIT.search(v) for v in values):
            return {"kind": "glaive", "chat": chat_col, "system": system_col,
                    "label": f"{KIND_LABELS['glaive']} ({chat_col})"}
        return {"kind": "chat", "column": chat_col, "tools": tools_col, "system": system_col,
                "chosen": _first(lower, ("chosen_response", "chosen")),
                "label": f"{KIND_LABELS['chat']} ({chat_col})"}
    answers = _first(lower, ("answers", "calls", "function_calls", "tool_calls", "aufrufe"))
    query = _first(lower, ("query", "question", "prompt", "instruction", "input", "frage"))
    if answers and query and (tools_col or any(isinstance(_loads(v), list) for v in sample(answers))):
        return {"kind": "xlam", "prompt": query, "answers": answers, "tools": tools_col,
                "label": f"{KIND_LABELS['xlam']} ({query} → {answers})"}
    for out_col in [lower[c] for c in OUTPUT_COLUMNS if c in lower]:
        values = [v for v in sample(out_col) if isinstance(v, str)]
        if values and sum(bool(re.search(r"</(" + "|".join(OBS_TAGS) + r")>", v)) for v in values) >= max(1, len(values) // 3):
            prompt = _first(lower, tuple(c for c in PROMPT_COLUMNS if lower.get(c) != out_col))
            if prompt:
                return {"kind": "tags", "prompt": prompt, "output": out_col,
                        "label": f"{KIND_LABELS['tags']} ({prompt} → {out_col})"}
    for q, a in PAIRS:
        if q in lower and a in lower:
            extra = (lower.get("input") or lower.get("context")) if q == "instruction" else (
                lower.get("context") if q in ("question", "query") else None)
            label = f"{lower[q]} → {lower[a]}" + (f" (+ {extra})" if extra else "")
            return {"kind": "pair", "prompt": lower[q], "response": lower[a], "extra": extra, "system": system_col,
                    "label": label}
    return {"kind": "", "label": "kein bekanntes Format erkannt"}


def custom(columns: list[str], spalten: dict) -> dict:
    """Spalten von Hand zuordnen: ``{"art": "pair"|"chat"|"xlam"|"tags"|"glaive", "frage", "antwort", "verlauf",
    "werkzeuge", "system", "aufrufe"}`` – unbekannte Spalten werden abgelehnt."""
    names = set(columns)
    kind = str(spalten.get("art") or "").strip()

    def col(key: str, required: bool = False) -> str | None:
        value = str(spalten.get(key) or "").strip() or None
        if value and value not in names:
            raise ValueError(f"Die Spalte „{value}“ gibt es in diesem Datensatz nicht.")
        if required and not value:
            raise ValueError(f"Bitte die Spalte für „{key}“ wählen.")
        return value

    if kind == "chat":
        return {"kind": "chat", "column": col("verlauf", True), "tools": col("werkzeuge"), "system": col("system"),
                "chosen": None, "label": f"{KIND_LABELS['chat']} ({spalten.get('verlauf')}) – von Hand"}
    if kind == "glaive":
        return {"kind": "glaive", "chat": col("verlauf", True), "system": col("system"),
                "label": f"{KIND_LABELS['glaive']} – von Hand"}
    if kind == "xlam":
        return {"kind": "xlam", "prompt": col("frage", True), "answers": col("aufrufe", True),
                "tools": col("werkzeuge"), "label": f"{KIND_LABELS['xlam']} – von Hand"}
    if kind == "tags":
        return {"kind": "tags", "prompt": col("frage", True), "output": col("antwort", True),
                "label": f"{KIND_LABELS['tags']} – von Hand"}
    if kind == "pair":
        return {"kind": "pair", "prompt": col("frage", True), "response": col("antwort", True), "extra": None,
                "system": col("system"), "label": f"{spalten.get('frage')} → {spalten.get('antwort')} – von Hand"}
    raise ValueError("Unbekannte Art – erlaubt sind pair, chat, xlam, tags und glaive.")


def _text(value: Any) -> str:
    if isinstance(value, str):
        return value.strip()
    if isinstance(value, list) and value and all(isinstance(v, dict) for v in value):  # DPO: „chosen“ als Verlauf
        return _content(value[-1]).strip()
    if isinstance(value, dict):
        return _content(value).strip()
    return "" if value is None else str(value).strip()


def convert_raw(row: dict, fmt: dict, keep_thoughts: bool = False, system_policy: str = "auto") -> list[dict]:
    """Eine Zeile → Beispiele (noch ohne Zuordnung). Frage/Antwort-Beispiele ohne ``extra``."""
    kind = fmt.get("kind")
    if kind == "chat":
        turns = _loads(row.get(fmt["column"]))
        if not isinstance(turns, list):
            return []
        turns = list(turns)
        if fmt.get("chosen") and row.get(fmt["chosen"]):  # When2Call/DPO: bevorzugte Antwort ans Ende
            chosen = _loads(row[fmt["chosen"]])
            turns += chosen if isinstance(chosen, list) else [chosen if isinstance(chosen, dict) else
                                                              {"role": "assistant", "content": str(chosen)}]
        if fmt.get("system") and _text(row.get(fmt["system"])):
            turns = [{"role": "system", "content": _text(row[fmt["system"]])}] + turns
        tools = _schemas(row.get(fmt["tools"])) if fmt.get("tools") else []
        known = {t["name"] for t in tools}
        for t in turns:
            if isinstance(t, dict) and str(t.get("role") or t.get("from") or "").lower() in SYSTEM_ROLES:
                known |= {s["name"] for s in _schemas(t.get("functions") or t.get("tools"))}
                known |= {s["name"] for s in schemas_in_text(_content(t))}
        msgs = normalize(turns, known, keep_thoughts)
        flow = flow_from(msgs, tools, system_policy)
        return [flow] if flow else pairs_from(msgs)
    if kind == "glaive":
        system = _text(row.get(fmt["system"])) if fmt.get("system") else ""
        system = re.sub(r"^\s*SYSTEM\s*:\s*", "", system)
        tools = schemas_in_text(system)
        turns = ([{"role": "system", "content": system}] if system else []) + glaive_turns(row.get(fmt["chat"]))
        msgs = normalize(turns, {t["name"] for t in tools}, keep_thoughts)
        flow = flow_from(msgs, tools, system_policy)
        return [flow] if flow else pairs_from(msgs)
    if kind == "xlam":
        prompt = _text(row.get(fmt["prompt"]))
        calls = _calls_from([_loads(row.get(fmt["answers"]))])
        tools = _schemas(row.get(fmt["tools"])) if fmt.get("tools") else []
        if not prompt or not calls:
            return []
        steps = [{"role": "assistant", "content": "", "calls": calls}]
        return [{"prompt": prompt, "response": _summary(calls),
                 "extra": {"tools": tools, "steps": steps, "endet_mit_aufruf": True}}]
    if kind == "tags":
        found = tags_flow(_text(row.get(fmt["prompt"])), row.get(fmt["output"]) or "", keep_thoughts)
        return [found] if found else []
    if kind == "pair":
        prompt, response = _text(row.get(fmt["prompt"])), _text(row.get(fmt["response"]))
        extra = _text(row.get(fmt["extra"])) if fmt.get("extra") else ""
        if extra:
            prompt = f"{prompt}\n\n{extra}" if fmt["prompt"].lower() == "instruction" else f"{extra}\n\n{prompt}"
        response = strip_thoughts(response, keep_thoughts) if "<think" in response else response
        if prompt and response:
            return [{"prompt": prompt, "response": response,
                     "system": _text(row.get(fmt["system"])) if fmt.get("system") else ""}]
    return []


# --- Zuordnung, Filter, Länge ----------------------------------------------------------------------------------------
def _target_for(name: str, mapping: dict | str | None) -> tuple[str, dict]:
    """→ (Ægis-Name oder "", Einstellungen ``{"args": {fremd: ægis}, "fest": {…}}``)."""
    if isinstance(mapping, dict) and name not in mapping:  # Zuordnung mit Originalnamen (Leerzeichen, Punkte)
        name = next((k for k in mapping if k != "*" and safe_name(k) == name), name)
    if isinstance(mapping, dict) and name in mapping:
        value = mapping[name]
        if isinstance(value, dict):
            return str(value.get("name") or value.get("ziel") or ""), value
        return str(value or ""), {}
    auto = mapping == "auto" or (isinstance(mapping, dict) and mapping.get("*") == "auto")
    return (suggest(name), {}) if auto else ("", {})


def _rename_args(args: dict, target: str, settings: dict, schema_props: dict) -> dict | None:
    explicit = settings.get("args") if isinstance(settings.get("args"), dict) else {}
    synonyms = _TARGET.get(target, (target, (), {}, {}))[2]
    out: dict = {}
    for key, value in args.items():
        new = explicit.get(key)
        if not new:
            low = re.sub(r"[\s\-]+", "_", str(key).lower())
            new = key if key in schema_props else next((t for t, names in synonyms.items() if low in names), None)
        if not new or new not in schema_props or new in out:
            continue
        if schema_props[new].get("type") == "string" and isinstance(value, list):
            value = str(value[0]) if value else ""
        if schema_props[new].get("type") == "integer" and isinstance(value, str) and value.strip().isdigit():
            value = int(value)
        out[new] = value
    fixed = {**_TARGET.get(target, ("", (), {}, {}))[3], **(settings.get("fest") or {})}
    for key, value in fixed.items():
        out.setdefault(key, value)
    return out


def apply(example: dict, mapping: dict | str | None = None, only_mapped: bool = False,
          keywords: list[str] | None = None, aegis: dict[str, dict] | None = None) -> dict | None:
    """Werkzeugnamen auf Ægis abbilden, nach Stichwörtern filtern. ``None`` = Beispiel fällt weg."""
    extra = example.get("extra")
    calls = [c for s in (extra or {}).get("steps", []) if s.get("role") == "assistant" for c in s.get("calls") or []]
    if keywords:
        words = [w.lower() for w in keywords if w.strip()]
        names = [c["name"] for c in calls] + [t["name"] for t in (extra or {}).get("tools", [])]
        haystack = " ".join(names).lower() if extra else ""
        if not any(w in haystack for w in words):
            return None
    if not extra or not mapping:
        return None if only_mapped and calls else example
    aegis = aegis if aegis is not None else _aegis_schemas()
    renamed: dict[str, str] = {}
    for call in calls:
        target, settings = _target_for(call["name"], mapping)
        if target and target in aegis:
            renamed[call["name"]] = target
        elif only_mapped:
            return None
    for tool in extra.get("tools") or []:
        target, _settings = _target_for(tool["name"], mapping)
        if target and target in aegis:
            renamed.setdefault(tool["name"], target)
    # Angaben umbenennen; fehlt danach eine Pflichtangabe, passt die Zuordnung nicht: bei „auto“ bleibt der fremde
    # Name stehen, bei einer ausdrücklichen Zuordnung fällt das Beispiel weg (lieber keins als ein falscher Aufruf)
    new_args: dict[int, dict] = {}
    for call in calls:
        target = renamed.get(call["name"])
        if not target:
            continue
        name = call["name"]
        explicit = isinstance(mapping, dict) and (name in mapping or any(
            safe_name(k) == name for k in mapping if k != "*"))
        _t, settings = _target_for(name, mapping)
        props = aegis[target]["parameters"].get("properties", {})
        args = _rename_args(call.get("arguments") or {}, target, settings, props)
        if any(r not in args for r in aegis[target]["parameters"].get("required", [])):
            if explicit or only_mapped:
                return None
            renamed.pop(name, None)
            continue
        new_args[id(call)] = args
    if not renamed:
        return None if only_mapped and calls else example
    steps = []
    for step in extra["steps"]:
        if step.get("role") == "assistant" and step.get("calls"):
            new_calls = []
            for call in step["calls"]:
                target = renamed.get(call["name"])
                if target and id(call) in new_args:
                    new_calls.append({"name": target, "arguments": new_args[id(call)]})
                else:
                    new_calls.append(call)
            steps.append({**step, "calls": new_calls})
        elif step.get("role") == "tool" and step.get("name") in renamed:
            steps.append({**step, "name": renamed[step["name"]]})
        else:
            steps.append(step)
    tools, seen = [], set()
    for tool in extra.get("tools") or []:
        name = renamed.get(tool["name"], tool["name"])
        if name not in seen:
            tools.append(aegis[name] if name in aegis else tool)
            seen.add(name)
    for name in renamed.values():  # aufgerufen, aber nicht angeboten (Tag-Verläufe): Beschreibung ergänzen
        if name not in seen:
            tools.append(aegis[name])
            seen.add(name)
    response = example["response"]
    if extra.get("endet_mit_aufruf"):
        response = _summary(steps[-1]["calls"])
    return {**example, "response": response, "extra": {**extra, "steps": steps, "tools": tools}}


def fit(example: dict, max_tokens: int, system: str = "") -> dict | None:
    """Zu lange Abläufe passend machen: erst unbenutzte Werkzeug-Beschreibungen weglassen, dann mehrteilige
    Gespräche nach einer abgeschlossenen Antwort beenden. ``None``, wenn nichts passt."""
    from . import dataset as ds  # spät: dataset importiert dieses Modul

    extra = example.get("extra")
    if not extra:
        return example
    if ds.flow_tokens(example, system) <= max_tokens:
        return example
    used = {c["name"] for s in extra["steps"] if s.get("role") == "assistant" for c in s.get("calls") or []}
    unused = [t for t in extra.get("tools") or [] if t["name"] not in used]
    for keep in (3, 1, 0):  # ein paar Ablenk-Werkzeuge behalten: das Modell soll auch richtig auswählen lernen
        slim = {**example, "extra": {**extra, "tools": [t for t in extra["tools"] if t["name"] in used] + unused[:keep]}}
        if ds.flow_tokens(slim, system) <= max_tokens:
            return slim
    if extra.get("endet_mit_aufruf"):
        return None
    steps = slim["extra"]["steps"]
    for i in range(len(steps) - 1, 0, -1):  # an einer Nutzerfrage schneiden: davor steht eine fertige Antwort
        if steps[i].get("role") == "user" and steps[i - 1].get("role") == "assistant" and not steps[i - 1].get("calls"):
            short = {**slim, "response": steps[i - 1]["content"],
                     "extra": {**slim["extra"], "steps": steps[:i - 1]}}
            if ds.flow_tokens(short, system) <= max_tokens:
                return short
    return None


def safe_name(name: str) -> str:
    """Werkzeugnamen, die jede Chat-Vorlage verträgt (Mistral: nur Buchstaben, Ziffern, _ und -, höchstens 64)."""
    return re.sub(r"_+", "_", re.sub(r"[^A-Za-z0-9_\-]", "_", str(name).strip()))[:64].strip("_") or "werkzeug"


def _safe_names(example: dict) -> dict:
    extra = example.get("extra")
    if not extra:
        return example
    for tool in extra.get("tools") or []:
        tool["name"] = safe_name(tool["name"])
    for step in extra.get("steps") or []:
        if step.get("name"):
            step["name"] = safe_name(step["name"])
        for call in step.get("calls") or []:
            call["name"] = safe_name(call["name"])
    if extra.get("endet_mit_aufruf") and extra.get("steps"):
        example["response"] = _summary(extra["steps"][-1]["calls"])
    return example


def convert(row: dict, fmt: dict, options: dict | None = None) -> list[dict]:
    """Eine Zeile → fertige Beispiele samt Zuordnung, Filter und Längen-Anpassung."""
    opts = options or {}
    out = []
    for example in convert_raw(row, fmt, bool(opts.get("gedanken")), str(opts.get("system") or "auto")):
        example = _safe_names(example)
        example = apply(example, opts.get("zuordnung"), bool(opts.get("nur_zugeordnet")), opts.get("filter"),
                        opts.get("_aegis"))
        if example and opts.get("max_tokens"):
            example = fit(example, int(opts["max_tokens"]))
        if example:
            out.append(example)
    return out


def tool_names_in(rows: list[dict], fmt: dict, limit: int = 40) -> list[str]:
    """Welche Werkzeugnamen in diesen Zeilen aufgerufen werden – für den Zuordnungs-Vorschlag."""
    counts: dict[str, int] = {}
    for row in rows:
        for example in convert_raw(row, fmt):
            example = _safe_names(example)
            for step in (example.get("extra") or {}).get("steps", []):
                for call in step.get("calls") or []:
                    counts[call["name"]] = counts.get(call["name"], 0) + 1
    return [n for n, _c in sorted(counts.items(), key=lambda kv: -kv[1])][:limit]


def parse_rows(rows: list[dict], options: dict | None = None) -> list[dict]:
    """Datei-Import: Format an den ersten Zeilen erkennen und alle Zeilen umwandeln."""
    rows = [r for r in rows if isinstance(r, dict)]
    if not rows:
        return []
    formats: dict[frozenset, dict] = {}  # Zeilen gleicher Spalten teilen ein Format – gemischte Dateien gehen auch
    groups: dict[frozenset, list[dict]] = {}
    for row in rows:
        groups.setdefault(frozenset(row), []).append(row)
    for key, members in groups.items():
        formats[key] = detect(list(members[0]), members[:20])
    if not any(f["kind"] for f in formats.values()):
        return []
    out = []
    for row in rows:
        fmt = formats[frozenset(row)]
        if fmt["kind"]:
            out += convert(row, fmt, options)
    return out


def describe(example: dict) -> list[str]:
    """Kurzfassung eines Ablaufs für die Vorschau: „→ web_search(query=…)“, „← …“."""
    lines = []
    for step in (example.get("extra") or {}).get("steps", []):
        if step.get("role") == "assistant" and step.get("calls"):
            lines += ["→ " + _summary([c])[len("Aufruf: "):][:220] for c in step["calls"]]
        elif step.get("role") == "tool":
            content = step.get("content")
            text = content if isinstance(content, str) else json.dumps(content, ensure_ascii=False)
            lines.append("← " + re.sub(r"\s+", " ", text)[:160])
        elif step.get("role") in ("user", "assistant"):
            lines.append(("Nutzer: " if step["role"] == "user" else "Antwort: ") + step["content"][:160])
    return lines[:14]


def tokens(example: dict) -> int:
    from . import dataset as ds

    return ds.flow_tokens(example) if example.get("extra") else estimate_tokens(example["prompt"]) + estimate_tokens(
        example["response"])
