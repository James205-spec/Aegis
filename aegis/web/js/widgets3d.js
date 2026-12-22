// 3D-Ansichten für die Startseite: KI-Gehirn, Team-Orbit, Kosten-Landschaft, Wissens-Galaxie, Ægis-Netz.
// Kleine eigene 3D-Rechnung auf einem Canvas (wie scene3d.js) – nichts wird nachgeladen. Ziehen dreht, Doppelklick
// setzt zurück, die Ansicht dreht sich langsam von selbst (nicht bei „Bewegung reduzieren“). Läuft nur, solange das
// Widget zu sehen ist.
// i18n: all texts from the catalog
import { h, zoomK } from './ui.js';
import { locale, t } from './i18n.js';

const TAU = Math.PI * 2;
const clamp = (v, a, b) => Math.max(a, Math.min(b, v));
const reduceMotion = () => window.matchMedia?.('(prefers-reduced-motion: reduce)').matches;

function hexToRgb(hex) {
  const m = /^#?([0-9a-f]{2})([0-9a-f]{2})([0-9a-f]{2})$/i.exec((hex || '').trim());
  return m ? [parseInt(m[1], 16), parseInt(m[2], 16), parseInt(m[3], 16)] : [120, 170, 255];
}
const rgba = (c, a = 1) => `rgba(${c[0]},${c[1]},${c[2]},${a})`;
/** Farbe einer Reihe aus dem Design (fest zugeordnet, nie durchrotiert). 3D-Szenen stehen immer auf dunklem Grund. */
export const SERIES = ['#3987e5', '#d95926', '#199e70', '#c98500', '#d55181', '#3fae3f', '#9085e9'];
const SPACE_TEXT = [214, 224, 246];
const SPACE_DIM = [126, 142, 178];

function rng(seed) {
  let s = seed >>> 0 || 1;
  return () => { s = (s * 1664525 + 1013904223) >>> 0; return s / 4294967296; };
}

// Leuchtpunkte als vorgezeichnete Sprites – schneller als je Punkt einen Verlauf
const sprites = new Map();
function glowSprite(color) {
  const key = color.join(',');
  if (sprites.has(key)) return sprites.get(key);
  const size = 64;
  const c = document.createElement('canvas');
  c.width = c.height = size;
  const g = c.getContext('2d');
  const grad = g.createRadialGradient(size / 2, size / 2, 0, size / 2, size / 2, size / 2);
  grad.addColorStop(0, 'rgba(255,255,255,1)');
  grad.addColorStop(0.18, rgba(color, 1));
  grad.addColorStop(0.45, rgba(color, 0.35));
  grad.addColorStop(1, rgba(color, 0));
  g.fillStyle = grad;
  g.fillRect(0, 0, size, size);
  sprites.set(key, c);
  return c;
}

/**
 * Grundgerüst: Canvas, Kamera (Gieren/Nicken/Abstand), Ziehen, Doppelklick, Tooltip, Animation nur wenn sichtbar.
 * ``paint(ctx, view, t, W, H)`` zeichnet; ``view.project(x, y, z)`` → {x, y, s, z} (s = Maßstab, z = Tiefe).
 */
// Bildrate: Die Szenen drehen sich langsam – 30 Bilder je Sekunde sehen genauso flüssig aus wie 120 (ProMotion),
// kosten aber ein Viertel. Ohne Fokus (Fenster im Hintergrund, aber sichtbar) reichen 8. Beim Ziehen volle Rate.
const FPS = 30;
const FPS_IDLE = 8;
const stages = new Set();
function sweepStages() { for (const s of stages) if (!s.canvas.isConnected) s.stop(); }
let sweepTimer = 0;
// erst etwas später: Szenen, die gerade gebaut und gleich eingefügt werden, sind noch nicht im Dokument
const sweepSoon = () => { clearTimeout(sweepTimer); sweepTimer = setTimeout(sweepStages, 1000); };
document.addEventListener('visibilitychange', () => { sweepStages(); stages.forEach((s) => s.wake()); });
window.addEventListener('focus', () => stages.forEach((s) => s.wake()));

export function stage({ label, paint, yaw = 0.6, pitch = 0.32, distance = 5.2, spin = 0.12, fov = 1.0, onPick = null, camera = null }) {
  sweepSoon(); // Szenen, deren Widget neu gezeichnet wurde, geben Beobachter frei
  const canvas = h('canvas', { class: 'w3d-canvas', role: 'img', 'aria-label': label, tabindex: 0 });
  const tip = h('div', { class: 'w3d-tip', hidden: true });
  const wrap = h('div', { class: 'w3d' }, canvas, tip);
  const start = { yaw, pitch, distance };
  const cam = { ...start, ...(camera || {}) }; // beim Neuzeichnen (neue Daten) bleibt die Drehung erhalten
  let picks = [];
  let dragging = null;
  let idleUntil = 0;
  let raf = 0;
  let visible = false;
  let last = performance.now();
  let lastPaint = 0;
  let time = 0;
  let size = { w: 0, h: 0 }; // aus dem ResizeObserver – kein getBoundingClientRect (Layout) in jedem Bild
  let hover = false;         // Trefferliste für Tooltips nur, solange die Maus über der Szene ist
  let ctx = null;
  const still = reduceMotion();

  const view = {
    picks: (list) => { picks = list; },
    get wantPicks() { return hover || !!onPick; },
    project(x, y, z) {
      const cy = Math.cos(cam.yaw); const sy = Math.sin(cam.yaw);
      const cp = Math.cos(cam.pitch); const sp = Math.sin(cam.pitch);
      const x1 = x * cy - z * sy; const z1 = x * sy + z * cy;
      const y2 = y * cp - z1 * sp; const z2 = y * sp + z1 * cp;
      const d = cam.distance - z2;
      const s = (view.focal) / Math.max(0.2, d);
      return { x: view.cx + x1 * s, y: view.cy - y2 * s, s, z: z2 };
    },
    focal: 1, cx: 0, cy: 0,
  };

  function draw(now) {
    const dt = Math.min(0.05, (now - last) / 1000);
    last = now;
    lastPaint = now;
    if (!still) time += dt;
    if (!dragging && now > idleUntil && !still) cam.yaw += spin * dt;
    if (size.w > 0 && size.h > 0) {
      // auf großen Monitoren vergrößert (zoomK) – sonst würde die Szene unscharf hochgezogen
      const dpr = Math.min((window.devicePixelRatio || 1) * zoomK(), 2);
      const W = Math.round(size.w * dpr); const H = Math.round(size.h * dpr);
      if (canvas.width !== W || canvas.height !== H) { canvas.width = W; canvas.height = H; }
      ctx = ctx || canvas.getContext('2d');
      ctx.setTransform(1, 0, 0, 1, 0, 0);
      ctx.clearRect(0, 0, W, H);
      view.cx = W / 2; view.cy = H / 2;
      view.focal = (Math.min(W, H * 1.35) / 2) / Math.tan(fov / 2) * 0.9;
      view.dpr = dpr;
      paint(ctx, view, time, W, H);
    }
  }
  let forced = true; // erstes Bild, neue Größe, Ziehen, Tasten: sofort zeichnen
  function frame(now) {
    raf = 0;
    if (!canvas.isConnected) { handle.stop(); return; }
    const fps = dragging ? 120 : document.hasFocus() ? FPS : FPS_IDLE;
    if (forced || now - lastPaint >= 1000 / fps - 2) { forced = false; draw(now); }
    if (visible && !still && document.visibilityState !== 'hidden') raf = requestAnimationFrame(frame);
  }
  const kick = () => { forced = true; if (!raf) raf = requestAnimationFrame(frame); };

  const io = new IntersectionObserver((entries) => {
    visible = entries.some((e) => e.isIntersecting) && document.visibilityState !== 'hidden';
    if (visible) { last = performance.now(); kick(); }
  });
  io.observe(canvas);
  const ro = new ResizeObserver((entries) => {
    const box = entries[entries.length - 1].contentRect;
    size = { w: box.width, h: box.height };
    kick();
  });
  ro.observe(canvas);
  const handle = {
    canvas,
    stop() { io.disconnect(); ro.disconnect(); cancelAnimationFrame(raf); raf = 0; stages.delete(handle); },
    wake() { if (visible && document.visibilityState !== 'hidden') { last = performance.now(); kick(); } },
  };
  stages.add(handle);

  canvas.addEventListener('pointerdown', (e) => { dragging = { x: e.clientX, y: e.clientY, yaw: cam.yaw, pitch: cam.pitch }; canvas.setPointerCapture(e.pointerId); });
  canvas.addEventListener('pointerup', () => { dragging = null; idleUntil = performance.now() + 2500; });
  canvas.addEventListener('pointercancel', () => { dragging = null; });
  canvas.addEventListener('pointermove', (e) => {
    if (dragging) {
      cam.yaw = dragging.yaw + (e.clientX - dragging.x) * 0.008;
      cam.pitch = clamp(dragging.pitch + (e.clientY - dragging.y) * 0.006, -1.2, 1.35);
      kick();
      return;
    }
    const box = canvas.getBoundingClientRect();
    const dpr = view.dpr || 1;
    const px = box.width ? canvas.width / box.width : dpr; // Bildpunkte im Fenster → Pixel der Leinwand
    const mx = (e.clientX - box.left) * px; const my = (e.clientY - box.top) * px;
    let best = null; let bestD = Infinity;
    for (const p of picks) {
      const d = Math.hypot(p.x - mx, p.y - my);
      if (d < Math.max(10 * dpr, p.r) && d < bestD) { best = p; bestD = d; }
    }
    if (!best) { tip.hidden = true; canvas.style.cursor = 'grab'; return; }
    tip.replaceChildren(h('strong', {}, best.title), best.text ? h('span', {}, best.text) : '');
    tip.hidden = false;
    tip.style.left = `${best.x / dpr}px`;
    tip.style.top = `${best.y / dpr}px`;
    canvas.style.cursor = best.link ? 'pointer' : 'grab';
  });
  canvas.addEventListener('pointerenter', () => { hover = true; });
  canvas.addEventListener('pointerleave', () => { tip.hidden = true; hover = false; picks = []; });
  canvas.addEventListener('click', (e) => {
    if (!onPick) return;
    const box = canvas.getBoundingClientRect();
    const dpr = view.dpr || 1;
    const px = box.width ? canvas.width / box.width : dpr;
    const hit = picks.find((p) => Math.hypot(p.x - (e.clientX - box.left) * px, p.y - (e.clientY - box.top) * px) < Math.max(10 * dpr, p.r));
    if (hit) onPick(hit);
  });
  canvas.addEventListener('dblclick', () => { Object.assign(cam, start); kick(); });
  canvas.addEventListener('keydown', (e) => {
    const step = { ArrowLeft: [-0.15, 0], ArrowRight: [0.15, 0], ArrowUp: [0, -0.1], ArrowDown: [0, 0.1] }[e.key];
    if (!step) return;
    e.preventDefault();
    cam.yaw += step[0]; cam.pitch = clamp(cam.pitch + step[1], -1.2, 1.35); idleUntil = performance.now() + 2500; kick();
  });
  wrap.refresh = kick;
  wrap.camera = cam;
  return wrap;
}

function label(ctx, text, x, y, { size = 11, color = SPACE_TEXT, alpha = 1, align = 'center', weight = 600, dpr = 1 } = {}) {
  ctx.font = `${weight} ${size * dpr}px -apple-system, "Segoe UI", Inter, Roboto, sans-serif`;
  ctx.textAlign = align;
  ctx.textBaseline = 'middle';
  ctx.fillStyle = rgba([6, 10, 24], 0.55 * alpha);
  ctx.fillText(text, x + dpr, y + dpr);
  ctx.fillStyle = rgba(color, alpha);
  ctx.fillText(text, x, y);
}

function sprite(ctx, color, x, y, r, alpha = 1) {
  ctx.globalAlpha = alpha;
  ctx.drawImage(glowSprite(color), x - r, y - r, r * 2, r * 2);
  ctx.globalAlpha = 1;
}

// --- KI-Gehirn ---------------------------------------------------------------------------------------------------
export const BRAIN_COLORS = {
  code: SERIES[0], sprache: SERIES[4], wissen: SERIES[2], werkzeuge: SERIES[3], regeln: SERIES[1], allgemein: SERIES[6],
  osint: '#1aa9c2', // OSINT & Recherche (seit 0.68.0 ein eigener Bereich)
};
const BASE_COLOR = [120, 140, 190];

/** Das neuronale Netz der lokalen KI: wächst mit dem Training, Farben je gelerntem Bereich, Signale wandern durchs
 * Netz; während eines Trainings feuert es schneller und neue Neuronen wachsen mit dem Fortschritt nach. */
export function brainScene(data, { camera } = {}) {
  const mobile = window.matchMedia?.('(max-width: 640px)').matches;
  const count = Math.max(60, Math.min(mobile ? 420 : 900, data.neurons || 120));
  const areas = (data.areas || []).filter((a) => a.examples > 0);
  const weight = areas.map((a) => Math.sqrt(a.examples));
  const total = weight.reduce((s, v) => s + v, 0);
  const rand = rng(count * 31 + areas.length);
  // Sektoren um die Hochachse: jeder gelernte Bereich bekommt einen Teil der Hirnrinde, innen bleibt das Basismodell
  let acc = 0;
  const sectors = areas.map((a, i) => { const from = acc; acc += (weight[i] / total) * TAU; return { ...a, from, to: acc, color: hexToRgb(BRAIN_COLORS[a.key]) }; });
  const trainedShare = total ? Math.min(0.78, 0.25 + 0.1 * Math.log2(1 + areas.reduce((s, a) => s + a.examples, 0) / 25)) : 0;
  const training = data.training;
  const growFrom = training ? Math.floor(count * 0.86) : count; // die letzten 14 % wachsen beim Training nach
  const neurons = [];
  for (let i = 0; i < count; i += 1) {
    // Punkt in einem Ellipsoid, zwei Hälften mit Spalt
    let x; let y; let z;
    do { x = rand() * 2 - 1; y = rand() * 2 - 1; z = rand() * 2 - 1; } while (x * x + y * y + z * z > 1);
    const shell = Math.cbrt(rand());
    const len = Math.hypot(x, y, z) || 1;
    x = (x / len) * shell; y = (y / len) * shell; z = (z / len) * shell;
    x *= 1.45; y *= 0.95; z *= 1.12;
    x += Math.sign(x || 1) * 0.08;
    const outer = shell > 0.55;
    let color = BASE_COLOR; let area = 'basis';
    if (sectors.length && outer && rand() < trainedShare / 0.7) {
      const angle = (Math.atan2(z, x) + TAU) % TAU;
      const sec = sectors.find((s) => angle >= s.from && angle < s.to) || sectors[sectors.length - 1];
      color = sec.color; area = sec.key;
    }
    neurons.push({ x, y, z, color, area, r: 0.7 + rand() * 0.9, phase: rand() * TAU, born: i >= growFrom ? (i - growFrom) / Math.max(1, count - growFrom) : -1 });
  }
  // je Neuron zwei nächste Nachbarn verbinden
  const edges = [];
  for (let i = 0; i < count; i += 1) {
    const a = neurons[i];
    let n1 = -1; let n2 = -1; let d1 = Infinity; let d2 = Infinity;
    for (let j = 0; j < count; j += 1) {
      if (j === i) continue;
      const b = neurons[j];
      const d = (a.x - b.x) ** 2 + (a.y - b.y) ** 2 + (a.z - b.z) ** 2;
      if (d < d1) { d2 = d1; n2 = n1; d1 = d; n1 = j; } else if (d < d2) { d2 = d; n2 = j; }
    }
    if (n1 > i) edges.push([i, n1]);
    if (n2 > i && rand() < 0.7) edges.push([i, n2]);
  }
  const sectorOf = Object.fromEntries(sectors.map((sec) => [sec.key, sec]));
  const pulses = [];
  const fireRate = training ? 34 : 9; // Signale je Sekunde
  let spawnAcc = 0;
  let lastT = 0;
  const grown = training ? clamp((training.progress || 0) / 100, 0, 1) : 1;

  const canvasLabel = t('w3d.kiGehirnNeuronen', { count, v2: areas.map((a) => t('w3d.beispiele', { label: a.label, examples: a.examples })).join(', ') || t('w3d.nochNichtsTrainiert') });
  return stage({
    camera,
    label: canvasLabel, yaw: 0.5, pitch: 0.28, distance: 4.6, spin: training ? 0.22 : 0.1,
    paint(ctx, view, time, W, H) {
      const dpr = view.dpr || 1;
      const dt = Math.max(0, time - lastT); lastT = time;
      const breathe = 1 + Math.sin(time * (training ? 3.2 : 1.1)) * (training ? 0.025 : 0.012);
      // Kern des Basismodells
      const core = view.project(0, 0, 0);
      sprite(ctx, training ? [140, 190, 255] : [90, 120, 200], core.x, core.y, core.s * 0.9 * breathe, training ? 0.55 : 0.35);
      const pts = neurons.map((n) => {
        const p = view.project(n.x * breathe, n.y * breathe, n.z * breathe);
        let show = 1;
        if (n.born >= 0) show = clamp((grown - n.born) * 4, 0, 1); // wächst mit dem Fortschritt
        return { ...p, n, show };
      });
      // Verbindungen – nach Farbe und (gestufter) Helligkeit gebündelt: ein Strich je Bündel statt je Kante
      ctx.lineWidth = 1 * dpr;
      const bundles = new Map();
      for (const [a, b] of edges) {
        const p = pts[a]; const q = pts[b];
        const vis = Math.min(p.show, q.show);
        if (vis <= 0) continue;
        const depth = clamp(0.5 + (p.z + q.z) / 6, 0.12, 1);
        const col = p.n.area === q.n.area && p.n.area !== 'basis' ? p.n.color : BASE_COLOR;
        const level = Math.max(1, Math.round(0.16 * depth * vis * 60)); // 60 Stufen bis 0,16 – nicht zu unterscheiden
        const key = `${col.join(',')}|${level}`;
        let bundle = bundles.get(key);
        if (!bundle) { bundle = { col, alpha: level / 60, segs: [] }; bundles.set(key, bundle); }
        bundle.segs.push(p.x, p.y, q.x, q.y);
      }
      for (const { col, alpha, segs } of bundles.values()) {
        ctx.strokeStyle = rgba(col, alpha);
        ctx.beginPath();
        for (let i = 0; i < segs.length; i += 4) { ctx.moveTo(segs[i], segs[i + 1]); ctx.lineTo(segs[i + 2], segs[i + 3]); }
        ctx.stroke();
      }
      // Signale
      spawnAcc += dt * fireRate;
      while (spawnAcc > 1 && edges.length) {
        spawnAcc -= 1;
        const e = edges[Math.floor(Math.random() * edges.length)];
        pulses.push({ e, at: 0, speed: 0.9 + Math.random() * 1.6 });
      }
      for (let i = pulses.length - 1; i >= 0; i -= 1) {
        const pulse = pulses[i];
        pulse.at += dt * pulse.speed;
        if (pulse.at >= 1) { pulses.splice(i, 1); continue; }
        const p = pts[pulse.e[0]]; const q = pts[pulse.e[1]];
        if (Math.min(p.show, q.show) <= 0) continue;
        const x = p.x + (q.x - p.x) * pulse.at; const y = p.y + (q.y - p.y) * pulse.at;
        const col = q.n.area !== 'basis' ? q.n.color : p.n.color;
        sprite(ctx, col, x, y, 5 * dpr * (p.s / 260 + 0.6), 0.9);
      }
      // Neuronen, hinten zuerst
      pts.sort((a, b) => a.z - b.z);
      const hits = [];
      const wantPicks = view.wantPicks;
      for (const p of pts) {
        if (p.show <= 0) continue;
        const depth = clamp(0.45 + p.z / 2.4, 0.2, 1);
        const flicker = 0.75 + 0.25 * Math.sin(time * (training ? 6 : 1.6) + p.n.phase);
        const r = p.n.r * p.s * 0.03 * (p.n.area === 'basis' ? 0.8 : 1.15) * (0.6 + 0.4 * p.show) * (p.n.born >= 0 && p.show < 1 ? 1.6 : 1);
        sprite(ctx, p.n.color, p.x, p.y, Math.max(1.4 * dpr, r * 2.6), depth * flicker * p.show);
        if (wantPicks && p.n.area !== 'basis' && hits.length < 400) { const sec = sectorOf[p.n.area]; hits.push({ x: p.x, y: p.y, r: Math.max(6 * dpr, r * 2), title: sec?.label || '', text: t('w3d.trainingsbeispiele', { v1: sec?.examples || 0 }) }); }
      }
      if (wantPicks) view.picks(hits);
      // „Training läuft“ steht in der Kopfzeile des Widgets; ohne Training ein Hinweis über der Legende
      if (!training && !areas.length) {
        label(ctx, t('w3d.nochNichtsTrainiertDas'), W / 2, H - 46 * dpr, { size: 11, color: SPACE_DIM, dpr, weight: 500 });
      }
    },
  });
}

// --- Team-Orbit --------------------------------------------------------------------------------------------------
const STATUS_RGB = { arbeitet: [86, 214, 160], wartet: [240, 190, 90], bereit: [140, 170, 255], pausiert: [120, 128, 150] };
// The server reports the status as a German key; the label comes from the catalog
const statusWord = (status) => t(`widgets.agentStatus.${status}`, null, status);

export function orbitScene(data, { onPick, camera } = {}) {
  const agents = data.agents || [];
  const trails = agents.map(() => []);
  return stage({
    camera,
    label: t('w3d.teamOrbit', { v1: agents.map((a) => `${a.name} ${statusWord(a.status)}`).join(', ') || t('w3d.nochKeineMitarbeiter') }),
    yaw: 0.3, pitch: 0.42, distance: 5.4, spin: 0.04, onPick,
    paint(ctx, view, time, W, H) {
      const dpr = view.dpr || 1;
      const center = view.project(0, 0, 0);
      // Bahnen
      agents.forEach((agent, i) => {
        const radius = 1.55 + i * 0.4;
        const tilt = (i % 2 ? -1 : 1) * (0.18 + i * 0.07);
        ctx.strokeStyle = rgba([140, 160, 220], 0.16);
        ctx.lineWidth = 1 * dpr;
        ctx.beginPath();
        for (let k = 0; k <= 72; k += 1) {
          const a = (k / 72) * TAU;
          const p = view.project(Math.cos(a) * radius, Math.sin(a) * radius * Math.sin(tilt), Math.sin(a) * radius * Math.cos(tilt));
          if (k) ctx.lineTo(p.x, p.y); else ctx.moveTo(p.x, p.y);
        }
        ctx.stroke();
      });
      const items = agents.map((agent, i) => {
        const radius = 1.55 + i * 0.4;
        const tilt = (i % 2 ? -1 : 1) * (0.18 + i * 0.07);
        const speed = (agent.status === 'arbeitet' ? 0.75 : agent.status === 'pausiert' ? 0.05 : 0.22) / (1 + i * 0.25);
        const a = time * speed + i * 2.1;
        const pos = [Math.cos(a) * radius, Math.sin(a) * radius * Math.sin(tilt), Math.sin(a) * radius * Math.cos(tilt)];
        const p = view.project(...pos);
        trails[i].push([...pos]);
        if (trails[i].length > 26) trails[i].shift();
        return { agent, p, i };
      });
      const draw = [{ z: 0, core: true }, ...items.map((it) => ({ ...it, z: it.p.z }))].sort((a, b) => a.z - b.z);
      const hits = [];
      for (const item of draw) {
        if (item.core) {
          sprite(ctx, [110, 160, 255], center.x, center.y, center.s * 0.62, 0.95);
          sprite(ctx, [180, 140, 255], center.x, center.y, center.s * 0.3, 0.9);
          label(ctx, 'Ægis', center.x, center.y + center.s * 0.4, { size: 12, dpr });
          continue;
        }
        const { agent, p, i } = item;
        const col = hexToRgb(agent.color) || STATUS_RGB[agent.status];
        const st = STATUS_RGB[agent.status] || STATUS_RGB.bereit;
        trails[i].forEach((pos, k) => {
          const q = view.project(...pos);
          sprite(ctx, st, q.x, q.y, (2 + k * 0.25) * dpr, (k / trails[i].length) * 0.35);
        });
        const r = p.s * 0.16;
        if (agent.status === 'arbeitet') sprite(ctx, st, p.x, p.y, r * (2.2 + Math.sin(time * 4) * 0.3), 0.55);
        sprite(ctx, col, p.x, p.y, r * 1.5, 1);
        ctx.fillStyle = rgba(col, 1);
        ctx.beginPath(); ctx.arc(p.x, p.y, r * 0.42, 0, TAU); ctx.fill();
        ctx.strokeStyle = rgba(st, 0.95); ctx.lineWidth = 2 * dpr; ctx.stroke();
        label(ctx, agent.name, p.x, p.y - r * 0.95, { size: 12, dpr });
        label(ctx, agent.status === 'arbeitet' && agent.doing ? (agent.doing.length > 22 ? `${agent.doing.slice(0, 21)}…` : agent.doing) : statusWord(agent.status), p.x, p.y + r * 0.95, { size: 10, color: st, dpr, weight: 500 });
        hits.push({ x: p.x, y: p.y, r: r * 0.9, title: agent.name, text: `${agent.role ? `${agent.role} · ` : ''}${statusWord(agent.status)}${agent.doing ? `: ${agent.doing}` : ''}`, link: `#/team/${agent.id}` });
      }
      view.picks(hits);
      if (!agents.length) label(ctx, t('w3d.nochKeineKIMitarbeiter'), W / 2, H - 16 * dpr, { size: 11, color: SPACE_DIM, dpr });
    },
  });
}

// --- Kosten-Landschaft -------------------------------------------------------------------------------------------
export function landscapeScene(data, { camera } = {}) {
  const land = data.landscape || { days: [], rows: [] };
  const max = Math.max(0.0001, ...land.rows.flatMap((r) => r.values));
  const nd = land.days.length || 1;
  const nr = Math.max(1, land.rows.length);
  const cell = 3.2 / nd;
  const depthStep = Math.min(0.55, 2.2 / nr);
  const bw = cell * 0.68;
  const fmt = (v) => `${v.toLocaleString(locale(), { minimumFractionDigits: 2, maximumFractionDigits: v < 1 ? 3 : 2 })} €`;
  return stage({
    camera,
    label: t('w3d.kostenLandschaftDerLetzten', { v1: land.rows.map((r) => r.label).join(', ') || t('w3d.nochKeineKosten') }),
    yaw: -0.55, pitch: 0.5, distance: 5.6, spin: 0.06,
    paint(ctx, view, time, W, H) {
      const dpr = view.dpr || 1;
      const grow = clamp(time / 1.2, 0, 1) || 1;
      const x0 = -1.6 + cell / 2; const z0 = -((nr - 1) * depthStep) / 2;
      // Boden-Raster
      ctx.strokeStyle = rgba([120, 150, 220], 0.12); ctx.lineWidth = 1 * dpr;
      for (let i = 0; i <= nd; i += 1) {
        const a = view.project(-1.6 + i * cell, 0, z0 - depthStep / 2); const b = view.project(-1.6 + i * cell, 0, -z0 + depthStep / 2);
        ctx.beginPath(); ctx.moveTo(a.x, a.y); ctx.lineTo(b.x, b.y); ctx.stroke();
      }
      const boxes = [];
      land.rows.forEach((row, ri) => {
        const col = hexToRgb(SERIES[ri % SERIES.length]);
        row.values.forEach((v, di) => {
          const hgt = Math.max(0.01, (v / max) * 1.7 * grow);
          const cx = x0 + di * cell; const cz = z0 + ri * depthStep;
          boxes.push({ cx, cz, hgt, col, v, day: land.days[di], row: row.label, depth: view.project(cx, hgt / 2, cz).z });
        });
      });
      boxes.sort((a, b) => a.depth - b.depth);
      const hits = [];
      const light = (n) => 0.55 + 0.45 * Math.max(0, n);
      for (const b of boxes) {
        const hx = bw / 2; const hz = Math.min(bw, depthStep * 0.7) / 2;
        const c = [[-hx, 0, -hz], [hx, 0, -hz], [hx, 0, hz], [-hx, 0, hz], [-hx, b.hgt, -hz], [hx, b.hgt, -hz], [hx, b.hgt, hz], [-hx, b.hgt, hz]]
          .map(([x, y, z]) => view.project(b.cx + x, y, b.cz + z));
        const faces = [
          { idx: [4, 5, 6, 7], n: 1.0 }, // oben
          { idx: [3, 2, 6, 7], n: 0.55 }, { idx: [0, 1, 5, 4], n: 0.35 }, // vorn / hinten
          { idx: [1, 2, 6, 5], n: 0.7 }, { idx: [0, 3, 7, 4], n: 0.45 }, // Seiten
        ];
        for (const f of faces) {
          const p = f.idx.map((k) => c[k]);
          const area = (p[1].x - p[0].x) * (p[2].y - p[0].y) - (p[2].x - p[0].x) * (p[1].y - p[0].y);
          if (f.n !== 1.0 && area > 0) continue; // Rückseiten weglassen
          const k = light(f.n);
          ctx.fillStyle = rgba(b.col.map((v) => Math.round(v * k)), b.v > 0 ? 0.95 : 0.25);
          ctx.beginPath(); p.forEach((q, i) => (i ? ctx.lineTo(q.x, q.y) : ctx.moveTo(q.x, q.y))); ctx.closePath(); ctx.fill();
        }
        const top = view.project(b.cx, b.hgt, b.cz);
        if (b.v > 0) hits.push({ x: top.x, y: top.y, r: Math.max(8 * dpr, top.s * bw * 0.6), title: `${b.row} · ${new Date(`${b.day}T12:00`).toLocaleDateString(locale(), { day: 'numeric', month: 'short' })}`, text: fmt(b.v) });
      }
      view.picks(hits);
      land.rows.forEach((row, ri) => {
        const p = view.project(x0 + nd * cell - cell * 0.2, 0, z0 + ri * depthStep);
        label(ctx, row.label, p.x + 8 * dpr, p.y, { size: 10.5, align: 'left', color: hexToRgb(SERIES[ri % SERIES.length]).map((v) => Math.min(255, v + 60)), dpr });
      });
      if (!land.rows.length) label(ctx, t('w3d.nochKeineKostenIn'), W / 2, H / 2, { size: 11, color: SPACE_DIM, dpr });
    },
  });
}

// --- Wissens-Galaxie ---------------------------------------------------------------------------------------------
export function galaxyScene(data, { onPick, camera } = {}) {
  const bases = (data.bases || []).filter((b) => b.documents > 0 || b.pending > 0);
  const rand = rng(97 + bases.length);
  const stars = [];
  const totalDocs = bases.reduce((s, b) => s + b.documents, 0) || 1;
  const budget = 900;
  bases.forEach((kb, bi) => {
    const n = Math.max(12, Math.round((kb.documents / totalDocs) * budget));
    const arm = (bi / Math.max(1, bases.length)) * TAU;
    const col = hexToRgb(SERIES[bi % SERIES.length]);
    for (let i = 0; i < n; i += 1) {
      const d = 0.25 + Math.pow(rand(), 0.7) * 1.9;
      const a = arm + d * 1.35 + (rand() - 0.5) * 0.45;
      stars.push({ x: Math.cos(a) * d, y: (rand() - 0.5) * 0.18 * (2.2 - d), z: Math.sin(a) * d, col, r: 0.6 + rand(), tw: rand() * TAU, kb, tip: i === n - 1 });
    }
  });
  for (let i = 0; i < 160; i += 1) {
    const d = Math.pow(rand(), 2) * 0.45;
    const a = rand() * TAU;
    stars.push({ x: Math.cos(a) * d, y: (rand() - 0.5) * 0.25, z: Math.sin(a) * d, col: [255, 226, 170], r: 0.5 + rand() * 0.8, tw: rand() * TAU, kb: null });
  }
  return stage({
    camera,
    label: t('w3d.wissensGalaxie', { v1: bases.map((b) => t('w3d.dokumente', { name: b.name, documents: b.documents })).join(', ') || t('w3d.nochKeinWissen') }),
    yaw: 0.2, pitch: 0.62, distance: 5.0, spin: 0.08, onPick,
    paint(ctx, view, time, W, H) {
      const dpr = view.dpr || 1;
      const c = view.project(0, 0, 0);
      sprite(ctx, [255, 214, 150], c.x, c.y, c.s * 0.55, 0.7);
      const pts = stars.map((s) => ({ s, p: view.project(s.x, s.y, s.z) })).sort((a, b) => a.p.z - b.p.z);
      const hits = [];
      for (const { s, p } of pts) {
        const tw = 0.7 + 0.3 * Math.sin(time * 2 + s.tw);
        sprite(ctx, s.col, p.x, p.y, Math.max(1.2 * dpr, s.r * p.s * 0.022), clamp(0.5 + p.z / 3, 0.25, 1) * tw);
        if (s.tip && s.kb) {
          label(ctx, s.kb.name, p.x, p.y - 12 * dpr, { size: 11, color: s.col.map((v) => Math.min(255, v + 70)), dpr });
          hits.push({ x: p.x, y: p.y, r: 16 * dpr, title: s.kb.name, text: t('w3d.dokumenteAbschnitte', { documents: s.kb.documents, chunks: s.kb.chunks, v3: s.kb.pending ? t('w3d.werdenEingelesen', { pending: s.kb.pending }) : '' }), link: `#/wissen/${s.kb.id}` });
        }
      }
      view.picks(hits);
      if (!bases.length) label(ctx, t('w3d.nochKeineDokumenteIm'), W / 2, H - 16 * dpr, { size: 11, color: SPACE_DIM, dpr });
    },
  });
}

// --- Ægis-Netz ---------------------------------------------------------------------------------------------------
export function networkScene(data, { camera } = {}) {
  const nodes = [{ name: data.hub || 'Ægis', kind: 'hub', pos: [0, 0, 0], col: [120, 170, 255], online: true }];
  const devs = data.devices || [];
  devs.forEach((d, i) => {
    const a = (i / Math.max(1, devs.length)) * TAU;
    nodes.push({ name: d.name, kind: d.kind, pos: [Math.cos(a) * 1.7, -0.25, Math.sin(a) * 1.7], col: d.kind === 'rechner' ? [214, 120, 255] : [86, 214, 160], online: d.online !== false });
  });
  (data.clouds || []).forEach((name, i, all) => {
    const a = (i / Math.max(1, all.length)) * TAU + 0.6;
    nodes.push({ name, kind: 'cloud', pos: [Math.cos(a) * 1.1, 1.35, Math.sin(a) * 1.1], col: data.mode === 'lokal' ? [110, 118, 140] : [240, 190, 90], online: data.mode !== 'lokal' });
  });
  if (data.telegram) nodes.push({ name: 'Telegram', kind: 'telegram', pos: [0, -1.45, 0], col: [70, 170, 240], online: true });
  const links = nodes.slice(1).map((n, i) => ({ a: 0, b: i + 1 }));
  const packets = [];
  let lastT = 0;
  return stage({
    camera,
    label: t('w3d.gisNetz', { map: nodes.map((n) => n.name).join(', ') }), yaw: 0.4, pitch: 0.3, distance: 5.4, spin: 0.07,
    paint(ctx, view, time, W, H) {
      const dpr = view.dpr || 1;
      const dt = Math.max(0, time - lastT); lastT = time;
      const pts = nodes.map((n) => view.project(...n.pos));
      ctx.lineWidth = 1.4 * dpr;
      for (const l of links) {
        const p = pts[l.a]; const q = pts[l.b];
        ctx.strokeStyle = rgba(nodes[l.b].col, nodes[l.b].online ? 0.32 : 0.1);
        ctx.setLineDash(nodes[l.b].online ? [] : [4 * dpr, 5 * dpr]);
        ctx.beginPath(); ctx.moveTo(p.x, p.y); ctx.lineTo(q.x, q.y); ctx.stroke();
      }
      ctx.setLineDash([]);
      if (Math.random() < dt * 6 && links.length) {
        const l = links[Math.floor(Math.random() * links.length)];
        if (nodes[l.b].online) packets.push({ l, at: 0, back: Math.random() < 0.5 });
      }
      for (let i = packets.length - 1; i >= 0; i -= 1) {
        const pk = packets[i];
        pk.at += dt * 0.7;
        if (pk.at >= 1) { packets.splice(i, 1); continue; }
        const f = pk.back ? 1 - pk.at : pk.at;
        const p = pts[pk.l.a]; const q = pts[pk.l.b];
        sprite(ctx, nodes[pk.l.b].col, p.x + (q.x - p.x) * f, p.y + (q.y - p.y) * f, 6 * dpr, 0.95);
      }
      const order = nodes.map((n, i) => ({ n, p: pts[i] })).sort((a, b) => a.p.z - b.p.z);
      const hits = [];
      for (const { n, p } of order) {
        const r = p.s * (n.kind === 'hub' ? 0.34 : 0.17);
        sprite(ctx, n.col, p.x, p.y, r * (n.kind === 'hub' ? 1.4 + Math.sin(time * 2) * 0.08 : 1.3), n.online ? 1 : 0.35);
        label(ctx, n.name.length > 22 ? `${n.name.slice(0, 21)}…` : n.name, p.x, p.y + r * 0.9, { size: n.kind === 'hub' ? 12 : 10.5, alpha: n.online ? 1 : 0.55, dpr });
        hits.push({ x: p.x, y: p.y, r: r * 0.7, title: n.name, text: { hub: t('w3d.gisServer'), geraet: n.online ? t('w3d.geraetVerbunden') : t('w3d.geraetGeradeNichtVerbunden'), rechner: t('w3d.kiRechner'), cloud: data.mode === 'lokal' ? t('w3d.kiAnbieterLokalModus') : t('w3d.kiAnbieter'), telegram: t('w3d.telegramBot') }[n.kind] });
      }
      view.picks(hits);
    },
  });
}
