"""Benchmark values for the evening report: find them in announcements and compare new models with a reference model.

Rules (never relaxed):

* A value is only used if it appears verbatim in the text it was taken from. An AI model may help to read a page, but
  every number it returns is checked against the text; numbers that are not there are dropped.
* Every value keeps its source (link). Ægis never estimates, averages or extrapolates a score.
* Benchmarks are only compared when name *and* version match (Terminal-Bench 2.0 is not Terminal-Bench 4.0).
"""
from __future__ import annotations

import json
import logging
import re
from dataclasses import dataclass

from ..db import now

log = logging.getLogger("aegis.radar")

DEFAULT_COMPARE = "Claude Opus 5.5"
CACHE_DAYS = 30


@dataclass(frozen=True)
class Family:
    slug: str
    label: str
    pattern: str  # may contain one group: the version
    unit: str = "%"
    version: str = "dot"  # dot: "4" → "4.0" · raw: keep as written (years, ARC-AGI-2)


FAMILIES: tuple[Family, ...] = (
    Family("swe-bench-verified", "SWE-bench Verified", r"SWE[- ]?bench\s+Verified"),
    Family("swe-bench-pro", "SWE-bench Pro", r"SWE[- ]?bench\s+Pro"),
    Family("swe-bench-multilingual", "SWE-bench Multilingual", r"SWE[- ]?bench\s+Multilingual"),
    Family("terminal-bench-science", "Terminal-Bench-Science", r"Terminal[- ]?Bench[- ]Science(?:\s+v?(\d+(?:\.\d+)?))?"),
    Family("terminal-bench", "Terminal-Bench", r"Terminal[- ]?Bench(?![- ]Science)(?:\s+v?(\d+(?:\.\d+)?))?"),
    Family("gpqa-diamond", "GPQA Diamond", r"GPQA(?:[- ]Diamond)?"),
    Family("mmlu-pro", "MMLU-Pro", r"MMLU[- ]Pro"),
    Family("mmmlu", "MMMLU", r"MMMLU"),
    Family("mmmu-pro", "MMMU-Pro", r"MMMU[- ]Pro"),
    Family("mmmu", "MMMU", r"MMMU(?![- ]Pro)"),
    Family("hle", "Humanity's Last Exam", r"(?:Humanity[’']s\s+Last\s+Exam|\bHLE\b)"),
    Family("aime", "AIME", r"\bAIME\s*[’']?(20\d\d|\d\d)\b", version="raw"),
    Family("arc-agi", "ARC-AGI", r"ARC[- ]AGI[- ]?(\d)\b", version="raw"),
    Family("osworld", "OSWorld", r"OSWorld(?:[- ]Verified)?(?:\s+v?(\d+(?:\.\d+)?))?"),
    Family("livecodebench", "LiveCodeBench", r"LiveCodeBench(?:\s+v?(\d+(?:\.\d+)?))?"),
    Family("simpleqa", "SimpleQA", r"SimpleQA(?:[- ]Verified)?"),
    Family("browsecomp", "BrowseComp", r"BrowseComp(?![- ]Plus)"),
    Family("tau2-bench", "τ²-bench", r"(?:τ²|τ2|tau2|tau\^2|τ)[- ]?bench"),
    Family("gdpval", "GDPval", r"GDPval(?:[- ]AA)?(?:\s+v?(\d+(?:\.\d+)?))?", unit=""),
    Family("chartography", "Chartography", r"Chartography"),
    Family("frontiercode", "FrontierCode", r"FrontierCode(?:\s+v?(\d+(?:\.\d+)?))?"),
    Family("cursorbench", "CursorBench", r"CursorBench(?:\s+v?(\d+(?:\.\d+)?))?"),
    Family("automationbench", "AutomationBench", r"AutomationBench"),
    Family("humaneval", "HumanEval", r"HumanEval(?!\+)"),
    Family("aider-polyglot", "Aider Polyglot", r"Aider[- ]Polyglot"),
    Family("mrcr", "MRCR", r"\bMRCR\b(?:\s+v?(\d+(?:\.\d+)?))?"),
    Family("vending-bench", "Vending-Bench", r"Vending[- ]?Bench(?:\s+v?(\d+(?:\.\d+)?))?", unit=""),
)

# Official values of the default comparison model. Source: Anthropic's announcement (22 September 2026), read on
# 13 December 2026. Everything else Ægis looks up itself and keeps in radar_benchmarks.
REFERENCE: dict[str, dict] = {
    "opus 5.5": {
        "name": "Claude Opus 5.5",
        "source": "https://www.anthropic.com/news/claude-opus-5-5",
        "date": "2026-09-22",
        "values": [
            ("terminal-bench-4.0", "Terminal-Bench 4.0", 66.4, "%", ""),
            ("frontiercode-1.1", "FrontierCode 1.1", 54.4, "%", "Main"),
            ("cursorbench-4.0", "CursorBench 4.0", 57.8, "%", ""),
            ("gdpval-2.1", "GDPval-AA 2.1", 1846, "", "Elo"),
            ("automationbench", "AutomationBench", 40.0, "%", ""),
            ("hle", "Humanity's Last Exam", 67.7, "%", "mit Werkzeugen"),
            ("terminal-bench-science-0.1", "Terminal-Bench-Science 0.1", 58.7, "%", ""),
            ("osworld-2.1", "OSWorld 2.1", 81.8, "%", "teilweise gelöst"),
            ("chartography", "Chartography", 89.0, "%", "mit Werkzeugen"),
        ],
    },
}

_NUMBER = re.compile(r"(?<![\d.,])(\d{1,4}(?:[.,]\d{1,2})?)(?![\d])\s*(%|percent|Prozent)?", re.I)
_GAP = re.compile(r"^[\s:=–—\-|()\[\]*,a-zA-Zäöü/]{0,32}?$")


def model_key(name: str) -> str:
    """„Claude Opus 5.5“, „claude-opus-5-5“ and „Opus 5.5“ are the same model."""
    text = (name or "").lower().split("/")[-1]
    text = re.sub(r"(\d)[-_ ](\d)", r"\1.\2", text)
    text = re.sub(r"[^a-z0-9.]+", " ", text)
    text = re.sub(r"^(?:claude|anthropic|openai|google|mistral(?:ai)?)\s+", "", text.strip())
    return re.sub(r"\s+", " ", text).strip()


def _version(family: Family, raw: str | None) -> str:
    if not raw:
        return ""
    raw = raw.strip().lstrip("vV")
    if family.version == "dot" and raw.isdigit():
        return f"{raw}.0"
    return raw


def _key(family: Family, version: str) -> str:
    return f"{family.slug}-{version}" if version else family.slug


def _label(family: Family, version: str) -> str:
    if family.slug == "arc-agi" and version:
        return f"ARC-AGI-{version}"
    return f"{family.label} {version}".strip()


def _plain(text: str) -> str:
    return re.sub(r"\s+", " ", (text or "").replace(" ", " "))


def extract(text: str) -> list[dict]:
    """All benchmark values in a text: the first number right after each benchmark name (first occurrence wins).

    In comparison tables the first column after the name usually belongs to the announced model – that is why the
    report always names the page the value comes from."""
    plain = _plain(text)
    found: dict[str, dict] = {}
    for family in FAMILIES:
        for match in re.finditer(family.pattern, plain, re.I):
            version = _version(family, match.group(1) if match.groups() else None)
            key = _key(family, version)
            if key in found:
                continue
            tail = plain[match.end():match.end() + 60]
            number = _NUMBER.search(tail)
            if not number or not _GAP.match(tail[:number.start()]):
                continue
            value = float(number.group(1).replace(",", "."))
            if family.unit == "%" and not (0 < value <= 100):
                continue
            if family.unit == "" and value < 1:
                continue
            found[key] = {"key": key, "label": _label(family, version), "value": value, "unit": family.unit,
                          "raw": number.group(0).strip(), "note": ""}
    return list(found.values())


def verified(values: list[dict], text: str) -> list[dict]:
    """Keeps only values whose number appears verbatim in the text (protection against invented numbers)."""
    plain = _plain(text)
    out = []
    for item in values:
        try:
            value = float(item.get("value"))
        except (TypeError, ValueError):
            continue
        shown = f"{value:g}"
        variants = {shown, shown.replace(".", ","), f"{value:.1f}", f"{value:.1f}".replace(".", ",")}
        if any(re.search(rf"(?<![\d.,]){re.escape(v)}(?![\d])", plain) for v in variants):
            out.append({**item, "value": value})
    return out


def key_for(name: str) -> tuple[str, str, str]:
    """Benchmark key, label and unit for a free-text benchmark name (e.g. from an AI model)."""
    for family in FAMILIES:
        match = re.search(family.pattern, name or "", re.I)
        if match:
            version = _version(family, match.group(1) if match.groups() else None)
            return _key(family, version), _label(family, version), family.unit
    slug = re.sub(r"[^a-z0-9.]+", "-", (name or "").lower()).strip("-")[:60]
    return slug, (name or "").strip()[:60], "%"


async def extract_with_ai(core, text: str, model: str) -> list[dict]:
    """Optional: lets the summary model read the page. Returns only values that appear verbatim in the text."""
    if not core.get_bool("radar_ai_enabled") or not text.strip():
        return []
    from ..llm import get_provider
    from ..osint.ai import resolve

    target = resolve(core, core.get("radar_ai_model"))
    try:
        provider = get_provider(core, target[0]) if target else None
        if provider is None or not provider.configured:
            return []
    except Exception:  # noqa: BLE001
        return []
    prompt = ("Lies den Text und liste die Benchmark-Ergebnisse des Modells „" + model + "“ auf. Nur Werte, die "
              "wörtlich im Text stehen und eindeutig zu diesem Modell gehören – keine anderen Modelle, nichts "
              "schätzen. Antworte nur mit JSON: [{\"benchmark\": \"Name mit Version\", \"wert\": 12.3, "
              "\"hinweis\": \"z. B. mit Werkzeugen\"}]. Keine Werte: [].\n\nText:\n" + _plain(text)[:12000])
    import asyncio

    try:
        result = await asyncio.wait_for(provider.chat(target[1], [{"role": "user", "content": prompt}],
                                                      temperature=0.0), 40)
    except Exception:  # noqa: BLE001 – without the AI the regular extraction still works
        return []
    raw = (result.text or "").strip()
    match = re.search(r"\[.*\]", raw, re.S)
    try:
        rows = json.loads(match.group(0)) if match else []
    except ValueError:
        return []
    out = []
    for row in rows if isinstance(rows, list) else []:
        if not isinstance(row, dict) or not row.get("benchmark"):
            continue
        key, label, unit = key_for(str(row["benchmark"]))
        out.append({"key": key, "label": label, "value": row.get("wert"), "unit": unit,
                    "note": str(row.get("hinweis") or "")[:40], "raw": str(row.get("wert"))})
    checked = verified(out, text)
    return [r for r in checked if r["unit"] != "%" or 0 < r["value"] <= 100]


def merge(*groups: list[dict]) -> list[dict]:
    seen: dict[str, dict] = {}
    for group in groups:
        for item in group:
            seen.setdefault(item["key"], item)
    return list(seen.values())


# --- Memory of found values --------------------------------------------------------------------------------------
def remember(core, model: str, values: list[dict], source: str) -> None:
    key = model_key(model)
    if not key or not values:
        return
    stamp = now()
    core.db.many(
        "INSERT INTO radar_benchmarks(model, bench, label, value, unit, note, source, found_at) VALUES(?,?,?,?,?,?,?,?) "
        "ON CONFLICT(model, bench) DO UPDATE SET value = excluded.value, label = excluded.label, unit = excluded.unit, "
        "note = excluded.note, source = excluded.source, found_at = excluded.found_at",
        [(key, v["key"], v["label"], float(v["value"]), v.get("unit", ""), v.get("note", ""), v.get("source") or source,
          stamp) for v in values])


def remembered(core, model: str, days: int = CACHE_DAYS) -> list[dict]:
    rows = core.db.q("SELECT * FROM radar_benchmarks WHERE model = ? AND found_at > ? ORDER BY id",
                     (model_key(model), now() - days * 86400))
    return [{"key": r["bench"], "label": r["label"], "value": r["value"], "unit": r["unit"], "note": r["note"],
             "source": r["source"]} for r in rows]


def builtin(model: str) -> dict | None:
    ref = REFERENCE.get(model_key(model))
    if not ref:
        return None
    return {"name": ref["name"], "source": ref["source"], "date": ref["date"], "origin": "offiziell",
            "values": [{"key": k, "label": label, "value": value, "unit": unit, "note": note, "source": ref["source"]}
                       for k, label, value, unit, note in ref["values"]]}


def compare(new: list[dict], reference: list[dict]) -> list[dict]:
    """Rows for the comparison: only benchmarks both models report (same name and version)."""
    ref = {r["key"]: r for r in reference}
    rows = []
    for item in new:
        other = ref.get(item["key"])
        if not other or other.get("unit", "") != item.get("unit", ""):
            continue
        rows.append({"key": item["key"], "label": item["label"], "unit": item.get("unit", ""), "new": item["value"],
                     "ref": other["value"], "delta": round(item["value"] - other["value"], 2),
                     "note": item.get("note") or "", "ref_note": other.get("note") or "",
                     "source": item.get("source", ""),
                     "ref_source": other.get("source", "")})
    return rows
