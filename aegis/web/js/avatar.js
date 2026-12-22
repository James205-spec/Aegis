// Avatare der KI-Mitarbeiter: eine gezeichnete Figur (SVG) aus Frisur, Haut, Ausdruck, Accessoire, Hintergrund
// und Abzeichen – oder ein eigenes Bild. Dieselben Bausteine und Farben prüft aegis/team/avatars.py.
// i18n: all texts from the catalog
import { h, icon } from './ui.js';
import { CHARACTERS, characterParts } from './avatar-chars.js';
import { MASCOTS, mascotFor, mascotSvg } from './mascots.js';
import { lazy, t } from './i18n.js';

export { CHARACTERS, MASCOTS };

// Darstellung des Teams (0.82.0): „maskottchen“ (Standard) zeigt jeden Mitarbeiter als Maskottchen – auch ältere
// Figuren und Charaktere, passend zu ihrer Rolle –, „figuren“ zeigt den gespeicherten Avatar. Eigene Bilder bleiben.
const LOOK_KEY = 'aegis.team.look';
export function teamLook() {
  try { return localStorage.getItem(LOOK_KEY) === 'figuren' ? 'figuren' : 'maskottchen'; } catch { return 'maskottchen'; }
}
export function setTeamLook(look) {
  try { localStorage.setItem(LOOK_KEY, look === 'figuren' ? 'figuren' : 'maskottchen'); } catch { /* privater Modus */ }
  window.dispatchEvent(new CustomEvent('aegis:team-look'));
}

export const BACKGROUNDS = {
  ozean: ['#63c8ff', '#3d68f0'], violett: ['#8f69ff', '#d55181'], minze: ['#3ccf96', '#12b8c9'],
  sonne: ['#f2c14e', '#d95926'], nacht: ['#24324f', '#3987e5'], koralle: ['#ff8a7a', '#8f69ff'],
  wald: ['#199e70', '#3b6e3a'], eis: ['#cfe8ff', '#7fa8ff'],
  matrix: ['#03140b', '#19e36b'], terminal: ['#0b1020', '#7c5cff'], neon: ['#12001f', '#ff2bd6'], glut: ['#1a0505', '#ff4d2e'],
};
export const LABELS = lazy(() => ({
  hair: { kurz: t('avatar.kurz'), seite: t('avatar.seitenscheitel'), bob: t('avatar.bob'), lang: 'Lang', dutt: t('avatar.dutt'), locken: t('avatar.locken'), zopf: t('avatar.zopf'), glatze: t('avatar.glatze') },
  accessory: { keins: t('avatar.nichts'), brille: t('avatar.brille'), rundbrille: t('avatar.rundeBrille'), headset: t('avatar.headset'), kopfhoerer: t('avatar.kopfhoerer'), lupe: t('avatar.lupe'), stift: t('avatar.stift'), ohrring: t('avatar.ohrring') },
  expression: { freundlich: t('avatar.freundlich'), laecheln: t('avatar.strahlend'), fokussiert: t('avatar.fokussiert'), ernst: t('avatar.ernst'), zwinkern: t('avatar.zwinkernd') },
  background: { ozean: t('avatar.ozean'), violett: t('avatar.violett'), minze: t('avatar.minze'), sonne: t('avatar.sonne'), nacht: t('avatar.nacht'), koralle: t('avatar.koralle'), wald: t('avatar.wald'), eis: t('avatar.eis'), matrix: t('avatar.matrix'), terminal: t('avatar.terminal'), neon: t('avatar.neon'), glut: t('avatar.glut') },
}));

const NS = 'http://www.w3.org/2000/svg';
let uid = 0;

function el(tag, attrs = {}, ...children) {
  const node = document.createElementNS(NS, tag);
  for (const [key, value] of Object.entries(attrs)) if (value !== null && value !== undefined) node.setAttribute(key, value);
  for (const child of children.flat()) if (child) node.append(child);
  return node;
}

function shade(hex, amount) {
  const n = parseInt((hex || '#888888').slice(1), 16);
  const f = (v) => Math.max(0, Math.min(255, Math.round(v + amount * 255)));
  return `#${[f(n >> 16), f((n >> 8) & 255), f(n & 255)].map((v) => v.toString(16).padStart(2, '0')).join('')}`;
}

// Hinterkopf-Haare (hinter dem Gesicht) und Pony/Oberkopf (davor)
function hairBack(style, color) {
  const fill = { fill: color };
  if (style === 'bob') return el('path', { d: 'M33 54C31 27 46 18 60 18s29 9 27 36l1 20c-5 5-11 4-14-1H46c-3 5-9 6-14 1Z', ...fill });
  if (style === 'lang') return el('path', { d: 'M32 54C30 25 46 16 60 16s30 9 28 38l3 40c-8 6-15 3-17-6H46c-2 9-9 12-17 6Z', ...fill });
  if (style === 'zopf') return el('g', {}, el('path', { d: 'M34 52C33 27 47 19 60 19s27 8 26 33', ...fill }),
    el('path', { d: 'M82 38c12 2 16 14 13 28-2 10-6 17-12 20 2-9 2-18-2-26Z', ...fill }));
  if (style === 'dutt') return el('circle', { cx: 60, cy: 19, r: 11, ...fill });
  if (style === 'locken') {
    const dots = [[38, 40], [42, 30], [50, 23], [60, 20], [70, 23], [78, 30], [82, 40], [84, 50], [36, 50]];
    return el('g', {}, dots.map(([x, y]) => el('circle', { cx: x, cy: y, r: 9, ...fill })));
  }
  return null;
}

function hairFront(style, color) {
  const fill = { fill: color };
  const light = { fill: shade(color, 0.08) };
  switch (style) {
    case 'kurz': return el('path', { d: 'M37 50c-2-19 9-28 23-28s25 9 23 28c-4-9-12-14-23-14s-19 5-23 14Z', ...fill });
    case 'seite': return el('g', {}, el('path', { d: 'M37 52c-3-20 8-30 23-30 15 0 26 9 23 29-3-6-7-10-12-12-9 6-23 6-34 13Z', ...fill }),
      el('path', { d: 'M71 39c4 2 8 6 12 12', stroke: shade(color, 0.12), 'stroke-width': 1.5, fill: 'none', 'stroke-linecap': 'round' }));
    case 'bob': return el('path', { d: 'M37 49c1-15 11-22 24-21 13 1 22 9 22 21-9-6-15-9-24-9-8 0-15 3-22 9Z', ...light });
    case 'lang': return el('path', { d: 'M37 50c1-16 11-23 23-23s23 8 23 23c-6-8-12-11-18-12l-5 6-4-6c-7 1-13 5-19 12Z', ...light });
    case 'zopf': case 'dutt': return el('path', { d: 'M37 50c-1-17 10-25 23-25s24 8 23 25c-5-8-13-12-23-12s-18 4-23 12Z', ...fill });
    case 'locken': return el('path', { d: 'M38 46c3-12 12-17 22-17s19 5 22 17c-6-5-13-7-22-7s-16 2-22 7Z', ...light });
    case 'glatze': return el('g', {}, el('path', { d: 'M37 58c-1-4-1-8 0-11', stroke: color, 'stroke-width': 4, 'stroke-linecap': 'round', fill: 'none' }),
      el('path', { d: 'M83 58c1-4 1-8 0-11', stroke: color, 'stroke-width': 4, 'stroke-linecap': 'round', fill: 'none' }));
    default: return null;
  }
}

function face(expression, skin) {
  const ink = '#1c2233';
  const eye = (x) => el('circle', { cx: x, cy: 55, r: 2.7, fill: ink });
  const happy = (x) => el('path', { d: `M${x - 3.5} 56q3.5-4 7 0`, stroke: ink, 'stroke-width': 2.2, fill: 'none', 'stroke-linecap': 'round' });
  const brow = (x, tilt = 0) => el('path', { d: `M${x - 4} ${48 + tilt}l8 ${-tilt * 2}`, stroke: ink, 'stroke-width': 1.8, 'stroke-linecap': 'round', opacity: 0.75 });
  const cheeks = [el('circle', { cx: 46, cy: 63, r: 4, fill: '#ff7a8a', opacity: 0.22 }), el('circle', { cx: 74, cy: 63, r: 4, fill: '#ff7a8a', opacity: 0.22 })];
  const parts = { eyes: [eye(51), eye(69)], mouth: el('path', { d: 'M53 66q7 6 14 0', stroke: ink, 'stroke-width': 2.2, fill: 'none', 'stroke-linecap': 'round' }), brows: [] };
  if (expression === 'laecheln') {
    parts.eyes = [happy(51), happy(69)];
    parts.mouth = el('path', { d: 'M52 64h16q-1 8-8 8t-8-8Z', fill: ink });
  } else if (expression === 'fokussiert') {
    parts.eyes = [el('ellipse', { cx: 51, cy: 55, rx: 2.6, ry: 2.2, fill: ink }), el('ellipse', { cx: 69, cy: 55, rx: 2.6, ry: 2.2, fill: ink })];
    parts.brows = [brow(51, 0.6), brow(69, -0.6)];
    parts.mouth = el('path', { d: 'M55 67q5 2.5 10 0', stroke: ink, 'stroke-width': 2.1, fill: 'none', 'stroke-linecap': 'round' });
  } else if (expression === 'ernst') {
    parts.brows = [brow(51, 1), brow(69, -1)];
    parts.mouth = el('path', { d: 'M55 67h10', stroke: ink, 'stroke-width': 2.1, 'stroke-linecap': 'round' });
  } else if (expression === 'zwinkern') {
    parts.eyes = [eye(51), happy(69)];
    parts.mouth = el('path', { d: 'M54 65q7 5 13-1', stroke: ink, 'stroke-width': 2.2, fill: 'none', 'stroke-linecap': 'round' });
  }
  return el('g', {}, cheeks, parts.brows, parts.eyes,
    el('path', { d: 'M60 58v4.5', stroke: shade(skin, -0.18), 'stroke-width': 1.8, 'stroke-linecap': 'round' }), parts.mouth);
}

function accessory(kind, hairColor) {
  const frame = { fill: 'none', stroke: '#1c2233', 'stroke-width': 2 };
  switch (kind) {
    case 'brille': return el('g', {}, el('rect', { x: 43, y: 50, width: 14, height: 10, rx: 3, ...frame, fill: 'rgba(255,255,255,.18)' }),
      el('rect', { x: 63, y: 50, width: 14, height: 10, rx: 3, ...frame, fill: 'rgba(255,255,255,.18)' }), el('path', { d: 'M57 54h6', ...frame }));
    case 'rundbrille': return el('g', {}, el('circle', { cx: 51, cy: 55, r: 7, ...frame, fill: 'rgba(255,255,255,.16)' }),
      el('circle', { cx: 69, cy: 55, r: 7, ...frame, fill: 'rgba(255,255,255,.16)' }), el('path', { d: 'M58 54q2-2 4 0', ...frame }));
    case 'headset': return el('g', {}, el('path', { d: 'M35 56c0-22 11-32 25-32s25 10 25 32', fill: 'none', stroke: '#2b3245', 'stroke-width': 3.2 }),
      el('rect', { x: 31, y: 51, width: 8, height: 13, rx: 4, fill: '#2b3245' }), el('rect', { x: 81, y: 51, width: 8, height: 13, rx: 4, fill: '#2b3245' }),
      el('path', { d: 'M37 63c2 9 8 12 15 12', fill: 'none', stroke: '#2b3245', 'stroke-width': 2.4, 'stroke-linecap': 'round' }),
      el('circle', { cx: 53, cy: 75, r: 2.6, fill: '#6db3ff' }));
    case 'kopfhoerer': return el('g', {}, el('path', { d: 'M34 58c0-24 11-35 26-35s26 11 26 35', fill: 'none', stroke: '#e4e7ef', 'stroke-width': 4 }),
      el('rect', { x: 29, y: 50, width: 10, height: 16, rx: 5, fill: '#e4e7ef', stroke: '#8a92a8', 'stroke-width': 1 }),
      el('rect', { x: 81, y: 50, width: 10, height: 16, rx: 5, fill: '#e4e7ef', stroke: '#8a92a8', 'stroke-width': 1 }));
    case 'lupe': return el('g', {}, el('path', { d: 'M28 112l9-11', stroke: '#6b4430', 'stroke-width': 5, 'stroke-linecap': 'round' }),
      el('circle', { cx: 42, cy: 95, r: 8, fill: 'rgba(200,230,255,.55)', stroke: '#2b3245', 'stroke-width': 3 }));
    case 'stift': return el('g', {}, el('path', { d: 'M84 40l7-12', stroke: '#f2c14e', 'stroke-width': 4, 'stroke-linecap': 'round' }),
      el('path', { d: 'M91 28l1.5-2.6', stroke: '#1c2233', 'stroke-width': 4, 'stroke-linecap': 'round' }));
    case 'ohrring': return el('g', {}, el('circle', { cx: 38, cy: 65, r: 2.4, fill: '#f2c14e' }), el('circle', { cx: 82, cy: 65, r: 2.4, fill: '#f2c14e' }));
    default: return null;
  }
}

/** Das SVG der Figur (ohne Rahmen). */
export function avatarSvg(avatar = {}) {
  const id = `av${++uid}`;
  if (avatar.character) {
    return el('svg', { viewBox: '0 0 120 120', class: `av-svg av-char av-char-${avatar.character}`, 'aria-hidden': 'true' },
      el('defs', {}, el('clipPath', { id: `${id}cl` }, el('circle', { cx: 60, cy: 60, r: 60 }))),
      el('g', { 'clip-path': `url(#${id}cl)` }, characterParts(avatar.character, id)));
  }
  const [c1, c2] = BACKGROUNDS[avatar.background] || BACKGROUNDS.nacht;
  const skin = avatar.skin || '#efc19c';
  const hair = avatar.hair_color || '#3d2a22';
  const shirt = avatar.shirt || '#24324f';
  const style = avatar.hair || 'kurz';
  return el('svg', { viewBox: '0 0 120 120', class: 'av-svg', 'aria-hidden': 'true' },
    el('defs', {},
      el('linearGradient', { id: `${id}bg`, x1: 0, y1: 0, x2: 1, y2: 1 }, el('stop', { offset: 0, 'stop-color': c1 }), el('stop', { offset: 1, 'stop-color': c2 })),
      el('radialGradient', { id: `${id}gl`, cx: 0.3, cy: 0.2, r: 0.8 }, el('stop', { offset: 0, 'stop-color': '#fff', 'stop-opacity': 0.35 }), el('stop', { offset: 1, 'stop-color': '#fff', 'stop-opacity': 0 })),
      el('clipPath', { id: `${id}cl` }, el('circle', { cx: 60, cy: 60, r: 60 }))),
    el('g', { 'clip-path': `url(#${id}cl)` },
      el('rect', { width: 120, height: 120, fill: `url(#${id}bg)` }),
      el('circle', { cx: 60, cy: 60, r: 60, fill: `url(#${id}gl)` }),
      hairBack(style, hair),
      el('path', { d: 'M20 124c2-24 18-36 40-36s38 12 40 36Z', fill: shirt }),
      el('path', { d: 'M48 89l12 13 12-13', fill: 'none', stroke: shade(shirt, 0.18), 'stroke-width': 2.4, 'stroke-linejoin': 'round' }),
      el('path', { d: 'M51 72h18v14c0 5-18 5-18 0Z', fill: shade(skin, -0.08) }),
      el('ellipse', { cx: 38, cy: 57, rx: 4.5, ry: 6, fill: shade(skin, -0.04) }),
      el('ellipse', { cx: 82, cy: 57, rx: 4.5, ry: 6, fill: shade(skin, -0.04) }),
      el('ellipse', { cx: 60, cy: 54, rx: 22, ry: 25, fill: skin }),
      face(avatar.expression || 'freundlich', skin),
      hairFront(style, hair),
      accessory(avatar.accessory, hair)));
}

/**
 * Avatar mit Rahmen, optional Statuspunkt („arbeitet“, „bereit“, „pausiert“, „wartet“) und Abzeichen.
 * size in Pixeln; status steuert einen ruhigen Puls, solange der Mitarbeiter arbeitet.
 */
export function avatar(data = {}, { size = 44, status = '', title = '', raw = false } = {}) {
  const mascot = data.mascot ? mascotFor(data) : (!raw && !data.image && teamLook() === 'maskottchen' ? mascotFor(data) : null);
  if (mascot) return mascotAvatar(mascot, { size, status, title });
  const [c1, c2] = BACKGROUNDS[data.background] || BACKGROUNDS.nacht;
  const wrap = h('span', {
    class: `av ${status ? `av-${status}` : ''} ${data.character && size >= 64 ? 'av-anim' : ''}`, title: title || null,
    style: { '--av-size': `${size}px`, '--av-c1': c1, '--av-c2': c2 },
  });
  if (data.image) wrap.append(h('img', { class: 'av-img', src: data.image, alt: '' }));
  else wrap.append(avatarSvg(data));
  if (data.badge && size >= 40) wrap.append(h('span', { class: 'av-badge' }, icon(data.badge, Math.max(10, Math.round(size * 0.17)))));
  if (status) wrap.append(h('i', { class: 'av-status', 'aria-hidden': 'true' }));
  return wrap;
}

/**
 * Maskottchen mit Bodenschatten: schwebt, blinzelt und schaut umher (bereit), tippt mit Denkpunkten (arbeitet), döst
 * mit „z“ (wartet). Bewegung erst ab 40 px – kleine Avatare in Listen und der Spalte zeigen nur den Statuspunkt.
 */
function mascotAvatar(data, { size, status, title }) {
  const [c1, c2] = BACKGROUNDS[data.background] || BACKGROUNDS.ozean;
  const live = size >= 40;
  const wrap = h('span', {
    class: `av av-mascot ${status ? `av-${status}` : ''} ${live ? 'av-live' : ''}`, title: title || null,
    style: { '--av-size': `${size}px`, '--av-c1': c1, '--av-c2': c2 },
  }, mascotSvg(data));
  if (live && size >= 56) {
    wrap.append(h('span', { class: 'mz-think', 'aria-hidden': 'true' }, h('i'), h('i'), h('i')),
      h('span', { class: 'mz-zzz', 'aria-hidden': 'true' }, 'z'));
  }
  if (data.badge && size >= 40) wrap.append(h('span', { class: 'av-badge' }, icon(data.badge, Math.max(10, Math.round(size * 0.17)))));
  if (status) wrap.append(h('i', { class: 'av-status', 'aria-hidden': 'true' }));
  return wrap;
}

/** Zufälliges Maskottchen (für „Würfeln“ im Studio, wenn ein Maskottchen gewählt ist). */
export function randomMascot(options) {
  const pick = (list) => list[Math.floor(Math.random() * list.length)];
  return { mascot: pick(Object.keys(MASCOTS)), background: pick(options.background), badge: '' };
}

/** Zufällige, stimmige Figur (für „Würfeln“ im Avatar-Studio). */
export function randomAvatar(options) {
  const pick = (list) => list[Math.floor(Math.random() * list.length)];
  return {
    hair: pick(options.hair.filter((x) => x !== 'glatze' || Math.random() < 0.3)), hair_color: pick(options.hair_color),
    skin: pick(options.skin), accessory: pick(options.accessory), expression: pick(options.expression.slice(0, 3)),
    background: pick(options.background), shirt: pick(options.shirt), badge: '',
  };
}

/** Bild auf 256 px verkleinern (quadratisch zugeschnitten) und als data:-URL liefern. */
export function shrinkImage(file) {
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onerror = () => reject(new Error(t('avatar.dasBildLiessSich')));
    reader.onload = () => {
      const img = new Image();
      img.onerror = () => reject(new Error(t('avatar.dasIstKeinBild')));
      img.onload = () => {
        const side = Math.min(img.width, img.height);
        const canvas = document.createElement('canvas');
        canvas.width = 256;
        canvas.height = 256;
        canvas.getContext('2d').drawImage(img, (img.width - side) / 2, (img.height - side) / 2, side, side, 0, 0, 256, 256);
        resolve(canvas.toDataURL('image/jpeg', 0.86));
      };
      img.src = reader.result;
    };
    reader.readAsDataURL(file);
  });
}
