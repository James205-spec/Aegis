// i18n: all texts from the catalog
import { lazy, t } from './i18n.js';
// Charaktere für KI-Mitarbeiter: ausgearbeitete Figuren statt Baukasten – Hacker, Programmierer, Analystin …
// Dieselben Namen prüft aegis/team/avatars.py (CHARACTERS). Bewegung (Code-Regen, Cursor, Radar) nur, wo der Avatar
// groß genug ist, und nie bei „Bewegung reduzieren“ (CSS in team-plus.css).

const NS = 'http://www.w3.org/2000/svg';

export const CHARACTERS = lazy(() => ({
  hacker: { label: t('avatarchars.phantomHacker'), hint: t('avatarchars.kapuzeLeuchtendeAugenCode'), background: 'matrix' },
  coder: { label: t('avatarchars.coderProgrammierer'), hint: t('avatarchars.kopfhoererBrilleMitCode'), background: 'terminal' },
  analystin: { label: t('avatarchars.analystin'), hint: t('avatarchars.hologrammDiagrammBlazer'), background: 'ozean' },
  assistenz: { label: t('avatarchars.assistenz'), hint: t('avatarchars.headsetKalenderHologramm'), background: 'minze' },
  scout: { label: t('avatarchars.scoutTrends'), hint: t('avatarchars.visierMitRadar'), background: 'neon' },
  redaktion: { label: t('avatarchars.redaktion'), hint: t('avatarchars.federNotizblock'), background: 'sonne' },
  waechter: { label: t('avatarchars.waechterSicherheit'), hint: t('avatarchars.helmMitVisierSchild'), background: 'nacht' },
  strategin: { label: t('avatarchars.strategin'), hint: t('avatarchars.langeHaareGlobusHologramm'), background: 'violett' },
}));

function el(tag, attrs = {}, ...children) {
  const node = document.createElementNS(NS, tag);
  for (const [key, value] of Object.entries(attrs)) if (value !== null && value !== undefined) node.setAttribute(key, value);
  for (const child of children.flat()) if (child) node.append(child);
  return node;
}

function grad(id, stops, attrs = {}) {
  return el('linearGradient', { id, x1: 0, y1: 0, x2: 0, y2: 1, ...attrs },
    stops.map(([offset, color, opacity = 1]) => el('stop', { offset, 'stop-color': color, 'stop-opacity': opacity })));
}

function radial(id, stops, attrs = {}) {
  return el('radialGradient', { id, cx: 0.5, cy: 0.5, r: 0.5, ...attrs },
    stops.map(([offset, color, opacity = 1]) => el('stop', { offset, 'stop-color': color, 'stop-opacity': opacity })));
}

function glow(id, std = 1.6) {
  return el('filter', { id, x: '-60%', y: '-60%', width: '220%', height: '220%' },
    el('feGaussianBlur', { stdDeviation: std, result: 'b' }),
    el('feMerge', {}, el('feMergeNode', { in: 'b' }), el('feMergeNode', { in: 'SourceGraphic' })));
}

// Pseudozufall mit festem Startwert – jeder Avatar sieht bei jedem Laden gleich aus
function rng(seed) {
  let s = seed;
  return () => { s = (s * 16807) % 2147483647; return (s - 1) / 2147483646; };
}

// --- Hintergründe ----------------------------------------------------------------------------------------------------
function codeRain(id, color, seed = 7) {
  const r = rng(seed);
  const glyphs = '01アイウエオカキクケコｱｲｳ<>{}#$/\\';
  const cols = [];
  for (let x = 4; x < 120; x += 9) {
    const len = 5 + Math.floor(r() * 7);
    const start = -20 + r() * 60;
    const chars = [];
    for (let i = 0; i < len; i += 1) {
      chars.push(el('text', { x, y: start + i * 9, fill: i === len - 1 ? '#d9ffe8' : color, opacity: (0.15 + 0.6 * (i / len)).toFixed(2),
        'font-size': 8, 'font-family': 'monospace' }, document.createTextNode(glyphs[Math.floor(r() * glyphs.length)])));
    }
    cols.push(el('g', { class: 'avc-rain', style: `--d:${(5 + r() * 6).toFixed(1)}s;--o:${(-r() * 6).toFixed(1)}s` }, chars));
  }
  return el('g', { opacity: 0.85 }, cols);
}

function codeLines(seed = 3) {
  const r = rng(seed);
  const colors = ['#7c5cff', '#4ad7ff', '#ff6bcb', '#9dff7a', '#ffd166', '#c7d0ff'];
  const out = [];
  for (let i = 0; i < 12; i += 1) {
    const y = 10 + i * 8.5;
    let x = 6 + (i % 3) * 4;
    const parts = 1 + Math.floor(r() * 3);
    for (let p = 0; p < parts; p += 1) {
      const w = 6 + r() * 16;
      out.push(el('rect', { x, y, width: w, height: 2.6, rx: 1.3, fill: colors[Math.floor(r() * colors.length)], opacity: 0.55 }));
      x += w + 3;
    }
  }
  return el('g', { opacity: 0.7 }, out);
}

function stars(seed = 5, color = '#fff') {
  const r = rng(seed);
  return el('g', {}, Array.from({ length: 22 }, () => el('circle', { cx: r() * 120, cy: r() * 80, r: 0.4 + r() * 0.9, fill: color, opacity: 0.2 + r() * 0.6 })));
}

// --- Bausteine ---------------------------------------------------------------------------------------------------------
function shoulders(fill, accent) {
  return el('g', {},
    el('path', { d: 'M14 124c3-26 22-38 46-38s43 12 46 38Z', fill }),
    el('path', { d: 'M44 88c4 8 10 12 16 12s12-4 16-12', fill: 'none', stroke: accent, 'stroke-width': 1.6, opacity: 0.8 }));
}

function head(skin, shadow) {
  return el('g', {},
    el('path', { d: 'M51 72h18v15c0 6-18 6-18 0Z', fill: shadow }),
    el('ellipse', { cx: 38.5, cy: 56, rx: 4.2, ry: 6, fill: shadow }),
    el('ellipse', { cx: 81.5, cy: 56, rx: 4.2, ry: 6, fill: shadow }),
    el('path', { d: 'M38 52c0-15 10-25 22-25s22 10 22 25c0 15-9 27-22 27S38 67 38 52Z', fill: skin }));
}

function eyes(y = 54, color = '#151a28') {
  return el('g', {},
    el('ellipse', { cx: 51, cy: y, rx: 2.4, ry: 2.7, fill: color }), el('ellipse', { cx: 69, cy: y, rx: 2.4, ry: 2.7, fill: color }),
    el('circle', { cx: 51.8, cy: y - 0.9, r: 0.8, fill: '#fff', opacity: 0.9 }), el('circle', { cx: 69.8, cy: y - 0.9, r: 0.8, fill: '#fff', opacity: 0.9 }));
}

function brows(color, tilt = 1) {
  return el('g', { stroke: color, 'stroke-width': 2, 'stroke-linecap': 'round', fill: 'none' },
    el('path', { d: `M46 ${47 + tilt}q5 -${2 + tilt} 9 -1` }), el('path', { d: `M65 ${46}q4 -${1 + tilt} 9 ${1 + tilt}` }));
}

function smile(d = 'M54 65q6 4.5 12 0') {
  return el('path', { d, stroke: '#3a1d1d', 'stroke-width': 2, fill: 'none', 'stroke-linecap': 'round' });
}

// --- Charaktere ----------------------------------------------------------------------------------------------------------
function hacker(id) {
  const neon = '#2bff88';
  return [
    el('defs', {},
      grad(`${id}bg`, [[0, '#010604'], [0.6, '#02160c'], [1, '#04301a']]),
      grad(`${id}hood`, [[0, '#1a1f24'], [0.55, '#0b0e11'], [1, '#050607']], { x1: 0.2, x2: 0.8 }),
      radial(`${id}face`, [[0, '#0d1310'], [0.7, '#050806'], [1, '#020302']], { cy: 0.45 }),
      radial(`${id}eye`, [[0, '#eafff2'], [0.35, neon], [1, neon, 0]]),
      grad(`${id}rim`, [[0, neon, 0.9], [1, neon, 0]]),
      glow(`${id}gl`, 1.8), glow(`${id}gl2`, 3.2)),
    el('rect', { width: 120, height: 120, fill: `url(#${id}bg)` }),
    codeRain(id, neon, 11),
    el('circle', { cx: 60, cy: 50, r: 34, fill: neon, opacity: 0.07, filter: `url(#${id}gl2)` }),
    // Schultern / Jacke
    el('path', { d: 'M8 124c4-30 24-44 52-44s48 14 52 44Z', fill: '#07090b' }),
    el('path', { d: 'M60 92v32', stroke: '#1f262c', 'stroke-width': 2 }),
    el('path', { d: 'M48 96l-2 18M72 96l2 18', stroke: neon, 'stroke-width': 0.8, opacity: 0.6 }),
    el('circle', { cx: 46, cy: 115, r: 1.6, fill: '#ff2b4a', filter: `url(#${id}gl)`, class: 'avc-blink' }),
    // Kapuze
    el('path', { d: 'M24 96C18 58 32 18 60 16s44 40 36 80c-6 6-14 8-20 6l-2-28c-3-16-10-24-14-24s-11 8-14 24l-2 28c-6 2-14 0-20-6Z', fill: `url(#${id}hood)` }),
    el('path', { d: 'M27 92C22 58 35 22 60 20', fill: 'none', stroke: `url(#${id}rim)`, 'stroke-width': 1.4, opacity: 0.8 }),
    el('path', { d: 'M93 92c5-34-8-70-33-72', fill: 'none', stroke: neon, 'stroke-width': 0.7, opacity: 0.35 }),
    // Gesicht im Schatten
    el('path', { d: 'M40 58c0-18 9-28 20-28s20 10 20 28c0 16-8 28-20 28S40 74 40 58Z', fill: `url(#${id}face)` }),
    // leuchtende Augen (Schlitze)
    el('g', { class: 'avc-eyes', filter: `url(#${id}gl)` },
      el('path', { d: 'M45 54l11 2.6-11 1.6Z', fill: neon }), el('path', { d: 'M75 54l-11 2.6 11 1.6Z', fill: neon }),
      el('ellipse', { cx: 51, cy: 56, rx: 7, ry: 3.2, fill: `url(#${id}eye)`, opacity: 0.9 }),
      el('ellipse', { cx: 69, cy: 56, rx: 7, ry: 3.2, fill: `url(#${id}eye)`, opacity: 0.9 })),
    // Maske mit Leiterbahnen
    el('path', { d: 'M43 64c6 3 11 4 17 4s11-1 17-4c-1 12-8 20-17 20s-16-8-17-20Z', fill: '#0a0f0c', stroke: neon, 'stroke-width': 0.7, 'stroke-opacity': 0.6 }),
    el('path', { d: 'M49 70h6l3 4h4l3-4h6M52 76h16', fill: 'none', stroke: neon, 'stroke-width': 0.9, opacity: 0.75, filter: `url(#${id}gl)` }),
    el('circle', { cx: 49, cy: 70, r: 0.9, fill: neon }), el('circle', { cx: 71, cy: 70, r: 0.9, fill: neon }),
    el('rect', { class: 'avc-scan', x: 38, y: 50, width: 44, height: 1.2, fill: neon, opacity: 0.35 }),
  ];
}

function coder(id) {
  const skin = '#e8b48f';
  const shadow = '#c58f6c';
  return [
    el('defs', {},
      grad(`${id}bg`, [[0, '#0a0f24'], [0.55, '#151a3d'], [1, '#2a1a5e']]),
      grad(`${id}glow`, [[0, '#4ad7ff', 0], [1, '#4ad7ff', 0.55]]),
      grad(`${id}hood`, [[0, '#3b3f8f'], [1, '#22245a']]),
      grad(`${id}lens`, [[0, '#9be8ff', 0.55], [1, '#7c5cff', 0.35]]),
      glow(`${id}gl`, 1.4)),
    el('rect', { width: 120, height: 120, fill: `url(#${id}bg)` }),
    codeLines(4),
    el('text', { x: 86, y: 30, fill: '#7c5cff', 'font-size': 15, 'font-family': 'monospace', 'font-weight': 700, opacity: 0.9, filter: `url(#${id}gl)` }, document.createTextNode('</>')),
    el('text', { x: 8, y: 108, fill: '#4ad7ff', 'font-size': 7, 'font-family': 'monospace', opacity: 0.8 }, document.createTextNode('$ run ▍')),
    // Hoodie
    el('path', { d: 'M12 124c3-28 22-40 48-40s45 12 48 40Z', fill: `url(#${id}hood)` }),
    el('path', { d: 'M38 88c4 10 12 15 22 15s18-5 22-15', fill: 'none', stroke: '#14163a', 'stroke-width': 4 }),
    el('path', { d: 'M52 100v12M68 100v12', stroke: '#e4e7ef', 'stroke-width': 1.4, 'stroke-linecap': 'round' }),
    el('circle', { cx: 52, cy: 113, r: 1.4, fill: '#e4e7ef' }), el('circle', { cx: 68, cy: 113, r: 1.4, fill: '#e4e7ef' }),
    head(skin, shadow),
    // Haare: verwuschelt
    el('path', { d: 'M37 50c-3-17 8-28 23-28 9 0 15 3 19 8 4 1 7 6 6 13-3-5-6-7-9-7 1 4 0 7-2 9-3-6-9-9-15-9-2 4-6 6-10 6 1-3 1-5 0-7-4 3-8 9-12 15Z', fill: '#2a1a14' }),
    el('path', { d: 'M48 27c3-3 9-4 13-2M66 26c4 0 8 2 10 5', stroke: '#4a3024', 'stroke-width': 1.4, fill: 'none', 'stroke-linecap': 'round' }),
    brows('#2a1a14', 0.5),
    eyes(55),
    // Brille mit Code-Spiegelung
    el('g', {},
      el('rect', { x: 42.5, y: 49, width: 15, height: 11, rx: 3.5, fill: `url(#${id}lens)`, stroke: '#0e1022', 'stroke-width': 2 }),
      el('rect', { x: 62.5, y: 49, width: 15, height: 11, rx: 3.5, fill: `url(#${id}lens)`, stroke: '#0e1022', 'stroke-width': 2 }),
      el('path', { d: 'M57.5 53.5h5', stroke: '#0e1022', 'stroke-width': 2 }),
      el('path', { d: 'M45 52.5h6M45 55h9M45 57.5h4M65 52.5h8M65 55h5M65 57.5h9', stroke: '#c7f5ff', 'stroke-width': 0.9, opacity: 0.9 })),
    smile('M54 66q6 4 12-0.5'),
    // Kopfhörer
    el('path', { d: 'M33 56c0-25 12-36 27-36s27 11 27 36', fill: 'none', stroke: '#111428', 'stroke-width': 4.2 }),
    el('rect', { x: 28, y: 49, width: 10, height: 16, rx: 5, fill: '#111428' }), el('rect', { x: 82, y: 49, width: 10, height: 16, rx: 5, fill: '#111428' }),
    el('rect', { x: 30, y: 53, width: 3, height: 8, rx: 1.5, fill: '#7c5cff', filter: `url(#${id}gl)` }),
    el('rect', { x: 87, y: 53, width: 3, height: 8, rx: 1.5, fill: '#7c5cff', filter: `url(#${id}gl)` }),
    // Laptop mit Licht von unten
    el('path', { d: 'M24 120l8-16h56l8 16Z', fill: '#c9cfe0' }),
    el('path', { d: 'M32 104h56l8 16H24Z', fill: `url(#${id}glow)`, opacity: 0.9 }),
    el('circle', { cx: 60, cy: 112, r: 2.2, fill: '#fff', opacity: 0.85 }),
    el('rect', { class: 'avc-cursor', x: 30.5, y: 102, width: 3.4, height: 7, fill: '#4ad7ff' }),
  ];
}

function person(id, { skin = '#efc19c', shadow = '#d39c78', hair = '#3d2a22', outfit = '#24324f', accent = '#63c8ff', hairBack = null, hairFront }) {
  return [
    hairBack,
    shoulders(outfit, accent),
    head(skin, shadow),
    hairFront,
    eyes(55),
    brows(hair, 0.6),
    smile(),
  ];
}

function analystin(id) {
  return [
    el('defs', {}, grad(`${id}bg`, [[0, '#0b2a4a'], [1, '#3d68f0']]), glow(`${id}gl`, 1.3)),
    el('rect', { width: 120, height: 120, fill: `url(#${id}bg)` }), stars(9, '#bfe3ff'),
    ...person(id, { hair: '#1d1a19', outfit: '#1c2340', accent: '#63c8ff',
      hairBack: el('circle', { cx: 60, cy: 22, r: 10, fill: '#1d1a19' }),
      hairFront: el('path', { d: 'M38 50c-1-16 9-24 22-24s23 8 22 24c-5-8-12-12-22-12s-17 4-22 12Z', fill: '#1d1a19' }) }),
    el('path', { d: 'M46 92l14 10 14-10', fill: 'none', stroke: '#e4e7ef', 'stroke-width': 2 }),
    el('g', { filter: `url(#${id}gl)`, opacity: 0.95 },
      el('rect', { x: 84, y: 64, width: 30, height: 24, rx: 3, fill: '#63c8ff', opacity: 0.12, stroke: '#63c8ff', 'stroke-width': 0.8 }),
      ...[[88, 8], [94, 14], [100, 10], [106, 18]].map(([x, h]) => el('rect', { class: 'avc-bar', x, y: 84 - h, width: 4, height: h, rx: 1, fill: '#9be8ff' }))),
  ];
}

function assistenz(id) {
  return [
    el('defs', {}, grad(`${id}bg`, [[0, '#0f3d36'], [1, '#12b8c9']]), glow(`${id}gl`, 1.2)),
    el('rect', { width: 120, height: 120, fill: `url(#${id}bg)` }), stars(4, '#d8fff6'),
    ...person(id, { hair: '#a8743f', outfit: '#1baf7a', accent: '#d8fff6', skin: '#f6d7bf', shadow: '#dcb497',
      hairBack: el('path', { d: 'M33 54C31 27 46 18 60 18s29 9 27 36l1 20c-5 5-11 4-14-1H46c-3 5-9 6-14 1Z', fill: '#a8743f' }),
      hairFront: el('path', { d: 'M37 49c1-15 11-22 24-21 13 1 22 9 22 21-9-6-15-9-24-9-8 0-15 3-22 9Z', fill: '#b98450' }) }),
    el('path', { d: 'M35 56c0-22 11-32 25-32s25 10 25 32', fill: 'none', stroke: '#14302b', 'stroke-width': 3 }),
    el('rect', { x: 31, y: 51, width: 8, height: 13, rx: 4, fill: '#14302b' }),
    el('path', { d: 'M37 63c2 9 8 12 15 12', fill: 'none', stroke: '#14302b', 'stroke-width': 2.2 }),
    el('circle', { cx: 53, cy: 75, r: 2.4, fill: '#7dffcf', filter: `url(#${id}gl)` }),
    el('g', { filter: `url(#${id}gl)` }, el('rect', { x: 86, y: 30, width: 26, height: 24, rx: 4, fill: '#d8fff6', opacity: 0.16, stroke: '#d8fff6', 'stroke-width': 0.8 }),
      el('path', { d: 'M86 37h26', stroke: '#d8fff6', 'stroke-width': 0.8 }),
      ...[0, 1, 2, 3].flatMap((c) => [0, 1].map((r) => el('rect', { x: 89 + c * 5.5, y: 40 + r * 6, width: 3.5, height: 3.5, rx: 0.8, fill: c === 2 && r === 0 ? '#7dffcf' : '#d8fff6', opacity: c === 2 && r === 0 ? 1 : 0.5 })))),
  ];
}

function scout(id) {
  const pink = '#ff2bd6';
  return [
    el('defs', {}, grad(`${id}bg`, [[0, '#12001f'], [1, '#4a0b5c']]), glow(`${id}gl`, 1.6),
      radial(`${id}sw`, [[0, pink, 0.6], [1, pink, 0]])),
    el('rect', { width: 120, height: 120, fill: `url(#${id}bg)` }), stars(13, '#ffc2f3'),
    el('g', { opacity: 0.5 }, [20, 34, 48].map((r) => el('circle', { cx: 60, cy: 60, r, fill: 'none', stroke: pink, 'stroke-width': 0.5 }))),
    el('path', { class: 'avc-sweep', d: 'M60 60L60 8A52 52 0 0 1 104 34Z', fill: `url(#${id}sw)`, opacity: 0.6 }),
    ...person(id, { hair: '#e4dfd5', outfit: '#2b2b33', accent: pink, skin: '#d9a077', shadow: '#b77b52',
      hairFront: el('path', { d: 'M37 52c-3-20 8-30 23-30 15 0 26 9 23 29-3-6-7-10-12-12-9 6-23 6-34 13Z', fill: '#e4dfd5' }) }),
    el('path', { d: 'M40 50h40v9c0 2-2 3-4 3H44c-2 0-4-1-4-3Z', fill: pink, opacity: 0.35, stroke: pink, 'stroke-width': 1.4, filter: `url(#${id}gl)` }),
    el('path', { d: 'M44 55h32', stroke: '#fff', 'stroke-width': 0.8, opacity: 0.7 }),
  ];
}

function redaktion(id) {
  return [
    el('defs', {}, grad(`${id}bg`, [[0, '#f2c14e'], [1, '#d95926']])),
    el('rect', { width: 120, height: 120, fill: `url(#${id}bg)` }),
    el('g', { opacity: 0.18 }, [20, 30, 40, 50, 60].map((y) => el('path', { d: `M8 ${y}h30`, stroke: '#fff', 'stroke-width': 2 }))),
    ...person(id, { hair: '#b4472c', outfit: '#e4e7ef', accent: '#d95926', skin: '#f6d7bf', shadow: '#dcb497',
      hairBack: el('g', {}, [[38, 40], [42, 30], [50, 23], [60, 20], [70, 23], [78, 30], [82, 40], [84, 50], [36, 50]].map(([x, y]) => el('circle', { cx: x, cy: y, r: 9, fill: '#b4472c' }))),
      hairFront: el('path', { d: 'M38 46c3-12 12-17 22-17s19 5 22 17c-6-5-13-7-22-7s-16 2-22 7Z', fill: '#c4573a' }) }),
    el('rect', { x: 46, y: 50, width: 12, height: 9, rx: 4.5, fill: 'none', stroke: '#2b2b33', 'stroke-width': 1.8 }),
    el('rect', { x: 62, y: 50, width: 12, height: 9, rx: 4.5, fill: 'none', stroke: '#2b2b33', 'stroke-width': 1.8 }),
    el('path', { d: 'M90 96l16-34', stroke: '#2b2b33', 'stroke-width': 3, 'stroke-linecap': 'round' }),
    el('path', { d: 'M106 62c4-8 8-12 10-12-1 4-4 9-10 12Z', fill: '#fff' }),
  ];
}

function waechter(id) {
  const blue = '#3987e5';
  return [
    el('defs', {}, grad(`${id}bg`, [[0, '#0b1222'], [1, '#24324f']]), grad(`${id}metal`, [[0, '#cfd6e6'], [1, '#5b667f']]), glow(`${id}gl`, 1.6)),
    el('rect', { width: 120, height: 120, fill: `url(#${id}bg)` }), stars(21, '#9fc4ff'),
    el('path', { d: 'M12 124c3-28 22-40 48-40s45 12 48 40Z', fill: '#2b3245' }),
    el('path', { d: 'M30 96c8-6 18-9 30-9s22 3 30 9', fill: 'none', stroke: `url(#${id}metal)`, 'stroke-width': 5 }),
    el('path', { d: 'M36 58c0-22 11-34 24-34s24 12 24 34v10c0 10-10 18-24 18s-24-8-24-18Z', fill: `url(#${id}metal)` }),
    el('path', { d: 'M40 50h40l-3 12H43Z', fill: '#081120' }),
    el('path', { d: 'M43 55h34', stroke: blue, 'stroke-width': 2.4, filter: `url(#${id}gl)`, class: 'avc-scan2' }),
    el('path', { d: 'M60 26v20', stroke: '#8a95ad', 'stroke-width': 2 }),
    el('path', { d: 'M88 78l14-5 14 5v12c0 9-7 15-14 18-7-3-14-9-14-18Z', fill: blue, opacity: 0.85, stroke: '#cfe0ff', 'stroke-width': 1 }),
    el('path', { d: 'M96 90l4 4 8-9', fill: 'none', stroke: '#fff', 'stroke-width': 2, 'stroke-linecap': 'round' }),
  ];
}

function strategin(id) {
  const violet = '#d55181';
  return [
    el('defs', {}, grad(`${id}bg`, [[0, '#2a1650'], [1, '#8f69ff']]), glow(`${id}gl`, 1.4)),
    el('rect', { width: 120, height: 120, fill: `url(#${id}bg)` }), stars(17, '#f2e6ff'),
    ...person(id, { hair: '#1d1a19', outfit: '#2b1d48', accent: violet, skin: '#8d5a3b', shadow: '#5f3b26',
      hairBack: el('path', { d: 'M32 54C30 25 46 16 60 16s30 9 28 38l3 40c-8 6-15 3-17-6H46c-2 9-9 12-17 6Z', fill: '#1d1a19' }),
      hairFront: el('path', { d: 'M37 50c1-16 11-23 23-23s23 8 23 23c-6-8-12-11-18-12l-5 6-4-6c-7 1-13 5-19 12Z', fill: '#2a2422' }) }),
    el('g', { filter: `url(#${id}gl)`, class: 'avc-spin' },
      el('circle', { cx: 98, cy: 34, r: 12, fill: 'none', stroke: '#f2e6ff', 'stroke-width': 1 }),
      el('ellipse', { cx: 98, cy: 34, rx: 5, ry: 12, fill: 'none', stroke: '#f2e6ff', 'stroke-width': 0.8 }),
      el('path', { d: 'M86 34h24M88 28h20M88 40h20', stroke: '#f2e6ff', 'stroke-width': 0.7 })),
    el('circle', { cx: 38, cy: 65, r: 2.2, fill: '#f2c14e' }), el('circle', { cx: 82, cy: 65, r: 2.2, fill: '#f2c14e' }),
  ];
}

const DRAW = { hacker, coder, analystin, assistenz, scout, redaktion, waechter, strategin };

/** SVG-Inhalt (ohne äußeres <svg>) eines Charakters. ``id`` macht Verläufe/Filter je Avatar eindeutig. */
export function characterParts(name, id) {
  return (DRAW[name] || DRAW.coder)(id);
}
