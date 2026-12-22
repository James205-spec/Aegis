// i18n: all texts from the catalog
// Merging several finished trainings into one model (roadmap T13): choose trainings, shares and recipes; result panel.
import { get, post } from '../api.js';
import { clear, h, icon, toast } from '../ui.js';
import { navigate } from '../app.js';
import { locale, t } from '../i18n.js';

if (!document.getElementById('evaluation-css')) {
  document.head.append(h('link', { id: 'evaluation-css', rel: 'stylesheet', href: '/static/css/evaluation.css' }));
}

const MAX = 6;
const KINDS = ['linear', 'slerp', 'ties', 'dare'];
const KIND_ICONS = { linear: 'layers', slerp: 'refresh', ties: 'users', dare: 'spark' };
const percent = (v) => `${Math.round((v || 0) * 100)} %`;
const scoreClass = (v) => (v >= 75 ? 'good' : v >= 45 ? 'mid' : 'low');
const usable = (job) => job.status === 'fertig' && (job.params?.method || 'lora') === 'lora' && job.dataset_id;

/** Trainings that `job` (or, without it, any training) could be merged with. */
export function mergePartners(jobs, job = null) {
  const good = jobs.filter(usable);
  return job ? good.filter((j) => j.base_key === job.base_key && j.id !== job.id) : good.filter((j) => good.some((o) => o !== j && o.base_key === j.base_key));
}

export function mergeLink(ids = [], cls = 'btn small ft-cmp-link') {
  return h('a', { class: cls, href: `#/feintuning/mischen${ids.length ? `?ids=${ids.join(',')}` : ''}` }, icon('layers', 14), t('merge.button'));
}

export async function mergeView(page, query) {
  const data = await get('/finetune/merge');
  const asked = (query.get('ids') || '').split(',').filter(Boolean);
  const body = h('div', { class: 'ft-body mg' });
  page.append(h('a', { class: 'back', href: '#/feintuning' }, icon('chevron', 14), t('arena.back')),
    h('div', { class: 'page-head' }, h('div', {}, h('h1', {}, t('merge.title')), h('p', { class: 'muted' }, t('merge.intro')))), body);
  if (!data.groups.length) {
    body.append(h('div', { class: 'empty glass' }, icon('layers', 28), h('h2', {}, t('merge.emptyTitle')), h('p', {}, t('merge.emptyText')),
      h('a', { class: 'btn primary', href: '#/feintuning/training/neu' }, t('merge.toTraining'))));
    return;
  }
  const start = data.groups.find((g) => g.jobs.some((j) => asked.includes(j.id))) || data.groups[0];
  const state = { base: start.base, chosen: new Map(), kinds: new Set(), touched: false, name: '', density: 50, strength: 100, plan: null };
  for (const j of start.jobs) if (asked.includes(j.id) && state.chosen.size < MAX) state.chosen.set(j.id, 50);
  const sources = h('div');
  const recipes = h('div');
  const finish = h('div');
  body.append(sources, recipes, finish);
  const group = () => data.groups.find((g) => g.base === state.base);
  const total = () => [...state.chosen.values()].reduce((a, b) => a + b, 0);

  async function replan() {
    state.plan = null;
    if (state.chosen.size > 1) {
      try { state.plan = await post('/finetune/merge/plan', { trainings: [...state.chosen.keys()] }); } catch (error) { toast(error.message, 'error'); }
    }
    if (state.plan && !state.touched) state.kinds = new Set([state.plan.suggested]);
    if (state.chosen.size !== 2) state.kinds.delete('slerp');
    if (state.plan && !state.kinds.size) state.kinds.add(state.plan.suggested);
    drawRecipes();
    drawFinish();
  }

  function drawSources() {
    const shares = {};
    const update = () => { for (const [id, el] of Object.entries(shares)) el.textContent = percent(state.chosen.get(id) / total()); };
    clear(sources, h('section', { class: 'mg-block glass' },
      h('h2', {}, t('merge.which')),
      data.groups.length > 1 ? h('div', { class: 'filter-chips' }, data.groups.map((g) => h('button', {
        type: 'button', class: `filter-chip ${g.base === state.base ? 'on' : ''}`, 'aria-pressed': String(g.base === state.base),
        onClick: () => { state.base = g.base; state.chosen.clear(); drawSources(); replan(); },
      }, g.label))) : h('p', { class: 'field-help' }, t('merge.baseOnly', { name: group().label })),
      h('div', { class: 'mg-list' }, group().jobs.map((j) => {
        const on = state.chosen.has(j.id);
        const toggle = () => {
          if (on) state.chosen.delete(j.id); else if (state.chosen.size >= MAX) { toast(t('merge.tooMany', { n: MAX }), 'error'); return; } else state.chosen.set(j.id, 50);
          drawSources(); replan();
        };
        const range = on && state.chosen.size > 1 ? h('label', { class: 'mg-share' }, h('span', {}, t('merge.share')),
          h('input', { type: 'range', min: 10, max: 100, step: 5, value: state.chosen.get(j.id), 'aria-label': t('merge.shareOf', { name: j.name }), onInput: (e) => { state.chosen.set(j.id, Number(e.target.value)); update(); } }),
          shares[j.id] = h('b', {}, '')) : null;
        return h('article', { class: `mg-item ${on ? 'on' : ''}` },
          h('button', { type: 'button', class: 'mg-pick', role: 'checkbox', 'aria-checked': String(on), onClick: toggle },
            h('i', { class: 'mg-check' }, on ? icon('check', 13) : null),
            h('span', {}, h('strong', {}, j.name), h('small', {}, [j.dataset, j.device, j.merged ? t('merge.isMerged') : ''].filter(Boolean).join(' · '))),
            j.score != null ? h('b', { class: `mg-score ${scoreClass(j.score)}`, title: t('merge.score') }, j.score) : null),
          range);
      }))));
    update();
  }

  function drawRecipes() {
    if (state.chosen.size < 2) { clear(recipes); return; }
    clear(recipes, h('section', { class: 'mg-block glass' },
      h('h2', {}, t('merge.how')), h('p', { class: 'field-help' }, state.plan ? t(state.plan.same_data ? (state.plan.suggested === 'slerp' ? 'merge.whyTwo' : 'merge.whySame') : 'merge.whyTopics') : ''),
      h('div', { class: 'mg-kinds' }, KINDS.map((kind) => {
        const on = state.kinds.has(kind);
        const possible = kind !== 'slerp' || state.chosen.size === 2;
        return h('button', {
          type: 'button', class: `mg-kind ${on ? 'on' : ''}`, role: 'checkbox', 'aria-checked': String(on), disabled: !possible,
          onClick: () => { state.touched = true; if (!on) state.kinds.add(kind); else if (state.kinds.size > 1) state.kinds.delete(kind); drawRecipes(); drawFinish(); },
        }, h('span', { class: 'mg-kind-top' }, icon(KIND_ICONS[kind], 16), h('strong', {}, t(`merge.kind.${kind}`)),
          state.plan?.suggested === kind ? h('em', {}, t('merge.suggested')) : null), h('small', {}, t(`merge.kindText.${kind}`)));
      })),
      h('p', { class: 'field-help' }, state.kinds.size > 1 ? t('merge.several', { n: state.kinds.size }) : t('merge.severalHint'))));
  }

  function drawFinish() {
    if (state.chosen.size < 2) { clear(finish, h('p', { class: 'muted small' }, t('merge.chooseTwo'))); return; }
    const name = h('input', { type: 'text', maxlength: 60, value: state.name, placeholder: group().jobs.filter((j) => state.chosen.has(j.id)).map((j) => j.name).join(' + '), onInput: (e) => { state.name = e.target.value; } });
    const slider = (key, min, max, label, help) => {
      const value = h('b', {}, `${state[key]} %`);
      return h('label', { class: 'field' }, h('span', { class: 'field-label' }, label, ' ', value),
        h('input', { type: 'range', min, max, step: 5, value: state[key], onInput: (e) => { state[key] = Number(e.target.value); value.textContent = `${state[key]} %`; } }),
        h('span', { class: 'field-help' }, help));
    };
    const sparse = state.kinds.has('ties') || state.kinds.has('dare');
    clear(finish, h('section', { class: 'mg-block glass' },
      h('label', { class: 'field' }, h('span', { class: 'field-label' }, t('merge.name')), name),
      h('details', { class: 'mg-more' }, h('summary', {}, t('merge.expert')),
        slider('strength', 50, 150, t('merge.strength'), t('merge.strengthHelp')),
        sparse ? slider('density', 10, 90, t('merge.density'), t('merge.densityHelp')) : null),
      h('p', { class: 'field-help' }, t('merge.after')),
      h('button', { class: 'btn primary', type: 'button', onClick: async (event) => {
        const button = event.currentTarget;
        button.disabled = true;
        try {
          const made = await post('/finetune/merge', { trainings: [...state.chosen.keys()], shares: [...state.chosen.values()], kinds: KINDS.filter((k) => state.kinds.has(k)),
            name: state.name, density: state.density / 100, strength: state.strength / 100 });
          toast(t('merge.started'));
          navigate(made.group_id ? `#/feintuning/vergleich/${made.group_id}` : `#/feintuning/training/${made.jobs[0].id}`);
        } catch (error) { toast(error.message, 'error'); button.disabled = false; }
      } }, icon('layers', 15), t('merge.start'))));
  }

  drawSources();
  await replan();
}

/** Progress and result on the page of a merged training. */
export function mergePanel(job) {
  const spec = job.params?.merge;
  if (!spec) return null;
  const done = job.result?.merge;
  const step = job.progress?.merging;
  if (!done) {
    if (job.status !== 'laeuft' || job.phase !== 'zusammenfuehren') return null;
    const share = step?.[1] ? (100 * step[0]) / step[1] : 0;
    return h('section', { class: 'mg-block glass mg-live' }, h('h3', {}, h('span', { class: 'spinner' }), t('merge.running', { kind: t(`merge.kind.${spec.kind}`) })),
      h('div', { class: 'ft-progress' }, h('i', { style: { width: `${share}%` } })),
      h('p', { class: 'field-help' }, step?.[1] ? t('merge.step', { done: step[0], total: step[1] }) : t('merge.fetching')));
  }
  const number = (v) => v.toLocaleString(locale(), { maximumFractionDigits: 2 });
  const best = Math.max(...done.sources.map((s) => s.score ?? 0), 1);
  const bar = (value, cls) => h('span', { class: `mg-bar ${cls}` }, h('i', { style: { width: `${value ?? 0}%` } }), h('b', {}, value ?? '–'));
  return h('section', { class: 'mg-block glass mg-result' },
    h('h3', {}, icon('layers', 16), t('merge.madeOf', { n: done.sources.length, kind: t(`merge.kind.${done.kind}`) })),
    h('div', { class: 'mg-rows' }, h('div', { class: 'mg-row head' }, h('span', {}, t('merge.training')), h('span', {}, t('merge.alone')), h('span', {}, t('merge.merged'))),
      done.sources.map((s) => h('div', { class: 'mg-row' },
        h('a', { href: `#/feintuning/training/${s.id}` }, h('strong', {}, s.name), h('small', {}, `${s.dataset} · ${percent(s.weight)}`)),
        bar(s.score, s.score === best ? 'top' : ''), bar(s.merged_score, s.merged_score != null && s.score != null && s.merged_score > s.score - 5 ? 'good' : 'weak')))),
    h('p', { class: 'field-help' }, t('merge.rowsHelp')),
    h('div', { class: 'mg-facts' },
      h('span', {}, t('merge.alike'), h('b', {}, number(done.alike)), h('small', {}, t(done.alike > 0.6 ? 'merge.alikeHigh' : done.alike < -0.05 ? 'merge.alikeAgainst' : done.alike < 0.2 ? 'merge.alikeLow' : 'merge.alikeSome'))),
      h('span', {}, t('merge.rank'), h('b', {}, done.rank), h('small', {}, t('merge.rankHelp'))),
      h('span', {}, t('merge.kept'), h('b', {}, percent(done.kept)), h('small', {}, t(done.kept > 0.995 ? 'merge.keptAll' : 'merge.keptPart')))),
    h('a', { class: 'btn small', href: `#/feintuning/vergleich?ids=${[...done.sources.map((s) => s.id), job.id].join(',')}` }, icon('chart', 14), t('merge.compare')));
}
