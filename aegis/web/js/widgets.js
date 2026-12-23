// Inhalte der Startseiten-Widgets (aegis/dashboard.py): 3D-Ansichten (widgets3d.js), Diagramme und Listen.
// Jede Funktion in RENDER bekommt { item, widget, data, team, projects, size } und liefert ein Element für den Rumpf
// des Widgets. Diagramme werden auf die tatsächliche Größe gezeichnet und bei jeder Größenänderung neu (fit()).
// Farben: feste Reihen (--series-1 …), eine Achse, Tooltip beim Zeigen, 2px Lücke zwischen Säulen, oben gerundet.
// i18n: all texts from the catalog
import { navigate, state } from './app.js';
import { avatar } from './avatar.js';
import { liveItem } from './leitstand.js';
import { liveTile } from './kamerabild.js';
import { siteViewer } from './scene3d.js';
import { actionSheet, clear, h, icon, num, relTime, toast } from './ui.js';
import { del, post, put } from './api.js';
import { doingText, nextRunLabel, progressBar, statusOf } from './views/team-parts.js';
import { projectCard } from './views/projekte.js';
import { createGraph, kindMark } from './netzgraph.js';
import { BRAIN_COLORS, brainScene, galaxyScene, landscapeScene, networkScene, orbitScene } from './widgets3d.js';
import { lazy, locale, t, tn } from './i18n.js';

const NS = 'http://www.w3.org/2000/svg';
function svg(tag, attrs = {}, ...kids) {
  const node = document.createElementNS(NS, tag);
  Object.entries(attrs).forEach(([k, v]) => { if (v !== null && v !== undefined) node.setAttribute(k, v); });
  kids.flat().forEach((k) => { if (k !== null && k !== undefined) node.append(k); });
  return node;
}
const eur = (value, digits = 2) => {
  if (value > 0 && value < 0.01 && digits <= 2) return `< ${(0.01).toLocaleString(locale())} €`;
  return `${(value || 0).toLocaleString(locale(), { minimumFractionDigits: digits, maximumFractionDigits: digits })} €`;
};
const dayShort = (iso) => new Date(`${iso}T12:00:00`).toLocaleDateString(locale(), { day: 'numeric', month: 'short' });
const dayLong = (iso) => new Date(`${iso}T12:00:00`).toLocaleDateString(locale(), { weekday: 'short', day: 'numeric', month: 'long' });
const niceMax = (max) => {
  if (max <= 0) return 1;
  const p = 10 ** Math.floor(Math.log10(max));
  return [1, 2, 2.5, 5, 10].map((f) => f * p).find((v) => v >= max) || max;
};
const axisNum = (v, money) => (money ? eur(v, Number.isInteger(v) ? 0 : 2) : num(v));
const isoWeek = (iso) => {
  const d = new Date(`${iso}T12:00:00`);
  d.setDate(d.getDate() + 3 - ((d.getDay() + 6) % 7));
  const jan4 = new Date(d.getFullYear(), 0, 4);
  return 1 + Math.round(((d - jan4) / 864e5 - 3 + ((jan4.getDay() + 6) % 7)) / 7);
};

/** Zeichnet draw(width, height) in die echte Größe des Widgets – und neu, sobald sie sich ändert. */
function fit(draw) {
  const box = h('div', { class: 'wg-fit' });
  let last = '';
  new ResizeObserver(() => {
    const w = Math.floor(box.clientWidth); const hgt = Math.floor(box.clientHeight);
    if (w < 40 || hgt < 40 || `${w}x${hgt}` === last) return;
    last = `${w}x${hgt}`;
    clear(box, draw(w, hgt));
  }).observe(box);
  return box;
}

/** Tooltip im Diagramm. show(x, y, …Inhalt) relativ zur linken oberen Ecke. */
function tooltip() {
  const el = h('div', { class: 'wg-tip', hidden: true });
  return {
    el,
    show(x, y, ...kids) { clear(el, ...kids); el.hidden = false; el.style.left = `${x}px`; el.style.top = `${y}px`; },
    hide() { el.hidden = true; },
  };
}

function empty(text, ico = 'info', link = null) {
  return h('div', { class: 'wg-empty' }, icon(ico, 22), h('span', {}, text), link ? h('a', { href: link[1] }, link[0]) : null);
}

function legend(entries) {
  return h('div', { class: 'wg-legend' }, entries.map(([label, color, value]) =>
    h('span', {}, h('i', { style: { background: color } }), label, value !== undefined ? h('b', {}, value) : null)));
}

// --- Diagramme --------------------------------------------------------------------------------------------------
// Jede Diagramm-Art gibt es in mehreren Formen (aegis/dashboard.py, V_TIME/V_MONEY/V_PARTS/…): gewählt am Widget unter
// „Darstellung“. Beschriftungen überlappen nie: Breite gemessen, von rechts (heute) aus nur so viele wie passen.
const measureCtx = document.createElement('canvas').getContext('2d');
function textWidth(text, size = 11) {
  if (!measureCtx) return String(text).length * size * 0.56;
  measureCtx.font = `${size}px ${getComputedStyle(document.body).fontFamily || 'sans-serif'}`;
  return measureCtx.measureText(String(text)).width;
}

/** x-Achse: von rechts aus jede n-te Beschriftung, keine zwei berühren sich, keine ragt aus dem Diagramm. */
function xLabels(chart, n, xOf, text, { W, H, padL = 0, gap = 12 }) {
  if (!n) return;
  const widths = Array.from({ length: n }, (_, i) => textWidth(text(i)));
  const span = n > 1 ? Math.abs(xOf(n - 1) - xOf(0)) / (n - 1) : W;
  const every = Math.max(1, Math.ceil((Math.max(...widths) + gap) / Math.max(1, span)));
  let leftEdge = Infinity;
  for (let i = n - 1; i >= 0; i -= every) {
    const half = widths[i] / 2;
    const x = Math.max(padL + half, Math.min(W - half - 1, xOf(i)));
    if (x + half > leftEdge - gap / 2) continue;
    leftEdge = x - half;
    chart.append(svg('text', { x, y: H - 6, class: 'wg-axis', 'text-anchor': 'middle' }, text(i)));
  }
}

/** Waagrechte Hilfslinien mit Werten (0, Hälfte, Maximum). */
function yGrid(chart, max, y, { padL, W, padR = 0, money = false }) {
  [0, 0.5, 1].forEach((f) => {
    const v = max * f;
    chart.append(svg('line', { x1: padL, x2: W - padR, y1: y(v), y2: y(v), class: 'wg-grid' }),
      svg('text', { x: padL - 6, y: y(v) + 4, class: 'wg-axis', 'text-anchor': 'end' }, money ? axisNum(v, true) : Number.isInteger(v) ? num(v) : v.toLocaleString(locale())));
  });
}

/** Ringstück zwischen Radius r1 und r2 von Winkel a1 bis a2 (Bogenmaß, 0 = oben, im Uhrzeigersinn). */
function arcPath(cx, cy, r1, r2, a1, a2) {
  const pt = (r, a) => [cx + r * Math.sin(a), cy - r * Math.cos(a)];
  const large = a2 - a1 > Math.PI ? 1 : 0;
  const [x1, y1] = pt(r2, a1); const [x2, y2] = pt(r2, a2);
  if (r1 <= 0) return `M${cx},${cy} L${x1},${y1} A${r2},${r2} 0 ${large} 1 ${x2},${y2} Z`;
  const [x3, y3] = pt(r1, a2); const [x4, y4] = pt(r1, a1);
  return `M${x1},${y1} A${r2},${r2} 0 ${large} 1 ${x2},${y2} L${x3},${y3} A${r1},${r1} 0 ${large} 0 ${x4},${y4} Z`;
}

/** Verlauf über die Zeit (Tage oder Wochen), eine oder mehrere Reihen (stacks). Formen: saeulen (gestapelt),
 *  flaeche (gestapelte Flächen), linie (eine Linie je Reihe), punkte (Stiel + Punkt je Reihe), radial (Säulen im Kreis). */
function timeChart(rows, { stacks, label, tipLines, variant = 'saeulen', money = false }) {
  if (variant === 'radial') return radialChart(rows, { stacks, tipLines, money });
  const total = (r) => stacks.reduce((s, st) => s + (r[st.key] || 0), 0);
  return fit((W, H) => {
    const padL = money ? 50 : 30; const padB = 22; const padT = 10; const padR = variant === 'saeulen' ? 0 : 6;
    const n = rows.length;
    const peak = variant === 'linie' ? Math.max(0, ...rows.flatMap((r) => stacks.map((st) => r[st.key] || 0))) : Math.max(0, ...rows.map(total));
    const max = niceMax(peak);
    const step = (W - padL - padR) / Math.max(1, n);
    const cx = (i) => padL + step * (i + 0.5);
    const y = (v) => padT + (H - padT - padB) * (1 - v / max);
    const base = H - padB;
    const chart = svg('svg', { width: W, height: H, class: `wg-svg wg-${variant}`, role: 'img', 'aria-label': t('widgets.verlauf') });
    yGrid(chart, max, y, { padL, W, padR, money });
    const tip = tooltip();
    if (variant === 'saeulen') {
      const bw = Math.max(3, Math.min(42, step - 2));
      rows.forEach((r, i) => {
        const x0 = cx(i) - bw / 2;
        let bottom = base;
        const filled = stacks.filter((st) => (r[st.key] || 0) > 0);
        filled.forEach((st, k) => {
          const hgt = Math.max(2, (H - padT - padB) * ((r[st.key] || 0) / max));
          const top = bottom - hgt;
          const rr = k === filled.length - 1 ? Math.min(4, bw / 2, hgt) : 0; // nur die oberste Lage gerundet
          chart.append(svg('path', { fill: st.color, d: `M${x0},${bottom} V${top + rr} Q${x0},${top} ${x0 + rr},${top} H${x0 + bw - rr} Q${x0 + bw},${top} ${x0 + bw},${top + rr} V${bottom} Z` }));
          bottom = top - (k < filled.length - 1 ? 2 : 0); // 2px Fuge zwischen den Lagen
        });
      });
    } else if (variant === 'flaeche') {
      let lower = rows.map(() => 0);
      stacks.forEach((st) => {
        const upper = rows.map((r, i) => lower[i] + (r[st.key] || 0));
        const top = upper.map((v, i) => `${i ? 'L' : 'M'}${cx(i).toFixed(1)},${y(v).toFixed(1)}`).join(' ');
        const back = lower.map((v, i) => `L${cx(i).toFixed(1)},${y(v).toFixed(1)}`).reverse().join(' ');
        chart.append(svg('path', { d: `${top} ${back} Z`, fill: st.color, class: 'wg-layer' }), svg('path', { d: top, stroke: st.color, class: 'wg-line' }));
        lower = upper;
      });
    } else if (variant === 'linie') {
      stacks.forEach((st) => {
        const d = rows.map((r, i) => `${i ? 'L' : 'M'}${cx(i).toFixed(1)},${y(r[st.key] || 0).toFixed(1)}`).join(' ');
        chart.append(svg('path', { d, stroke: st.color, class: 'wg-line' }));
        const last = rows[n - 1];
        if (last) chart.append(svg('circle', { cx: cx(n - 1), cy: y(last[st.key] || 0), r: 3.5, fill: st.color, class: 'wg-end' }));
      });
    } else { // punkte
      rows.forEach((r, i) => {
        const sum = total(r);
        if (!sum) return;
        chart.append(svg('line', { x1: cx(i), x2: cx(i), y1: base, y2: y(sum), class: 'wg-stem' }));
        let acc = 0;
        stacks.forEach((st) => {
          const v = r[st.key] || 0;
          if (!v) return;
          acc += v;
          chart.append(svg('circle', { cx: cx(i), cy: y(acc), r: Math.max(2.5, Math.min(5, step / 3)), fill: st.color, class: 'wg-dot-mark' }));
        });
      });
    }
    rows.forEach((r, i) => {
      const hit = svg('rect', { x: padL + i * step, y: padT, width: step, height: H - padT - padB, class: 'wg-hit bar' });
      hit.addEventListener('pointerenter', () => tip.show(cx(i), Math.max(padT + 8, y(variant === 'linie' ? Math.max(...stacks.map((st) => r[st.key] || 0)) : total(r)) - 6), ...tipLines(r)));
      hit.addEventListener('pointerleave', () => tip.hide());
      chart.append(hit);
    });
    xLabels(chart, n, cx, (i) => label(rows[i]), { W, H, padL });
    return [chart, tip.el];
  });
}

/** Säulen im Kreis: jeder Tag ein Kreisstück, je höher der Wert, desto weiter nach außen; in der Mitte die Summe. */
function radialChart(rows, { stacks, tipLines, money = false }) {
  const total = (r) => stacks.reduce((s, st) => s + (r[st.key] || 0), 0);
  const sum = rows.reduce((s, r) => s + total(r), 0);
  return fit((W, H) => {
    const R = Math.max(30, Math.min(W, H) / 2 - 6);
    const r0 = R * 0.36;
    const cx = W / 2; const cy = H / 2;
    const max = Math.max(1, ...rows.map(total));
    const slot = (2 * Math.PI) / Math.max(1, rows.length);
    const gap = Math.min(0.06, slot * 0.18);
    const chart = svg('svg', { width: W, height: H, class: 'wg-svg wg-radial', role: 'img', 'aria-label': t('widgets.radialDiagramm') });
    [0.5, 1].forEach((f) => chart.append(svg('circle', { cx, cy, r: r0 + (R - r0) * f, class: 'wg-ring-guide' })));
    const tip = tooltip();
    rows.forEach((r, i) => {
      const a1 = i * slot + gap / 2; const a2 = (i + 1) * slot - gap / 2;
      let inner = r0;
      stacks.forEach((st) => {
        const v = r[st.key] || 0;
        if (!v) return;
        const outer = inner + (R - r0) * (v / max);
        chart.append(svg('path', { d: arcPath(cx, cy, inner, outer, a1, a2), fill: st.color }));
        inner = outer + 0.8;
      });
      const hit = svg('path', { d: arcPath(cx, cy, r0, R, a1, a2), class: 'wg-hit bar' });
      const mid = (a1 + a2) / 2;
      hit.addEventListener('pointerenter', () => tip.show(cx + R * 0.8 * Math.sin(mid), cy - R * 0.8 * Math.cos(mid), ...tipLines(r)));
      hit.addEventListener('pointerleave', () => tip.hide());
      chart.append(hit);
    });
    chart.append(svg('text', { x: cx, y: cy + 2, class: 'wg-radial-sum', 'text-anchor': 'middle' }, money ? eur(sum, sum >= 100 ? 0 : 2) : num(sum)),
      svg('text', { x: cx, y: cy + 17, class: 'wg-axis', 'text-anchor': 'middle' }, t('widgets.total')));
    return [chart, tip.el];
  });
}

/** Legende für Anteile: Farbe, Name, Wert. */
function partKeys(parts, format) {
  return h('div', { class: 'wg-donut-keys' }, parts.map((p) => h('div', {},
    h('i', { style: { background: p.color } }), h('span', { title: p.label }, p.label), h('b', {}, format(p.value)))));
}

/** Anteile (Kosten je Anbieter, Aufgaben je Stand, Dokumente je Datenbank). Formen: ring, halbring, kuchen, balken,
 *  kacheln. aside(): Zusatz („Bald fällig“), wenn breit genug. */
function partsChart(parts, { center, sub, aside = null, format = num, variant = 'ring' }) {
  const shown = parts.filter((p) => p.value > 0);
  const sum = shown.reduce((s, p) => s + p.value, 0);
  const keyH = 6 + parts.length * 24; // Höhe der Legende unter dem Diagramm
  return fit((W, H) => {
    const wide = W > H * 1.25;
    const room = aside && W >= 380;
    const tip = tooltip();
    const tipFor = (p) => [h('strong', {}, p.label), h('span', {}, format(p.value)), h('small', {}, `${Math.round((p.value / sum) * 100)} %`)];
    const keys = partKeys(parts, format);
    const wrap = (figure, figClass = '') => {
      const col = h('div', { class: `wg-donut ${wide && !room ? 'row' : 'col'} ${figClass}` }, figure, keys);
      return room ? h('div', { class: 'wg-donut row' }, h('div', { class: 'wg-donut col' }, figure, keys), aside()) : col;
    };
    // Platz für die Figur: neben der Legende (breit) oder darüber (schmal)
    const free = (room ? Math.min(H - keyH - 10, W * 0.34) : wide ? Math.min(H - 8, W * 0.5) : Math.min(W - 8, H - keyH - 10));
    if (variant === 'balken') {
      const bar = h('div', { class: 'wg-pbar', role: 'img', 'aria-label': shown.map((p) => `${p.label} ${format(p.value)}`).join(', ') },
        shown.map((p) => {
          const seg = h('i', { style: { 'flex-grow': String(p.value), background: p.color } });
          seg.addEventListener('pointerenter', () => tip.show(seg.offsetLeft + seg.offsetWidth / 2, -4, ...tipFor(p)));
          seg.addEventListener('pointerleave', () => tip.hide());
          return seg;
        }));
      const head = h('div', { class: 'wg-pbar-head' }, h('strong', {}, center), sub ? h('small', {}, sub) : null);
      const fig = h('div', { class: 'wg-pbar-box' }, head, h('div', { class: 'wg-pbar-wrap' }, bar, tip.el));
      return room ? h('div', { class: 'wg-donut row' }, h('div', { class: 'wg-donut col' }, fig, keys), aside()) : h('div', { class: 'wg-donut col wg-pbar-col' }, fig, keys);
    }
    if (variant === 'kacheln') {
      const cells = waffle(shown, 100);
      const side = Math.max(60, Math.min(free, 200));
      const grid = h('div', { class: 'wg-waffle', style: { width: `${side}px`, height: `${side}px` }, role: 'img', 'aria-label': shown.map((p) => `${p.label} ${Math.round((p.value / sum) * 100)} %`).join(', ') },
        cells.map((p) => {
          const cell = h('i', { style: { background: p.color } });
          cell.addEventListener('pointerenter', () => tip.show(side / 2, 0, ...tipFor(p)));
          cell.addEventListener('pointerleave', () => tip.hide());
          return cell;
        }));
      return wrap(h('div', { class: 'wg-donut-ring' }, grid, tip.el));
    }
    if (variant === 'halbring') {
      const width = Math.max(90, Math.min(wide && !room ? W * 0.5 : W - 8, (room ? H - keyH - 10 : wide ? H - 8 : H - keyH - 10) * 2 - 10, 240));
      const R = width / 2; const hgt = R + 6;
      const g = svg('svg', { width, height: hgt, class: 'wg-svg', role: 'img', 'aria-label': shown.map((p) => `${p.label} ${format(p.value)}`).join(', ') });
      g.append(svg('path', { d: arcPath(R, R, R * 0.68, R - 1, -Math.PI / 2, Math.PI / 2), class: 'wg-gauge-track' }));
      let a = -Math.PI / 2;
      shown.forEach((p) => {
        const a2 = a + (p.value / sum) * Math.PI;
        const seg = svg('path', { d: arcPath(R, R, R * 0.68, R - 1, a + (shown.length > 1 ? 0.012 : 0), a2 - (shown.length > 1 ? 0.012 : 0)), fill: p.color, class: 'wg-gauge-seg' });
        seg.addEventListener('pointerenter', () => tip.show(R, 8, ...tipFor(p)));
        seg.addEventListener('pointerleave', () => tip.hide());
        g.append(seg);
        a = a2;
      });
      const disc = h('div', { class: 'wg-donut-ring wg-gauge', style: { width: `${width}px`, height: `${hgt}px` } }, g,
        h('div', { class: 'wg-gauge-center' }, h('strong', {}, center), sub ? h('small', {}, sub) : null), tip.el);
      return wrap(disc);
    }
    // ring und kuchen (der Kuchen trägt die Summe darüber statt in der Mitte)
    const pie = variant === 'kuchen';
    const size = Math.max(64, Math.min(free - (pie && !(wide && !room) ? 34 : 0), pie && wide && !room ? H - 42 : Infinity, 190));
    const ring = svg('svg', { viewBox: '0 0 100 100', width: size, height: size, class: 'wg-donut-svg', role: 'img', 'aria-label': shown.map((p) => `${p.label} ${format(p.value)}`).join(', ') });
    if (pie) {
      let a = 0;
      shown.forEach((p) => {
        const a2 = a + (p.value / sum) * 2 * Math.PI;
        const seg = svg('path', { d: shown.length === 1 ? 'M50,2 A48,48 0 1 1 49.99,2 Z' : arcPath(50, 50, 0, 48, a, a2), fill: p.color, class: 'wg-pie-seg' });
        seg.addEventListener('pointerenter', () => tip.show(size / 2, 10, ...tipFor(p)));
        seg.addEventListener('pointerleave', () => tip.hide());
        ring.append(seg);
        a = a2;
      });
    } else {
      const r = 42; const c = 2 * Math.PI * r;
      ring.append(svg('circle', { cx: 50, cy: 50, r, class: 'wg-donut-track' }));
      let acc = 0;
      const gap = shown.length > 1 ? 1.6 : 0;
      shown.forEach((p) => {
        const len = (p.value / sum) * c;
        const seg = svg('circle', { cx: 50, cy: 50, r, class: 'wg-donut-seg', stroke: p.color, 'stroke-dasharray': `${Math.max(0.5, len - gap)} ${c}`, 'stroke-dashoffset': -acc });
        seg.addEventListener('pointerenter', () => tip.show(size / 2, 10, ...tipFor(p)));
        seg.addEventListener('pointerleave', () => tip.hide());
        ring.append(seg);
        acc += len;
      });
    }
    const disc = h('div', { class: `wg-donut-ring ${pie ? 'pie' : ''}`, style: { width: `${size}px`, height: `${size}px` } }, ring,
      pie ? null : h('div', { class: 'wg-donut-center' }, h('strong', {}, center), sub ? h('small', {}, sub) : null), tip.el);
    if (pie) return wrap(h('div', { class: 'wg-pie-box' }, h('div', { class: 'wg-pbar-head' }, h('strong', {}, center), sub ? h('small', {}, sub) : null), disc));
    return wrap(disc);
  });
}

/** 100 Kacheln nach Anteil verteilt (größte Reste zuerst), jede Kachel trägt ihren Anteil. */
function waffle(parts, cells) {
  const sum = parts.reduce((s, p) => s + p.value, 0) || 1;
  const exact = parts.map((p) => (p.value / sum) * cells);
  const counts = exact.map(Math.floor);
  let left = cells - counts.reduce((s, c) => s + c, 0);
  exact.map((v, i) => [v - Math.floor(v), i]).sort((a, b) => b[0] - a[0]).forEach(([, i]) => { if (left > 0) { counts[i] += 1; left -= 1; } });
  return parts.flatMap((p, i) => Array(counts[i]).fill(p));
}

/** Mini-Verlauf (Sparkline) für Kennzahlen: Linie mit Fläche oder kleine Säulen. */
function spark(values, { bars = false } = {}) {
  const max = Math.max(...values, 0) || 1;
  const n = values.length;
  const g = svg('svg', { viewBox: '0 0 100 32', preserveAspectRatio: 'none', class: 'wg-spark', 'aria-hidden': 'true' });
  if (bars) {
    const w = 100 / n;
    values.forEach((v, i) => g.append(svg('rect', { x: i * w + w * 0.15, width: w * 0.7, y: 32 - Math.max(1.5, (v / max) * 30), height: Math.max(1.5, (v / max) * 30), rx: 1, class: 'wg-spark-bar' })));
    return g;
  }
  const pts = values.map((v, i) => [n > 1 ? (i / (n - 1)) * 100 : 50, 31 - (v / max) * 28]);
  const line = pts.map(([x, yy], i) => `${i ? 'L' : 'M'}${x.toFixed(1)},${yy.toFixed(1)}`).join(' ');
  g.append(svg('path', { d: `${line} L100,32 L0,32 Z`, class: 'wg-spark-area' }), svg('path', { d: line, class: 'wg-spark-line' }));
  return g;
}

/** Kalender-Heatmap: 16 Wochen × 7 Tage, eine Farbe in fünf Stufen. Formen: kalender (Kästchen), punkte (Kreise, je
 *  mehr, desto größer), wochen (Säulen je Woche). */
function heatmap(days, variant = 'kalender') {
  const values = days.map((d) => d.count).filter((v) => v > 0).sort((a, b) => a - b);
  const q = (f) => values[Math.min(values.length - 1, Math.floor(values.length * f))] || 1;
  const steps = [q(0.25), q(0.5), q(0.75)];
  const level = (v) => (v <= 0 ? 0 : v <= steps[0] ? 1 : v <= steps[1] ? 2 : v <= steps[2] ? 3 : 4);
  const firstDow = (new Date(`${days[0].day}T12:00:00`).getDay() + 6) % 7; // Mo = 0
  const cells = [...Array(firstDow).fill(null), ...days];
  const weeks = Math.ceil(cells.length / 7);
  const total = values.reduce((s, v) => s + v, 0);
  let streak = 0;
  for (let i = days.length - 1; i >= 0 && days[i].count > 0; i -= 1) streak += 1;
  const foot = h('div', { class: 'wg-heat-foot' },
    h('span', {}, h('b', {}, num(total)), t('widgets.nachrichten'), h('b', {}, num(values.length)), t('widgets.aktiveTage'), streak > 1 ? [t('widgets.serie'), h('b', {}, t('widgets.tage', { streak }))] : null),
    variant === 'wochen' ? null : h('span', { class: 'wg-heat-scale' }, t('widgets.less'), [0, 1, 2, 3, 4].map((l) => h('i', { class: `l${l}` })), t('widgets.more')));
  if (variant === 'wochen') {
    const rows = [];
    cells.forEach((d, idx) => {
      const col = Math.floor(idx / 7);
      rows[col] = rows[col] || { week: null, count: 0 };
      if (d) { rows[col].week = rows[col].week || d.day; rows[col].count += d.count; }
    });
    const list = rows.filter((r) => r.week);
    return h('div', { class: 'wg-heat' }, timeChart(list, { stacks: [{ key: 'count', color: 'var(--series-1)' }], label: (r) => `KW ${isoWeek(r.week)}`,
      tipLines: (r) => [h('strong', {}, t('widgets.wocheAb', { dayShort: dayShort(r.week) })), h('span', {}, r.count === 1 ? t('widgets.1Nachricht') : t('widgets.nachrichten2', { count: num(r.count) }))] }), foot);
  }
  return h('div', { class: 'wg-heat' },
    fit((W, H) => {
      const padL = 22; const padT = 16;
      const cell = Math.max(6, Math.min((W - padL) / weeks, (H - padT) / 7) - 3);
      const pitch = cell + 3;
      const chart = svg('svg', { width: padL + weeks * pitch, height: padT + 7 * pitch, class: 'wg-svg', role: 'img', 'aria-label': t('widgets.aktivitaetDerLetzten16', { total }) });
      [t('widgets.mo'), '', t('widgets.mi'), '', t('widgets.fr'), '', ''].forEach((d, i) => { if (d) chart.append(svg('text', { x: 0, y: padT + i * pitch + cell * 0.75, class: 'wg-axis small' }, d)); });
      const tip = tooltip();
      let month = -1;
      let lastMonthX = -Infinity;
      cells.forEach((d, idx) => {
        if (!d) return;
        const col = Math.floor(idx / 7); const row = idx % 7;
        const date = new Date(`${d.day}T12:00:00`);
        if ((row === 0 || idx === firstDow) && date.getMonth() !== month && col < weeks - 1) {
          month = date.getMonth();
          const x = padL + col * pitch;
          const text = date.toLocaleDateString(locale(), { month: 'short' });
          if (x >= lastMonthX + 4) { chart.append(svg('text', { x, y: 10, class: 'wg-axis small' }, text)); lastMonthX = x + textWidth(text, 10); }
        }
        const lv = level(d.count);
        const mark = variant === 'punkte'
          ? svg('circle', { cx: padL + col * pitch + cell / 2, cy: padT + row * pitch + cell / 2, r: lv ? (cell / 2) * (0.45 + 0.55 * (lv / 4)) : cell * 0.14, class: `wg-heat-cell dot l${lv}` })
          : svg('rect', { x: padL + col * pitch, y: padT + row * pitch, width: cell, height: cell, rx: Math.min(3, cell / 4), class: `wg-heat-cell l${lv}` });
        mark.addEventListener('pointerenter', () => tip.show(padL + col * pitch + cell / 2, padT + row * pitch - 4, h('strong', {}, dayLong(d.day)), h('span', {}, d.count === 1 ? t('widgets.1Nachricht') : t('widgets.nachrichten2', { count: num(d.count) }))));
        mark.addEventListener('pointerleave', () => tip.hide());
        chart.append(mark);
      });
      return [chart, tip.el];
    }),
    foot);
}

/** Waagrechte Balken (eine Farbe = Menge), Text in Textfarbe. */
function hbars(rows, { value, label, unit, link }) {
  const max = Math.max(...rows.map(value), 0);
  return h('div', { class: 'wg-hbars' }, rows.map((row) => h(link ? 'a' : 'div', { class: 'wg-hbar', href: link ? link(row) : undefined },
    h('div', {}, h('span', {}, label(row)), h('b', {}, unit(value(row)))),
    h('div', { class: 'wg-track' }, h('i', { style: { width: `${max ? Math.max(2, (value(row) / max) * 100) : 0}%` } })))));
}

// --- 3D ---------------------------------------------------------------------------------------------------------
const cameraOf = (prev) => prev?.querySelector?.('.w3d')?.camera || null;

function panel3d(scene, { stats = null, keys = null, cta = null } = {}) {
  return h('div', { class: 'w3d-panel' }, scene,
    stats ? h('div', { class: 'w3d-stats' }, stats) : null,
    keys ? h('div', { class: 'w3d-keys' }, keys) : null,
    cta);
}

function brain({ data }, prev) {
  const areas = data.areas || [];
  const learned = areas.filter((a) => a.examples > 0);
  const params = data.params_b ? t('widgets.mrdParameter', { params_b: data.params_b.toLocaleString(locale()) }) : null;
  const stats = [
    h('strong', { title: data.model_label && data.model_label !== data.model ? data.model : null }, data.model_label || data.model || t('widgets.lokaleKI')),
    h('span', {}, [t('widgets.neuronen', { neurons: num(data.neurons) }), params, data.trainings ? `${data.trainings} ${data.trainings === 1 ? t('widgets.training') : t('widgets.trainings')}` : t('widgets.nochKeinTraining')].filter(Boolean).join(' · ')),
    data.training ? h('span', { class: 'w3d-live' }, h('i'), `${data.training.name} · ${Math.round(data.training.progress || 0)} %`) : null,
    brainSync(data.devices),
  ];
  const sets = (key) => (data.datasets || []).filter((d) => d.area === key).map((d) => `${d.name} (${num(d.examples)})`);
  const keys = learned.length ? learned.map((a) => h('span', { title: [t('widgets.beispieleDavonSchonTrainiert', { examples: num(a.examples), trained: num(a.trained) }), ...sets(a.key)].join('\n') },
    h('i', { style: { background: BRAIN_COLORS[a.key], color: BRAIN_COLORS[a.key] } }), a.label, h('b', {}, num(a.examples))))
    : [h('span', {}, h('i', { style: { background: '#788cbe' } }), t('widgets.basismodell'))];
  return panel3d(brainScene(data, { camera: cameraOf(prev) }), { stats, keys,
    cta: !learned.length ? h('a', { class: 'w3d-cta', href: '#/labor' }, t('widgets.zumFeintuning'), icon('chevron', 12)) : null });
}

/** Steckt das neueste Training jedes Modells auch auf diesem Rechner? (seit 0.68.0 – vorher sah man nicht, dass ein
 * Modell auf dem anderen Rechner noch auf dem alten Stand war) */
function brainSync(dev) {
  if (!dev || !dev.total) return null;
  if (dev.here >= dev.total) {
    return h('span', { class: 'w3d-sync ok' }, dev.total === 1 ? t('widgets.trainedOneHere') : t('widgets.trainedAllHere', { total: dev.total }));
  }
  const moving = dev.missing.find((m) => m.status === 'laeuft');
  const note = moving ? (moving.progress != null ? t('widgets.modelArrivingPct', { name: moving.name, pct: moving.progress }) : t('widgets.modelArriving', { name: moving.name }))
    : t('widgets.fehltNoch', { v1: dev.missing[0]?.name || t('widgets.einModell') });
  return h('span', { class: 'w3d-sync warn' }, t('widgets.vonModellenHierAktuell', { here: dev.here, total: dev.total, note }));
}

function orbit({ data }, prev) {
  const agents = data.agents || [];
  const busy = agents.filter((a) => a.status === 'arbeitet').length;
  return panel3d(orbitScene(data, { camera: cameraOf(prev), onPick: (p) => p.link && navigate(p.link) }), {
    stats: [h('strong', {}, tn('widgets.members', agents.length)), h('span', {}, busy ? tn('widgets.busyNow', busy) : t('widgets.alleBereit'))],
    keys: [['arbeitet', '#56d6a0'], ['wartet', '#f0be5a'], ['bereit', '#8caaff']].map(([l, c]) => h('span', {}, h('i', { style: { background: c, color: c } }), t(`widgets.agentStatus.${l}`))),
  });
}

const PROVIDER_COLOR = { mistral: 'var(--series-1)', anthropic: 'var(--series-2)', openai: 'var(--series-3)', custom: 'var(--series-4)' };
const PROVIDER_HEX = { mistral: '#3987e5', anthropic: '#d95926', openai: '#199e70', custom: '#c98500' };

function landscape({ data }, prev) {
  const rows = data.landscape?.rows || [];
  return panel3d(landscapeScene(data, { camera: cameraOf(prev) }), {
    stats: [h('strong', {}, eur(data.total_eur || 0)), h('span', {}, t('widgets.diesenMonatLetzte14'))],
    keys: rows.map((r, i) => { const c = PROVIDER_HEX[r.key] || ['#c98500', '#d55181', '#3fae3f', '#9085e9'][i % 4]; return h('span', {}, h('i', { style: { background: c, color: c } }), r.label); }),
  });
}

function galaxy({ data }, prev) {
  const bases = data.bases || [];
  const docs = bases.reduce((s, b) => s + b.documents, 0);
  return panel3d(galaxyScene(data, { camera: cameraOf(prev), onPick: (p) => p.link && navigate(p.link) }), {
    stats: [h('strong', {}, t('widgets.dokumente', { docs: num(docs) })), h('span', {}, `${bases.length} ${bases.length === 1 ? t('widgets.datenbank') : t('widgets.datenbanken')}`)],
  });
}

function network({ data }, prev) {
  const online = (data.devices || []).filter((d) => d.online).length;
  return panel3d(networkScene(data, { camera: cameraOf(prev) }), {
    stats: [h('strong', {}, data.hub), h('span', {}, t('widgets.geraeteOnline', { count: (data.devices || []).length, online, v3: data.clouds?.length ? ` · ${data.clouds.join(', ')}` : '' }))],
  });
}

// „Adresse in 3D“ (aegis/adresse3d.py): beliebige Adresse eingeben → Ægis baut das 3D-Modell der Gebäude, in
// Deutschland auf dem amtlichen Luftbild. Kein Fall, keine Akte nötig (2026-12-09).
const siteBuilding = new Set(); // Adressen, die gerade gebaut werden (überlebt das Neuzeichnen des Widgets)
const publish = (data) => window.dispatchEvent(new CustomEvent('aegis:widget-data', { detail: { widget: 'firmensitz_3d', data } }));

function addressForm(data, { big = false } = {}) {
  const input = h('input', { type: 'text', class: 'wg-addr-input', name: 'adresse', enterkeyhint: 'go', autocomplete: 'street-address',
    placeholder: big ? t('widgets.zBHafenstrasse1') : t('widgets.andereAdresse'), 'aria-label': t('widgets.adresseFuerDas3D'), maxlength: 200 });
  const status = h('div', { class: 'wg-addr-status', role: 'status', hidden: true });
  const button = h('button', { class: 'wg-addr-go', type: 'submit', title: t('widgets.3dModellBauen'), 'aria-label': t('widgets.3dModellBauen') }, icon('search', 16), big ? h('span', {}, t('widgets.bauen')) : null);
  const recent = data.recent || [];
  const recentBtn = recent.length ? h('button', { class: 'wg-addr-recent', type: 'button', title: t('widgets.zuletztGebaut'), 'aria-label': t('widgets.zuletztGebauteAdressen'),
    onClick: () => openRecent(data) }, icon('clock', 16)) : null;
  // Verkehrskameras (2026-12-12): öffentliche Kameras rund um die gezeigte Adresse – oder leer zum selbst Eingeben
  const here = data.current?.address || '';
  const camsBtn = h('a', { class: 'wg-addr-cams', href: here ? `#/verkehrskameras?ort=${encodeURIComponent(here)}` : '#/verkehrskameras',
    title: t('widgets.verkehrskamerasInDerNaehe'), 'aria-label': t('widgets.oeffentlicheVerkehrskamerasInDer') }, icon('cctv', 16), h('span', { class: 'wg-addr-cams-label' }, t('widgets.kameras')));
  const form = h('form', { class: `wg-addr ${big ? 'big' : ''}`, onSubmit: async (event) => {
    event.preventDefault();
    const address = input.value.trim();
    if (!address || siteBuilding.has(address)) return;
    siteBuilding.add(address);
    input.blur(); form.classList.add('busy'); input.disabled = true; button.disabled = true;
    status.hidden = false;
    clear(status, h('span', { class: 'wg-addr-spin' }), h('span', {}, t('widgets.baue3DModellVon', { address })));
    try {
      const out = await post('/start/adresse3d', { address });
      if (out.note) toast(out.note, 'info');
      publish(out.data);
    } catch (error) {
      status.hidden = false; status.classList.add('bad');
      clear(status, icon('alert', 15), h('span', {}, error.message));
      form.classList.remove('busy'); input.disabled = false; button.disabled = false; input.focus();
    } finally { siteBuilding.delete(address); }
  } }, h('div', { class: 'wg-addr-row' }, icon('globe', 16), input, button, recentBtn, camsBtn), status);
  // Startseite im Gestalten-Modus: Tippen ins Feld darf kein Ziehen auslösen
  form.addEventListener('pointerdown', (event) => event.stopPropagation());
  return form;
}

function openRecent(data) {
  const now = data.current;
  actionSheet({ title: t('widgets.zuletztGebauteAdressen'), actions: [
    ...(data.recent || []).map((r) => ({ label: r.address, icon: 'building', run: async () => publish(await put(`/start/adresse3d/${r.id}`, {})) })),
    ...(now ? [{ label: t('widgets.entfernen', { address: now.address }), icon: 'trash', danger: true, run: async () => publish(await del(`/start/adresse3d/${now.id}`)) }] : []),
  ] });
}

function site({ data }) {
  const now = data.current;
  if (!now) {
    return h('div', { class: 'wg-site-empty' },
      h('div', { class: 'wg-site-hero' }, icon('building', 26)),
      h('small', {}, t('widgets.gibEineAdresseEin')),
      addressForm(data, { big: true }));
  }
  return h('div', { class: 'wg-site' },
    siteViewer(now.site, { title: now.title, hqLabel: t('widgets.anDerAdresse'), insets: { top: 142, bottom: 58 }, fallback: `/api/start/adresse3d/${now.id}/site.png` }),
    addressForm(data));
}

// „Lieblingskameras“ (0.80.0): gemerkte Verkehrskameras mit Livebild (Bilder holt Ægis, jede Minute neu).
function favCams({ data, size }) {
  const favs = data.favorites || [];
  if (!favs.length) {
    return h('div', { class: 'wg-cams-empty' },
      h('div', { class: 'wg-cams-hero' }, icon('cctv', 24)),
      h('small', {}, t('widgets.nochKeineKameraGemerkt')),
      h('a', { class: 'btn ghost', href: '#/verkehrskameras' }, icon('search', 14), t('widgets.kamerasSuchen')));
  }
  const room = { m: 4, l: 6, w: 6 }[size] || 4;
  return h('div', { class: `wg-cams n${Math.min(favs.length, room)}` }, favs.slice(0, room).map((cam) => liveTile(`/api/verkehrskameras/merkliste/${encodeURIComponent(cam.fav)}`, {
    every: 60, onOpen: () => navigate('#/verkehrskameras?ansicht=merkliste'),
    caption: h('span', { class: 'vk-tile-title' }, h('strong', {}, cam.title), h('small', {}, cam.label || cam.provider)) })));
}

// --- Diagramm-Widgets -------------------------------------------------------------------------------------------
const SERIES = ['var(--series-1)', 'var(--series-2)', 'var(--series-3)', 'var(--series-4)', 'var(--series-5)', 'var(--series-7)', 'var(--series-6)'];
const variantOf = (item, fallback) => item?.variant || fallback;

function costLine({ data, item }) {
  const series = data.series || [];
  const variant = variantOf(item, 'flaeche');
  let rows = series.map((d) => ({ ...d, value: d.eur }));
  if (variant === 'kumuliert') {
    let acc = 0;
    rows = rows.map((d) => { acc += d.eur || 0; return { ...d, value: acc }; });
  }
  return h('div', { class: 'wg-stack' },
    h('div', { class: 'wg-kpi' }, h('strong', {}, eur(data.total_eur || 0)), h('span', {}, t('widgets.diesenMonat')),
      data.budget_eur ? h('span', { class: `wg-pill ${data.budget_percent >= 100 ? 'bad' : data.budget_percent >= 80 ? 'warn' : ''}` }, t('widgets.vomBudget', { v1: Math.round(data.budget_percent || 0) })) : null,
      data.forecast_eur ? h('small', {}, t('widgets.prognose', { eur: eur(data.forecast_eur) })) : null),
    series.some((d) => d.eur > 0)
      ? timeChart(rows, {
        stacks: [{ key: 'value', color: 'var(--series-1)' }], money: true, variant: variant === 'kumuliert' ? 'flaeche' : variant, label: (p) => dayShort(p.day),
        tipLines: (p) => [h('strong', {}, dayLong(p.day)), h('span', {}, eur(p.eur, p.eur < 1 ? 4 : 2)),
          variant === 'kumuliert' ? h('small', {}, t('widgets.bisHier', { eur: eur(p.value) })) : null,
          p.local_tokens ? h('small', {}, t('widgets.dazuTokensLokal0', { local_tokens: num(p.local_tokens) })) : null],
      })
      : empty(t('widgets.inDenLetzten30'), 'chart'));
}

function costShare({ data, item }) {
  const rows = (data.providers || []).filter((p) => p.eur > 0);
  if (!rows.length) return empty(t('widgets.diesenMonatNochKeine'), 'chart');
  const extra = ['var(--series-5)', 'var(--series-7)', 'var(--series-6)'];
  // eigene Farbe gewählt: Reihenfolge der Palette statt fester Anbieterfarben
  const color = (p, i) => (item?.color ? SERIES[i % SERIES.length] : PROVIDER_COLOR[p.key] || extra[i % 3]);
  return partsChart(rows.map((p, i) => ({ label: p.label, value: p.eur, color: color(p, i) })),
    { center: eur(data.total_eur || 0, data.total_eur >= 100 ? 0 : 2), sub: t('widgets.diesenMonat'), format: (v) => eur(v), variant: variantOf(item, 'ring') });
}

function taskList(open, limit = 8) {
  if (!open.length) return h('p', { class: 'wg-note' }, t('widgets.keineOffenenAufgaben'));
  const today = new Date().toISOString().slice(0, 10);
  return h('div', { class: 'wg-tasks' }, open.slice(0, limit).map((task) => h('a', { href: '#/aufgaben', class: task.due && task.due < today ? 'late' : '' },
    h('i', { class: `wg-prio ${task.priority}` }), h('span', {}, task.title),
    task.due ? h('small', {}, task.due < today ? t('widgets.ueberfaellig') : task.due === today ? t('widgets.today') : dayShort(task.due)) : null)));
}

function taskDonut({ data, item }) {
  const c = data.counts || {};
  const all = (c.offen || 0) + (c.in_arbeit || 0) + (c.erledigt || 0);
  if (!all) return empty(t('widgets.nochKeineAufgaben'), 'tasks', [t('widgets.aufgabeAnlegen'), '#/aufgaben']);
  return partsChart([
    { label: t('widgets.offen'), value: c.offen || 0, color: 'var(--series-1)' },
    { label: t('widgets.inArbeit'), value: c.in_arbeit || 0, color: 'var(--series-4)' },
    { label: t('widgets.erledigt'), value: c.erledigt || 0, color: 'var(--series-3)' },
  ], { center: num((c.offen || 0) + (c.in_arbeit || 0)), sub: t('widgets.open'), variant: variantOf(item, 'ring'), aside: () => h('div', { class: 'wg-aside' }, h('h3', {}, t('widgets.baldFaellig')), taskList(data.open || [], 5)) });
}

function myTasks({ data }) {
  return taskList(data.open || []);
}

/** Advent calendar: the door that is next, or that everything is open for today. */
function advent({ data }) {
  const next = data.next;
  return h('a', { class: `xm-widget ${next ? '' : 'done'}`, href: '#/weihnachten' }, h('span', { class: 'xm-widget-door' }, next ? String(next) : icon('check', 34)),
    h('span', {}, h('strong', {}, next ? t(next === data.today ? 'xmas.widgetToday' : 'xmas.widgetMissed') : t('xmas.widgetDone')), h('small', {}, t('xmas.widgetCount', { n: String(data.opened) })),
      h('span', { class: 'xm-dots', 'aria-hidden': 'true' }, (data.doors || []).map((d) => h('i', { class: d.opened ? 'on' : '' })))));
}

function activity({ data, item }) {
  return heatmap(data.days || [], variantOf(item, 'kalender'));
}

function aktenBars({ data, item }) {
  const weeks = data.weeks || [];
  if (!weeks.some((w) => w.count)) return empty(t('widgets.inDenLetzten12'), 'folder', [t('widgets.zumKITeam'), '#/team']);
  return timeChart(weeks, { stacks: [{ key: 'count', color: 'var(--series-1)' }], label: (w) => `KW ${isoWeek(w.week)}`, variant: variantOf(item, 'saeulen'),
    tipLines: (w) => [h('strong', {}, t('widgets.wocheAb', { dayShort: dayShort(w.week) })), h('span', {}, w.count === 1 ? t('widgets.1Akte') : t('widgets.akten', { count: w.count }))] });
}

function radarBars({ data, item }) {
  const days = (data.days || []).map((d) => ({ ...d, other: d.all - d.important }));
  if (!days.some((d) => d.all)) return empty(t('widgets.inDenLetzten14'), 'pulse', [t('widgets.zumKIRadar'), '#/radar']);
  const stacks = [{ key: 'important', color: 'var(--series-2)', label: t('widgets.important') }, { key: 'other', color: 'var(--series-1)', label: t('widgets.others') }];
  return h('div', { class: 'wg-stack' }, legend(stacks.map((s) => [s.label, s.color])),
    timeChart(days, { stacks, label: (d) => dayShort(d.day), variant: variantOf(item, 'saeulen'),
      tipLines: (d) => [h('strong', {}, dayLong(d.day)), h('span', {}, t('widgets.meldungen', { all: d.all })), d.important ? h('small', {}, t('widgets.ofWhichImportant', { n: d.important })) : null] }));
}

function knowledge({ data, item }) {
  // leere Datenbanken (z. B. die eigenen der KI-Mitarbeiter, solange nichts drin ist) zählen nicht
  const bases = (data.bases || []).filter((b) => b.documents > 0).sort((a, b) => b.documents - a.documents);
  if (!bases.length) return empty(t('widgets.nochKeineDokumenteIm'), 'book', [t('widgets.zumWissen'), '#/wissen']);
  const variant = variantOf(item, 'balken');
  if (variant !== 'balken') {
    const top = bases.slice(0, 6);
    const rest = bases.slice(6).reduce((s, b) => s + b.documents, 0);
    const parts = top.map((b, i) => ({ label: b.name, value: b.documents, color: SERIES[i % SERIES.length] }));
    if (rest) parts.push({ label: t('widgets.weitere'), value: rest, color: 'var(--text-3)' });
    const sum = bases.reduce((s, b) => s + b.documents, 0);
    return partsChart(parts, { center: num(sum), sub: t('widgets.dokumente2'), format: (v) => t('widgets.dok', { v: num(v) }), variant: variant === 'ring' ? 'ring' : 'kacheln' });
  }
  return hbars(bases, { value: (b) => b.documents, label: (b) => b.name, unit: (v) => t('widgets.dok', { v: num(v) }), link: (b) => `#/wissen/${b.id}` });
}

/** Kennzahlen mit Verlauf: je Kennzahl die Summe der letzten 7 Tage (Akten: 4 Wochen), Vergleich und Mini-Verlauf. */
function kpis({ data, item }) {
  const metrics = data.metrics || [];
  if (!metrics.length) return empty(t('widgets.nochKeineZahlen'), 'trend');
  const variant = variantOf(item, 'kacheln');
  const value = (m) => (m.money ? eur(m.total, m.total >= 100 ? 0 : 2) : num(m.total));
  const change = (m) => (m.change === null || m.change === undefined ? null
    : h('span', { class: `wg-change ${m.change > 0 ? 'up' : m.change < 0 ? 'down' : ''}`, title: m.compare || '' },
      m.change > 0 ? '▲' : m.change < 0 ? '▼' : '■', ` ${Math.abs(m.change)} %`));
  return h('div', { class: `wg-kpis ${variant}` }, metrics.map((m, i) => h('div', { class: 'wg-kpi-tile', style: { '--kpi': SERIES[i % SERIES.length] } },
    h('div', { class: 'wg-kpi-top' }, h('span', {}, m.label), change(m)),
    h('strong', {}, value(m)), h('small', {}, m.sub || ''),
    spark(m.values || [], { bars: variant === 'saeulen' }))));
}

// --- Arbeiten ---------------------------------------------------------------------------------------------------
function greeting() {
  const hour = new Date().getHours();
  const first = (state.user?.name || '').split(' ')[0];
  const word = hour < 5 ? t('widgets.guteNacht') : hour < 11 ? t('widgets.gutenMorgen') : hour < 18 ? t('widgets.hallo') : t('widgets.gutenAbend');
  return first ? `${word}, ${first}` : word;
}

function hello({ team }, prev) {
  const research = team.agents.find((a) => a.settings?.missions);
  const oldAsk = prev?.querySelector?.('.start-ask textarea');
  const narrow = window.matchMedia?.('(max-width: 640px)').matches;
  const ask = h('textarea', {
    rows: 1, 'aria-label': t('widgets.frageOderAuftrag'),
    placeholder: !research ? t('widgets.fragGis') : narrow ? t('widgets.fragGisOderGib') : t('widgets.fragGisOderFinde', { name: research.name }),
  });
  if (oldAsk) ask.value = oldAsk.value;
  const go = (text) => {
    const value = (text ?? ask.value).trim();
    if (value) navigate(`#/chat?text=${encodeURIComponent(value)}&senden=1`);
  };
  ask.addEventListener('keydown', (event) => { if (event.key === 'Enter' && !event.shiftKey) { event.preventDefault(); go(); } });
  ask.addEventListener('input', () => { ask.style.height = 'auto'; ask.style.height = `${Math.min(160, ask.scrollHeight)}px`; });
  const examples = [
    research ? [t('widgets.whatDidYouFind', { name: research.name }), 'radar'] : null,
    [t('widgets.wasStehtHeuteAn'), 'sunrise'],
    [t('widgets.fasseDieNeuestenAkten'), 'folder'],
    [t('widgets.werImTeamIst'), 'users'],
  ].filter(Boolean);
  const c = team.compute;
  return h('section', { class: 'start-hero' },
    h('div', { class: 'start-hello' }, h('small', {}, new Date().toLocaleDateString(locale(), { weekday: 'long', day: 'numeric', month: 'long' })), h('h1', {}, greeting())),
    h('div', { class: 'start-ask' }, ask, h('button', { class: 'btn primary', type: 'button', title: t('widgets.senden'), onClick: () => go() }, icon('send', 18))),
    h('div', { class: 'start-chips' }, examples.map(([text, ico]) => h('button', { type: 'button', onClick: () => go(text) }, icon(ico, 14), text))),
    h('div', { class: 'start-status' },
      h('span', { class: 'tm-pill', title: c.reason || '' }, h('i', { class: `tm-dot ${c.lokal ? 'ok' : 'off'}` }),
        c.lokal ? t('widgets.rechnerAn', { v1: c.model_label || c.model }) : t('widgets.rechnerAusLokaleMitarbeiter')),
      team.tasks.length ? h('a', { class: 'tm-pill', href: '#/team' }, icon('pulse', 14), `${team.tasks.length} ${team.tasks.length === 1 ? t('widgets.auftragLaeuft') : t('widgets.auftraegeLaufen')}`) : null,
      team.unread ? h('a', { class: 'tm-pill', href: '#/akten?ungelesen=1' }, icon('folder', 14), tn('widgets.newFiles', team.unread)) : null));
}

function teamList({ team }) {
  return h('div', { class: 'start-team' }, team.agents.map((agent) => {
    const status = statusOf(agent);
    return h('a', { class: 'start-member glass', href: `#/team/${agent.id}` },
      avatar(agent.avatar, { size: 48, status }),
      h('strong', {}, agent.name), h('span', {}, agent.role || t('widgets.kiMitarbeiter')),
      h('div', { class: 'start-doing' }, icon(status === 'arbeitet' ? 'pulse' : status === 'wartet' ? 'clock' : 'check', 13), h('b', { title: doingText(agent) }, doingText(agent))),
      agent.current ? progressBar(agent.current) : null);
  }), team.can_manage ? h('a', { class: 'start-member add glass', href: '#/team/neu' }, icon('plus', 16), t('widgets.mitarbeiterAnlegen')) : null);
}

function aktenList({ team }) {
  const research = team.agents.find((a) => a.settings?.missions);
  if (!team.akten.length) return empty(research ? t('widgets.nochKeineAktenGib', { name: research.name }) : t('widgets.nochKeineAkten'), 'folder');
  return h('div', { class: 'start-list' }, team.akten.slice(0, 6).map((akte) => h('a', { class: `start-akte ${akte.read ? '' : 'unread'}`, href: `#/akten/${akte.id}` },
    avatar(akte.agent?.avatar || {}, { size: 34 }),
    h('div', {}, h('strong', {}, akte.title, akte.new_count ? h('span', { class: 'tm-new' }, t('start.newCount', { n: akte.new_count })) : null,
      !akte.read ? h('span', { class: 'tm-new' }, t('widgets.newBadge')) : null), h('p', {}, akte.summary)),
    h('time', {}, relTime(akte.created_at)))));
}

function watchList({ team }) {
  const open = team.watches.filter((w) => w.enabled);
  if (!open.length) return empty(t('widgets.nichtsImBlickNach'), 'eye');
  return h('div', { class: 'start-list' }, open.slice(0, 8).map((w) => h('a', { class: 'start-watch', href: `#/akten?beobachtung=${w.id}` },
    avatar(w.agent_avatar, { size: 30 }),
    h('div', {}, h('strong', {}, w.target), h('small', {}, t('widgets.naechsteRunde', { kind_label: w.kind_label, nextRunLabel: nextRunLabel(w.next_run) }))),
    w.running ? h('i', { class: 'tm-dot ok', title: t('widgets.searchingNow') }) : null)));
}

function projectList({ projects }) {
  if (!projects.length) return empty(t('widgets.keineAngeheftetenProjekteHefte'), 'code', [t('widgets.zuDenProjekten'), '#/projekte']);
  return h('div', { class: 'start-projects' }, projects.map((p) => projectCard(p, { compact: true })));
}

function running({ data }) {
  if (!data.count) {
    return empty(t('widgets.geradeLaeuftNichtsIm'), 'check');
  }
  return h('div', { class: 'wg-live' }, data.groups.map((g) => g.items.map((entry) => liveItem(entry, g.key))));
}

export const MODULES = lazy(() => [
  { id: 'chat', icon: 'chat', title: t('widgets.chat'), text: t('widgets.fragenDateienWerkzeugeGis') },
  { id: 'team', icon: 'users', title: t('widgets.aiTeam'), text: t('widgets.kiMitarbeiterAnlegenAuftraege') },
  { id: 'akten', icon: 'folder', title: t('widgets.akten2'), text: t('widgets.alleErgebnisseDeinesTeams') },
  { id: 'projekte', icon: 'code', title: t('widgets.projekte'), text: t('widgets.appsDieDeinCoding') },
  { id: 'wissen', icon: 'book', title: t('widgets.wissen'), text: t('widgets.wissensdatenbankenVerschluesseltMitQuellenangaben') },
  { id: 'recherche', icon: 'radar', title: t('widgets.recherche'), text: t('widgets.osintPruefungenVonFirmen'), feature: 'osint' },
  { id: 'whatsapp', icon: 'bubbles', title: t('widgets.whatsapp'), text: t('widgets.gespraecheAuswertenEntwuerfeNur'), feature: 'whatsapp' },
  { id: 'radar', icon: 'pulse', title: t('widgets.kiRadar'), text: t('widgets.neueModelleReposUnd'), feature: 'radar' },
  { id: 'aufgaben', icon: 'tasks', title: t('widgets.aufgaben'), text: t('widgets.toDosFuerDich') },
  { id: 'auftraege', icon: 'clock', title: t('widgets.auftraege'), text: t('widgets.geplanteAufgabenDieGis') },
  { id: 'labor', icon: 'flask', title: t('widgets.labor'), text: t('widgets.lokaleKIFeintuningUnd'), lab: true },
]);

function modules() {
  return h('div', { class: 'start-modules' }, MODULES.filter((m) => !m.feature || state.features?.[m.feature]).map((m) =>
    h('a', { class: `start-module glass ${m.lab ? 'lab' : ''}`, href: `#/${m.id}` },
      h('span', { class: 'start-ico' }, icon(m.icon, 19)), h('strong', {}, m.title), h('small', {}, m.text))));
}

/** The knowledge net in small: tap a node to open it on the page, drag nodes with the mouse, wheel and swipes scroll. */
function knowledgeNet({ data }) {
  const counts = data?.counts || {};
  const host = h('div', { class: 'nz-graph', role: 'img', 'aria-label': t('widgets.netzLabel', { n: num(data?.total || 0) }) });
  const box = h('div', { class: 'nz-widget' }, host,
    h('div', { class: 'nz-widget-foot' }, ['person', 'thema', 'ort', 'ereignis', 'firma', 'datenbank'].filter((kind) => counts[kind])
      .map((kind) => h('span', {}, kindMark(kind, 12), h('b', {}, num(counts[kind])), t(`netz.kinds.${kind}`)))));
  const graph = createGraph(host, { mini: true, onSelect: (id) => { if (id) navigate(`#/netz?k=${encodeURIComponent(id)}`); } });
  graph.setData(data?.nodes || [], data?.edges || []);
  return box;
}

/** Widget → { render(ctx, vorheriger Rumpf), link: [Text, Ziel] im Kopf, needs: welche Daten (team/projects/data),
 *  space: 3D-Widget auf dunklem Weltraum-Grund, bare: ohne Kopfzeile }. */
export const RENDER = lazy(() => ({
  ki_gehirn: { render: brain, space: true, link: [t('widgets.labor'), '#/labor'] },
  wissensnetz: { render: knowledgeNet, space: true, link: [t('widgets.netz'), '#/netz'] },
  team_orbit: { render: orbit, space: true, link: [t('widgets.team'), '#/team'] },
  kosten_3d: { render: landscape, space: true, link: [t('widgets.verbrauch'), '#/verbrauch'] },
  wissen_galaxie: { render: galaxy, space: true, link: [t('widgets.wissen'), '#/wissen'] },
  netz_3d: { render: network, space: true, link: [t('widgets.server'), '#/einstellungen?tab=server'] },
  firmensitz_3d: { render: site, space: true },
  lieblingskameras: { render: favCams, link: [t('widgets.alle'), '#/verkehrskameras?ansicht=merkliste'] },
  kosten_verlauf: { render: costLine, link: [t('widgets.verbrauch'), '#/verbrauch'] },
  kosten_anbieter: { render: costShare, link: [t('widgets.verbrauch'), '#/verbrauch'] },
  aufgaben_status: { render: taskDonut, link: [t('widgets.aufgaben'), '#/aufgaben'] },
  aktivitaet: { render: activity, link: [t('widgets.chats'), '#/chat'] },
  akten_verlauf: { render: aktenBars, link: [t('widgets.akten2'), '#/akten'] },
  wissen_umfang: { render: knowledge, link: [t('widgets.wissen'), '#/wissen'] },
  radar_trend: { render: radarBars, link: [t('widgets.radar'), '#/radar'] },
  kennzahlen: { render: kpis },
  begruessung: { render: hello, needs: 'team', bare: true },
  team: { render: teamList, needs: 'team', link: [t('widgets.zumTeam'), '#/team'] },
  akten: { render: aktenList, needs: 'team', link: [t('widgets.alleAkten'), '#/akten'] },
  im_blick: { render: watchList, needs: 'team', link: [t('widgets.akten2'), '#/akten'] },
  projekte: { render: projectList, needs: 'projects', link: [t('widgets.alleProjekte'), '#/projekte'] },
  leitstand: { render: running },
  meine_aufgaben: { render: myTasks, link: [t('widgets.alle'), '#/aufgaben'] },
  adventskalender: { render: advent, link: [t('common.open'), '#/weihnachten'] },
  module: { render: modules, needs: 'none' },
}));

/** Ändert sich der Rumpf, wenn diese Daten neu kommen? (3D-Szenen nur neu bauen, wenn sich wirklich etwas ändert.) */
export function signature(widgetId, ctx) {
  const spec = RENDER[widgetId] || {};
  if (spec.needs === 'none') return 'fest';
  if (spec.needs === 'team') {
    const team = ctx.team || {};
    if (widgetId === 'begruessung') return JSON.stringify([team.compute?.lokal, team.compute?.model, team.tasks?.length, team.unread]);
    if (widgetId === 'team') return JSON.stringify((team.agents || []).map((a) => [a.id, a.name, statusOf(a), doingText(a), a.current?.progress]));
    if (widgetId === 'akten') return JSON.stringify((team.akten || []).slice(0, 6).map((a) => [a.id, a.read, a.new_count]));
    return JSON.stringify((team.watches || []).map((w) => [w.id, w.enabled, w.running, w.next_run]));
  }
  if (spec.needs === 'projects') return JSON.stringify((ctx.projects || []).map((p) => [p.id, p.updated_at, p.running?.id, p.auto, p.open_questions, p.live?.running]));
  return JSON.stringify(ctx.data ?? null);
}
