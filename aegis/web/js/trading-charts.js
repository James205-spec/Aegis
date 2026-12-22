// Graphen der Trading-Seite – reines SVG, eine Achse je Graph, dünne Linien, Tooltips beim Darüberfahren/Tippen.
// Farben: Reihen über die geprüfte Palette (--series-*), Gewinn/Verlust über --ok/--danger, immer mit Vorzeichen.
// i18n: all texts from the catalog
import { h } from './ui.js';
import { locale, t } from './i18n.js';

const NS = 'http://www.w3.org/2000/svg';
function s(tag, attrs = {}, ...kids) {
  const el = document.createElementNS(NS, tag);
  for (const [k, v] of Object.entries(attrs)) if (v !== null && v !== undefined) el.setAttribute(k, v);
  kids.flat().forEach((k) => k && el.append(k));
  return el;
}

export const usd = (v, digits = 2) => `${(v ?? 0) < 0 ? '−' : ''}${Math.abs(v ?? 0).toLocaleString(locale(), { minimumFractionDigits: digits, maximumFractionDigits: digits })} $`;
export const signed = (v, digits = 2) => `${(v ?? 0) > 0 ? '+' : ''}${usd(v, digits)}`;
const time = (ts) => new Date(ts * 1000).toLocaleString(locale(), { day: '2-digit', month: '2-digit', hour: '2-digit', minute: '2-digit' });

function nice(max) {
  if (max <= 0) return 1;
  const p = 10 ** Math.floor(Math.log10(max));
  return [1, 2, 2.5, 5, 10].map((f) => f * p).find((v) => v >= max) || max;
}

/** Rahmen mit Tooltip: liefert { wrap, tip(show, html, x, y) } */
function frame(svg, label) {
  const tipEl = h('div', { class: 'tr-tip', hidden: true });
  const wrap = h('div', { class: 'tr-chart', role: 'img', 'aria-label': label }, svg, tipEl);
  const tip = (show, lines = [], x = 0, y = 0) => {
    if (!show) { tipEl.hidden = true; return; }
    tipEl.replaceChildren(...lines.map((l, i) => (i === 0 ? h('strong', {}, l) : h('span', {}, l))));
    tipEl.hidden = false;
    const box = wrap.getBoundingClientRect();
    const left = Math.min(Math.max(x - box.left + 12, 4), box.width - tipEl.offsetWidth - 4);
    tipEl.style.left = `${left}px`;
    tipEl.style.top = `${Math.max(y - box.top - tipEl.offsetHeight - 10, 0)}px`;
  };
  return { wrap, tip };
}

// Breite der Zeichenfläche: auf dem Handy so breit wie der Bildschirm, damit Beschriftungen nicht auf 6 px schrumpfen.
// Auf dem Rechner gibt die Seite die echte Breite der Kachel mit (width), damit Schrift überall gleich groß bleibt.
const chartW = (width) => Math.round(width || (typeof window !== 'undefined' && window.innerWidth < 760 ? Math.max(300, window.innerWidth - 44) : 720));

function empty(text) {
  return h('div', { class: 'tr-empty' }, text);
}

/** Kontowert über die Zeit – Fläche + Linie, gestrichelte Startlinie, Fadenkreuz mit Tooltip. */
export function equityChart(points, start, { height = 220, width } = {}) {
  if (!points.length) return empty(t('tcharts.nochKeinVerlaufStarte'));
  const W = chartW(width); const H = height; const padL = 52; const padR = 10; const padT = 12; const padB = 24;
  const xs = points.map((p) => p.ts); const ys = points.map((p) => p.wert_usd).concat([start]);
  const x0 = Math.min(...xs); const x1 = Math.max(...xs, x0 + 1);
  let lo = Math.min(...ys); let hi = Math.max(...ys);
  const pad = Math.max((hi - lo) * 0.12, start * 0.02, 1); lo -= pad; hi += pad;
  const X = (tv) => padL + (W - padL - padR) * (tv - x0) / (x1 - x0);
  const Y = (v) => padT + (H - padT - padB) * (1 - (v - lo) / (hi - lo));
  const svg = s('svg', { viewBox: `0 0 ${W} ${H}`, class: 'tr-svg' });
  for (let i = 0; i <= 3; i += 1) {
    const v = lo + (hi - lo) * (i / 3);
    svg.append(s('line', { x1: padL, x2: W - padR, y1: Y(v), y2: Y(v), class: 'tr-gridline' }),
      s('text', { x: padL - 6, y: Y(v) + 4, class: 'tr-axis', 'text-anchor': 'end' }, usd(v, v >= 100 ? 0 : 2)));
  }
  const up = points[points.length - 1].wert_usd >= start;
  const line = points.map((p, i) => `${i ? 'L' : 'M'}${X(p.ts).toFixed(1)},${Y(p.wert_usd).toFixed(1)}`).join('');
  svg.append(s('path', { d: `${line}L${X(x1)},${H - padB}L${X(x0)},${H - padB}Z`, class: `tr-area ${up ? 'up' : 'down'}` }),
    s('line', { x1: padL, x2: W - padR, y1: Y(start), y2: Y(start), class: 'tr-start' }),
    s('text', { x: W - padR, y: Y(start) - 5, class: 'tr-axis', 'text-anchor': 'end' }, t('tcharts.start', { usd: usd(start, 0) })),
    s('path', { d: line, class: `tr-line ${up ? 'up' : 'down'}` }));
  [0, 0.5, 1].forEach((f) => {
    const tv = x0 + (x1 - x0) * f;
    svg.append(s('text', { x: X(tv), y: H - 6, class: 'tr-axis', 'text-anchor': f === 0 ? 'start' : f === 1 ? 'end' : 'middle' }, time(tv)));
  });
  const cross = s('line', { y1: padT, y2: H - padB, class: 'tr-cross', visibility: 'hidden' });
  const dot = s('circle', { r: 5, class: `tr-dot ${up ? 'up' : 'down'}`, visibility: 'hidden' });
  const hit = s('rect', { x: padL, y: padT, width: W - padL - padR, height: H - padT - padB, class: 'tr-hit' });
  svg.append(cross, dot, hit);
  const { wrap, tip } = frame(svg, t('tcharts.kontowertUeberDieZeit'));
  const move = (ev) => {
    const box = svg.getBoundingClientRect();
    const tv = x0 + ((ev.clientX - box.left) / box.width * W - padL) / (W - padL - padR) * (x1 - x0);
    let best = points[0];
    for (const p of points) if (Math.abs(p.ts - tv) < Math.abs(best.ts - tv)) best = p;
    cross.setAttribute('x1', X(best.ts)); cross.setAttribute('x2', X(best.ts)); cross.setAttribute('visibility', 'visible');
    dot.setAttribute('cx', X(best.ts)); dot.setAttribute('cy', Y(best.wert_usd)); dot.setAttribute('visibility', 'visible');
    tip(true, [time(best.ts), t('tcharts.kontowert', { usd: usd(best.wert_usd) }), t('tcharts.freiInPositionen', { usd: usd(best.frei_usd), usd2: usd(best.offen_usd) }),
      t('tcharts.seitStart', { signed: signed(best.wert_usd - start) })], ev.clientX, ev.clientY);
  };
  hit.addEventListener('pointermove', move);
  hit.addEventListener('pointerdown', move);
  hit.addEventListener('pointerleave', () => { tip(false); cross.setAttribute('visibility', 'hidden'); dot.setAttribute('visibility', 'hidden'); });
  return wrap;
}

/** Ergebnis je Trade oder je Tag – Säulen nach oben (Gewinn) und unten (Verlust) von der Nulllinie. */
export function pnlBars(items, { label = t('tcharts.ergebnisJeTrade'), height = 200, width } = {}) {
  if (!items.length) return empty(t('tcharts.nochKeineAbgeschlossenenTrades'));
  const W = chartW(width); const H = height; const padL = 46; const padT = 10; const padB = 18;
  const max = nice(Math.max(...items.map((d) => Math.abs(d.value)), 0.01));
  const mid = padT + (H - padT - padB) / 2;
  const Y = (v) => mid - (H - padT - padB) / 2 * (v / max);
  const step = (W - padL) / items.length; const bw = Math.max(2, Math.min(28, step - 2));
  const svg = s('svg', { viewBox: `0 0 ${W} ${H}`, class: 'tr-svg' });
  [-max, 0, max].forEach((v) => svg.append(s('line', { x1: padL, x2: W, y1: Y(v), y2: Y(v), class: v === 0 ? 'tr-zero' : 'tr-gridline' }),
    s('text', { x: padL - 6, y: Y(v) + 4, class: 'tr-axis', 'text-anchor': 'end' }, signed(v, max >= 10 ? 0 : 2))));
  const { wrap, tip } = frame(svg, label);
  items.forEach((d, i) => {
    const x = padL + i * step + (step - bw) / 2;
    const top = Math.min(Y(d.value), mid); const hgt = Math.max(Math.abs(Y(d.value) - mid), d.value ? 2 : 0);
    const r = Math.min(4, bw / 2, hgt);
    const path = d.value >= 0
      ? `M${x},${mid} V${top + r} Q${x},${top} ${x + r},${top} H${x + bw - r} Q${x + bw},${top} ${x + bw},${top + r} V${mid}Z`
      : `M${x},${mid} V${mid + hgt - r} Q${x},${mid + hgt} ${x + r},${mid + hgt} H${x + bw - r} Q${x + bw},${mid + hgt} ${x + bw},${mid + hgt - r} V${mid}Z`;
    svg.append(s('path', { d: path, class: `tr-bar ${d.value >= 0 ? 'up' : 'down'}` }));
    const hit = s('rect', { x: padL + i * step, y: padT, width: step, height: H - padT - padB, class: 'tr-hit' });
    const show = (ev) => tip(true, [d.title, signed(d.value), ...(d.lines || [])], ev.clientX, ev.clientY);
    hit.addEventListener('pointerenter', show); hit.addEventListener('pointerdown', show);
    hit.addEventListener('pointerleave', () => tip(false));
    svg.append(hit);
  });
  return wrap;
}

/** Gestapelte Säulen (z. B. Sicherheitswert 0–100 nach Entscheidung). keys: [{key, label, color}] */
export function stackedBars(buckets, keys, { xLabel = (b) => b.label, height = 190, label = '', width } = {}) {
  const total = buckets.reduce((sum, b) => sum + keys.reduce((a, k) => a + (b[k.key] || 0), 0), 0);
  if (!total) return empty(t('tcharts.nochKeineKandidatenGeprueft'));
  const W = chartW(width); const H = height; const padL = 34; const padT = 8; const padB = 22;
  const max = nice(Math.max(...buckets.map((b) => keys.reduce((a, k) => a + (b[k.key] || 0), 0))));
  const step = (W - padL) / buckets.length; const bw = Math.min(48, step - 6);
  const Y = (v) => padT + (H - padT - padB) * (1 - v / max);
  const svg = s('svg', { viewBox: `0 0 ${W} ${H}`, class: 'tr-svg' });
  [0, max / 2, max].forEach((v) => svg.append(s('line', { x1: padL, x2: W, y1: Y(v), y2: Y(v), class: 'tr-gridline' }),
    s('text', { x: padL - 6, y: Y(v) + 4, class: 'tr-axis', 'text-anchor': 'end' }, String(Math.round(v)))));
  const { wrap, tip } = frame(svg, label);
  buckets.forEach((b, i) => {
    const x = padL + i * step + (step - bw) / 2;
    let acc = 0;
    keys.forEach((k, ki) => {
      const v = b[k.key] || 0;
      if (!v) return;
      const y1 = Y(acc + v); const y0 = Y(acc);
      const gap = acc > 0 ? 2 : 0;  // 2px Abstand zwischen Segmenten
      const isTop = !keys.slice(ki + 1).some((kk) => b[kk.key]);
      const hgt = Math.max(y0 - y1 - gap, 1); const r = isTop ? Math.min(4, bw / 2, hgt) : 0;
      svg.append(s('path', { d: `M${x},${y1 + hgt} V${y1 + r} Q${x},${y1} ${x + r},${y1} H${x + bw - r} Q${x + bw},${y1} ${x + bw},${y1 + r} V${y1 + hgt}Z`, fill: k.color, class: 'tr-seg' }));
      acc += v;
    });
    svg.append(s('text', { x: x + bw / 2, y: H - 6, class: 'tr-axis', 'text-anchor': 'middle' }, xLabel(b)));
    const hit = s('rect', { x: padL + i * step, y: padT, width: step, height: H - padT - padB, class: 'tr-hit' });
    const show = (ev) => tip(true, [t('tcharts.sicherheit', { xLabel: xLabel(b) }), ...keys.map((k) => `${k.label}: ${b[k.key] || 0}`)], ev.clientX, ev.clientY);
    hit.addEventListener('pointerenter', show); hit.addEventListener('pointerdown', show);
    hit.addEventListener('pointerleave', () => tip(false));
    svg.append(hit);
  });
  return h('div', {}, wrap, legend(keys));
}

export function legend(keys) {
  return h('div', { class: 'tr-legend' }, keys.map((k) => h('span', {}, h('i', { style: { background: k.color } }), k.label)));
}

/** Ring mit Anteilen (≤ 5 Teile), Wert in der Mitte, Legende mit Zahlen daneben. */
export function donut(parts, { center = '', sub = '' } = {}) {
  const total = parts.reduce((a, p) => a + p.value, 0);
  if (!total) return empty(t('tcharts.nochNichtsZuZeigen'));
  const R = 62; const r = 44; const C = 80;
  const svg = s('svg', { viewBox: '0 0 160 160', class: 'tr-donut' });
  let a0 = -Math.PI / 2;
  const { wrap, tip } = frame(svg, t('tcharts.anteile'));
  parts.filter((p) => p.value).forEach((p) => {
    const frac = p.value / total; const a1 = a0 + frac * Math.PI * 2 - (frac < 1 ? 0.03 : 0);
    const large = a1 - a0 > Math.PI ? 1 : 0;
    const pt = (rad, a) => `${C + rad * Math.cos(a)},${C + rad * Math.sin(a)}`;
    const d = frac >= 0.999
      ? `M${C},${C - R} A${R},${R} 0 1 1 ${C - 0.01},${C - R} L${C - 0.01},${C - r} A${r},${r} 0 1 0 ${C},${C - r}Z`
      : `M${pt(R, a0)} A${R},${R} 0 ${large} 1 ${pt(R, a1)} L${pt(r, a1)} A${r},${r} 0 ${large} 0 ${pt(r, a0)}Z`;
    const seg = s('path', { d, fill: p.color, class: 'tr-seg' });
    const show = (ev) => tip(true, [p.label, `${p.value} (${Math.round(frac * 100)} %)`], ev.clientX, ev.clientY);
    seg.addEventListener('pointerenter', show); seg.addEventListener('pointerdown', show);
    seg.addEventListener('pointerleave', () => tip(false));
    svg.append(seg);
    a0 = a1 + (frac < 1 ? 0.03 : 0);
  });
  svg.append(s('text', { x: C, y: C + 2, class: 'tr-donut-big', 'text-anchor': 'middle' }, center),
    s('text', { x: C, y: C + 20, class: 'tr-axis', 'text-anchor': 'middle' }, sub));
  return h('div', { class: 'tr-donut-row' }, wrap,
    h('ul', { class: 'tr-donut-keys' }, parts.map((p) => h('li', {}, h('i', { style: { background: p.color } }), h('span', {}, p.label), h('strong', {}, String(p.value))))));
}

/** Waagerechte Balken mit Zahl daneben (z. B. Ausstiegsgründe). */
export function hbars(rows, { color = 'var(--series-1)', format = String } = {}) {
  if (!rows.length) return empty(t('tcharts.nochKeineDaten'));
  const max = Math.max(...rows.map((r) => r.value), 1);
  return h('ul', { class: 'tr-hbars' }, rows.map((r) => h('li', { title: `${r.label}: ${format(r.value)}` },
    h('span', { class: 'tr-hbar-label' }, r.label),
    h('span', { class: 'tr-hbar-track' }, h('i', { style: { width: `${(r.value / max) * 100}%`, background: r.color || color } })),
    h('strong', {}, format(r.value)))));
}

/** Auslastung einer Grenze als Halbkreis – grün bis 60 %, gelb bis 85 %, rot darüber; Wert und Grenze als Text. */
export function gauge(value, max, { label, text }) {
  const frac = Math.max(0, Math.min(1, max ? value / max : 0));
  const level = frac >= 0.85 ? 'hot' : frac >= 0.6 ? 'mid' : 'ok';
  const arc = (f) => { const a = Math.PI * (1 - f); return `${60 + 46 * Math.cos(a)},${60 - 46 * Math.sin(a)}`; };
  const svg = s('svg', { viewBox: '0 0 120 70', class: 'tr-gauge-svg', role: 'img', 'aria-label': `${label}: ${text}` },
    s('path', { d: `M14,60 A46,46 0 0 1 106,60`, class: 'tr-gauge-track' }),
    frac > 0 ? s('path', { d: `M14,60 A46,46 0 0 1 ${arc(frac)}`, class: `tr-gauge-fill ${level}` }) : null,
    s('text', { x: 60, y: 56, class: 'tr-gauge-val', 'text-anchor': 'middle' }, `${Math.round(frac * 100)} %`));
  return h('div', { class: 'tr-gauge' }, svg, h('strong', {}, label), h('small', { class: 'muted' }, text));
}

/** Zeitleiste: Posts der beobachteten Konten (Rauten) und Käufe (Punkte: grün = Gewinn, rot = Verlust, blau = offen). */
export function timeline(signals, positions, { height = 120, width } = {}) {
  const items = [...signals.map((x) => x.ts), ...positions.map((p) => p.geoeffnet)];
  if (!items.length) return empty(t('tcharts.nochKeinePostsOder'));
  const W = chartW(width); const H = height; const padL = 10; const padR = 10;
  const t0 = Math.min(...items); const t1 = Math.max(...items, t0 + 60);
  const X = (tv) => padL + (W - padL - padR) * (tv - t0) / (t1 - t0);
  const svg = s('svg', { viewBox: `0 0 ${W} ${H}`, class: 'tr-svg' },
    s('line', { x1: padL, x2: W - padR, y1: 34, y2: 34, class: 'tr-gridline' }),
    s('line', { x1: padL, x2: W - padR, y1: 80, y2: 80, class: 'tr-gridline' }),
    s('text', { x: padL, y: 18, class: 'tr-axis' }, t('tcharts.posts')), s('text', { x: padL, y: 64, class: 'tr-axis' }, t('tcharts.kaeufe')));
  const { wrap, tip } = frame(svg, t('tcharts.postsUndKaeufeAuf'));
  const bind = (el, lines) => {
    const show = (ev) => tip(true, lines, ev.clientX, ev.clientY);
    el.addEventListener('pointerenter', show); el.addEventListener('pointerdown', show);
    el.addEventListener('pointerleave', () => tip(false));
  };
  signals.forEach((x) => {
    const cx = X(x.ts);
    const el = s('path', { d: `M${cx},26 l8,8 -8,8 -8,-8Z`, class: 'tr-signal' });
    bind(el, [`@${x.konto} · ${time(x.ts)}`, `„${(x.text || '').slice(0, 90)}“`, t('tcharts.stichwort', { stichwort: x.stichwort })]);
    svg.append(el);
  });
  positions.forEach((p) => {
    const cls = p.status !== 'geschlossen' ? 'open' : p.pnl_usd >= 0 ? 'up' : 'down';
    const el = s('circle', { cx: X(p.geoeffnet), cy: 80, r: 6, class: `tr-buy ${cls}` });
    bind(el, [`${p.symbol} · ${time(p.geoeffnet)}`, p.status === 'geschlossen' ? t('tcharts.ergebnis', { signed: signed(p.pnl_usd) }) : t('tcharts.open'), p.signal ? t('tcharts.signal', { signal: p.signal }) : t('tcharts.ohneSignal')]);
    svg.append(el);
  });
  [0, 0.5, 1].forEach((f) => svg.append(s('text', { x: X(t0 + (t1 - t0) * f), y: H - 6, class: 'tr-axis', 'text-anchor': f === 0 ? 'start' : f === 1 ? 'end' : 'middle' }, time(t0 + (t1 - t0) * f))));
  return wrap;
}

/** Kurs seit dem Kauf mit Einstieg, Stop-Loss und Take-Profit als Linien (aus Einstieg, Höchst- und letztem Kurs). */
export function positionBar(p, cfg) {
  const entry = p.einstieg; const last = p.letzter || entry; const peak = p.hoechst || entry;
  const sl = entry * (1 - cfg.stop_loss_pct / 100); const tp = entry * (1 + cfg.take_profit_pct / 100);
  const lo = Math.min(sl, last) * 0.95; const hi = Math.max(tp, peak, last) * 1.03;
  const X = (v) => `${((v - lo) / (hi - lo)) * 100}%`;
  const change = (last / entry - 1) * 100;
  return h('div', { class: 'tr-posbar', title: t('tcharts.stopLossEinstiegTake', { usd: usd(sl, 8), usd2: usd(tp, 8) }) },
    h('span', { class: 'tr-posbar-zone loss', style: { left: '0', width: X(entry) } }),
    h('span', { class: 'tr-posbar-zone gain', style: { left: X(entry), right: '0' } }),
    h('i', { class: 'tr-mark sl', style: { left: X(sl) } }), h('i', { class: 'tr-mark entry', style: { left: X(entry) } }),
    h('i', { class: 'tr-mark tp', style: { left: X(tp) } }), h('i', { class: 'tr-mark peak', style: { left: X(peak) } }),
    h('b', { class: `tr-now ${change >= 0 ? 'up' : 'down'}`, style: { left: X(last) } }));
}

/** Tempo: Sniper gegen Mensch – gestapelte Abschnitte (Erkennen, Prüfen, Ketten-Scan, KI, Senden) auf derselben
 *  Sekundenskala wie der Mensch. Zahlen stehen daneben, die Farben erklärt die Legende darunter. */
export function tempoBars(rows, mensch) {
  const PARTS = [['erkennen_s', t('tcharts.erkennen'), 'var(--series-1)'], ['pruefen_s', t('tcharts.pruefen'), 'var(--series-3)'],
    ['kette_s', t('tcharts.kettenScan'), 'var(--series-2)'], ['ki_s', 'KI', 'var(--series-4)'], ['senden_s', t('tcharts.sendenLanden'), 'var(--series-5)']];
  const max = Math.max(mensch, ...rows.map((r) => r.gesamt), 1);
  const sec = (v) => `${v.toLocaleString(locale(), { maximumFractionDigits: v < 10 ? 2 : 0 })} s`;
  const line = (label, segs, total) => h('li', { title: `${label}: ${sec(total)}` },
    h('span', { class: 'tr-hbar-label' }, label),
    h('span', { class: 'tr-tempo-track' }, segs.filter((x) => x.v > 0).map((x) => h('i', { style: { width: `${(x.v / max) * 100}%`, background: x.c }, title: `${x.l}: ${sec(x.v)}` }))),
    h('strong', {}, sec(total)));
  return h('div', {},
    h('ul', { class: 'tr-hbars tr-tempo' },
      rows.map((r) => line(r.label, PARTS.map(([k, l, c]) => ({ v: r[k] || 0, l, c })), r.gesamt)),
      line(t('tcharts.menschMitApp'), [{ v: mensch, l: t('tcharts.sehenPruefenTippen'), c: 'var(--series-7)' }], mensch)),
    legend(PARTS.filter(([k]) => rows.some((r) => (r[k] || 0) > 0)).map(([, label, color]) => ({ label, color })).concat([{ label: t('tcharts.mensch'), color: 'var(--series-7)' }])));
}
