// Winter look (aegis/winter.py): winter colours (css/winter.css) and gentle snowfall behind the content and in the knowledge net.
// It comes and goes by itself: the server names the period, the date of this device decides – also at midnight in a page that
// stays open. Nothing is drawn outside of it.
//
// Snow and speed (docs/ui-performance.md): one loop for all surfaces, 24 frames a second, small ready-made flakes. While it
// snows, floating surfaces do without background blur (html[data-schnee] in css/winter.css), otherwise every flake would make
// them blur again. Without focus, behind an open window and with "reduce motion" the snow stands still.

const KEY = 'aegis-winter';
const root = document.documentElement;
let info = null;            // { mode: 'an' | 'ruhig' | 'aus', from, until }
let preview = 0;            // timer of the preview in the profile
let clock = 0;

const today = () => { const d = new Date(); return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`; };
const inSeason = () => Boolean(info?.from) && info.from <= today() && today() <= info.until;

export const winterInfo = () => info && { ...info, active: inSeason(), preview: Boolean(preview) };

// --- Snowfall ----------------------------------------------------------------------------------------------------------
const FRAME = 1000 / 24;
const TAU = Math.PI * 2;
const still = () => window.matchMedia('(prefers-reduced-motion: reduce)').matches;
const surfaces = new Set();
let sprites = null;
let spriteColor = '';
let loop = 0; let last = 0;

/** Three soft dots and a crystal, drawn once per colour. */
function makeSprites(color) {
  const draw = (size, paint) => { const c = document.createElement('canvas'); c.width = size; c.height = size; const g = c.getContext('2d'); g.translate(size / 2, size / 2); paint(g, size / 2); return c; };
  const dot = (edge) => draw(32, (g, r) => {
    const fill = g.createRadialGradient(0, 0, 0, 0, 0, r);
    fill.addColorStop(0, color); fill.addColorStop(edge, color); fill.addColorStop(1, 'transparent');
    g.fillStyle = fill; g.beginPath(); g.arc(0, 0, r, 0, TAU); g.fill();
  });
  const crystal = draw(48, (g, r) => {
    g.strokeStyle = color; g.lineWidth = 2.6; g.lineCap = 'round';
    for (let i = 0; i < 6; i += 1) {
      g.beginPath(); g.moveTo(0, 0); g.lineTo(0, -r + 3);
      g.moveTo(0, -r * 0.55); g.lineTo(-r * 0.24, -r * 0.8); g.moveTo(0, -r * 0.55); g.lineTo(r * 0.24, -r * 0.8);
      g.stroke(); g.rotate(TAU / 6);
    }
  });
  return [dot(0.05), dot(0.12), dot(0.25), crystal];
}

function newFlake(s, anywhere) {
  const depth = Math.random();            // 0 = far away: small, slow, pale
  const crystal = depth > 0.82 && Math.random() < 0.5;
  return { x: Math.random() * s.w, y: anywhere ? Math.random() * s.h : -12, r: crystal ? 5.5 + depth * 3.5 : 1.5 + depth * 3.2, look: crystal ? 3 : Math.floor(depth * 2.99),
    fall: 12 + depth * 30, sway: 5 + Math.random() * 14, pace: 0.25 + Math.random() * 0.5, phase: Math.random() * TAU, spin: (Math.random() - 0.5) * 0.5, alpha: 0.3 + depth * 0.5 };
}

function measure(s) {
  const w = s.host.clientWidth; const hgt = s.host.clientHeight;
  if (w === s.w && hgt === s.h) return;
  const before = s.w;
  const ratio = Math.min(window.devicePixelRatio || 1, 2);
  s.w = w; s.h = hgt; s.ratio = ratio;
  s.canvas.width = Math.round(w * ratio); s.canvas.height = Math.round(hgt * ratio);
  const count = w && hgt ? Math.max(14, Math.min(s.max, Math.round((w * hgt) / 15000))) : 0;
  s.flakes = before ? s.flakes.slice(0, count) : [];
  s.flakes.forEach((f) => { f.x %= Math.max(1, w); });
  while (s.flakes.length < count) s.flakes.push(newFlake(s, true));
}

function paint(s, seconds) {
  const g = s.canvas.getContext('2d');
  g.setTransform(s.ratio, 0, 0, s.ratio, 0, 0);
  g.clearRect(0, 0, s.w, s.h);
  s.flakes.forEach((f, i) => {
    f.y += f.fall * seconds; f.phase += f.pace * seconds;
    if (f.y > s.h + 12) { s.flakes[i] = newFlake(s, false); return; }
    const x = f.x + Math.sin(f.phase) * f.sway;
    g.globalAlpha = f.alpha;
    if (f.look === 3) { g.save(); g.translate(x, f.y); g.rotate(f.phase * f.spin); g.drawImage(sprites[3], -f.r, -f.r, f.r * 2, f.r * 2); g.restore(); } else g.drawImage(sprites[f.look], x - f.r, f.y - f.r, f.r * 2, f.r * 2);
  });
  g.globalAlpha = 1;
}

function tick(time) {
  loop = 0;
  surfaces.forEach((s) => { if (s.seen && !s.canvas.isConnected) s.stop(); else s.seen = s.canvas.isConnected; });
  if (!surfaces.size) return;
  const resting = root.classList.contains('ruhig') || document.querySelector('.overlay, .palette-overlay');
  if (time - last >= FRAME - 2 && !resting) {
    const seconds = last ? Math.min(0.1, (time - last) / 1000) : 0;
    last = time;
    surfaces.forEach((s) => { measure(s); if (s.w && s.h) paint(s, still() ? 0 : seconds); });
  }
  if (still()) return;                    // one picture is enough; resizing draws the next one
  if (resting) setTimeout(run, 400); else run();
}
function run() { if (!loop && surfaces.size) loop = requestAnimationFrame(tick); }

/** Snow on an element, as its first layer. Returns the function that ends it. */
function snowfall(host, max) {
  const canvas = document.createElement('canvas');
  canvas.className = 'schnee'; canvas.setAttribute('aria-hidden', 'true');
  const s = { host, canvas, max, w: 0, h: 0, ratio: 1, flakes: [], seen: false };
  const resize = new ResizeObserver(() => { last = 0; run(); });
  s.stop = () => { surfaces.delete(s); resize.disconnect(); canvas.remove(); };
  host.prepend(canvas);
  surfaces.add(s);
  resize.observe(host);
  run();
  return s.stop;
}

const stages = new Set();   // knowledge nets on the page: they get snow whenever it snows
/** The knowledge net asks for snow behind its picture (js/netzgraph.js). Returns the function that ends it. */
export function snowStage(host) {
  const entry = { host, end: null };
  stages.forEach((other) => { if (other.seen && !other.host.isConnected) { other.end?.(); stages.delete(other); } else other.seen ||= other.host.isConnected; });
  stages.add(entry);
  if (root.dataset.schnee) entry.end = snowfall(host, 60);
  return () => { entry.end?.(); stages.delete(entry); };
}

let endPage = null;
function setSnow(on) {
  if (on === Boolean(endPage)) return;
  if (on) {
    root.dataset.schnee = '1';
    endPage = snowfall(document.querySelector('.aurora'), window.innerWidth > 820 ? 90 : 34);
    stages.forEach((s) => { s.end = snowfall(s.host, 60); });
  } else {
    delete root.dataset.schnee;
    endPage(); endPage = null;
    stages.forEach((s) => { s.end?.(); s.end = null; });
  }
}

function useColor() {
  const color = getComputedStyle(root).getPropertyValue('--flocke').trim() || '#fff';
  if (color !== spriteColor) { spriteColor = color; sprites = makeSprites(color); last = 0; run(); }
}

// --- On and off --------------------------------------------------------------------------------------------------------
function draw() {
  const mode = preview ? 'an' : inSeason() ? info.mode : 'aus';
  if (mode === 'aus') delete root.dataset.winter; else root.dataset.winter = mode;
  if (mode === 'an') useColor();
  setSnow(mode === 'an');
}

/** What the server says (``winter`` in /api/auth/status); remembered on this device for the next start. */
export function applyWinter(next) {
  info = next || null;
  try { if (info) localStorage.setItem(KEY, JSON.stringify(info)); else localStorage.removeItem(KEY); } catch { /* only for this session */ }
  draw();
}

/** Shows the winter look for a moment, whatever the date. */
export function previewWinter(ms = 20000, done = null) {
  clearTimeout(preview);
  preview = setTimeout(() => { preview = 0; draw(); done?.(); }, ms);
  draw();
}

/** The extras behind two doors of the advent calendar (views/weihnachten.js): golden snow, shooting stars. */
let surprise = 0;
export function winterSurprise(kind) {
  if (still()) return;
  clearInterval(surprise);
  if (kind === 'gold') {
    root.dataset.ueberraschung = 'gold';
    previewWinter(30000, () => { delete root.dataset.ueberraschung; if (endPage) useColor(); });
    return;
  }
  let left = 14;
  surprise = setInterval(() => {
    const sky = document.querySelector('.aurora');
    if (!sky || (left -= 1) < 0) { clearInterval(surprise); return; }
    const star = document.createElement('i');
    star.className = 'sternschnuppe'; star.style.left = `${Math.random() * 75}%`; star.style.top = `${Math.random() * 45}%`;
    star.addEventListener('animationend', () => star.remove());
    sky.append(star);
  }, 900);
}

// Midnight: checked every minute and when the window comes back (a sleeping computer wakes up on another day)
clearInterval(clock);
clock = setInterval(draw, 60000);
document.addEventListener('visibilitychange', () => { if (document.visibilityState === 'visible') draw(); });
new MutationObserver(() => { if (endPage) useColor(); }).observe(root, { attributes: true, attributeFilter: ['data-theme'] });
window.matchMedia('(prefers-color-scheme: light)').addEventListener('change', () => { if (endPage) useColor(); });
try { info = JSON.parse(localStorage.getItem(KEY) || 'null'); draw(); } catch { info = null; }
