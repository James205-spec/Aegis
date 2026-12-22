// i18n: all texts from the catalog
// New training examples from a teacher model (roadmap T6): the dialog, the running state and the report on the dataset page.
import { get, post } from '../api.js';
import { h, icon, modal, num, relTime, toast } from '../ui.js';
import { t, tn } from '../i18n.js';

const REASONS = ['aehnlich', 'format', 'sprache', 'laenge', 'geheimnis', 'echo'];
const plain = (spec) => (spec || '').replace(/^[^:]+:/, '');

export async function teacherDialog(ds, onStarted) {
  const { teachers } = await get('/finetune/teachers');
  const usable = teachers.filter((x) => x.id !== 'ohne' && !x.id.startsWith('demo:') && (!ds.sensitive || x.local));
  if (!usable.length) {
    modal({ title: t('teacher.title'), sheetClass: 'ft-modal', body: [h('p', { class: 'muted' }, t(ds.sensitive ? 'teacher.noneLocal' : 'teacher.none'))],
      actions: [{ label: t('common.close') }] });
    return;
  }
  const model = h('select', {}, usable.map((x) => h('option', { value: x.id }, x.local ? x.label : `${x.label} – ${t('teacher.cloud')}`)));
  model.value = usable.some((x) => x.id === ds.teacher) ? ds.teacher : (usable.find((x) => x.local) || usable[0]).id;
  const count = h('input', { type: 'number', min: 1, max: 1000, value: 50, inputmode: 'numeric' });
  const fresh = h('input', { type: 'checkbox', checked: true });
  const harder = h('input', { type: 'checkbox', checked: true });
  const review = h('input', { type: 'checkbox' });
  const note = h('div', { class: 'callout', role: 'note' });
  const drawNote = () => {
    const chosen = usable.find((x) => x.id === model.value);
    note.className = `callout tm-note ${chosen.local ? 'local' : 'warn'}`;
    note.replaceChildren(icon(chosen.local ? 'shield' : 'alert', 16), h('span', {}, chosen.local ? t('teacher.localNote') : t('teacher.cloudNote', { name: chosen.label.split(':')[0] })));
  };
  model.addEventListener('change', drawNote);
  drawNote();
  const check = (input, key) => h('label', { class: 'ft-check' }, input, h('span', {}, h('strong', {}, t(`teacher.${key}`)), h('small', {}, t(`teacher.${key}Hint`))));
  modal({
    title: t('teacher.title'), sheetClass: 'ft-modal',
    body: [h('div', { class: 'tm-form' }, h('p', { class: 'muted' }, t('teacher.intro')),
      h('label', { class: 'field' }, h('span', { class: 'field-label' }, t('teacher.model')), model), note,
      h('label', { class: 'field' }, h('span', { class: 'field-label' }, t('teacher.count')), count),
      check(fresh, 'new'), check(harder, 'harder'), check(review, 'review'),
      h('p', { class: 'field-help' }, t('teacher.filterNote')))],
    actions: [{ label: t('common.cancel') }, { label: t('teacher.start'), kind: 'primary', run: async () => {
      onStarted(await post(`/finetune/datasets/${ds.id}/synthesize`, {
        count: Number(count.value) || 50, teacher: model.value, review: review.checked,
        methods: [fresh.checked ? 'neu' : '', harder.checked ? 'schwerer' : ''].filter(Boolean) }));
    } }],
  });
}

// While the teacher writes: how many, how much was sorted out, and a way to stop.
export function teacherProgress(ds, onStopped) {
  const p = ds.progress || {};
  return h('div', { class: 'ft-gen glass' }, h('span', { class: 'spinner' }),
    h('div', {}, h('strong', {}, t('teacher.running', { n: num(p.done || 0), total: num(p.total || 0) })),
      h('small', {}, p.checked ? t('teacher.runningDetail', { name: plain(p.teacher), rejected: num(p.rejected || 0) }) : t('teacher.waiting', { name: plain(p.teacher) })),
      h('div', { class: 'ft-progress' }, h('i', { style: { width: `${p.total ? (100 * p.done) / p.total : 0}%` } }))),
    h('button', { class: 'btn small', type: 'button', onClick: async (event) => {
      event.currentTarget.disabled = true;
      try { onStopped(await post(`/finetune/datasets/${ds.id}/synthesize/stop`, {})); toast(t('teacher.stopped')); } catch (error) { toast(error.message, 'error'); }
    } }, icon('stop', 13), t('teacher.stop')));
}

export function teacherPanel(ds) {
  const r = ds.sources?.lehrer;
  if (!r || ds.generating) return null;
  const sorted = REASONS.filter((key) => r.rejected?.[key]).map((key) => `${num(r.rejected[key])} ${t(`teacher.reason.${key}`)}`);
  return h('details', { class: 'panel glass ft-web' },
    h('summary', {}, icon('spark', 15), tn('teacher.report', r.added, { name: plain(r.teacher) }), h('span', { class: 'muted' }, ` · ${relTime(r.at)}`)),
    h('ul', { class: 'ft-web-list' },
      h('li', {}, icon('check', 13), h('span', {}, t('teacher.diversity', { n: r.diversity })), h('small', {}, t('teacher.diversityHint'))),
      sorted.length ? h('li', {}, icon('x', 13), h('span', {}, t('teacher.sortedOut', { n: num(Object.values(r.rejected).reduce((a, b) => a + b, 0)), checked: num(r.checked) })), h('small', {}, sorted.join(' · '))) : null,
      r.blocked ? h('li', {}, icon('alert', 13), h('span', {}, tn('teacher.blocked', r.blocked)), h('small', {}, t('teacher.blockedHint'))) : null,
      r.held_back ? h('li', {}, icon('shield', 13), h('span', {}, tn('teacher.heldBack', r.held_back)), h('small', {}, t('teacher.heldBackHint'))) : null));
}
