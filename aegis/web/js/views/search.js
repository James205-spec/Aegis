// i18n: all texts from the catalog
// Settings search of the autopilot (roadmap T18): every trial run by learning rate and points, what each setting is worth, table.
import { h, icon } from '../ui.js';
import { locale, t, tn } from '../i18n.js';
import { span } from './night.js';

const W = 640; const H = 250; const LEFT = 40; const RIGHT = 14; const TOP = 14; const BOTTOM = 40;
const NS = 'http://www.w3.org/2000/svg';
const number = (v, digits = 0) => Number(v).toLocaleString(locale(), { maximumFractionDigits: digits });
const rate = (v) => { const [m, e] = Number(v).toExponential(1).split('e'); return `${number(m, 1)}e${e}`; };

function s(tag, attrs = {}, ...children) {
  const node = document.createElementNS(NS, tag);
  Object.entries(attrs).forEach(([key, value]) => { if (value != null) node.setAttribute(key, value); });
  node.append(...children.filter((c) => c != null));
  return node;
}

const result = (r) => (r.status !== 'fertig' ? (r.cut ? t('search.cut') : r.status_label)
  : r.score != null ? t('search.points', { n: number(r.score) }) : t('search.loss', { n: number(r.loss, 3) }));

/** Steps of about a quarter of the range on clean numbers. */
function ticks(low, high) {
  const raw = (high - low) / 4 || 1;
  const power = 10 ** Math.floor(Math.log10(raw));
  const step = [1, 2, 5, 10].map((m) => m * power).find((v) => v >= raw);
  const first = Math.ceil(low / step - 1e-9) * step;
  return Array.from({ length: 8 }, (_, i) => first + i * step).filter((v) => v <= high + step * 1e-6);
}

function plot(search, tip) {
  const useScore = search.trials.some((r) => r.score != null);
  const done = search.trials.filter((r) => r.status === 'fertig' && (useScore ? r.score : r.loss) != null);
  if (!done.length) return h('p', { class: 'muted' }, t('search.waiting'));
  const values = done.map((r) => (useScore ? r.score : r.loss));
  const pad = Math.max((Math.max(...values) - Math.min(...values)) * 0.18, useScore ? 5 : 0.02);
  const low = Math.max(0, Math.min(...values) - pad); const high = useScore ? Math.min(103, Math.max(...values) + pad) : Math.max(...values) + pad;
  const x = (v) => LEFT + ((Math.log(v) - Math.log(search.low)) / (Math.log(search.high) - Math.log(search.low))) * (W - LEFT - RIGHT);
  const y = (v) => TOP + (1 - (v - low) / (high - low)) * (H - TOP - BOTTOM);
  const svg = s('svg', { viewBox: `0 0 ${W} ${H}`, class: 'hs-plot', role: 'img', 'aria-label': t('search.chart') });
  ticks(low, Math.min(high, useScore ? 100 : high)).forEach((v) => svg.append(s('line', { class: 'grid', x1: LEFT, x2: W - RIGHT, y1: y(v), y2: y(v) }),
    s('text', { x: LEFT - 8, y: y(v) + 4, 'text-anchor': 'end' }, number(v, useScore ? 0 : 3))));
  [0.125, 0.5, 2, 8].forEach((factor, i, all) => svg.append(s('text', { x: x(search.planned * factor), y: H - BOTTOM + 18, 'text-anchor': i === 0 ? 'start' : i === all.length - 1 ? 'end' : 'middle' }, rate(search.planned * factor))));
  svg.append(s('line', { class: 'planned', x1: x(search.planned), x2: x(search.planned), y1: TOP, y2: H - BOTTOM }),
    s('text', { x: x(search.planned), y: H - BOTTOM + 18, 'text-anchor': 'middle' }, t('search.planned')),
    s('text', { class: 'name', x: W - RIGHT, y: H - 4, 'text-anchor': 'end' }, t('search.axisX')));
  [...done].sort((a, b) => a.won - b.won).forEach((r) => {  // the winner lies on top
    const n = search.trials.indexOf(r) + 1;
    const cx = x(r.learning_rate); const cy = y(useScore ? r.score : r.loss);
    const dot = s('g', { class: `dot ${r.won ? 'won' : ''}`, tabindex: 0, role: 'img', 'aria-label': tip.text(r, n) },
      r.won ? s('circle', { class: 'ring', cx, cy, r: 11 }) : null, s('circle', { class: `mark r${search.ranks.indexOf(r.rank)}`, cx, cy, r: 6.5 }), s('circle', { class: 'hit', cx, cy, r: 16 }));
    dot.addEventListener('pointerenter', () => tip.show(r, n, cx / W, cy / H));
    dot.addEventListener('focus', () => tip.show(r, n, cx / W, cy / H));
    dot.addEventListener('pointerleave', tip.hide);
    dot.addEventListener('blur', tip.hide);
    svg.append(dot);
  });
  return h('div', { class: 'hs-chart' }, h('small', { class: 'hs-axis' }, t(useScore ? 'search.axisY' : 'search.axisLoss')), h('div', { class: 'hs-stage' }, svg, tip.node),
    h('div', { class: 'hs-legend' }, h('span', {}, t('search.rankLegend')), search.ranks.map((rank, i) => h('span', {}, h('i', { class: `r${i}` }), number(rank))),
      done.some((r) => r.won) ? h('span', {}, h('i', { class: 'won' }), t('search.won')) : null));
}

function tooltip() {
  const node = h('div', { class: 'hs-tip', hidden: true });
  const text = (r, n) => t('search.tip', { n, lr: rate(r.learning_rate), rank: r.rank, times: t('search.times', { n: number(r.repeats, 1) }), result: result(r) });
  return {
    node, text,
    show(r, n, left, top) { node.textContent = text(r, n); node.hidden = false; node.style.left = `${Math.min(78, Math.max(22, left * 100))}%`; node.style.top = `${top * 100}%`; node.classList.toggle('below', top < 0.35); },
    hide() { node.hidden = true; },
  };
}

export function searchPanel(search) {
  if (!search) return null;
  const running = !search.influence;
  const facts = running ? [t('search.running', { n: search.trials.length, max: search.max }), t('search.budget', { time: span(search.budget) })]
    : [tn('search.ended', search.trials.length), search.over ? t(`search.over.${search.over}`) : '', t('search.spent', { time: span(search.spent || 0) })];
  const strongest = Math.max(1, ...Object.values(search.influence || {}));
  return h('section', { class: 'ft-section hs' }, h('h2', { class: 'section-title' }, icon('shuffle', 18), t('search.title'), h('small', {}, facts.filter(Boolean).join(' · '))),
    h('div', { class: 'hs-top' }, h('div', { class: 'mg-block glass' }, plot(search, tooltip())),
      search.influence ? h('div', { class: 'mg-block glass hs-influence' }, h('h3', {}, t('search.influence')),
        [['factor', 'search.factor'], ['rank', 'search.rankHead'], ['length', 'search.length']].sort((a, b) => search.influence[b[0]] - search.influence[a[0]]).map(([key, label]) => h('div', { class: 'hs-bar' },
          h('span', {}, t(label)), h('div', {}, h('i', { style: { width: `${(100 * search.influence[key]) / strongest}%` } })), h('b', {}, number(search.influence[key], 1)))),
        h('p', { class: 'field-help' }, t('search.influenceHelp'))) : null),
    h('div', { class: 'mg-block glass hs-scroll' }, h('table', { class: 'hs-table' },
      h('thead', {}, h('tr', {}, ['no', 'lr', 'rankHead', 'length', 'result', 'computer'].map((key) => h('th', {}, t(`search.${key}`))))),
      h('tbody', {}, search.trials.map((r, i) => h('tr', { class: r.won ? 'won' : r.cut ? 'cut' : '' },
        h('td', {}, h('a', { href: `#/feintuning/training/${r.job}` }, i + 1)), h('td', {}, rate(r.learning_rate)), h('td', {}, h('i', { class: `r${search.ranks.indexOf(r.rank)}` }), r.rank), h('td', {}, t('search.times', { n: number(r.repeats, 1) })),
        h('td', {}, r.status === 'laeuft' ? h('span', { class: 'hs-now' }, h('span', { class: 'spinner' }), `${number(r.percent)} %`) : result(r), r.won ? h('span', { class: 'hs-won' }, icon('star', 12), t('search.won')) : null),
        h('td', {}, r.device_name || '–')))))));
}
