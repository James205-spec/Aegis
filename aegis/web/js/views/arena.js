// i18n: all texts from the catalog
// Blind A/B arena (roadmap T2): two local models answer the same question side by side without names. The pick counts
// for the ranking (Elo) and becomes a preference pair. The server never sends the names before the pick.
import { api, get, post } from '../api.js';
import { clear, h, icon, markdown, modal, num, relTime, toast, whenDropdownsClosed } from '../ui.js';
import { t, tn } from '../i18n.js';

if (!document.getElementById('evaluation-css')) {
  document.head.append(h('link', { id: 'evaluation-css', rel: 'stylesheet', href: '/static/css/evaluation.css' }));
}

const SIDES = ['a', 'b'];
let remembered = null;  // chosen models and question source, kept while Ægis is open

/** Entry on the fine-tuning overview. */
export function evaluationSection() {
  return h('section', { class: 'ft-section' },
    h('h2', { class: 'section-title' }, icon('scale', 18), t('arena.sectionTitle'), h('small', {}, t('arena.sectionHint'))),
    h('div', { class: 'ar-entries' },
      h('a', { class: 'ar-entry glass', href: '#/feintuning/arena' }, h('span', { class: 'ft-kind richtlinien' }, icon('scale', 20)),
        h('div', {}, h('strong', {}, t('arena.title')), h('p', {}, t('arena.entryText'))), icon('chevron', 16)),
      h('a', { class: 'ar-entry glass', href: '#/feintuning/tests' }, h('span', { class: 'ft-kind wissen' }, icon('target', 20)),
        h('div', {}, h('strong', {}, t('tests.title')), h('p', {}, t('tests.entryText'))), icon('chevron', 16))));
}

export async function arenaView(page, query, poll) {
  const data = await get('/finetune/arena');
  const names = data.models.map((m) => m.name);
  const wanted = (query.get('modelle') || '').split(',').filter((name) => names.includes(name));
  const state = remembered || { models: new Set(names.slice(0, 4)), source: 'eigene', dataset: '', question: '' };
  if (wanted.length) state.models = new Set([...wanted, ...(wanted.length < 2 ? names.filter((n) => !wanted.includes(n)).slice(0, 1) : [])]);
  if (query.get('daten')) { state.dataset = query.get('daten'); state.source = 'training'; }
  state.models = new Set([...state.models].filter((name) => names.includes(name)));
  if (!data.datasets.some((d) => d.id === state.dataset)) state.dataset = (data.datasets.find((d) => d.approved) || {}).id || '';
  if (!state.dataset && state.source !== 'eigene') state.source = 'eigene';
  remembered = state;
  let round = data.current;

  const setup = h('div');
  const stage = h('div');
  const table = h('div');
  page.append(
    h('a', { class: 'back', href: '#/feintuning' }, icon('chevron', 14), t('arena.back')),
    h('div', { class: 'page-head' }, h('div', {}, h('h1', {}, t('arena.title')), h('p', { class: 'muted' }, t('arena.intro')))),
    h('div', { class: 'ft-body ar' }, setup, stage, table));

  async function start() {
    const own = state.source === 'eigene';
    if (own && !state.question.trim()) { toast(t('arena.needQuestion'), 'error'); setup.querySelector('textarea')?.focus(); return; }
    round = await post('/finetune/arena', {
      models: [...state.models], question: own ? state.question : '', dataset_id: own ? '' : state.dataset, source: state.source,
    });
    draw();
    stage.scrollIntoView({ block: 'start', behavior: 'smooth' });
  }
  const guarded = (fn) => async (event) => {
    const button = event.currentTarget;
    button.disabled = true;
    try { await fn(); } catch (error) { toast(error.message, 'error'); }
    button.disabled = false;
  };
  async function decide(pick, better = '') {
    round = await post(`/finetune/arena/${round.id}/pick`, { pick, better });
    if (round.pair) toast(t('arena.pairSaved'));
    await refreshTable();
    drawStage();
  }
  async function refreshTable() {
    const fresh = await get('/finetune/arena');
    Object.assign(data, { ranking: fresh.ranking, history: fresh.history, pairs: fresh.pairs });
    drawTable();
  }

  function drawSetup() {
    if (data.models.length < 2) {
      clear(setup, h('div', { class: 'empty glass' }, icon('scale', 28), h('h2', {}, t('arena.tooFewTitle')), h('p', {}, t('arena.tooFewText')),
        h('a', { class: 'btn primary', href: '#/lokal' }, t('arena.toLocal'))));
      return;
    }
    const segmented = (options, value, onPick) => h('div', { class: 'segmented', role: 'radiogroup' }, options.map(([key, label]) => h('button', {
      type: 'button', role: 'radio', 'aria-checked': String(value === key), class: value === key ? 'active' : '', onClick: () => { onPick(key); drawSetup(); },
    }, label)));
    const own = state.source === 'eigene';
    const usable = data.datasets.filter((d) => d.approved);
    const chosen = usable.find((d) => d.id === state.dataset);
    const select = h('select', { 'aria-label': t('arena.dataset'), onChange: () => { state.dataset = select.value; if (!usable.find((d) => d.id === state.dataset)?.tests) state.source = 'training'; drawSetup(); } },
      usable.map((d) => h('option', { value: d.id, selected: d.id === state.dataset }, d.name)));
    const enough = state.models.size >= 2;
    clear(setup, h('section', { class: 'ar-setup glass' },
      h('div', { class: 'ar-field' }, h('span', { class: 'field-label' }, t('arena.models')),
        h('div', { class: 'filter-chips' }, data.models.map((m) => h('button', {
          type: 'button', class: `filter-chip ${state.models.has(m.name) ? 'on' : ''}`, 'aria-pressed': String(state.models.has(m.name)), title: `${m.name} · ${m.on.join(', ')}`,
          onClick: () => { if (state.models.has(m.name)) state.models.delete(m.name); else state.models.add(m.name); drawSetup(); },
        }, m.trained ? icon('spark', 13) : null, m.label))),
        h('small', { class: enough ? 'field-help' : 'field-help ar-warn' }, enough ? t('arena.modelsHelp') : t('arena.needTwo'))),
      h('div', { class: 'ar-field' }, h('span', { class: 'field-label' }, t('arena.question')),
        usable.length ? segmented([['eigene', t('arena.ownQuestion')], ['daten', t('arena.fromDataset')]], own ? 'eigene' : 'daten', (key) => { state.source = key === 'eigene' ? 'eigene' : 'training'; }) : null,
        own ? h('textarea', { rows: 3, maxlength: 4000, placeholder: t('arena.questionPlaceholder'), 'aria-label': t('arena.question'), onInput: (e) => { state.question = e.target.value; } }, state.question)
          : h('div', { class: 'ar-data' }, select,
            segmented([['training', t('arena.trainingQuestions')], ...(chosen?.tests ? [['test', t('arena.testQuestions')]] : [])], state.source, (key) => { state.source = key; })),
        h('small', { class: 'field-help' }, t(`arena.sourceHelp.${state.source}`))),
      h('button', { class: 'btn primary', type: 'button', disabled: !enough, onClick: guarded(start) }, icon('play', 15), round && round.status === 'entschieden' ? t('arena.next') : t('arena.start'))));
  }

  function side(key) {
    const done = round.status === 'entschieden';
    const won = done && round.winner === key;
    const answer = round[`answer_${key}`];
    const info = done ? round[key] : null;
    return h('article', { class: `ar-side glass ${won ? 'won' : ''} ${done && !won && round.winner !== 'gleich' ? 'lost' : ''}` },
      h('header', {}, h('span', { class: `ar-letter ${key}` }, key.toUpperCase()),
        h('div', {}, h('strong', {}, info ? info.label : t('arena.answer', { side: key.toUpperCase() })),
          info ? h('small', { class: 'muted' }, t('arena.took', { seconds: num(info.seconds) })) : null),
        won ? h('span', { class: 'badge ok' }, icon('trophy', 13), t('arena.yourPick')) : null),
      answer ? h('div', { class: 'md', html: markdown(answer) }) : h('p', { class: 'muted' }, t('arena.noAnswer')),
      round.status === 'offen' ? h('button', { class: 'btn ar-pick', type: 'button', onClick: guarded(() => decide(key)) }, icon('check', 15), t('arena.better', { side: key.toUpperCase() })) : null);
  }

  function bothBad() {
    const input = h('textarea', { rows: 5, maxlength: 8000, placeholder: t('arena.betterPlaceholder') });
    modal({
      title: t('arena.bothBadTitle'), sheetClass: 'ar-sheet',
      body: h('div', { class: 'form' }, h('p', { class: 'muted' }, t(round.source === 'eigene' ? 'arena.bothBadText' : round.source === 'test' ? 'arena.bothBadTest' : 'arena.bothBadData')), round.source === 'eigene' ? input : null),
      actions: [{ label: t('common.cancel') }, { label: t('arena.bothBadSave'), kind: 'primary', run: () => decide('beide_schlecht', round.source === 'eigene' ? input.value.trim() : '') }],
    });
  }

  function drawStage() {
    if (!round) { clear(stage); return; }
    const question = h('div', { class: 'ar-question' }, h('small', {}, t('arena.question')), h('p', {}, round.question));
    const discard = h('button', { class: 'btn small', type: 'button', onClick: guarded(async () => { await api(`/finetune/arena/${round.id}`, { method: 'DELETE' }); round = null; draw(); }) }, icon('trash', 14), t('arena.discard'));
    if (round.status === 'laeuft') {
      clear(stage, h('section', { class: 'ar-round' }, question, h('div', { class: 'ar-wait glass', role: 'status' }, h('span', { class: 'spinner' }),
        h('div', {}, h('strong', {}, t('arena.answering')), h('small', { class: 'muted' }, t('arena.answered', { n: round.answered }))), discard)));
      return;
    }
    if (round.status === 'fehler') {
      clear(stage, h('section', { class: 'ar-round' }, question, h('div', { class: 'callout warn' }, icon('alert', 16), h('span', {}, round.error), discard)));
      return;
    }
    const done = round.status === 'entschieden';
    clear(stage, h('section', { class: 'ar-round' }, question, h('div', { class: 'ar-sides' }, SIDES.map(side)),
      done
        ? h('div', { class: 'ar-result glass', role: 'status' }, icon(round.pair ? 'check' : 'info', 16),
          h('span', {}, [t(`arena.result.${round.winner}`, { label: round.winner === 'a' ? round.a.label : round.winner === 'b' ? round.b.label : '' }), ' ', round.pair ? t('arena.pairNote') : t('arena.noPairNote')]),
          h('div', { class: 'ft-actions' },
            h('button', { class: 'btn small', type: 'button', onClick: guarded(async () => { round = await post(`/finetune/arena/${round.id}/undo`); await refreshTable(); draw(); }) }, icon('retry', 14), t('arena.undo')),
            state.source !== 'eigene' ? h('button', { class: 'btn primary small', type: 'button', onClick: guarded(start) }, icon('play', 14), t('arena.next')) : null))
        : h('div', { class: 'ar-more' },
          h('button', { class: 'btn', type: 'button', onClick: guarded(() => decide('gleich')) }, icon('scale', 15), t('arena.tie')),
          h('button', { class: 'btn', type: 'button', onClick: bothBad }, icon('x', 15), t('arena.bothBad')), discard)));
  }

  function drawTable() {
    const max = Math.max(1100, ...data.ranking.map((r) => r.elo));
    const min = Math.min(900, ...data.ranking.map((r) => r.elo));
    clear(table,
      h('section', { class: 'ft-section' }, h('h2', { class: 'section-title' }, icon('trophy', 18), t('arena.ranking'), h('small', {}, tn('arena.pairs', data.pairs || 0))),
        data.ranking.length ? h('ol', { class: 'ar-ranking glass' }, data.ranking.map((r, i) => h('li', {}, h('b', { class: 'ar-place' }, i + 1),
          h('div', { class: 'ar-name' }, h('strong', {}, r.label), h('small', { class: 'muted' }, `${tn('arena.games', r.games)} · ${t('arena.winRate', { n: r.win_rate })}`),
            h('i', { class: 'ar-bar' }, h('i', { style: { width: `${Math.round(8 + (92 * (r.elo - min)) / (max - min))}%` } }))),
          h('span', { class: 'ar-elo' }, h('b', {}, num(r.elo)), h('small', {}, t('arena.points')))))) : h('p', { class: 'muted small' }, t('arena.noRanking')),
        data.ranking.length ? h('p', { class: 'field-help' }, t('arena.eloHelp')) : null),
      data.history.length ? h('section', { class: 'ft-section' }, h('h2', { class: 'section-title' }, icon('clock', 18), t('arena.history')),
        h('ul', { class: 'ar-history glass' }, data.history.map((d) => h('li', {}, h('p', {}, d.question),
          h('small', { class: 'muted' }, `${d.a.label} – ${d.b.label} · ${t(`arena.result.${d.winner}`, { label: d.winner === 'a' ? d.a.label : d.winner === 'b' ? d.b.label : '' })} · ${relTime(d.decided_at)}`))))) : null);
  }

  function draw() { drawSetup(); drawStage(); drawTable(); }
  draw();
  poll(async () => {
    if (round?.status !== 'laeuft') return;
    const fresh = await get(`/finetune/arena/${round.id}`);
    if (round?.id === fresh.id && (fresh.status !== round.status || fresh.answered !== round.answered)) { round = fresh; whenDropdownsClosed(drawStage); }
  }, 1200);
}
