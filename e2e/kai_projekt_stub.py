"""Kai und Vera im Oberflächentest „Projekte“: statt eines Sprachmodells arbeiten diese Stellvertreter wie im Betrieb über
die echten Werkzeuge – Kai fragt Vera nach einer Wetter-API (team_kollege), baut eine Wetter-App mit Server und Tests
(code_datei_schreiben, code_tests), stellt Robin eine Frage (team_frage) und schreibt PROJEKT.md fort. Seine
Werkzeugaufrufe landen wie beim Sprachmodell als Arbeitsschritte in der Nachricht – daraus entsteht der Arbeitsbericht.
"""
from __future__ import annotations

import json
import time

from aegis.agent import runner
from aegis.agent.tools import TOOLS_BY_NAME, ToolContext
from aegis.db import now

INDEX = """<!doctype html>
<html lang="de"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>Wetter Hamburg</title><link rel="stylesheet" href="style.css"></head>
<body><main>
<header><div><small>Wetter-App · gebaut von Kai</small><h1 id="ort">Hamburg</h1><p id="jetzt">lädt …</p></div>
<div class="big" id="temp">–</div></header>
__WARN__
<section class="card"><h2>7 Tage</h2><div class="days" id="days"></div></section>
<section class="card"><h2>Temperaturverlauf</h2><canvas id="chart" height="160"></canvas></section>
<footer>Daten: Open-Meteo (Empfehlung von Vera) · __VERSION__</footer>
</main><script src="app.js"></script></body></html>
"""

WARN = '<section class="warn" id="warn" hidden><b>Unwetterwarnung</b><span id="warntext"></span></section>'

STYLE = """:root{--bg:#0d1526;--card:#16213a;--line:#263555;--text:#eef3ff;--muted:#9fb0d3;--acc:#5ec2ff;--warm:#ffb05e}
*{box-sizing:border-box}body{margin:0;font:15px/1.5 system-ui,-apple-system,Segoe UI,Roboto,sans-serif;color:var(--text);
background:radial-gradient(900px 500px at 80% -10%,#1f4b8f 0,transparent 60%),var(--bg)}
main{max-width:860px;margin:0 auto;padding:22px 18px 40px;display:grid;gap:14px}
header{display:flex;justify-content:space-between;align-items:center;gap:12px}header small{color:var(--acc);font-weight:700;
letter-spacing:.06em;text-transform:uppercase;font-size:11px}h1{margin:2px 0;font-size:30px}header p{margin:0;color:var(--muted)}
.big{font-size:64px;font-weight:200;letter-spacing:-.04em}
.card{background:var(--card);border:1px solid var(--line);border-radius:18px;padding:14px 16px}.card h2{margin:0 0 10px;font-size:14px;color:var(--muted)}
.days{display:grid;grid-template-columns:repeat(7,1fr);gap:8px}.day{text-align:center;padding:10px 4px;border-radius:12px;background:#0f1930}
.day b{display:block;font-size:13px;color:var(--muted)}.day i{font-style:normal;font-size:22px;display:block;margin:4px 0}
.day span{font-size:13px}.day span em{color:var(--muted);font-style:normal}
canvas{width:100%;display:block}.warn{display:flex;gap:10px;align-items:center;padding:12px 14px;border-radius:14px;
background:linear-gradient(90deg,#7a2a12,#a3461b);border:1px solid #d0703d}.warn b{white-space:nowrap}
footer{color:var(--muted);font-size:12px;text-align:center}
@media(max-width:560px){.days{grid-template-columns:repeat(4,1fr)}.big{font-size:48px}}
"""

APP = """const ICON = { sonne: '☀', wolke: '☁', regen: '🌧', gewitter: '⛈', schnee: '❄' };
async function load() {
  const res = await fetch('/api/wetter?ort=Hamburg');
  const data = await res.json();
  document.getElementById('temp').textContent = `${Math.round(data.jetzt.temp)}°`;
  document.getElementById('jetzt').textContent = `${data.jetzt.text} · Wind ${data.jetzt.wind} km/h`;
  document.getElementById('days').innerHTML = data.tage.map((d) =>
    `<div class="day"><b>${d.tag}</b><i>${ICON[d.symbol] || '·'}</i><span>${d.max}° <em>${d.min}°</em></span></div>`).join('');
  const warn = document.getElementById('warn');
  if (warn && data.warnung) { warn.hidden = false; document.getElementById('warntext').textContent = data.warnung; }
  draw(data.tage);
}
function draw(days) {
  const c = document.getElementById('chart'); const w = c.width = c.clientWidth * 2; const h = c.height = 320;
  const g = c.getContext('2d'); const all = days.flatMap((d) => [d.min, d.max]);
  const lo = Math.min(...all) - 2; const hi = Math.max(...all) + 2;
  const x = (i) => 40 + i * (w - 80) / (days.length - 1); const y = (v) => h - 30 - (v - lo) / (hi - lo) * (h - 60);
  for (const [key, color] of [['max', '#ffb05e'], ['min', '#5ec2ff']]) {
    g.strokeStyle = color; g.lineWidth = 5; g.beginPath();
    days.forEach((d, i) => (i ? g.lineTo(x(i), y(d[key])) : g.moveTo(x(i), y(d[key])))); g.stroke();
    g.fillStyle = color; g.font = '24px system-ui';
    days.forEach((d, i) => { g.beginPath(); g.arc(x(i), y(d[key]), 7, 0, 7); g.fill(); g.fillText(`${d[key]}°`, x(i) - 16, y(d[key]) - 14); });
  }
}
load();
"""

SERVER = """import json, os
from http.server import BaseHTTPRequestHandler, HTTPServer
from wetter import vorhersage

class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        if self.path.startswith('/api/wetter'):
            body, kind = json.dumps(vorhersage('Hamburg')).encode(), 'application/json'
        else:
            name = self.path.split('?')[0].strip('/') or 'index.html'
            if name not in ('index.html', 'style.css', 'app.js'):
                self.send_error(404); return
            body = open(name, 'rb').read()
            kind = {'html': 'text/html', 'css': 'text/css', 'js': 'text/javascript'}[name.rsplit('.', 1)[1]]
        self.send_response(200); self.send_header('Content-Type', kind + '; charset=utf-8'); self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):
        pass

HTTPServer(('127.0.0.1', int(os.environ.get('PORT', 8000))), Handler).serve_forever()
"""

WETTER = """\"\"\"Vorhersage im Format von Open-Meteo (im Test ohne Internet: feste Werte).\"\"\"
TAGE = ['Mo', 'Di', 'Mi', 'Do', 'Fr', 'Sa', 'So']
WERTE = [(12, 6, 'wolke'), (14, 7, 'sonne'), (11, 5, 'regen'), (9, 4, 'gewitter'), (10, 3, 'regen'), (13, 6, 'sonne'), (15, 8, 'sonne')]


def vorhersage(ort: str) -> dict:
    tage = [{'tag': t, 'max': mx, 'min': mn, 'symbol': s} for t, (mx, mn, s) in zip(TAGE, WERTE)]
    return {'ort': ort, 'jetzt': {'temp': 11.4, 'text': 'leicht bewölkt', 'wind': 18}, 'tage': tage,
            'warnung': __WARNUNG__}


def spanne(tage: list[dict]) -> tuple[int, int]:
    return min(t['min'] for t in tage), max(t['max'] for t in tage)
"""

TESTS = """import unittest
from wetter import spanne, vorhersage


class WetterTest(unittest.TestCase):
    def test_sieben_tage(self):
        self.assertEqual(len(vorhersage('Hamburg')['tage']), 7)

    def test_spanne(self):
        self.assertEqual(spanne(vorhersage('Hamburg')['tage']), (3, 15))

    def test_jetzt(self):
        self.assertIn('temp', vorhersage('Hamburg')['jetzt'])

    def test_symbole(self):
        self.assertTrue(all(t['symbol'] for t in vorhersage('Hamburg')['tage']))
__EXTRA__
"""

EXTRA = """
    def test_warnung(self):
        self.assertIn('Sturm', vorhersage('Hamburg')['warnung'])
"""

NOTES = """# Wetter-App

Wetter für Hamburg: aktuelle Temperatur, 7-Tage-Vorschau, Temperaturverlauf__WARNNOTE__.

## Stand
- Daten im Format von Open-Meteo (Vera: kostenlos, ohne Schlüssel, CC BY 4.0)
- Server: `python server.py` (hört auf PORT), Localhost in Ægis
- Tests: tests/test_wetter.py (__COUNT__ Tests)

## Ideen
- Standort wählen, mehrere Orte merken
- Niederschlagsradar

## Offene Punkte
- Celsius oder Fahrenheit? (bei Robin nachgefragt)
"""

VERA_ANSWER = """## Kurzfazit
Für eine Wetter-App ohne Schlüssel ist **Open-Meteo** die beste Wahl: kostenlos, 16 Tage Vorhersage, stündliche Werte, CC BY 4.0.

## Vergleich
| Dienst | Schlüssel | Vorhersage | Warnungen | Lizenz |
|---|---|---|---|---|
| Open-Meteo | nein | 16 Tage | nein | CC BY 4.0 |
| Bright Sky (DWD) | nein | 10 Tage | ja (DWD) | frei |
| OpenWeatherMap | ja | 8 Tage | ja | 1.000 Aufrufe/Tag |

## Empfehlung
- Vorhersage von Open-Meteo, Unwetterwarnungen von Bright Sky (Deutscher Wetterdienst)
- Quelle in der App nennen (Lizenzpflicht)
"""


def install(core) -> None:
    real = runner.run_agent
    reports: dict[str, dict] = {}

    async def run_agent(core_, user, conv_id, prompt, *args, **kwargs):
        agent_id = core_.db.val("SELECT agent_id FROM conversations WHERE id = ?", (conv_id,))
        if agent_id == "vera" and "Kai" in prompt and "Wetter" in prompt:
            await _steps(core_, conv_id, [("web_search", "Websuche", {"query": "Wetter API kostenlos ohne Schlüssel"}),
                                          ("fetch_webpage", "Webseite lesen", {"url": "https://open-meteo.com/en/docs"}),
                                          ("fetch_webpage", "Webseite lesen", {"url": "https://brightsky.dev"})])
            return {"content": VERA_ANSWER, "meta": {}}
        if agent_id == "kai" and conv_id in reports:  # weitere Runden (aegis/team/coder.py): alles schon fertig
            if "Arbeitsbericht" in prompt:
                return reports[conv_id]
            return {"content": "FERTIG", "meta": {}}
        if agent_id != "kai" or ("im Projekt" not in prompt and "für dein Projekt" not in prompt):
            return await real(core_, user, conv_id, prompt, *args, **kwargs)
        reports[conv_id] = await _kai(core_, user, conv_id, prompt)
        return reports[conv_id]

    runner.run_agent = run_agent


async def _steps(core, conv_id: str, items: list[tuple[str, str, dict]]) -> None:
    steps = [{"kind": "tool", "name": n, "label": label, "args": args, "ok": True, "ms": 900 + 300 * i, "result": ""}
             for i, (n, label, args) in enumerate(items)]
    core.db.x("INSERT INTO messages(conversation_id, role, content, meta, created_at) VALUES(?,?,?,?,?)",
              (conv_id, "assistant", "…", json.dumps({"steps": steps}), now()))


async def _kai(core, user, conv_id: str, prompt: str) -> dict:
    ctx = ToolContext(core=core, user=user, conversation_id=conv_id, channel="auftrag")
    steps: list[dict] = []
    auto = "Auto-Modus" in prompt

    async def tool(name: str, **kwargs):
        started = time.time()
        result = await TOOLS_BY_NAME[name].handler(ctx, **kwargs)
        steps.append({"kind": "tool", "name": name, "label": TOOLS_BY_NAME[name].label, "args": kwargs,
                      "ok": not (isinstance(result, dict) and result.get("ok") is False),
                      "ms": int((time.time() - started) * 1000) + 120, "result": json.dumps(result, ensure_ascii=False)[:200]})
        return result

    def note(text: str) -> None:
        steps.append({"kind": "note", "text": text})

    await tool("code_dateien")
    await tool("code_datei_lesen", pfad="PROJEKT.md")
    warn = auto
    if not auto:
        note("Für die Daten brauche ich eine verlässliche Wetter-API – Vera soll recherchieren.")
        answer = await tool("team_kollege", mitarbeiter="Vera", auftrag="Welche Wetter-APIs sind kostenlos, ohne "
                            "Schlüssel nutzbar und liefern eine 7-Tage-Vorhersage? Bitte mit Lizenz und Grenzen – für "
                            "die Wetter-App im Projekt.")
        note("Vera empfiehlt Open-Meteo (ohne Schlüssel) und Bright Sky für Warnungen. Ich baue darauf auf."
             if answer.get("ok") else "Vera konnte nicht liefern – ich nehme Open-Meteo.")
    else:
        note("Auto-Runde: Ich nehme mir Unwetterwarnungen vor – steht in PROJEKT.md unter Ideen von Vera.")
    version = "Version 2 · mit Unwetterwarnungen" if warn else "Version 1"
    await tool("code_datei_schreiben", pfad="index.html",
               inhalt=INDEX.replace("__WARN__", WARN if warn else "").replace("__VERSION__", version))
    await tool("code_datei_schreiben", pfad="style.css", inhalt=STYLE)
    await tool("code_datei_schreiben", pfad="app.js", inhalt=APP)
    await tool("code_datei_schreiben", pfad="wetter.py", inhalt=WETTER.replace(
        "__WARNUNG__", "'Sturmböen bis 75 km/h am Donnerstag (DWD)'" if warn else "None"))
    await tool("code_datei_schreiben", pfad="server.py", inhalt=SERVER)
    await tool("code_datei_schreiben", pfad="tests/__init__.py", inhalt="")
    # erster Testlauf mit einem Fehler, dann korrigiert – so sieht es im Betrieb oft aus
    await tool("code_datei_schreiben", pfad="tests/test_wetter.py",
               inhalt=TESTS.replace("(3, 15)", "(4, 15)").replace("__EXTRA__", EXTRA if warn else ""))
    await tool("code_tests")
    note("Ein Test war falsch (tiefster Wert ist 3 °C, nicht 4 °C) – korrigiert.")
    await tool("code_datei_schreiben", pfad="tests/test_wetter.py", inhalt=TESTS.replace("__EXTRA__", EXTRA if warn else ""))
    tests = await tool("code_tests")
    await tool("code_ausfuehren", pfad="wetter.py")
    if not auto:
        await tool("team_frage", frage="Soll die Wetter-App Celsius oder Fahrenheit zeigen – oder umschaltbar?")
    await tool("code_datei_schreiben", pfad="PROJEKT.md", inhalt=NOTES.replace(
        "__WARNNOTE__", ", Unwetterwarnungen des DWD" if warn else "").replace("__COUNT__", str(tests.get("bestanden", 0))))
    core.db.x("INSERT INTO messages(conversation_id, role, content, meta, created_at) VALUES(?,?,?,?,?)",
              (conv_id, "assistant", "…", json.dumps({"steps": steps}, ensure_ascii=False), now()))
    if auto:
        content = ("## Kurzfazit\nAuto-Runde: Die Wetter-App zeigt jetzt Unwetterwarnungen des DWD als auffälliges Banner "
                   f"über der Vorschau. {tests.get('bestanden', 0)} Tests grün.\n\n## Was ich gemacht habe\n- Warnung in "
                   "`wetter.py` ergänzt (Format von Bright Sky)\n- Banner in `index.html`, Logik in `app.js`\n- Test "
                   "`test_warnung` dazu\n\n## Start\n`python server.py` – in Ægis über Localhost.\n\n## Getestet\n"
                   f"{tests.get('bestanden', 0)} von {tests.get('bestanden', 0) + tests.get('fehlgeschlagen', 0)} grün.")
    else:
        content = ("## Kurzfazit\nDie Wetter-App zeigt die aktuelle Temperatur, eine 7-Tage-Vorschau und den "
                   "Temperaturverlauf als Diagramm. Daten im Format von Open-Meteo – Empfehlung von Vera. "
                   f"{tests.get('bestanden', 0)} Tests grün.\n\n## Was ich gemacht habe\n- Vera nach einer Wetter-API "
                   "gefragt: Open-Meteo, ohne Schlüssel\n- Oberfläche (`index.html`, `style.css`), Logik und Diagramm "
                   "(`app.js`)\n- Kleiner Server (`server.py`) mit `/api/wetter`\n- Tests in `tests/test_wetter.py`\n\n"
                   "## Dateien\n- `index.html` – Oberfläche\n- `app.js` – Daten laden, Karten, Diagramm\n- `wetter.py` – "
                   "Vorhersage\n- `server.py` – Server auf PORT\n\n## Start\n`python server.py` – in Ægis über Localhost.\n\n"
                   f"## Getestet\n{tests.get('bestanden', 0)} von {tests.get('bestanden', 0) + tests.get('fehlgeschlagen', 0)} "
                   "grün (unittest).\n\n## Offene Punkte\n- Celsius oder Fahrenheit? Frage an Robin ist raus.")
    return {"content": content, "meta": {}}


async def chat_preview(core, user: dict, text: str) -> str:
    """Chat mit Kai: Kai schreibt eine HTML-Datei mit dem echten Werkzeug – die Antwort trägt die Vorschau-Karte."""
    from aegis.agent.runner import create_conversation

    conv = create_conversation(core, user["id"], "web", "Countdown-Seite")
    core.db.x("UPDATE conversations SET agent_id = 'kai' WHERE id = ?", (conv["id"],))
    ctx = ToolContext(core=core, user=user, conversation_id=conv["id"])
    started = time.time()
    await TOOLS_BY_NAME["code_datei_schreiben"].handler(ctx, pfad="index.html", inhalt=COUNTDOWN)
    steps = [{"kind": "tool", "name": "code_datei_schreiben", "label": "Code: Datei schreiben",
              "args": {"pfad": "index.html"}, "ok": True, "ms": int((time.time() - started) * 1000) + 80}]
    core.db.x("INSERT INTO messages(conversation_id, role, content, meta, created_at) VALUES(?,?,?,?,?)",
              (conv["id"], "user", text, "{}", now()))
    core.db.x("INSERT INTO messages(conversation_id, role, content, meta, created_at) VALUES(?,?,?,?,?)",
              (conv["id"], "assistant", "**Kai:** Fertig – eine Countdown-Seite bis Silvester mit großen Ziffern, "
               "Fortschrittsbalken fürs Jahr und hellem/dunklem Modus. Du siehst sie direkt hier in der Vorschau; mit "
               "„Als Projekt speichern“ arbeite ich daran weiter, wenn du mir neue Aufgaben gibst.",
               json.dumps({"steps": steps, "previews": ctx.previews, "model": "Kai · Coding-Agent"}), now() + 0.01))
    return conv["id"]


COUNTDOWN = """<!doctype html><html lang="de"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>Countdown Silvester</title><style>
body{margin:0;min-height:100vh;display:grid;place-items:center;font:16px system-ui,-apple-system,sans-serif;color:#fff;
background:radial-gradient(800px 400px at 20% 0,#7b3ff2 0,transparent 60%),radial-gradient(700px 400px at 100% 100%,#12b8c9 0,transparent 60%),#0a0f1f}
.box{text-align:center;padding:24px}small{letter-spacing:.2em;text-transform:uppercase;color:#a9b6ff;font-weight:700}
h1{margin:8px 0 22px;font-size:34px}.row{display:flex;gap:14px;justify-content:center}
.unit{background:rgba(255,255,255,.08);border:1px solid rgba(255,255,255,.18);border-radius:18px;padding:16px 18px;min-width:86px}
.unit b{display:block;font-size:44px;font-weight:300;font-variant-numeric:tabular-nums}.unit span{font-size:12px;color:#c8d0ff}
.bar{margin:26px auto 0;max-width:420px;height:10px;border-radius:9px;background:rgba(255,255,255,.12);overflow:hidden}
.bar i{display:block;height:100%;background:linear-gradient(90deg,#63c8ff,#8f69ff)}p{color:#c8d0ff;font-size:13px}
</style></head><body><div class="box"><small>Countdown</small><h1>Bis Silvester 2026</h1>
<div class="row" id="row"></div><div class="bar"><i id="bar"></i></div><p id="p"></p></div>
<script>
const end = new Date('2027-01-01T00:00:00'); const start = new Date('2026-01-01T00:00:00');
function tick(){const now=new Date();let s=Math.max(0,(end-now)/1000);const d=Math.floor(s/86400);s-=d*86400;const h=Math.floor(s/3600);s-=h*3600;
const m=Math.floor(s/60);const sec=Math.floor(s-m*60);
document.getElementById('row').innerHTML=[[d,'Tage'],[h,'Stunden'],[m,'Minuten'],[sec,'Sekunden']].map(([v,l])=>`<div class="unit"><b>${String(v).padStart(2,'0')}</b><span>${l}</span></div>`).join('');
const share=Math.min(100,(now-start)/(end-start)*100);document.getElementById('bar').style.width=share+'%';
document.getElementById('p').textContent=`${share.toFixed(1)} % des Jahres sind geschafft`;}
tick();setInterval(tick,1000);
</script></body></html>
"""
