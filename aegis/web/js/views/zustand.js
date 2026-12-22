// Health page (roadmap P2): every device, service and background loop with its state and, where Ægis can do it, a
// repair button. The findings come from aegis/zustand.py as code + data, the sentences are health.<code> in the catalog.
// i18n: all texts from the catalog
import { get, post } from '../api.js';
import { t, tn } from '../i18n.js';
import { clear, dateTime, h, icon, num, relTime, toast, whenDropdownsClosed } from '../ui.js';

if (!document.getElementById('zustand-css')) {
  document.head.append(h('link', { id: 'zustand-css', rel: 'stylesheet', href: '/static/css/zustand.css' }));
}

const EVERY = 15000;
const GROUPS = [['geraete', 'monitor'], ['dienste', 'plug'], ['hintergrund', 'refresh']];
const GLYPH = { ok: 'check', hinweis: 'alert', fehler: 'x', ruht: 'moon', aus: 'minus' };
const SIZES = new Set(['frei', 'gesamt']);

const gigabytes = (value) => `${num(Math.round(value / 1024 ** 3))} GB`;
const duration = (value) => (value < 120 ? `${value} s` : value < 7200 ? `${Math.round(value / 60)} min` : `${Math.round(value / 3600)} h`);
const shown = (key, value) => (SIZES.has(key) ? gigabytes(value) : key === 'seit' ? relTime(value) : key === 'sekunden' ? duration(value) : String(value));
const sentence = (item) => t(`health.${item.code}`, Object.fromEntries(Object.entries(item.data).map(([key, value]) => [key, shown(key, value)])));

function nameOf(item) {
  if (item.name) return item.name;
  const [kind, rest] = item.key.split(':');
  return kind === 'schleife' ? t(`health.loop.${rest}`) : t(`health.name.${kind}`);
}

function row(item, where, reload) {
  const actions = [];
  if (item.fix) {
    const button = h('button', { class: 'btn primary small', type: 'button', 'aria-label': `${t('health.repair')}: ${nameOf(item)}` }, icon('bolt', 14), t('health.repair'));
    button.addEventListener('click', async () => {
      button.disabled = true;
      clear(button, h('span', { class: 'spinner' }), t('health.repairing'));
      try {
        const data = await post('/zustand/beheben', { punkt: item.key, ort: where });
        const after = (where === 'server' ? data.server.punkte : data.hier.punkte)?.find((other) => other.key === item.key);
        toast(!after || after.state === 'ok' ? t('health.repaired', { name: nameOf(item) }) : t('health.stillThere', { name: nameOf(item) }), after && after.state === 'fehler' ? 'error' : undefined);
        reload(data);
      } catch (error) { toast(error.message, 'error'); reload(); }
    });
    actions.push(button);
  }
  if (item.link && item.state !== 'ok' && where === 'hier') actions.push(h('a', { class: 'btn small', href: item.link }, t('health.open')));
  return h('li', { class: `hl-item ${item.state}`, 'data-key': item.key },
    h('span', { class: 'hl-dot', role: 'img', 'aria-label': t(`health.state.${item.state}`) }, icon(GLYPH[item.state], 13)),
    h('div', { class: 'hl-text' }, h('strong', {}, nameOf(item)), h('span', { title: item.data.seit ? dateTime(item.data.seit) : null }, sentence(item))),
    actions.length ? h('div', { class: 'hl-actions' }, actions) : null);
}

function groupPanel(id, glyph, items, where, reload) {
  if (!items.length) return null;
  const bad = items.filter((item) => item.state === 'fehler' || item.state === 'hinweis');
  const calm = items.filter((item) => !bad.includes(item));
  // A dozen healthy loops are one line; what needs a look is always in the open
  const fold = id === 'hintergrund' && calm.length > 3;
  const key = `${where}:${id}`;
  const list = (rows) => h('ul', { class: 'hl-list' }, rows.map((item) => row(item, where, reload)));
  return h('section', { class: 'panel glass hl-group' },
    h('h3', {}, icon(glyph, 17), t(`health.group.${id}`)),
    bad.length || !fold ? list(fold ? bad : items) : null,
    fold ? h('details', { open: opened.has(key) ? true : null, onToggle: (event) => (event.currentTarget.open ? opened.add(key) : opened.delete(key)) },
      h('summary', {}, tn('health.loopsFine', calm.length)), list(calm)) : null);
}

function devicePart(part, where, title, reload) {
  if (part.erreichbar === false) {
    return [h('section', { class: 'panel glass hl-hero fehler' }, h('span', { class: 'hl-big' }, icon('x', 26)),
      h('div', {}, h('h2', {}, t('health.serverAway', { name: part.name })), h('p', { class: 'muted' }, part.meldung)))];
  }
  const { fehler, hinweis, ok } = part.anzahl;
  const headline = fehler ? tn('health.errors', fehler) : hinweis ? tn('health.hints', hinweis) : t('health.allGood');
  return [
    h('section', { class: `panel glass hl-hero ${part.zustand}` }, h('span', { class: 'hl-big' }, icon(GLYPH[part.zustand], 26)),
      h('div', {}, h('h2', {}, headline), h('p', { class: 'muted' }, `${title}${part.geraet} · Ægis ${part.version} · ${t('health.checksOk', { n: num(ok) })}`))),
    ...GROUPS.map(([id, glyph]) => groupPanel(id, glyph, part.punkte.filter((item) => item.group === id), where, reload)),
    part.fehler.length ? h('section', { class: 'panel glass hl-group' }, h('h3', {}, icon('notes', 17), t('health.lastErrors')),
      h('p', { class: 'muted small' }, t('health.lastErrorsText')),
      h('details', { open: opened.has(`${where}:log`) ? true : null, onToggle: (event) => (event.currentTarget.open ? opened.add(`${where}:log`) : opened.delete(`${where}:log`)) },
        h('summary', {}, tn('health.errorCount', part.fehler.length)),
        h('ul', { class: 'hl-log' }, part.fehler.map((entry) => h('li', {}, h('time', {}, relTime(entry.am)), h('code', {}, entry.quelle.replace(/^aegis\./, '')),
          h('span', {}, entry.text, entry.anzahl > 1 ? h('b', {}, ` ×${num(entry.anzahl)}`) : null)))))) : null,
  ].filter(Boolean);
}

const opened = new Set();  // folds stay open across the live refresh

export async function renderZustand(main) {
  const body = h('div', { class: 'hl' });
  const again = h('button', { class: 'btn', type: 'button' }, icon('refresh', 16), t('health.checkAgain'));
  const page = h('div', { class: 'page' }, h('header', { class: 'page-head' }, h('div', {}, h('h1', {}, t('health.title')), h('p', { class: 'muted' }, t('health.intro'))), again), body);
  const draw = (data) => clear(body, [
    ...(data.server ? devicePart(data.server, 'server', '', reload) : []),
    ...devicePart(data.hier, 'hier', data.server ? `${t('health.thisDevice')} · ` : '', reload)]);
  async function reload(data) { draw(data || await get('/zustand')); }
  again.addEventListener('click', async () => {
    again.disabled = true;
    try { await reload(); } catch (error) { toast(error.message, 'error'); }
    again.disabled = false;
  });
  await reload();
  clear(main, page);
  const timer = setInterval(async () => {
    if (!page.isConnected) { clearInterval(timer); return; }
    if (document.hidden || body.querySelector('button:disabled') || body.contains(document.activeElement)) return;
    try { const data = await get('/zustand'); whenDropdownsClosed(() => { if (page.isConnected) draw(data); }); } catch { /* next round */ }
  }, EVERY);
  return () => clearInterval(timer);
}
