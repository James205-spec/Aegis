// The graph view of the knowledge net: a force layout on a canvas, in the manner of Obsidian's graph. Own code, no library.
// Used by the page (views/netz.js) and, smaller, by the start page widget (js/widgets.js, mode "mini").
//
// const graph = createGraph(host, { mini, label, onSelect, onOpen, onMenu, onFrame });
// graph.setData(nodes, edges)   nodes { id, kind, name, ts }, edges { a, b, label } – known nodes keep their position
// graph.select(id) · graph.highlight(ids) · graph.set({ repel, distance, … }) · graph.fit() · graph.zoomBy(1.3) · graph.play()
//
// The picture stands still when nothing happens: the loop ends as soon as the layout has settled and nothing is highlighted.
// i18n: all texts from the catalog
import { h, iconPath, zoomK } from './ui.js';
import { snowStage } from './winter.js';

/** Looks per kind: colour, shape, base radius, icon. The colours (css/netz.css) all come from the colour world of Ægis, so
 *  they are close relatives – shape and symbol tell the kinds apart, colour alone never does. */
export const KINDS = {
  aegis: { color: '--nz-aegis', shape: 'circle', size: 14, icon: 'spark', solid: true, glow: true, orb: true },
  ich: { color: '--nz-ich', shape: 'circle', size: 12, icon: 'user', solid: true, glow: true, orb: true },
  person: { color: '--nz-person', shape: 'circle', size: 6.5, icon: 'user', glow: true, name: true, orb: true },
  ort: { color: '--nz-ort', shape: 'circle', size: 5.5, icon: 'mappin', glow: true, name: true, orb: true },
  thema: { color: '--nz-thema', shape: 'circle', size: 5.8, icon: 'bulb', glow: true, name: true, orb: true },
  ereignis: { color: '--nz-ereignis', shape: 'diamond', size: 5.6, icon: 'calendar', glow: true, name: true, orb: true },
  firma: { color: '--nz-firma', shape: 'hexagon', size: 6, icon: 'building', glow: true, name: true, orb: true },
  datenbank: { color: '--nz-datenbank', shape: 'square', size: 8.5, icon: 'book', glow: true, orb: true },
  dokument: { color: '--nz-dokument', shape: 'square', size: 2.6, icon: 'file' },
  akte: { color: '--nz-akte', shape: 'square', size: 5, icon: 'folder' },
  recherche: { color: '--nz-akte', shape: 'square', size: 4, icon: 'radar' },
  projekt: { color: '--nz-akte', shape: 'square', size: 5, icon: 'code' },
  ki: { color: '--nz-aegis', shape: 'hexagon', size: 6, icon: 'cpu', orb: true },
  chat: { color: '--nz-leise', shape: 'ring', size: 3.2, icon: 'chat' },
  gruppe: { color: '--nz-gruppe', shape: 'ring', size: 6.5, icon: 'bubbles', name: true },
  aufnahme: { color: '--nz-aufnahme', shape: 'ring', size: 4.8, icon: 'mic' },
  notiz: { color: '--nz-leise', shape: 'circle', size: 2.8, icon: 'pen' },
  merksatz: { color: '--nz-leise', shape: 'circle', size: 2.4, icon: 'memory' },
};
export const DEFAULTS = { size: 1, thickness: 1, labels: 1, arrows: false, center: 1, repel: 1, link: 1, distance: 1 };

const TAU = Math.PI * 2;
const calm = () => window.matchMedia('(prefers-reduced-motion: reduce)').matches;
const clamp = (v, lo, hi) => Math.max(lo, Math.min(hi, v));
// id → [x, y], for the page and for the widget: coming back shows the same picture (memory only)
const PLACES = { page: new Map(), mini: new Map() };
export const forgetPlaces = () => { PLACES.page.clear(); PLACES.mini.clear(); };

function shapePath(ctx, shape, x, y, r) {
  if (shape === 'square') {
    const s = r * 0.92; const c = s * 0.42;
    ctx.moveTo(x - s + c, y - s);
    ctx.arcTo(x + s, y - s, x + s, y + s, c); ctx.arcTo(x + s, y + s, x - s, y + s, c);
    ctx.arcTo(x - s, y + s, x - s, y - s, c); ctx.arcTo(x - s, y - s, x + s, y - s, c);
    ctx.closePath();
  } else if (shape === 'diamond') {
    const s = r * 1.2;
    ctx.moveTo(x, y - s); ctx.lineTo(x + s, y); ctx.lineTo(x, y + s); ctx.lineTo(x - s, y); ctx.closePath();
  } else if (shape === 'hexagon') {
    const s = r * 1.1;
    for (let i = 0; i < 6; i += 1) { const a = (i * TAU) / 6 - TAU / 12; ctx[i ? 'lineTo' : 'moveTo'](x + s * Math.cos(a), y + s * Math.sin(a)); }
    ctx.closePath();
  } else { ctx.moveTo(x + r, y); ctx.arc(x, y, r, 0, TAU); }
}

// The start page drops its widgets without telling them: every new graph clears away those that have left the page
const graphs = new Set();

/** The mark of a kind for legends and lists: the same shape and colour as in the picture. */
export function kindMark(kind, size = 14) {
  const look = KINDS[kind] || KINDS.notiz;
  const NS = 'http://www.w3.org/2000/svg';
  const svg = document.createElementNS(NS, 'svg');
  svg.setAttribute('viewBox', '-12 -12 24 24'); svg.setAttribute('width', size); svg.setAttribute('height', size); svg.setAttribute('aria-hidden', 'true');
  const shapes = { square: ['rect', { x: -8.5, y: -8.5, width: 17, height: 17, rx: 4 }], diamond: ['path', { d: 'M0-11 11 0 0 11-11 0Z' }],
    hexagon: ['path', { d: 'M0-10.500 9.100-5.200V5.200L0 10.500-9.100 5.200V-5.200Z' }], circle: ['circle', { r: 9 }], ring: ['circle', { r: 7.5 }] };
  const [tag, attrs] = shapes[look.shape];
  const node = document.createElementNS(NS, tag);
  Object.entries(attrs).forEach(([k, v]) => node.setAttribute(k, v));
  if (look.shape === 'ring') { node.style.fill = 'none'; node.style.stroke = `var(${look.color})`; node.style.strokeWidth = '4'; } else node.style.fill = `var(${look.color})`;
  svg.append(node);
  svg.classList.add('nz-mark');
  return svg;
}

export function createGraph(host, options = {}) {
  const { mini = false } = options;
  graphs.forEach((other) => { if (other.seen && !other.canvas.isConnected) other.destroy(); });
  const self = { seen: false };
  const places = mini ? PLACES.mini : PLACES.page;
  graphs.add(self);
  const canvas = h('canvas', { class: 'nz-canvas', 'aria-hidden': 'true' });
  host.append(canvas);
  const endSnow = snowStage(host);
  const ctx = canvas.getContext('2d');
  const set = { ...DEFAULTS, ...(options.settings || {}) };
  const icons = {};
  let colors = {};
  let glows = {};
  let nodes = [];
  let edges = [];
  let index = new Map();
  let near = [];             // neighbours per node, as positions in `nodes`
  let width = 0; let height = 0; let dpr = 1;
  const cam = { x: 0, y: 0, k: 1 };
  let goal = null;           // camera target while it glides
  let follow = true;         // keep everything (or only these nodes) in view until the user moves the camera
  let alpha = 0; let alphaTarget = 0;
  let hover = -1; let selected = -1; let marked = null;
  let mix = 0;               // 0 = everything normal, 1 = the rest fully dimmed
  let sparksUntil = 0;       // particles on the highlighted links run until then
  let focusOld = null;
  let playing = null;        // time lapse { from, to, start, length }
  let frame = 0; let last = 0; let alive = true; let dirty = true;
  const seen = (n) => !playing || n.ts <= playing.now || !n.ts;

  // --- Colours ---------------------------------------------------------------------------------------------------
  function readColors() {
    const css = getComputedStyle(host);
    // The colours are mixed from the colour world (color-mix): let the browser work them out on an element
    const probe = h('i', { hidden: true }); host.append(probe);
    const value = (name) => { probe.style.color = ''; probe.style.color = `var(${name})`; return hexOf(getComputedStyle(probe).color); };
    colors = Object.fromEntries(Object.entries(KINDS).map(([kind, look]) => [kind, value(look.color)]));
    colors.text = value('--nz-text'); colors.soft = value('--nz-soft'); colors.line = value('--nz-line');
    colors.surface = value('--nz-ground'); colors.accent = value('--nz-aegis');
    colors.font = css.fontFamily || 'sans-serif';
    probe.remove();
    glows = {};
    dirty = true; wake();
  }
  /** Any CSS colour as #rrggbb: painted once and read back, because browsers write mixed colours in their own way. */
  function hexOf(color) {
    const dot = document.createElement('canvas'); dot.width = 1; dot.height = 1;
    const g = dot.getContext('2d', { willReadFrequently: true });
    g.fillStyle = '#888'; g.fillStyle = color; g.fillRect(0, 0, 1, 1);
    return `#${[...g.getImageData(0, 0, 1, 1).data].slice(0, 3).map((v) => v.toString(16).padStart(2, '0')).join('')}`;
  }
  function luminance(hex) {
    const [r, g, b] = [1, 3, 5].map((i) => parseInt(hex.slice(i, i + 2), 16) / 255);
    return 0.2126 * r + 0.7152 * g + 0.0722 * b;
  }
  /** Soft light around a node, drawn once per colour and then only copied. */
  function glow(color) {
    if (!glows[color]) {
      const c = document.createElement('canvas'); c.width = 64; c.height = 64;
      const g = c.getContext('2d');
      const grad = g.createRadialGradient(32, 32, 4, 32, 32, 32);
      grad.addColorStop(0, color); grad.addColorStop(0.45, `${color}55`); grad.addColorStop(1, `${color}00`);
      g.globalAlpha = 0.7; g.fillStyle = grad;
      g.beginPath(); g.arc(32, 32, 32, 0, TAU); g.fill();
      glows[color] = c;
    }
    return glows[color];
  }
  /** The light that falls on a node from above, the same for every colour. */
  function shine() {
    if (!glows.shine) {
      const c = document.createElement('canvas'); c.width = 64; c.height = 64;
      const g = c.getContext('2d');
      const grad = g.createRadialGradient(26, 20, 2, 32, 32, 32);
      grad.addColorStop(0, 'rgba(255,255,255,.62)'); grad.addColorStop(0.45, 'rgba(255,255,255,.12)'); grad.addColorStop(0.7, 'rgba(255,255,255,0)'); grad.addColorStop(1, 'rgba(4,8,30,.34)');
      g.fillStyle = grad; g.beginPath(); g.arc(32, 32, 32, 0, TAU); g.fill();
      glows.shine = c;
    }
    return glows.shine;
  }

  // --- Data ------------------------------------------------------------------------------------------------------
  const radius = (n) => (n.look.size + 1.5 * Math.sqrt(Math.min(n.degree, 60))) * set.size * (mini ? 0.9 : 1);

  function setData(newNodes, newEdges) {
    const chosen = nodes[selected]?.id;
    const old = index;
    const before = nodes;
    const fresh = [];
    if (follow !== true) follow = false;  // the numbers of the nodes change
    index = new Map();
    nodes = newNodes.map((raw, i) => {
      const was = old.has(raw.id) ? before[old.get(raw.id)] : null;
      const at = was ? [was.x, was.y] : places.get(raw.id);
      index.set(raw.id, i);
      const n = { id: raw.id, kind: raw.kind, name: raw.name, ts: raw.ts || 0, look: KINDS[raw.kind] || KINDS.notiz, degree: 0,
        x: at ? at[0] : 0, y: at ? at[1] : 0, vx: 0, vy: 0, fixed: false, width: 0, pop: was || calm() ? 1 : 0 };
      if (!at) fresh.push(n);
      return n;
    });
    edges = newEdges.filter((e) => index.has(e.a) && index.has(e.b)).map((e) => ({ a: index.get(e.a), b: index.get(e.b), label: e.label || '' }));
    near = nodes.map(() => []);
    edges.forEach((e) => { nodes[e.a].degree += 1; nodes[e.b].degree += 1; near[e.a].push(e.b); near[e.b].push(e.a); });
    // New nodes start next to a neighbour that already has its place, otherwise on a spiral around the middle
    fresh.sort((a, b) => b.degree - a.degree).forEach((n, i) => {
      const friend = near[index.get(n.id)].map((j) => nodes[j]).find((m) => m.x || m.y);
      const r = friend ? 24 : 14 * Math.sqrt(i + 0.5); const a = i * 2.399963;
      n.x = (friend?.x || 0) + r * Math.cos(a); n.y = (friend?.y || 0) + r * Math.sin(a);
    });
    edges.forEach((e) => {
      const da = nodes[e.a].degree; const db = nodes[e.b].degree;
      e.pull = 1 / Math.min(da, db); e.bias = da / (da + db);
    });
    selected = chosen !== undefined && index.has(chosen) ? index.get(chosen) : -1;
    hover = -1; focusOld = null;
    const share = nodes.length ? fresh.length / nodes.length : 0;
    alpha = Math.max(alpha, share > 0.5 ? 1 : share > 0 ? 0.45 : 0.12);
    if (share > 0.5) warmUp();
    dirty = true; wake();
  }

  /** Most of the untangling happens before the first picture – nobody needs to watch a knot. */
  function warmUp() {
    const until = performance.now() + (calm() ? 900 : 140);
    let steps = calm() ? 400 : 120;
    while (steps > 0 && alpha > 0.005 && performance.now() < until) { tick(); steps -= 1; }
    if (calm()) alpha = 0;
    if (follow) { const box = followed(); if (box) Object.assign(cam, box); }
  }

  // --- Forces (velocity Verlet with cooling, many-body force by Barnes–Hut) ----------------------------------------
  let quad = { child: new Int32Array(0) };
  function buildQuad(list) {
    let x0 = Infinity; let y0 = Infinity; let x1 = -Infinity; let y1 = -Infinity;
    for (const n of list) { if (n.x < x0) x0 = n.x; if (n.x > x1) x1 = n.x; if (n.y < y0) y0 = n.y; if (n.y > y1) y1 = n.y; }
    const size = Math.max(x1 - x0, y1 - y0, 1) * 1.01;
    const cap = Math.max(64, list.length * 6);
    if (quad.child.length < cap * 4) quad = { child: new Int32Array(cap * 4), point: new Int32Array(cap), mass: new Float64Array(cap), cx: new Float64Array(cap), cy: new Float64Array(cap), cap };
    quad.child.fill(0); quad.point.fill(-1); quad.mass.fill(0); quad.cx.fill(0); quad.cy.fill(0);
    quad.x0 = x0; quad.y0 = y0; quad.size = size; quad.count = 1;
    for (let i = 0; i < list.length; i += 1) insert(list, i);
    for (let c = quad.count - 1; c >= 0; c -= 1) if (quad.mass[c]) { quad.cx[c] /= quad.mass[c]; quad.cy[c] /= quad.mass[c]; }
  }
  function insert(list, i) {
    const n = list[i]; const m = n.charge;
    let cell = 0; let x = quad.x0; let y = quad.y0; let s = quad.size;
    for (let depth = 0; depth < 40; depth += 1) {
      quad.mass[cell] += m; quad.cx[cell] += n.x * m; quad.cy[cell] += n.y * m;
      const first = cell * 4;
      const leaf = !quad.child[first] && !quad.child[first + 1] && !quad.child[first + 2] && !quad.child[first + 3];
      if (leaf && quad.point[cell] < 0 && quad.mass[cell] === m) { quad.point[cell] = i; return; }
      s /= 2;
      if (leaf && quad.point[cell] >= 0) {   // occupied: move the resident one level down
        const other = quad.point[cell]; const o = list[other];
        if (quad.count >= quad.cap - 2 || s < 1e-3) return;
        quad.point[cell] = -1;
        const q = (o.x >= x + s ? 1 : 0) + (o.y >= y + s ? 2 : 0);
        const sub = quad.count; quad.count += 1;
        quad.child[first + q] = sub; quad.point[sub] = other;
        quad.mass[sub] = o.charge; quad.cx[sub] = o.x * o.charge; quad.cy[sub] = o.y * o.charge;
      }
      const q = (n.x >= x + s ? 1 : 0) + (n.y >= y + s ? 2 : 0);
      if (q & 1) x += s;
      if (q & 2) y += s;
      if (!quad.child[first + q]) {
        if (quad.count >= quad.cap - 2) return;
        quad.child[first + q] = quad.count; quad.count += 1;
      }
      cell = quad.child[first + q];
    }
  }
  const stackCell = new Int32Array(512); const stackSize = new Float64Array(512);
  function repel(list, i) {
    const n = list[i];
    let top = 1; stackCell[0] = 0; stackSize[0] = quad.size;
    while (top > 0) {
      top -= 1;
      const cell = stackCell[top]; const s = stackSize[top];
      if (!quad.mass[cell] || quad.point[cell] === i) continue;
      let dx = quad.cx[cell] - n.x; let dy = quad.cy[cell] - n.y;
      let d2 = dx * dx + dy * dy;
      if (quad.point[cell] >= 0 || s * s < 0.81 * d2) {
        if (d2 > 4e6) continue;
        if (d2 < 1) { dx = (i % 7) - 3 || 1; dy = (i % 5) - 2 || 1; d2 = 25; }
        const f = (-quad.mass[cell] * alpha) / Math.max(d2, 30);
        n.vx += dx * f; n.vy += dy * f;
        continue;
      }
      for (let q = 0; q < 4; q += 1) { const sub = quad.child[cell * 4 + q]; if (sub && top < 510) { stackCell[top] = sub; stackSize[top] = s / 2; top += 1; } }
    }
  }

  function tick() {
    alpha += (alphaTarget - alpha) * 0.026;
    const list = playing ? nodes.filter(seen) : nodes;
    if (!list.length) return;
    for (const n of list) { n.r = radius(n); n.charge = (34 + n.r * 9) * set.repel; }
    for (const e of edges) {
      const a = nodes[e.a]; const b = nodes[e.b];
      if (playing && (!seen(a) || !seen(b))) continue;
      const dx = b.x + b.vx - a.x - a.vx || 0.01; const dy = b.y + b.vy - a.y - a.vy || 0.01;
      const d = Math.sqrt(dx * dx + dy * dy);
      const f = ((d - (34 + a.r + b.r) * set.distance) / d) * alpha * Math.max(e.pull, 0.035) * set.link;
      b.vx -= dx * f * e.bias; b.vy -= dy * f * e.bias;
      a.vx += dx * f * (1 - e.bias); a.vy += dy * f * (1 - e.bias);
    }
    buildQuad(list);
    const g = 0.045 * set.center * alpha;
    const stretch = clamp(room().shape, 0.5, 2.4);  // fill wide and tall windows
    for (let i = 0; i < list.length; i += 1) {
      const n = list[i];
      repel(list, i);
      n.vx -= (n.x * g) / stretch; n.vy -= n.y * g * stretch;
    }
    for (const n of list) {
      if (n.fixed) { n.vx = 0; n.vy = 0; continue; }
      n.vx *= 0.6; n.vy *= 0.6; n.x += n.vx; n.y += n.vy;
    }
  }

  // --- Camera ----------------------------------------------------------------------------------------------------
  function room() {
    const pad = options.padding?.() || { left: 24, right: 24, top: 24, bottom: 24 };
    const w = Math.max(60, width - pad.left - pad.right); const hgt = Math.max(60, height - pad.top - pad.bottom);
    return { pad, w, hgt, shape: width ? w / hgt : 1 };
  }
  function bounds(ids = null, closest = mini ? 1.5 : 2) {
    const list = (ids ? ids.map((i) => nodes[i]) : nodes).filter((n) => n && seen(n));
    if (!list.length || !width) return null;
    let x0 = Infinity; let y0 = Infinity; let x1 = -Infinity; let y1 = -Infinity;
    for (const n of list) { const r = n.r || 8; x0 = Math.min(x0, n.x - r); x1 = Math.max(x1, n.x + r); y0 = Math.min(y0, n.y - r); y1 = Math.max(y1, n.y + r); }
    const { pad, w, hgt } = room();
    const k = clamp(Math.min(w / (x1 - x0 + 40), hgt / (y1 - y0 + 40)), 0.08, closest);
    return { k, x: (x0 + x1) / 2 - (pad.left - pad.right) / 2 / k, y: (y0 + y1) / 2 - (pad.top - pad.bottom) / 2 / k };
  }
  const followed = () => (follow === true ? bounds() : bounds(follow, 1.6));
  function moveTo(target) {
    if (!target) return;
    if (calm()) { Object.assign(cam, target); goal = null; } else goal = target;
    dirty = true; wake();
  }
  const fit = () => { follow = true; moveTo(bounds()); };
  function zoomBy(factor, px = width / 2, py = height / 2) {
    follow = false; goal = null;
    const k = clamp(cam.k * factor, 0.08, 6);
    cam.x += (px - width / 2) * (1 / cam.k - 1 / k); cam.y += (py - height / 2) * (1 / cam.k - 1 / k);
    cam.k = k; dirty = true; wake();
  }
  const pan = (dx, dy) => { follow = false; goal = null; cam.x -= dx / cam.k; cam.y -= dy / cam.k; dirty = true; wake(); };
  const toWorld = (px, py) => [(px - width / 2) / cam.k + cam.x, (py - height / 2) / cam.k + cam.y];

  // --- Drawing ---------------------------------------------------------------------------------------------------
  function focusSet() {
    const at = hover >= 0 ? hover : selected;
    if (at >= 0) return { at, on: new Set([at, ...near[at]]) };
    return marked ? { at: -1, on: marked } : null;
  }

  function draw(time) {
    const focus = focusSet();
    if (focus) focusOld = focus;
    const shown = focus || focusOld;
    const dim = 1 - 0.86 * mix;
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    ctx.clearRect(0, 0, width, height);
    ctx.translate(width / 2, height / 2); ctx.scale(cam.k, cam.k); ctx.translate(-cam.x, -cam.y);
    const thin = (px) => px / cam.k;
    const [wx0, wy0] = toWorld(-60, -60); const [wx1, wy1] = toWorld(width + 60, height + 60);
    const inside = (n) => n.x > wx0 && n.x < wx1 && n.y > wy0 && n.y < wy1;
    const isOn = (i) => !shown || shown.on.has(i);
    const lit = (e) => shown && mix > 0.01 && (shown.at >= 0 ? e.a === shown.at || e.b === shown.at : shown.on.has(e.a) && shown.on.has(e.b));

    // Links: all quiet ones in one stroke, the highlighted ones on top
    ctx.lineWidth = thin(clamp(0.9 * cam.k, 0.55, 1.6) * set.thickness);
    ctx.strokeStyle = colors.line; ctx.globalAlpha = 0.42 * dim;
    ctx.beginPath();
    const bright = [];
    for (const e of edges) {
      const a = nodes[e.a]; const b = nodes[e.b];
      if (playing && (!seen(a) || !seen(b))) continue;
      if (lit(e)) { bright.push(e); continue; }
      if (!inside(a) && !inside(b) && (Math.max(a.x, b.x) < wx0 || Math.min(a.x, b.x) > wx1 || Math.max(a.y, b.y) < wy0 || Math.min(a.y, b.y) > wy1)) continue;
      ctx.moveTo(a.x, a.y); ctx.lineTo(b.x, b.y);
    }
    ctx.stroke();
    if (set.arrows && cam.k > 0.45) { ctx.fillStyle = colors.line; ctx.beginPath(); edges.forEach((e) => { if (!lit(e) && seen(nodes[e.a]) && seen(nodes[e.b])) arrow(e); }); ctx.fill(); }
    if (bright.length) {
      ctx.globalAlpha = 0.25 + 0.6 * mix; ctx.strokeStyle = colors.accent; ctx.fillStyle = colors.accent;
      ctx.lineWidth = thin(1.6 * set.thickness);
      ctx.beginPath(); bright.forEach((e) => { ctx.moveTo(nodes[e.a].x, nodes[e.a].y); ctx.lineTo(nodes[e.b].x, nodes[e.b].y); }); ctx.stroke();
      if (set.arrows) { ctx.beginPath(); bright.forEach(arrow); ctx.fill(); }
      if (time < sparksUntil) {
        const fade = Math.min(1, (sparksUntil - time) / 700);
        ctx.globalAlpha = fade * mix; ctx.beginPath();
        bright.slice(0, 80).forEach((e, i) => {
          const from = nodes[e.a === shown.at ? e.a : e.b]; const to = nodes[e.a === shown.at ? e.b : e.a];
          const p = (time / 1600 + i * 0.37) % 1; const x = from.x + (to.x - from.x) * p; const y = from.y + (to.y - from.y) * p;
          ctx.moveTo(x + thin(2.4), y); ctx.arc(x, y, thin(2.4), 0, TAU);
        });
        ctx.fill();
      }
    }

    // Nodes, grouped by kind and by dimmed or not, so that a thousand of them are a few dozen fills
    const groups = new Map();
    nodes.forEach((n, i) => {
      if (!seen(n) || !inside(n)) return;
      n.r = radius(n);
      const key = `${n.kind}|${isOn(i) ? 1 : 0}`;
      if (!groups.has(key)) groups.set(key, []);
      groups.get(key).push(n);
    });
    const order = [...groups.keys()].sort((a, b) => a.slice(-1) - b.slice(-1));
    for (const key of order) {
      const [kind, on] = key.split('|'); const list = groups.get(key); const look = KINDS[kind] || KINDS.notiz;
      const strength = on === '1' ? 1 : dim;
      if (look.glow && strength > 0.5) {
        ctx.globalAlpha = 0.62 * strength; const g = glow(colors[kind]);
        list.forEach((n) => { const s = n.r * (look.solid ? 3.6 : 3) * n.pop; ctx.drawImage(g, n.x - s, n.y - s, s * 2, s * 2); });
      }
      // A ring in the colour of the background keeps overlapping marks apart
      ctx.globalAlpha = strength; ctx.beginPath();
      list.forEach((n) => shapePath(ctx, look.shape === 'ring' ? 'circle' : look.shape, n.x, n.y, n.r * n.pop));
      ctx.lineWidth = thin(3); ctx.strokeStyle = colors.surface; ctx.stroke();
      if (look.shape === 'ring') { ctx.fillStyle = colors.surface; ctx.fill(); ctx.lineWidth = Math.max(thin(1.4), 1.3); ctx.strokeStyle = colors[kind]; ctx.stroke(); } else { ctx.fillStyle = colors[kind]; ctx.fill(); }
      if (look.orb && look.shape === 'circle') {
        ctx.globalAlpha = strength * 0.85;
        list.forEach((n) => { if (n.r * cam.k > 3.5) { const s = n.r * n.pop; ctx.drawImage(shine(), n.x - s, n.y - s, s * 2, s * 2); } });
      }
      // Symbols appear as soon as there is room for them
      list.forEach((n) => {
        const room = n.r * cam.k;
        if (room < 8.5 || kind === 'chat') return;
        icons[look.icon] ||= new Path2D(iconPath(look.icon));
        const s = (n.r * 1.16) / 24;
        ctx.save(); ctx.globalAlpha = strength * clamp((room - 8.5) / 3, 0, 1); ctx.translate(n.x - 12 * s, n.y - 12 * s); ctx.scale(s, s);
        ctx.lineWidth = 2; ctx.lineCap = 'round'; ctx.lineJoin = 'round'; ctx.strokeStyle = look.shape === 'ring' ? colors[kind] : luminance(colors[kind]) > 0.3 ? '#0a1030' : '#fff';
        ctx.stroke(icons[look.icon]); ctx.restore();
      });
    }
    for (const i of [selected, hover]) {
      const n = nodes[i];
      if (!n || !seen(n)) continue;
      ctx.globalAlpha = 1; ctx.beginPath(); shapePath(ctx, n.look.shape === 'ring' ? 'circle' : n.look.shape, n.x, n.y, n.r + thin(4));
      ctx.lineWidth = thin(2); ctx.strokeStyle = colors.text; ctx.stroke();
    }
    labels(shown, bright, isOn, dim, inside);
    ctx.globalAlpha = 1;
  }

  function arrow(e) {
    const a = nodes[e.a]; const b = nodes[e.b];
    const dx = b.x - a.x; const dy = b.y - a.y; const d = Math.hypot(dx, dy) || 1; const s = 4.5 / Math.sqrt(cam.k);
    const x = b.x - (dx / d) * (b.r + 2); const y = b.y - (dy / d) * (b.r + 2); const ux = dx / d; const uy = dy / d;
    ctx.moveTo(x, y); ctx.lineTo(x - ux * s * 1.8 - uy * s * 0.7, y - uy * s * 1.8 + ux * s * 0.7); ctx.lineTo(x - ux * s * 1.8 + uy * s * 0.7, y - uy * s * 1.8 - ux * s * 0.7); ctx.closePath();
  }

  /** Names in screen size, most important first; a name that would touch another one or a big node is left out. */
  function labels(shown, bright, isOn, dim, inside) {
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    const size = mini ? 11 : 12;
    const small = mini || width < 500;             // little room: people and places before documents and databases
    ctx.font = `500 ${size}px ${colors.font}`; ctx.textAlign = 'center'; ctx.textBaseline = 'middle'; ctx.lineJoin = 'round';
    const list = [];
    nodes.forEach((n, i) => {
      if (!seen(n) || !inside(n) || n.pop < 0.6) return;
      const on = shown && mix > 0.3 && isOn(i);
      const at = i === hover || i === selected;
      const need = (11 - n.r) * 0.16 + (small && n.look.name ? 0 : 0.35);         // small nodes get their name only from close up
      const visible = at || on ? 1 : clamp((cam.k * set.labels - need) / 0.22, 0, 1) * (shown && !isOn(i) ? dim : 1);
      if (visible > 0.18 && set.labels > 0) list.push([at ? 1e6 : on ? 1e4 + n.r : n.r + (n.look.solid ? 50 : small && n.look.name ? 8 : 0), n, visible, at]);
      else if (at) list.push([1e6, n, 1, true]);
    });
    list.sort((a, b) => b[0] - a[0]);
    const taken = [];
    const marks = nodes.filter((n) => seen(n) && inside(n) && n.r * cam.k > 5).map((n) => [(n.x - cam.x) * cam.k + width / 2, (n.y - cam.y) * cam.k + height / 2, n.r * cam.k, n]);
    const free = (x, y, w, hh, own) => {
      for (const t of taken) if (Math.abs(t[0] - x) < t[2] + w && Math.abs(t[1] - y) < t[3] + hh) return false;
      for (const m of marks) if (m[3] !== own && Math.abs(m[0] - x) < m[2] + w - 5 && Math.abs(m[1] - y) < m[2] + hh - 3) return false;
      return true;
    };
    const put = (text, x, y, visible, color, force, wide, own = null) => {
      const w = wide / 2 + 4;
      if (!force && !free(x, y, w, size * 0.62, own)) return false;
      taken.push([x, y, w, size * 0.62]);
      ctx.globalAlpha = visible; ctx.lineWidth = 3.5; ctx.strokeStyle = colors.surface; ctx.strokeText(text, x, y);
      ctx.fillStyle = color; ctx.fillText(text, x, y);
      return true;
    };
    let count = 0;
    for (const [, n, visible, at] of list) {
      if (count > (mini ? 40 : 160)) break;
      if (n.cut === undefined) { n.cut = n.name.length > 30 ? `${n.name.slice(0, 28).trimEnd()}…` : n.name; n.width = ctx.measureText(n.cut).width; n.full = 0; }
      const x = (n.x - cam.x) * cam.k + width / 2; const y = (n.y - cam.y) * cam.k + height / 2; const away = n.r * cam.k + size * 0.95;
      const text = at ? (n.name.length > 60 ? `${n.name.slice(0, 58)}…` : n.name) : n.cut;
      const wide = at ? ctx.measureText(text).width : n.width;
      // Below the node, and above it when something is in the way
      if (put(text, x, y + away, visible, colors.text, at, wide, n) || put(text, x, y - away, visible, colors.text, false, wide, n)) count += 1;
    }
    // What a highlighted link means – only where it does not cover a name
    if (!mini && mix > 0.5 && bright.length <= 24) {
      ctx.font = `italic 400 ${size - 1}px ${colors.font}`;
      for (const e of bright) {
        if (!e.label) continue;
        const a = nodes[e.a]; const b = nodes[e.b];
        const x = ((a.x + b.x) / 2 - cam.x) * cam.k + width / 2; const y = ((a.y + b.y) / 2 - cam.y) * cam.k + height / 2;
        put(e.label, x, y, mix, colors.soft, false, ctx.measureText(e.label).width);
      }
    }
  }

  // --- Loop ------------------------------------------------------------------------------------------------------
  function wake() { if (!frame && alive && width) frame = requestAnimationFrame(loop); }
  function loop(time) {
    frame = 0;
    if (!alive) return;
    if (!canvas.isConnected) { if (time - last > 4000) last = time; return; }
    const dt = Math.min(60, time - last || 16);
    let busy = false;
    if (playing) {
      const p = clamp((time - playing.start) / playing.length, 0, 1);
      const upTo = Math.floor(p * playing.steps.length);
      const until = playing.steps[Math.min(upTo, playing.steps.length - 1)];
      if (until !== playing.now) { playing.now = until; alpha = Math.max(alpha, 0.35); }
      options.onFrame?.(playing.now, p);
      if (p >= 1) { playing = null; options.onFrame?.(0, 1); }
      busy = true;
    }
    if (alpha > 0.004 || alphaTarget) {
      // A slow device draws fewer pictures, but the net comes to rest just as fast
      for (let i = clamp(Math.round(dt / 17), 1, 4); i > 0; i -= 1) tick();
      busy = true; dirty = true;
    } else if (alpha) { alpha = 0; remember(); }
    if (follow && busy && !goal) { const box = followed(); if (box) { const f = 1 - 0.88 ** (dt / 16); cam.x += (box.x - cam.x) * f; cam.y += (box.y - cam.y) * f; cam.k += (box.k - cam.k) * f; } }
    if (goal) {
      const f = 1 - 0.82 ** (dt / 16);
      cam.x += (goal.x - cam.x) * f; cam.y += (goal.y - cam.y) * f; cam.k += (goal.k - cam.k) * f;
      if (Math.abs(goal.k - cam.k) < 0.002 * cam.k && Math.hypot(goal.x - cam.x, goal.y - cam.y) * cam.k < 0.5) { Object.assign(cam, goal); goal = null; }
      busy = true; dirty = true;
    }
    const aim = focusSet() ? 1 : 0;
    if (mix !== aim) { mix = calm() ? aim : Math.abs(aim - mix) < 0.02 ? aim : mix + (aim - mix) * (1 - 0.78 ** (dt / 16)); busy = busy || mix !== aim; dirty = true; if (!mix) focusOld = null; }
    nodes.forEach((n) => { if (n.pop < 1 && seen(n)) { n.pop = Math.min(1, n.pop + dt / 260); busy = true; dirty = true; } });
    const sparks = time < sparksUntil && mix > 0;
    // Sparks alone run at 30 pictures a second; everything else at the pace of the screen
    if (dirty || (sparks && time - drawn > 30)) { draw(time); drawn = time; dirty = false; }
    last = time;
    if (busy || sparks) wake();
  }
  let drawn = 0;
  function remember() {
    if (mini) return;
    if (places.size > 6000) places.clear();
    nodes.forEach((n) => places.set(n.id, [n.x, n.y]));
  }
  const lightUp = () => { sparksUntil = calm() ? 0 : performance.now() + 5000; dirty = true; wake(); };

  // --- Pointer ---------------------------------------------------------------------------------------------------
  const at = (event) => { const box = canvas.getBoundingClientRect(); return [(event.clientX - box.left) * (width / box.width), (event.clientY - box.top) * (height / box.height)]; };
  function hit(px, py, touch) {
    const [x, y] = toWorld(px, py);
    let best = -1; let score = Infinity;
    nodes.forEach((n, i) => {
      if (!seen(n)) return;
      const d = Math.hypot(n.x - x, n.y - y) - n.r;
      if (d < (touch ? 16 : 7) / cam.k && d < score) { score = d; best = i; }
    });
    return best;
  }
  const pointers = new Map();
  let grab = null;   // { node, x, y, moved } – a node or the background held by one pointer
  let pinch = null;
  let press = 0;
  let lastTap = { time: 0, x: 0, y: 0 };

  function down(event) {
    if (event.button > 0) return;
    const [x, y] = at(event); const touch = event.pointerType !== 'mouse';
    pointers.set(event.pointerId, [x, y]);
    if (!mini || !touch) { try { canvas.setPointerCapture(event.pointerId); } catch { /* the pointer is already gone */ } }
    if (pointers.size === 2 && !mini) {
      const [a, b] = [...pointers.values()];
      release(); pinch = { d: Math.hypot(a[0] - b[0], a[1] - b[1]), x: (a[0] + b[0]) / 2, y: (a[1] + b[1]) / 2 };
      clearTimeout(press); return;
    }
    const node = hit(x, y, touch);
    grab = { node, x, y, moved: false, touch, sx: x, sy: y };
    clearTimeout(press);
    if (touch && node >= 0 && options.onMenu) press = setTimeout(() => { if (grab && !grab.moved) { const g = grab; grab = null; navigator.vibrate?.(8); options.onMenu(nodes[g.node].id); } }, 480);
  }
  function move(event) {
    const [x, y] = at(event); const touch = event.pointerType !== 'mouse';
    if (pointers.has(event.pointerId)) pointers.set(event.pointerId, [x, y]);
    if (pinch && pointers.size === 2) {
      const [a, b] = [...pointers.values()]; const d = Math.hypot(a[0] - b[0], a[1] - b[1]); const mx = (a[0] + b[0]) / 2; const my = (a[1] + b[1]) / 2;
      pan(mx - pinch.x, my - pinch.y); zoomBy(d / Math.max(1, pinch.d), mx, my); pinch = { d, x: mx, y: my };
      return;
    }
    if (grab) {
      if (!grab.moved && Math.hypot(x - grab.sx, y - grab.sy) < (touch ? 8 : 4)) return;
      if (mini && touch) return;      // the finger scrolls the page
      if (!grab.moved) { grab.moved = true; clearTimeout(press); canvas.classList.add('grabbing'); if (grab.node >= 0) { alphaTarget = calm() ? 0 : 0.28; follow = false; goal = null; } }
      if (grab.node >= 0) {
        const n = nodes[grab.node]; const [wx, wy] = toWorld(x, y);
        n.x = wx; n.y = wy; n.fixed = true; dirty = true; wake();
      } else pan(x - grab.x, y - grab.y);
      grab.x = x; grab.y = y;
      return;
    }
    if (touch) return;
    const over = hit(x, y, false);
    if (over !== hover) { hover = over; canvas.classList.toggle('over', over >= 0); if (over >= 0) lightUp(); dirty = true; wake(); options.onHover?.(over >= 0 ? nodes[over].id : null); }
  }
  function release() {
    if (grab?.node >= 0 && nodes[grab.node]) nodes[grab.node].fixed = false;
    alphaTarget = 0; canvas.classList.remove('grabbing'); grab = null; clearTimeout(press);
  }
  function up(event) {
    const known = pointers.delete(event.pointerId);
    if (pinch) { if (pointers.size < 2) pinch = null; return; }
    const g = grab; release();
    if (!known || !g || g.moved || event.type === 'pointercancel') return;
    const now = performance.now();
    if (!mini && now - lastTap.time < 320 && Math.hypot(g.sx - lastTap.x, g.sy - lastTap.y) < 24) {
      lastTap.time = 0;
      if (g.node >= 0) options.onOpen?.(nodes[g.node].id); else zoomBy(1.7, g.sx, g.sy);
      return;
    }
    lastTap = { time: now, x: g.sx, y: g.sy };
    options.onSelect?.(g.node >= 0 ? nodes[g.node].id : null);
  }
  const leave = () => { if (hover >= 0) { hover = -1; canvas.classList.remove('over'); dirty = true; wake(); options.onHover?.(null); } };
  function wheel(event) {
    event.preventDefault();
    const [x, y] = at(event);
    // Trackpads: two fingers pan, pinching arrives as wheel + ctrl; a mouse wheel zooms
    if (!event.ctrlKey && event.deltaMode === 0 && Math.abs(event.deltaX) > Math.abs(event.deltaY)) { pan(-event.deltaX, -event.deltaY); return; }
    zoomBy(Math.exp(-event.deltaY * (event.deltaMode ? 0.05 : event.ctrlKey ? 0.01 : 0.0016)), x, y);
  }
  function menu(event) {
    event.preventDefault();
    if (pointers.size) return;
    const [x, y] = at(event); const node = hit(x, y, false);
    if (node >= 0) options.onMenu?.(nodes[node].id);
  }
  function key(event) {
    const step = event.shiftKey ? 120 : 40;
    const moves = { ArrowLeft: [step, 0], ArrowRight: [-step, 0], ArrowUp: [0, step], ArrowDown: [0, -step] };
    if (event.ctrlKey || event.metaKey || event.altKey) return;
    if (moves[event.key]) pan(...moves[event.key]);
    else if (event.key === '+' || event.key === '=') zoomBy(1.25);
    else if (event.key === '-') zoomBy(0.8);
    else if (event.key === '0') fit();
    else if (event.key === 'Escape' && selected >= 0) options.onSelect?.(null);
    else return;
    event.preventDefault();
  }
  canvas.addEventListener('pointerdown', down);
  canvas.addEventListener('pointermove', move);
  canvas.addEventListener('pointerup', up);
  canvas.addEventListener('pointercancel', up);
  canvas.addEventListener('pointerleave', leave);
  canvas.addEventListener('contextmenu', menu);
  if (!mini) { canvas.addEventListener('wheel', wheel, { passive: false }); host.addEventListener('keydown', key); }

  // --- Size and theme --------------------------------------------------------------------------------------------
  const resize = new ResizeObserver(() => {
    if (canvas.isConnected) self.seen = true;
    const w = Math.round(host.clientWidth); const hgt = Math.round(host.clientHeight);
    const ratio = Math.min((window.devicePixelRatio || 1) * zoomK(), 2.5);
    if (w < 20 || hgt < 20 || (w === width && hgt === height && ratio === dpr)) return;
    const first = !width;
    width = w; height = hgt; dpr = ratio;
    if (first) {                // only now the element is on the page: it has colours, and the shape to fill is known
      readColors();
      if (nodes.some((n) => !places.has(n.id))) { alpha = 1; warmUp(); }
    }
    canvas.width = Math.round(w * dpr); canvas.height = Math.round(hgt * dpr);
    if (follow) { const box = followed(); if (box) { if (first) Object.assign(cam, box); else goal = box; } }
    dirty = true; wake();
  });
  resize.observe(host);
  const theme = new MutationObserver(readColors);
  theme.observe(document.documentElement, { attributes: true, attributeFilter: ['data-theme', 'data-farbwelt', 'data-winter', 'data-kontrast', 'style', 'class'] });
  const scheme = window.matchMedia('(prefers-color-scheme: light)');
  scheme.addEventListener('change', readColors);
  readColors();

  return Object.assign(self, {
    setData, fit, zoomBy, canvas,
    select(id, { center = false } = {}) {
      const next = id !== null && index.has(id) ? index.get(id) : -1;
      if (next !== selected) { selected = next; lightUp(); }
      if (next >= 0 && center) { follow = [next, ...near[next]]; moveTo(followed()); } else if (follow !== true) follow = false;
      dirty = true; wake();
    },
    /** Search: only these stay bright (null = all). */
    highlight(ids) { marked = ids ? new Set(ids.map((id) => index.get(id)).filter((i) => i !== undefined)) : null; dirty = true; wake(); },
    showOnly(ids) { const list = ids.map((id) => index.get(id)).filter((i) => i !== undefined); if (list.length) { follow = false; const box = bounds(list); moveTo({ ...box, k: Math.min(box.k, 1.5) }); } },
    set(values, reheat = true) { Object.assign(set, values); if (reheat) { alpha = Math.max(alpha, 0.5); if (calm()) warmUp(); } dirty = true; wake(); },
    play(seconds = 12) {
      const steps = [...new Set(nodes.map((n) => n.ts).filter(Boolean))].sort((a, b) => a - b);
      if (steps.length < 2) return false;
      nodes.forEach((n) => { if (n.ts) n.pop = 0; });
      follow = true; playing = { steps, now: steps[0], start: performance.now(), length: calm() ? 1 : seconds * 1000 };
      alpha = 0.6; wake();
      return true;
    },
    stop() { if (playing) { playing = null; nodes.forEach((n) => { n.pop = 1; }); options.onFrame?.(0, 1); dirty = true; alpha = Math.max(alpha, 0.3); wake(); } },
    /** For the tests: where a node is on the screen, and whether the picture has come to rest. */
    where(id) { const n = nodes[index.get(id)]; if (!n) return null; const box = canvas.getBoundingClientRect(); const f = box.width / width; return { x: box.left + ((n.x - cam.x) * cam.k + width / 2) * f, y: box.top + ((n.y - cam.y) * cam.k + height / 2) * f, r: n.r * cam.k * f }; },
    state: () => ({ nodes: nodes.length, edges: edges.length, resting: !frame, zoom: cam.k, selected: nodes[selected]?.id || null }),
    destroy() { remember(); alive = false; endSnow(); cancelAnimationFrame(frame); clearTimeout(press); resize.disconnect(); theme.disconnect(); scheme.removeEventListener('change', readColors); graphs.delete(self); },
  });
}
