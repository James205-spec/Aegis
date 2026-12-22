// KI-Radar: neue Modelle, Repos, Releases und Ankündigungen – laufend geprüft, das Wichtige zuerst.
// i18n: all texts from the catalog
import { del, get, patch, post, put } from '../api.js';
import { actionSheet, bytes, clear, confirmDialog, h, icon, relTime, toast, whenDropdownsClosed } from '../ui.js';
import { onLongPress } from '../native.js';
import { fromServer, lazy, locale, t } from '../i18n.js';

if (!document.getElementById('radar-css')) {
  document.head.append(h('link', { id: 'radar-css', rel: 'stylesheet', href: '/static/css/radar.css' }));
}

const KIND_ICONS = { modell: 'cpu', repo: 'code', release: 'download', beitrag: 'file', post: 'chat' };
const FILTERS = lazy(() => [['', t('radar.alles')], ['modell', t('radar.modelle')], ['repo', t('radar.repos')], ['release', t('radar.releases')], ['beitrag', t('radar.blogsChangelogs')], ['post', t('radar.posts')]]);
// Names the server sends: source kinds and item kinds by key, built-in source names by their German wording,
// the next report time ("heute um 21:00 Uhr") by its pattern.
const kindName = (kind, label) => t(`radarkind.${kind}`, null, label);
const builtinName = (name) => fromServer(`radarsrc.${String(name || '').toLowerCase().replace(/[^a-z0-9]/g, '')}`, name);
const sourceName = (source) => (source.builtin ? builtinName(source.name) : source.name);
const NEXT_LABEL = /^(heute|morgen) um (\d{1,2}:\d{2}) Uhr$/;
function nextLabel(text) {
  if (!text) return text;
  const match = NEXT_LABEL.exec(text);
  if (match) return t(match[1] === 'heute' ? 'radar.nextToday' : 'radar.nextTomorrow', { time: match[2] });
  return fromServer('radar.nextSoon', text);
}
const STATUS = lazy(() => ({
  ok: [t('radar.laeuft'), 'ok'], neu: [t('radar.nochNichtGeprueft'), 'neu'], fehler: [t('radar.fehler'), 'fehler'], schluessel: [t('radar.schluesselFehlt'), 'ruht'],
  pausiert: [t('radar.paused'), 'ruht'], budget: [t('radar.monatslimitErreicht'), 'fehler'],
}));
const INTERVALS = lazy(() => [[0, t('radar.standard')], [60, t('radar.1Minute')], [120, t('radar.2Minuten')], [300, t('radar.5Minuten')], [900, t('radar.15Minuten')], [3600, t('radar.1Stunde')], [21600, t('radar.6Stunden')]]);
const GROUP_HELP = lazy(() => ({
  models: t('radar.sobaldEinAnbieterEin'),
  x: t('radar.xHelp'),
  instagram: t('radar.nurUeberDieOffizielle'),
  page: t('radar.seitenOhneFeedGis'),
  github_search: t('radar.neuAngelegteReposDie'),
}));

const every = (seconds) => (seconds < 3600 ? t('radar.alleMin', { v1: Math.round(seconds / 60) }) : t('radar.alleH', { v1: Math.round(seconds / 3600) }));
const dayLabel = (ts) => {
  const date = new Date(ts * 1000);
  const today = new Date();
  const start = new Date(today.getFullYear(), today.getMonth(), today.getDate()).getTime();
  if (ts * 1000 >= start) return t('radar.heute');
  if (ts * 1000 >= start - 86400000) return t('radar.gestern');
  return date.toLocaleDateString(locale(), { weekday: 'long', day: 'numeric', month: 'long' });
};
const clock = (ts) => new Date(ts * 1000).toLocaleTimeString(locale(), { hour: '2-digit', minute: '2-digit' });

export async function renderRadar(main, parts, query) {
  const page = h('div', { class: 'page radar' });
  clear(main, page);
  const meta = await get('/radar/meta');
  let timer = 0;
  const cleanup = () => clearInterval(timer);
  if (parts[0] === 'quellen') await sourcesView(page, meta);
  else if (parts[0] === 'berichte') await reportsView(page, meta, query);
  else {
    const refresh = await feedView(page, meta, query);
    // Solange die Seite offen ist, alle 30 Sekunden nach Neuem sehen
    timer = setInterval(() => { if (page.isConnected && document.visibilityState === 'visible') whenDropdownsClosed(() => refresh(true)); }, 30000);
  }
  return cleanup;
}

function statusPill(meta) {
  const s = meta.status;
  if (!meta.polls_here) return h('span', { class: 'radar-live' }, h('i', { class: 'radar-dot ok' }), t('radar.laeuftAufDemGis'));
  if (!s.running) return h('span', { class: 'radar-live' }, h('i', { class: 'radar-dot ruht' }), t('radar.hintergrunddienstAus'));
  return h('span', { class: 'radar-live', title: s.next_check ? t('radar.naechstePruefung', { next_check: relTime(s.next_check) }) : '' },
    h('i', { class: `radar-dot ${s.busy ? 'busy' : 'ok'}` }),
    s.busy ? t('radar.prueftGeradeQuellen', { busy: s.busy }) : s.last_check ? t('radar.zuletztGeprueft', { last_check: relTime(s.last_check) }) : t('radar.startet'));
}

function bars(stats) {
  const max = Math.max(1, ...stats.map((day) => day.total));
  return h('div', { class: 'radar-bars', role: 'img', 'aria-label': t('radar.fundeJeTagIn') },
    stats.map((day) => h('div', { class: 'radar-bar', title: t('radar.funde', { v1: new Date(day.day).toLocaleDateString(locale(), { day: 'numeric', month: 'short' }), total: day.total, v3: day.kinds.modell ? t('radar.davonModelle', { modell: day.kinds.modell }) : '' }) },
      h('i', { style: { height: `${Math.round((day.total / max) * 100)}%` } },
        day.kinds.modell ? h('b', { style: { height: `${Math.round((day.kinds.modell / day.total) * 100)}%` } }) : null))));
}

// --- Neuigkeiten -------------------------------------------------------------------------------
async function feedView(page, meta, query) {
  const state = { kind: '', q: '', important: false, marked: false, items: [], models: [], more: true };
  const highlight = Number(query?.get('eintrag')) || 0;
  const list = h('div', { class: 'radar-feed' });
  const hero = h('div', { class: 'radar-models' });
  const head = h('div', { class: 'radar-status' });
  const filters = h('div', { class: 'segmented radar-filters', role: 'tablist' });
  const chart = h('div', { class: 'radar-chart-box' }, bars(meta.stats));

  function drawHead() {
    const s = meta.status;
    clear(head,
      statusPill(meta),
      h('a', { class: 'radar-count', href: '#/radar/quellen' }, h('b', {}, s.active), t('radar.vonQuellenAktiv', { sources: s.sources })),
      s.errors ? h('a', { class: 'radar-count warn', href: '#/radar/quellen' }, icon('alert', 13), t('radar.mitFehler', { errors: s.errors })) : null,
      s.needs_key ? h('a', { class: 'radar-count', href: '#/radar/quellen' }, icon('key', 13), t('radar.ruhenOhneSchluessel', { needs_key: s.needs_key })) : null);
  }

  function modelCard(item) {
    const seen = [item.source, ...item.also].map(builtinName);
    return h('a', { class: `radar-model glass ${item.new ? 'new' : ''}`, href: item.url || `#/radar?eintrag=${item.id}`, target: item.url ? '_blank' : null, rel: 'noopener' },
      h('div', { class: 'radar-model-top' }, h('span', { class: 'pill' }, item.provider || t('radar.modell')), item.new ? h('span', { class: 'radar-new' }, t('radar.newWord')) : null,
        h('time', {}, relTime(item.at))),
      h('strong', {}, item.meta.label || item.title.split('/').pop()),
      h('code', {}, item.title),
      h('span', { class: 'radar-seen' }, icon('radar', 12), seen.length > 1 ? t('radar.quellen', { seenCount: seen.length, slice: seen.slice(0, 3).join(', ') }) : t('radar.gesehenBei', { v1: seen[0] })));
  }

  function row(item) {
    const star = h('button', {
      class: `icon-btn radar-star ${item.marked ? 'on' : ''}`, type: 'button', title: item.marked ? t('radar.nichtMehrMerken') : t('radar.merken'), 'aria-pressed': String(item.marked),
      onClick: async () => {
        try {
          await post(`/radar/items/${item.id}/mark`, { marked: !item.marked });
          item.marked = !item.marked;
          star.classList.toggle('on', item.marked);
          star.title = item.marked ? t('radar.nichtMehrMerken') : t('radar.merken');
        } catch (error) { toast(error.message, 'error'); }
      },
    }, icon('star', 16));
    const facts = [];
    if (item.meta.stars) facts.push(`★ ${item.meta.stars.toLocaleString(locale())}`);
    if (item.meta.points) facts.push(t('radar.punkte', { points: item.meta.points }));
    if (item.meta.likes) facts.push(`♥ ${item.meta.likes.toLocaleString(locale())}`);
    if (item.meta.language) facts.push(item.meta.language);
    if (item.meta.task) facts.push(item.meta.task);
    const title = item.kind === 'modell' ? [h('span', { class: 'radar-lead' }, t('radar.neuesModell')), ' ', item.title] : item.title;
    return h('article', { class: `radar-item ${item.priority} ${item.new ? 'new' : ''} ${item.id === highlight ? 'focus' : ''}`, dataset: { id: item.id } },
      h('span', { class: `radar-kind ${item.kind}`, title: t(`radaritem.${item.kind}`, null, item.kind_label) }, icon(KIND_ICONS[item.kind] || 'file', 17)),
      h('div', { class: 'radar-body' },
        h('div', { class: 'radar-line' },
          item.url ? h('a', { class: 'radar-title', href: item.url, target: '_blank', rel: 'noopener' }, title) : h('span', { class: 'radar-title' }, title),
          item.priority === 'hoch' ? h('span', { class: 'badge radar-hot', title: item.meta.why || t('radar.wichtig') }, t('radar.importantWord')) : null,
          item.new ? h('span', { class: 'radar-new' }, t('radar.newWord')) : null),
        item.meta.kurz ? h('p', { class: 'radar-kurz' }, icon('spark', 13), item.meta.kurz) : null,
        item.summary && item.summary !== item.title ? h('p', { class: 'radar-summary' }, item.summary) : null,
        h('div', { class: 'radar-foot' },
          h('span', {}, builtinName(item.source)), item.provider && !item.source.includes(item.provider) ? h('span', {}, item.provider) : null,
          ...facts.map((fact) => h('span', {}, fact)),
          item.also.length ? h('span', { title: item.also.join(', ') }, t('radar.auchBei', { slice: item.also.slice(0, 2).join(', '), v2: item.also.length > 2 ? ` +${item.also.length - 2}` : '' })) : null,
          item.meta.discussion ? h('a', { href: item.meta.discussion, target: '_blank', rel: 'noopener' }, t('radar.diskussion')) : null)),
      h('time', { class: 'radar-time', title: new Date(item.at * 1000).toLocaleString(locale()) }, item.baseline ? '' : clock(item.at)),
      star);
  }

  function drawList() {
    const plain = !state.kind && !state.q && !state.marked && !state.important;
    hero.hidden = !plain || !state.models.length;
    if (!hero.hidden) {
      clear(hero, h('h2', { class: 'section-title' }, icon('cpu', 18), t('radar.neueModelle'), h('small', {}, t('radar.dieLetztenDreiWochen'))),
        h('div', { class: 'radar-model-grid' }, state.models.map(modelCard)));
    }
    if (!state.items.length) {
      clear(list, h('div', { class: 'empty glass' }, icon('pulse', 28), h('h2', {}, state.q || state.kind || state.marked || state.important ? t('radar.nichtsGefunden') : t('radar.dasRadarLaeuftSich')),
        h('p', { class: 'muted' }, state.marked ? t('radar.mitDemSternMerken') : state.q || state.kind || state.important ? t('radar.fuerDieseAuswahlGibt')
          : t('radar.beimErstenDurchlaufMerkt'))));
      return;
    }
    let group = '';
    const nodes = [];
    for (const item of state.items) {
      const label = dayLabel(item.at);
      if (label !== group) { group = label; nodes.push(h('h3', { class: 'radar-day' }, label)); }
      nodes.push(row(item));
    }
    if (state.more) {
      nodes.push(h('button', { class: 'btn radar-more', type: 'button', onClick: () => load(true) }, t('radar.aeltereAnzeigen')));
    }
    clear(list, nodes);
    list.querySelector('.radar-item.focus')?.scrollIntoView({ block: 'center' });
  }

  async function load(append = false) {
    const params = new URLSearchParams({ limit: '60' });
    if (state.kind) params.set('kind', state.kind);
    if (state.q) params.set('q', state.q);
    if (state.important) params.set('wichtig', 'true');
    if (state.marked) params.set('gemerkt', 'true');
    if (append && state.items.length) params.set('before', String(state.items[state.items.length - 1].at));
    const data = await get(`/radar/items?${params}`);
    state.items = append ? [...state.items, ...data.items] : data.items;
    if (!append) state.models = data.models;
    state.more = data.items.length === 60;
    drawList();
  }

  function drawFilters() {
    clear(filters, FILTERS.map(([id, label]) => h('button', {
      type: 'button', role: 'tab', class: state.kind === id && !state.marked ? 'active' : '', 'aria-selected': String(state.kind === id && !state.marked),
      onClick: () => { state.kind = id; state.marked = false; drawFilters(); load().catch((error) => toast(error.message, 'error')); },
    }, label)),
    h('button', { type: 'button', role: 'tab', class: state.marked ? 'active' : '', onClick: () => { state.marked = true; state.kind = ''; drawFilters(); load().catch((error) => toast(error.message, 'error')); } }, icon('star', 13), t('radar.gemerkt')));
  }

  let typing = 0;
  const search = h('input', {
    type: 'search', class: 'radar-search', placeholder: t('radar.suchenAnbieterModellStichwort'), 'aria-label': t('radar.kiRadarDurchsuchen'),
    onInput: (event) => { clearTimeout(typing); typing = setTimeout(() => { state.q = event.target.value.trim(); load().catch(() => {}); }, 250); },
  });
  const important = h('label', { class: 'radar-check' }, h('input', { type: 'checkbox', onChange: (event) => { state.important = event.target.checked; load().catch(() => {}); } }), t('radar.nurWichtiges'));
  const notify = deliveryPanel(meta);
  const pollBtn = h('button', {
    class: 'btn', type: 'button',
    onClick: async () => {
      try {
        const { started } = await post('/radar/poll', {});
        toast(t('radar.quellenWerdenGeprueft', { started }));
        setTimeout(() => whenDropdownsClosed(refresh), 2500);
        setTimeout(() => whenDropdownsClosed(refresh), 8000);
      } catch (error) { toast(error.message, 'error'); }
    },
  }, icon('refresh', 15), t('radar.jetztPruefen'));

  clear(page,
    h('header', { class: 'page-head' },
      h('div', {}, h('h1', {}, t('radar.kiRadar')),
        h('p', { class: 'muted' }, t('radar.neueModelleReposUnd')),
        head),
      h('div', { class: 'radar-actions' }, meta.can_manage && meta.polls_here ? pollBtn : null,
        h('a', { class: 'btn', href: '#/radar/berichte' }, icon('file', 15), t('radar.abendberichte')),
        h('a', { class: 'btn', href: '#/radar/quellen' }, icon('rss', 15), t('radar.quellen2')))),
    h('div', { class: 'radar-top' },
      notify,
      h('section', { class: 'panel glass radar-chart' }, h('h3', {}, icon('chart', 16), t('radar.fundeDerLetzten14'), h('small', {}, t('radar.hellNeueModelle'))), chart)),
    hero,
    h('div', { class: 'radar-tools' }, filters, h('span', { class: 'grow' }), important, search),
    list);
  drawHead();
  drawFilters();
  await load();
  if (meta.new) post('/radar/seen').catch(() => {});

  async function refresh(quiet = false) {
    try {
      Object.assign(meta, await get('/radar/meta'));
      drawHead();
      clear(chart, bars(meta.stats));
      window.dispatchEvent(new Event('aegis:refresh'));
      if (!quiet || meta.new) { await load(); if (meta.new) post('/radar/seen').catch(() => {}); }
    } catch { /* nächster Versuch beim nächsten Takt */ }
  }
  return refresh;
}

// --- Benachrichtigungen: aus · dauernd · Abend-PDF · beides -------------------------------------------
const DELIVERY_ORDER = ['aus', 'sofort', 'abend', 'beides'];
async function savePrefs(meta, changes) {
  const out = await put('/radar/prefs', changes);
  Object.assign(meta, { delivery: out.delivery, notify: out.notify, digest_time: out.digest_time, compare: out.compare,
    own_time: out.own_time, own_compare: out.own_compare });
  try { const next = await get('/radar/berichte'); meta.digest_next = next.next; meta.digest_next_label = next.next_label; } catch { /* egal */ }
  return out;
}

function deliveryPanel(meta, { full = false } = {}) {
  const box = h('section', { class: 'panel glass radar-notify', 'data-delivery': meta.delivery });
  function draw() {
    box.dataset.delivery = meta.delivery;
    const instant = ['sofort', 'beides'].includes(meta.delivery);
    const evening = ['abend', 'beides'].includes(meta.delivery);
    const level = h('select', {
      'aria-label': t('radar.welcheNeuigkeitenSofortMelden'),
      onChange: async (event) => { try { await savePrefs(meta, { notify: event.target.value }); toast(t('radar.gespeichert')); } catch (error) { toast(error.message, 'error'); } },
    }, ['wichtig', 'alle'].map((id) => h('option', { value: id, selected: id === meta.notify }, t(`radar.notify.${id}`, null, meta.notify_options[id]))));
    clear(box,
      h('h3', {}, icon('bell', 16), t('radar.benachrichtigungen')),
      h('div', { class: 'segmented radar-delivery', role: 'radiogroup', 'aria-label': t('radar.benachrichtigungen') },
        DELIVERY_ORDER.map((id) => h('button', {
          type: 'button', role: 'radio', class: meta.delivery === id ? 'active' : '', 'aria-checked': String(meta.delivery === id), dataset: { id },
          onClick: async () => {
            if (meta.delivery === id) return;
            try { await savePrefs(meta, { delivery: id }); draw(); toast(id === 'aus' ? t('radar.benachrichtigungenAus') : t('radar.switchedOn', { label: t(`radar.delivery.${id}`, null, meta.delivery_options[id]) })); } catch (error) { toast(error.message, 'error'); }
          },
        }, t(`radar.delivery.${id}`, null, meta.delivery_options[id])))),
      h('p', { class: 'muted small radar-delivery-help' }, t(`radar.deliveryHelp.${meta.delivery}`, null, meta.delivery_help[meta.delivery])),
      instant ? h('label', { class: 'radar-row' }, h('span', {}, t('radar.sofortMelden')), level) : null,
      evening ? h('div', { class: 'radar-evening' },
        h('span', { class: 'radar-evening-line' }, icon('file', 14), h('span', {}, t('radar.pdfTaeglichUmUhr', { digest_time: meta.digest_time }),
          meta.digest_next_label ? h('small', {}, t('radar.naechsterBericht', { digest_next_label: nextLabel(meta.digest_next_label) })) : null)),
        h('span', { class: 'radar-evening-line' }, icon('chart', 14), t('radar.vergleichMit', { compare: meta.compare })),
        full ? null : h('a', { class: 'radar-evening-link', href: '#/radar/berichte' }, t('radar.uhrzeitVergleichsmodellUndBerichte'), icon('chevron', 13))) : null,
      !full && !evening ? h('a', { class: 'radar-evening-link', href: '#/radar/berichte' }, t('radar.abendberichteAnsehen'), icon('chevron', 13)) : null);
  }
  draw();
  box.redraw = draw;
  return box;
}

// --- Abendberichte ---------------------------------------------------------------------------------
const MODEL_SUGGESTIONS = ['Claude Opus 5.5', 'Claude Sonnet 5.5', 'Claude Fable 5.2', 'GPT-6', 'Gemini 3.5 Pro', 'Grok 5', 'DeepSeek V4', 'Mistral Large 3'];

async function reportsView(page, meta, query) {
  const focus = Number(query?.get('bericht')) || 0;
  const list = h('div', { class: 'radar-reports' });
  const panel = deliveryPanel(meta, { full: true });
  const time = h('input', {
    type: 'time', value: meta.digest_time, 'aria-label': t('radar.uhrzeitDesAbendberichts'), step: 300,
    onChange: async (event) => {
      try { await savePrefs(meta, { digest_time: event.target.value }); panel.redraw(); toast(t('radar.derAbendberichtKommtUm', { digest_time: meta.digest_time })); } catch (error) { toast(error.message, 'error'); }
    },
  });
  const compare = h('input', {
    type: 'text', value: meta.compare, list: 'radar-models', maxlength: 80, 'aria-label': t('radar.vergleichsmodell'), placeholder: meta.digest_defaults.compare,
    onChange: async (event) => {
      try { await savePrefs(meta, { compare: event.target.value }); event.target.value = meta.compare; panel.redraw(); toast(t('radar.neueModelleWerdenMit', { compare: meta.compare })); } catch (error) { toast(error.message, 'error'); }
    },
  });
  const reset = h('button', {
    class: 'btn small', type: 'button',
    onClick: async () => {
      try { await savePrefs(meta, { compare: '', digest_time: '' }); time.value = meta.digest_time; compare.value = meta.compare; panel.redraw(); toast(t('radar.standardWiederhergestellt')); } catch (error) { toast(error.message, 'error'); }
    },
  }, t('radar.standard'));
  const make = h('button', {
    class: 'btn primary', type: 'button',
    onClick: async () => {
      make.disabled = true;
      clear(make, h('span', { class: 'spinner' }), t('radar.erstellt'));
      try {
        const report = await post('/radar/berichte', {});
        toast(t('radar.berichtMitMeldungenErstellt', { items: report.items }));
        await draw(report.id);
        download(report);
      } catch (error) { toast(error.message, 'error'); }
      make.disabled = false;
      clear(make, icon('file', 15), t('radar.jetztErstellen'));
    },
  }, icon('file', 15), t('radar.jetztErstellen'));

  function download(report) {
    const link = h('a', { href: report.url, download: report.name });
    document.body.append(link); link.click(); link.remove();
  }

  function card(report) {
    const day = new Date(`${report.day}T12:00:00`).toLocaleDateString(locale(), { weekday: 'long', day: 'numeric', month: 'long' });
    const actions = [
      { label: t('radar.pdfLaden'), icon: 'download', run: () => download(report) },
      { label: t('common.delete'), icon: 'trash', danger: true, run: async () => {
        if (!await confirmDialog(t('radar.berichtLoeschen'), t('radar.derBerichtVomUnd', { day }))) return;
        await del(`/radar/berichte/${report.id}`); toast(t('radar.berichtGeloescht')); await draw();
      } },
    ];
    const row = h('article', { class: `radar-report glass ${report.id === focus ? 'focus' : ''}`, dataset: { id: report.id } },
      h('button', { class: 'radar-report-main', type: 'button', disabled: !report.url, onClick: () => download(report), 'aria-label': t('radar.berichtVomLaden', { day }) },
        h('span', { class: 'radar-report-icon' }, icon('file', 20)),
        h('span', { class: 'radar-report-text' },
          h('strong', {}, day, report.origin === 'abend' ? null : h('span', { class: 'badge' }, t('radar.vorschau'))),
          report.headline ? h('span', { class: 'radar-report-head' }, report.headline) : null,
          h('span', { class: 'radar-report-facts' },
            h('span', {}, t('radar.modelle2', { models: report.models })), h('span', {}, t('radar.importantCount', { n: report.important })), h('span', {}, t('radar.meldungen', { items: report.items })),
            report.images ? h('span', {}, t('radar.bilder', { images: report.images })) : null, h('span', {}, `vs. ${report.compare}`),
            report.size ? h('span', {}, bytes(report.size)) : null))),
      h('button', { class: 'icon-btn radar-report-more', type: 'button', title: t('radar.aktionen'), onClick: () => actionSheet({ title: t('radar.berichtVom', { day }), actions }) }, icon('more', 16)));
    onLongPress(row, () => actionSheet({ title: t('radar.berichtVom', { day }), actions }));
    return row;
  }

  async function draw(highlight = 0) {
    const data = await get('/radar/berichte');
    meta.digest_next = data.next;
    meta.digest_next_label = data.next_label;
    if (!data.reports.length) {
      clear(list, h('div', { class: 'empty glass' }, icon('file', 28), h('h2', {}, t('radar.nochKeinAbendbericht')),
        h('p', { class: 'muted' }, ['abend', 'beides'].includes(meta.delivery)
          ? t('radar.derErsteKommtOder', { v1: nextLabel(data.next_label) || t('radar.umUhr', { digest_time: meta.digest_time }) })
          : t('radar.waehlenSieObenAbend'))));
      return;
    }
    clear(list, data.reports.map(card));
    if (highlight) list.querySelector(`[data-id="${highlight}"]`)?.classList.add('focus');
    list.querySelector('.radar-report.focus')?.scrollIntoView({ block: 'center' });
  }

  clear(page,
    h('a', { class: 'back', href: '#/radar' }, icon('chevron', 14), t('radar.kiRadar')),
    h('header', { class: 'page-head' },
      h('div', {}, h('h1', {}, t('radar.abendberichte')),
        h('p', { class: 'muted' }, t('radar.einmalAmTagEin'))),
      h('div', { class: 'radar-actions' }, make)),
    h('div', { class: 'radar-top radar-report-top' },
      panel,
      h('section', { class: 'panel glass radar-digest-settings' }, h('h3', {}, icon('settings', 16), t('radar.abendbericht')),
        h('label', { class: 'radar-row' }, h('span', {}, t('radar.uhrzeit')), time),
        h('label', { class: 'radar-row' }, h('span', {}, t('radar.vergleichsmodell')), compare),
        h('datalist', { id: 'radar-models' }, MODEL_SUGGESTIONS.map((name) => h('option', { value: name }))),
        h('p', { class: 'muted small' }, t('radar.standardUmUhrFuer', { compare: meta.digest_defaults.compare, time: meta.digest_defaults.time })),
        h('div', {}, reset))),
    h('h2', { class: 'section-title' }, icon('file', 18), t('radar.bisherigeBerichte')),
    list);
  await draw();
}

// --- Quellen -----------------------------------------------------------------------------------
async function sourcesView(page, meta) {
  const body = h('div', { class: 'radar-sources' });
  const input = h('input', { type: 'text', placeholder: t('radar.profilAdresseEinesBlogs'), 'aria-label': t('radar.neueQuelle') });
  const addBtn = h('button', { class: 'btn primary', type: 'submit' }, icon('plus', 15), t('radar.beobachten'));
  const form = h('form', {
    class: 'radar-add',
    onSubmit: async (event) => {
      event.preventDefault();
      if (!input.value.trim()) return;
      addBtn.disabled = true;
      clear(addBtn, h('span', { class: 'spinner' }), t('radar.prueft'));
      try {
        const source = await post('/radar/sources', { input: input.value.trim() });
        input.value = '';
        toast(source.status === 'schluessel' ? t('radar.angelegtRuhtBisDer', { name: source.name })
          : source.status === 'fehler' ? t('radar.angelegtAberDerErste', { name: source.name })
            : t('radar.wirdBeobachtetEintraegeAls', { name: source.name, v2: source.baseline ?? 0 }), source.status === 'fehler' ? 'error' : 'info');
        await draw();
      } catch (error) { toast(error.message, 'error'); }
      addBtn.disabled = false;
      clear(addBtn, icon('plus', 15), t('radar.beobachten'));
    },
  }, input, addBtn);

  function sourceRow(source, canManage) {
    const [label, tone] = STATUS[source.status] || [source.status, 'ruht'];
    const update = async (changes) => {
      try { await patch(`/radar/sources/${source.id}`, changes); await draw(); } catch (error) { toast(error.message, 'error'); }
    };
    const options = INTERVALS.filter(([seconds]) => !['x', 'instagram'].includes(source.kind) || seconds === 0 || seconds >= 300);
    return h('div', { class: `radar-source ${source.enabled ? '' : 'off'}` },
      h('i', { class: `radar-dot ${tone}`, title: label }),
      h('div', { class: 'radar-source-main' },
        h('strong', {}, sourceName(source), source.priority === 'hoch' ? h('span', { class: 'badge radar-hot' }, t('radar.importantWord')) : null, source.builtin ? null : h('span', { class: 'badge' }, t('radar.ownWord'))),
        h('small', { class: source.status === 'fehler' ? 'radar-error' : '' },
          source.status === 'fehler' ? source.error
            : [label, source.status === 'ok' ? ` · ${every(source.interval)}` : '', source.last_ok && source.status === 'ok' ? t('radar.geprueft', { last_ok: relTime(source.last_ok) }) : '',
              source.items ? t('radar.funde2', { items: source.items }) : '', source.last_item_at ? t('radar.zuletzt', { last_item_at: relTime(source.last_item_at) }) : ''].join(''))),
      canManage ? h('select', { class: 'radar-interval', 'aria-label': t('radar.taktFuer', { name: source.name }), onChange: (event) => update({ interval: Number(event.target.value) }) },
        options.map(([seconds, text]) => h('option', { value: seconds, selected: source.custom_interval ? seconds === source.interval : seconds === 0 }, seconds ? text : t('radar.standard2', { replace: every(source.interval).replace(t('radar.everyPrefix'), '') })))) : null,
      canManage ? h('label', { class: 'switch', title: source.enabled ? t('radar.aktiv') : t('radar.pausiert') },
        h('input', { type: 'checkbox', checked: source.enabled, 'aria-label': t('radar.watchName', { name: source.name }), onChange: (event) => update({ enabled: event.target.checked }) }), h('i')) : null,
      canManage && !source.builtin ? h('button', {
        class: 'icon-btn', type: 'button', title: t('radar.quelleLoeschen'),
        onClick: async () => {
          if (!await confirmDialog(t('radar.quelleLoeschen2'), t('radar.wirdNichtMehrBeobachtet', { name: source.name }))) return;
          try { await del(`/radar/sources/${source.id}`); toast(t('radar.quelleGeloescht')); await draw(); } catch (error) { toast(error.message, 'error'); }
        },
      }, icon('trash', 15)) : canManage ? h('span', { class: 'radar-spacer' }) : null);
  }

  async function draw() {
    const data = await get('/radar/sources');
    const groups = new Map();
    for (const source of data.sources) {
      if (!groups.has(source.kind)) groups.set(source.kind, { label: kindName(source.kind, source.kind_label), rows: [] });
      groups.get(source.kind).rows.push(source);
    }
    clear(body, [...groups.entries()].map(([kind, group]) => {
      const active = group.rows.filter((r) => ['ok', 'neu'].includes(r.status)).length;
      const resting = group.rows.length && group.rows.every((r) => r.status === 'schluessel');
      return h('section', { class: 'panel glass radar-group' },
        h('h3', {}, group.label, h('small', {}, t('radar.vonAktiv', { active, rowsCount: group.rows.length })),
          kind === 'x' && meta.keys.x ? h('small', { class: 'radar-budget' }, t('radar.vonBeitraegenInDiesem', { used: meta.x.used, limit: meta.x.limit })) : null),
        GROUP_HELP[kind] ? h('p', { class: 'muted small' }, GROUP_HELP[kind]) : null,
        resting && data.can_manage ? h('p', { class: 'note' }, icon('key', 14), h('span', {}, t('radar.dieseQuellenRuhenBis'),
          h('a', { href: '#/einstellungen?tab=radar' }, t('radar.einstellungenKIRadar')), '.')) : null,
        h('div', { class: 'radar-source-list' }, group.rows.map((row) => sourceRow(row, data.can_manage))));
    }));
  }

  clear(page,
    h('a', { class: 'back', href: '#/radar' }, icon('chevron', 14), t('radar.kiRadar')),
    h('header', { class: 'page-head' },
      h('div', {}, h('h1', {}, t('radar.quellen2')),
        h('p', { class: 'muted' }, t('radar.wasDasKIRadar'))),
      h('div', { class: 'radar-status' }, statusPill(meta))),
    meta.can_manage ? h('section', { class: 'panel glass' }, h('h3', {}, icon('plus', 16), t('radar.quelleHinzufuegen')), form,
      h('p', { class: 'muted small' }, t('radar.beispieleMistralAIHttpsWww'))) : null,
    body);
  await draw();
}
