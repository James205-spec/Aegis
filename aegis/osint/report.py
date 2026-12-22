"""Ergebnis einer Recherche: Befunde mit Schweregrad, Quellenangaben, Abschnitte, Beziehungsgraph, Zeitreihe."""
from __future__ import annotations

import datetime as dt
import time
from typing import Any

from .sources import SOURCES_BY_ID

SEVERITIES = ("hoch", "mittel", "niedrig", "info", "ok")
PENALTY = {"hoch": 25, "mittel": 10, "niedrig": 3, "info": 0, "ok": 0}
SEVERITY_LABEL = {"hoch": "Hoch", "mittel": "Mittel", "niedrig": "Niedrig", "info": "Hinweis", "ok": "In Ordnung"}


class Report:
    def __init__(self, kind: str, target: str):
        self.kind = kind
        self.target = target
        self.findings: list[dict] = []
        self.sources: list[dict] = []
        self.sections: dict[str, Any] = {}
        self.nodes: dict[str, dict] = {}
        self.edges: list[dict] = []
        self.timeline: dict | None = None
        self.charts: list[dict] = []  # Diagramm-Vorgaben (title, type, labels, series, unit) für agent.charts
        self.errors: list[dict] = []
        self.facts: list[dict] = []
        self.forced_risk: str | None = None
        self.root: str | None = None

    # --- Quellen ------------------------------------------------------------
    def cite(self, source: str, title: str, url: str) -> int:
        """Registriert eine nachprüfbare Fundstelle und liefert ihre Nummer."""
        for item in self.sources:
            if item["url"] == url:
                return item["n"]
        number = len(self.sources) + 1
        self.sources.append({"n": number, "source": source, "source_name": SOURCES_BY_ID[source].name,
                             "title": title[:200], "url": url, "retrieved_at": time.time()})
        return number

    # --- Befunde ------------------------------------------------------------
    def add(self, severity: str, area: str, title: str, detail: str = "", advice: str = "",
            cite: int | list[int] | None = None) -> None:
        assert severity in SEVERITIES, severity
        cites = [cite] if isinstance(cite, int) else list(cite or [])
        self.findings.append({"severity": severity, "area": area, "title": title, "detail": detail,
                              "advice": advice, "sources": cites})

    def fact(self, label: str, value: Any, cite: int | None = None) -> None:
        """Eckdaten für die Kopfzeile des Berichts (z. B. „Registriert seit“)."""
        if value in (None, "", [], {}):
            return
        self.facts.append({"label": label, "value": value, "source": cite})

    def error(self, source: str, message: str) -> None:
        self.errors.append({"source": source, "source_name": SOURCES_BY_ID[source].name, "message": message})

    # --- Graph --------------------------------------------------------------
    def node(self, node_id: str, label: str, kind: str, detail: str = "") -> str:
        if node_id not in self.nodes:
            self.nodes[node_id] = {"id": node_id, "label": label[:80], "kind": kind, "detail": detail[:160]}
        if self.root is None:
            self.root = node_id
        return node_id

    def node_for(self, label: str) -> str | None:
        """Knoten mit dieser Beschriftung (z. B. die Muttergesellschaft zu einem Sanktions-Treffer)."""
        wanted = label.strip().lower()
        return next((n["id"] for n in self.nodes.values() if n["label"].strip().lower() == wanted), None)

    def edge(self, source: str, target: str, label: str) -> None:
        if source == target or any(e["from"] == source and e["to"] == target for e in self.edges):
            return
        self.edges.append({"from": source, "to": target, "label": label})

    # --- Bewertung ----------------------------------------------------------
    def score(self) -> tuple[int, str]:
        penalty = sum(PENALTY[f["severity"]] for f in self.findings)
        score = max(0, 100 - penalty)
        risk = "gering" if score >= 80 else "mittel" if score >= 50 else "hoch"
        if any(f["severity"] == "hoch" for f in self.findings) and risk == "gering":
            risk = "mittel"
        if self.forced_risk:
            risk = self.forced_risk
        return score, risk

    def ordered_findings(self) -> list[dict]:
        rank = {s: i for i, s in enumerate(SEVERITIES)}
        return sorted(self.findings, key=lambda f: rank[f["severity"]])

    def to_dict(self) -> dict:
        score, risk = self.score()
        counts = {s: sum(1 for f in self.findings if f["severity"] == s) for s in SEVERITIES}
        return {"kind": self.kind, "target": self.target, "score": score, "risk": risk, "counts": counts,
                "facts": self.facts, "findings": self.ordered_findings(), "sections": self.sections,
                "graph": {"nodes": list(self.nodes.values()), "root": self.root,
                          "edges": [e for e in self.edges if e["from"] in self.nodes and e["to"] in self.nodes]},
                "timeline": self.timeline, "charts": self.charts, "sources": self.sources, "errors": self.errors}


def summary_line(result: dict) -> str:
    counts = result.get("counts", {})
    parts = [f"{counts[s]} {SEVERITY_LABEL[s].lower()}" for s in ("hoch", "mittel", "niedrig") if counts.get(s)]
    return (f"Risiko {result['risk']} ({result['score']}/100)" + (" – Befunde: " + ", ".join(parts) if parts
                                                                    else " – keine Auffälligkeiten"))


def iso_date(value: str | None) -> str:
    """ISO-Zeitstempel (auch mit Z oder Offset) als JJJJ-MM-TT."""
    if not value:
        return ""
    return str(value)[:10]


def days_between(earlier: str, later: dt.date | None = None) -> int | None:
    try:
        start = dt.date.fromisoformat(iso_date(earlier))
    except ValueError:
        return None
    return ((later or dt.date.today()) - start).days


def german_date(value: str | None) -> str:
    try:
        return dt.date.fromisoformat(iso_date(value)).strftime("%d.%m.%Y")
    except (ValueError, TypeError):
        return value or ""
