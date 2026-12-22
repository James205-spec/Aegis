// i18n: all texts from the catalog
// Reading knowledge bases before learning (roadmap T15): choice on the training page, before/after panel of a training.
import { get } from '../api.js';
import { clear, h, icon } from '../ui.js';
import { locale, t, tn } from '../i18n.js';

if (!document.getElementById('evaluation-css')) {
  document.head.append(h('link', { id: 'evaluation-css', rel: 'stylesheet', href: '/static/css/evaluation.css' }));
}

const PASSES = [0.5, 1, 2, 3];
export const READING_KEYS = ['texts', 'text_passes'];

/** Which knowledge bases the model reads first. `overrides` is the state of the page, `changed` asks for a new plan. */
export function readingField(overrides, changed) {
  const box = h('section', { class: 'panel glass rd-setup' });
  let bases = [];
  function draw(plan) {
    const chosen = new Set(overrides.texts || []);
    const texts = plan?.params?.texts;
    const toggle = (id) => {
      if (chosen.has(id)) chosen.delete(id); else chosen.add(id);
      if (chosen.size) overrides.texts = [...chosen]; else READING_KEYS.forEach((key) => delete overrides[key]);
      draw();
      changed();
    };
    clear(box, h('h3', {}, icon('book', 16), t('read.title')), h('p', { class: 'field-help' }, t('read.intro')),
      h('div', { class: 'ft-kb-list compact' }, bases.map((kb) => h('label', { class: `ft-kb ${chosen.has(kb.id) ? 'on' : ''}` },
        h('input', { type: 'checkbox', checked: chosen.has(kb.id), onChange: () => toggle(kb.id) }), icon('folder', 15),
        h('span', {}, h('strong', {}, kb.name), h('small', {}, tn('read.documents', kb.documents, { n: kb.documents.toLocaleString(locale()) })))))),
      chosen.size ? h('div', { class: 'rd-passes' }, h('span', { class: 'field-label' }, t('read.passes')),
        h('div', { class: 'segmented' }, PASSES.map((n) => h('button', {
          type: 'button', class: Number(overrides.text_passes || 2) === n ? 'active' : '', onClick: () => { overrides.text_passes = n; draw(); changed(); },
        }, `${n.toLocaleString(locale())}×`))),
        texts ? h('span', { class: 'field-help' }, t('read.plan', { steps: texts.steps.toLocaleString(locale()), passes: texts.passes.toLocaleString(locale(), { maximumFractionDigits: 1 }) })) : null) : null,
      chosen.size ? h('p', { class: 'ft-note-line' }, icon('lock', 13), t('read.privacy')) : null);
  }
  box.hidden = true;
  get('/kb').then((all) => {
    bases = (all || []).filter((kb) => (kb.documents || 0) > 0);
    box.hidden = !bases.length;
    draw();
  }).catch(() => {});
  return { box, draw };
}

/** Between how many next word parts the model hesitates (the loss as people can picture it). */
const choices = (loss) => Math.max(1, Math.round(Math.exp(Math.min(20, loss))));

export function readingPanel(job) {
  const texts = job.params?.texts;
  if (!texts) return null;
  const seen = job.progress?.vorwissen || {};
  const busy = job.status === 'laeuft' && job.phase === 'lesen';
  const rows = [['start', 'read.before'], ['gelesen', 'read.afterReading'], ['ergebnis', 'read.result']].filter(([key]) => seen[key] != null);
  const most = Math.max(...rows.map(([key]) => choices(seen[key])), 1);
  const last = seen.ergebnis ?? seen.gelesen;
  const better = last != null && seen.start != null ? choices(seen.start) / choices(last) : 0;
  return h('section', { class: 'mg-block glass rd-panel' },
    h('h3', {}, busy ? h('span', { class: 'spinner' }) : icon('book', 16), t(busy ? 'read.running' : 'read.panel', { names: texts.names.join(', ') })),
    rows.length ? h('div', { class: 'rd-rows' }, rows.map(([key, label]) => h('div', { class: `rd-row ${key}` }, h('span', {}, t(label)),
      h('i', {}, h('b', { style: { width: `${Math.max(2, (100 * choices(seen[key])) / most)}%` } })),
      h('strong', {}, choices(seen[key]).toLocaleString(locale()))))) : null,
    h('p', { class: 'field-help' }, rows.length ? t('read.rowsHelp') : t('read.waiting', { steps: texts.steps.toLocaleString(locale()) })),
    rows.length > 1 ? h('p', { class: 'rd-verdict' }, t(better >= 1.15 ? 'read.better' : 'read.same')) : null);
}
