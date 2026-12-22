"""Tabellen auswerten: Summen, Mittelwerte, Gruppierungen und Filter – exakt gerechnet statt geschätzt.

Die Textextraktion liefert Tabellen (Excel, CSV, Word) als Zeilen der Form
``Spalte A | Spalte B | …``. Dieses Modul liest sie wieder ein und rechnet darauf.
"""
from __future__ import annotations

import re
from statistics import mean

OPERATIONS = {"summe": "Summe", "mittelwert": "Mittelwert", "anzahl": "Anzahl", "min": "Minimum", "max": "Maximum"}
_ALIASES = {"sum": "summe", "avg": "mittelwert", "average": "mittelwert", "mean": "mittelwert",
            "durchschnitt": "mittelwert", "count": "anzahl", "minimum": "min", "maximum": "max"}
_FILTER = re.compile(r"^\s*(.+?)\s*(>=|<=|!=|=|>|<|enthält|enthaelt|contains)\s*(.+?)\s*$", re.IGNORECASE)


class TableError(Exception):
    pass


def to_number(value: str) -> float | None:
    """Liest Zahlen in deutscher und englischer Schreibweise (1.234,50 · 1,234.50 · 12 % · 99 €)."""
    text = re.sub(r"[€$%\s ]|EUR|USD", "", str(value or ""))
    if not text or not re.fullmatch(r"[-+]?[\d.,]+", text) or not re.search(r"\d", text):
        return None
    if "," in text and "." in text:
        text = text.replace(".", "").replace(",", ".") if text.rfind(",") > text.rfind(".") else text.replace(",", "")
    elif "," in text:
        text = text.replace(",", ".") if text.count(",") == 1 and not re.fullmatch(r"[-+]?\d{1,3},\d{3}", text) \
            else text.replace(",", "")
    elif text.count(".") > 1 or re.fullmatch(r"[-+]?\d{1,3}\.\d{3}", text):
        text = text.replace(".", "")
    try:
        return float(text)
    except ValueError:
        return None


def parse_tables(text: str) -> list[dict]:
    """Findet alle Tabellen im Text. Liefert ``{"name", "columns", "rows"}`` je Tabelle."""
    tables: list[dict] = []
    current: dict | None = None
    name = ""
    for raw in text.splitlines():
        line = raw.strip()
        heading = re.match(r"^#\s*(?:Tabellenblatt:\s*)?(.+)$", line)
        if heading:
            name, current = heading.group(1).strip(), None
            continue
        if "|" not in line or re.fullmatch(r"\|?[\s:|-]+\|?", line):
            if not line:
                current = None
            continue
        cells = [c.strip() for c in line.strip("|").split("|")]
        if current is None or len(cells) != len(current["columns"]):
            if current is not None and len(cells) < len(current["columns"]):
                cells += [""] * (len(current["columns"]) - len(cells))  # kurze Zeile auffüllen
                current["rows"].append(cells)
                continue
            columns = [c or f"Spalte {i + 1}" for i, c in enumerate(cells)]
            current = {"name": name or f"Tabelle {len(tables) + 1}", "columns": columns, "rows": []}
            tables.append(current)
            continue
        current["rows"].append(cells)
    return [t for t in tables if t["rows"]]


def _column(table: dict, ref: str) -> int:
    wanted = ref.strip().lower()
    names = [c.lower() for c in table["columns"]]
    if wanted in names:
        return names.index(wanted)
    partial = [i for i, n in enumerate(names) if wanted and wanted in n]
    if len(partial) == 1:
        return partial[0]
    raise TableError(f"Spalte „{ref}“ gibt es nicht. Vorhanden: {', '.join(table['columns'])}")


def _apply_filter(table: dict, rows: list[list[str]], expression: str) -> list[list[str]]:
    for part in re.split(r"\s+(?:und|and)\s+", expression.strip(), flags=re.IGNORECASE):
        match = _FILTER.match(part)
        if not match:
            raise TableError(f"Filter „{part}“ nicht verstanden. Beispiel: Region = Nord und Umsatz > 1000")
        index = _column(table, match.group(1))
        op, wanted = match.group(2).lower(), match.group(3).strip().strip("\"'„“")
        number = to_number(wanted)

        def keep(row: list[str]) -> bool:
            cell = row[index]
            if op in ("enthält", "enthaelt", "contains"):
                return wanted.lower() in cell.lower()
            value = to_number(cell)
            if op in ("=", "!="):
                same = (value == number) if number is not None and value is not None \
                    else cell.strip().lower() == wanted.lower()
                return same if op == "=" else not same
            if value is None or number is None:
                return False
            return {">": value > number, "<": value < number, ">=": value >= number, "<=": value <= number}[op]

        rows = [row for row in rows if keep(row)]
    return rows


def _aggregate(values: list[float], operation: str, count: int) -> float:
    if operation == "anzahl":
        return count
    if not values:
        return 0.0
    return {"summe": sum, "mittelwert": mean, "min": min, "max": max}[operation](values)


def _round(value: float) -> float | int:
    value = round(value, 4)
    return int(value) if value == int(value) else value


def analyze(text: str, table: str | None = None, group_by: str | None = None, value: str | None = None,
            operation: str = "summe", where: str | None = None, limit: int = 20) -> dict:
    tables = parse_tables(text)
    if not tables:
        raise TableError("In der Datei wurde keine Tabelle gefunden.")
    table_name, table = table, tables[0]
    if table_name:
        named = [t for t in tables if table_name.strip().lower() in t["name"].lower()]
        if not named:
            raise TableError(f"Tabelle „{table_name}“ nicht gefunden. Vorhanden: {', '.join(t['name'] for t in tables)}")
        table = named[0]
    operation = _ALIASES.get(operation.strip().lower(), operation.strip().lower())
    if operation not in OPERATIONS:
        raise TableError(f"Unbekannte Auswertung. Möglich: {', '.join(OPERATIONS)}")
    rows = table["rows"]
    if where:
        rows = _apply_filter(table, rows, where)
    out: dict = {"tabelle": table["name"], "spalten": table["columns"], "zeilen_gesamt": len(table["rows"]),
                 "zeilen_ausgewertet": len(rows)}
    if len(tables) > 1:
        out["weitere_tabellen"] = [t["name"] for t in tables if t is not table]
    limit = max(1, min(int(limit or 20), 100))

    if group_by:
        key_index = _column(table, group_by)
        value_index = _column(table, value) if value else None
        if value_index is None and operation != "anzahl":
            raise TableError("Bitte die Spalte angeben, die ausgewertet werden soll (value).")
        groups: dict[str, list] = {}
        for row in rows:
            groups.setdefault(row[key_index] or "(leer)", []).append(row)
        result = []
        for key, members in groups.items():
            numbers = [n for n in (to_number(r[value_index]) for r in members) if n is not None] \
                if value_index is not None else []
            result.append({"gruppe": key, "wert": _round(_aggregate(numbers, operation, len(members))),
                           "zeilen": len(members)})
        result.sort(key=lambda item: -item["wert"])
        out.update(gruppiert_nach=table["columns"][key_index], auswertung=OPERATIONS[operation],
                   spalte=table["columns"][value_index] if value_index is not None else None,
                   ergebnis=result[:limit], gruppen_gesamt=len(result))
        return out

    if value:
        index = _column(table, value)
        numbers = [n for n in (to_number(r[index]) for r in rows) if n is not None]
        out.update(spalte=table["columns"][index], auswertung=OPERATIONS[operation],
                   ergebnis=_round(_aggregate(numbers, operation, len(rows))), zahlenwerte=len(numbers))
        return out

    stats = []
    for index, column in enumerate(table["columns"]):
        numbers = [n for n in (to_number(r[index]) for r in rows) if n is not None]
        if rows and len(numbers) >= max(1, len(rows) * 0.6):
            stats.append({"spalte": column, "summe": _round(sum(numbers)), "mittelwert": _round(mean(numbers)),
                          "min": _round(min(numbers)), "max": _round(max(numbers)), "werte": len(numbers)})
    out.update(zahlenspalten=stats, beispielzeilen=[dict(zip(table["columns"], row)) for row in rows[:5]])
    return out
