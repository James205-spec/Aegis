// Terminal (aegis/terminal, 2026-12-09/10): echte Shell des Geräts, auf dem Ægis läuft (Pi, Mac, PC), in
// Ægis-Optik – als eigenes Fenster über der App: geht im Vollbild auf, lässt sich verkleinern, verschieben, in der
// Größe ziehen und ablegen (Leiste unten rechts) und bleibt beim Seitenwechsel offen. Mit Reitern, gespeicherten
// SSH-Servern, „run <werkzeug>“ für OSINT, Adresse in 3D und jedes Chat-Werkzeug, auf dem Handy mit Tastenleiste.
// Nicht-Admins (oder abgeschaltete Shell) bekommen die Ægis-Konsole: nur run-Befehle, Zeileneingabe im Browser.
//
// Tempo (2026-12-10): xterm zeichnet über WebGL (Rückfall DOM),
// das Fenster hat keine Dauer-Animationen und keine Glas-Effekte (die ließen jedes Zeichen 60–150 ms warten), und
// Fenster samt Reitern bleiben im Speicher – beim Wiederöffnen wird nichts neu geladen.
// xterm.js liegt unter /static/vendor/xterm (MIT) und wird erst geladen, wenn das Terminal aufgeht.
// i18n: all texts from the catalog
import { del, get, post, put } from '../api.js';
import { navigate } from '../app.js';
import { actionSheet, clear, confirmDialog, h, icon, modal, toast } from '../ui.js';
import { isPhone, onLongPress } from '../native.js';
import { siteViewer } from '../scene3d.js';
import { t } from '../i18n.js';

function loadCss() {
  for (const [id, href] of [['xterm-css', '/static/vendor/xterm/xterm.css'], ['term-css', '/static/css/terminal.css']]) {
    if (!document.getElementById(id)) document.head.append(h('link', { id, rel: 'stylesheet', href }));
  }
}

let lib = null;
const loadXterm = () => {
  lib ||= Promise.all([import('/static/vendor/xterm/xterm.mjs'), import('/static/vendor/xterm/addon-fit.mjs'),
    import('/static/vendor/xterm/addon-web-links.mjs'), import('/static/vendor/xterm/addon-webgl.mjs').catch(() => null)])
    .then(([x, f, w, g]) => ({ Terminal: x.Terminal, FitAddon: f.FitAddon, WebLinksAddon: w.WebLinksAddon, WebglAddon: g?.WebglAddon }));
  return lib;
};
// WebGL zeichnet ein Vielfaches schneller als das DOM – aber nur mit echter Grafikkarte. Software-Grafik (SwiftShader,
// llvmpipe: Rechner ohne GPU-Beschleunigung, Remote-Desktop) ist langsamer als das DOM und ließ große Flächen leer,
// dort zeichnet das DOM. Geht der Kontext verloren (Treiber, zu viele Reiter), fällt der Reiter auf das DOM zurück.
// Abschaltbar für Fehlersuche: localStorage „aegis.terminal.zeichnen“ = „dom“.
let webglChecked = null;
const webglWanted = () => {
  if (webglChecked !== null) return webglChecked;
  webglChecked = false;
  try { if (localStorage.getItem('aegis.terminal.zeichnen') === 'dom') return false; } catch { /* privat */ }
  try {
    const gl = document.createElement('canvas').getContext('webgl2');
    if (!gl) return false;
    const ext = gl.getExtension('WEBGL_debug_renderer_info');
    const renderer = String(ext ? gl.getParameter(ext.UNMASKED_RENDERER_WEBGL) : gl.getParameter(gl.RENDERER));
    gl.getExtension('WEBGL_lose_context')?.loseContext();
    webglChecked = !/swiftshader|llvmpipe|softpipe|software|basic render/i.test(renderer);
  } catch { webglChecked = false; }
  return webglChecked;
};

const THEME = {
  background: '#030817', foreground: '#dbe7ff', cursor: '#4fd1ff', cursorAccent: '#020611',
  selectionBackground: 'rgba(79, 209, 255, .28)',
  black: '#0b1220', red: '#f87171', green: '#4ade80', yellow: '#fbbf24', blue: '#60a5fa', magenta: '#a78bfa', cyan: '#4fd1ff', white: '#dbe7ff',
  brightBlack: '#5b6b88', brightRed: '#fca5a5', brightGreen: '#86efac', brightYellow: '#fde68a', brightBlue: '#93c5fd', brightMagenta: '#c4b5fd', brightCyan: '#a5f3fc', brightWhite: '#ffffff',
};
const FONT = '"JetBrains Mono", "SF Mono", SFMono-Regular, ui-monospace, Menlo, Consolas, "Liberation Mono", monospace';
const E = '\x1b[';
const tc = (r, g, b) => `${E}38;2;${r};${g};${b}m`;
const R = `${E}0m`;
const CY = tc(79, 209, 255); const VI = tc(167, 139, 250); const GR = tc(74, 222, 128); const GY = tc(120, 138, 170);

// Großes ÆGIS in Blockschrift, Verlauf von Cyan nach Violett (Spalte für Spalte)
const LOGO = [
  ' ▄██████████  ▄██████▄   ▄█  ▄███████▄',
  '██▀  ██▄▄▄▄  ██▀    ▀▀  ██  ██▀    ▀▀',
  '█████████▀▀  ██  ▄▄▄▄   ██  ▀██████▄ ',
  '██   ██      ██▄   ██▀  ██  ▄▄    ▀██',
  '██   ███████  ▀█████▀   ██  ▀███████▀',
];
function logo(cols) {
  if (cols < 42) return `\r\n  ${CY}Æ G I S${R}  ${GY}// TERMINAL${R}\r\n`;
  const width = LOGO[0].length;
  return '\r\n' + LOGO.map((line) => '  ' + [...line].map((ch, i) => {
    const f = i / width;
    return ch === ' ' ? ' ' : `${tc(Math.round(79 + (167 - 79) * f), Math.round(209 + (139 - 209) * f), 255 - Math.round(5 * f))}${ch}`;
  }).join('') + R).join('\r\n') + `\r\n  ${GY}${'─'.repeat(10)} T E R M I N A L ${'─'.repeat(10)}${R}\r\n`;
}

// --- Speicher: Fenster und Reiter leben über Seitenwechsel hinweg -----------------------------------------------
const tabs = new Map(); // id → Tab
let activeId = null;
let info = null;
let current = null; // das Fenster (Rückrufe für Reiter, Sperre, 3D)
const motionOk = () => !window.matchMedia?.('(prefers-reduced-motion: reduce)').matches;
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

// --- Zeileneingabe im Browser (Ægis-Konsole und Windows ohne ConPTY) ---------------------------------------------
class LineEditor {
  constructor(term, { prompt = '', onLine, complete }) {
    Object.assign(this, { term, prompt, onLine, complete, buf: '', pos: 0, history: [], hist: -1, busy: false });
  }
  show() { this.term.write(`\r${E}2K${this.prompt}${this.buf}`); if (this.pos < this.buf.length) this.term.write(`${E}${this.buf.length - this.pos}D`); }
  insert(text) { this.buf = this.buf.slice(0, this.pos) + text + this.buf.slice(this.pos); this.pos += text.length; this.show(); }
  handle(data) {
    if (this.busy) { if (data === '\x03') this.onAbort?.(); return; }
    const seqs = data.match(/\x1b\[[0-9;]*[A-Za-z~]|\x1bO[A-Z]|\x1b.|[\s\S]/g) || [];
    for (const s of seqs) {
      if (s === '\r' || s === '\n') {
        const line = this.buf;
        this.term.write('\r\n');
        if (line.trim() && this.history[this.history.length - 1] !== line) this.history.push(line);
        this.buf = ''; this.pos = 0; this.hist = -1;
        this.onLine(line);
        if (this.busy) return;
      } else if (s === '\x7f' || s === '\b') {
        if (this.pos > 0) { this.buf = this.buf.slice(0, this.pos - 1) + this.buf.slice(this.pos); this.pos -= 1; this.show(); }
      } else if (s === `${E}D`) { if (this.pos > 0) { this.pos -= 1; this.term.write(s); } }
      else if (s === `${E}C`) { if (this.pos < this.buf.length) { this.pos += 1; this.term.write(s); } }
      else if (s === `${E}A` || s === `${E}B`) {
        if (!this.history.length) continue;
        const up = s === `${E}A`;
        this.hist = this.hist < 0 ? (up ? this.history.length - 1 : -1) : this.hist + (up ? -1 : 1);
        this.hist = Math.max(-1, Math.min(this.history.length - 1, this.hist));
        this.buf = this.hist < 0 ? '' : this.history[this.hist]; this.pos = this.buf.length; this.show();
      } else if (s === `${E}H` || s === '\x01') { this.pos = 0; this.show(); }
      else if (s === `${E}F` || s === '\x05') { this.pos = this.buf.length; this.show(); }
      else if (s === '\x03') { this.term.write('^C\r\n'); this.buf = ''; this.pos = 0; this.show(); }
      else if (s === '\x15') { this.buf = this.buf.slice(this.pos); this.pos = 0; this.show(); }
      else if (s === '\x0c') { this.term.clear(); this.show(); }
      else if (s === '\t') { const next = this.complete?.(this.buf); if (next) { this.buf = next; this.pos = next.length; this.show(); } }
      else if (s.length === 1 && s >= ' ') this.insert(s);
      else if (s.length > 1 && !s.startsWith('\x1b')) this.insert(s);
    }
  }
}

const RUN_WORDS = ['osint', 'person', 'sanktion', 'adresse3d', 'system', 'server', 'werkzeuge', 'hilfe'];
function completeRun(buf) {
  const m = /^(\s*run\s+)(\S*)$/.exec(buf);
  if (m) { const hit = RUN_WORDS.filter((w) => w.startsWith(m[2])); return hit.length === 1 ? `${m[1]}${hit[0]} ` : null; }
  if ('run'.startsWith(buf.trim()) && buf.trim()) return 'run ';
  return null;
}

/** run-Befehl über die Anmeldung (Konsole/Zeilen-Shell): Ausgabe Stück für Stück ins Terminal. */
async function runLine(term, line, signal) {
  const response = await fetch('/api/terminal/run', {
    method: 'POST', credentials: 'same-origin', signal, headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ line, cols: term.cols }),
  });
  if (!response.ok) {
    let msg = t('terminal.fehler', { status: response.status });
    try { msg = (await response.json()).detail || msg; } catch { /* Text */ }
    term.write(`  ${tc(248, 113, 113)}✖ ${msg}${R}\r\n`);
    return;
  }
  const reader = response.body.getReader();
  const decoder = new TextDecoder();
  for (;;) {
    const { value, done } = await reader.read();
    if (done) break;
    term.write(decoder.decode(value, { stream: true }));
  }
}

// --- ein Reiter ---------------------------------------------------------------------------------------------------
class Tab {
  constructor(data, { fresh = false } = {}) {
    Object.assign(this, { id: data.id, label: data.label, kind: data.kind, mode: data.mode, hostId: data.host_id || '',
      created: (data.created_at || Date.now() / 1000) * 1000, offset: fresh ? 0 : 0, running: data.running !== false,
      exitCode: data.exit_code ?? null, fresh, local: data.kind === 'konsole' });
    this.el = h('div', { class: 'term-screen-pane', 'data-tab': this.id });
    this.term = null; this.fit = null; this.abort = null; this.pending = ''; this.flushing = false; this.ctrlNext = false;
    this.replaying = !fresh;
  }

  async mount() {
    if (this.term) return;
    const { Terminal, FitAddon, WebLinksAddon, WebglAddon } = await loadXterm();
    this.term = new Terminal({
      theme: THEME, fontFamily: FONT, fontSize: isPhone() ? 12.5 : 14, lineHeight: 1.18,
      cursorBlink: true, cursorStyle: 'bar', cursorWidth: 2, scrollback: 8000, macOptionIsMeta: true,
      allowProposedApi: true,
      linkHandler: { allowNonHttpProtocols: true, activate: (_e, uri) => openLink(uri) },
    });
    this.fit = new FitAddon();
    this.term.loadAddon(this.fit);
    this.term.loadAddon(new WebLinksAddon((_e, uri) => openLink(uri)));
    this.term.open(this.el);
    if (WebglAddon && webglWanted()) {
      try {
        const gl = new WebglAddon();
        gl.onContextLoss(() => { gl.dispose(); this.el.dataset.renderer = 'dom'; });
        this.term.loadAddon(gl);
        this.el.dataset.renderer = 'webgl';
      } catch { this.el.dataset.renderer = 'dom'; }
    } else this.el.dataset.renderer = 'dom';
    // Schrift kommt nach: Zeichen-Atlas neu aufbauen und alles neu malen (sonst bleibt die erste Seite leer)
    document.fonts?.ready.then(() => { if (this.term) { this.term.clearTextureAtlas?.(); this.repaintAll(); } });
    // Bildschirminhalt als Text (Tests, Barrierefreiheit): mit WebGL gibt es keine Textzeilen im DOM
    this.el.aegisText = () => {
      const buf = this.term.buffer.active;
      const lines = [];
      for (let i = 0; i < buf.length; i += 1) lines.push(buf.getLine(i)?.translateToString(true) ?? '');
      return lines.join('\n');
    };
    this.term.parser.registerOscHandler(7777, (data) => { this.onAegis(data); return true; });
    this.term.onData((data) => this.input(data));
    this.term.attachCustomKeyEventHandler((event) => {
      // Strg+Umschalt+C/V bzw. Cmd+C/V: Kopieren/Einfügen statt Steuerzeichen
      if (event.type === 'keydown' && (event.ctrlKey && event.shiftKey || event.metaKey) && event.key.toLowerCase() === 'c' && this.term.hasSelection()) {
        navigator.clipboard?.writeText(this.term.getSelection()); return false;
      }
      return true;
    });
    this.el.addEventListener('keydown', (event) => event.stopPropagation()); // Escape gehört der Shell (vim …)
    if (this.local || this.mode === 'pipe') this.setupEditor();
  }

  setupEditor() {
    const konsole = this.local;
    this.editor = new LineEditor(this.term, {
      prompt: konsole ? t('terminal.gisKonsole', { CY, R, VI, R4: R, CY5: CY, R6: R }) : '',
      complete: completeRun,
      onLine: (line) => this.onEditorLine(line),
    });
    this.editor.onAbort = () => this.runAbort?.abort();
  }

  async onEditorLine(line) {
    const text = line.trim();
    const isRun = /^run(\s|$)/.test(text);
    if (this.local || isRun) {
      if (!text) { this.editor.show(); return; }
      if (['clear', 'cls'].includes(text)) { this.term.clear(); this.editor.show(); return; }
      if (['hilfe', 'help'].includes(text)) return this.runIt('run hilfe');
      if (/^ssh\s+\S+/.test(text) && info?.shell && info.unlocked) {
        const ref = text.split(/\s+/)[1];
        const host = (info.hosts || []).find((x) => [x.alias, x.name, x.host, x.id].includes(ref));
        if (host) { current?.connect(host); this.editor.show(); return; }
      }
      if (!isRun) { this.term.write(t('terminal.hierGehenNurGis', { GY, CY, R })); this.editor.show(); return; }
      return this.runIt(text);
    }
    this.send(`${line}\r\n`);
  }

  async runIt(line) {
    this.editor.busy = true;
    this.runAbort = new AbortController();
    this.replaying = false;
    try { await runLine(this.term, line.replace(/^\s*run\s*/, ''), this.runAbort.signal); } catch (error) {
      if (error.name === 'AbortError') this.term.write(`\r\n  ${GY}abgebrochen${R}\r\n`);
      else this.term.write(`  ${tc(248, 113, 113)}✖ ${error.message}${R}\r\n`);
    }
    this.editor.busy = false;
    if (this.local) this.editor.show();
    else this.send('\r\n');
  }

  input(data) {
    if (this.ctrlNext && data.length === 1) {
      this.ctrlNext = false; current?.ctrlState(false);
      const code = data.toUpperCase().charCodeAt(0);
      if (code >= 64 && code <= 95) data = String.fromCharCode(code - 64);
    }
    if (this.editor) { this.editor.handle(data); return; }
    if (!this.running) { if (data === '\r') current?.restart(this); return; }
    if (this.dropReport(data)) return;
    this.send(data);
  }

  // Antworten, die xterm.js selbst auf Terminal-Abfragen schickt (Geräteattribute ESC[?1;2c, Cursorposition ESC[r;cR).
  // Beim Wiederanzeigen alter Ausgabe beantwortet xterm alte Abfragen noch einmal – die Shell sähe sie als getippten
  // Text (Windows 10: „[?1;2c“ in der PowerShell). Unter Windows fragt außer ConPTY beim Start niemand Geräteattribute ab.
  dropReport(data) {
    if (!/^\x1b\[[?>]?[\d;]*[cRn]$/.test(data)) return false;
    if (this.replaying) return true;
    return this.mode === 'conpty' && data.endsWith('c') && Date.now() - this.created > 4000;
  }

  send(data) {
    if (this.local) return;
    this.pending += data;
    if (!this.flushing) this.flush();
  }

  async flush() {
    this.flushing = true;
    while (this.pending) {
      const data = this.pending; this.pending = '';
      try { await post(`/terminal/sitzungen/${this.id}/eingabe`, { data }); } catch (error) {
        if (error.status === 423) current?.locked();
        else if (error.status === 404 || error.status === 409) this.ended(null);
        this.pending = '';
        break;
      }
    }
    this.flushing = false;
  }

  onAegis(data) {
    const [kind, value] = data.split(';');
    if (kind === 'aegis-3d' && value && !this.replaying) current?.show3d(value);
  }

  async stream() {
    if (this.local || this.abort || !this.running) return;
    const abort = new AbortController();
    this.abort = abort;
    let delay = 600;
    while (!abort.signal.aborted && this.running) {
      try {
        const response = await fetch(`/api/terminal/sitzungen/${this.id}/ausgabe?ab=${this.offset}`, { credentials: 'same-origin', signal: abort.signal });
        if (response.status === 423) { current?.locked(); break; }
        if (response.status === 404) { this.ended(null, t('terminal.sitzungNichtMehrVorhanden')); break; }
        if (!response.ok) throw new Error(String(response.status));
        current?.online(true);
        const reader = response.body.getReader();
        const decoder = new TextDecoder();
        let rest = '';
        let first = true;
        for (;;) {
          const { value, done } = await reader.read();
          if (done) break;
          rest += decoder.decode(value, { stream: true });
          const lines = rest.split('\n');
          rest = lines.pop();
          for (const line of lines) {
            if (!line || line === '{}') continue;
            const msg = JSON.parse(line);
            if (first) {
              // Erst wenn der Rückblick fertig gezeichnet ist, gelten Antworten von xterm wieder als Eingabe.
              first = false;
              const replayed = this.replaying;
              this.term.write(msg.o || '', () => { this.replaying = false; if (replayed) this.repaint(); });
              if (msg.o) this.offset = msg.n;
            } else if (msg.o) { this.term.write(msg.o); this.offset = msg.n; }
            if (msg.exit !== undefined) { this.offset = msg.n; this.ended(msg.exit); }
          }
        }
        delay = 600;
      } catch (error) {
        if (abort.signal.aborted) break;
        current?.online(false);
      }
      if (abort.signal.aborted || !this.running) break;
      await sleep(delay);
      delay = Math.min(delay * 2, 8000);
    }
    if (this.abort === abort) this.abort = null;
  }

  stop() { this.abort?.abort(); this.abort = null; }

  ended(code, text = '') {
    if (!this.running) return;
    this.running = false; this.exitCode = code;
    const msg = text || (this.kind === 'ssh' ? t('terminal.verbindungBeendet') : t('terminal.sitzungBeendet')) + (code ? t('terminal.code', { code }) : '');
    this.term?.write(t('terminal.enterNeuStarten', { GY, R, tc: tc(251, 191, 36), msg, R5: R, GY6: GY, R7: R }));
    current?.drawTabs();
  }

  // ConPTY (Windows) zeichnet mit festen Bildschirmzeilen: Nach dem Wiederanzeigen passt der Rückblick nicht mehr zu
  // seinen Zeilen. Eine kurze Größenänderung lässt ConPTY den sichtbaren Bereich neu zeichnen.
  repaint() {
    if (this.mode !== 'conpty' || !this.term || !this.running) return;
    const { cols, rows } = this.term;
    post(`/terminal/sitzungen/${this.id}/groesse`, { cols: Math.max(cols - 1, 20), rows })
      .then(() => post(`/terminal/sitzungen/${this.id}/groesse`, { cols, rows })).catch(() => {});
  }

  /** Ganzen sichtbaren Bereich neu malen (nach Sichtbarwerden, Größenänderung, Schriftwechsel). */
  repaintAll() {
    if (this.term) requestAnimationFrame(() => this.term?.refresh(0, this.term.rows - 1));
  }

  resize() {
    if (!this.term || !this.el.isConnected || !this.el.offsetParent) return;
    try { this.fit.fit(); } catch { return; }
    this.repaintAll();
    const { cols, rows } = this.term;
    if (this.local || !this.running || (cols === this.sentCols && rows === this.sentRows)) return;
    this.sentCols = cols; this.sentRows = rows;
    clearTimeout(this.sizeTimer);
    this.sizeTimer = setTimeout(() => post(`/terminal/sitzungen/${this.id}/groesse`, { cols, rows }).catch(() => {}), 120);
  }

  async boot(lines) {
    const term = this.term;
    term.write(logo(term.cols));
    for (const line of lines) {
      if (motionOk()) await sleep(70);
      term.write(`  ${GR}[ OK ]${R} ${line}\r\n`);
    }
    term.write('\r\n');
  }

  dispose() { this.stop(); this.term?.dispose(); this.el.remove(); }
}

function openLink(uri) {
  // Links aus dem Terminal öffnen die Seite dahinter: Vollbild-Fenster macht dafür Platz (wird zum freien Fenster)
  const page = uri.startsWith('aegis:') ? uri.slice(6) : '';
  if (page) { current?.setState('float'); navigate(page); return; }
  if (uri.startsWith('aegis-file:')) { window.open(uri.slice(11), '_blank', 'noopener'); return; }
  if (/^https?:\/\//.test(uri)) window.open(uri, '_blank', 'noopener');
}

// --- Fenster: Vollbild, frei (verschieben, Größe ziehen) oder abgelegt -------------------------------------------
const GEO_KEY = 'aegis.terminal.fenster';
const SIDE_KEY = 'aegis.terminal.seite';
const store = {
  get(key) { try { return JSON.parse(localStorage.getItem(key) || 'null'); } catch { return null; } },
  set(key, value) { try { localStorage.setItem(key, JSON.stringify(value)); } catch { /* privat */ } },
};
// Große Monitore vergrößern die App mit CSS zoom (scale.js): Zeiger-Koordinaten sind ungezoomt
const zoom = () => parseFloat(document.documentElement.style.zoom) || 1;
const viewport = () => ({ w: window.innerWidth / zoom(), h: window.innerHeight / zoom() });

function defaultGeo() {
  const { w, h: vh } = viewport();
  const width = Math.min(1180, Math.round(w * 0.78));
  const height = Math.min(760, Math.round(vh * 0.76));
  return { x: Math.round((w - width) / 2), y: Math.round((vh - height) / 2.4), w: width, h: height };
}
function clampGeo(geo) {
  const { w, h: vh } = viewport();
  const width = Math.max(420, Math.min(geo.w, w - 16));
  const height = Math.max(300, Math.min(geo.h, vh - 16));
  return { w: width, h: height, x: Math.min(Math.max(geo.x, 120 - width), w - 120), y: Math.min(Math.max(geo.y, 0), vh - 48) };
}

let win = null; // das eine Fenster

/** Terminal öffnen: Vollbild, wenn es zu war oder abgelegt ist; ein freies Fenster bleibt frei und kommt nach vorn. */
export async function openTerminal() {
  loadCss();
  if (!win) win = buildWindow();
  await win.open();
  return win;
}

/** Abmelden: Fenster und alle Reiter weg (die Sitzungen räumt der Server auf). */
export function closeTerminal() {
  if (!win) return;
  win.destroy();
  win = null;
}

function buildWindow() {
  const status = { online: true, state: 'closed', geo: clampGeo(store.get(GEO_KEY) || defaultGeo()), side: store.get(SIDE_KEY) ?? true };
  const sub = h('small', { class: 'term-sub' });
  const headActions = h('div', { class: 'term-head-actions' });
  const fullscreenOk = !!document.fullscreenEnabled;
  const ctl = (name, label, onClick, iconName) => h('button', { class: `term-ctl ${name}`, type: 'button', title: label, 'aria-label': label, onClick }, icon(iconName, 14));
  const btnMin = ctl('min', t('terminal.ablegen'), () => setState('min'), 'minus');
  const btnMax = ctl('max', t('terminal.verkleinern'), () => setState(status.state === 'max' ? 'float' : 'max'), 'restore');
  const btnFull = fullscreenOk ? ctl('full', t('terminal.echtesVollbild'), toggleFullscreen, 'expand') : null;
  const btnClose = ctl('close', t('common.close'), () => hide(), 'x');
  const titlebar = h('header', { class: 'term-titlebar' },
    h('div', { class: 'term-title' }, h('span', { class: 'term-glyph', 'aria-hidden': 'true' }, '›_'),
      h('div', { class: 'term-title-text' }, h('h1', {}, t('terminal.terminal')), sub)),
    headActions,
    h('div', { class: 'term-ctls' }, btnMin, btnMax, btnFull, btnClose));

  const tabBar = h('div', { class: 'term-tabs', role: 'tablist' });
  const screen = h('div', { class: 'term-screen' });
  const hud = h('div', { class: 'term-hud' });
  const side = h('aside', { class: 'term-side' });
  const keys = h('div', { class: 'term-keys' });
  const chips = h('div', { class: 'term-chips' });
  const stage = h('section', { class: 'term-stage' },
    hud, tabBar, h('div', { class: 'term-frame' }, screen, h('div', { class: 'term-scan', 'aria-hidden': 'true' })), chips, keys);
  const layout = h('div', { class: 'term-layout' }, stage, side);
  const grip = h('div', { class: 'term-resize', 'aria-hidden': 'true' });
  const el = h('div', { class: 'term-window', role: 'dialog', 'aria-label': t('terminal.terminal'), 'data-no-pull': '', 'data-state': 'closed' },
    h('span', { class: 'term-corner tl' }), h('span', { class: 'term-corner tr' }), h('span', { class: 'term-corner bl' }), h('span', { class: 'term-corner br' }),
    titlebar, layout, grip);
  const dock = h('button', { class: 'term-dock', type: 'button', title: t('terminal.terminalWiederOeffnen'), 'aria-label': t('terminal.terminalWiederOeffnen'), onClick: () => setState(status.lastOpen || 'max') },
    h('span', { class: 'term-dock-glyph' }, '›_'), h('span', { class: 'term-dock-label' }, t('terminal.terminal')), h('span', { class: 'term-dock-count' }));
  document.body.append(el, dock);

  const active = () => tabs.get(activeId);

  // --- Zustände ---------------------------------------------------------------------------------------------------
  function applyGeo() {
    if (status.state !== 'float') { el.style.removeProperty('left'); el.style.removeProperty('top'); el.style.removeProperty('width'); el.style.removeProperty('height'); return; }
    const g = status.geo;
    Object.assign(el.style, { left: `${g.x}px`, top: `${g.y}px`, width: `${g.w}px`, height: `${g.h}px` });
  }
  function setState(state) {
    if (state === 'float' && isPhone()) state = 'max'; // Handy: immer ganzer Bildschirm
    const was = status.state;
    status.state = state;
    if (state === 'max' || state === 'float') status.lastOpen = state;
    el.dataset.state = state;
    el.classList.toggle('open', state === 'max'); // Vollbild sperrt Gesten der Seite dahinter (native.js)
    dock.classList.toggle('show', state === 'min');
    document.documentElement.classList.toggle('term-max', state === 'max');
    const maxLabel = state === 'max' ? t('terminal.verkleinern') : t('terminal.vollbild');
    btnMax.title = maxLabel; btnMax.setAttribute('aria-label', maxLabel);
    btnMax.replaceChildren(icon(state === 'max' ? 'restore' : 'maximize', 14));
    applyGeo();
    narrowCheck();
    if ((state === 'max' || state === 'float') && was !== state) {
      requestAnimationFrame(() => { active()?.resize(); if (!isPhone()) active()?.term?.focus(); });
      for (const tab of tabs.values()) if (tab.id === activeId) tab.stream();
    }
    drawDock();
  }
  function hide() {
    if (document.fullscreenElement === el) document.exitFullscreen?.().catch(() => {});
    setState('closed');
    // Sitzungen laufen auf dem Server weiter; die Reiter bleiben hier im Speicher und hören nur auf zu lauschen
    for (const tab of tabs.values()) tab.stop();
  }
  function drawDock() {
    const running = [...tabs.values()].filter((tab) => !tab.local && tab.running).length;
    dock.querySelector('.term-dock-count').textContent = running ? String(running) : '';
  }
  async function toggleFullscreen() {
    try {
      if (document.fullscreenElement) await document.exitFullscreen();
      else { setState('max'); await el.requestFullscreen(); }
    } catch { toast(t('terminal.echtesVollbildGehtHier')); }
  }
  document.addEventListener('fullscreenchange', () => {
    el.classList.toggle('fullscreen', document.fullscreenElement === el);
    requestAnimationFrame(() => active()?.resize());
  });

  // Schmal (freies Fenster, Handy): Seitenleiste wird zur Schublade
  function narrowCheck() {
    const narrow = el.offsetWidth < 900;
    el.classList.toggle('narrow', narrow);
    el.classList.toggle('side-open', narrow ? !!status.drawer : !!status.side);
  }
  function toggleSide() {
    if (el.classList.contains('narrow')) status.drawer = !status.drawer;
    else { status.side = !status.side; store.set(SIDE_KEY, status.side); }
    narrowCheck();
    requestAnimationFrame(() => active()?.resize());
  }

  // Verschieben an der Titelleiste (nur per transform während des Ziehens: kein Neu-Layout je Mausbewegung)
  titlebar.addEventListener('pointerdown', (event) => {
    if (event.button !== 0 || event.target.closest('button, a, input') || isPhone()) return;
    const start = { x: event.clientX, y: event.clientY };
    let moved = false;
    const z = zoom();
    const onMove = (e) => {
      const dx = (e.clientX - start.x) / z; const dy = (e.clientY - start.y) / z;
      if (!moved && Math.hypot(dx, dy) < 5) return;
      if (!moved) {
        moved = true;
        el.classList.add('dragging');
        if (status.state === 'max') {
          // aus dem Vollbild ziehen: freies Fenster unter dem Zeiger (wie bei macOS/Windows)
          const ratio = (start.x / z) / viewport().w;
          status.geo = clampGeo({ ...status.geo, x: start.x / z - status.geo.w * ratio, y: start.y / z - 18 });
          setState('float');
        }
      }
      el.style.transform = `translate3d(${dx}px, ${dy}px, 0)`;
    };
    const onUp = (e) => {
      window.removeEventListener('pointermove', onMove);
      window.removeEventListener('pointerup', onUp);
      el.classList.remove('dragging');
      el.style.removeProperty('transform');
      if (!moved) return;
      const dx = (e.clientX - start.x) / z; const dy = (e.clientY - start.y) / z;
      status.geo = clampGeo({ ...status.geo, x: status.geo.x + dx, y: status.geo.y + dy });
      store.set(GEO_KEY, status.geo);
      applyGeo();
    };
    window.addEventListener('pointermove', onMove);
    window.addEventListener('pointerup', onUp);
  });
  titlebar.addEventListener('dblclick', (event) => {
    if (event.target.closest('button, a, input') || isPhone()) return;
    setState(status.state === 'max' ? 'float' : 'max');
  });
  // Größe ziehen (Ecke unten rechts)
  grip.addEventListener('pointerdown', (event) => {
    if (event.button !== 0 || status.state !== 'float') return;
    event.preventDefault();
    const start = { x: event.clientX, y: event.clientY, w: status.geo.w, h: status.geo.h };
    const z = zoom();
    el.classList.add('resizing');
    const onMove = (e) => {
      status.geo = clampGeo({ ...status.geo, w: start.w + (e.clientX - start.x) / z, h: start.h + (e.clientY - start.y) / z });
      applyGeo();
    };
    const onUp = () => {
      window.removeEventListener('pointermove', onMove);
      window.removeEventListener('pointerup', onUp);
      el.classList.remove('resizing');
      store.set(GEO_KEY, status.geo);
      narrowCheck();
      active()?.resize();
    };
    window.addEventListener('pointermove', onMove);
    window.addEventListener('pointerup', onUp);
  });
  const onWindowResize = () => {
    if (status.state === 'float') { status.geo = clampGeo(status.geo); applyGeo(); }
    narrowCheck();
  };
  window.addEventListener('resize', onWindowResize);

  // HUD: Live-Punkt, Gerät, Modus, Laufzeit des Reiters
  const clock = h('span', { class: 'term-clock' }, '00:00:00');
  const live = h('span', { class: 'term-live' }, h('i'), 'LIVE');
  function drawHud() {
    const modeLabel = { pty: 'PTY', conpty: 'CONPTY', pipe: t('terminal.modeLines'), konsole: t('terminal.modeConsole') }[info.mode] || String(info.mode || '').toUpperCase();
    clear(hud, live, h('span', { class: 'term-hud-item' }, icon('server', 13), `${info.device.name}`),
      h('span', { class: 'term-hud-item dim' }, `${info.device.system} · ${info.device.machine}`),
      h('span', { class: 'term-hud-gap' }),
      h('span', { class: 'term-hud-item dim' }, icon('lock', 12), 'AES-256'),
      h('span', { class: 'term-hud-item mode' }, modeLabel), clock);
    sub.textContent = info.shell ? t('terminal.shellAufRunHilfe', { name: info.device.name }) : t('terminal.gisKonsoleRunHilfe');
  }
  const tick = setInterval(() => {
    const tab = active();
    if (!tab || status.state === 'closed' || status.state === 'min') return;
    const s = Math.max(0, Math.floor((Date.now() - tab.created) / 1000));
    const text = [s / 3600, (s % 3600) / 60, s % 60].map((v) => String(Math.floor(v)).padStart(2, '0')).join(':');
    if (clock.textContent !== text) clock.textContent = text;
  }, 1000);

  // Kopf-Aktionen
  function drawHead() {
    clear(headActions,
      info.shell && info.unlocked ? h('button', { class: 'btn small term-new', type: 'button', onClick: () => newShell() }, icon('plus', 14), h('span', {}, t('terminal.neueShell'))) : null,
      info.shell ? h('button', { class: 'btn small ghost term-server-btn', type: 'button', onClick: () => editHost() }, icon('server', 14), h('span', {}, t('terminal.server'))) : null,
      h('button', { class: 'term-ctl side', type: 'button', title: t('terminal.seitenleiste'), 'aria-label': t('terminal.seitenleisteEinAus'), onClick: toggleSide }, icon('sidebar', 15)),
      info.admin ? h('button', { class: 'term-ctl', type: 'button', title: t('terminal.mehr'), 'aria-label': t('terminal.mehr'), onClick: openMenu }, icon('more', 16)) : null);
  }

  function openMenu() {
    const actions = [];
    if (info.shell && info.unlocked) {
      actions.push({ label: t('terminal.gisSSHSchluessel'), icon: 'key', run: showKey });
      actions.push({ label: t('terminal.terminalSperren'), icon: 'lock', run: async () => { await post('/terminal/sperren'); await reload(); } });
    }
    if (info.admin) {
      actions.push(info.shell_enabled
        ? { label: t('terminal.shellFuerAlleAbschalten'), icon: 'x', danger: true, run: async () => {
          if (!await confirmDialog(t('terminal.shellAbschalten'), t('terminal.alleOffenenTerminalSitzungen'), t('terminal.abschalten'))) return;
          await put('/terminal/einstellungen', { shell: false }); disposeAll(); await reload();
        } }
        : { label: t('terminal.shellWiederEinschalten'), icon: 'check', run: async () => { await put('/terminal/einstellungen', { shell: true }); await reload(); } });
    }
    actionSheet({ title: t('terminal.terminal'), actions });
  }

  // Reiter
  function drawTabs() {
    clear(tabBar, [...tabs.values()].map((tab) => {
      const dot = h('i', { class: `term-dot ${tab.running ? 'on' : 'off'} ${tab.kind}` });
      const btn = h('button', { class: `term-tab ${tab.id === activeId ? 'active' : ''}`, type: 'button', role: 'tab', 'aria-selected': String(tab.id === activeId), onClick: () => select(tab.id) },
        dot, h('span', { class: 'term-tab-label' }, tab.label),
        tab.local ? null : h('span', { class: 'term-tab-x', role: 'button', title: t('common.close'), 'aria-label': t('terminal.schliessen', { label: tab.label }), onClick: (e) => { e.stopPropagation(); closeTab(tab); } }, icon('x', 12)));
      onLongPress(btn, () => actionSheet({ title: tab.label, actions: [
        { label: t('common.close'), icon: 'x', danger: true, run: () => closeTab(tab) },
      ] }));
      return btn;
    }), info.shell && info.unlocked ? h('button', { class: 'term-tab add', type: 'button', title: t('terminal.neueShell'), 'aria-label': t('terminal.neueShell'), onClick: () => newShell() }, icon('plus', 14)) : null);
    drawDock();
  }

  async function select(id) {
    const before = active();
    activeId = id;
    const tab = active();
    if (before && before !== tab) before.stop(); // nur der sichtbare Reiter lauscht
    for (const pane of screen.children) pane.classList.toggle('active', pane.dataset.tab === id);
    if (tab && !tab.el.isConnected) screen.append(tab.el);
    tab?.el.classList.add('active');
    drawTabs();
    await tab?.mount();
    requestAnimationFrame(() => { tab?.resize(); if (!isPhone()) tab?.term?.focus(); });
    tab?.stream();
  }

  async function closeTab(tab) {
    if (!tab.local) await del(`/terminal/sitzungen/${tab.id}`).catch(() => {});
    tabs.delete(tab.id);
    tab.dispose();
    if (activeId === tab.id) activeId = [...tabs.keys()].pop() || null;
    if (activeId) await select(activeId); else drawTabs();
    if (!tabs.size && info.shell && info.unlocked) await newShell();
    else if (!tabs.size) ensureConsole();
  }

  function disposeAll() { for (const tab of tabs.values()) tab.dispose(); tabs.clear(); activeId = null; }

  const size = () => {
    const tab = active();
    const cols = tab?.term?.cols || Math.max(40, Math.floor((screen.clientWidth - 24) / (isPhone() ? 7.6 : 8.5)));
    const rows = tab?.term?.rows || Math.max(10, Math.floor((screen.clientHeight - 16) / (isPhone() ? 15 : 16.5)));
    return { cols, rows };
  };

  async function spawn(body, bootLines) {
    let data;
    try { data = await post('/terminal/sitzungen', { ...size(), ...body }); } catch (error) {
      if (error.status === 423) { locked(); return null; }
      toast(error.message, 'error'); return null;
    }
    active()?.stop();
    const tab = new Tab(data, { fresh: true });
    tabs.set(tab.id, tab);
    activeId = tab.id;
    screen.append(tab.el);
    drawTabs();
    for (const pane of screen.children) pane.classList.toggle('active', pane === tab.el);
    await tab.mount();
    tab.resize();
    await tab.boot(bootLines);
    tab.stream();
    if (!isPhone()) tab.term.focus();
    return tab;
  }

  const newShell = () => spawn({ action: 'shell' }, [
    t('terminal.kernVerbunden', { GY, R, name: info.device.name, GY4: GY, R5: R, system: info.device.system }),
    t('terminal.sitzungAbgesichertNurFuer', { GY, R, GY3: GY, R4: R }),
    t('terminal.serverGespeichertSshKurzname', { count: (info.hosts || []).length, GY, R, CY, R5: R }),
    t('terminal.gisWerkzeugeBereitRun', { GY, R, CY, R4: R }),
  ]);

  async function connect(host) {
    await spawn({ action: 'ssh', host_id: host.id }, [`SSH → ${CY}${host.name}${R} ${GY}(${host.target})${R}`]);
    loadStatus();
  }

  async function restart(tab) {
    tabs.delete(tab.id); tab.dispose();
    if (tab.kind === 'ssh' && tab.hostId) { const host = (info.hosts || []).find((x) => x.id === tab.hostId); if (host) return connect(host); }
    return newShell();
  }

  function ensureConsole() {
    if (tabs.has('konsole')) return select('konsole');
    const tab = new Tab({ id: 'konsole', label: t('terminal.gisKonsole2'), kind: 'konsole', mode: 'konsole' }, { fresh: true });
    tabs.set(tab.id, tab);
    activeId = tab.id;
    screen.append(tab.el);
    drawTabs();
    return tab.mount().then(async () => {
      for (const pane of screen.children) pane.classList.toggle('active', pane === tab.el);
      tab.resize();
      await tab.boot([
        t('terminal.gisKonsole3', { GY, R, name: info.device.name }),
        info.admin ? t('terminal.shellIstHierGehen', { v1: info.shell_enabled ? t('terminal.shellLocked') : t('terminal.shellOff'), GY, R }) : t('terminal.werkzeugeMitDeinenRechten', { GY, R }),
        t('terminal.losGehtSMit', { CY, R }),
      ]);
      tab.editor.show();
      if (!isPhone()) tab.term.focus();
    });
  }

  // Sperre: Anmeldepasswort, gilt 8 Stunden für diese Anmeldung
  let lockCard = null;
  function locked() {
    info.unlocked = false;
    if (lockCard?.isConnected) return;
    const field = h('input', { type: 'password', class: 'term-lock-input', placeholder: t('terminal.anmeldepasswort'), autocomplete: 'current-password', 'aria-label': t('terminal.anmeldepasswort') });
    const error = h('small', { class: 'term-lock-error' });
    const submit = async (event) => {
      event?.preventDefault();
      try {
        await post('/terminal/entsperren', { password: field.value });
        lockCard.classList.add('opening');
        await sleep(motionOk() ? 320 : 0);
        lockCard.remove();
        await reload();
      } catch (err) { error.textContent = err.message; field.select(); lockCard.classList.remove('shake'); void lockCard.offsetWidth; lockCard.classList.add('shake'); }
    };
    lockCard = h('form', { class: 'term-lock', onSubmit: submit },
      h('div', { class: 'term-lock-ring' }, h('div', { class: 'term-lock-core' }, icon('lock', 30))),
      h('h2', {}, t('terminal.terminalEntsperren')),
      h('p', {}, t('terminal.volleShellAufZur', { name: info.device.name })),
      field, error,
      h('button', { class: 'btn primary', type: 'submit' }, icon('check', 15), t('terminal.entsperren')),
      h('button', { class: 'btn ghost small', type: 'button', onClick: () => { lockCard.remove(); ensureConsole(); } }, t('terminal.nurGisKonsole')));
    stage.querySelector('.term-frame').append(lockCard);
    if (!isPhone()) setTimeout(() => field.focus(), 50);
  }

  // Server (SSH)
  let hostState = {};
  async function loadStatus() {
    if (!info?.shell) return;
    try { hostState = await get('/terminal/server/status'); } catch { hostState = {}; }
    if (el.isConnected) drawSide();
  }

  let preview = null;
  function drawSide() {
    el.classList.toggle('has-preview', !!preview);
    requestAnimationFrame(() => active()?.resize());
    const list = info.hosts || [];
    const rows = list.map((host) => {
      const st = hostState[host.id];
      const row = h('button', { class: `term-host ${st ? (st.online ? 'online' : 'offline') : ''}`, type: 'button', title: t('terminal.verbinden', { target: host.target }),
        onClick: () => (info.unlocked ? connect(host) : locked()) },
      h('i', { class: 'term-host-dot' }),
      h('span', { class: 'term-host-main' }, h('strong', {}, host.name),
        h('span', { class: 'term-host-line' }, h('code', {}, `ssh ${host.alias}`), h('small', {}, host.target))),
      h('small', { class: 'term-host-ms' }, st ? (st.online ? `${st.ms} ms` : 'offline') : ''),
      h('span', { class: 'term-host-more', role: 'button', 'aria-label': t('terminal.aktionen', { name: host.name }), onClick: (e) => { e.stopPropagation(); hostMenu(host); } }, icon('more', 16)));
      onLongPress(row, () => hostMenu(host));
      return row;
    });
    clear(side,
      preview,
      info.shell ? h('section', { class: 'term-card' },
        h('header', {}, h('h2', {}, icon('server', 15), t('terminal.server')), h('button', { class: 'term-ctl', type: 'button', title: t('terminal.serverHinzufuegen'), 'aria-label': t('terminal.serverHinzufuegen'), onClick: () => editHost() }, icon('plus', 15))),
        rows.length ? h('div', { class: 'term-hosts' }, rows)
          : h('p', { class: 'term-empty' }, t('terminal.speichereIPsMitNamen'), h('code', {}, 'ssh <name>'), t('terminal.oderEinTippHier'))) : null,
      h('section', { class: 'term-card' },
        h('header', {}, h('h2', {}, icon('spark', 15), t('terminal.gisBefehle'))),
        h('div', { class: 'term-cmds' }, (info.help || []).slice(0, 7).map((c) => h('button', { class: 'term-cmd', type: 'button', onClick: () => typeIn(`run ${c.usage.split(' ')[0]} `) },
          h('code', {}, `run ${c.usage}`), h('small', {}, c.text))))));
  }

  function hostMenu(host) {
    actionSheet({ title: `${host.name} · ${host.target}`, actions: [
      { label: t('terminal.verbinden2'), icon: 'server', run: () => (info.unlocked ? connect(host) : locked()) },
      info.unlocked ? { label: t('terminal.gisSchluesselUebertragenEinmal'), icon: 'key', run: () => spawn({ action: 'schluessel', host_id: host.id }, [t('terminal.schluessel', { CY, name: host.name, R })]) } : null,
      { label: t('terminal.kurzbefehlKopieren'), icon: 'copy', run: () => { navigator.clipboard?.writeText(host.command); toast(t('terminal.kopiert', { command: host.command })); } },
      { label: t('terminal.bearbeiten'), icon: 'edit', run: () => editHost(host) },
      { label: t('terminal.entfernen'), icon: 'trash', danger: true, run: async () => {
        if (!await confirmDialog(`${host.name} entfernen?`, t('terminal.nurDerEintragIn'))) return;
        await del(`/terminal/server/${host.id}`); await reloadHosts();
      } },
    ].filter(Boolean) });
  }

  function editHost(host = null) {
    openHostForm(host, async () => { await reloadHosts(); });
  }

  async function showKey() {
    let key = info.public_key;
    const box = h('pre', { class: 'term-key' }, key || t('terminal.nochKeinSchluessel'));
    const body = h('div', {}, h('p', { class: 'muted' }, t('terminal.mitDiesemSchluesselMeldet')), box);
    modal({ title: t('terminal.gisSSHSchluessel'), body, actions: [
      key ? { label: t('terminal.kopieren'), kind: 'primary', run: () => { navigator.clipboard?.writeText(key); toast(t('terminal.oeffentlicherSchluesselKopiert')); } }
        : { label: t('terminal.schluesselErzeugen'), kind: 'primary', run: async () => { key = (await post('/terminal/schluessel')).public_key; info.public_key = key; box.textContent = key; toast(t('terminal.schluesselErzeugt')); return false; } },
    ] });
  }

  async function reloadHosts() {
    info.hosts = await get('/terminal/server');
    drawSide(); loadStatus();
  }

  async function show3d(modelId) {
    let data;
    try { data = await put(`/start/adresse3d/${modelId}`); } catch { return; }
    const model = data.current;
    if (!model?.site) return;
    window.dispatchEvent(new CustomEvent('aegis:widget-data', { detail: { widget: 'firmensitz_3d', data } }));
    const viewer = siteViewer(model.site, { title: model.title, hqLabel: t('terminal.anDerAdresse'), insets: { top: 54, bottom: 40 }, fallback: `/api/start/adresse3d/${model.id}/site.png` });
    if (isPhone() || el.classList.contains('narrow')) { modal({ title: model.title || t('terminal.adresseIn3D'), body: h('div', { class: 'term-3d phone' }, viewer), sheetClass: 'term-3d-sheet' }); return; }
    preview = h('section', { class: 'term-card term-preview' },
      h('header', {}, h('h2', {}, icon('building', 15), model.title || t('terminal.3dModell')),
        h('button', { class: 'term-ctl', type: 'button', title: t('terminal.vorschauSchliessen'), 'aria-label': t('terminal.vorschauSchliessen'), onClick: () => { preview = null; drawSide(); } }, icon('x', 14))),
      h('div', { class: 'term-3d' }, viewer));
    if (!status.side) { status.side = true; narrowCheck(); }
    drawSide();
  }

  // Tastenleiste (Handy) und Schnellbefehle
  const KEYS = [['Esc', '\x1b'], ['Tab', '\t'], [t('terminal.ctrlKey'), 'ctrl'], ['↑', '\x1b[A'], ['↓', '\x1b[B'], ['←', '\x1b[D'], ['→', '\x1b[C'], ['|', '|'], ['~', '~'], ['/', '/'], ['-', '-']];
  let ctrlBtn = null;
  clear(keys, KEYS.map(([label, seq]) => {
    const btn = h('button', { class: 'term-key-btn', type: 'button', 'aria-label': seq === 'ctrl' ? t('terminal.ctrlKeyLabel') : label }, label);
    if (seq === 'ctrl') ctrlBtn = btn;
    btn.addEventListener('pointerdown', (event) => {
      event.preventDefault(); // Tastatur bleibt offen
      const tab = active();
      if (!tab) return;
      if (seq === 'ctrl') { tab.ctrlNext = !tab.ctrlNext; ctrlState(tab.ctrlNext); return; }
      tab.input(seq);
    });
    return btn;
  }));
  function ctrlState(on) { ctrlBtn?.classList.toggle('on', on); }

  function typeIn(text) {
    const tab = active();
    if (!tab) return;
    if (tab.editor) tab.editor.insert(text); else tab.send(text);
    tab.term?.focus();
  }
  clear(chips, [[t('terminal.runHelp'), `${t('terminal.runHelp')}\r`], ['run osint …', 'run osint '], ['run adresse3d …', 'run adresse3d '], ['run system', 'run system\r'], ['run server', 'run server\r']]
    .map(([label, text]) => h('button', { class: 'term-chip', type: 'button', onClick: () => typeIn(text) }, h('span', { class: 'term-chip-prompt' }, '❯'), label)));

  function online(on) {
    if (status.online === on) return;
    status.online = on;
    live.classList.toggle('off', !on);
    live.lastChild.textContent = on ? 'LIVE' : t('terminal.disconnected');
  }

  // Größe folgt dem Fenster (gebündelt: beim Ziehen nicht bei jedem Pixel neu umbrechen)
  let fitFrame = 0;
  const observer = new ResizeObserver(() => { cancelAnimationFrame(fitFrame); fitFrame = requestAnimationFrame(() => { narrowCheck(); active()?.resize(); }); });
  observer.observe(screen);
  observer.observe(el);
  // Handy: Tastatur verkleinert den sichtbaren Bereich – das Fenster wird so hoch wie das, was übrig bleibt
  const onViewport = () => {
    const vv = window.visualViewport;
    if (vv && isPhone()) el.style.setProperty('--term-vv', `${vv.height / zoom()}px`);
    else el.style.removeProperty('--term-vv');
  };
  window.visualViewport?.addEventListener('resize', onViewport);
  onViewport();

  async function reload() {
    info = await get('/terminal');
    drawHud(); drawHead(); drawSide(); loadStatus();
    if (info.shell && info.unlocked) {
      // Vorhandene Sitzungen übernehmen (anderes Fenster, nach Neuladen), beendete und fremde wegräumen
      const known = new Set(info.sessions.map((s) => s.id));
      for (const [id, tab] of tabs) if (!tab.local && !known.has(id)) { tab.dispose(); tabs.delete(id); }
      for (const s of info.sessions) if (!tabs.has(s.id) && s.running) tabs.set(s.id, new Tab(s));
      if (tabs.has('konsole')) { tabs.get('konsole').dispose(); tabs.delete('konsole'); if (activeId === 'konsole') activeId = null; }
      for (const tab of tabs.values()) if (!tab.el.isConnected) screen.append(tab.el);
      if (!activeId || !tabs.has(activeId)) activeId = [...tabs.keys()].pop() || null;
      if (activeId) await select(activeId); else await newShell();
    } else {
      for (const [id, tab] of tabs) if (!tab.local) { tab.dispose(); tabs.delete(id); }
      if (info.shell) locked();
      await ensureConsole();
    }
  }

  const statusTimer = setInterval(() => { if (document.visibilityState === 'visible' && (status.state === 'max' || status.state === 'float')) loadStatus(); }, 30000);
  let loaded = false;

  async function open() {
    const state = status.state === 'float' ? 'float' : 'max';
    setState(state);
    if (!loaded) {
      loaded = true;
      try { await reload(); } catch (error) { loaded = false; toast(error.message, 'error'); hide(); }
    } else {
      // schon geladen: nur nachsehen, ob die Sperre noch gilt und neue Sitzungen dazukamen – ohne Neuaufbau
      try {
        const fresh = await get('/terminal');
        const changed = fresh.unlocked !== info.unlocked || fresh.shell !== info.shell
          || fresh.sessions.some((s) => s.running && !tabs.has(s.id));
        info = { ...fresh };
        if (changed) await reload(); else { drawHead(); active()?.stream(); }
      } catch { /* offline: Reiter verbinden sich selbst neu */ }
    }
  }

  function destroy() {
    clearInterval(tick); clearInterval(statusTimer);
    observer.disconnect();
    window.removeEventListener('resize', onWindowResize);
    window.visualViewport?.removeEventListener('resize', onViewport);
    disposeAll();
    document.documentElement.classList.remove('term-max');
    el.remove(); dock.remove();
    current = null;
  }

  current = { drawTabs, locked, show3d, connect, restart, online, ctrlState, setState };
  return { el, open, hide, setState, destroy, get state() { return status.state; } };
}

// --- Server-Formular (auch von der Skills-Seite genutzt) ---------------------------------------------------------
/** Server speichern oder bearbeiten: Name, Adresse, Port, Benutzer, optional Passwort (verschlüsselt, nie angezeigt). */
export function openHostForm(host = null, onSaved = () => {}) {
  const f = (name, label, value, attrs = {}) => h('label', { class: 'field' }, h('span', {}, label), h('input', { name, value: value ?? '', ...attrs }));
  const form = h('form', { class: 'term-host-form' },
    f('name', t('terminal.name'), host?.name, { placeholder: t('terminal.zBPiIm'), required: true, maxlength: 60 }),
    h('div', { class: 'term-form-row' },
      f('host', t('terminal.ipAdresseOderHostname'), host?.host, { placeholder: '192.168.1.20', required: true, autocapitalize: 'off', spellcheck: 'false' }),
      f('port', t('terminal.port'), host?.port ?? 22, { type: 'number', min: 1, max: 65535, inputmode: 'numeric' })),
    f('username', t('terminal.benutzer'), host?.username, { placeholder: 'pi', autocapitalize: 'off', spellcheck: 'false' }),
    f('password', host?.has_password ? t('terminal.passwortGespeichertLeerLassen') : t('terminal.passwortOptional'), '', { type: 'password', autocomplete: 'new-password', placeholder: host?.has_password ? '••••••••' : t('terminal.fuerServerSkillsUnd') }),
    host?.has_password ? h('label', { class: 'check-row' }, h('input', { type: 'checkbox', name: 'forget_password' }), h('span', {}, t('terminal.gespeichertesPasswortLoeschen'))) : null,
    f('note', t('terminal.notizOptional'), host?.note, { placeholder: t('terminal.wofuerDerServerIst') }),
    h('p', { class: 'muted small' }, t('terminal.dasPasswortLiegtAES')));
  modal({ title: host ? t('terminal.serverBearbeiten') : t('terminal.serverSpeichern'), body: form, actions: [
    { label: t('common.cancel'), kind: 'ghost' },
    { label: host ? t('common.save') : t('terminal.serverSpeichern'), kind: 'primary', run: async () => {
      const data = Object.fromEntries(new FormData(form));
      data.port = Number(data.port || 22);
      data.forget_password = !!data.forget_password;
      if (!data.password) delete data.password;
      const saved = host ? await put(`/terminal/server/${host.id}`, data) : await post('/terminal/server', data);
      toast(t('terminal.gespeichertInDerShell', { name: saved.name, command: saved.command }));
      await onSaved(saved);
    } },
  ] });
}
