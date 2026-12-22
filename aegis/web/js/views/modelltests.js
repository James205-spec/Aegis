// i18n: all texts from the catalog
// Model tests (roadmap T4): fixed question sets for local models, scores side by side, and the panels that show the same
// checks before/after a training.
import { get, post } from '../api.js';
import { clear, h, icon, num, relTime, toast, whenDropdownsClosed } from '../ui.js';
import { t } from '../i18n.js';

const ACTIVE = ['wartet', 'laeuft'];
const KIND_ICON = { werkzeuge: 'tool' };
const VERDICT = { richtig: 'ok', teilweise: 'warn', falsch: 'bad' };
const scoreClass = (v) => (v == null ? '' : v >= 70 ? 'ok' : v >= 40 ? 'warn' : 'bad');
let chosen = null;

const guarded = (fn) => async (event) => {
  const button = event.currentTarget;
  button.disabled = true;
  try { await fn(); } catch (error) { toast(error.message, 'error'); }
  button.disabled = false;
};
const partChips = (parts) => h('div', { class: 'mt-parts' }, Object.entries(parts || {}).filter(([, v]) => v != null)
  .map(([key, v]) => h('span', { class: `mt-part ${scoreClass(v)}` }, t(`tests.part.${key}`), h('b', {}, `${v} %`))));

export async function testsView(page, query, poll) {
  let data = await get('/finetune/tests');
  const names = data.models.map((m) => m.name);
  const wanted = (query.get('modelle') || '').split(',').filter((name) => names.includes(name));
  const state = { models: new Set(wanted.length ? wanted : (chosen || names).filter((n) => names.includes(n))), kind: data.kinds.some((k) => k.key === query.get('art')) ? query.get('art') : data.kinds[0].key };
  const setup = h('div');
  const results = h('div', { class: 'ft-body' });
  page.append(h('a', { class: 'back', href: '#/feintuning' }, icon('chevron', 14), t('arena.back')),
    h('div', { class: 'page-head' }, h('div', {}, h('h1', {}, t('tests.title')), h('p', { class: 'muted' }, t('tests.intro')))),
    h('div', { class: 'ft-body ar' }, setup, results));

  function drawSetup() {
    if (!names.length) {
      clear(setup, h('div', { class: 'empty glass' }, icon('target', 28), h('h2', {}, t('tests.noModels')), h('p', {}, t('tests.noModelsText')),
        h('a', { class: 'btn primary', href: '#/lokal' }, t('arena.toLocal'))));
      return;
    }
    const kind = data.kinds.find((k) => k.key === state.kind);
    clear(setup, h('section', { class: 'ar-setup glass' },
      data.kinds.length > 1 ? h('div', { class: 'segmented', role: 'radiogroup' }, data.kinds.map((k) => h('button', {
        type: 'button', role: 'radio', 'aria-checked': String(k.key === state.kind), class: k.key === state.kind ? 'active' : '', onClick: () => { state.kind = k.key; drawSetup(); },
      }, icon(KIND_ICON[k.key] || 'target', 14), t(`tests.${k.key}`)))) : null,
      h('p', { class: 'mt-about' }, t(`tests.about.${state.kind}`, { n: kind.count })),
      h('div', { class: 'ar-field' }, h('span', { class: 'field-label' }, t('arena.models')),
        h('div', { class: 'filter-chips' }, data.models.map((m) => h('button', {
          type: 'button', class: `filter-chip ${state.models.has(m.name) ? 'on' : ''}`, 'aria-pressed': String(state.models.has(m.name)), title: `${m.name} · ${m.on.join(', ')}`,
          onClick: () => { if (state.models.has(m.name)) state.models.delete(m.name); else state.models.add(m.name); chosen = [...state.models]; drawSetup(); },
        }, m.trained ? icon('spark', 13) : null, m.label)))),
      h('button', { class: 'btn primary', type: 'button', disabled: !state.models.size, onClick: guarded(async () => {
        await post('/finetune/tests', { kind: state.kind, models: [...state.models] });
        data = await get('/finetune/tests');
        drawResults();
      }) }, icon('play', 15), t('tests.start'))));
  }

  function row(test, place) {
    const running = ACTIVE.includes(test.status);
    const failed = test.status === 'fehler' || test.status === 'abgebrochen';
    const main = [h('b', { class: 'ar-place' }, test.status === 'fertig' ? place : '–'),
      h('div', { class: 'ar-name' }, h('strong', {}, test.label),
        running ? h('small', { class: 'muted' }, test.status === 'wartet' ? t('tests.waiting') : t('tests.progress', { done: test.done, total: test.total }))
          : h('small', { class: failed ? 'mt-error' : 'muted' }, failed ? test.error || t('tests.stopped') : `${test.result.verdict} · ${relTime(test.finished_at)}`),
        running ? h('i', { class: 'ar-bar' }, h('i', { style: { width: `${test.total ? Math.round((100 * test.done) / test.total) : 0}%` } })) : failed ? null : partChips(test.result.parts))];
    const right = running ? h('button', { class: 'btn small', type: 'button', onClick: guarded(async () => { await post(`/finetune/tests/${test.id}/stop`); data = await get('/finetune/tests'); drawResults(); }) }, icon('stop', 13), t('tests.stop'))
      : test.status === 'fertig' ? h('span', { class: 'ar-elo' }, h('b', { class: scoreClass(test.score) }, num(test.score)), h('small', {}, t('tests.points'))) : null;
    return test.status === 'fertig' ? h('li', {}, h('a', { class: 'mt-row', href: `#/feintuning/tests/${test.id}` }, main, right, icon('chevron', 15))) : h('li', {}, h('div', { class: 'mt-row' }, main, right));
  }

  function drawResults() {
    clear(results, data.kinds.map((k) => {
      const tests = data.tests.filter((x) => x.kind === k.key).sort((a, b) => (b.status === 'fertig') - (a.status === 'fertig') || (b.score || 0) - (a.score || 0));
      if (!tests.length) return null;
      return h('section', { class: 'ft-section' }, h('h2', { class: 'section-title' }, icon(KIND_ICON[k.key] || 'target', 18), t(`tests.${k.key}`)),
        h('ol', { class: 'ar-ranking glass mt-ranking' }, tests.map((x, i) => row(x, i + 1))));
    }));
    if (!data.tests.length && names.length) clear(results, h('p', { class: 'muted small' }, t('tests.none')));
  }

  drawSetup();
  drawResults();
  poll(async () => {
    if (!data.tests.some((x) => ACTIVE.includes(x.status))) return;
    data = await get('/finetune/tests');
    whenDropdownsClosed(drawResults);
  }, 2000);
}

export async function testDetail(page, id) {
  const test = await get(`/finetune/tests/${id}`);
  const r = test.result;
  page.append(h('a', { class: 'back', href: '#/feintuning/tests' }, icon('chevron', 14), t('tests.title')),
    h('div', { class: 'page-head' }, h('div', {}, h('h1', {}, test.label), h('p', { class: 'muted' }, `${t(`tests.${test.kind}`)} · ${relTime(test.finished_at || test.created_at)}`))),
    h('div', { class: 'ft-body ar' },
      h('section', { class: 'mt-total glass' }, h('div', { class: 'mt-score' }, h('strong', { class: scoreClass(test.score) }, test.score == null ? '–' : num(test.score)), h('small', {}, t('tests.points'))),
        h('div', {}, h('p', {}, r.verdict || test.error || ''), partChips(r.parts), h('p', { class: 'field-help' }, t('tests.right', { right: r.right ?? 0, count: r.count ?? 0 }), ' ', t(`tests.scoring.${test.kind}`)))),
      h('section', { class: 'ft-section' }, h('h2', { class: 'section-title' }, icon('list', 18), t('tests.questions')),
        h('ul', { class: 'mt-cases glass' }, (r.rows || []).map((row) => h('li', { class: VERDICT[row.verdict] || '' },
          h('i', { class: 'mt-mark' }, icon(row.verdict === 'richtig' ? 'check' : row.verdict === 'teilweise' ? 'info' : 'x', 13)),
          h('div', {}, h('p', {}, row.prompt),
            h('dl', {}, h('dt', {}, t('tests.expected')), h('dd', {}, row.expected), h('dt', {}, t('tests.got')), h('dd', {}, row.got)),
            h('small', {}, row.note))))))));
}

/** Panel on the training page: the fixed tool-calling benchmark before and after. */
export function benchPanel(b) {
  return beforeAfter(b, { title: t('tests.werkzeuge'), hint: t('tests.trainingHint', { n: b.count }), iconName: 'tool', scoring: t('tests.scoring.werkzeuge') });
}

export function beforeAfter(b, { title, hint, iconName, scoring, warn = null }) {
  const parts = Object.keys(b.parts_after || {}).filter((key) => b.parts_after[key] != null);
  return h('section', { class: 'ft-section mt-panel' },
    h('h2', { class: 'section-title' }, icon(iconName, 18), title, h('small', {}, hint)),
    warn,
    h('div', { class: 'mt-total glass' },
      h('div', { class: 'mt-score pair' }, h('strong', { class: scoreClass(b.before) }, num(b.before)), icon('chevron', 16), h('strong', { class: scoreClass(b.after) }, num(b.after)),
        h('small', { class: b.delta >= 0 ? 'ok' : 'bad' }, t('tests.delta', { n: `${b.delta >= 0 ? '+' : '−'}${Math.abs(b.delta)}` }))),
      h('div', {}, h('p', {}, b.verdict),
        h('div', { class: 'mt-parts' }, parts.map((key) => h('span', { class: `mt-part ${scoreClass(b.parts_after[key])}` }, t(`tests.part.${key}`), h('b', {}, `${b.parts_before?.[key] ?? '–'} → ${b.parts_after[key]} %`)))),
        h('p', { class: 'field-help' }, scoring),
        h('details', { class: 'mt-details' }, h('summary', {}, t('tests.showQuestions')),
          h('ul', { class: 'mt-cases' }, b.rows.map((row) => h('li', { class: VERDICT[row.verdict_after] || '' },
            h('i', { class: 'mt-mark' }, icon(row.verdict_after === 'richtig' ? 'check' : row.verdict_after === 'teilweise' ? 'info' : 'x', 13)),
            h('div', {}, h('p', {}, row.prompt),
              h('dl', {}, h('dt', {}, t('tests.expected')), h('dd', {}, row.expected), h('dt', {}, t('tests.before')), h('dd', { class: VERDICT[row.verdict_before] }, row.before), h('dt', {}, t('tests.after')), h('dd', { class: VERDICT[row.verdict_after] }, row.after)),
              h('small', {}, row.note_after)))))))));
}
