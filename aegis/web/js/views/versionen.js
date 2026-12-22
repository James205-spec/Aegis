// i18n: all texts from the catalog
// Versions of a dataset (roadmap T11): what changed when, compare, go back, train on a fixed version.
import { del, get, post } from '../api.js';
import { actionSheet, clear, confirmDialog, dateTime, h, icon, num, promptDialog, relTime, toast } from '../ui.js';
import { onLongPress } from '../native.js';
import { t, tn } from '../i18n.js';

const REASON_ICON = { anfang: 'star', einzeln: 'edit', import: 'upload', bereinigt: 'check', aufbereitet: 'check', erweitert: 'spark', erzeugt: 'spark', lehrer: 'book', web: 'globe', huggingface: 'download', vorlage: 'layers', quellen: 'chat', auswahl: 'table', autopilot: 'spark', zurueck: 'retry', gemerkt: 'star' };
const reasonText = (v) => {
  if (v.reason === 'zurueck') return t('versions.reason.zurueck', { n: v.detail });
  if (v.reason === 'auswahl' && v.detail) return t(`versions.selection.${v.detail}`);
  return t(`versions.reason.${v.reason}`);
};
const detailText = (v) => (['zurueck', 'auswahl'].includes(v.reason) ? '' : v.detail);
const chips = (v) => h('span', { class: 'vs-chips' },
  v.added ? h('b', { class: 'plus', title: t('versions.added') }, `+${num(v.added)}`) : null,
  v.removed ? h('b', { class: 'minus', title: t('versions.removed') }, `−${num(v.removed)}`) : null,
  v.changed ? h('b', { class: 'edit', title: t('versions.changed') }, `~${num(v.changed)}`) : null);
const guard = (fn) => async () => { try { await fn(); } catch (error) { toast(error.message, 'error'); } };

// --- One comparison: added, removed, edited, blocked/approved -------------------------------------------------------------
function example(e, mark) {
  return h('li', { class: `vs-ex ${mark}` }, h('p', {}, e.prompt), h('small', {}, e.response || '–'),
    e.split === 'test' || !e.approved || e.steps ? h('span', { class: 'vs-tags' }, e.split === 'test' ? h('span', { class: 'pill' }, t('versions.test')) : null, !e.approved ? h('span', { class: 'pill' }, t('versions.blocked')) : null, e.steps ? h('span', { class: 'pill' }, t('versions.tools')) : null) : null);
}
const state = (e) => (!e.approved ? t('versions.blocked') : e.split === 'test' ? t('versions.test') : t('versions.training'));

function diffView(d) {
  const group = (key, part, render) => (part.count ? h('section', { class: 'vs-group' },
    h('h4', {}, tn(`versions.group.${key}`, part.count)), h('ul', {}, part.items.map(render)),
    part.count > part.items.length ? h('p', { class: 'field-help' }, t('versions.more', { n: num(part.count - part.items.length) })) : null) : null);
  const groups = [
    group('added', d.added, (e) => example(e, 'plus')),
    group('removed', d.removed, (e) => example(e, 'minus')),
    group('changed', d.changed, (c) => h('li', { class: 'vs-ex edit' },
      c.before.prompt === c.after.prompt ? h('p', {}, c.after.prompt) : h('p', {}, h('del', {}, c.before.prompt), ' ', h('ins', {}, c.after.prompt)),
      c.before.response === c.after.response ? h('small', {}, c.after.response) : [h('small', {}, h('del', {}, c.before.response)), h('small', {}, h('ins', {}, c.after.response))])),
    group('switched', d.switched, (c) => h('li', { class: 'vs-ex' }, h('p', {}, c.after.prompt), h('small', {}, `${state(c.before)} → ${state(c.after)}`))),
    d.system_prompt ? h('section', { class: 'vs-group' }, h('h4', {}, t('versions.system')), h('ul', {}, h('li', { class: 'vs-ex edit' },
      h('small', {}, h('del', {}, d.system_prompt.before || '–')), h('small', {}, h('ins', {}, d.system_prompt.after || '–'))))) : null].filter(Boolean);
  return groups.length ? h('div', {}, groups) : h('p', { class: 'muted' }, t('versions.noDifference'));
}

// --- The page ----------------------------------------------------------------------------------------------------------------
export async function versionsView(page, datasetId) {
  let data = await get(`/finetune/datasets/${datasetId}/versions`);
  const base = `/finetune/datasets/${data.dataset.id}/versions`;
  const list = h('div', { class: 'vs-list' });
  const open = { id: '', against: '' };
  const reload = async () => { data = await get(base); draw(); };

  const restore = async (v) => {
    if (!await confirmDialog(t('versions.restoreTitle', { n: v.number }), t('versions.restoreText'), t('versions.restore'))) return;
    const r = await post(`${base}/${v.id}/restore`, {});
    toast(t('versions.restored', { n: r.restored }));
    open.id = '';
    await reload();
  };
  const rename = async (v) => {
    const name = await promptDialog(t('versions.nameTitle', { n: v.number }), t('versions.name'), v.name);
    if (name == null) return;
    await post(base, { name, version: v.id });
    await reload();
  };
  const remove = async (v) => {
    if (!await confirmDialog(t('versions.deleteTitle', { n: v.number }), t('versions.deleteText'))) return;
    await del(`${base}/${v.id}`);
    await reload();
  };
  const menu = (v) => actionSheet({ title: t('versions.number', { n: v.number }), actions: [
    v.id === data.current ? null : { label: t('versions.restore'), icon: 'retry', run: () => restore(v) },
    v.approved >= 10 ? { label: t('versions.train'), icon: 'play', run: () => { location.hash = `#/feintuning/training/neu?daten=${data.dataset.id}&version=${v.id}`; } } : null,
    { label: t('versions.rename'), icon: 'edit', run: () => rename(v) },
    v.id === data.current ? null : { label: t('common.delete'), icon: 'trash', danger: true, run: () => remove(v) }].filter(Boolean) });

  async function show(v, box) {
    const parts = [['', t('versions.sinceBefore')], ['aktuell', t('versions.sinceNow')]];
    clear(box, h('div', { class: 'vs-diff' },
      v.id === data.current ? null : h('div', { class: 'segmented', role: 'tablist' }, parts.map(([key, label]) => h('button', {
        type: 'button', role: 'tab', 'aria-selected': String(open.against === key), class: open.against === key ? 'active' : '', onClick: () => { open.against = key; show(v, box); },
      }, label))),
      h('div', { class: 'vs-body' }, h('span', { class: 'spinner' }))));
    const body = box.querySelector('.vs-body');
    try {
      // "Since then": today's dataset compared with this version, so "+" means added since
      const diff = await get(open.against ? `${base}/aktuell?base=${v.id}` : `${base}/${v.id}`);
      clear(body, diffView(diff));
    } catch (error) { clear(body, h('p', { class: 'muted' }, error.message)); }
  }

  function draw() {
    clear(list, data.versions.length ? data.versions.map((v) => {
      const box = h('div');
      const now = v.id === data.current;
      const row = h('article', { class: `vs-item glass ${now ? 'now' : ''}` },
        h('div', { class: 'vs-row' },
          h('span', { class: 'vs-icon' }, icon(REASON_ICON[v.reason] || 'edit', 17)),
          h('div', { class: 'vs-main' },
            h('div', { class: 'vs-title' }, h('strong', {}, v.name || reasonText(v)), now ? h('span', { class: 'pill ok' }, t('versions.today')) : null, chips(v)),
            h('small', { title: dateTime(v.created_at) }, [t('versions.number', { n: v.number }), v.name ? reasonText(v) : '', detailText(v), relTime(v.created_at)].filter(Boolean).join(' · ')),
            h('small', {}, [tn('versions.examples', v.approved), v.tests ? tn('versions.tests', v.tests) : ''].filter(Boolean).join(' · ')),
            v.jobs.length ? h('div', { class: 'vs-jobs' }, v.jobs.slice(0, 4).map((j) => h('a', { class: 'pill', href: `#/feintuning/training/${j.id}` }, icon('cpu', 12), j.name))) : null),
          h('div', { class: 'vs-actions' },
            h('button', { class: 'btn small', type: 'button', 'aria-expanded': String(open.id === v.id), onClick: () => {
              open.id = open.id === v.id ? '' : v.id;
              open.against = '';
              draw();
            } }, open.id === v.id ? t('versions.hide') : t('versions.show')),
            h('button', { class: 'icon-btn', type: 'button', title: t('versions.actions'), 'aria-label': t('versions.actions'), onClick: () => menu(v) }, icon('more', 22)))),
        box);
      onLongPress(row, () => menu(v));
      if (open.id === v.id) show(v, box);
      return row;
    }) : h('div', { class: 'empty glass' }, icon('clock', 28), h('h2', {}, t('versions.empty')), h('p', {}, t('versions.emptyText'))));
  }

  page.append(h('a', { class: 'back', href: `#/feintuning/daten/${data.dataset.id}` }, icon('chevron', 14), data.dataset.name),
    h('div', { class: 'page-head' }, h('div', {}, h('h1', {}, t('versions.title')), h('p', { class: 'muted' }, t('versions.intro'))),
      h('div', { class: 'ft-actions' },
        h('button', { class: 'btn', type: 'button', onClick: guard(async () => {
          const name = await promptDialog(t('versions.rememberTitle'), t('versions.name'));
          if (name) { await post(base, { name }); await reload(); }
        }) }, icon('star', 15), t('versions.remember')))),
    list,
    data.versions.length ? h('p', { class: 'field-help vs-note' }, t('versions.privacy'), ' ', h('button', { class: 'link', type: 'button', onClick: guard(async () => {
      if (!await confirmDialog(t('versions.forgetTitle'), t('versions.forgetText'), t('versions.forget'))) return;
      const r = await del(base);
      toast(tn('versions.forgotten', r.deleted));
      open.id = '';
      await reload();
    }) }, t('versions.forget'))) : null);
  draw();
}

// --- Training setup: choose a version (only shown when there is more than one) -----------------------------------------------------
export function versionField(onPick) {
  const select = h('select', { 'aria-label': t('versions.trainWith'), onChange: () => onPick(select.value) });
  const field = h('label', { class: 'field', hidden: true }, h('span', { class: 'field-label' }, t('versions.trainWith')), select,
    h('span', { class: 'field-help' }, t('versions.trainWithHelp')));
  const load = async (datasetId, wanted = '') => {
    field.hidden = true;
    clear(select);
    if (!datasetId) return;
    try {
      const { versions } = await get(`/finetune/datasets/${datasetId}/versions`);
      const usable = versions.filter((v) => v.approved >= 10);
      clear(select, h('option', { value: '' }, t('versions.latest')), usable.map((v) => h('option', { value: v.id },
        `${t('versions.number', { n: v.number })} · ${v.name || reasonText(v)} · ${tn('versions.examples', v.approved)}`)));
      select.value = usable.some((v) => v.id === wanted) ? wanted : '';
      field.hidden = usable.length < 2 && !select.value;
    } catch { /* the training simply uses today's state */ }
  };
  return { field, load };
}
