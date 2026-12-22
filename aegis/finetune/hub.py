"""Öffentliche Datensätze von Hugging Face suchen, ansehen und als Trainingsbeispiele übernehmen.

* Suche über die Hub-API (``huggingface.co/api/datasets``), sortiert nach Downloads, optional nur deutschsprachige.
* Vorschau und Import über den Datensatz-Server (``datasets-server.huggingface.co``) – Ægis lädt nur die Zeilen, die es
  übernimmt (100 je Abruf), keine ganzen Archive.
* Das Format erkennt Ægis selbst (``hf_formate``): Chat-Verläufe mit und ohne Werkzeugaufrufe (OpenAI, ShareGPT,
  Hermes, ToolACE, Toucan …), xLAM-Aufrufe, Glaive-Text, Recherche-Verläufe mit Tags (AFM, Search-R1) und
  Frage/Antwort-Spalten in vielen Schreibweisen (auch deutsch). Die Spalten lassen sich auch von Hand zuordnen,
  fremde Werkzeugnamen auf Ægis-Werkzeuge abbilden. Reiner Fließtext passt nicht und wird abgelehnt.
* Hat der Datensatz-Server einen Datensatz nicht aufbereitet, liest Ægis seine JSONL-/JSON-Dateien direkt
  (Parquet nur, wenn ``pyarrow`` installiert ist).
* Gesperrte („gated“) Datensätze gehen nur mit einem Hugging-Face-Schlüssel (Einstellungen → Schlüssel & Zugänge).
"""
from __future__ import annotations

import gzip
import io
import json
import re
from typing import Any

import httpx

from . import hf_formate

API = "https://huggingface.co/api/datasets"
ROWS = "https://datasets-server.huggingface.co"
FILES = "https://huggingface.co/api/datasets/{dataset}/tree/main"
RESOLVE = "https://huggingface.co/datasets/{dataset}/resolve/main/{path}"
FILE_CONFIG = "datei"  # Kennzeichen: Zeilen kommen direkt aus einer Datei, nicht vom Datensatz-Server
PAGE = 100
MAX_IMPORT = 50000
MAX_FILE_BYTES = 300 * 1024 * 1024
PAIRS = hf_formate.PAIRS
CHAT_COLUMNS = hf_formate.CHAT_COLUMNS
SEARCHES = [("Werkzeuge benutzen", "function calling"), ("Recherche-Agenten", "web agent"),
            ("Deep Research", "deep research"), ("OSINT", "osint"),
            ("Deutsch: Anweisungen", "german instruct"), ("Deutsch: Alpaca", "alpaca de"),
            ("Kundenservice", "customer support"), ("IT-Sicherheit", "cybersecurity qa"),
            ("Datenschutz / Recht", "legal qa german"), ("Programmieren", "code instructions")]

# Geprüfte Empfehlungen (Stand 2026-11-30): Spalten, Format und Lizenz auf huggingface.co nachgesehen.
# „gruppe“: werkzeuge = Werkzeuge richtig aufrufen, recherche = mehrstufig im Web recherchieren, osint = Wissen,
# testfragen = Fragen mit belegter Antwort ohne Lösungsweg (zum Prüfen, nicht zum Lernen).
EMPFEHLUNGEN = [
    {"id": "NousResearch/hermes-function-calling-v1", "config": "func_calling", "gruppe": "werkzeuge",
     "titel": "Hermes Function Calling", "lizenz": "Apache-2.0", "umfang": "~1.900 Abläufe je Teil",
     "was": "Aufrufe mit echten Ergebnissen und Schlussantwort (Hermes-Format). Teil „func_calling“ hat ganze "
            "Abläufe, „func_calling_singleturn“ nur den Aufruf."},
    {"id": "Agent-Ark/Toucan-1.5M", "config": "SFT", "gruppe": "recherche", "filter": "search",
     "titel": "Toucan (echte MCP-Werkzeuge)", "lizenz": "Apache-2.0", "umfang": "1,5 Mio. (SFT-Teil 119.000)",
     "was": "Abläufe mit echten Werkzeug-Servern, darunter Websuche (Exa, Brave …). Mit Filter „search“ und "
            "automatischer Zuordnung bleiben die Recherche-Abläufe – als web_search/fetch_webpage."},
    {"id": "PersonalAILab/AFM-WebAgent-SFT-Dataset", "gruppe": "recherche", "titel": "AFM Web-Agent",
     "lizenz": "Apache-2.0", "umfang": "1.000–10.000 Verläufe",
     "was": "Mehrstufige Web-Recherche mit <web_search>/<crawl_page> und Belegen – wird zu web_search/fetch_webpage. "
            "Lang: Länge 8.192 oder 16.384 wählen."},
    {"id": "Team-ACE/ToolACE", "gruppe": "werkzeuge", "titel": "ToolACE", "lizenz": "Apache-2.0",
     "umfang": "~11.000 Gespräche",
     "was": "Mehrteilige Gespräche mit vielen verschiedenen Werkzeugen, Aufrufe in Python-Schreibweise."},
    {"id": "Salesforce/xlam-function-calling-60k", "gruppe": "werkzeuge", "titel": "xLAM 60k",
     "lizenz": "CC-BY-4.0", "umfang": "60.000", "gesperrt": True,
     "was": "Frage → richtige Aufrufe (ohne Ergebnis): lehrt Werkzeugwahl und Angaben. Braucht einen "
            "Hugging-Face-Schlüssel (Zugang auf der Seite bestätigen)."},
    {"id": "interstellarninja/hermes_reasoning_tool_use", "gruppe": "werkzeuge", "titel": "Hermes Reasoning Tool Use",
     "lizenz": "Apache-2.0", "umfang": "51.000",
     "was": "Aufrufe mit Überlegungen davor (<think>), auch mehrere Schritte und „kein Werkzeug nötig“."},
    {"id": "nvidia/When2Call", "config": "train_sft", "gruppe": "werkzeuge", "titel": "When2Call",
     "lizenz": "CC-BY-4.0", "umfang": "15.000",
     "was": "Wann NICHT aufrufen: nachfragen, ablehnen, ohne Werkzeug antworten – gegen erfundene Aufrufe."},
    {"id": "allenai/Dolci-Instruct-SFT-Tool-Use", "gruppe": "werkzeuge", "titel": "Dolci Tool Use (AllenAI)",
     "lizenz": "nicht angegeben (AllenAI: meist ODC-BY) – vor Verkauf prüfen", "umfang": "227.000",
     "was": "Große Mischung mehrteiliger Abläufe mit Ergebnissen."},
    {"id": "glaiveai/glaive-function-calling-v2", "gruppe": "werkzeuge", "titel": "Glaive Function Calling v2",
     "lizenz": "Apache-2.0", "umfang": "113.000", "was": "Klassiker: Aufrufe und Ablehnungen in Textform."},
    {"id": "Salesforce/APIGen-MT-5k", "gruppe": "werkzeuge", "titel": "APIGen-MT (mehrteilig)",
     "lizenz": "CC-BY-NC-4.0 – nur nicht-kommerziell", "umfang": "5.000",
     "was": "Lange Kundendienst-Abläufe mit Regeln, Rückfragen und mehreren Aufrufen."},
    {"id": "SZLHOLDINGS/killinchu-osint-sft-api-v1", "gruppe": "osint", "titel": "OSINT-Methodik (Fragen)",
     "lizenz": "MIT", "umfang": "< 1.000", "was": "OSINT-Grundlagen wie Quellen-Triangulation – Wissen, keine Abläufe."},
    {"id": "Trendyol/Trendyol-Cybersecurity-Instruction-Tuning-Dataset", "gruppe": "osint",
     "titel": "Cybersecurity Instruction Tuning", "lizenz": "Apache-2.0", "umfang": "53.000",
     "was": "Fragen und Antworten zu IT-Sicherheit und Threat Intelligence."},
    {"id": "PersonalAILab/TaskCraft", "gruppe": "testfragen", "titel": "TaskCraft", "lizenz": "MIT",
     "umfang": "10.000–100.000", "was": "Recherche-Aufgaben mit belegter Antwort – als Testfragen übernehmen."},
    {"id": "callanwu/WebWalkerQA", "gruppe": "testfragen", "titel": "WebWalkerQA", "lizenz": "Apache-2.0",
     "umfang": "10.000–100.000", "was": "Fragen, deren Antwort tief in einer Website steckt – als Testfragen."},
    {"id": "inclusionAI/ASearcher-train-data", "gruppe": "testfragen", "titel": "ASearcher", "lizenz": "Apache-2.0",
     "umfang": "35.000", "was": "Mehrstufige Suchfragen mit Antwort – als Testfragen oder fürs Präferenztraining."},
]
GRUPPEN = {"werkzeuge": "Werkzeuge benutzen", "recherche": "Recherchieren (Web-Abläufe)", "osint": "OSINT-Wissen",
           "testfragen": "Testfragen (Antwort ohne Lösungsweg)"}

# Hugging Face sucht nur in Kennungen (meist englisch) – häufige deutsche Begriffe werden übersetzt
WORDS = {"kundenservice": "customer support", "kundendienst": "customer support", "support": "support",
         "it-sicherheit": "cybersecurity", "sicherheit": "security", "cybersicherheit": "cybersecurity",
         "medizin": "medical", "gesundheit": "health", "recht": "legal", "jura": "legal", "datenschutz": "privacy",
         "programmieren": "code", "programmierung": "code", "anweisungen": "instruct", "befehle": "instruct",
         "mathe": "math", "mathematik": "math", "finanzen": "finance", "steuern": "tax", "chat": "chat",
         "fragen": "qa", "frage-antwort": "qa", "übersetzung": "translation", "zusammenfassung": "summarization",
         "deutsch": "german", "dialoge": "dialog", "gespräche": "conversations", "bildung": "education"}
FILLER = {"thema", "zum", "zur", "zu", "für", "über", "der", "die", "das", "und", "datensätze", "datensatz"}


def translate(query: str) -> str:
    words = [w for w in re.split(r"\s+", (query or "").strip().lower()) if w and w not in FILLER]
    return " ".join(WORDS.get(w, w) for w in words)[:100]


class HubError(Exception):
    """Verständliche Meldung für die Oberfläche."""


def _check_id(dataset: str) -> str:
    dataset = (dataset or "").strip().strip("/")
    dataset = re.sub(r"^https?://huggingface\.co/datasets/", "", dataset)
    dataset = dataset.split("?")[0].strip("/")
    if not re.fullmatch(r"[\w.\-]+(/[\w.\-]+)?", dataset) or any(set(p) <= {"."} for p in dataset.split("/")):
        raise HubError("Bitte eine Hugging-Face-Kennung wie „mayflowergmbh/dolly-15k_de“ angeben.")
    return dataset


def _client(transport: Any, token: str = "") -> httpx.AsyncClient:
    headers = {"User-Agent": "Aegis/1.0 (Datensatz-Suche fuer eigenes Feintuning)"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    return httpx.AsyncClient(timeout=httpx.Timeout(25, connect=8), transport=transport, headers=headers,
                             follow_redirects=True)


async def _get(client: httpx.AsyncClient, url: str, params: dict | None = None) -> Any:
    response = await _fetch(client, url, params)
    try:
        return response.json()
    except ValueError as exc:
        raise HubError("Hugging Face hat keine lesbare Antwort geschickt.") from exc


async def _fetch(client: httpx.AsyncClient, url: str, params: dict | None = None) -> httpx.Response:
    try:
        response = await client.get(url, params=params)
    except httpx.HTTPError as exc:
        raise HubError(f"Hugging Face ist nicht erreichbar ({exc.__class__.__name__}).") from exc
    if response.status_code in (401, 403):
        raise HubError("Dieser Datensatz ist gesperrt (Zugang auf huggingface.co beantragen) oder braucht einen "
                       "Hugging-Face-Schlüssel – Einstellungen → Schlüssel & Zugänge.")
    if response.status_code == 404:
        raise HubError("Diesen Datensatz gibt es nicht oder der Datensatz-Server hat ihn (noch) nicht aufbereitet.")
    if response.status_code == 429:
        raise HubError("Hugging Face meldet zu viele Anfragen – bitte in einer Minute noch einmal.")
    if response.status_code >= 400:
        try:
            detail = response.json().get("error", "")
        except ValueError:
            detail = ""
        raise HubError(f"Hugging Face antwortet mit Status {response.status_code}{f': {detail}' if detail else ''}.")
    return response


def _tags(item: dict, prefix: str) -> list[str]:
    return [t.split(":", 1)[1] for t in item.get("tags") or [] if isinstance(t, str) and t.startswith(prefix + ":")]


def _size(item: dict) -> str:
    sizes = _tags(item, "size_categories")
    if not sizes:
        return ""
    size = sizes[0]  # z. B. „10K<n<100K“, „n<1K“, „n>1T“
    return size.replace("<n<", " – ").replace("n<", "< ").replace("n>", "> ")


async def search(query: str, german: bool = False, limit: int = 20, *, transport: Any = None, token: str = "") -> list[dict]:
    params: dict[str, Any] = {"search": translate(query), "limit": max(1, min(int(limit or 20), 50)),
                              "sort": "downloads", "direction": -1, "full": "true"}
    if german:
        params["filter"] = "language:de"
    async with _client(transport, token) as client:
        items = await _get(client, API, params)
    out = []
    for item in items if isinstance(items, list) else []:
        if item.get("private") or item.get("disabled"):
            continue
        card = item.get("cardData") or {}
        description = (item.get("description") or card.get("pretty_name") or "").strip()
        out.append({"id": item.get("id", ""), "downloads": item.get("downloads", 0), "likes": item.get("likes", 0),
                    "gated": bool(item.get("gated")), "languages": _tags(item, "language")[:6],
                    "license": (_tags(item, "license") or [str(card.get("license") or "")])[0],
                    "size": _size(item), "tasks": _tags(item, "task_categories")[:3],
                    "description": re.sub(r"\s+", " ", description)[:300],
                    "updated": item.get("lastModified", "")})
    return out


async def splits(dataset: str, *, transport: Any = None, token: str = "") -> list[dict]:
    dataset = _check_id(dataset)
    async with _client(transport, token) as client:
        data = await _get(client, f"{ROWS}/splits", {"dataset": dataset})
    return [{"config": s["config"], "split": s["split"]} for s in data.get("splits") or []]


# --- Format erkennen (Einzelheiten in ``hf_formate``) ----------------------------------------------------------
def detect(columns: list[str], rows: list[dict] | None = None) -> dict:
    return hf_formate.detect(columns, rows)


def convert(row: dict, fmt: dict, options: dict | None = None) -> list[dict]:
    return hf_formate.convert(row, fmt, options)


# --- Dateien direkt lesen, wenn der Datensatz-Server nicht hilft --------------------------------------------------
DATA_EXT = (".jsonl", ".json", ".jsonl.gz", ".json.gz", ".parquet")


async def files(dataset: str, client: httpx.AsyncClient) -> list[dict]:
    """Datendateien im Repository (größte zuerst, „train“ bevorzugt)."""
    items = await _get(client, FILES.format(dataset=dataset), {"recursive": "true"})
    out = [{"path": i["path"], "size": int(i.get("size") or (i.get("lfs") or {}).get("size") or 0)}
           for i in items if isinstance(i, dict) and i.get("type") == "file" and i.get("path", "").lower().endswith(DATA_EXT)]
    out.sort(key=lambda f: ("train" not in f["path"].lower(), "test" in f["path"].lower(), -f["size"]))
    return out


def _parquet_rows(data: bytes, offset: int, length: int) -> list[dict]:
    try:
        import pyarrow.parquet as pq  # optional – auf dem Pi meist nicht installiert
    except ImportError as exc:
        raise HubError("Dieser Datensatz liegt nur als Parquet vor und der Datensatz-Server hat ihn nicht "
                       "aufbereitet. Ægis braucht dafür das Paket „pyarrow“ – oder die Datei als JSONL "
                       "importieren.") from exc
    table = pq.read_table(io.BytesIO(data))
    return table.slice(offset, length).to_pylist()


async def file_rows(dataset: str, path: str, offset: int, length: int, client: httpx.AsyncClient) -> dict:
    """Zeilen ``offset`` … ``offset+length`` einer Datendatei – JSONL wird gestreamt, nicht ganz geladen."""
    url = RESOLVE.format(dataset=dataset, path=path)
    low = path.lower()
    rows: list[dict] = []
    if low.endswith(".jsonl"):
        try:
            async with client.stream("GET", url) as response:
                if response.status_code >= 400:
                    raise HubError(f"Die Datei {path} ließ sich nicht laden (Status {response.status_code}).")
                n = 0
                async for line in response.aiter_lines():
                    if not line.strip():
                        continue
                    if n >= offset:
                        try:
                            value = json.loads(line)
                        except ValueError:
                            value = None
                        if isinstance(value, dict):
                            rows.append(value)
                        if len(rows) >= length:
                            break
                    n += 1
        except httpx.HTTPError as exc:
            raise HubError(f"Hugging Face ist nicht erreichbar ({exc.__class__.__name__}).") from exc
    else:
        response = await _fetch(client, url)
        data = response.content
        if len(data) > MAX_FILE_BYTES:
            raise HubError("Die Datei ist zu groß, um sie ohne den Datensatz-Server zu lesen.")
        if low.endswith(".gz"):
            data = gzip.decompress(data)
        if low.endswith(".parquet"):
            rows = _parquet_rows(data, offset, length)
        elif low.endswith((".jsonl.gz",)):
            lines = [line for line in data.decode("utf-8", "replace").splitlines() if line.strip()]
            rows = [json.loads(line) for line in lines[offset:offset + length]]
        else:
            value = json.loads(data.decode("utf-8", "replace"))
            if isinstance(value, dict):
                value = next((v for v in value.values() if isinstance(v, list)), [value])
            rows = [r for r in value[offset:offset + length] if isinstance(r, dict)]
    columns: list[str] = []
    for r in rows[:20]:
        columns += [k for k in r if k not in columns]
    return {"rows": [{"row": r} for r in rows], "features": [{"name": c} for c in columns], "num_rows_total": 0}


async def rows(dataset: str, config: str, split: str, offset: int = 0, length: int = PAGE, *, transport: Any = None,
               token: str = "", client: httpx.AsyncClient | None = None) -> dict:
    dataset = _check_id(dataset)
    if config == FILE_CONFIG:
        if client is not None:
            return await file_rows(dataset, split, max(0, int(offset)), max(1, int(length)), client)
        async with _client(transport, token) as own:
            return await file_rows(dataset, split, max(0, int(offset)), max(1, int(length)), own)
    params = {"dataset": dataset, "config": config, "split": split, "offset": max(0, int(offset)),
              "length": max(1, min(int(length), PAGE))}
    if client is not None:
        return await _get(client, f"{ROWS}/rows", params)
    async with _client(transport, token) as own:
        return await _get(own, f"{ROWS}/rows", params)


async def preview(dataset: str, config: str = "", split: str = "", *, transport: Any = None, token: str = "",
                  spalten: dict | None = None, options: dict | None = None) -> dict:
    """Aufteilungen, erkanntes Format, Gesamtzahl, fünf übersetzte Beispiele – und die Werkzeugnamen samt Vorschlag,
    welches Ægis-Werkzeug dazu passt."""
    dataset = _check_id(dataset)
    note = ""
    try:
        available = await splits(dataset, transport=transport, token=token)
    except HubError as exc:
        if "gesperrt" in str(exc):
            raise
        available, note = [], str(exc)
    if not available or config == FILE_CONFIG:  # Datensatz-Server kennt ihn nicht: Dateien direkt lesen
        async with _client(transport, token) as client:
            found = await files(dataset, client)
        if not found:
            raise HubError(note or "Der Datensatz-Server kennt für diesen Datensatz keine Daten – und es gibt keine "
                                   "JSONL-, JSON- oder Parquet-Dateien.")
        available = [{"config": FILE_CONFIG, "split": f["path"]} for f in found[:30]]
    pick = next((s for s in available if s["config"] == config and s["split"] == split), None) or \
        next((s for s in available if s["config"] == config), None) or \
        next((s for s in available if s["split"] == "train"), None) or available[0]
    data = await rows(dataset, pick["config"], pick["split"], 0, 20, transport=transport, token=token)
    columns = [f["name"] for f in data.get("features") or []]
    raw = [item.get("row") or {} for item in data.get("rows") or []]
    error = ""
    if spalten and spalten.get("art"):
        try:
            fmt = hf_formate.custom(columns, spalten)
        except ValueError as exc:
            fmt, error = detect(columns, raw), str(exc)
    else:
        fmt = detect(columns, raw)
    opts = dict(options or {})
    opts.pop("filter", None)  # Vorschau: Beispiele zeigen, auch wenn der Filter die ersten Zeilen ausschlösse
    examples: list[dict] = []
    for item in raw:
        examples += convert(item, fmt, opts)
        if len(examples) >= 5:
            break
    names = hf_formate.tool_names_in(raw, fmt) if fmt["kind"] else []
    flows = sum(1 for e in examples if e.get("extra"))
    return {"dataset": dataset, "config": pick["config"], "split": pick["split"], "splits": available,
            "columns": columns, "format": fmt, "total": int(data.get("num_rows_total") or 0),
            "from_file": pick["config"] == FILE_CONFIG, "error": error,
            "samples": [{"prompt": e["prompt"][:600], "response": e["response"][:900],
                         "schritte": hf_formate.describe(e), "werkzeuge": len((e.get("extra") or {}).get("tools") or [])}
                        for e in examples[:5]],
            "flows": flows, "tool_names": names, "suggestion": hf_formate.suggest_mapping(names),
            "targets": hf_formate.TARGET_NAMES, "kinds": hf_formate.KIND_LABELS,
            "usable": bool(fmt["kind"]) and bool(examples)}
