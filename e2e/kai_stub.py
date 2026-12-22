"""Kai im Oberflächentest: statt eines Sprachmodells baut dieser Stellvertreter aus den Daten, die Vera übergibt, eine
echte interaktive HTML-Übersicht (Kennzahlen, Balkengrafik, Filter, Suche) und legt sie über die Code-Werkzeuge im
Arbeitsplatz ab – so läuft die Übergabe Vera → Kai mit allem drumherum wie im Betrieb."""
from __future__ import annotations

import json
import re

from aegis.agent import runner
from aegis.agent.tools import TOOLS_BY_NAME, ToolContext

PAGE = r"""<!doctype html>
<html lang="de"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>Übersicht __TITLE__</title>
<style>
:root{--bg:#0b1020;--card:#141b31;--line:#25304f;--text:#eef2ff;--muted:#9aa6c7;--acc:#7c5cff;--ok:#3ccf96;--warn:#f2c14e;--bad:#ff6b6b}
*{box-sizing:border-box}body{margin:0;background:radial-gradient(1200px 600px at 10% -10%,#22185a 0,transparent 60%),var(--bg);color:var(--text);font:15px/1.5 system-ui,-apple-system,Segoe UI,Roboto,sans-serif}
main{max-width:1100px;margin:0 auto;padding:28px 20px 60px}
h1{font-size:28px;margin:4px 0 6px}.kicker{color:var(--acc);font-weight:700;letter-spacing:.08em;text-transform:uppercase;font-size:12px}
.lead{color:var(--muted);max-width:780px}
.kpis{display:grid;grid-template-columns:repeat(auto-fit,minmax(150px,1fr));gap:12px;margin:22px 0}
.kpi{background:var(--card);border:1px solid var(--line);border-radius:16px;padding:14px 16px}.kpi b{display:block;font-size:26px}.kpi span{color:var(--muted);font-size:13px}
.grid{display:grid;grid-template-columns:320px 1fr;gap:16px}@media(max-width:820px){.grid{grid-template-columns:1fr}}
.card{background:var(--card);border:1px solid var(--line);border-radius:16px;padding:16px}
.card h2{font-size:15px;margin:0 0 12px;color:var(--muted);font-weight:650}
.bar{display:grid;grid-template-columns:110px 1fr 34px;gap:8px;align-items:center;font-size:13px;margin:7px 0}
.bar i{display:block;height:10px;border-radius:9px;background:linear-gradient(90deg,var(--acc),#3fb6ff)}
.tools{display:flex;gap:8px;flex-wrap:wrap;margin-bottom:12px}
input{flex:1;min-width:180px;background:#0e1428;border:1px solid var(--line);color:var(--text);border-radius:10px;padding:9px 12px;font:inherit}
.chip{background:#0e1428;border:1px solid var(--line);color:var(--muted);border-radius:99px;padding:6px 12px;cursor:pointer;font:inherit;font-size:13px}
.chip.on{background:var(--acc);border-color:var(--acc);color:#fff}
ul{list-style:none;margin:0;padding:0;display:grid;gap:8px}
li{border:1px solid var(--line);border-left:3px solid var(--acc);border-radius:12px;padding:10px 12px;background:#10162b}
li small{display:block;color:var(--muted);margin-top:4px}li a{color:#8ec5ff}
.w3{border-left-color:var(--bad)}.w2{border-left-color:var(--warn)}.w1{border-left-color:var(--ok)}
footer{color:var(--muted);font-size:12px;margin-top:26px}
</style></head><body><main>
<div class="kicker">Akte · interaktive Übersicht</div>
<h1 id="title"></h1><p class="lead" id="lead"></p>
<section class="kpis" id="kpis"></section>
<section class="grid">
  <div class="card"><h2>Funde je Art</h2><div id="bars"></div></div>
  <div class="card"><h2>Alle Funde</h2><div class="tools"><input id="q" type="search" placeholder="Funde durchsuchen …"><span id="chips"></span></div><ul id="list"></ul></div>
</section>
<footer>Gebaut von Kai (Coding-Agent) aus der Akte von Vera · Daten eingebettet, keine externen Dateien</footer>
</main>
<script>
const DATA = __DATA__;
const $ = (id) => document.getElementById(id);
$('title').textContent = DATA.gegenstand; $('lead').textContent = DATA.kurzfazit || '';
const k = DATA.kennzahlen || {};
$('kpis').innerHTML = [[k.findings ?? DATA.funde.length, 'Funde'], [k.sources ?? 0, 'Quellen'], [k.pages ?? 0, 'Seiten gelesen'], [DATA.risiko || '–', 'Risiko']]
  .map(([v, l]) => `<div class="kpi"><b>${v}</b><span>${l}</span></div>`).join('');
const kinds = {}; DATA.funde.forEach((f) => { kinds[f.art] = (kinds[f.art] || 0) + 1; });
const max = Math.max(1, ...Object.values(kinds));
$('bars').innerHTML = Object.entries(kinds).sort((a, b) => b[1] - a[1]).map(([a, n]) => `<div class="bar"><span>${a}</span><i style="width:${Math.round(100 * n / max)}%"></i><b>${n}</b></div>`).join('');
let kind = '';
function draw() {
  const q = $('q').value.toLowerCase();
  $('chips').innerHTML = ['', ...Object.keys(kinds)].map((a) => `<button class="chip ${a === kind ? 'on' : ''}" data-k="${a}">${a || 'Alle'}</button>`).join(' ');
  $('chips').querySelectorAll('button').forEach((b) => { b.onclick = () => { kind = b.dataset.k; draw(); }; });
  const esc = (s) => String(s).replace(/[&<>"]/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' }[c]));
  $('list').innerHTML = DATA.funde.filter((f) => (!kind || f.art === kind) && (!q || f.text.toLowerCase().includes(q)))
    .map((f) => `<li class="w${Math.min(3, f.gewicht || 1)}">${esc(f.text)}<small>${esc(f.art)}${f.quelle ? ` · <a href="${esc(f.quelle)}" target="_blank" rel="noopener">${esc(f.quelle.replace(/^https?:\/\//, '').slice(0, 60))}</a>` : ''}</small></li>`).join('');
}
$('q').oninput = draw; draw();
</script></body></html>
"""

CHECK = """import json, re
html = open('index.html', encoding='utf-8').read()
data = json.loads(re.search(r'const DATA = (.*?);\\n', html, re.S).group(1))
print('JSON ok:', len(data['funde']), 'Funde,', len(set(f['art'] for f in data['funde'])), 'Arten')
"""


def install(core) -> None:
    real = runner.run_agent
    done: dict[str, dict] = {}

    async def run_agent(core_, user, conv_id, prompt, *args, **kwargs):
        agent_id = core_.db.val("SELECT agent_id FROM conversations WHERE id = ?", (conv_id,))
        if agent_id == "kai" and conv_id in done:  # Prüf- und Berichtsrunden (aegis/team/coder.py): schon fertig
            return done[conv_id] if "Arbeitsbericht" in prompt else {"content": "FERTIG", "meta": {}}
        found = re.search(r"```json\n(.*?)\n```", prompt, re.S)
        if agent_id != "kai" or not found:
            return await real(core_, user, conv_id, prompt, *args, **kwargs)
        data = json.loads(found.group(1))
        ctx = ToolContext(core=core_, user=user, conversation_id=conv_id)
        html = PAGE.replace("__TITLE__", data["gegenstand"]).replace(
            "__DATA__", json.dumps(data, ensure_ascii=False).replace("</", "<\\/"))
        await TOOLS_BY_NAME["code_datei_schreiben"].handler(ctx, pfad="index.html", inhalt=html)
        await TOOLS_BY_NAME["code_datei_schreiben"].handler(ctx, pfad="pruefen.py", inhalt=CHECK)
        test = await TOOLS_BY_NAME["code_ausfuehren"].handler(ctx, pfad="pruefen.py")
        await TOOLS_BY_NAME["code_datei_loeschen"].handler(ctx, pfad="pruefen.py")
        await TOOLS_BY_NAME["code_datei_schreiben"].handler(
            ctx, pfad="README.md", inhalt=f"# Übersicht {data['gegenstand']}\n\nEigenständige Seite: `index.html` im "
                                          "Browser öffnen. Keine externen Dateien, Daten als JSON eingebettet.\n")
        content = (f"## Kurzfazit\nInteraktive Übersicht zu {data['gegenstand']} gebaut: Kennzahlen, Funde je Art als "
                   f"Balken, alle {len(data['funde'])} Funde filter- und durchsuchbar.\n\n## Dateien\n- index.html – die "
                   "Übersicht (CSS und JavaScript eingebettet)\n- README.md – kurz zum Öffnen\n\n## Start\nindex.html im "
                   f"Browser öffnen.\n\n## Getestet\n{(test.get('ausgabe') or '').strip() or 'JSON geprüft.'}")
        done[conv_id] = {"content": content, "meta": {}}
        return done[conv_id]

    runner.run_agent = run_agent
