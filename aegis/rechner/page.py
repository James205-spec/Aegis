"""Statusseite des KI-Rechners (http://127.0.0.1:11435 – nur am PC selbst).

Eine Datei ohne externe Quellen: Kopplungscode mit Restzeit, Adressen, Ollama (starten/installieren), Hardware,
Modelle, gekoppelte Geräte. Aktionen schicken den Kopf ``X-Aegis-Rechner: 1`` (siehe agent.Handler).
"""

LOGO = """<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 128 128" role="img" aria-label="Ægis">
  <defs>
    <radialGradient id="body" cx="38%" cy="30%" r="78%">
      <stop offset="0" stop-color="#bfe9ff"/>
      <stop offset=".28" stop-color="#5cc0ff"/>
      <stop offset=".58" stop-color="#3f6df2"/>
      <stop offset=".82" stop-color="#5a3fd8"/>
      <stop offset="1" stop-color="#1b1454"/>
    </radialGradient>
    <radialGradient id="core" cx="62%" cy="70%" r="46%">
      <stop offset="0" stop-color="#7ef6ea" stop-opacity=".95"/>
      <stop offset=".55" stop-color="#58b4ff" stop-opacity=".35"/>
      <stop offset="1" stop-color="#58b4ff" stop-opacity="0"/>
    </radialGradient>
    <radialGradient id="rim" cx="50%" cy="50%" r="50%">
      <stop offset=".78" stop-color="#fff" stop-opacity="0"/>
      <stop offset=".96" stop-color="#fff" stop-opacity=".42"/>
      <stop offset="1" stop-color="#fff" stop-opacity=".1"/>
    </radialGradient>
    <linearGradient id="gloss" x1="0" y1="0" x2="0" y2="1">
      <stop offset="0" stop-color="#fff" stop-opacity=".92"/>
      <stop offset="1" stop-color="#fff" stop-opacity="0"/>
    </linearGradient>
    <radialGradient id="shade" cx="50%" cy="50%" r="50%">
      <stop offset=".6" stop-color="#0a0730" stop-opacity="0"/>
      <stop offset="1" stop-color="#0a0730" stop-opacity=".55"/>
    </radialGradient>
    <filter id="soft" x="-30%" y="-30%" width="160%" height="160%"><feGaussianBlur stdDeviation="3.2"/></filter>
    <filter id="softer" x="-40%" y="-40%" width="180%" height="180%"><feGaussianBlur stdDeviation="7"/></filter>
    <clipPath id="clip"><circle cx="64" cy="64" r="56"/></clipPath>
  </defs>
  <ellipse cx="64" cy="118" rx="34" ry="5" fill="#3f6df2" opacity=".35" filter="url(#soft)"/>
  <circle cx="64" cy="64" r="56" fill="url(#body)"/>
  <g clip-path="url(#clip)">
    <circle cx="78" cy="86" r="40" fill="url(#core)" filter="url(#softer)"/>
    <path d="M10 80 C 36 58, 70 104, 120 62 L 120 128 L 10 128 Z" fill="#8a6bff" opacity=".28" filter="url(#softer)"/>
    <circle cx="64" cy="64" r="56" fill="url(#shade)"/>
    <ellipse cx="64" cy="112" rx="30" ry="9" fill="#9df3ff" opacity=".5" filter="url(#soft)"/>
  </g>
  <circle cx="64" cy="64" r="56" fill="url(#rim)"/>
  <ellipse cx="52" cy="33" rx="29" ry="17" fill="url(#gloss)" transform="rotate(-18 52 33)" opacity=".85"/>
  <ellipse cx="41" cy="27" rx="7" ry="3.6" fill="#fff" opacity=".9" transform="rotate(-24 41 27)" filter="url(#soft)"/>
  <circle cx="64" cy="64" r="55.5" fill="none" stroke="#fff" stroke-opacity=".28"/>
</svg>"""

PAGE = """<!doctype html>
<html lang="de">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Ægis KI-Rechner</title>
<style>
:root{color-scheme:dark;--bg:#060914;--glass:rgba(255,255,255,.055);--glass2:rgba(255,255,255,.09);--border:rgba(255,255,255,.11);
--text:#f1f3f9;--text2:#b9c0d3;--text3:#8a92a8;--accent:#6db3ff;--grad:linear-gradient(135deg,#63c8ff 0%,#5a82ff 48%,#8f69ff 100%);
--ok:#3ccf96;--warn:#e7ab38;--danger:#ff7272;--b1:#2b63ff;--b2:#7b3ff2;--b3:#12b8c9;--bo:.30;
--font:-apple-system,BlinkMacSystemFont,"Segoe UI Variable","Segoe UI",Inter,Roboto,Arial,sans-serif}
@media (prefers-color-scheme:light){:root{color-scheme:light;--bg:#e9edf7;--glass:rgba(255,255,255,.62);--glass2:rgba(255,255,255,.85);
--border:rgba(20,30,70,.1);--text:#10131c;--text2:#434a5e;--text3:#667089;--accent:#2463d8;--ok:#0c8f5f;--warn:#a86a00;--danger:#cf3a3a;--bo:.5;
--b1:#7fa8ff;--b2:#c3a4ff;--b3:#86e2ea}}
*{box-sizing:border-box}
body{margin:0;min-height:100vh;background:var(--bg);color:var(--text);font:15px/1.5 var(--font);overflow-x:hidden}
.blobs{position:fixed;inset:0;z-index:0;pointer-events:none;filter:blur(90px);opacity:var(--bo)}
.blobs i{position:absolute;border-radius:50%}
.blobs i:nth-child(1){width:46vw;height:46vw;left:-10vw;top:-12vw;background:var(--b1)}
.blobs i:nth-child(2){width:40vw;height:40vw;right:-12vw;top:10vh;background:var(--b2)}
.blobs i:nth-child(3){width:36vw;height:36vw;left:30vw;bottom:-18vw;background:var(--b3)}
main{position:relative;z-index:1;max-width:1080px;margin:0 auto;padding:28px 16px 48px}
header{display:flex;align-items:center;gap:16px;margin-bottom:22px;flex-wrap:wrap}
header svg{width:52px;height:52px;flex:none}
h1{margin:0;font-size:26px;letter-spacing:-.02em}
.sub{color:var(--text2);font-size:14px}
.pill{margin-left:auto;display:inline-flex;align-items:center;gap:8px;padding:7px 14px;border-radius:999px;background:var(--glass2);border:1px solid var(--border);font-weight:600;font-size:14px}
.dot{width:9px;height:9px;border-radius:50%;background:var(--text3)}
.dot.ok{background:var(--ok);box-shadow:0 0 10px var(--ok)}.dot.warn{background:var(--warn)}.dot.off{background:var(--danger)}
.grid{display:grid;grid-template-columns:repeat(12,1fr);gap:16px}
.card{grid-column:span 6;background:var(--glass);border:1px solid var(--border);border-radius:22px;padding:20px 22px;backdrop-filter:blur(24px) saturate(140%);-webkit-backdrop-filter:blur(24px) saturate(140%);min-width:0}
.card.wide{grid-column:span 12}.card.big{grid-column:span 7}.card.side{grid-column:span 5}
@media (max-width:820px){.card,.card.big,.card.side{grid-column:span 12}}
h2{margin:0 0 12px;font-size:16px;display:flex;align-items:center;gap:8px}
h2 small{margin-left:auto;font-weight:500;color:var(--text3);font-size:13px}
.code{font:700 44px/1.1 ui-monospace,"Cascadia Mono",Consolas,monospace;letter-spacing:.12em;background:var(--grad);-webkit-background-clip:text;background-clip:text;color:transparent;margin:6px 0 4px;word-break:break-all}
.code.off{background:none;color:var(--text3);font-size:22px;letter-spacing:0;font-family:var(--font)}
.timer{height:5px;border-radius:5px;background:var(--glass2);overflow:hidden;margin:8px 0 14px}.timer i{display:block;height:100%;background:var(--grad)}
.steps{margin:0;padding-left:20px;color:var(--text2);font-size:14px}.steps li{margin:4px 0}.steps b{color:var(--text)}
.addr{display:flex;flex-direction:column;gap:6px;margin:10px 0 0}
.addr div{display:flex;align-items:center;gap:8px;padding:8px 12px;border-radius:12px;background:var(--glass2);border:1px solid var(--border);font:600 14px ui-monospace,Consolas,monospace}
.tag{font:600 11px var(--font);padding:2px 8px;border-radius:999px;background:rgba(109,179,255,.18);color:var(--accent)}
button{font:600 14px var(--font);color:var(--text);background:var(--glass2);border:1px solid var(--border);border-radius:12px;padding:8px 14px;cursor:pointer}
button:hover{border-color:var(--accent)}button.primary{background:var(--grad);color:#061021;border:0}button.danger{color:var(--danger)}
.row{display:flex;gap:10px;flex-wrap:wrap;align-items:center;margin-top:12px}
.kv{display:grid;grid-template-columns:auto 1fr;gap:6px 14px;font-size:14px}.kv span{color:var(--text3)}
.meter{height:8px;border-radius:8px;background:var(--glass2);overflow:hidden;margin:6px 0 2px}.meter i{display:block;height:100%;background:var(--grad)}
table{width:100%;border-collapse:collapse;font-size:14px}td{padding:8px 4px;border-top:1px solid var(--border)}td:last-child{text-align:right}
.muted{color:var(--text3)}.small{font-size:13px}.warnbox{margin-top:12px;padding:10px 12px;border-radius:12px;background:rgba(231,171,56,.14);color:var(--warn);font-size:13px}
.empty{color:var(--text3);font-size:14px;padding:8px 0}
.lines{margin:10px 0 0;padding:10px 12px;border-radius:12px;background:var(--glass2);border:1px solid var(--border);font:12px/1.5 ui-monospace,Consolas,monospace;color:var(--text2);max-height:150px;overflow:auto;white-space:pre-wrap}
.busy{display:inline-flex;align-items:center;gap:6px}
footer{margin-top:18px;display:flex;gap:12px;align-items:center;color:var(--text3);font-size:13px;flex-wrap:wrap}footer button{margin-left:auto}
</style>
</head>
<body>
<div class="blobs"><i></i><i></i><i></i></div>
<main>
<header>__LOGO__
<div><h1>Ægis KI-Rechner</h1><div class="sub" id="who">Lädt …</div></div>
<span class="pill" id="pill"><span class="dot"></span>…</span>
</header>
<div class="grid">
<section class="card big" id="pair"></section>
<section class="card side" id="ollama"></section>
<section class="card" id="hw"></section>
<section class="card" id="models"></section>
<section class="card wide" id="training"></section>
<section class="card wide" id="clients"></section>
</div>
<footer><span id="foot"></span><button type="button" id="quit">KI-Rechner beenden</button></footer>
</main>
<script>
const $ = (id) => document.getElementById(id);
const esc = (s) => String(s ?? '').replace(/[&<>"']/g, (c) => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const gb = (b) => (b / 1024 ** 3).toLocaleString('de-DE', {maximumFractionDigits: 1}) + ' GB';
const num = (n, d = 0) => Number(n || 0).toLocaleString('de-DE', {maximumFractionDigits: d});
const when = (t) => t ? new Date(t * 1000).toLocaleString('de-DE', {dateStyle: 'short', timeStyle: 'short'}) : '–';
let data = null, left = 0;
async function act(path, body) {
  const r = await fetch(path, {method: 'POST', headers: {'Content-Type': 'application/json', 'X-Aegis-Rechner': '1'}, body: JSON.stringify(body || {})});
  if (!r.ok) throw new Error((await r.json()).error || r.status);
  return r.json();
}
function draw() {
  const d = data, o = d.ollama, hw = d.hardware || {};
  $('who').textContent = `${d.name} · ${hw.os_version || d.os} · Version ${d.version}`;
  const ready = o.online && !o.exposed;
  $('pill').innerHTML = `<span class="dot ${ready ? 'ok' : o.online ? 'warn' : 'off'}"></span>${ready ? 'Bereit für Ægis' : o.online ? 'Bitte Hinweis beachten' : 'Ollama läuft nicht'}`;
  const p = d.pairing, port = d.port;
  const addrs = d.addresses.length ? d.addresses : [{ip: d.name, tailscale: false}];
  $('pair').innerHTML = `<h2>Mit Ægis koppeln</h2>
    ${p.code ? `<div class="code" id="code">${esc(p.code)}</div><div class="timer"><i id="bar"></i></div>`
      : `<div class="code off">${p.locked ? 'Code nach zu vielen Fehlversuchen gesperrt.' : 'Kein Code aktiv.'}</div>`}
    <ol class="steps"><li>In Ægis (Mac-App oder iPhone): <b>Lokale KI → Weiteren Rechner hinzufügen → Ægis KI-Rechner</b>.</li>
    <li>Adresse und Code eintragen – fertig. Mac, Pi und iPhone teilen sich die Kopplung über den Abgleich.</li></ol>
    <div class="addr">${addrs.map((a) => `<div>http://${esc(a.ip)}:${port}${a.tailscale ? ' <span class="tag">Tailscale</span>' : ''}</div>`).join('')}</div>
    <div class="row"><button type="button" class="${p.code ? '' : 'primary'}" id="newcode">${p.code ? 'Neuen Code' : 'Code anzeigen'}</button>
    <span class="small muted" id="left"></span></div>`;
  left = p.seconds;
  $('newcode').onclick = async () => { await act('/aktion/code'); await load(); };
  const inst = d.install || {};
  $('ollama').innerHTML = `<h2>Ollama <small>${o.online ? 'läuft · ' + esc(o.version) : o.installed ? 'installiert, gestoppt' : 'nicht installiert'}</small></h2>
    <p class="small muted">Ollama führt die Modelle aus. Es bleibt auf diesem PC (127.0.0.1) – Ægis erreicht es nur über den KI-Rechner, mit Kopplung.</p>
    <div class="row">${!o.online && o.installed ? '<button type="button" class="primary" id="start">Ollama starten</button>' : ''}
    ${!o.installed && d.windows ? `<button type="button" class="primary" id="install">${inst.status === 'laedt' ? 'Lädt … ' + (inst.total ? Math.round(inst.done / inst.total * 100) + ' %' : '') : 'Ollama installieren'}</button>` : ''}
    ${!o.installed && !d.windows ? '<span class="small">Installieren: <b>ollama.com/download</b></span>' : ''}</div>
    ${inst.status === 'fehler' ? `<div class="warnbox">Download fehlgeschlagen: ${esc(inst.error)}</div>` : ''}
    ${o.exposed ? `<div class="warnbox">${esc(o.exposed)}</div>` : ''}`;
  if ($('start')) $('start').onclick = async () => { await act('/aktion/ollama-starten'); setTimeout(load, 2500); };
  if ($('install')) $('install').onclick = async () => { await act('/aktion/ollama-installieren'); load(); };
  const mem = hw.vram_gb || hw.ram_gb || 0;
  const gpu = (hw.gpus || []).filter((g) => g.vendor === 'nvidia' || g.vendor === 'amd').sort((a, b) => b.vram_gb - a.vram_gb)[0];
  $('hw').innerHTML = `<h2>Hardware</h2><p style="margin:0 0 10px;font-weight:600">${esc(hw.summary || 'unbekannt')}</p>
    <div class="small muted">${hw.vram_gb ? 'Grafikspeicher für Modelle' : 'Arbeitsspeicher für Modelle'}: <b style="color:var(--text)">${num(mem, 1)} GB</b></div>
    <div class="meter"><i style="width:${Math.min(100, mem / 48 * 100)}%"></i></div>
    <div class="kv" style="margin-top:10px"><span>Prozessor</span><b>${esc(hw.cpu || hw.chip || '–')}</b>
    <span>Grafikkarte</span><b>${gpu ? esc(gpu.name) + ' · ' + num(gpu.vram_gb, 1) + ' GB' : 'keine (Prozessor rechnet)'}</b>
    <span>Arbeitsspeicher</span><b>${num(hw.ram_gb, 1)} GB</b><span>Bandbreite</span><b>${num(hw.gpu_bandwidth_gbs || hw.bandwidth_gbs)} GB/s</b>
    <span>Frei auf der Platte</span><b>${num(hw.disk_free_gb)} GB</b></div>`;
  $('models').innerHTML = `<h2>Modelle <small>${d.models.length}</small></h2>
    ${d.models.length ? `<table>${d.models.map((m) => `<tr><td><b>${esc(m.name)}</b>${m.running ? ' <span class="tag">geladen</span>' : ''}</td><td class="muted">${gb(m.size)}</td></tr>`).join('')}</table>`
      : '<div class="empty">Noch keine Modelle. Herunterladen und löschen geht in Ægis unter Lokale KI – dieser PC erscheint dort als eigener Rechner.</div>'}`;
  drawTraining(d);
  $('clients').innerHTML = `<h2>Gekoppelte Geräte <small>${d.clients.length}</small></h2>
    ${d.clients.length ? `<table>${d.clients.map((c) => `<tr><td><b>${esc(c.name)}</b> <span class="muted small">· gekoppelt ${when(c.paired_at)} · zuletzt ${when(c.last_seen)} · ${esc(c.ip || '')}</span></td><td><button type="button" class="danger" data-id="${esc(c.id)}">Entkoppeln</button></td></tr>`).join('')}</table>`
      : '<div class="empty">Noch kein Gerät gekoppelt. Ohne Kopplung beantwortet der KI-Rechner keine Anfragen.</div>'}`;
  document.querySelectorAll('[data-id]').forEach((b) => { b.onclick = async () => { if (confirm('Dieses Gerät entkoppeln? Es kann danach nicht mehr auf diesem PC rechnen.')) { await act('/aktion/entkoppeln', {id: b.dataset.id}); load(); } }; });
  $('foot').innerHTML = d.busy ? `<span class="busy"><span class="dot ok"></span>Rechnet gerade ${d.busy} Anfrage${d.busy === 1 ? '' : 'n'}</span>` : `Bereit · ${num(d.served)} Anfragen seit dem Start`;
  tick();
}
const PHASES = {vorbereiten: 'Vorbereiten', download: 'Basismodell wird geladen', laden: 'Modell wird geladen', daten: 'Beispiele werden vorbereitet', training: 'Training', vergleich: 'Vorher/Nachher-Vergleich', verschmelzen: 'Verschmelzen', basismodell: 'Basismodell für Ollama wird geladen', bereitstellen: 'Wird in Ollama angelegt'};
const STATES = {laeuft: 'läuft', fertig: 'fertig', fehler: 'Fehler', abgebrochen: 'abgebrochen', unterbrochen: 'unterbrochen'};
function drawTraining(d) {
  const t = d.training || {}, tools = t.tools || {}, job = t.job;
  let body = `<p class="small muted" style="margin:0">${esc(t.reason || '')}</p>`;
  if (t.can_train) {
    if (job) {
      const p = job.progress || {}, it = p.iteration || 0, total = p.iters || 0;
      body += `<p style="margin:12px 0 4px"><b>${esc(job.name)}</b> · ${esc(PHASES[job.phase] || job.phase || 'läuft')}${it ? ` · Schritt ${num(it)}${total ? ' von ' + num(total) : ''}` : ''}${p.loss != null ? ` · Verlust ${num(p.loss, 3)}` : ''}${p.tokens_per_sec ? ` · ${num(p.tokens_per_sec)} Tokens/s` : ''}</p>
        <div class="small muted">Gestartet von ${esc(job.driver || 'Ægis')} – das Training läuft hier weiter, auch wenn der Mac zugeklappt ist.</div>
        <div class="row"><button type="button" class="danger" id="tcancel">Training abbrechen</button></div>`;
    } else if (tools.ready) {
      body += `<p style="margin:12px 0 0"><span class="tag">bereit</span> <span class="small muted">PyTorch ${esc(tools.versions)}${tools.cuda ? ' mit CUDA' : ' – ohne CUDA (Treiber prüfen)'} · ${num(tools.size_mb / 1024, 1)} GB${t.weights_gb ? ` · Basismodelle ${num(t.weights_gb, 1)} GB` : ''}</span></p>
        <div class="small muted" style="margin-top:6px">Trainings starten Sie in Ægis unter <b>Feintuning</b> – „Trainiert auf“ ${esc(d.name)}.</div>
        <div class="row"><button type="button" id="tremove">Werkzeuge entfernen</button></div>`;
    } else {
      body += `<div class="row"><button type="button" class="primary" id="tsetup" ${tools.state === 'laeuft' ? 'disabled' : ''}>${tools.state === 'laeuft' ? 'Wird eingerichtet …' : 'Trainingswerkzeuge einrichten (~5 GB)'}</button>
        <span class="small muted">PyTorch mit CUDA, transformers und peft in einer eigenen Umgebung – einmalig.</span></div>`;
    }
    if (tools.state === 'laeuft' || tools.state === 'fehler') body += `<div class="lines">${tools.lines.map(esc).join('\\n')}</div>`;
    if (tools.error) body += `<div class="warnbox">${esc(tools.error)}</div>`;
  }
  const jobs = (d.training_jobs || []).filter((j) => !job || j.id !== job.id);
  if (jobs.length) body += `<table style="margin-top:12px">${jobs.map((j) => `<tr><td><b>${esc(j.name)}</b> <span class="muted small">· ${when(j.started)}${j.model_name ? ' · ' + esc(j.model_name) : ''}</span></td><td class="small">${esc(STATES[j.status] || j.status)}${j.result && j.result.deployed ? ' · in Ollama' : ''}</td></tr>`).join('')}</table>`;
  $('training').innerHTML = `<h2>Training <small>${t.can_train ? (job ? 'trainiert gerade' : tools.ready ? 'bereit' : 'Werkzeuge fehlen') : 'nicht möglich'}</small></h2>${body}`;
  if ($('tsetup')) $('tsetup').onclick = async () => { await act('/aktion/training-einrichten'); load(); };
  if ($('tremove')) $('tremove').onclick = async () => { if (confirm('Trainingswerkzeuge entfernen? Sie lassen sich jederzeit neu einrichten.')) { await act('/aktion/training-entfernen'); load(); } };
  if ($('tcancel')) $('tcancel').onclick = async () => { if (confirm('Training abbrechen?')) { await act('/aktion/training-abbrechen', {id: job.id}); load(); } };
}
function tick() {
  const total = 1800;
  if ($('bar')) $('bar').style.width = `${Math.max(0, left / total * 100)}%`;
  if ($('left')) $('left').textContent = left > 0 ? `gültig noch ${Math.floor(left / 60)}:${String(left % 60).padStart(2, '0')} Min. · einmal verwendbar` : '';
}
async function load() {
  try { data = await (await fetch('/status')).json(); draw(); } catch (e) { $('pill').innerHTML = '<span class="dot off"></span>Nicht erreichbar'; }
}
$('quit').onclick = async () => { if (confirm('KI-Rechner beenden? Ægis kann dann nicht mehr auf diesem PC rechnen, bis Sie ihn wieder starten.')) { await act('/aktion/beenden'); document.body.innerHTML = '<main><h1>KI-Rechner beendet.</h1><p>Neu starten: Startmenü → Ægis KI-Rechner.</p></main>'; } };
setInterval(() => { if (left > 0) { left -= 1; tick(); if (left === 0) load(); } }, 1000);
setInterval(() => { if (document.visibilityState === 'visible') load(); }, 4000);
load();
</script>
</body>
</html>
"""
PAGE = PAGE.replace("__LOGO__", LOGO)
