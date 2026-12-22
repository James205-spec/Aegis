// i18n: all texts from the catalog
// Overnight queue (roadmap T17): window and rules, forecast per computer, order of the trainings, morning reports.
import { get, post, put } from '../api.js';
import { clear, h, icon, toast } from '../ui.js';
import { locale, t, tn } from '../i18n.js';

if (!document.getElementById('evaluation-css')) {
  document.head.append(h('link', { id: 'evaluation-css', rel: 'stylesheet', href: '/static/css/evaluation.css' }));
}

const time = (at) => new Date(at * 1000).toLocaleTimeString(locale(), { hour: '2-digit', minute: '2-digit' });
const day = (at) => new Date(at * 1000).toLocaleDateString(locale(), { weekday: 'long', day: 'numeric', month: 'long' });
const percent = (v) => `${Math.round((v || 0) * 100)} %`;
export const span = (s) => (s < 5400 ? t('night.minutes', { n: Math.max(1, Math.round(s / 60)) })
  : t('night.hours', { n: (s / 3600).toLocaleString(locale(), { maximumFractionDigits: 1 }) }));

/** The card on the fine-tuning page: only there once something waits for the night or a report exists. */
export function nightLink(meta) {
  const waiting = (meta.jobs || []).filter((j) => j.status === 'wartet' && j.params?.night).length;
  return h('a', { class: 'btn small ft-cmp-link', href: '#/feintuning/nacht' }, icon('moon', 14), waiting ? t('night.linkCount', { n: waiting }) : t('night.title'));
}

/** Buttons of a waiting training on its own page. */
export function nightButton(job, changed) {
  if (job.status !== 'wartet' || job.params?.autopilot) return null;
  const night = !!job.params?.night;
  return h('button', {
    class: 'btn', type: 'button',
    onClick: async (e) => { e.currentTarget.disabled = true; try { changed(await post(`/finetune/night/${job.id}`, { night: !night })); } catch (error) { toast(error.message, 'error'); } },
  }, icon(night ? 'play' : 'moon', 15), t(night ? 'night.startNow' : 'night.putIn'));
}

export function coolingLine(job) {
  const p = job.progress || {};
  if (job.status === 'laeuft' && p.cooling) {
    return h('div', { class: 'callout warn' }, icon('clock', 15), h('span', {}, p.cooling.kind === 'grad' ? t('night.coolingAt', { n: Math.round(p.cooling.value) }) : t('night.cooling')));
  }
  return p.cooled >= 30 ? h('p', { class: 'ft-note-line' }, icon('info', 13), t('night.cooled', { time: span(p.cooled) })) : null;
}

export async function nightView(page, poll) {
  let data = await get('/finetune/night');
  const body = h('div', { class: 'ft-body nt' });
  page.append(h('a', { class: 'back', href: '#/feintuning' }, icon('chevron', 14), t('arena.back')),
    h('div', { class: 'page-head' }, h('div', {}, h('h1', {}, t('night.title')), h('p', { class: 'muted' }, t('night.intro'))),
      h('div', { class: 'ft-actions' }, h('a', { class: 'btn primary', href: '#/feintuning/training/neu?wann=nacht' }, icon('plus', 16), t('night.add')))), body);
  const act = async (fn) => { try { await fn(); data = await get('/finetune/night'); } catch (error) { toast(error.message, 'error'); } draw(); };

  function rules() {
    const field = (key, label, type, more = {}) => h('label', { class: 'field' }, h('span', { class: 'field-label' }, label),
      h('input', { type, value: data.settings[key], disabled: data.is_admin ? null : true, ...more, onChange: (e) => act(() => put('/settings', { [key]: e.target.value })) }));
    return h('section', { class: 'mg-block glass nt-rules' },
      h('div', { class: 'nt-window' }, h('div', { class: `nt-moon ${data.running ? 'on' : ''}` }, icon('moon', 26)),
        h('div', {}, h('strong', {}, data.running ? t('night.runsUntil', { time: time(data.end) }) : t('night.startsAt', { time: time(data.start) })),
          h('p', { class: 'field-help' }, data.power ? t('night.powerOk') : t('night.powerOff')))),
      h('div', { class: 'nt-fields' }, field('finetune_night_start', t('night.from'), 'time'), field('finetune_night_end', t('night.to'), 'time'),
        field('finetune_heat_limit', t('night.heat'), 'number', { min: 0, max: 100, step: 1 })));
  }

  function howItWorks() {
    return h('section', { class: 'mg-block glass' }, h('h3', {}, icon('info', 16), t('night.rules')),
      h('ul', { class: 'nt-list' }, ['night.ruleOrder', 'night.rulePause', 'night.rulePower', 'night.ruleHeat', 'night.ruleReport'].map((key) => h('li', {}, icon('check', 14), t(key)))));
  }

  function forecast() {
    const all = [...data.busy, ...data.queue];
    const lanes = data.lanes.filter((lane) => lane.jobs.length);
    if (!data.queue.length || !lanes.length) return null;
    const length = data.end - data.start;
    const at = (v) => Math.min(100, Math.max(0, (100 * (v - data.start)) / length));
    const hours = [0, 0.25, 0.5, 0.75, 1].map((share) => data.start + share * length);
    return h('section', { class: 'mg-block glass' }, h('h3', {}, icon('chart', 16), t('night.forecast')),
      lanes.map((lane) => h('div', { class: 'nt-lane' }, h('span', { class: 'nt-name' }, lane.name === 'hier' ? t('night.here') : lane.name),
        h('div', { class: 'nt-track' }, lane.jobs.map((id) => all.find((e) => e.id === id)).filter((e) => e && e.to > data.start && e.fits !== 'naechste').map((e) => h('a', {
          class: `nt-bar ${e.fits} ${e.status}`, href: `#/feintuning/training/${e.id}`, title: `${e.name} · ${time(e.from)}–${time(e.to)}`,
          style: { left: `${at(e.from)}%`, width: `${Math.max(0.5, at(e.to) - at(e.from))}%` },
        }, h('span', {}, e.name))),
        data.running ? h('i', { class: 'nt-now', style: { left: `${at(data.now)}%` } }) : null))),
      h('div', { class: 'nt-lane nt-hours' }, h('span'), h('div', {}, hours.map((v) => h('small', {}, time(v))))));
  }

  function queue() {
    const move = (i, by) => act(async () => {
      const ids = data.queue.map((e) => e.id);
      [ids[i], ids[i + by]] = [ids[i + by], ids[i]];
      await put('/finetune/night/order', { jobs: ids });
    });
    const waiting = data.queue.filter((e) => e.status === 'wartet');
    return h('section', { class: 'mg-block glass' }, h('h3', {}, icon('layers', 16), t('night.queue'), h('small', { class: 'muted' }, `${data.queue.length}`)),
      data.queue.length ? h('div', { class: 'nt-queue' }, data.queue.map((e, i) => h('div', { class: 'nt-row' },
        h('b', {}, e.status === 'laeuft' ? h('span', { class: 'spinner' }) : i + 1),
        h('a', { href: `#/feintuning/training/${e.id}` }, h('strong', {}, e.name),
          h('small', {}, [e.base_label, e.status === 'laeuft' ? t('night.left', { time: span(e.seconds) }) : t('night.about', { time: span(e.seconds) }), e.done ? t('night.doneShare', { share: percent(e.done) }) : ''].filter(Boolean).join(' · '))),
        h('span', { class: `nt-fit ${e.fits}` }, t(`night.fits.${e.fits}`, { time: e.to ? time(e.to) : '' })),
        e.status === 'wartet' ? h('div', { class: 'nt-tools' },
          h('button', { class: 'icon-btn', type: 'button', disabled: !i || data.queue[i - 1].status !== 'wartet' ? true : null, 'aria-label': t('night.up', { name: e.name }), onClick: () => move(i, -1) }, icon('chevron', 15)),
          h('button', { class: 'icon-btn down', type: 'button', disabled: i === data.queue.length - 1 ? true : null, 'aria-label': t('night.down', { name: e.name }), onClick: () => move(i, 1) }, icon('chevron', 15)),
          h('button', { class: 'btn small', type: 'button', onClick: () => act(() => post(`/finetune/night/${e.id}`, { night: false })) }, t('night.startNow'))) : null)))
        : h('p', { class: 'muted' }, t('night.empty')),
      waiting.length && data.others.length ? h('hr') : null,
      data.others.map((e) => h('div', { class: 'nt-row other' }, h('b', {}, icon('clock', 14)), h('a', { href: `#/feintuning/training/${e.id}` }, h('strong', {}, e.name), h('small', {}, `${e.base_label} · ${t('night.byDay')}`)),
        h('button', { class: 'btn small', type: 'button', onClick: () => act(() => post(`/finetune/night/${e.id}`, { night: true })) }, icon('moon', 14), t('night.putIn')))));
  }

  const OUTCOME_ICONS = { fertig: 'check', pausiert: 'clock', laeuft: 'play', fehler: 'alert', offen: 'chevron' };
  function outcome(e) {
    if (e.outcome === 'fertig') return e.before != null && e.after != null ? t('night.donePoints', { before: e.before, after: e.after }) : t('night.done');
    if (e.outcome === 'pausiert' || e.outcome === 'laeuft') return t(`night.${e.outcome}`, { share: percent(e.iters ? e.iteration / e.iters : 0) });
    return t(`night.${e.outcome}`, { reason: e.reason || '–' });
  }
  function reports() {
    if (!data.reports.length) return null;
    return h('section', { class: 'mg-block glass' }, h('h3', {}, icon('table', 16), t('night.reports')),
      data.reports.map((r, i) => h('details', { class: 'nt-report', open: i === 0 ? true : null },
        h('summary', {}, h('strong', {}, day(r.started)), h('small', {}, tn('night.reportLine', r.data.jobs.length, { done: r.data.jobs.filter((e) => e.outcome === 'fertig').length }))),
        r.data.jobs.map((e) => h('a', { class: `nt-result ${e.outcome}`, href: `#/feintuning/training/${e.id}` }, icon(OUTCOME_ICONS[e.outcome] || 'info', 15),
          h('span', {}, h('strong', {}, e.name), h('small', {}, [outcome(e), e.device, e.cooled >= 30 ? t('night.cooled', { time: span(e.cooled) }) : ''].filter(Boolean).join(' · '))))))));
  }

  function draw() { clear(body, rules(), forecast(), queue(), reports(), howItWorks()); }
  draw();
  poll(async () => {
    if (body.contains(document.activeElement) && document.activeElement.tagName === 'INPUT') return;
    const open = [...body.querySelectorAll('.nt-report')].map((d) => d.open);
    data = await get('/finetune/night');
    draw();
    body.querySelectorAll('.nt-report').forEach((d, i) => { if (open[i] != null) d.open = open[i]; });
  }, 5000);
}
