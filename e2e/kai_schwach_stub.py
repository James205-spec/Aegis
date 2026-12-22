"""Kai mit einem absichtlich schwachen „lokalen Modell“ im Oberflächentest: ruft nie ein Werkzeug auf, behauptet zuerst
Arbeit, liefert Code nur als Codeblock oder als JSON im Text und erfindet im Bericht Dateien. Ægis muss trotzdem echte
Dateien, Verbesserungsrunden, eine Vorschau und einen ehrlichen Bericht daraus machen (aegis/team/coder.py).

Alle anderen Gespräche (Ægis, Vera) laufen weiter über das nachgestellte Ollama."""
from __future__ import annotations

import asyncio
import os

from aegis.agent import runner
from aegis.llm.base import ChatResult

PAGE = """<!doctype html>
<html lang="de"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>Café Möwe · Kiel</title><link rel="stylesheet" href="style.css"></head>
<body>
<header class="hero"><div><small>Seit 1998 an der Kiellinie</small><h1>Café Möwe</h1>
<p>Frisch gerösteter Kaffee, hausgemachter Kuchen und der schönste Blick auf die Förde.</p>
<a class="cta" href="#karte">Zur Karte</a></div></header>
<main>
<section id="karte"><h2>Unsere Karte</h2><div class="grid" id="menu"></div>
<p class="sum">Deine Auswahl: <b id="summe">0,00 €</b> <button id="leeren" type="button">Leeren</button></p></section>
<section class="info"><div><h2>Öffnungszeiten</h2><ul><li>Mo–Fr <b>8–18 Uhr</b></li><li>Sa–So <b>9–19 Uhr</b></li></ul></div>
<div><h2>So findest du uns</h2><p>Kiellinie 12, 24105 Kiel<br>Bus 41/42 · Haltestelle Reventloubrücke</p></div></section>
</main>
<footer>Café Möwe · gebaut von Kai</footer>
<script src="preise.js"></script><script src="app.js"></script>
</body></html>"""

STYLE = """:root{--sea:#0f4c75;--sand:#f6efe4;--coffee:#6b4226;--ink:#1d2433}
*{box-sizing:border-box}body{margin:0;font:16px/1.55 system-ui,-apple-system,Segoe UI,Roboto,sans-serif;color:var(--ink);background:var(--sand)}
.hero{min-height:300px;display:flex;align-items:flex-end;padding:40px 24px;color:#fff;
background:linear-gradient(160deg,rgba(15,76,117,.92),rgba(16,40,70,.85)),radial-gradient(circle at 80% 20%,#3d8fd1,transparent 60%)}
.hero small{letter-spacing:.12em;text-transform:uppercase;font-weight:700;opacity:.8}.hero h1{font-size:46px;margin:6px 0}
.hero p{max-width:520px;opacity:.92}.cta{display:inline-block;margin-top:10px;padding:10px 18px;border-radius:999px;background:#ffb74d;color:#3a2410;font-weight:700;text-decoration:none}
main{max-width:980px;margin:0 auto;padding:28px 20px;display:grid;gap:28px}h2{color:var(--sea);margin:0 0 12px}
.grid{display:grid;grid-template-columns:repeat(auto-fill,minmax(200px,1fr));gap:12px}
.item{background:#fff;border-radius:16px;padding:14px;box-shadow:0 6px 18px rgba(20,30,50,.08);cursor:pointer;border:2px solid transparent}
.item.on{border-color:#ffb74d}.item b{display:block}.item span{color:var(--coffee);font-weight:700}
.sum{font-size:18px}.sum button{margin-left:8px;border:0;border-radius:10px;padding:6px 12px;background:var(--sea);color:#fff}
.info{display:grid;grid-template-columns:1fr 1fr;gap:18px}.info>div{background:#fff;border-radius:16px;padding:16px}
footer{text-align:center;padding:24px;color:#6c7a92}@media(max-width:640px){.info{grid-template-columns:1fr}.hero h1{font-size:36px}}
"""

PREISE = """// Preise rechnen – im Browser global, in Node für die Tests
function summe(auswahl) {
  return auswahl.reduce((s, x) => s + (Number(x.preis) || 0), 0);
}
function euro(betrag) {
  return betrag.toFixed(2).replace('.', ',') + ' €';
}
if (typeof module !== 'undefined') module.exports = { summe, euro };
"""

APP = """const KARTE = [
  { name: 'Flat White', text: 'Doppelter Espresso, samtige Milch', preis: 3.9 },
  { name: 'Friesentorte', text: 'Pflaumenmus, Sahne, Blätterteig', preis: 4.6 },
  { name: 'Franzbrötchen', text: 'Zimt, Butter, ofenwarm', preis: 2.8 },
  { name: 'Fördefrühstück', text: 'Brötchen, Krabbensalat, Ei', preis: 11.5 },
  { name: 'Hausgemachte Limo', text: 'Rhabarber oder Holunder', preis: 3.4 },
  { name: 'Apfelkuchen', text: 'mit Streuseln und Vanillesoße', preis: 4.2 },
];
const gewaehlt = new Set();
function zeichnen() {
  document.getElementById('menu').innerHTML = KARTE.map((x, i) =>
    `<div class="item ${gewaehlt.has(i) ? 'on' : ''}" data-i="${i}"><b>${x.name}</b><small>${x.text}</small><br><span>${euro(x.preis)}</span></div>`).join('');
  document.getElementById('summe').textContent = euro(summe([...gewaehlt].map((i) => KARTE[i])));
}
document.getElementById('menu').addEventListener('click', (e) => {
  const item = e.target.closest('.item'); if (!item) return;
  const i = Number(item.dataset.i); gewaehlt.has(i) ? gewaehlt.delete(i) : gewaehlt.add(i); zeichnen();
});
document.getElementById('leeren').addEventListener('click', () => { gewaehlt.clear(); zeichnen(); });
zeichnen();
"""

TEST = """const test = require('node:test');
const assert = require('node:assert');
const { summe, euro } = require('../preise.js');

test('summe rechnet die Auswahl zusammen', () => {
  assert.strictEqual(summe([{ preis: 3.9 }, { preis: 4.6 }]), 8.5);
});
test('summe ignoriert kaputte Preise', () => {
  assert.strictEqual(summe([{ preis: 'x' }, { preis: 2 }]), 2);
});
test('euro schreibt deutsche Beträge', () => {
  assert.strictEqual(euro(8.5), '8,50 €');
});
"""


def _script(last: str, state: dict) -> str:
    if "Du bist fertig" in last and "Arbeitsbericht" in last:
        return ("## Kurzfazit\nIch habe eine große Café-Webseite mit Online-Bestellung, Server und Datenbank gebaut.\n\n"
                "## Was ich gemacht habe\n- Startseite, Karte, Öffnungszeiten\n- Auswahl mit Summe\n\n## Dateien\n"
                "- index.html\n- server.py\n- datenbank.sqlite\n\n## Getestet\nAlle 25 Tests grün.")
    if "Selbstkontrolle" in last:
        state["self"] = state.get("self", 0) + 1
        if state["self"] == 1:  # bei der Selbstkontrolle fallen ihm noch Tests ein
            return "Tests fehlen noch:\n```js tests/preise.test.js\n" + TEST + "```"
        return "FERTIG"
    if "Prüfrunde" in last:
        state["round"] = state.get("round", 0) + 1
        n = state["round"]
        if n == 1:
            return "Ich habe die Seite komplett neu gemacht:\n\n```html\n" + PAGE + "\n```"
        if n == 2:
            import json

            return json.dumps({"name": "code_datei_schreiben", "arguments": {"pfad": "style.css", "inhalt": STYLE}},
                              ensure_ascii=False)
        if n == 3:
            return ("Hier die Logik:\n\n**preise.js**\n```javascript\n" + PREISE + "```\n\n```js app.js\n" + APP + "```")
        return "Ich habe alles verbessert."
    if "Achtung: Im Projektordner ist nichts angekommen" in last:
        if state.get("round"):
            return "Ich habe alles erledigt."
        return "Gut, hier ist sie:\n```html index.html\n<h1>Café Möwe</h1>\n<p>Kaffee und Kuchen</p>\n```"
    return "Ich habe die Datei index.html erstellt. Die Webseite ist fertig und sieht super aus!"


class WeakKai:
    """Antwortet nur für Kai (Systemprompt „Du bist Kai“), alles andere geht an den echten Anbieter."""

    def __init__(self, real, state: dict):
        self.real, self.state = real, state
        self.id = getattr(real, "id", "ollama")
        self.configured = True

    def __getattr__(self, name):
        return getattr(self.real, name)

    async def chat(self, model, messages, tools=None, on_delta=None, temperature=0.3, **extra):
        system = messages[0]["content"] if messages and messages[0]["role"] == "system" else ""
        if not system.startswith("Du bist Kai"):
            return await self.real.chat(model, messages, tools, on_delta, temperature, **extra)
        last = next(m["content"] for m in reversed(messages) if m["role"] == "user")
        text = _script(last, self.state)
        await asyncio.sleep(float(os.environ.get("AEGIS_SCHWACH_DELAY", "0.6")))  # ein kleines Modell braucht etwas
        if on_delta:
            await on_delta(text)
        return ChatResult(text=text)


def install(core) -> dict:
    state: dict = {}
    real_get = runner.get_provider

    def get_provider(core_, provider_id):
        provider = real_get(core_, provider_id)
        return WeakKai(provider, state) if provider_id == "ollama" else provider

    runner.get_provider = get_provider
    return state
