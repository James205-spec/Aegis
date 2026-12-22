// i18n: all texts from the catalog
// A local model as judge of a training (roadmap T12): the panel on the training page, the choice of the judge, and the
// grade with its reason under every answer.
import { get, post, put } from '../api.js';
import { h, icon, modal, num, toast } from '../ui.js';
import { t, tn } from '../i18n.js';

const PARTS = ['inhalt', 'vollstaendig', 'sprache'];
const ACTIVE = ['wartet', 'laeuft'];
const scoreClass = (v) => (v == null ? '' : v >= 70 ? 'ok' : v >= 40 ? 'warn' : 'bad');

export const judgeActive = (run) => ACTIVE.includes(run?.status);

export async function judgeDialog(job, isAdmin, onStarted) {
  const { models, auto } = await get(`/finetune/jobs/${job.id}/judge`);
  if (!models.length) {
    modal({ title: t('judge.title'), sheetClass: 'ft-modal', body: [h('p', { class: 'muted' }, t('judge.none'))], actions: [{ label: t('common.close') }] });
    return;
  }
  const model = h('select', {}, models.map((m) => h('option', { value: m.name }, [m.label, m.size_gb ? `${num(m.size_gb)} GB` : '', m.base ? t('judge.isBase') : ''].filter(Boolean).join(' · '))));
  if (auto && models.some((m) => m.name === auto)) model.value = auto;
  const always = h('input', { type: 'checkbox', checked: Boolean(auto) });
  modal({
    title: t('judge.title'), sheetClass: 'ft-modal',
    body: [h('div', { class: 'tm-form' }, h('p', { class: 'muted' }, t('judge.intro')),
      h('label', { class: 'field' }, h('span', { class: 'field-label' }, t('judge.model')), model),
      h('p', { class: 'field-help' }, t('judge.modelHint')),
      isAdmin ? h('label', { class: 'ft-check' }, always, h('span', {}, h('strong', {}, t('judge.always')), h('small', {}, t('judge.alwaysHint')))) : null,
      h('div', { class: 'callout tm-note local', role: 'note' }, icon('shield', 16), h('span', {}, t('judge.localNote'))))],
    actions: [{ label: t('common.cancel') }, { label: t('judge.start'), kind: 'primary', run: async () => {
      const wanted = always.checked ? model.value : '';
      if (isAdmin && wanted !== auto) await put('/settings', { finetune_judge: wanted });
      onStarted((await post(`/finetune/jobs/${job.id}/judge`, { model: model.value })).run);
    } }],
  });
}

/** Section below the evaluation without AI. `onChange(run)` gets every new state. */
export function judgePanel(job, run, isAdmin, onChange) {
  if (job.status !== 'fertig' || !(job.result?.compare || []).some((c) => (c.expected || '').trim())) return null;
  const open = async () => { try { await judgeDialog(job, isAdmin, onChange); } catch (error) { toast(error.message, 'error'); } };
  if (judgeActive(run)) {
    return h('div', { class: 'ft-gen glass jd-run' }, h('span', { class: 'spinner' }),
      h('div', {}, h('strong', {}, run.status === 'wartet' ? t(run.auto ? 'judge.waitingAuto' : 'judge.waiting', { name: run.label }) : t('judge.running', { name: run.label, done: num(run.done), total: num(run.total) })),
        h('small', {}, t('judge.blind')),
        h('div', { class: 'ft-progress' }, h('i', { style: { width: `${run.total ? (100 * run.done) / run.total : 0}%` } }))),
      h('button', { class: 'btn small', type: 'button', onClick: async (event) => {
        event.currentTarget.disabled = true;
        try { onChange((await post(`/finetune/jobs/${job.id}/judge/stop`, {})).run); } catch (error) { toast(error.message, 'error'); }
      } }, icon('stop', 13), t('judge.stop')));
  }
  const r = run?.result || {};
  const error = run?.error ? h('div', { class: 'callout warn' }, icon('alert', 15), h('span', {}, run.error)) : null;
  if (!r.count) {
    return h('section', { class: 'jd-offer glass' }, icon('users', 22), h('div', {}, h('strong', {}, t('judge.offer')), h('p', {}, t('judge.offerText')), error),
      h('button', { class: 'btn', type: 'button', onClick: open }, icon('play', 14), t('judge.start')));
  }
  return h('section', { class: 'ft-section mt-panel jd-panel' },
    h('h2', { class: 'section-title' }, icon('users', 18), t('judge.title'), h('small', {}, t('judge.by', { name: run.label }))),
    error,
    r.control.ok ? null : h('div', { class: 'callout warn' }, icon('alert', 15), h('span', {}, t('judge.unreliable', { name: run.label }))),
    h('div', { class: 'mt-total glass' },
      h('div', { class: 'mt-score pair' }, h('strong', { class: scoreClass(r.before) }, num(r.before)), icon('chevron', 16), h('strong', { class: scoreClass(r.after) }, num(r.after)),
        h('small', { class: r.delta >= 0 ? 'ok' : 'bad' }, t('tests.delta', { n: `${r.delta >= 0 ? '+' : '−'}${Math.abs(r.delta)}` }))),
      h('div', {}, h('p', {}, r.verdict),
        h('div', { class: 'mt-parts' }, PARTS.map((key) => h('span', { class: `mt-part ${scoreClass(r.parts_after[key])}` }, t(`judge.part.${key}`), h('b', {}, `${r.parts_before[key]} → ${r.parts_after[key]} %`)))),
        h('p', { class: 'field-help' }, tn('judge.summary', r.count, { better: num(r.better), worse: num(r.worse) }), ' ', t('judge.scoring')),
        r.disagree.length ? h('p', { class: 'ft-note-line' }, icon('info', 13), tn('judge.disagree', r.disagree.length)) : null,
        r.control.ok ? h('p', { class: 'ft-note-line' }, icon('check', 13), t('judge.reliable', { right: num(r.control.right), wrong: num(r.control.wrong) })) : null,
        h('button', { class: 'btn small jd-again', type: 'button', onClick: open }, icon('refresh', 13), t('judge.again')))));
}

/** Grade and reason under one answer of the before/after comparison (side: "before" or "after"). */
export function judgeNote(run, index, side) {
  const grade = (run?.result?.rows || []).find((row) => row.index === index)?.[side];
  return grade ? h('p', { class: 'jd-note' }, h('span', {}, t('judge.note')), h('b', { class: scoreClass(grade.points) }, num(grade.points)), grade.reason ? ` ${grade.reason}` : '') : null;
}
