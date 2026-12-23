"""Arbeitsbericht im PDF der Akte: wer beauftragt hat, welche Kollegen angefunkt wurden (mit Auftrag und Ergebnis),
alle Arbeitsschritte, Werkzeuge, Tests, Dateien – mit Profilbildern der Mitarbeiter und Grafiken.

Die Profilbilder rendert die Oberfläche als PNG (``team_avatar_png``); fehlt eines, steht ein Monogramm in der Farbe
des Mitarbeiters da. Alles Vektorgrafik bzw. eingebettete PNGs im gemeinsamen Berichtsdesign (aegis/reports).
"""
from __future__ import annotations

import io
import re

from reportlab.lib import colors
from reportlab.lib.units import mm
from reportlab.lib.utils import ImageReader
from reportlab.platypus import Flowable, Spacer, Table, TableStyle

from ..reports import design as D
from ..reports.design import Paragraph  # translates fixed texts for English reports
from ..reports.charts import bars, shares
from ..reports.design import CONTENT_W, INK_2, INK_3, LINE, NAVY, S, SEVERITY_COLOR, hexof
from . import case_text

OK = colors.HexColor("#1baf7a")
BAD = SEVERITY_COLOR["hoch"]
BG = {"nacht": ("#1d2b64", "#3a1c71"), "ozean": ("#0f4c75", "#3282b8"), "wald": ("#134e3a", "#2f7a5b"),
      "sonne": ("#b4532a", "#e8a33d"), "rose": ("#7a2048", "#c94b7b"), "grau": ("#2b2f3a", "#4b5263")}


def _initials(name: str) -> str:
    parts = [x for x in str(name or "?").split() if x]
    return ((parts[0][0] + (parts[-1][0] if len(parts) > 1 else "")) if parts else "?").upper()


def _agent_color(avatar: dict | None) -> colors.Color:
    first = BG.get((avatar or {}).get("background") or "", BG["nacht"])[0]
    return colors.HexColor(first)


def draw_avatar(c, x: float, y: float, size: float, png: bytes | None, name: str, color: colors.Color = NAVY,
                ring: colors.Color | None = None) -> None:
    """Rundes Profilbild (PNG mit transparenten Ecken) oder Monogramm. (x, y) = linke untere Ecke."""
    c.saveState()
    r = size / 2
    if ring is not None:
        c.setFillColor(colors.white)
        c.setStrokeColor(ring)
        c.setLineWidth(1.4)
        c.circle(x + r, y + r, r + 1.2, stroke=1, fill=1)
    drawn = False
    if png:
        try:
            path = c.beginPath()
            path.circle(x + r, y + r, r)
            c.clipPath(path, stroke=0, fill=0)
            c.drawImage(ImageReader(io.BytesIO(png)), x, y, size, size, mask="auto")
            drawn = True
        except Exception:  # noqa: BLE001 – kaputtes Bild: Monogramm
            drawn = False
    if not drawn:
        c.setFillColor(color)
        c.circle(x + r, y + r, r, stroke=0, fill=1)
        c.setFillColor(colors.white)
        c.setFont(D.SERIF_MED, size / 2.6)
        c.drawCentredString(x + r, y + r - size / 7.5, _initials(name))
    c.restoreState()


class AvatarFlow(Flowable):
    def __init__(self, png: bytes | None, name: str, size: float, color: colors.Color = NAVY):
        super().__init__()
        self.png, self.name, self.size, self.color = png, name, size, color

    def wrap(self, avail_w, avail_h):
        return self.size, self.size

    def draw(self):
        draw_avatar(self.canv, 0, 0, self.size, self.png, self.name, self.color)


class TeamFlow(Flowable):
    """Wer hat wen beauftragt: Auftraggeber → Mitarbeiter → angefunkte Kollegen (mit Profilbildern und Pfeilen)."""

    def __init__(self, requester: dict, main: dict, colleagues: list[dict], width: float = CONTENT_W,
                 max_rows: int = 4):
        super().__init__()
        self.requester, self.main, self.colleagues, self.width = requester, main, colleagues[:max_rows], width
        rows = max(1, len(self.colleagues))
        self.height = max(52 * mm, rows * 21 * mm + 12 * mm)

    def wrap(self, avail_w, avail_h):
        return self.width, self.height

    def _node(self, cx: float, cy: float, size: float, node: dict, caption: str) -> None:
        c = self.canv
        draw_avatar(c, cx - size / 2, cy - size / 2, size, node.get("png"), node.get("name", ""),
                    node.get("color") or NAVY, ring=node.get("ring"))
        c.setFillColor(NAVY)
        c.setFont(D.SANS_SEMI, 8.6 if size > 18 * mm else 7.8)
        c.drawCentredString(cx, cy - size / 2 - 4.2 * mm, D.shorten(node.get("name", ""), D.SANS_SEMI, 8.6, 46 * mm))
        c.setFillColor(INK_3)
        c.setFont(D.SANS, 6.6)
        c.drawCentredString(cx, cy - size / 2 - 7.6 * mm, D.shorten(caption, D.SANS, 6.6, 46 * mm))

    def _arrow(self, x1: float, y1: float, x2: float, y2: float, label: str, color: colors.Color) -> None:
        c = self.canv
        c.saveState()
        c.setStrokeColor(color)
        c.setFillColor(color)
        c.setLineWidth(1.1)
        c.line(x1, y1, x2, y2)
        import math

        angle = math.atan2(y2 - y1, x2 - x1)
        head = 2.4 * mm
        path = c.beginPath()
        path.moveTo(x2, y2)
        path.lineTo(x2 - head * math.cos(angle - 0.42), y2 - head * math.sin(angle - 0.42))
        path.lineTo(x2 - head * math.cos(angle + 0.42), y2 - head * math.sin(angle + 0.42))
        path.close()
        c.drawPath(path, stroke=0, fill=1)
        if label:
            c.setFillColor(INK_2)
            c.setFont(D.SANS, 6.4)
            c.drawCentredString((x1 + x2) / 2, (y1 + y2) / 2 + 1.6 * mm, D.tr(label))
        c.restoreState()

    def draw(self):
        c = self.canv
        c.saveState()
        c.setFillColor(D.SOFT)
        c.roundRect(0, 0, self.width, self.height, 3 * mm, stroke=0, fill=1)
        c.restoreState()
        mid = self.height / 2 + 3 * mm
        big, small = 22 * mm, 15 * mm
        x_req = 22 * mm
        x_main = self.width * (0.48 if self.colleagues else 0.72)
        self._node(x_req, mid, small, self.requester, self.requester.get("caption", ""))
        self._node(x_main, mid, big, self.main, self.main.get("caption", ""))
        self._arrow(x_req + small / 2 + 3 * mm, mid, x_main - big / 2 - 3 * mm, mid, "beauftragt", NAVY)
        if not self.colleagues:
            return
        x_col = self.width - 26 * mm
        n = len(self.colleagues)
        step = (self.height - 12 * mm) / n
        for i, col in enumerate(self.colleagues):
            cy = self.height - 6 * mm - step * (i + 0.5) + 3 * mm
            color = OK if col.get("status") == "fertig" else BAD if col.get("status") == "fehler" else D.ACCENT
            self._arrow(x_main + big / 2 + 3 * mm, mid, x_col - small / 2 - 4 * mm, cy, "funkt an" if i == 0 else "",
                        color)
            self._node(x_col, cy, small, {**col, "ring": color}, col.get("caption", ""))


def _ring_tests(tests: dict | None, size: float = 30 * mm):
    if not tests:
        return None
    total = (tests.get("bestanden") or 0) + (tests.get("fehlgeschlagen") or 0)
    share = round(100 * (tests.get("bestanden") or 0) / total) if total else None
    return D.ring(share, OK if tests.get("ok") else BAD, f"{tests.get('bestanden', 0)} von {total} grün", size, " %")


def _drop_sections(markdown: str, names: tuple[str, ...]) -> str:
    """Abschnitte (## Name … bis zum nächsten ##) aus dem Markdown der Akte entfernen."""
    out, skip = [], False
    for line in markdown.split("\n"):
        if line.startswith("## "):
            skip = line[3:].strip() in names
        elif line.startswith("# "):
            skip = True  # Titel steht auf dem Deckblatt
        if not skip:
            out.append(line)
    text = "\n".join(out)
    return re.sub(r"^\*[^\n]*Minuten\*\s*$", "", text, count=1, flags=re.MULTILINE).strip()


def _status_mark(ok: bool) -> str:
    color = OK if ok else BAD
    return f'<font name="{D.FALLBACK}" color="{hexof(color)}">{"✓" if ok else "✗"}</font>'


def team_nodes(akte: dict, agent: dict, avatars: dict[str, bytes], agents: dict[str, dict]) -> tuple:
    work = (akte.get("data") or {}).get("work") or {}
    req = work.get("requester") or {}

    def node(agent_id: str, name: str, caption: str) -> dict:
        info = agents.get(agent_id) or {}
        return {"name": name, "caption": caption, "png": avatars.get(agent_id), "color": _agent_color(info.get("avatar"))}

    requester = node(req.get("agent_id", ""), req.get("name") or "Auftraggeber",
                     {"auto": "Auto-Modus", "agent": req.get("role") or "Kollege"}.get(req.get("kind"), "Auftraggeber"))
    if req.get("kind") == "auto":
        requester.update(name="Auto-Modus", color=D.ACCENT)
    main = node(agent["id"], agent["name"], agent.get("role") or "KI-Mitarbeiter")
    flows = [node(c.get("agent_id", ""), c.get("agent", ""), {"fertig": "geliefert", "fehler": "nicht geklappt"}.get(
        c.get("status", ""), "arbeitet")) | {"status": c.get("status")} for c in work.get("colleagues") or []]
    return requester, main, flows


def work_story(akte: dict, agent: dict, task: dict, sec: D.Sections, avatars: dict[str, bytes],
               agents: dict[str, dict]) -> list:
    """Kapitel „Team und Auftrag“, „Arbeitsschritte“, „Tests“, „Dateien“ für das PDF der Akte."""
    data = akte.get("data") or {}
    work = data.get("work") or {}
    if not work:
        return []
    story: list = []
    req = work.get("requester") or {}
    steps = work.get("steps") or []
    tools = [s for s in steps if s.get("kind") == "tool"]
    colleagues = work.get("colleagues") or []
    tests = work.get("tests")

    requester, main, flows = team_nodes(akte, agent, avatars, agents)

    # --- Team und Auftrag --------------------------------------------------------------------------------------------
    story += sec.head("Team und Auftrag", "Wer beauftragt hat, wer mitgearbeitet hat und was dabei herauskam")
    story += [D.figure(TeamFlow(requester, main, flows), "Zusammenarbeit in diesem Auftrag"),
              D.callout([D.p(" ".join((req.get("text") or task.get("target") or "").split())[:1400])], "accent",
                        {"auto": "Auto-Modus – selbst gewähltes Arbeitspaket"}.get(req.get("kind"),
                                                                                   f"Auftrag von {req.get('name') or 'Auftraggeber'}")),
              Spacer(1, 5 * mm)]
    for col in colleagues:
        card = _colleague_card(col, agent, avatars, agents)
        story += [card, Spacer(1, 4 * mm)]

    # --- Arbeitsschritte ----------------------------------------------------------------------------------------------
    if tools:
        failed = sum(1 for s in tools if not s.get("ok", True))
        story += sec.head("Arbeitsschritte", f"{len(tools)} Werkzeugaufrufe von {agent['name']}"
                          + (f", {failed} mit Fehler" if failed else " – alle erfolgreich"))
        counts = sorted((work.get("tool_counts") or {}).items(), key=lambda kv: -kv[1])[:8]
        if counts:
            chart = bars({"labels": [k for k, _ in counts], "series": [{"values": [v for _, v in counts]}]},
                         CONTENT_W * 0.62 if tests else CONTENT_W)
            ring = _ring_tests(tests)
            row = Table([[chart, ring]] if ring else [[chart]],
                        colWidths=[CONTENT_W * 0.66, CONTENT_W * 0.34] if ring else [CONTENT_W])
            row.setStyle(TableStyle([("VALIGN", (0, 0), (-1, -1), "MIDDLE"), ("LEFTPADDING", (0, 0), (-1, -1), 0),
                                     ("ALIGN", (-1, 0), (-1, 0), "CENTER")]))
            story += [D.figure(row, "Welche Werkzeuge wie oft · Anteil grüner Tests" if ring else
                               "Welche Werkzeuge wie oft")]
        rows, number = [], 0
        for s in steps[:120]:
            if s.get("kind") == "note":
                rows.append(["", "", Paragraph(f'<i>{D.t(s.get("text", "")[:260])}</i>', S["small"]), ""])
                continue
            number += 1
            rows.append([str(number), Paragraph(_status_mark(s.get("ok", True)), S["small"]),
                         Paragraph(f'<b>{D.t(s.get("label", ""))}</b>' + (f'<br/><font color="{hexof(INK_3)}">'
                                   f'{D.t(s.get("detail", ""))}</font>' if s.get("detail") else ""), S["small"]),
                         f'{s.get("ms", 0) / 1000:.1f} s' if s.get("ms", 0) >= 100 else ""])
        story += [D.data_table(["Nr.", "", "Schritt", "Dauer"], rows, [8, 6, 74, 12])]

    # --- Tests --------------------------------------------------------------------------------------------------------
    if tests:
        story += sec.head("Tests", f"{tests.get('bestanden', 0)} bestanden, {tests.get('fehlgeschlagen', 0)} "
                          "fehlgeschlagen" + (" – alles grün" if tests.get("ok") else ""))
        runs = tests.get("laeufe") or []
        if runs:
            story += [D.data_table(["Testart", "Ergebnis", "Bestanden", "Fehlgeschlagen", "Dauer"],
                                   [[r.get("art", ""), Paragraph(f'{_status_mark(r.get("ok"))} {D.tr("grün" if r.get("ok") else "rot")}',
                                               S["small"]),
                                     str(r.get("bestanden", 0)), str(r.get("fehlgeschlagen", 0)),
                                     f"{r.get('sekunden', 0)} s"] for r in runs], [34, 16, 16, 18, 16])]

    # --- Dateien ------------------------------------------------------------------------------------------------------
    code_info = data.get("code") or {}
    files = code_info.get("files") or []
    if files:
        story += sec.head("Dateien", f"{len(files)} Dateien im Projekt" + (f" – gebaut von {code_info['by']}"
                                                                         if code_info.get("by") else ""))
        sizes: dict[str, int] = {}
        for f in files:
            sizes[f.get("language") or "Sonstige"] = sizes.get(f.get("language") or "Sonstige", 0) + int(f.get("size") or 0)
        if len(sizes) > 1:
            story += [D.figure(shares({"labels": list(sizes), "series": [{"values": [round(v / 1024, 1) for v in
                                                                                   sizes.values()]}], "unit": "KB"},
                                      CONTENT_W), "Sprachen nach Umfang (KB)")]
        story += [D.data_table(["Datei", "Sprache", "Größe"],
                               [[Paragraph(f'<font name="{D.MONO}">{D.t(f["path"])}</font>', S["small"]),
                                 f.get("language") or "–", f"{max(1, round((f.get('size') or 0) / 1024))} KB"]
                                for f in files[:60]], [62, 22, 16])]

    # --- Fragen -------------------------------------------------------------------------------------------------------
    questions = work.get("questions") or []
    if questions:
        story += sec.head("Rückfragen", "Per Telegram und in Ægis gestellt")
        story += [D.data_table(["Frage", "Antwort"], [[q["question"], q.get("answer") or "noch offen"]
                                                      for q in questions], [55, 45])]
    return story


def _colleague_card(col: dict, agent: dict, avatars: dict[str, bytes], agents: dict[str, dict]) -> Table:
    info = agents.get(col.get("agent_id", "")) or {}
    ok = col.get("status") == "fertig"
    color = OK if ok else BAD if col.get("status") == "fehler" else D.ACCENT
    head = Table([[AvatarFlow(avatars.get(col.get("agent_id", "")), col.get("agent", ""), 13 * mm,
                              _agent_color(info.get("avatar"))),
                   [Paragraph(f'<font name="{D.SERIF_MED}" size="12" color="{hexof(NAVY)}">{D.t(col.get("agent", ""))}'
                              f'</font>', S["body"]),
                    Paragraph(D.t(D.tr(col.get("role") or info.get("role") or "") + " · "
                                  + D.tr(f"angefunkt von {col.get('by') or agent['name']}")), S["small"])],
                   Paragraph(D.chip("geliefert" if ok else "nicht geklappt" if col.get("status") == "fehler"
                                    else "arbeitet", color), S["small"])]],
                 colWidths=[16 * mm, CONTENT_W - 16 * mm - 36 * mm, 36 * mm])
    head.setStyle(TableStyle([("VALIGN", (0, 0), (-1, -1), "MIDDLE"), ("LEFTPADDING", (0, 0), (-1, -1), 0)]))
    body: list = [head, Spacer(1, 2.5 * mm),
                  Paragraph(f'<font color="{hexof(INK_3)}">{D.t(D.tr("Auftrag von").upper())} '
                            f'{D.t((col.get("by") or agent["name"]).upper())}</font>', S["label"]),
                  D.p(" ".join((col.get("instruction") or col.get("what") or "").split())[:1200])]
    if col.get("answer"):
        answer = re.sub(r"(?m)^#{1,6}\s*Kurzfazit\s*\n", "", col["answer"]).strip()
        body += [Spacer(1, 2 * mm), Paragraph(f'<font color="{hexof(INK_3)}">{D.t(D.tr("Ergebnis von").upper())} '
                                              f'{D.t(col.get("agent", "").upper())}</font>', S["label"])]
        body += D.markdown_flowables(answer[:2200] + (" …" if len(answer) > 2200 else ""))
    elif col.get("error"):
        body += [Spacer(1, 2 * mm), D.p(f"Nicht geklappt: {col['error']}", "muted")]
    if col.get("files"):
        body += [Spacer(1, 1.5 * mm), Paragraph(f'<font color="{hexof(INK_3)}">{D.tr("Dateien")}:</font> '
                                                + ", ".join(f'<font name="{D.MONO}">{D.t(f)}</font>'
                                                            for f in col["files"][:12]), S["small"])]
    card = Table([[body]], colWidths=[CONTENT_W])
    card.setStyle(TableStyle([("BOX", (0, 0), (-1, -1), 0.5, LINE), ("LINEBEFORE", (0, 0), (0, -1), 2.4, color),
                              ("BACKGROUND", (0, 0), (-1, -1), colors.white), ("LEFTPADDING", (0, 0), (-1, -1), 10),
                              ("RIGHTPADDING", (0, 0), (-1, -1), 10), ("TOPPADDING", (0, 0), (-1, -1), 8),
                              ("BOTTOMPADDING", (0, 0), (-1, -1), 9)]))
    return card


def cover_team(akte: dict, agent: dict, avatars: dict[str, bytes], agents: dict[str, dict] | None = None) -> list:
    """Deckblatt: großes Profilbild des Mitarbeiters mit Name und Rolle, darunter die Eckzahlen."""
    work = (akte.get("data") or {}).get("work") or {}
    stats = (akte.get("data") or {}).get("stats") or {}
    tools = [s for s in work.get("steps") or [] if s.get("kind") == "tool"]
    tests = work.get("tests")
    files = len(((akte.get("data") or {}).get("code") or {}).get("files") or [])

    class Badge(Flowable):
        def wrap(self, avail_w, avail_h):
            return CONTENT_W, 40 * mm

        def draw(self):
            c = self.canv
            c.saveState()
            c.setFillColor(D.SOFT)
            c.roundRect(0, 0, CONTENT_W, 40 * mm, 4 * mm, stroke=0, fill=1)
            draw_avatar(c, 8 * mm, 6 * mm, 28 * mm, avatars.get(agent["id"]), agent["name"],
                        _agent_color(agent.get("avatar")), ring=D.ACCENT)
            c.setFillColor(NAVY)
            c.setFont(D.SERIF_MED, 20)
            c.drawString(44 * mm, 25 * mm, agent["name"])
            c.setFillColor(INK_2)
            c.setFont(D.SANS, 9.4)
            c.drawString(44 * mm, 19 * mm, D.shorten(agent.get("role") or "KI-Mitarbeiter", D.SANS, 9.4, 70 * mm))
            figures = [(f"{stats.get('minutes', 0)}", "Minuten"), (str(len(tools)), "Schritte"),
                       (str(len(work.get("colleagues") or [])), "Kollegen")]
            if files:
                figures.append((str(files), "Dateien"))
            if tests:
                figures.append((f"{tests.get('bestanden', 0)}/{tests.get('bestanden', 0) + tests.get('fehlgeschlagen', 0)}",
                                "Tests grün"))
            x = CONTENT_W - 8 * mm
            for value, label in reversed(figures[-4:]):
                c.setFillColor(NAVY)
                c.setFont(D.SERIF_MED, 17)
                c.drawRightString(x, 21 * mm, value)
                c.setFillColor(INK_3)
                c.setFont(D.SANS, 6.6)
                c.drawRightString(x, 16 * mm, D.tr(label).upper())
                x -= 24 * mm
            c.restoreState()

    out: list = [Badge()]
    if work.get("colleagues"):
        requester, main, flows = team_nodes(akte, agent, avatars, agents or {})
        out += [Spacer(1, 5 * mm), TeamFlow(requester, main, flows, max_rows=2)]
    return out


def kpis(akte: dict) -> list:
    work = (akte.get("data") or {}).get("work") or {}
    stats = (akte.get("data") or {}).get("stats") or {}
    tools = [s for s in work.get("steps") or [] if s.get("kind") == "tool"]
    tests = work.get("tests")
    files = len(((akte.get("data") or {}).get("code") or {}).get("files") or [])
    tiles = [(stats.get("minutes", 0), "Minuten gearbeitet"), (len(tools), "Arbeitsschritte"),
             (len(work.get("colleagues") or []), "Kollegen angefunkt")]
    if files:
        tiles.append((files, "Dateien"))
    if tests:
        total = tests.get("bestanden", 0) + tests.get("fehlgeschlagen", 0)
        tiles.append((f"{tests.get('bestanden', 0)}/{total}", "Tests grün", OK if tests.get("ok") else BAD))
    return [D.kpi_tiles(tiles[:5]), Spacer(1, 4 * mm)]


def result_markdown(akte: dict) -> str:
    return case_text.in_language(_drop_sections(akte.get("markdown") or "", (
        "Kurzfazit", "Auftrag", "Zusammenarbeit", "Arbeitsschritte", "Tests", "Rückfragen", "Arbeitsweise",
        "Dateien im Projekt")))

