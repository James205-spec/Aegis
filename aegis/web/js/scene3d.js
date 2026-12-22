// Drehbares 3D-Standortmodell: dieselbe Rechnung wie aegis/osint/scene3d.py, nur im Browser auf einem Canvas.
// Es wird nichts nachgeladen – gezeichnet wird aus den Gebäudedaten der Recherche (OpenStreetMap). Liegt ein amtliches
// Luftbild vor (scene.ground), wird es perspektivisch als Boden unter die Gebäude gelegt; Straßenfotos (scene.pins)
// stehen als Kamerapunkte mit Blickrichtung darin.
// i18n: all texts from the catalog
import { h, icon, zoomK } from './ui.js';
import { lazy, locale, t } from './i18n.js';

const STYLES = {
  sensor: { bgTop: [4, 9, 22], bgBottom: [10, 22, 46], ground: [12, 26, 52], grid: [24, 48, 92], road: [38, 62, 108], rail: [70, 86, 120],
    water: [14, 62, 110], green: [14, 58, 56], wall: [40, 70, 122], roof: [62, 100, 164], edge: [120, 170, 255], hqWall: [236, 138, 28],
    hqRoof: [255, 188, 92], hqEdge: [255, 240, 205], text: [165, 198, 255], dim: [96, 128, 184], accent: [79, 209, 255], labelBg: [8, 16, 34], fog: 0.62 },
  plan: { bgTop: [244, 247, 252], bgBottom: [232, 237, 246], ground: [224, 231, 242], grid: [206, 216, 232], road: [255, 255, 255], rail: [150, 160, 178],
    water: [176, 210, 240], green: [200, 228, 196], wall: [176, 188, 210], roof: [214, 222, 236], edge: [120, 134, 160], hqWall: [30, 86, 200],
    hqRoof: [86, 138, 240], hqEdge: [14, 44, 120], text: [40, 54, 84], dim: [110, 124, 150], accent: [36, 99, 216], labelBg: [255, 255, 255], fog: 0.5 },
};
STYLES.luftbild = { ...STYLES.sensor, bgTop: [6, 10, 18], bgBottom: [18, 26, 38], ground: [60, 66, 58], wall: [150, 150, 150], roof: [170, 170, 170],
  edge: [30, 34, 40], hqWall: [240, 128, 24], hqRoof: [255, 176, 72], hqEdge: [255, 214, 150], text: [226, 234, 246], dim: [170, 182, 200],
  accent: [255, 186, 90], labelBg: [12, 16, 24], fog: 0.28 };
const PIN = [64, 196, 255];
const MESH = 16; // Unterteilung des Luftbilds: genügt, damit die Perspektive ohne Knicke wirkt
const LIGHT = [-0.45, -0.62];
const START = { azimuth: -34, elevation: 33, zoom: 1 };

const clamp = (value, low, high) => Math.max(low, Math.min(high, value));
// Rasterweite und Maßstab passend zum Umkreis: 210 m → 50 m (wie bisher), 10 km → 2 km
const STEPS = [50, 100, 200, 500, 1000, 2000, 5000, 10000, 20000];
const niceStep = (radius) => STEPS.find((v) => v >= radius / 4.2) || STEPS[STEPS.length - 1];
const metres = (m) => (m >= 1000 ? `${(m / 1000).toLocaleString(locale(), { maximumFractionDigits: 1 })} km` : `${Math.round(m)} m`);
const mix = (a, b, f) => { const k = clamp(f, 0, 1); return [0, 1, 2].map((i) => Math.round(a[i] + (b[i] - a[i]) * k)); };
const rgb = (c, alpha = 1) => (alpha === 1 ? `rgb(${c[0]},${c[1]},${c[2]})` : `rgba(${c[0]},${c[1]},${c[2]},${alpha})`);
const signedArea = (ring) => ring.reduce((sum, [x1, y1], i) => { const [x2, y2] = ring[(i + 1) % ring.length]; return sum + x1 * y2 - x2 * y1; }, 0) / 2;

function camera(target, radius, view, width, height) {
  const a = (view.azimuth * Math.PI) / 180; const e = (view.elevation * Math.PI) / 180;
  const dist = (radius * 4) / view.zoom;
  const pos = [target[0] + dist * Math.cos(e) * Math.sin(a), target[1] - dist * Math.cos(e) * Math.cos(a), target[2] + dist * Math.sin(e)];
  let f = [target[0] - pos[0], target[1] - pos[1], target[2] - pos[2]];
  const n = Math.hypot(...f);
  f = f.map((c) => c / n);
  const rn = Math.hypot(f[1], f[0]) || 1;
  const r = [f[1] / rn, -f[0] / rn, 0];
  const u = [r[1] * f[2] - r[2] * f[1], r[2] * f[0] - r[0] * f[2], r[0] * f[1] - r[1] * f[0]];
  const focal = width / 2 / Math.tan(((34 * Math.PI) / 180) / 2);
  const cx = width / 2; const cy = height * 0.55;
  const depth = (x, y, z = 0) => (x - pos[0]) * f[0] + (y - pos[1]) * f[1] + (z - pos[2]) * f[2];
  const project = (x, y, z = 0) => {
    const v = [x - pos[0], y - pos[1], z - pos[2]];
    const d = Math.max(1, v[0] * f[0] + v[1] * f[1] + v[2] * f[2]);
    return [cx + (focal * (v[0] * r[0] + v[1] * r[1])) / d, cy - (focal * (v[0] * u[0] + v[1] * u[1] + v[2] * u[2])) / d];
  };
  return { pos, dist, depth, project, scaleAt: (x, y, z = 0) => focal / Math.max(1, depth(x, y, z)) };
}

// Ein Dreieck des Bildes (u, v) auf ein Dreieck des Bildschirms (x, y) legen – affine Abbildung je Dreieck
function textureTriangle(ctx, img, p0, p1, p2, t0, t1, t2) {
  const [x0, y0] = p0; const [x1, y1] = p1; const [x2, y2] = p2;
  const [u0, v0] = t0; const [u1, v1] = t1; const [u2, v2] = t2;
  const den = u0 * (v2 - v1) - u1 * v2 + u2 * v1 + (u1 - u2) * v0;
  if (!den) return;
  const cx = (x0 + x1 + x2) / 3; const cy = (y0 + y1 + y2) / 3;
  const grow = (x, y) => { const dx = x - cx; const dy = y - cy; const d = Math.hypot(dx, dy) || 1; return [x + (dx / d) * 0.7, y + (dy / d) * 0.7]; };
  ctx.save();
  ctx.beginPath(); ctx.moveTo(...grow(x0, y0)); ctx.lineTo(...grow(x1, y1)); ctx.lineTo(...grow(x2, y2)); ctx.closePath(); ctx.clip();
  ctx.transform(
    -(v0 * (x2 - x1) - v1 * x2 + v2 * x1 + (v1 - v2) * x0) / den,
    (v1 * y2 + v0 * (y1 - y2) - v2 * y1 + (v2 - v1) * y0) / den,
    (u0 * (x2 - x1) - u1 * x2 + u2 * x1 + (u1 - u2) * x0) / den,
    -(u1 * y2 + u0 * (y1 - y2) - u2 * y1 + (u2 - u1) * y0) / den,
    (u0 * (v2 * x1 - v1 * x2) + v0 * (u1 * x2 - u2 * x1) + (u2 * v1 - u1 * v2) * x0) / den,
    (u0 * (v2 * y1 - v1 * y2) + v0 * (u1 * y2 - u2 * y1) + (u2 * v1 - u1 * v2) * y0) / den);
  ctx.drawImage(img, 0, 0);
  ctx.restore();
}

// Luftbild auf die Ebene in Höhe z legen; `box` (Meter) beschränkt auf einen Ausschnitt, z. B. ein Dach
function drapeImage(ctx, cam, img, half, z = 0, box = null) {
  const W = img.naturalWidth || img.width; const H = img.naturalHeight || img.height;
  const cell = (2 * half) / MESH;
  const first = (v) => clamp(Math.floor((v + half) / cell), 0, MESH - 1);
  const [i0, i1] = box ? [first(box[0]), first(box[2])] : [0, MESH - 1];
  const [j0, j1] = box ? [first(-box[3]), first(-box[1])] : [0, MESH - 1];
  for (let j = j0; j <= j1; j += 1) {
    for (let i = i0; i <= i1; i += 1) {
      const x0 = -half + i * cell; const x1 = x0 + cell; const y0 = half - j * cell; const y1 = y0 - cell;
      const u0 = (i / MESH) * W; const u1 = ((i + 1) / MESH) * W; const v0 = (j / MESH) * H; const v1 = ((j + 1) / MESH) * H;
      const a = cam.project(x0, y0, z); const b = cam.project(x1, y0, z); const c = cam.project(x1, y1, z); const d = cam.project(x0, y1, z);
      textureTriangle(ctx, img, a, b, c, [u0, v0], [u1, v0], [u1, v1]);
      textureTriangle(ctx, img, a, c, d, [u0, v0], [u1, v1], [u0, v1]);
    }
  }
}

// Mittlere Farbe des Luftbilds über jedem Grundriss – die Dächer sehen aus wie in Wirklichkeit
function roofColors(scene, img, half) {
  const size = 256;
  const canvas = document.createElement('canvas'); canvas.width = size; canvas.height = size;
  const ctx = canvas.getContext('2d', { willReadFrequently: true });
  ctx.drawImage(img, 0, 0, size, size);
  const data = ctx.getImageData(0, 0, size, size).data;
  const out = new Map();
  (scene.buildings || []).forEach((building, index) => {
    const ring = building.p;
    const cx = ring.reduce((s, p) => s + p[0], 0) / ring.length; const cy = ring.reduce((s, p) => s + p[1], 0) / ring.length;
    const u = Math.round(((cx + half) / (2 * half)) * (size - 1)); const v = Math.round(((half - cy) / (2 * half)) * (size - 1));
    const sum = [0, 0, 0]; let n = 0;
    for (let du = -1; du <= 1; du += 1) for (let dv = -1; dv <= 1; dv += 1) {
      const x = u + du; const y = v + dv;
      if (x < 0 || y < 0 || x >= size || y >= size) continue;
      const k = (y * size + x) * 4; sum[0] += data[k]; sum[1] += data[k + 1]; sum[2] += data[k + 2]; n += 1;
    }
    if (n) out.set(index, sum.map((c) => Math.min(255, Math.round((c / n) * 1.06))));
  });
  return out;
}

function faces(scene, cam, st, colors = null) {
  const radius = scene.radius || 200;
  const near = cam.dist - radius; const far = cam.dist + radius;
  const out = [];
  (scene.buildings || []).forEach((building, index) => {
    let ring = building.p;
    const cx = ring.reduce((s, p) => s + p[0], 0) / ring.length;
    const cy = ring.reduce((s, p) => s + p[1], 0) / ring.length;
    if (Math.hypot(cx, cy) > radius) return;
    if (signedArea(ring) < 0) ring = [...ring].reverse();
    const top = building.h; const base = building.b || 0; const hq = Boolean(building.hq);
    let wall = hq ? st.hqWall : st.wall; let roof = hq ? st.hqRoof : st.roof; const edge = hq ? st.hqEdge : st.edge;
    if (colors?.has(index) && !hq) { roof = colors.get(index); wall = mix(roof, [40, 40, 44], 0.25); }
    const fog = hq ? 0 : st.fog * clamp((cam.depth(cx, cy) - near) / (far - near), 0, 1);
    const key = cam.depth(cx, cy, 0);
    ring.forEach(([x1, y1], i) => {
      const [x2, y2] = ring[(i + 1) % ring.length];
      let nx = y2 - y1; let ny = x1 - x2;
      const length = Math.hypot(nx, ny);
      if (!length) return;
      nx /= length; ny /= length;
      const mx = (x1 + x2) / 2; const my = (y1 + y2) / 2;
      if (nx * (cam.pos[0] - mx) + ny * (cam.pos[1] - my) <= 0) return; // Rückseite
      const shade = 0.5 + 0.5 * Math.max(0, nx * LIGHT[0] + ny * LIGHT[1]);
      out.push({ key: key + cam.depth(mx, my, 0) * 1e-4, index,
        points: [cam.project(x1, y1, base), cam.project(x2, y2, base), cam.project(x2, y2, top), cam.project(x1, y1, top)],
        fill: mix(mix([0, 0, 0], wall, 0.45 + 0.55 * shade), st.bgBottom, fog), edge: mix(edge, st.bgBottom, fog + 0.35) });
    });
    out.push({ key: key - 1e-3, index, roof: true, hq, points: ring.map(([x, y]) => cam.project(x, y, top)), fill: mix(roof, st.bgBottom, fog), edge: mix(edge, st.bgBottom, fog + 0.15) });
  });
  return out.sort((a, b) => b.key - a.key);
}

function inside(point, polygon) {
  let hit = false;
  for (let i = 0, j = polygon.length - 1; i < polygon.length; j = i++) {
    const [xi, yi] = polygon[i]; const [xj, yj] = polygon[j];
    if ((yi > point[1]) !== (yj > point[1]) && point[0] < ((xj - xi) * (point[1] - yi)) / (yj - yi) + xi) hit = !hit;
  }
  return hit;
}

const KIND = lazy(() => ({ office: t('scene.buerogebaeude'), commercial: t('scene.geschaeftshaus'), industrial: t('scene.industriehalle'), warehouse: t('scene.lagerhalle'), retail: t('scene.laden'), apartments: t('scene.mehrfamilienhaus'),
  residential: t('scene.wohnhaus'), house: t('scene.wohnhaus'), detached: t('scene.einfamilienhaus'), garage: t('scene.garage'), shed: t('scene.schuppen'), yes: t('scene.gebaeude') }));

/** Returns the element with canvas and toolbar. `scene` is `result.sections.site`.
 *  `onPin(n)` reports a click on the camera point of a street photo. */
// insets: Platz in CSS-Pixeln, den darübergelegte Bedienelemente oben/unten brauchen (Beschriftung, Quellenangabe weichen aus)
// pinTip(pin): eigener Text für den Hinweis am Kamerapunkt (z. B. Verkehrskameras); groundLabel: Name des Bodens im Umschalter
export function siteViewer(scene, { title = '', fallback = '', onPin = null, hqLabel = t('scene.firmensitz'), insets = {}, pinTip = null, groundLabel = t('scene.luftbild'), startView = START } = {}) {
  const insetTop = insets.top ?? 112; const insetBottom = insets.bottom ?? 0;
  const canvas = h('canvas', { class: 'site-canvas', tabindex: 0, role: 'img',
    'aria-label': t('scene.3dModellDesStandorts', { v1: scene.address || '' }) });
  const tip = h('div', { class: 'site-tip', hidden: true });
  const view = { ...startView };
  const reduce = window.matchMedia?.('(prefers-reduced-motion: reduce)').matches;
  const ground = scene.ground?.image ? scene.ground : null;
  let groundImg = null; let colors = null;
  let style = ground ? 'luftbild' : 'sensor';
  let pinHits = [];
  let marked = 0;
  if (ground) {
    const img = new Image();
    img.onload = () => { groundImg = img; try { colors = roofColors(scene, img, ground.half); } catch { colors = null; } refresh(); };
    img.src = ground.image;
  }
  let spin = !reduce;
  let drawn = [];
  let frame = 0;
  let last = 0;
  const radius = scene.radius || 200;
  const step = niceStep(radius);
  const stick = Math.max(11, radius * 0.045);
  const hq = scene.hq || null;
  const target = hq ? [hq.x * 0.5, hq.y * 0.5, Math.min(hq.height * 0.3, 25)] : [0, 0, 0];

  function draw() {
    const box = canvas.getBoundingClientRect();
    if (!box.width) return;
    const dpr = Math.min(window.devicePixelRatio || 1, 2);
    const W = Math.round(box.width * dpr); const H = Math.round(box.height * dpr);
    if (canvas.width !== W || canvas.height !== H) { canvas.width = W; canvas.height = H; }
    const ctx = canvas.getContext('2d');
    const st = STYLES[style];
    const cam = camera(target, radius, view, W, H);
    const gradient = ctx.createLinearGradient(0, 0, 0, H);
    gradient.addColorStop(0, rgb(st.bgTop)); gradient.addColorStop(1, rgb(st.bgBottom));
    ctx.fillStyle = gradient; ctx.fillRect(0, 0, W, H);
    ctx.lineJoin = 'round'; ctx.lineCap = 'round';
    const path = (points, close = true) => { ctx.beginPath(); points.forEach(([x, y], i) => (i ? ctx.lineTo(x, y) : ctx.moveTo(x, y))); if (close) ctx.closePath(); };

    // Boden – auf den Umkreis beschnitten
    const disc = Array.from({ length: 96 }, (_, i) => cam.project(radius * Math.cos((i / 96) * 2 * Math.PI), radius * Math.sin((i / 96) * 2 * Math.PI)));
    const aerial = style === 'luftbild' && groundImg;
    ctx.save();
    path(disc); ctx.clip();
    ctx.fillStyle = rgb(st.ground); ctx.fillRect(0, 0, W, H);
    if (aerial) drapeImage(ctx, cam, groundImg, ground.half);
    else {
    (scene.areas || []).forEach((area) => { if (area.p.length >= 3) { path(area.p.map(([x, y]) => cam.project(x, y))); ctx.fillStyle = rgb(st[area.k] || st.green); ctx.fill(); } });
    ctx.strokeStyle = rgb(st.grid); ctx.lineWidth = dpr;
    for (let i = -Math.floor(radius / step); i <= Math.floor(radius / step); i += 1) {
      const reach = Math.sqrt(Math.max(0, radius * radius - (i * step) ** 2));
      path([cam.project(i * step, -reach), cam.project(i * step, reach)], false); ctx.stroke();
      path([cam.project(-reach, i * step), cam.project(reach, i * step)], false); ctx.stroke();
    }
    [...(scene.roads || [])].sort((a, b) => a.w - b.w).forEach((road) => {
      const mid = road.p[Math.floor(road.p.length / 2)];
      ctx.strokeStyle = rgb(road.water ? st.water : st.road);
      ctx.lineWidth = Math.max(dpr, road.w * cam.scaleAt(mid[0], mid[1]));
      path(road.p.map(([x, y]) => cam.project(x, y)), false); ctx.stroke();
    });
    ctx.strokeStyle = rgb(st.rail); ctx.lineWidth = 2 * dpr; ctx.setLineDash([8 * dpr, 5 * dpr]);
    (scene.rails || []).forEach((rail) => { path(rail.p.map(([x, y]) => cam.project(x, y)), false); ctx.stroke(); });
    ctx.setLineDash([]);
    }
    // Blickkegel der Straßenfotos liegen am Boden
    (scene.pins || []).forEach((pin) => {
      if (pin.angle === null || pin.angle === undefined) return;
      const a = (pin.angle * Math.PI) / 180;
      const cone = [cam.project(pin.x, pin.y)];
      for (let k = -30; k <= 30; k += 6) { const d = a + (k * Math.PI) / 180; cone.push(cam.project(pin.x + 34 * Math.sin(d), pin.y + 34 * Math.cos(d))); }
      path(cone); ctx.fillStyle = rgb(PIN, pin.n === marked ? 0.5 : 0.3); ctx.fill(); ctx.strokeStyle = rgb(PIN, 0.85); ctx.lineWidth = 1.5 * dpr; ctx.stroke();
    });
    ctx.restore();
    path(disc); ctx.strokeStyle = rgb(mix(st.accent, st.bgBottom, 0.45)); ctx.lineWidth = 2 * dpr; ctx.stroke();

    drawn = faces(scene, cam, st, aerial ? colors : null);
    ctx.lineWidth = dpr;
    drawn.forEach((face) => {
      if (aerial && face.roof && face.hq) { // das echte Dach des Firmensitzes aus dem Luftbild
        const b = scene.buildings[face.index];
        const xs = b.p.map((p) => p[0]); const ys = b.p.map((p) => p[1]);
        ctx.save(); path(face.points); ctx.clip();
        drapeImage(ctx, cam, groundImg, ground.half, b.h, [Math.min(...xs), Math.min(...ys), Math.max(...xs), Math.max(...ys)]);
        ctx.restore();
        path(face.points); ctx.strokeStyle = rgb(st.hqRoof); ctx.lineWidth = 3 * dpr; ctx.stroke(); ctx.lineWidth = dpr;
        return;
      }
      path(face.points); ctx.fillStyle = rgb(face.fill); ctx.fill();
      ctx.strokeStyle = rgb(aerial && face.hq ? st.hqRoof : face.edge); ctx.stroke();
    });
    pinHits = (scene.pins || []).map((pin) => {
      const foot = cam.project(pin.x, pin.y); const head = cam.project(pin.x, pin.y, stick);
      const r = (pin.n === marked ? 16 : 13) * dpr;
      ctx.strokeStyle = rgb(PIN); ctx.lineWidth = 2 * dpr; path([foot, head], false); ctx.stroke();
      ctx.beginPath(); ctx.arc(head[0], head[1], r, 0, 2 * Math.PI); ctx.fillStyle = rgb(pin.n === marked ? PIN : [10, 18, 30]); ctx.fill(); ctx.stroke();
      ctx.font = `650 ${(pin.n >= 100 ? 10 : 13) * dpr}px system-ui, -apple-system, "Segoe UI", sans-serif`; ctx.textAlign = 'center'; ctx.textBaseline = 'middle';
      ctx.fillStyle = rgb(pin.n === marked ? [10, 18, 30] : PIN); ctx.fillText(String(pin.n), head[0], head[1] + 0.5 * dpr);
      return { pin, x: head[0], y: head[1], r: r + 4 * dpr };
    });

    const font = (size, bold = false) => `${bold ? '650 ' : ''}${size * dpr}px system-ui, -apple-system, "Segoe UI", sans-serif`;
    if (hq) { // Markierung über dem Firmensitz
      const top = cam.project(hq.x, hq.y, hq.height);
      const tipY = Math.max(insetTop * dpr, top[1] - 86 * dpr); // unter der Bedienleiste
      ctx.strokeStyle = rgb(st.hqRoof); ctx.lineWidth = 2 * dpr; path([top, [top[0], tipY]], false); ctx.stroke();
      ctx.fillStyle = rgb(st.hqEdge); ctx.beginPath(); ctx.arc(top[0], top[1], 4.5 * dpr, 0, 2 * Math.PI); ctx.fill();
      const label = (title || scene.name || hqLabel).slice(0, 46);
      const line2 = t('scene.geschosseM', { v1: hq.kind_label || t('scene.gebaeude'), v2: hq.levels_known ? '' : '≈ ', levels: hq.levels, footprint: hq.footprint.toLocaleString(locale()) });
      ctx.font = font(13.5, true); const w1 = ctx.measureText(label).width;
      ctx.font = font(11); const w2 = ctx.measureText(line2).width;
      const w = Math.max(w1, w2) + 24 * dpr; const hgt = 46 * dpr;
      const x0 = clamp(top[0] - w / 2, 12 * dpr, W - w - 12 * dpr); const y0 = tipY - hgt;
      ctx.beginPath(); ctx.roundRect(x0, y0, w, hgt, 8 * dpr); ctx.fillStyle = rgb(st.labelBg, 0.94); ctx.fill(); ctx.strokeStyle = rgb(st.hqRoof); ctx.lineWidth = 1.5 * dpr; ctx.stroke();
      ctx.textBaseline = 'top'; ctx.textAlign = 'left';
      ctx.font = font(13.5, true); ctx.fillStyle = rgb(st.hqRoof); ctx.fillText(label, x0 + 12 * dpr, y0 + 7 * dpr);
      ctx.font = font(11); ctx.fillStyle = rgb(st.text); ctx.fillText(line2, x0 + 12 * dpr, y0 + 26 * dpr);
    }
    const north = cam.project(0, radius * 1.09); const inner = cam.project(0, radius * 0.97);
    ctx.strokeStyle = rgb(st.accent); ctx.lineWidth = 2 * dpr; path([inner, north], false); ctx.stroke();
    ctx.font = font(12, true); ctx.fillStyle = rgb(st.accent); ctx.textAlign = 'center'; ctx.textBaseline = 'middle'; ctx.fillText('N', north[0], north[1] - 9 * dpr);
    // Maßstab und Quellenangabe
    const m = 14 * dpr; const mb = m + insetBottom * dpr; // unten: über dem, was darübergelegt ist
    const bar = step * cam.scaleAt(target[0], target[1], 0);
    ctx.strokeStyle = rgb(st.text); ctx.lineWidth = 2 * dpr;
    path([[W - m - bar, H - mb - 22 * dpr], [W - m, H - mb - 22 * dpr]], false); ctx.stroke();
    ctx.font = font(10.5); ctx.fillStyle = rgb(st.text); ctx.textAlign = 'center'; ctx.fillText(metres(step), W - m - bar / 2, H - mb - 33 * dpr);
    ctx.textAlign = 'right'; ctx.textBaseline = 'bottom'; ctx.fillStyle = rgb(st.dim);
    // Quellenangabe – auf schmalen Bildschirmen in Kurzform, damit sie ganz zu lesen ist
    const onMap = ground?.kind === 'karte';
    let creditText = aerial && onMap ? (ground.credit || t('scene.openstreetmapMitwirkende'))
      : aerial ? t('scene.gebaeudeLuftbild', { v1: scene.attribution || t('scene.openstreetmapMitwirkendeODbL'), v2: ground.credit || '' }) : (scene.attribution || t('scene.openstreetmapMitwirkendeODbL'));
    if (aerial && !onMap && ctx.measureText(creditText).width > W - 2 * m) creditText = t('scene.osmLuftbild', { v1: ground.credit || '' });
    if (ctx.measureText(creditText).width > W - 2 * m) ctx.font = font(9);
    ctx.fillText(creditText, W - m, H - mb);
    const credit = ctx.measureText(creditText).width;
    ctx.textAlign = 'left';
    const lat = scene.lat || 0; const lon = scene.lon || 0;
    const where = t('scene.umkreis', { abs: Math.abs(lat).toFixed(5), v2: lat >= 0 ? 'N' : 'S', abs3: Math.abs(lon).toFixed(5), v4: lon >= 0 ? t('scene.ost') : 'W', metres: metres(radius) });
    // Koordinaten links unten – ist die Quellenangabe zu lang, eine Zeile darüber
    if (W / dpr >= 620) ctx.fillText(where, m, ctx.measureText(where).width + credit + 24 * dpr > W - 2 * m ? H - mb - 16 * dpr : H - mb);
  }

  let drawnAt = 0;
  let force = true;
  function tick(now) {
    frame = 0;
    if (!canvas.isConnected) return;
    // Beim Drehen von selbst höchstens 30 Bilder je Sekunde (im Hintergrund 8) – sieht gleich aus, kostet ein Viertel
    const gap = 1000 / (document.hasFocus() ? 30 : 8) - 2;
    if (force || !spin || now - drawnAt >= gap) {
      force = false;
      drawnAt = now;
      if (spin) { view.azimuth += Math.min(64, now - (last || now)) * 0.006; last = now; }
      draw();
    }
    if (spin && document.visibilityState !== 'hidden') frame = requestAnimationFrame(tick);
  }
  const refresh = () => { force = true; if (!frame) frame = requestAnimationFrame(tick); };
  document.addEventListener('visibilitychange', () => { if (spin && canvas.isConnected && document.visibilityState === 'visible') refresh(); });
  const halt = () => { spin = false; last = 0; spinButton.setAttribute('aria-pressed', 'false'); spinButton.classList.remove('active'); };

  // Bedienung: ziehen dreht, Rad und Tasten zoomen
  let drag = null;
  canvas.addEventListener('pointerdown', (event) => { drag = { x: event.clientX, y: event.clientY, startX: event.clientX, startY: event.clientY }; canvas.setPointerCapture(event.pointerId); halt(); tip.hidden = true; });
  canvas.addEventListener('pointermove', (event) => {
    if (drag) {
      view.azimuth -= (event.clientX - drag.x) * 0.4;
      view.elevation = clamp(view.elevation + (event.clientY - drag.y) * 0.3, 12, 82);
      drag = { x: event.clientX, y: event.clientY };
      refresh();
      return;
    }
    const box = canvas.getBoundingClientRect();
    const k = canvas.width / box.width;
    const point = [(event.clientX - box.left) * k, (event.clientY - box.top) * k];
    const pinHit = pinHits.find((p) => Math.hypot(p.x - point[0], p.y - point[1]) <= p.r);
    canvas.style.cursor = pinHit && onPin ? 'pointer' : '';
    if (pinHit) {
      const p = pinHit.pin;
      tip.textContent = pinTip ? pinTip(p) : t('scene.strassenfoto', { n: p.n, v2: p.captured ? p.captured.split('-').reverse().join('.') : t('scene.datumUnbekannt'), provider: p.provider, v4: p.facing ? t('scene.blickAufsGebaeude') : '' });
      tip.style.left = `${(event.clientX - box.left) / zoomK() + 12}px`; tip.style.top = `${(event.clientY - box.top) / zoomK() + 12}px`;
      tip.hidden = false;
      return;
    }
    let hit = null;
    for (let i = drawn.length - 1; i >= 0; i -= 1) if (inside(point, drawn[i].points)) { hit = scene.buildings[drawn[i].index]; break; }
    if (!hit) { tip.hidden = true; return; }
    tip.textContent = t('scene.mHoch', { v1: hit.hq ? `${hqLabel} · ` : '', v2: hit.n ? `${hit.n} · ` : '', v3: KIND[hit.k] || t('scene.gebaeude'), v4: Math.round(hit.h - (hit.b || 0)) });
    tip.style.left = `${(event.clientX - box.left) / zoomK() + 12}px`; tip.style.top = `${(event.clientY - box.top) / zoomK() + 12}px`;
    tip.hidden = false;
  });
  const release = (event) => {
    const moved = drag ? Math.hypot(event.clientX - drag.startX, event.clientY - drag.startY) : 99;
    drag = null;
    if (moved > 4 || !onPin) return;
    const box = canvas.getBoundingClientRect(); const k = canvas.width / box.width;
    const point = [(event.clientX - box.left) * k, (event.clientY - box.top) * k];
    const pinHit = pinHits.find((p) => Math.hypot(p.x - point[0], p.y - point[1]) <= p.r);
    if (pinHit) onPin(pinHit.pin.n);
  };
  canvas.addEventListener('pointerup', release); canvas.addEventListener('pointercancel', release);
  canvas.addEventListener('pointerleave', () => { tip.hidden = true; });
  canvas.addEventListener('wheel', (event) => { event.preventDefault(); halt(); view.zoom = clamp(view.zoom * (event.deltaY < 0 ? 1.1 : 0.9), 0.6, 3.2); refresh(); }, { passive: false });
  canvas.addEventListener('keydown', (event) => {
    const moves = { ArrowLeft: () => { view.azimuth += 8; }, ArrowRight: () => { view.azimuth -= 8; }, ArrowUp: () => { view.elevation = clamp(view.elevation + 5, 12, 82); },
      ArrowDown: () => { view.elevation = clamp(view.elevation - 5, 12, 82); }, '+': () => { view.zoom = clamp(view.zoom * 1.15, 0.6, 3.2); }, '-': () => { view.zoom = clamp(view.zoom / 1.15, 0.6, 3.2); } };
    if (!moves[event.key]) return;
    event.preventDefault(); halt(); moves[event.key](); refresh();
  });

  const spinButton = h('button', { type: 'button', class: `icon-btn${spin ? ' active' : ''}`, title: t('scene.automatischDrehen'), 'aria-pressed': String(spin),
    onClick: () => { spin = !spin; last = 0; spinButton.setAttribute('aria-pressed', String(spin)); spinButton.classList.toggle('active', spin); refresh(); } }, icon('refresh', 15));
  const styleList = [...(ground ? [['luftbild', groundLabel]] : []), ['sensor', t('scene.nacht')], ['plan', t('scene.plan')]];
  const setStyle = (id) => { style = id; styleButtons.forEach((b, i) => { const on = styleList[i][0] === id; b.classList.toggle('active', on); b.setAttribute('aria-pressed', String(on)); }); wrap.dataset.style = id; refresh(); };
  const styleButtons = styleList.map(([id, label]) => h('button', { type: 'button', class: id === style ? 'active' : '', 'aria-pressed': String(id === style), onClick: () => setStyle(id) }, label));
  const zoomBy = (factor) => () => { halt(); view.zoom = clamp(view.zoom * factor, 0.6, 3.2); refresh(); };
  const wrap = h('div', { class: 'site-view', 'data-style': style },
    canvas, tip,
    h('div', { class: 'site-tools' },
      h('div', { class: 'segmented', role: 'group', 'aria-label': t('scene.darstellung') }, styleButtons),
      h('div', { class: 'site-buttons' },
        h('button', { type: 'button', class: 'icon-btn', title: t('scene.vergroessern'), onClick: zoomBy(1.25) }, icon('plus', 15)),
        h('button', { type: 'button', class: 'icon-btn', title: t('scene.verkleinern'), onClick: zoomBy(0.8) }, h('span', { class: 'minus', 'aria-hidden': 'true' }, '−')),
        spinButton,
        h('button', { type: 'button', class: 'icon-btn', title: t('scene.ansichtZuruecksetzen'), onClick: () => { halt(); Object.assign(view, startView); refresh(); } }, icon('retry', 15)),
        fallback ? h('a', { class: 'icon-btn', href: `${fallback}?style=${style}`, title: t('scene.alsBildSpeichern'), download: 'Standortmodell.png',
          onClick: (event) => { event.currentTarget.href = `${fallback}?style=${style}`; } }, icon('download', 15)) : null)));
  new ResizeObserver(refresh).observe(canvas);
  requestAnimationFrame(refresh);
  wrap.redraw = draw; // für Tests und Screenshots: Standbild
  wrap.setView = (next) => { halt(); Object.assign(view, next); draw(); };
  wrap.ready = () => (ground ? Boolean(groundImg) : true);
  // Kamerapunkt hervorheben, ohne den Blick zu ändern (z. B. beim Zeigen auf eine Zeile der Liste)
  wrap.markPin = (n) => { if (marked === n) return; marked = n; refresh(); };
  // Blick in die Richtung des Straßenfotos: die Kamera kreist so, dass sie wie der Fotograf aufs Gebäude schaut
  wrap.focusPin = (n) => {
    const pin = (scene.pins || []).find((p) => p.n === n);
    if (!pin) return;
    marked = n;
    const toward = Math.atan2(target[0] - pin.x, target[1] - pin.y) * (180 / Math.PI);
    const bearing = pin.angle ?? toward;
    halt(); Object.assign(view, { azimuth: -bearing, elevation: 30, zoom: 1.7 }); refresh();
  };
  return wrap;
}
