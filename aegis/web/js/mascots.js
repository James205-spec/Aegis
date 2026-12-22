// i18n: all texts from the catalog
import { lazy, t } from './i18n.js';
// Maskottchen für KI-Mitarbeiter (0.82.0): Agenten als weiche, runde Figuren mit Gesicht, die man sofort mag und denen
// man ansieht, was sie gerade tun. Eigene Figuren: Wolke, Tropfen, Funke, Kiesel, Qualle,
// Geist, Würfel, Mond, Planet – glänzend wie Kunststoff, mit Zubehör zur Rolle.
//
// Tempo (siehe docs/ui-performance.md): Das Schweben bewegt das ganze <svg> (eine Ebene, die der Grafikchip
// verschiebt), nicht seinen Inhalt. Im SVG wechseln nur Blinzeln und Blick in Stufen (steps(1): zwei Bilder je Zyklus).
// „Denkt nach“-Punkte und „Zzz“ sind HTML mit opacity. Ohne Fokus hält html.ruhig alles an, „Bewegung reduzieren“ auch.

const NS = 'http://www.w3.org/2000/svg';

export const MASCOTS = lazy(() => ({
  wolke: { label: t('mascots.wolke'), hint: t('mascots.weichUndNeugierigMit'), background: 'ozean' },
  tropfen: { label: t('mascots.tropfen'), hint: t('mascots.aufmerksamMitHeadset'), background: 'minze' },
  funke: { label: t('mascots.funke'), hint: t('mascots.schnellBegeistertSpruehtFunken'), background: 'neon' },
  kiesel: { label: t('mascots.kiesel'), hint: t('mascots.ruhigerTueftlerBrilleUnd'), background: 'terminal' },
  qualle: { label: t('mascots.qualle'), hint: t('mascots.schwebtDurchZahlenMit'), background: 'violett' },
  geist: { label: t('mascots.geist'), hint: t('mascots.unsichtbarUnterwegsKapuzeUnd'), background: 'matrix' },
  wuerfel: { label: t('mascots.wuerfel'), hint: t('mascots.standfestMitSchild'), background: 'nacht' },
  mond: { label: t('mascots.mond'), hint: t('mascots.nachdenklichMitFeder'), background: 'sonne' },
  planet: { label: t('mascots.planet'), hint: t('mascots.behaeltDenUeberblickMit'), background: 'koralle' },
}));

// Körperfarben je Hintergrund: hell (Glanz), Grundton, tief (Schatten)
export const MASCOT_COLORS = {
  ozean: ['#b7e6ff', '#4aa8ff', '#2a5fe0'], violett: ['#d8c9ff', '#8f69ff', '#5b3fd6'], minze: ['#bff5dd', '#3ccf96', '#119a8f'],
  sonne: ['#fff0b8', '#f6b73c', '#e0731f'], nacht: ['#b8c7ee', '#5c78c2', '#2b3f7a'], koralle: ['#ffd2ca', '#ff8a7a', '#e0566a'],
  wald: ['#b5ebc8', '#3fae70', '#1f6e46'], eis: ['#ffffff', '#cfe8ff', '#86a9f5'], matrix: ['#c8ffdd', '#38e07f', '#0f8f4a'],
  terminal: ['#ddd2ff', '#7c5cff', '#4630b8'], neon: ['#ffd3f5', '#ff4fd8', '#b0179a'], glut: ['#ffd0b5', '#ff6a3d', '#c2321a'],
};

// Ältere Avatare im Maskottchen-Look: Charakter → Maskottchen, Baukasten-Figur nach Accessoire
const FROM_CHARACTER = { hacker: 'geist', coder: 'kiesel', analystin: 'qualle', assistenz: 'tropfen', scout: 'funke', redaktion: 'mond', waechter: 'wuerfel', strategin: 'planet' };
const FROM_ACCESSORY = { lupe: 'wolke', headset: 'tropfen', kopfhoerer: 'funke', brille: 'kiesel', rundbrille: 'qualle', stift: 'mond', ohrring: 'planet' };

/** Welches Maskottchen zeigt ein Avatar im Maskottchen-Look? (Eigene Bilder bleiben Bilder.) */
export function mascotFor(avatar = {}) {
  if (avatar.mascot && MASCOTS[avatar.mascot]) return { mascot: avatar.mascot, background: avatar.background || MASCOTS[avatar.mascot].background, badge: avatar.badge || '' };
  if (avatar.image) return null;
  const mascot = FROM_CHARACTER[avatar.character] || FROM_ACCESSORY[avatar.accessory] || 'wolke';
  return { mascot, background: avatar.background || MASCOTS[mascot].background, badge: avatar.badge || '' };
}

function el(tag, attrs = {}, ...children) {
  const node = document.createElementNS(NS, tag);
  for (const [key, value] of Object.entries(attrs)) if (value !== null && value !== undefined) node.setAttribute(key, value);
  for (const child of children.flat()) if (child) node.append(child);
  return node;
}

const INK = '#1b2133';

// Körperform je Maskottchen (alles im Raster 120 × 120, Mitte etwa 60/62)
const BODY = {
  wolke: 'M34 88c-11 0-19-8-19-18 0-9 7-17 16-18 1-14 12-24 26-24 10 0 19 6 23 15 2-1 5-1 7-1 12 0 22 10 22 22 0 13-10 24-23 24Z',
  tropfen: 'M60 16C66 26 92 48 92 72a32 32 0 0 1-64 0c0-24 26-46 32-56Z',
  kiesel: 'M60 26c22 0 34 16 34 36 0 20-14 32-34 32S26 82 26 62c0-20 12-36 34-36Z',
  qualle: 'M24 66c0-24 16-40 36-40s36 16 36 40c0 6-4 8-9 8H33c-5 0-9-2-9-8Z',
  geist: 'M28 62c0-22 14-38 32-38s32 16 32 38v32c-4 4-8 4-11 0-3 4-8 4-11 0-3 4-7 4-10 0-3 4-8 4-11 0-3 4-8 4-11 0Z',
  wuerfel: 'M42 28h36c8 0 14 6 14 14v36c0 8-6 14-14 14H42c-8 0-14-6-14-14V42c0-8 6-14 14-14Z',
  mond: 'M60 26a34 34 0 1 1 0 68 34 34 0 0 1 0-68Z',
  planet: 'M60 30a31 31 0 1 1 0 62 31 31 0 0 1 0-62Z',
  funke: 'M60 20c4 0 6 3 7 7l4 16 16 4c4 1 7 3 7 7s-3 6-7 7l-16 4-4 16c-1 4-3 7-7 7s-6-3-7-7l-4-16-16-4c-4-1-7-3-7-7s3-6 7-7l16-4 4-16c1-4 3-7 7-7Z',
};
// Wo das Gesicht sitzt (Mitte der Augen) und wie weit die Augen auseinander stehen
const FACE = {
  wolke: [62, 62, 11], tropfen: [60, 70, 11], kiesel: [60, 60, 12], qualle: [60, 52, 12], geist: [60, 56, 11],
  wuerfel: [60, 58, 12], mond: [60, 58, 12], planet: [60, 60, 11], funke: [60, 58, 8],
};

function face(kind) {
  const [cx, cy, gap] = FACE[kind];
  const small = kind === 'funke';
  const rx = small ? 3 : 3.8;
  const ry = small ? 4 : 5;
  const eye = (x) => el('g', {}, el('ellipse', { cx: x, cy, rx, ry, fill: INK }),
    el('circle', { cx: x + 1.3, cy: cy - 1.8, r: small ? 1 : 1.35, fill: '#fff' }));
  const closed = (x) => el('path', { d: `M${x - rx - .5} ${cy + .5}q${rx + .5} ${ry - 1} ${(rx + .5) * 2} 0`, stroke: INK, 'stroke-width': 2.2, fill: 'none', 'stroke-linecap': 'round' });
  const my = cy + (small ? 8 : 10);
  return el('g', { class: 'mz-face' },
    el('ellipse', { cx: cx - gap - 6, cy: my - 2, rx: 5, ry: 3.2, fill: '#ff6f91', opacity: 0.32 }),
    el('ellipse', { cx: cx + gap + 6, cy: my - 2, rx: 5, ry: 3.2, fill: '#ff6f91', opacity: 0.32 }),
    // Augen: offen (blinzeln und schauen umher) oder geschlossen (wartet, schläft)
    el('g', { class: 'mz-eyes' }, el('g', { class: 'mz-look' }, eye(cx - gap), eye(cx + gap))),
    el('g', { class: 'mz-closed' }, closed(cx - gap), closed(cx + gap)),
    el('path', { class: 'mz-smile', d: `M${cx - 5} ${my}q5 5 10 0`, stroke: INK, 'stroke-width': 2.2, fill: 'none', 'stroke-linecap': 'round' }),
    el('ellipse', { class: 'mz-o', cx, cy: my + 1, rx: 2.6, ry: 2.2, fill: INK }));
}

// Zubehör zur Rolle: vor dem Körper (front) oder dahinter (back)
function extras(kind, [light, base, deep], id) {
  const back = [];
  const front = [];
  if (kind === 'wolke') {
    front.push(el('g', { transform: 'rotate(-28 92 92)' }, el('rect', { x: 89, y: 96, width: 6, height: 17, rx: 3, fill: '#6b4430' }),
      el('circle', { cx: 92, cy: 90, r: 10, fill: 'rgba(210,236,255,.55)', stroke: '#2b3245', 'stroke-width': 3.4 }),
      el('path', { d: 'M86 86q3-4 8-3', stroke: '#fff', 'stroke-width': 2, fill: 'none', 'stroke-linecap': 'round', opacity: 0.8 })));
  } else if (kind === 'tropfen') {
    front.push(el('path', { d: 'M31 68c0-20 13-31 29-31s29 11 29 31', fill: 'none', stroke: '#2b3245', 'stroke-width': 3.6, 'stroke-linecap': 'round' }),
      el('rect', { x: 25, y: 62, width: 10, height: 16, rx: 5, fill: '#2b3245' }), el('rect', { x: 85, y: 62, width: 10, height: 16, rx: 5, fill: '#2b3245' }),
      el('path', { d: 'M30 77c2 11 10 15 19 15', fill: 'none', stroke: '#2b3245', 'stroke-width': 2.6, 'stroke-linecap': 'round' }),
      el('circle', { cx: 50, cy: 92, r: 3.4, fill: '#6db3ff', class: 'mz-glow' }));
  } else if (kind === 'funke') {
    const spark = (x, y, s) => el('path', { d: `M${x} ${y - s}q1 ${s - 1} ${s} ${s}q${-s + 1} 1 ${-s} ${s}q-1 ${-s + 1} ${-s} ${-s}q${s - 1} -1 ${s} ${-s}Z`, fill: light, class: 'mz-spark' });
    back.push(spark(22, 30, 6), spark(98, 26, 5), spark(100, 96, 6), spark(18, 92, 4));
  } else if (kind === 'kiesel') {
    front.push(el('g', {}, el('rect', { x: 41, y: 53, width: 15, height: 12, rx: 4, fill: 'rgba(255,255,255,.22)', stroke: INK, 'stroke-width': 2.2 }),
      el('rect', { x: 64, y: 53, width: 15, height: 12, rx: 4, fill: 'rgba(255,255,255,.22)', stroke: INK, 'stroke-width': 2.2 }),
      el('path', { d: 'M56 58h8', stroke: INK, 'stroke-width': 2.2 })),
    el('g', {}, el('path', { d: 'M36 96h48l-5-15H41Z', fill: '#d9deea' }), el('rect', { x: 32, y: 95, width: 56, height: 5, rx: 2.5, fill: '#aab3c8' }),
      el('rect', { x: 46, y: 85, width: 12, height: 2.2, rx: 1.1, fill: '#7c5cff', class: 'mz-code' }),
      el('rect', { x: 60, y: 85, width: 9, height: 2.2, rx: 1.1, fill: '#4ad7ff', class: 'mz-code' }),
      el('rect', { x: 49, y: 89, width: 16, height: 2.2, rx: 1.1, fill: '#ff6bcb', class: 'mz-code' })));
  } else if (kind === 'qualle') {
    back.push(...[36, 50, 64, 78].map((x, i) => el('path', { d: `M${x + 3} 72q${i % 2 ? 5 : -5} 9 0 17t${i % 2 ? -4 : 4} 15`, stroke: base, 'stroke-width': 5.5, fill: 'none', 'stroke-linecap': 'round', opacity: 0.85 })));
    front.push(el('g', { transform: 'translate(88 24)' }, el('rect', { x: 0, y: 0, width: 22, height: 18, rx: 4, fill: 'rgba(120,220,255,.18)', stroke: 'rgba(160,230,255,.7)', 'stroke-width': 1.2 }),
      el('rect', { x: 4, y: 9, width: 3, height: 6, rx: 1, fill: '#7fe3ff' }), el('rect', { x: 9.5, y: 5, width: 3, height: 10, rx: 1, fill: '#7fe3ff' }),
      el('rect', { x: 15, y: 7, width: 3, height: 8, rx: 1, fill: '#7fe3ff' })));
  } else if (kind === 'geist') {
    front.push(el('path', { d: 'M30 60c0-22 13-36 30-36s30 14 30 36c-6-12-17-19-30-19S36 48 30 60Z', fill: deep, opacity: 0.9 }),
      el('path', { d: 'M44 47h32', stroke: '#7dffb0', 'stroke-width': 2, 'stroke-linecap': 'round', opacity: 0.85, class: 'mz-glow' }));
  } else if (kind === 'wuerfel') {
    front.push(el('path', { d: 'M42 28h36c8 0 14 6 14 14v4H28v-4c0-8 6-14 14-14Z', fill: '#fff', opacity: 0.16 }),
      el('g', { transform: 'translate(78 72)' }, el('path', { d: 'M12 0l12 4v9c0 8-5 14-12 17C5 27 0 21 0 13V4Z', fill: '#e8edf8', stroke: '#2b3245', 'stroke-width': 2 }),
        el('path', { d: 'M6 13l4 4 8-9', stroke: '#2a9d6a', 'stroke-width': 2.6, fill: 'none', 'stroke-linecap': 'round', 'stroke-linejoin': 'round' })));
  } else if (kind === 'mond') {
    front.push(el('circle', { cx: 78, cy: 42, r: 4, fill: deep, opacity: 0.25 }), el('circle', { cx: 42, cy: 82, r: 5, fill: deep, opacity: 0.2 }),
      el('circle', { cx: 84, cy: 74, r: 3, fill: deep, opacity: 0.2 }));
    back.push(el('g', { transform: 'rotate(28 96 34)' }, el('path', { d: 'M96 10c8 6 9 20 2 32l-3 6-2-6c-5-12-4-26 3-32Z', fill: '#fff', opacity: 0.92 }),
      el('path', { d: 'M96 14v34', stroke: '#c9d2e6', 'stroke-width': 1.4 })));
  } else if (kind === 'planet') {
    back.push(el('ellipse', { cx: 60, cy: 64, rx: 50, ry: 13, fill: 'none', stroke: light, 'stroke-width': 5, opacity: 0.85, transform: 'rotate(-14 60 64)' }));
    front.push(el('path', { d: 'M12 74c6 8 34 10 60 3s40-18 37-27', fill: 'none', stroke: light, 'stroke-width': 5, 'stroke-linecap': 'round', opacity: 0.95, transform: 'rotate(-4 60 64)' }));
  }
  return { back, front };
}

/** Das SVG des Maskottchens (ohne Rahmen). */
let uid = 0;
export function mascotSvg(data = {}) {
  const kind = MASCOTS[data.mascot] ? data.mascot : 'wolke';
  const colors = MASCOT_COLORS[data.background] || MASCOT_COLORS[MASCOTS[kind].background];
  const [light, base, deep] = colors;
  const id = `mz${++uid}`;
  const { back, front } = extras(kind, colors, id);
  const body = el('path', { d: BODY[kind], fill: `url(#${id}b)` });
  if (kind === 'funke') { body.setAttribute('stroke', base); body.setAttribute('stroke-width', 3); body.setAttribute('stroke-linejoin', 'round'); }
  return el('svg', { viewBox: '0 0 120 120', class: `mz mz-${kind}`, 'aria-hidden': 'true', overflow: 'visible' },
    el('defs', {},
      el('radialGradient', { id: `${id}b`, cx: 0.36, cy: 0.3, r: 0.78 },
        el('stop', { offset: 0, 'stop-color': light }), el('stop', { offset: 0.5, 'stop-color': base }), el('stop', { offset: 1, 'stop-color': deep })),
      el('linearGradient', { id: `${id}g`, x1: 0, y1: 0, x2: 0, y2: 1 },
        el('stop', { offset: 0, 'stop-color': '#fff', 'stop-opacity': 0.75 }), el('stop', { offset: 1, 'stop-color': '#fff', 'stop-opacity': 0 })),
      el('clipPath', { id: `${id}c` }, el('path', { d: BODY[kind] }))),
    back,
    body,
    // Glanz oben links und Schatten unten: wirkt wie weicher, glänzender Kunststoff
    el('g', { 'clip-path': `url(#${id}c)` },
      el('ellipse', { cx: 60, cy: 104, rx: 46, ry: 18, fill: deep, opacity: 0.35 }),
      el('ellipse', { cx: 46, cy: 38, rx: 18, ry: 10, fill: `url(#${id}g)`, transform: 'rotate(-24 46 38)' })),
    face(kind),
    front);
}
