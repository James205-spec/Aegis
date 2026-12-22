// Einstellungen → Schlüssel & Zugänge: alle API-Schlüssel an einem Ort, nach Zweck geordnet, mit Status und Prüfung.
// Gespeichert wird über PUT /settings (verschlüsselt, protokolliert, im Abgleich Mac ↔ Pi), geprüft über /keys/…/check.
// i18n: all texts from the catalog
import { get, post, put } from '../api.js';
import { clear, confirmDialog, h, icon, relTime, toast } from '../ui.js';
import { lazy, t, tn } from '../i18n.js';

export const KEY_STATES = lazy(() => ({
  ok: { label: t('keys.geprueft'), cls: 'ok', icon: 'check' },
  gesetzt: { label: t('keys.hinterlegtUngeprueft'), cls: 'set', icon: 'key' },
  fehler: { label: t('keys.funktioniertNicht'), cls: 'bad', icon: 'alert' },
  unerreichbar: { label: t('keys.dienstNichtErreichbar'), cls: 'warn', icon: 'clock' },
  fehlt: { label: t('keys.fehlt'), cls: 'missing', icon: 'plus' },
}));

const FILTERS = lazy(() => [['alle', t('keys.alle')], ['bereit', t('keys.eingerichtet')], ['fehlt', t('keys.fehlt')], ['probleme', t('keys.probleme')]]);
const matchesFilter = (item, filter) => filter === 'alle'
  || (filter === 'bereit' && (item.state === 'ok' || item.state === 'gesetzt'))
  || (filter === 'fehlt' && item.state === 'fehlt')
  || (filter === 'probleme' && (item.state === 'fehler' || item.state === 'unerreichbar'));

export function stateBadge(item, withTime = true) {
  const s = KEY_STATES[item.state] || KEY_STATES.fehlt;
  return h('span', { class: `key-state ${s.cls}`, title: item.last_check?.message || '' }, icon(s.icon, 13), s.label,
    withTime && item.last_check?.at && item.state !== 'gesetzt' ? h('span', { class: 'key-time' }, relTime(item.last_check.at)) : null);
}

/** Kurzer Verweis in anderen Reitern: Status des Schlüssels und ein Knopf, der ihn in „Schlüssel & Zugänge“ öffnet. */
export function keyRef(item, open) {
  if (!item) return null;
  return h('div', { class: 'key-ref' },
    icon('key', 15), h('span', { class: 'grow' }, h('strong', {}, item.name), ' ', stateBadge(item, false)),
    h('button', { class: 'btn small', type: 'button', onClick: () => open(item.key) }, item.is_set || item.state !== 'fehlt' ? t('keys.verwalten') : t('keys.hinterlegen'), icon('chevron', 13)));
}

/**
 * Zeichnet den Reiter. `ctx`:
 *  - keys: Antwort von GET /keys (wird hier aktualisiert)
 *  - control(key): Eingabefeld einer normalen Einstellung (aus admin.js, schreibt in ctx.dirty)
 *  - dirty: ungespeicherte Werte normaler Einstellungen
 *  - focus: Schlüssel, der aufgeklappt werden soll
 *  - reload(): lädt /settings und /keys neu und zeichnet alles neu
 */
export function renderKeysTab(content, ctx) {
  let filter = ctx.filter || 'alle';
  let query = ctx.query || '';
  const open = new Set(ctx.focus ? [ctx.focus] : (ctx.open || []));
  const list = h('div', { class: 'key-groups' });
  const summary = h('section', { class: 'panel glass key-summary' });

  function drawSummary() {
    const { counts, total, sync } = ctx.keys;
    const ready = counts.ok + counts.gesetzt;
    const pct = total ? Math.round((ready / total) * 100) : 0;
    const recommended = ctx.keys.items.filter((i) => i.level === 'empfohlen' && i.state === 'fehlt');
    const checkAll = h('button', { class: 'btn', type: 'button', disabled: !(counts.ok + counts.gesetzt + counts.fehler + counts.unerreichbar) },
      icon('bolt', 15), t('keys.allePruefen'));
    checkAll.addEventListener('click', async () => {
      checkAll.disabled = true;
      clear(checkAll, h('span', { class: 'spinner' }), t('keys.wirdGeprueft'));
      try {
        ctx.keys = await post('/keys/check-all');
        const bad = ctx.keys.results.filter((r) => r.state === 'fehler');
        toast(bad.length ? tn('keys.notWorking', bad.length) : t('keys.alleHinterlegtenSchluesselGeprueft'), bad.length ? 'error' : 'info');
      } catch (error) { toast(error.message, 'error'); }
      drawSummary(); drawList();
    });
    const stat = (state, n) => h('button', {
      type: 'button', class: `key-stat ${KEY_STATES[state].cls} ${n ? '' : 'zero'}`,
      onClick: () => { filter = state === 'fehlt' ? 'fehlt' : (state === 'fehler' || state === 'unerreichbar') ? 'probleme' : 'bereit'; ctx.filter = filter; drawList(); drawToolbar(); },
    }, h('strong', {}, String(n)), h('span', {}, KEY_STATES[state].label));
    clear(summary,
      h('div', { class: 'key-summary-top' },
        h('div', { class: 'key-meter', style: { '--pct': `${pct}%` }, role: 'img', 'aria-label': t('keys.vonEingerichtet', { ready, total }) },
          h('strong', {}, `${ready}`), h('span', {}, t('keys.von', { total }))),
        h('div', { class: 'grow' },
          h('h3', {}, t('keys.schluesselZugaenge')),
          h('p', { class: 'muted' }, t('keys.alleAPISchluesselAn')),
          syncLine(sync)),
        checkAll),
      h('div', { class: 'key-stats' }, stat('ok', counts.ok), stat('gesetzt', counts.gesetzt), stat('fehler', counts.fehler + counts.unerreichbar), stat('fehlt', counts.fehlt)),
      recommended.length ? h('p', { class: 'note warn' }, icon('info', 14), h('span', {}, t('keys.empfohlenAberNochNicht'),
        recommended.map((r, i) => [i ? ', ' : '', h('button', { type: 'button', class: 'link', onClick: () => focusKey(r.key) }, r.name)]), '.')) : null);
  }

  const toolbar = h('div', { class: 'key-toolbar' });
  const search = h('input', { type: 'search', class: 'key-search', placeholder: t('keys.schluesselOderBereichSuchen'), value: query, 'aria-label': t('keys.schluesselSuchen') });
  search.addEventListener('input', () => { query = search.value; ctx.query = query; drawList(); });
  function drawToolbar() {
    clear(toolbar, h('label', { class: 'key-search-wrap' }, icon('search', 15), search),
      h('div', { class: 'segmented', role: 'tablist', 'aria-label': t('keys.filter') }, FILTERS.map(([id, label]) => h('button', {
        type: 'button', role: 'tab', class: filter === id ? 'active' : '', 'aria-selected': String(filter === id),
        onClick: () => { filter = id; ctx.filter = id; drawToolbar(); drawList(); },
      }, label))));
  }

  function focusKey(key) {
    open.add(key); ctx.open = [...open];
    filter = 'alle'; query = ''; search.value = ''; ctx.filter = filter; ctx.query = '';
    drawToolbar(); drawList();
    requestAnimationFrame(() => list.querySelector(`[data-key="${key}"]`)?.scrollIntoView({ behavior: 'smooth', block: 'center' }));
  }

  function drawList() {
    const q = query.trim().toLowerCase();
    const items = ctx.keys.items.filter((i) => matchesFilter(i, filter) && (!q || [i.name, i.purpose, ...i.used_by, i.key].join(' ').toLowerCase().includes(q)));
    if (!items.length) {
      clear(list, h('div', { class: 'panel glass empty-keys' }, icon('key', 22), h('p', { class: 'muted' }, q ? t('keys.keinSchluesselPasstZu', { query }) : t('keys.inDieserAnsichtIst'))));
      return;
    }
    clear(list, ctx.keys.groups.map((group) => {
      const inGroup = items.filter((i) => i.group === group.id);
      if (!inGroup.length) return null;
      const all = ctx.keys.items.filter((i) => i.group === group.id);
      const ready = all.filter((i) => i.state === 'ok' || i.state === 'gesetzt').length;
      return h('section', { class: 'key-group' },
        h('header', { class: 'key-group-head' }, h('span', { class: 'key-group-icon' }, icon(group.icon, 17)),
          h('div', { class: 'grow' }, h('h3', {}, group.title), h('p', { class: 'muted small' }, group.text)),
          h('span', { class: 'key-group-count' }, `${ready}/${all.length}`)),
        h('div', { class: 'panel glass key-list' }, inGroup.map(row)));
    }));
  }

  function row(item) {
    const expanded = open.has(item.key);
    const result = h('div', { class: 'key-result' });
    const head = h('button', {
      type: 'button', class: 'key-row-head', 'aria-expanded': String(expanded),
      onClick: () => { if (open.has(item.key)) open.delete(item.key); else open.add(item.key); ctx.open = [...open]; drawList(); },
    },
    h('span', { class: `key-dot ${KEY_STATES[item.state].cls}` }),
    h('span', { class: 'key-main' },
      h('span', { class: 'key-name' }, item.name, item.level === 'empfohlen' ? h('span', { class: 'badge ai' }, t('keys.empfohlen')) : null),
      h('span', { class: 'key-purpose' }, item.purpose)),
    h('span', { class: 'key-uses' }, item.used_by.slice(0, 3).map((u) => h('span', { class: 'tag' }, u)), item.used_by.length > 3 ? h('span', { class: 'tag' }, `+${item.used_by.length - 3}`) : null),
    stateBadge(item),
    h('span', { class: 'key-chevron' }, icon('down', 16)));
    const el = h('article', { class: `key-row ${expanded ? 'open' : ''}`, dataset: { key: item.key } }, head);
    if (expanded) el.append(body(item, result));
    return el;
  }

  function body(item, result) {
    const local = {};  // Werte nur dieses Schlüssels (Schlüssel + zugehörige Angaben)
    const secret = h('input', { type: 'password', autocomplete: 'off', spellcheck: 'false', class: 'key-input',
      placeholder: item.is_set ? t('keys.gespeichert', { hint: item.hint }) : t('keys.schluesselHierEinfuegen'),
      'aria-label': item.field_label });
    const eye = h('button', { type: 'button', class: 'btn icon-only', title: t('keys.eingabeZeigen'), 'aria-label': t('keys.eingabeZeigen'),
      onClick: () => { secret.type = secret.type === 'password' ? 'text' : 'password'; } }, icon('eye', 15));
    const extras = item.extras.map((key) => ctx.control(key, (value) => { local[key] = value; }));
    const save = h('button', { class: 'btn primary', type: 'button' }, icon('check', 15), item.testable ? t('keys.speichernPruefen') : t('common.save'));
    const check = item.testable ? h('button', { class: 'btn', type: 'button', disabled: item.state === 'fehlt' }, icon('bolt', 15), t('keys.pruefen')) : null;
    const remove = item.is_set ? h('button', { class: 'btn danger', type: 'button' }, icon('trash', 15), t('keys.entfernen')) : null;

    async function runCheck() {
      clear(result, h('span', { class: 'spinner' }), t('keys.gisFragtBeimDienst'));
      result.className = 'key-result';
      const res = await post(`/keys/${item.key}/check`);
      result.className = `key-result ${res.ok === true ? 'ok' : res.ok === null ? 'warn' : 'bad'}`;
      clear(result, icon(res.ok === true ? 'check' : res.ok === null ? 'clock' : 'alert', 15), h('span', {}, res.message));
      return res;
    }

    save.addEventListener('click', async () => {
      const values = { ...local };
      if (secret.value.trim()) values[item.key] = secret.value.trim();
      if (!Object.keys(values).length) { toast(t('keys.nichtsGeaendert')); return; }
      save.disabled = true;
      try {
        const saved = await put('/settings', values);
        (saved?.warnings || []).forEach((text) => toast(text, 'error'));
        Object.keys(values).forEach((k) => delete ctx.dirty[k]);
        secret.value = '';
        let message = t('keys.gespeichert2');
        if (item.testable) {
          await ctx.refreshKeys();
          const fresh = ctx.keys.items.find((i) => i.key === item.key);
          if (fresh && fresh.state !== 'fehlt') {
            const res = await post(`/keys/${item.key}/check`);
            message = res.message;
            ctx.lastResult = { key: item.key, ok: res.ok, message };
          }
        }
        toast(message, ctx.lastResult?.key === item.key && ctx.lastResult.ok === false ? 'error' : 'info');
        await ctx.reload();
      } catch (error) { toast(error.message, 'error'); save.disabled = false; }
    });
    check?.addEventListener('click', async () => {
      check.disabled = true;
      try { const res = await runCheck(); ctx.lastResult = { key: item.key, ok: res.ok, message: res.message }; await ctx.refreshKeys(); drawSummary(); drawList(); } catch (error) { toast(error.message, 'error'); check.disabled = false; }
    });
    remove?.addEventListener('click', async () => {
      if (!await confirmDialog(t('keys.schluesselEntfernen'), t('keys.wasDiesenSchluesselBraucht', { name: item.name }), t('keys.entfernen'))) return;
      try { await put('/settings', { [item.key]: '' }); toast(t('keys.schluesselEntfernt')); await ctx.reload(); } catch (error) { toast(error.message, 'error'); }
    });

    if (ctx.lastResult?.key === item.key) {
      const r = ctx.lastResult;
      result.className = `key-result ${r.ok === true ? 'ok' : r.ok === null ? 'warn' : 'bad'}`;
      clear(result, icon(r.ok === true ? 'check' : r.ok === null ? 'clock' : 'alert', 15), h('span', {}, r.message));
    } else if (item.last_check && item.state !== 'gesetzt') {
      result.className = `key-result ${item.state === 'ok' ? 'ok' : item.state === 'unerreichbar' ? 'warn' : 'bad'}`;
      clear(result, icon(KEY_STATES[item.state].icon, 15), h('span', {}, item.last_check.message, h('span', { class: 'key-time' }, ` · ${relTime(item.last_check.at)}`)));
    }

    return h('div', { class: 'key-body' },
      item.note ? h('p', { class: `note ${item.note.startsWith('Nicht') ? 'warn' : 'ok'}` }, icon('info', 14), item.note) : null,
      h('div', { class: 'key-cols' },
        h('div', { class: 'key-form' },
          h('label', { class: 'field' }, h('span', { class: 'field-label' }, item.field_label), h('div', { class: 'secret' }, secret, eye),
            h('span', { class: 'field-help' }, item.is_set ? t('keys.verschluesseltGespeichertUndNie') : t('keys.wirdMitAES256'))),
          extras,
          h('div', { class: 'row key-actions' }, save, check, remove),
          result,
          item.test_note ? h('p', { class: 'field-help' }, item.test_note) : null),
        h('aside', { class: 'key-help' },
          item.steps.length ? [h('h4', {}, t('keys.soBekommenSieIhn')), h('ol', { class: 'howto' }, item.steps.map((s) => h('li', {}, s)))] : null,
          item.get_url ? h('a', { class: 'btn small', href: item.get_url, target: '_blank', rel: 'noopener noreferrer' }, icon('external', 13), new URL(item.get_url).hostname.replace(/^www\./, '')) : null,
          item.cost ? h('p', { class: 'key-cost' }, h('strong', {}, t('keys.kosten')), item.cost) : null,
          item.used_by.length ? h('p', { class: 'key-cost' }, h('strong', {}, t('keys.genutztVon')), item.used_by.join(', ')) : null)));
  }

  // WhatsApp hat keine API für private Nummern: statt eines Schlüssels der automatische Abgleich
  const whatsappHint = h('p', { class: 'note key-hint' }, icon('bubbles', 14), h('span', {},
    h('strong', {}, t('keys.whatsappBrauchtKeinenSchluessel')),
    t('keys.dieOffizielleAPIGilt'),
    h('a', { href: '#/whatsapp/auto' }, t('keys.automatischenAbgleichEinrichten'))));

  drawSummary();
  drawToolbar();
  drawList();
  content.append(summary, toolbar, list, whatsappHint);
  if (ctx.focus) {
    requestAnimationFrame(() => list.querySelector(`[data-key="${ctx.focus}"]`)?.scrollIntoView({ block: 'center' }));
    ctx.focus = null;
  }
}

function syncLine(sync) {
  if (!sync || sync.role === 'aus') return h('p', { class: 'key-sync muted small' }, icon('server', 13), t('keys.giltFuerDiesesGeraet'));
  if (sync.role === 'client') return h('p', { class: 'key-sync small' }, icon('refresh', 13), t('keys.abgleichMitAktivAenderungen', { server_name: sync.server_name }));
  return h('p', { class: 'key-sync small' }, icon('refresh', 13), t('keys.dieserServerGleichtMit', { devices: sync.devices, v2: sync.devices === 1 ? t('keys.geraet') : t('keys.geraeten') }));
}

export async function loadKeys() {
  return get('/keys');
}
