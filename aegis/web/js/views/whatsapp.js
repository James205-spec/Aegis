// WhatsApp-Agent: offizieller Chat-Export, soziales Dashboard, eigenes Verhaltensprofil und Schreibstil,
// Kontakte mit Einschätzung, Entwürfe im eigenen Stil (nur mit Freigabe) und Gespräche über eine Person.
// i18n: all texts from the catalog
import { api, del, get, patch, post } from '../api.js';
import { navigate } from '../app.js';
import { renderBefinden } from './befinden.js';
import { renderAuto } from './whatsapp-auto.js';
import { chartCard, clear, confirmDialog, dateTime, field, h, icon, initials, modal, relTime, toast, whenDropdownsClosed } from '../ui.js';
import { lazy, locale, t, tn } from '../i18n.js';

let meta = null;
const NS = 'http://www.w3.org/2000/svg';
const STATUS_CLASS = { rhythmus: 'ok', faellig: 'warn', ueberfaellig: 'danger', eingeschlafen: 'muted' };
const WEEKDAYS = lazy(() => [t('wa.mo'), t('wa.di'), t('wa.mi'), t('wa.do'), t('wa.fr'), t('wa.sa'), t('wa.so')]);
const KIND_LABEL = lazy(() => ({ text: t('wa.texte'), audio: t('wa.sprachnachrichten'), bild: t('wa.bilder'), video: t('wa.videos'), geloescht: t('wa.geloescht'), medien: t('wa.medienOhneDatei'), sticker: t('wa.sticker'), dokument: t('wa.dokumente'), anruf: t('wa.anrufe'), standort: t('wa.standorte'), umfrage: t('wa.umfragen'), kontakt: t('wa.kontakte') }));
const TONES = lazy(() => ({ kurz: t('wa.kurz'), herzlich: t('wa.herzlich'), ausfuehrlich: t('wa.ausfuehrlich'), 'ausf\u00fchrlich': t('wa.ausfuehrlich') }));
const NAV = lazy(() => [
  ['', t('wa.uebersicht'), 'heart'], ['ich', t('wa.meinProfil'), 'user'], ['kontakte', t('wa.kontakte'), 'users'],
  ['entwuerfe', t('wa.entwuerfe'), 'pen'], ['befinden', t('wa.befinden'), 'sun'], ['import', t('wa.chatsImportieren'), 'upload'], ['auto', t('wa.automatisch'), 'refresh'],
]);

// --- Kleine Helfer --------------------------------------------------------------------------
const de = (value, digits = 0) => (value === null || value === undefined ? '–' : Number(value).toLocaleString(locale(), { maximumFractionDigits: digits }));
const pct = (value) => (value === null || value === undefined ? '–' : `${de(value)} %`);
const day = (ts) => (ts ? new Date(ts * 1000).toLocaleDateString(locale(), { timeZone: 'UTC', day: '2-digit', month: '2-digit', year: 'numeric' }) : '–');
const wallTime = (ts) => (ts ? new Date(ts * 1000).toLocaleString(locale(), { timeZone: 'UTC', day: '2-digit', month: '2-digit', year: '2-digit', hour: '2-digit', minute: '2-digit' }) : '');

function span(seconds) {
  if (seconds === null || seconds === undefined) return '–';
  const s = Math.max(0, seconds);
  if (s < 90) return t('wa.sek', { s: Math.round(s) });
  if (s < 3600) return t('wa.min', { v1: Math.round(s / 60) });
  if (s < 86400 * 1.5) return t('wa.std', { de: de(s / 3600, 1) });
  return t('wa.tage', { de: de(s / 86400, 1) });
}

function daysText(days) {
  if (days === null || days === undefined) return '–';
  const d = Math.round(days);
  if (d <= 0) return t('wa.today');
  if (d === 1) return t('wa.yesterday');
  return t('wa.vorTagen', { d });
}

function svg(tag, attrs = {}, ...children) {
  const el = document.createElementNS(NS, tag);
  for (const [key, value] of Object.entries(attrs)) if (value !== null && value !== undefined) el.setAttribute(key, value);
  children.flat().forEach((child) => { if (child) el.append(child instanceof Node ? child : document.createTextNode(String(child))); });
  return el;
}

function statusBadge(status) {
  if (!status) return null;
  return h('span', { class: `badge wa-status ${STATUS_CLASS[status.key] || ''}` }, t(`wa.status.${status.key}`, null, status.label));
}

// Rule-based dimensions come with a fixed key from the server; AI dimensions keep their own wording.
const dimLabel = (dim) => (dim.source === 'regel' ? t(`wa.dim.${dim.key}`, null, dim.label) : dim.label);

// Relation names come from the server (social/store.py RELATIONS) and are translated by key.
const relName = (key, label) => t(`warel.${key}`, null, label);

function relationTag(label) {
  return label ? h('span', { class: 'tag' }, label) : null;
}

function kpi(label, value, extra) {
  return h('div', { class: 'kpi' }, h('span', { class: 'kpi-label' }, label), h('strong', { class: 'kpi-value' }, value), extra ? h('span', { class: 'trend' }, extra) : null);
}

function quote(text) {
  return text ? h('blockquote', { class: 'wa-quote' }, `„${text}“`) : null;
}

function aiNote(analysis) {
  if (!analysis) return null;
  const dropped = analysis.verworfen || {};
  const parts = [];
  if (dropped.ohne_beleg) parts.push(t('wa.ohneWoertlichenBeleg', { ohne_beleg: dropped.ohne_beleg }));
  if (dropped.sensibel) parts.push(t('wa.zuSensiblenThemen', { sensibel: dropped.sensibel }));
  return h('p', { class: 'note' }, icon('info', 14), h('span', {},
    analysis.note || meta?.note || '',
    analysis.model ? t('wa.modell', { v1: analysis.provider ? `${analysis.provider} · ` : '', model: analysis.model }) : '',
    parts.length ? t('wa.verworfen', { parts: parts.join(', ') }) : ''));
}

async function busy(button, label, work) {
  const old = [...button.childNodes];
  button.disabled = true;
  clear(button, h('span', { class: 'spinner' }), label);
  try { return await work(); } finally { button.disabled = false; clear(button, ...old); }
}

async function openReport(button, path) {
  try {
    const file = await busy(button, t('wa.pdfWirdErstellt'), () => post(path, {}));
    const link = h('a', { href: file.url, download: file.name });
    document.body.append(link);
    link.click();
    link.remove();
    toast(t('wa.istFertig', { name: file.name }));
  } catch (error) { toast(error.message, 'error'); }
}

// --- Zeichnungen im Browser: Wochen-Heatmap, Radar, Ring ----------------------------------------
function heatmap(matrix, title = t('wa.wannGeschriebenWird')) {
  const cell = 15;
  const gap = 3;
  const left = 26;
  const top = 18;
  const max = Math.max(1, ...matrix.flat());
  const width = left + 24 * (cell + gap);
  const height = top + 7 * (cell + gap);
  const root = svg('svg', { viewBox: `0 0 ${width} ${height}`, role: 'img', 'aria-label': t('wa.wochentageUndUhrzeiten', { title }), class: 'wa-heatmap' });
  for (let hour = 0; hour < 24; hour += 3) root.append(svg('text', { x: left + hour * (cell + gap) + cell / 2, y: 11, 'text-anchor': 'middle', class: 'wa-axis' }, String(hour)));
  matrix.forEach((row, d) => {
    root.append(svg('text', { x: 0, y: top + d * (cell + gap) + cell - 3, class: 'wa-axis' }, WEEKDAYS[d]));
    row.forEach((value, hour) => {
      const level = value ? 0.18 + 0.82 * (value / max) : 0;
      const rect = svg('rect', {
        x: left + hour * (cell + gap), y: top + d * (cell + gap), width: cell, height: cell, rx: 3,
        class: value ? 'wa-heat on' : 'wa-heat', style: value ? `fill-opacity:${level.toFixed(2)}` : null,
      });
      rect.append(svg('title', {}, t('wa.uhrNachrichten', { v1: WEEKDAYS[d], hour, v3: hour + 1, value })));
      root.append(rect);
    });
  });
  return h('figure', { class: 'wa-heatmap-wrap' }, root,
    h('figcaption', { class: 'muted small' }, t('wa.jeDunklerDestoMehr')));
}

function radar(dims) {
  const items = dims.filter((d) => d.value !== null && d.value !== undefined);
  if (items.length < 3) return null;
  const size = 300;
  const c = size / 2;
  const r = 96;
  const point = (i, value) => {
    const angle = -Math.PI / 2 + (i * 2 * Math.PI) / items.length;
    return [c + Math.cos(angle) * r * (value / 100), c + Math.sin(angle) * r * (value / 100)];
  };
  const root = svg('svg', { viewBox: `-62 -6 ${size + 124} ${size + 12}`, role: 'img', 'aria-label': t('wa.kommunikationsmerkmaleAlsNetzdiagramm'), class: 'wa-radar' });
  [25, 50, 75, 100].forEach((ring) => root.append(svg('polygon', { points: items.map((_, i) => point(i, ring).join(',')).join(' '), class: 'wa-grid' })));
  items.forEach((item, i) => {
    const [x, y] = point(i, 100);
    root.append(svg('line', { x1: c, y1: c, x2: x, y2: y, class: 'wa-grid' }));
    const [lx, ly] = point(i, 124);
    const anchor = Math.abs(lx - c) < 8 ? 'middle' : lx > c ? 'start' : 'end';
    const words = dimLabel(item).replace(/\s*\(.*\)/, '').split(/\s+/);
    const lines = words.length > 2 ? [words.slice(0, Math.ceil(words.length / 2)).join(' '), words.slice(Math.ceil(words.length / 2)).join(' ')] : [words.join(' ')];
    const text = svg('text', { x: lx, y: ly - (lines.length - 1) * 6 + 4, 'text-anchor': anchor, class: `wa-radar-label ${item.source === 'ki' ? 'ai' : ''}` });
    lines.forEach((line, n) => text.append(svg('tspan', { x: lx, dy: n ? 12 : 0 }, line)));
    root.append(text);
  });
  const shape = (filter, cls) => {
    const pts = items.map((item, i) => point(i, filter(item) ? item.value : 0));
    if (!items.some(filter)) return;
    root.append(svg('polygon', { points: pts.map((p) => p.join(',')).join(' '), class: cls }));
    items.forEach((item, i) => {
      if (!filter(item)) return;
      const dot = svg('circle', { cx: pts[i][0], cy: pts[i][1], r: 3.5, class: `${cls}-dot` });
      dot.append(svg('title', {}, t('wa.von100', { label: dimLabel(item), value: item.value, v3: item.basis ? ` – ${item.basis}` : '' })));
      root.append(dot);
    });
  };
  shape((item) => item.source !== 'ki', 'wa-shape rule');
  shape((item) => item.source === 'ki', 'wa-shape ai');
  return h('figure', { class: 'wa-radar-wrap' }, root,
    h('figcaption', { class: 'wa-legend' },
      h('span', {}, h('i', { class: 'dot rule' }), t('wa.gemessenRegeln')),
      items.some((item) => item.source === 'ki') ? h('span', {}, h('i', { class: 'dot ai' }), t('wa.kiEinschaetzungMitBeleg')) : null));
}

function scoreRing(score, size = 132) {
  const r = size / 2 - 10;
  const len = 2 * Math.PI * r;
  const value = score ?? 0;
  const cls = value >= 75 ? 'ok' : value >= 50 ? 'warn' : 'danger';
  const root = svg('svg', { viewBox: `0 0 ${size} ${size}`, width: size, height: size, role: 'img', 'aria-label': t('wa.kontaktBilanzVon100', { v1: score ?? t('wa.unknown') }), class: 'wa-ring' },
    svg('circle', { cx: size / 2, cy: size / 2, r, class: 'wa-ring-bg' }),
    svg('circle', { cx: size / 2, cy: size / 2, r, class: `wa-ring-fg ${cls}`, 'stroke-dasharray': `${(len * value) / 100} ${len}`, transform: `rotate(-90 ${size / 2} ${size / 2})` }),
    svg('text', { x: size / 2, y: size / 2 + 2, 'text-anchor': 'middle', class: 'wa-ring-value' }, score === null || score === undefined ? '–' : String(score)),
    svg('text', { x: size / 2, y: size / 2 + 22, 'text-anchor': 'middle', class: 'wa-ring-unit' }, t('wa.von1002')));
  return root;
}

function meter(value, cls = '') {
  const v = Math.max(0, Math.min(100, value ?? 0));
  return h('span', { class: `wa-meter ${cls}`, role: 'meter', 'aria-valuenow': String(Math.round(v)), 'aria-valuemin': '0', 'aria-valuemax': '100' }, h('span', { style: { width: `${v}%` } }));
}

function chartsGrid(charts) {
  const cards = (charts || []).map((chart) => {
    const card = chartCard(chart);
    return card ? h('section', { class: 'panel glass wa-chart', 'aria-label': chart.title }, card) : null;
  }).filter(Boolean);
  return cards.length ? h('div', { class: 'wa-charts' }, cards) : null;
}

function countList(pairs, unit = '×') {
  if (!pairs?.length) return h('p', { class: 'muted small' }, t('wa.nichtsAuffaelliges'));
  return h('div', { class: 'tag-cloud' }, pairs.map(([label, count]) => h('span', { class: 'tag wa-count' }, h('b', {}, label), ` ${de(count)}${unit}`)));
}

// --- Einstieg -------------------------------------------------------------------------------
export async function renderWhatsapp(main, parts = [], query = new URLSearchParams()) {
  meta = await get('/whatsapp/meta');
  if (!meta.allowed) {
    clear(main, h('div', { class: 'page' }, h('div', { class: 'empty glass' }, icon('lock', 28), h('h2', {}, t('wa.nichtFreigegeben')),
      h('p', {}, t('wa.derWhatsAppAgentIst')))));
    return null;
  }
  const [first, second] = parts;
  if (first === 'import') return renderImport(main, !meta.counts.chats);
  if (first === 'ich') return renderMe(main);
  if (first === 'kontakte') return renderContacts(main);
  if (first === 'kontakt' && second) return renderContact(main, second, query);
  if (first === 'entwuerfe') return renderDrafts(main);
  if (first === 'befinden') return renderBefinden(main, pageHead);
  if (first === 'auto') return renderAuto(main, pageHead, meta);
  if (!meta.counts.chats) {
    // Noch nichts importiert: Import als Startseite, mit eigener Adresse – „Zur Übersicht“ führt danach wirklich dorthin
    history.replaceState(null, '', '#/whatsapp/import');
    return renderImport(main, true);
  }
  return renderOverview(main, query);
}

function pageHead(active, title, lead, ...actions) {
  return [
    h('nav', { class: 'segmented wa-nav', 'aria-label': t('wa.whatsappAgent') }, NAV.filter(([id]) => id !== 'befinden' || meta.wellbeing).map(([id, label, ic]) => h('a', {
      href: `#/whatsapp${id ? `/${id}` : ''}`, class: id === active ? 'active' : '', 'aria-current': id === active ? 'page' : null,
    }, icon(ic, 15), h('span', {}, label), id === 'entwuerfe' && meta.counts.drafts ? h('b', { class: 'wa-pill' }, String(meta.counts.drafts)) : null))),
    title ? h('header', { class: 'page-head' },
      h('div', {}, h('h1', {}, title), lead ? h('p', { class: 'muted' }, lead) : null),
      actions.length ? h('div', { class: 'head-actions' }, actions) : null) : null,
  ];
}

// --- Übersicht: Knüpfe ich genug Kontakt? -----------------------------------------------------
async function renderOverview(main, query) {
  const board = await get('/whatsapp/dashboard');
  const search = h('input', { type: 'search', placeholder: t('wa.inAllenChatsSuchen'), 'aria-label': t('wa.inAllenChatsSuchen2'), value: query.get('q') || '' });
  const results = h('div', { class: 'wa-results' });
  const runSearch = async () => {
    const q = search.value.trim();
    if (q.length < 2) { clear(results); return; }
    const rows = await get(`/whatsapp/search?q=${encodeURIComponent(q)}`);
    clear(results, rows.length ? h('ul', { class: 'wa-hits glass' }, rows.slice(0, 15).map((row) => h('li', {},
      h('a', { href: row.contact_id ? `#/whatsapp/kontakt/${row.contact_id}` : '#/whatsapp/kontakte' },
        h('span', { class: 'wa-hit-meta' }, h('b', {}, row.is_me ? t('wa.sieText') : row.sender), ` · ${row.contact_name || row.chat_title} · ${wallTime(row.ts)}`),
        h('span', {}, row.text))))) : h('p', { class: 'muted small' }, t('wa.keineTreffer')));
  };
  search.addEventListener('keydown', (event) => { if (event.key === 'Enter') runSearch().catch((error) => toast(error.message, 'error')); });
  if (search.value) runSearch().catch(() => {});

  const counts = board.status_counts || {};
  const score = h('section', { class: 'panel glass wa-score' },
    h('div', { class: 'wa-score-ring' }, scoreRing(board.score)),
    h('div', { class: 'wa-score-text' },
      h('h2', {}, t('wa.ihreKontaktBilanz')),
      h('p', { class: 'muted' }, board.score === null || board.score === undefined
        ? t('wa.nochKeineEinzelchatsMit')
        : board.score >= 75 ? t('wa.sieHaltenMitDen')
          : board.score >= 50 ? t('wa.beiEinigenMenschenIst')
            : t('wa.mitMehrerenWichtigenMenschen')),
      h('div', { class: 'wa-status-row' },
        ['rhythmus', 'faellig', 'ueberfaellig', 'eingeschlafen'].filter((key) => counts[key]).map((key) => h('span', { class: `badge wa-status ${STATUS_CLASS[key]}` },
          `${counts[key]} ${{ rhythmus: t('wa.imRhythmus'), faellig: t('wa.faellig'), ueberfaellig: t('wa.ueberfaellig'), eingeschlafen: t('wa.dormant') }[key]}`))),
      h('details', { class: 'wa-formula' }, h('summary', {}, t('wa.wieDieBilanzBerechnet')), h('p', { class: 'small muted' }, board.score_formula))));

  const hints = h('section', { class: 'panel glass wa-hints' },
    h('h3', {}, icon('bell', 16), t('wa.vorschlaegeFuerDieseWoche')),
    board.hints?.length ? h('ul', { class: 'wa-hint-list' }, board.hints.map((hint) => h('li', { class: `wa-hint ${hint.kind}` },
      h('span', { class: 'wa-avatar small' }, initials(hint.name)),
      h('div', {}, h('strong', {}, hint.title), h('p', { class: 'muted small' }, hint.text)),
      h('div', { class: 'wa-hint-actions' },
        hint.action === 'entwurf' && hint.contact_id ? h('button', {
          class: 'btn small', type: 'button', title: t('wa.gisSchlaegtNachrichtenIn'),
          onClick: () => navigate(`#/whatsapp/kontakt/${hint.contact_id}?auftrag=${encodeURIComponent(hint.instruction || '')}`),
        }, icon('pen', 14), t('wa.entwurf')) : null,
        hint.contact_id ? h('a', { class: 'btn ghost small', href: `#/whatsapp/kontakt/${hint.contact_id}` }, t('wa.ansehen')) : null))))
      : h('p', { class: 'muted' }, t('wa.geradeNichtsZuTun')));

  const relations = h('div', { class: 'wa-relations' }, (board.by_relation || []).map((rel) => h('div', { class: 'kpi wa-rel' },
    h('span', { class: 'kpi-label' }, relName(rel.key, rel.label)),
    h('strong', { class: 'kpi-value' }, `${rel.in_rhythm}/${rel.contacts}`, h('small', { class: 'wa-rel-score' }, t('wa.bilanz', { pct: pct(rel.health) }))),
    h('span', { class: 'trend' }, t('wa.imRhythmus')),
    meter(rel.health, rel.health >= 75 ? 'ok' : rel.health >= 50 ? 'warn' : 'danger'),
    h('span', { class: 'small muted' }, t('wa.nachrichtenKontakttageIn30', { de: de(rel.messages_30), de2: de(rel.days_30), pct: pct(rel.initiated_me) })))));

  const people = h('div', { class: 'wa-people' }, (board.people || []).map((person) => personCard(person)));

  clear(main, h('div', { class: 'page wide wa-page' },
    pageHead('', t('wa.knuepfeIchGenugKontakt'), t('wa.ausIhrenExportiertenWhatsApp'),
      h('a', { class: 'btn', href: '#/whatsapp/import' }, icon('upload', 15), t('wa.chatsImportieren'))),
    h('div', { class: 'wa-search' }, icon('search', 16), search, h('button', { class: 'btn ghost', type: 'button', onClick: () => runSearch().catch((error) => toast(error.message, 'error')) }, t('wa.suchen'))),
    results,
    h('div', { class: 'wa-top' }, score, hints),
    board.by_relation?.length ? [h('h2', { class: 'wa-section' }, t('wa.nachBeziehung')), relations] : null,
    h('h2', { class: 'wa-section' }, t('wa.ihreMenschen')),
    people,
    chartsGrid(board.charts),
    board.heatmap ? h('section', { class: 'panel glass' }, h('h3', {}, icon('clock', 16), t('wa.ihreWocheInWhatsApp')), heatmap(board.heatmap)) : null));
  return null;
}

function personCard(person) {
  const c = person.contact;
  const trend = person.prev_30 ? Math.round(((person.last_30 - person.prev_30) / person.prev_30) * 100) : null;
  return h('a', { class: `card glass wa-person ${STATUS_CLASS[person.status?.key] || ''}`, href: `#/whatsapp/kontakt/${c.id}` },
    h('div', { class: 'wa-person-head' },
      h('span', { class: 'wa-avatar' }, initials(c.name)),
      h('div', {}, h('strong', {}, c.name), h('span', { class: 'muted small' }, relName(c.relation, c.relation_label))),
      statusBadge(person.status)),
    person.empty ? h('p', { class: 'muted small' }, t('wa.nochKeineNachrichten')) : [
      h('dl', { class: 'facts' },
        h('dt', {}, t('wa.letzterKontakt')), h('dd', {}, daysText(person.days_since)),
        h('dt', {}, t('wa.ihrZiel')), h('dd', {}, tn('wa.everyDays', c.target)),
        h('dt', {}, t('wa.sonstUeblich')), h('dd', {}, person.typical_gap ? tn('wa.everyNDays', de(person.typical_gap, 1) === de(1, 1) ? 1 : 2, { de: de(person.typical_gap, 1) }) : '–'),
        h('dt', {}, t('wa.sieBeginnen')), h('dd', {}, pct(person.initiated_me_90)),
        h('dt', {}, t('wa.30Tage')), h('dd', {}, t('wa.nachr', { de: de(person.last_30) }), trend !== null ? h('span', { class: `wa-trend ${trend < 0 ? 'down' : 'up'}` }, ` ${trend < 0 ? '▼' : '▲'} ${Math.abs(trend)} %`) : null)),
      h('div', { class: 'wa-fulfil' }, h('span', { class: 'small muted' }, t('wa.bilanzRhythmusErfuellt90', { pct: pct(Math.round((person.health || 0) * 100)), pct2: pct(Math.round((person.fulfilment || 0) * 100)) })),
        meter((person.health || 0) * 100, STATUS_CLASS[person.status?.key]))]);
}

// --- Mein Profil und Schreibstil ---------------------------------------------------------------
async function renderMe(main) {
  const me = await get('/whatsapp/me');
  const stats = me.stats || {};
  const mine = stats.me || {};
  const style = me.style || {};
  const analysis = me.analysis && Object.keys(me.analysis).length ? me.analysis : null;
  const makeAnalyzeBtn = () => { const analyzeBtn = h('button', {
    class: 'btn primary', type: 'button', disabled: !meta.ai || stats.empty,
    title: meta.ai ? t('wa.einSprachmodellLiestAuszuege') : t('wa.keinSprachmodellEingerichtet'),
    onClick: async () => {
      try {
        await busy(analyzeBtn, t('wa.gisLiestIhreChats'), () => post('/whatsapp/me/analyze', {}));
        toast(t('wa.ihrProfilIstAktualisiert'));
        renderMe(main);
      } catch (error) { toast(error.message, 'error'); }
    },
  }, icon('spark', 15), analysis ? t('wa.kiProfilAktualisieren') : t('wa.kiProfilErstellen')); return analyzeBtn; };
  const analyzeBtn = makeAnalyzeBtn();
  const pdfBtn = h('button', { class: 'btn', type: 'button', disabled: stats.empty, onClick: () => openReport(pdfBtn, '/whatsapp/me/report') }, icon('download', 15), t('wa.pdfBericht'));

  if (stats.empty) {
    clear(main, h('div', { class: 'page wide wa-page' }, pageHead('ich', t('wa.meinVerhaltensprofil')),
      h('div', { class: 'empty glass' }, icon('user', 28), h('h2', {}, t('wa.nochKeineEigenenNachrichten')),
        h('p', {}, t('wa.importierenSieEinPaar')),
        h('a', { class: 'btn primary', href: '#/whatsapp/import' }, icon('upload', 15), t('wa.chatsImportieren')))));
    return null;
  }

  const kpis = h('div', { class: 'kpis wa-kpis' },
    kpi(t('wa.ihreNachrichten'), de(mine.messages), t('wa.erhaltenKontakte', { de: de(stats.received), de2: de(stats.contacts) })),
    kpi(t('wa.laenge'), t('wa.woerter', { de: de(mine.avg_words, 1) }), t('wa.median3Woerter', { de: de(mine.median_words, 1), pct: pct(style.short_share) })),
    kpi(t('wa.antwortzeit'), span(stats.reply), t('wa.unter5Minuten', { pct: pct(stats.reply_fast) })),
    kpi(t('wa.tagestyp'), stats.chronotype || '–', stats.peak_hour !== null && stats.peak_hour !== undefined ? t('wa.amAktivstenUmUhr', { peak_hour: stats.peak_hour, pct: pct(mine.night_share) }) : ''),
    kpi(t('wa.initiative'), pct(stats.initiated), t('wa.derGespraecheBeginnenSie')),
    kpi(t('wa.ausdruck'), pct(mine.emoji_share), t('wa.mitEmojiFragenSprachnachr', { pct: pct(mine.question_share), de: de(mine.voice_notes) })));

  const ruleDims = [
    { label: t('wa.antworttempo'), value: stats.reply === null || stats.reply === undefined ? null : Math.round(100 * (1 - Math.min(1, Math.max(0, (stats.reply - 60) / (6 * 3600 - 60))))), source: 'regel', basis: span(stats.reply) },
    { label: t('wa.initiative'), value: stats.initiated, source: 'regel', basis: pct(stats.initiated) },
    { label: t('wa.ausfuehrlichkeit'), value: Math.round(Math.min(100, Math.max(0, ((mine.avg_words || 0) - 2) / 23 * 100))), source: 'regel' },
    { label: t('wa.emojisAusdruck'), value: Math.round(Math.min(100, (mine.emoji_share || 0) / 60 * 100)), source: 'regel' },
    { label: t('wa.fragen'), value: Math.round(Math.min(100, (mine.question_share || 0) / 40 * 100)), source: 'regel' },
  ];
  const dims = [...ruleDims, ...(analysis?.dimensionen || [])];

  const aiPanel = analysis ? h('section', { class: 'panel glass wa-ai' },
    h('div', { class: 'wa-ai-head' }, h('h3', {}, icon('spark', 16), t('wa.kiEinschaetzungIhresKommunikationsverhaltens')), h('span', { class: 'badge ai' }, 'KI'),
      h('span', { class: 'muted small' }, me.analysis_at ? t('wa.stand', { analysis_at: dateTime(me.analysis_at) }) : '')),
    analysis.typ?.label ? h('div', { class: 'wa-type' }, h('span', { class: 'kpi-label' }, t('wa.ihrTypImChat')), h('strong', {}, analysis.typ.label), h('p', { class: 'muted' }, analysis.typ.erklaerung)) : null,
    analysis.kurzbild ? h('p', { class: 'wa-lead' }, analysis.kurzbild) : null,
    h('div', { class: 'wa-ai-grid' },
      analysis.dimensionen?.length ? h('div', {}, h('h4', {}, t('wa.merkmale')), dimList(analysis.dimensionen)) : null,
      analysis.rollen?.length ? h('div', {}, h('h4', {}, t('wa.ihreRolleJeBeziehung')), h('ul', { class: 'wa-items' }, analysis.rollen.map((role) => h('li', {},
        h('strong', {}, role.beziehung), h('span', {}, role.beschreibung), quote(role.beleg))))) : null,
      analysis.muster?.length ? h('div', {}, h('h4', {}, t('wa.wiederkehrendeMuster')), h('ul', { class: 'wa-items' }, analysis.muster.map((item) => h('li', {},
        h('strong', {}, item.titel), h('span', {}, item.beschreibung), quote(item.beleg))))) : null,
      analysis.staerken?.length ? h('div', {}, h('h4', {}, t('wa.staerken')), h('ul', { class: 'wa-items good' }, analysis.staerken.map((item) => h('li', {}, h('strong', {}, item.punkt), quote(item.beleg))))) : null,
      analysis.entwicklungsfelder?.length ? h('div', {}, h('h4', {}, t('wa.entwicklungsfelder')), h('ul', { class: 'wa-items grow' }, analysis.entwicklungsfelder.map((item) => h('li', {}, h('strong', {}, item.punkt), quote(item.beleg))))) : null),
    aiNote(analysis))
    : h('section', { class: 'panel glass wa-ai empty-ai' }, h('h3', {}, icon('spark', 16), t('wa.kiEinschaetzung')),
      h('p', { class: 'muted' }, meta.ai
        ? t('wa.gisKannIhrKommunikationsverhalten')
        : t('wa.fuerDieKIEinschaetzung')),
      meta.ai ? h('div', {}, makeAnalyzeBtn()) : null);

  const writing = h('section', { class: 'panel glass wa-style' },
    h('h3', {}, icon('pen', 16), t('wa.ihrSchreibstil')),
    h('p', { class: 'muted small' }, t('wa.gemessenAnEigenenTextnachrichten', { de: de(style.messages) })),
    analysis?.schreibstil?.beschreibung ? h('p', { class: 'wa-lead' }, analysis.schreibstil.beschreibung) : null,
    h('div', { class: 'wa-style-grid' },
      h('div', {}, h('h4', {}, t('wa.regeln')), h('ul', { class: 'wa-rules' }, (me.rules || []).map((rule) => h('li', {}, icon('check', 14), h('span', {}, rule))),
        (analysis?.schreibstil?.regeln || []).map((rule) => h('li', { class: 'ai' }, icon('spark', 14), h('span', {}, rule))))),
      h('div', {},
        h('h4', {}, t('wa.lieblingsEmojis')), countList(style.emojis),
        h('h4', {}, t('wa.soLachenSie')), countList(style.laughs),
        h('h4', {}, t('wa.abkuerzungen')), countList(style.abbreviations),
        h('h4', {}, t('wa.begruessungUndAbschied')), countList([...(style.greetings || []), ...(style.farewells || [])]),
        h('h4', {}, t('wa.typischeWendungen')), h('div', { class: 'tag-cloud' }, [...(style.phrases || []), ...(analysis?.schreibstil?.typische_formulierungen || [])].slice(0, 18).map((p) => h('span', { class: 'tag' }, p))),
        analysis?.schreibstil?.vermeiden?.length ? [h('h4', {}, t('wa.vermeidenSie')), h('div', { class: 'tag-cloud' }, analysis.schreibstil.vermeiden.map((p) => h('span', { class: 'tag warn' }, p)))] : null)),
    h('div', { class: 'wa-style-bars' },
      h('div', {}, h('h4', {}, t('wa.laengeIhrerNachrichtenWoerter')), bars(style.length_buckets || [])),
      h('div', {}, h('h4', {}, t('wa.wieIhreNachrichtenEnden')), bars([
        { label: t('wa.ohneZeichen'), count: style.endings?.ohne || 0 }, { label: t('wa.punkt'), count: style.endings?.punkt || 0 },
        { label: '!', count: style.endings?.ausruf || 0 }, { label: '?', count: style.endings?.frage || 0 },
        { label: '…', count: style.endings?.dots || 0 }, { label: t('wa.nurEmoji'), count: style.endings?.emoji || 0 }], '%')),
      h('div', {}, h('h4', {}, t('wa.aufEinenBlick')), h('dl', { class: 'facts' },
        h('dt', {}, t('wa.kleinschreibung')), h('dd', {}, pct(style.lowercase_share)),
        h('dt', {}, t('wa.anrede')), h('dd', {}, style.address || '–'),
        h('dt', {}, t('wa.nachrichtenAmStueck')), h('dd', {}, de(style.burst, 1)),
        h('dt', {}, t('wa.emojisJe100Nachr')), h('dd', {}, de(style.emojis_per_100)),
        h('dt', {}, t('wa.oderText')), h('dd', {}, pct(style.multi_bang_share)),
        h('dt', {}, t('wa.mitText')), h('dd', {}, pct(style.dots_share)),
        h('dt', {}, t('wa.zeilenumbrueche')), h('dd', {}, pct(style.linebreak_share))))),
    me.examples?.length ? [h('h4', {}, t('wa.typischeNachrichtenVonIhnen')), h('div', { class: 'wa-bubbles inline' }, me.examples.slice(0, 12).map((text) => h('span', { class: 'wa-bubble mine' }, text)))] : null);

  const relTable = stats.relations?.length ? h('section', { class: 'panel glass' }, h('h3', {}, icon('users', 16), t('wa.wieSieJeBeziehung')),
    h('div', { class: 'table-wrap' }, h('table', { class: 'data compact' },
      h('thead', {}, h('tr', {}, [t('wa.beziehung'), t('wa.nachrichten'), t('wa.woerter2'), t('wa.emoji'), t('wa.fragen'), t('wa.antwortzeit'), t('wa.sieBeginnen'), t('wa.sprachnachr'), t('wa.nachts')].map((label) => h('th', {}, label)))),
      h('tbody', {}, stats.relations.map((rel) => h('tr', {},
        h('th', {}, relName(rel.key, rel.label), h('span', { class: 'muted small' }, ` (${rel.contacts})`)), h('td', {}, de(rel.messages)), h('td', {}, de(rel.avg_words, 1)),
        h('td', {}, pct(rel.emoji_share)), h('td', {}, pct(rel.question_share)), h('td', {}, span(rel.reply)), h('td', {}, pct(rel.initiated)),
        h('td', {}, de(rel.voice_notes)), h('td', {}, pct(rel.night_share)))))))) : null;

  clear(main, h('div', { class: 'page wide wa-page' },
    pageHead('ich', t('wa.meinVerhaltensprofil'), t('wa.wieSieInWhatsApp'), pdfBtn, analyzeBtn),
    me.me_names?.length ? h('p', { class: 'muted small wa-names' }, icon('user', 13), t('wa.alsSieErkannt'), me.me_names.map((name) => h('span', { class: 'tag' }, name))) : null,
    kpis,
    h('div', { class: 'wa-split' },
      h('section', { class: 'panel glass' }, h('h3', {}, icon('radar', 16), t('wa.ihrKommunikationsprofil')), radar(dims) || h('p', { class: 'muted' }, t('wa.zuWenigeDaten')),
        mine.topics?.length ? [h('h4', {}, t('wa.worueberSieSchreiben')), h('div', { class: 'tag-cloud' }, mine.topics.slice(0, 20).map((item) => h('span', { class: 'tag' }, item)))] : null),
      aiPanel),
    writing,
    relTable,
    chartsGrid(stats.charts),
    stats.heatmap ? h('section', { class: 'panel glass' }, h('h3', {}, icon('clock', 16), t('wa.ihrTagesrhythmus')), heatmap(stats.heatmap, t('wa.ihrTagesrhythmus'))) : null));
  return null;
}

function dimList(dims) {
  return h('ul', { class: 'wa-dims' }, dims.map((dim) => h('li', {},
    h('div', { class: 'wa-dim-head' }, h('span', {}, dimLabel(dim)), h('b', {}, dim.value === null || dim.value === undefined ? '–' : String(dim.value))),
    meter(dim.value, dim.source === 'ki' ? 'ai' : 'rule'),
    dim.basis ? h('span', { class: 'small muted' }, dim.basis) : null,
    quote(dim.beleg))));
}

function bars(items, unit = '') {
  const max = Math.max(1, ...items.map((item) => item.count));
  return h('ul', { class: 'wa-bars' }, items.map((item) => h('li', {},
    h('span', { class: 'wa-bar-label' }, item.label),
    h('span', { class: 'wa-bar' }, h('span', { style: { width: `${(item.count / max) * 100}%` } })),
    h('b', {}, `${de(item.count)}${unit ? ` ${unit}` : ''}`))));
}

// --- Kontakte und Chats ------------------------------------------------------------------------
async function renderContacts(main) {
  const [contacts, chats, board] = await Promise.all([get('/whatsapp/contacts'), get('/whatsapp/chats'), get('/whatsapp/dashboard')]);
  const people = Object.fromEntries((board.people || []).map((p) => [p.contact.id, p]));
  let filter = '';
  let text = '';
  const list = h('div', { class: 'wa-contact-list' });
  const draw = () => {
    const shown = contacts.filter((c) => (!filter || c.relation === filter) && (!text || `${c.name} ${c.aliases.join(' ')}`.toLowerCase().includes(text)));
    clear(list, shown.length ? shown.map((c) => {
      const p = people[c.id];
      return h('a', { class: 'wa-contact-row glass', href: `#/whatsapp/kontakt/${c.id}` },
        h('span', { class: 'wa-avatar' }, initials(c.name)),
        h('span', { class: 'wa-contact-name' }, h('strong', {}, c.name), h('span', { class: 'muted small' }, [relName(c.relation, c.relation_label), c.relation_note].filter(Boolean).join(' · '))),
        h('span', { class: 'small muted' }, p && !p.empty ? t('wa.nachrZuletzt', { de: de(p.messages), daysText: daysText(p.days_since) }) : t('wa.keineNachrichten')),
        c.analysis_at ? h('span', { class: 'badge ai', title: t('wa.kiEinschaetzungVorhanden') }, 'KI') : h('span', {}),
        p ? statusBadge(p.status) : h('span', {}),
        icon('chevron', 15));
    }) : h('p', { class: 'muted' }, t('wa.keineKontakteFuerDiesen')));
  };
  const relButtons = [['', t('wa.alle')], ...Object.entries(meta.relations).map(([key, label]) => [key, relName(key, label)])].map(([key, label]) => h('button', {
    type: 'button', class: key === filter ? 'active' : '',
    onClick: (event) => { filter = key; relButtons.forEach((b) => b.classList.remove('active')); event.currentTarget.classList.add('active'); draw(); },
  }, label));
  const input = h('input', { type: 'search', placeholder: t('wa.nameSuchen'), 'aria-label': t('wa.kontaktSuchen'), onInput: (event) => { text = event.target.value.toLowerCase().trim(); draw(); } });
  draw();

  const chatRows = h('div', { class: 'table-wrap' }, h('table', { class: 'data compact' },
    h('thead', {}, h('tr', {}, [t('wa.chat'), t('wa.art'), t('wa.nachrichten'), t('wa.zeitraum'), t('wa.medien'), t('wa.importiert'), ''].map((label) => h('th', {}, label)))),
    h('tbody', {}, chats.map((chat) => h('tr', {},
      h('th', {}, chat.contact_id ? h('a', { href: `#/whatsapp/kontakt/${chat.contact_id}` }, chat.title) : chat.title),
      h('td', {}, chat.kind === 'gruppe' ? t('wa.gruppe') : t('wa.einzelchat'), h('span', { class: 'muted small' }, ` · ${chat.platform === 'ios' ? 'iPhone' : chat.platform === 'android' ? t('wa.android') : chat.platform}`)),
      h('td', {}, de(chat.message_count)),
      h('td', { class: 'small' }, `${day(chat.first_ts)} – ${day(chat.last_ts)}`),
      h('td', { class: 'small' }, mediaState(chat.media)),
      h('td', { class: 'small' }, relTime(chat.imported_at)),
      h('td', {}, h('button', {
        class: 'icon-btn', type: 'button', title: t('wa.chatLoeschen'),
        onClick: async () => {
          if (!await confirmDialog(t('wa.chatLoeschen2'), t('wa.mitNachrichtenTranskriptenUnd', { title: chat.title, de: de(chat.message_count) }))) return;
          try { await del(`/whatsapp/chats/${chat.id}`); toast(t('wa.chatGeloescht')); renderContacts(main); } catch (error) { toast(error.message, 'error'); }
        },
      }, icon('trash', 14))))))));

  clear(main, h('div', { class: 'page wide wa-page' },
    pageHead('kontakte', t('wa.kontakte'), t('wa.jederEinzelchatGehoertZu'),
      h('a', { class: 'btn', href: '#/whatsapp/import' }, icon('upload', 15), t('wa.chatsImportieren'))),
    h('div', { class: 'wa-filter' }, h('div', { class: 'segmented', role: 'group', 'aria-label': t('wa.beziehung') }, relButtons), input),
    list,
    h('section', { class: 'panel glass' }, h('h3', {}, icon('bubbles', 16), t('wa.importierteChats')),
      chats.length ? chatRows : h('p', { class: 'muted' }, t('wa.nochKeineChats')),
      h('p', { class: 'muted small' }, t('wa.gruppenchatsGehoerenKeinemKontakt'))),
    h('section', { class: 'panel glass wa-danger' }, h('h3', {}, icon('trash', 16), t('wa.allesLoeschen')),
      h('p', { class: 'muted small' }, t('wa.entferntAlleChatsKontakte')),
      h('button', {
        class: 'btn danger', type: 'button',
        onClick: async () => {
          if (!await confirmDialog(t('wa.alleWhatsAppDatenLoeschen'), t('wa.dasLaesstSichNicht'), t('wa.allesLoeschen'))) return;
          try { await del('/whatsapp/all'); toast(t('wa.alleWhatsAppDatenSind')); navigate('#/whatsapp'); } catch (error) { toast(error.message, 'error'); }
        },
      }, t('wa.alleWhatsAppDatenLoeschen2')))));
  return null;
}

function mediaState(media) {
  if (!media || !media.state) return '–';
  const total = Object.values(media.total || {}).reduce((a, b) => a + b, 0);
  const done = Object.values(media.done || {}).reduce((a, b) => a + b, 0);
  if (media.state === 'wartet' || media.state === 'laeuft') return h('span', { class: 'tag pending' }, h('span', { class: 'spinner' }), t('wa.mediaAnalyzed', { done, total }));
  if (media.state === 'fehler') return h('span', { class: 'tag danger' }, t('wa.fehler'));
  const parts = [];
  if (media.total?.audio) parts.push(t('wa.sprachnachr2', { audio: media.done.audio }));
  if (media.total?.video) parts.push(t('wa.videos2', { video: media.done.video }));
  if (media.total?.bild) parts.push(t('wa.bilder2', { bild: media.done.bild }));
  const errors = media.errors?.length ? h('span', { class: 'tag warn', title: media.errors.slice(0, 5).join('\n') }, t('wa.fehler2', { errorsCount: media.errors.length })) : null;
  return h('span', {}, parts.join(' · ') || (media.not_exported ? t('wa.nichtExportiert', { not_exported: media.not_exported }) : t('wa.none')), errors ? ' ' : null, errors);
}

// --- Kontakt: Kennzahlen, Einschätzung, Grafiken, Verlauf, Entwürfe ------------------------------
/** Kontakt ↔ Wissensdatenbanken: Ægis nimmt eine verknüpfte Datenbank nur, wenn es im Chat um diese Person geht. */
function kbLinksPanel(c) {
  const box = h('div', { class: 'kb-links' }, h('p', { class: 'muted small' }, h('span', { class: 'spinner' }), t('wa.laedt')));
  const draw = (databases) => {
    if (!databases.length) {
      clear(box, h('p', { class: 'muted small' }, t('wa.nochKeineWissensdatenbankAngelegt'), c.name, '.'));
      return;
    }
    clear(box, databases.map((kb) => h('label', { class: `kb-link-row ${kb.linked || kb.by_name ? 'on' : ''}` },
      h('input', {
        type: 'checkbox', checked: kb.linked,
        onChange: async (event) => {
          const ids = databases.filter((d) => (d.id === kb.id ? event.target.checked : d.linked)).map((d) => d.id);
          try { const result = await api(`/kb/contact/${c.id}`, { method: 'PUT', body: { kb_ids: ids } }); draw(result.databases); toast(event.target.checked ? t('wa.gehoertJetztZu', { name: kb.name, name2: c.name }) : t('wa.verknuepfungMitGeloest', { name: kb.name })); } catch (error) { toast(error.message, 'error'); }
        },
      }),
      h('span', {}, h('strong', {}, kb.name), h('small', { class: 'muted' }, t('wa.dokumente2', { documents: kb.documents }),
        kb.by_name && !kb.linked ? t('wa.passtSchonUeberDen') : '')),
      h('a', { class: 'icon-btn', href: `#/wissen/${kb.id}`, title: t('wa.datenbankOeffnen'), onClick: (event) => event.stopPropagation() }, icon('chevron', 14)))));
  };
  get(`/kb/contact/${c.id}`).then((result) => draw(result.databases)).catch((error) => clear(box, h('p', { class: 'form-error small' }, error.message)));
  return h('section', { class: 'panel glass kb-links-panel' },
    h('h3', {}, icon('book', 16), t('wa.wissensdatenbankenZu', { name: c.name })),
    h('p', { class: 'muted small' }, t('wa.verknuepfteDatenbankenNutztGis', { name: c.name, name2: c.name })),
    box);
}

async function renderContact(main, id, query) {
  const detail = await get(`/whatsapp/contacts/${id}`);
  const c = detail.contact;
  const st = detail.stats || {};
  const analysis = detail.analysis && Object.keys(detail.analysis).length ? detail.analysis : null;
  let timer = null;

  const talkBtn = h('button', {
    class: 'btn primary', type: 'button', title: t('wa.gisKenntDortKennzahlen', { name: c.name }),
    onClick: async () => {
      try { const conv = await post(`/whatsapp/contacts/${id}/chat`, {}); navigate(`#/chat/${conv.id}`); } catch (error) { toast(error.message, 'error'); }
    },
  }, icon('chat', 15), t('wa.mitGisUeberSprechen', { name: c.name }));
  const analyzeBtn = h('button', {
    class: 'btn', type: 'button', disabled: !meta.ai || st.empty,
    title: meta.ai ? t('wa.einSprachmodellBeschreibtDas') : t('wa.keinSprachmodellEingerichtet'),
    onClick: async () => {
      try { await busy(analyzeBtn, t('wa.gisLiestDenChat'), () => post(`/whatsapp/contacts/${id}/analyze`, {})); toast(t('wa.einschaetzungIstFertig')); renderContact(main, id, query); } catch (error) { toast(error.message, 'error'); }
    },
  }, icon('spark', 15), analysis ? t('wa.neuEinschaetzen') : t('wa.kiEinschaetzung'));
  const pdfBtn = h('button', { class: 'btn', type: 'button', disabled: st.empty, onClick: () => openReport(pdfBtn, `/whatsapp/contacts/${id}/report`) }, icon('download', 15), 'PDF');
  const editBtn = h('button', { class: 'icon-btn', type: 'button', title: t('wa.kontaktBearbeiten'), onClick: () => editContact(c, () => renderContact(main, id, query)) }, icon('edit', 16));
  const delBtn = h('button', {
    class: 'icon-btn', type: 'button', title: t('wa.kontaktUndAlleDaten'),
    onClick: async () => {
      if (!await confirmDialog(t('wa.loeschen', { name: c.name }), t('wa.loeschtDenKontaktAlle', { name: c.name, name2: c.name }))) return;
      try { const result = await del(`/whatsapp/contacts/${id}`); toast(t('wa.geloeschtNachrichten', { de: de(result.messages) })); navigate('#/whatsapp/kontakte'); } catch (error) { toast(error.message, 'error'); }
    },
  }, icon('trash', 16));

  const head = h('header', { class: 'wa-contact-head glass' },
    h('span', { class: 'wa-avatar large' }, initials(c.name)),
    h('div', { class: 'wa-contact-title' },
      h('h1', {}, c.name),
      h('div', { class: 'wa-meta-row' }, relationTag(relName(c.relation, c.relation_label)), c.relation_note ? h('span', { class: 'tag' }, c.relation_note) : null, statusBadge(st.status),
        h('span', { class: 'muted small' }, st.empty ? t('wa.keineNachrichten') : t('wa.seitZuletztZielAlle', { day: day(st.first_ts), daysText: daysText(st.days_since), target: c.target, v4: c.target === 1 ? t('wa.tag') : t('wa.tage2') })))),
    h('div', { class: 'head-actions' }, talkBtn, analyzeBtn, pdfBtn, editBtn, delBtn));

  if (st.empty) {
    clear(main, h('div', { class: 'page wide wa-page' }, pageHead('kontakte'), head,
      h('div', { class: 'empty glass' }, icon('bubbles', 28), h('h2', {}, t('wa.nochKeineNachrichten2')), h('p', {}, t('wa.importierenSieDenChat', { name: c.name }))),
      kbLinksPanel(c)));
    return null;
  }

  const initiatedThem = st.sessions ? 100 - st.initiated_me : null;
  const kpis = h('div', { class: 'kpis wa-kpis' },
    kpi(t('wa.nachrichten'), de(st.messages), t('wa.sieText2', { pct: pct(st.share_me), name: c.name, pct3: pct(100 - st.share_me) })),
    kpi(t('wa.kontakttage'), `${de(st.days_90)} / 90`, t('wa.in30TagenInsgesamt', { de: de(st.days_30), de2: de(st.contact_days) })),
    kpi(t('wa.ueblicherAbstand'), st.typical_gap ? tn('wa.days', de(st.typical_gap, 1) === de(1, 1) ? 1 : 2, { de: de(st.typical_gap, 1) }) : '–', st.silence?.days ? tn('wa.longestPause', st.silence.days, { days: st.silence.days, from: st.silence.from, to: st.silence.to }) : ''),
    kpi(t('wa.antwortzeitSie'), span(st.reply_me), `${c.name}: ${span(st.reply_them)}`),
    kpi(t('wa.werBeginnt'), t('wa.sieText3', { pct: pct(st.initiated_me) }), t('wa.vonGespraechen', { name: c.name, pct: pct(initiatedThem), de: de(st.sessions) })),
    kpi(t('wa.laengsteSerie'), tn('wa.days', st.streak, { de: de(st.streak) }), st.streak_end ? t('wa.until', { day: st.streak_end }) : ''));

  // Entwürfe ----------------------------------------------------------------------------------
  const highlight = Number(query.get('entwurf')) || null;
  const drafts = h('div', { class: 'wa-drafts' }, (detail.drafts || []).map((draft) => draftCard(draft, c, highlight)));
  const instruction = h('textarea', { rows: 2, maxlength: 600, placeholder: t('wa.wasMoechtenSieSchreiben', { name: c.name }), 'aria-label': t('wa.auftragFuerDenEntwurf') });
  instruction.value = query.get('auftrag') || '';
  const makeBtn = h('button', {
    class: 'btn primary', type: 'button', disabled: !meta.ai,
    onClick: async () => {
      try {
        const draft = await busy(makeBtn, t('wa.gisSchreibtInIhrem'), () => post(`/whatsapp/contacts/${id}/drafts`, { instruction: instruction.value.trim() }));
        meta.counts.drafts += 1;
        drafts.prepend(draftCard(draft, c, draft.id));
        instruction.value = '';
      } catch (error) { toast(error.message, 'error'); }
    },
  }, icon('pen', 15), t('wa.entwuerfeVorschlagen'));
  const composer = h('section', { class: 'panel glass wa-composer', id: 'entwuerfe' },
    h('h3', {}, icon('pen', 16), t('wa.nachrichtAnInIhrem', { name: c.name })),
    h('p', { class: 'muted small' }, t('wa.gisSchlaegtDreiVarianten')),
    meta.ai ? h('div', { class: 'wa-compose-row' }, instruction, makeBtn) : h('p', { class: 'note warn' }, icon('info', 14), t('wa.fuerEntwuerfeMussEin')),
    h('div', { class: 'wa-quick' }, [t('wa.fragWieEsGeht'), t('wa.schlagEinTreffenVor'), t('wa.bedankDich'), t('wa.gratulierHerzlich')].map((label) => h('button', {
      class: 'tag', type: 'button', onClick: () => { instruction.value = label; instruction.focus(); },
    }, label))),
    drafts);

  // Einschätzung ---------------------------------------------------------------------------------
  const dims = [...(st.dimensions || []), ...(analysis?.dimensionen || [])];
  const list = (title, items, render) => (items?.length ? h('div', {}, h('h4', {}, title), h('ul', { class: 'wa-items' }, items.map(render))) : null);
  const assessment = h('section', { class: 'panel glass wa-ai' },
    h('div', { class: 'wa-ai-head' }, h('h3', {}, icon('spark', 16), t('wa.wieSchreibt', { name: c.name })), analysis ? h('span', { class: 'badge ai' }, 'KI') : null,
      h('span', { class: 'muted small' }, c.analysis_at ? t('wa.stand', { analysis_at: dateTime(c.analysis_at) }) : '')),
    analysis?.ton?.label ? h('div', { class: 'wa-type' }, h('span', { class: 'kpi-label' }, t('wa.ton')), h('strong', {}, analysis.ton.label), h('p', { class: 'muted' }, analysis.ton.erklaerung), quote(analysis.ton.beleg)) : null,
    analysis?.kurzbild ? h('p', { class: 'wa-lead' }, analysis.kurzbild) : null,
    analysis ? h('div', { class: 'wa-ai-grid' },
      list(t('wa.themen'), analysis.themen, (item) => h('li', {}, h('strong', {}, item.thema), item.haeufigkeit ? h('span', { class: 'tag' }, item.haeufigkeit) : null, quote(item.beleg))),
      list(t('wa.wasWichtigIst', { name: c.name }), analysis.wichtig, (item) => h('li', {}, h('strong', {}, item.punkt), quote(item.beleg))),
      list(t('wa.dynamikZwischenIhnen'), analysis.dynamik, (item) => h('li', {}, h('span', {}, item.punkt), quote(item.beleg))),
      list(t('wa.offeneFaeden'), analysis.offene_faeden, (item) => h('li', {}, h('strong', {}, item.punkt), item.datum ? h('span', { class: 'tag' }, item.datum) : null, quote(item.beleg))),
      list(t('wa.anlaesseUndTermine'), analysis.anlaesse, (item) => h('li', {}, h('strong', {}, item.anlass), item.datum ? h('span', { class: 'tag' }, item.datum) : null, quote(item.beleg))),
      analysis.tipps?.length ? h('div', {}, h('h4', {}, t('wa.ideenFuerSie')), h('ul', { class: 'wa-rules' }, analysis.tipps.map((tip) => h('li', {}, icon('heart', 14), h('span', {}, tip))))) : null)
      : h('p', { class: 'muted' }, meta.ai
        ? t('wa.dieGemessenenMerkmaleSehen', {  })
        : t('wa.fuerDieKIEinschaetzung2')),
    aiNote(analysis));

  const profile = h('section', { class: 'panel glass' }, h('h3', {}, icon('radar', 16), t('wa.kommunikationsmerkmale')), radar(dims), dimList(dims));

  // Sprache, Medien, Verlauf ---------------------------------------------------------------------
  const lang = h('section', { class: 'panel glass' }, h('h3', {}, icon('bubbles', 16), t('wa.spracheImVergleich')),
    h('div', { class: 'table-wrap' }, h('table', { class: 'data compact wa-compare' },
      h('thead', {}, h('tr', {}, h('th', {}, ''), h('th', {}, t('wa.sieText')), h('th', {}, c.name))),
      h('tbody', {}, [
        [t('wa.nachrichten'), de(st.me.messages), de(st.them.messages)],
        [t('wa.woerterJeNachricht'), de(st.me.avg_words, 1), de(st.them.avg_words, 1)],
        [t('wa.mitEmoji'), pct(st.me.emoji_share), pct(st.them.emoji_share)],
        [t('wa.fragen'), pct(st.me.question_share), pct(st.them.question_share)],
        [t('wa.nachrichtenAmStueck'), de(st.burst_me, 1), de(st.burst_them, 1)],
        [t('wa.antwortImMedian'), span(st.reply_me), span(st.reply_them)],
        [t('wa.antwort75'), span(st.reply_me_p75), span(st.reply_them_p75)],
        [t('wa.antwortUnter5Min'), de(st.fast_me), de(st.fast_them)],
        [t('wa.sprachnachrichten'), de(st.me.voice_notes), de(st.them.voice_notes)],
        [t('wa.bilder'), de(st.me.images), de(st.them.images)],
        [t('wa.nachts05Uhr'), pct(st.me.night_share), pct(st.them.night_share)],
        [t('wa.geloeschtBearbeitet'), `${de(st.me.deleted)} / ${de(st.me.edited)}`, `${de(st.them.deleted)} / ${de(st.them.edited)}`],
      ].map(([label, a, b]) => h('tr', {}, h('th', {}, label), h('td', {}, a), h('td', {}, b)))))),
    h('div', { class: 'wa-two' },
      h('div', {}, h('h4', {}, t('wa.ihreEmojis')), countList(st.me.emojis), h('h4', {}, t('wa.ihreThemen')), h('div', { class: 'tag-cloud' }, (st.me.topics || []).slice(0, 14).map((item) => h('span', { class: 'tag' }, item)))),
      h('div', {}, h('h4', {}, t('wa.emojisVon', { name: c.name })), countList(st.them.emojis), h('h4', {}, t('wa.themenVon', { name: c.name })), h('div', { class: 'tag-cloud' }, (st.them.topics || []).slice(0, 14).map((item) => h('span', { class: 'tag' }, item))))),
    detail.group_messages ? h('p', { class: 'muted small' }, icon('users', 13), t('wa.dazuNachrichtenVonIn', { de: de(detail.group_messages), name: c.name })) : null);

  const voice = detail.voice_notes?.length ? h('section', { class: 'panel glass' }, h('h3', {}, icon('mic', 16), t('wa.sprachnachrichtenTranskribiertMitVoxtral')),
    h('ul', { class: 'wa-voice' }, detail.voice_notes.map((note) => h('li', { class: note.is_me ? 'mine' : '' },
      h('span', { class: 'wa-hit-meta' }, h('b', {}, note.is_me ? t('wa.sieText') : c.name), ` · ${wallTime(note.ts)}`),
      h('span', {}, note.text || h('em', { class: 'muted' }, t('wa.nichtTranskribiert'))))))) : null;

  const gallery = detail.gallery?.length ? h('section', { class: 'panel glass' }, h('h3', {}, icon('image', 16), t('wa.bilderBeschriebenVomBildmodell')),
    h('div', { class: 'wa-gallery' }, detail.gallery.map((img) => h('figure', { class: 'wa-photo' },
      img.preview ? h('img', { src: `/api/whatsapp/media/${img.id}`, alt: img.vision?.beschreibung || t('wa.bildAusDemChat'), loading: 'lazy' }) : h('div', { class: 'wa-photo-none' }, icon('image', 22)),
      h('figcaption', {},
        h('span', { class: 'small muted' }, `${img.is_me ? t('wa.vonIhnen') : t('wa.vonText', { name: c.name })} · ${wallTime(img.ts)}`),
        img.vision?.beschreibung ? h('span', {}, img.vision.beschreibung) : null,
        h('span', { class: 'tag-cloud' }, img.vision?.art ? h('span', { class: 'tag' }, img.vision.art) : null, img.vision?.anlass ? h('span', { class: 'tag' }, img.vision.anlass) : null,
          img.vision?.stimmung ? h('span', { class: 'tag' }, img.vision.stimmung) : null),
        img.caption ? h('span', { class: 'small' }, `„${img.caption}“`) : null)))),
    h('p', { class: 'muted small' }, t('wa.dasBildmodellBeschreibtSzene'))) : null;

  const history = h('div', { class: 'wa-bubbles' });
  let oldest = null;
  const loadMore = h('button', { class: 'btn ghost small', type: 'button' }, t('wa.aeltereNachrichtenLaden'));
  const fillHistory = (rows, prepend) => {
    if (!rows.length) { loadMore.hidden = true; return; }
    oldest = rows[0].ts;
    const nodes = [];
    let lastDay = '';
    rows.forEach((row) => {
      const d = day(row.ts);
      if (d !== lastDay) { nodes.push(h('div', { class: 'wa-day' }, d)); lastDay = d; }
      nodes.push(bubble(row, c.name));
    });
    if (prepend) history.prepend(...nodes); else history.append(...nodes);
    if (rows.length < 80) loadMore.hidden = true;
  };
  loadMore.addEventListener('click', async () => {
    try { fillHistory(await get(`/whatsapp/contacts/${id}/messages?before=${oldest}`), true); } catch (error) { toast(error.message, 'error'); }
  });
  fillHistory(detail.recent || [], false);
  requestAnimationFrame(() => { history.scrollTop = history.scrollHeight; });
  if ((detail.recent || []).length < 30) loadMore.hidden = true;
  const historyPanel = h('section', { class: 'panel glass' }, h('h3', {}, icon('chat', 16), t('wa.verlauf')), loadMore, history);

  const chats = h('section', { class: 'panel glass' }, h('h3', {}, icon('layers', 16), t('wa.chatsDiesesKontakts')),
    h('ul', { class: 'wa-chatlist' }, detail.chats.map((chat) => h('li', {},
      h('span', {}, h('strong', {}, chat.title), h('span', { class: 'muted small' }, t('wa.nachrichten2', { de: de(chat.message_count), day: day(chat.first_ts), day3: day(chat.last_ts) }))),
      mediaState(chat.media),
      h('button', {
        class: 'icon-btn', type: 'button', title: t('wa.diesenChatLoeschen'),
        onClick: async () => {
          if (!await confirmDialog(t('wa.chatLoeschen2'), t('wa.dieNachrichtenAusWerden', { de: de(chat.message_count), source_name: chat.source_name }))) return;
          try { await del(`/whatsapp/chats/${chat.id}`); renderContact(main, id, query); } catch (error) { toast(error.message, 'error'); }
        },
      }, icon('trash', 14))))),
    detail.conversations?.length ? [h('h4', {}, t('wa.gespraecheMitGisUeber')), h('ul', { class: 'wa-chatlist' }, detail.conversations.map((conv) => h('li', {},
      h('a', { href: `#/chat/${conv.id}` }, conv.title), h('span', { class: 'muted small' }, relTime(conv.updated_at)))))] : null);

  clear(main, h('div', { class: 'page wide wa-page' },
    pageHead('kontakte'),
    head,
    kpis,
    kbLinksPanel(c),
    composer,
    h('div', { class: 'wa-split' }, profile, assessment),
    chartsGrid(st.charts),
    h('section', { class: 'panel glass' }, h('h3', {}, icon('clock', 16), t('wa.wannSieMiteinanderSchreiben')), heatmap(st.heatmap || [])),
    lang,
    voice,
    gallery,
    historyPanel,
    chats));
  if (highlight || query.get('auftrag')) setTimeout(() => composer.scrollIntoView({ behavior: 'smooth', block: 'start' }), 60);

  // Medien noch in Arbeit: alle paar Sekunden nachsehen
  const pending = detail.chats.some((chat) => ['wartet', 'laeuft'].includes(chat.media?.state));
  if (pending) timer = setTimeout(() => whenDropdownsClosed(() => { if (main.isConnected) renderContact(main, id, query); }), 4000);
  return () => clearTimeout(timer);
}

function bubble(row, name) {
  const media = row.kind !== 'text' ? h('span', { class: 'wa-kind' }, icon(row.kind === 'audio' ? 'mic' : row.kind === 'bild' ? 'image' : 'clip', 13), KIND_LABEL[row.kind] || row.kind) : null;
  return h('div', { class: `wa-bubble ${row.is_me ? 'mine' : ''}${row.chat_kind === 'gruppe' ? ' group' : ''}` },
    row.chat_kind === 'gruppe' ? h('span', { class: 'wa-sender' }, t('wa.gruppe2', { v1: row.is_me ? t('wa.sieText') : row.sender })) : null,
    media,
    row.text ? h('span', {}, row.text) : null,
    row.transcript ? h('span', { class: 'wa-transcript' }, icon('mic', 12), ` „${row.transcript}“`) : null,
    row.vision?.beschreibung ? h('span', { class: 'wa-transcript' }, icon('image', 12), ` ${row.vision.beschreibung}`) : null,
    h('time', {}, new Date(row.ts * 1000).toLocaleTimeString(locale(), { timeZone: 'UTC', hour: '2-digit', minute: '2-digit' }), row.edited ? t('wa.bearbeitet') : ''));
}

function draftCard(draft, contact, highlight) {
  const card = h('article', { class: `wa-draft glass ${draft.status}${draft.id === highlight ? ' highlight' : ''}`, id: `entwurf-${draft.id}` });
  const render = (d) => {
    const head = h('header', {},
      h('span', { class: `badge ${d.status === 'freigegeben' ? 'ok' : d.status === 'verworfen' ? '' : 'pending'}` }, t(`wadraftstatus.${d.status}`, null, d.status_label)),
      h('span', { class: 'muted small' }, `${d.contact_name || contact?.name || ''} · ${relTime(d.created_at)}${d.author === 'ki' ? t('wa.ausDemChatMit') : ''}`),
      d.instruction ? h('span', { class: 'small' }, t('wa.auftrag', { instruction: d.instruction })) : null,
      d.incoming ? h('span', { class: 'small muted' }, t('wa.antwortAuf', { incoming: d.incoming })) : null);
    if (d.status === 'freigegeben') {
      return clear(card, head, h('div', { class: 'wa-bubble mine final' }, d.final_text),
        h('div', { class: 'wa-draft-actions' },
          h('button', { class: 'btn small', type: 'button', onClick: () => copy(d.final_text) }, icon('copy', 14), t('wa.kopieren')),
          d.wa_link ? h('a', { class: 'btn small primary', href: d.wa_link, target: '_blank', rel: 'noopener noreferrer' }, icon('external', 14), t('wa.inWhatsAppOeffnen')) : null,
          h('span', { class: 'muted small' }, t('wa.sendenTunSieSelbst'))));
    }
    if (d.status === 'verworfen') return clear(card, head);
    const variants = d.variants.map((variant, index) => {
      const lines = variant.text.split('\n').reduce((n, line) => n + Math.max(1, Math.ceil(line.length / 30)), 0);
      const area = h('textarea', { rows: Math.min(8, Math.max(2, lines + 1)), 'aria-label': t('wa.variante', { v1: index + 1 }) });
      area.value = variant.text;
      const score = variant.match?.score;
      return h('div', { class: 'wa-variant' },
        h('div', { class: 'wa-variant-head' }, h('strong', {}, TONES[variant.ton] || variant.ton || t('wa.variante', { v1: index + 1 })),
          score !== undefined ? h('span', { class: `tag ${score >= 75 ? 'ok' : score >= 50 ? 'warn' : 'danger'}`, title: (variant.match?.notes || []).join('\n') || t('wa.passtZuIhremStil') }, t('wa.stil', { score })) : null),
        area,
        variant.match?.notes?.length ? h('p', { class: 'small muted' }, variant.match.notes.join(' · ')) : null,
        h('div', { class: 'wa-draft-actions' },
          h('button', {
            class: 'btn small primary', type: 'button',
            onClick: async () => {
              try {
                const next = await post(`/whatsapp/drafts/${d.id}`, { action: 'freigeben', text: area.value });
                meta.counts.drafts = Math.max(0, meta.counts.drafts - 1);
                await copy(next.final_text, true);
                render(next);
              } catch (error) { toast(error.message, 'error'); }
            },
          }, icon('check', 14), t('wa.freigebenUndKopieren'))));
    });
    return clear(card, head, h('div', { class: 'wa-variants' }, variants),
      h('div', { class: 'wa-draft-actions' }, h('button', {
        class: 'btn ghost small', type: 'button',
        onClick: async () => {
          try { render(await post(`/whatsapp/drafts/${d.id}`, { action: 'verwerfen' })); meta.counts.drafts = Math.max(0, meta.counts.drafts - 1); } catch (error) { toast(error.message, 'error'); }
        },
      }, icon('x', 14), t('wa.alleVerwerfen'))));
  };
  render(draft);
  return card;
}

async function copy(text, approved = false) {
  try {
    await navigator.clipboard.writeText(text);
    toast(approved ? t('wa.freigegebenUndKopiertJetzt') : t('wa.kopiert'));
  } catch {
    toast(approved ? t('wa.freigegebenKopierenWarNicht') : t('wa.kopierenWarNichtMoeglich'), approved ? 'info' : 'error');
  }
}

function editContact(c, done) {
  const name = h('input', { type: 'text', value: c.name, maxlength: 80 });
  const relation = h('select', {}, Object.entries(meta.relations).map(([key, label]) => h('option', { value: key, selected: key === c.relation }, relName(key, label))));
  const note = h('input', { type: 'text', value: c.relation_note || '', maxlength: 80, placeholder: t('wa.zBSchwesterStudienfreund') });
  const phone = h('input', { type: 'tel', value: c.phone || '', maxlength: 20, placeholder: '+49 170 1234567' });
  const target = h('input', { type: 'number', min: 1, max: 365, value: c.target_days || '', placeholder: t('wa.standard', { v1: meta.targets[c.relation] || 30 }) });
  const notes = h('textarea', { rows: 3, maxlength: 2000 });
  notes.value = c.notes || '';
  relation.addEventListener('change', () => { target.placeholder = t('wa.standard', { v1: meta.targets[relation.value] || 30 }); });
  modal({
    title: t('wa.editName', { name: c.name }),
    body: h('div', { class: 'form' },
      field(t('wa.name'), name),
      field(t('wa.beziehung'), relation, t('wa.bestimmtWieStarkDer')),
      field(t('wa.genauer'), note),
      field(t('wa.wunschRhythmusInTagen'), target, t('wa.wieOftMoechtenSie')),
      field(t('wa.telefonnummer'), phone, t('wa.optionalNurFuerDen')),
      field(t('wa.eigeneNotizen'), notes, t('wa.gisKenntSieIm')),
      h('p', { class: 'muted small' }, t('wa.namenImExport', { aliases: c.aliases.join(', ') }))),
    actions: [{ label: t('common.cancel') }, {
      label: t('common.save'), kind: 'primary',
      run: async () => {
        await patch(`/whatsapp/contacts/${c.id}`, {
          name: name.value.trim(), relation: relation.value, relation_note: note.value.trim(), phone: phone.value.trim(),
          notes: notes.value.trim(), target_days: target.value ? Number(target.value) : null,
        });
        toast(t('wa.gespeichert'));
        done();
      },
    }],
  });
}

// --- Entwürfe über alle Kontakte -----------------------------------------------------------------
async function renderDrafts(main) {
  const drafts = await get('/whatsapp/drafts');
  const open = drafts.filter((d) => d.status === 'entwurf');
  const rest = drafts.filter((d) => d.status !== 'entwurf');
  clear(main, h('div', { class: 'page wa-page' },
    pageHead('entwuerfe', t('wa.entwuerfe'), t('wa.nachrichtenDieGisIn')),
    h('p', { class: 'note' }, icon('lock', 14), h('span', {}, t('wa.gisHatKeinenZugriff'))),
    h('h2', { class: 'wa-section' }, t('wa.offen', { openCount: open.length })),
    open.length ? h('div', { class: 'wa-drafts' }, open.map((d) => draftCard(d, null, null))) : h('p', { class: 'muted' }, t('wa.keineOffenenEntwuerfe')),
    rest.length ? [h('h2', { class: 'wa-section' }, t('wa.erledigt')), h('div', { class: 'wa-drafts' }, rest.map((d) => draftCard(d, null, null)))] : null));
  return null;
}

// --- Import ------------------------------------------------------------------------------------
async function renderImport(main, welcome = false) {
  const contacts = await get('/whatsapp/contacts').catch(() => []);
  const previews = h('div', { class: 'wa-previews' });
  const input = h('input', { type: 'file', accept: '.zip,.txt', multiple: true, hidden: true });
  const handle = async (files) => {
    for (const file of files) {
      const card = h('article', { class: 'wa-preview glass loading' }, h('span', { class: 'spinner' }), h('span', {}, t('wa.wirdGelesen', { name: file.name })));
      previews.prepend(card);
      try {
        const form = new FormData();
        form.append('file', file);
        const preview = await api('/whatsapp/import', { method: 'POST', form });
        previewCard(card, preview, contacts);
      } catch (error) {
        clear(card, icon('alert', 18), h('span', {}, h('strong', {}, file.name), h('br'), error.message));
        card.className = 'wa-preview glass failed';
      }
    }
  };
  input.addEventListener('change', () => { handle([...input.files]); input.value = ''; });
  const drop = h('div', {
    class: 'dropzone glass wa-drop', role: 'button', tabindex: '0', 'aria-label': t('wa.whatsappExportAuswaehlen'),
    onClick: () => input.click(),
    onKeydown: (event) => { if (event.key === 'Enter' || event.key === ' ') { event.preventDefault(); input.click(); } },
    onDragover: (event) => { event.preventDefault(); drop.classList.add('over'); },
    onDragleave: () => drop.classList.remove('over'),
    onDrop: (event) => { event.preventDefault(); drop.classList.remove('over'); handle([...event.dataTransfer.files]); },
  }, icon('upload', 28), h('strong', {}, t('wa.whatsappExportHierherZiehen')),
  h('span', { class: 'muted' }, t('wa.zipMitMedienOder')), input);

  const steps = h('div', { class: 'wa-howto' },
    h('section', { class: 'panel glass' }, h('h3', {}, icon('phone', 16), 'iPhone'),
      h('ol', {}, h('li', {}, t('wa.chatInWhatsAppOeffnen')), h('li', {}, t('wa.obenAufDenNamen')), h('li', {}, t('wa.ganzNachUntenChat')),
        h('li', {}, t('wa.medienAnhaengenWaehlenDamit')), h('li', {}, t('wa.inDateienSichernOder')))),
    h('section', { class: 'panel glass' }, h('h3', {}, icon('phone', 16), t('wa.android')),
      h('ol', {}, h('li', {}, t('wa.chatOeffnenObenRechts')), h('li', {}, t('wa.mehrChatExportieren')), h('li', {}, t('wa.medienEinbeziehenWaehlen')),
        h('li', {}, t('wa.inGoogleDriveOder')))),
    h('section', { class: 'panel glass' }, h('h3', {}, icon('shield', 16), t('wa.warumNurDerExport')),
      h('ul', { class: 'principles' },
        h('li', {}, icon('check', 15), h('span', {}, t('wa.whatsappBietetFuerPrivate'))),
        h('li', {}, icon('refresh', 15), h('span', {}, t('wa.nichtJedenTagExportieren'), h('a', { href: '#/whatsapp/auto' }, t('wa.automatisch')), t('wa.liestGisNeueNachrichten'))),
        h('li', {}, icon('check', 15), h('span', {}, t('wa.sieWaehlenJedenChat'))),
        h('li', {}, icon('check', 15), h('span', {}, t('wa.gisSendetNieSelbst'))),
        h('li', {}, icon('check', 15), h('span', {}, t('wa.allesLiegtAES256'))),
        meta.transcribe ? h('li', {}, icon('mic', 15), h('span', {}, t('wa.sprachnachrichtenSchreibtVoxtralMistral', { audio: meta.limits.audio }))) : null,
        meta.vision ? h('li', {}, icon('image', 15), h('span', {}, t('wa.bilderBeschreibtEinBildmodell', { bild: meta.limits.bild }))) : null)));

  clear(main, h('div', { class: 'page wide wa-page' },
    pageHead('import', welcome ? t('wa.ihrWhatsAppAgent') : t('wa.chatsImportieren'),
      welcome ? t('wa.importierenSieChatsMit')
        : t('wa.ueberDieOffizielleFunktion')),
    drop,
    previews,
    steps));
  return null;
}

function previewCard(card, preview, contacts) {
  card.className = 'wa-preview glass';
  const meNames = meta.me_names || [];
  // Wer bin ich? Bekannter Name, sonst: im Einzelchat heißt der Export wie das Gegenüber
  const byTitle = !preview.group && preview.participants.length === 2 && preview.participants.some((p) => p.name === preview.title)
    ? preview.participants.find((p) => p.name !== preview.title).name : '';
  const guess = preview.me || preview.participants.find((p) => meNames.includes(p.name))?.name || byTitle;
  const radios = preview.participants.map((p) => h('label', { class: 'wa-radio' },
    h('input', { type: 'radio', name: `me-${preview.token}`, value: p.name, checked: p.name === guess }),
    h('span', {}, p.name), h('span', { class: 'muted small' }, t('wa.nachr', { de: de(p.messages) }))));
  const contactSel = h('select', {},
    h('option', { value: '' }, t('wa.neuerKontakt')),
    contacts.map((c) => h('option', { value: c.id, selected: preview.suggested_contact?.id === c.id }, `${c.name} (${relName(c.relation, c.relation_label)})`)));
  const nameInput = h('input', { type: 'text', maxlength: 80, placeholder: t('wa.nameDesKontakts') });
  const relation = h('select', {}, Object.entries(preview.relations).map(([key, label]) => h('option', { value: key, selected: key === (preview.suggested_contact?.relation || 'freunde') }, relName(key, label))));
  const setOther = () => {
    const me = radios.map((radio) => radio.querySelector('input')).find((input) => input.checked)?.value;
    const other = preview.participants.find((p) => p.name !== me)?.name || preview.title;
    if (!nameInput.dataset.touched) nameInput.value = other;
  };
  nameInput.addEventListener('input', () => { nameInput.dataset.touched = '1'; });
  radios.forEach((radio) => radio.querySelector('input').addEventListener('change', setOther));
  const syncContact = () => { const isNew = !contactSel.value; nameInput.disabled = !isNew; relation.disabled = !isNew; };
  contactSel.addEventListener('change', syncContact);
  setOther();
  syncContact();
  const kinds = Object.entries(preview.kinds || {}).filter(([, n]) => n).map(([kind, n]) => h('span', { class: 'tag' }, `${de(n)} ${KIND_LABEL[kind] || kind}`));
  const mediaInfo = [];
  if (preview.media_files.audio) mediaInfo.push(t('wa.sprachnachrichten2', { audio: preview.media_files.audio, v2: meta.transcribe ? t('wa.werdenTranskribiert') : t('wa.transkriptionAus') }));
  if (preview.media_files.video) mediaInfo.push(t('wa.videos3', { video: preview.media_files.video, v2: meta.transcribe ? t('wa.tonWirdTranskribiert') : '' }));
  if (preview.media_files.bild) mediaInfo.push(t('wa.bilder3', { bild: preview.media_files.bild, v2: meta.vision ? t('wa.werdenBeschrieben') : t('wa.bildmodellAus') }));
  const status = h('div', { class: 'wa-preview-status' });
  const go = h('button', {
    class: 'btn primary', type: 'button',
    onClick: async () => {
      const me = card.querySelector(`input[name="me-${preview.token}"]:checked`)?.value;
      if (!me) { toast(t('wa.bitteWaehlenSieWelcher'), 'error'); return; }
      const body = { me_name: me, relation: relation.value };
      if (!preview.group) {
        if (contactSel.value) body.contact_id = contactSel.value;
        else { body.contact_name = nameInput.value.trim(); body.new_contact = true; }
      }
      try {
        const chat = await busy(go, t('wa.wirdImportiert'), () => post(`/whatsapp/import/${preview.token}`, body));
        meta.counts.chats += 1;
        if (!meta.me_names.includes(me)) meta.me_names.push(me);
        watchImport(card, chat);
      } catch (error) { toast(error.message, 'error'); }
    },
  }, icon('check', 15), t('wa.importieren'));
  clear(card,
    h('header', {}, h('span', { class: 'wa-avatar' }, preview.group ? icon('users', 18) : initials(preview.title || '?')),
      h('div', {}, h('strong', {}, preview.title || preview.source_name),
        h('span', { class: 'muted small' }, t('wa.nachrichten3', { v1: preview.group ? t('wa.gruppe') : t('wa.einzelchat'), v2: preview.platform === 'ios' ? 'iPhone' : preview.platform === 'android' ? t('wa.android') : t('wa.export'), de: de(preview.messages), day: day(preview.first_ts), day5: day(preview.last_ts) })))),
    h('div', { class: 'tag-cloud' }, kinds),
    mediaInfo.length ? h('p', { class: 'small' }, icon('mic', 13), ` ${mediaInfo.join(' · ')}`) : null,
    preview.skipped_media ? h('p', { class: 'small muted' }, t('wa.aeltereMedienLiegenUeber', { skipped_media: preview.skipped_media })) : null,
    h('fieldset', { class: 'wa-fieldset' }, h('legend', {}, t('wa.dasBinIch')), h('div', { class: 'wa-radios' }, radios)),
    preview.group ? h('p', { class: 'muted small' }, t('wa.gruppenchatNachrichtenWerdenDen'))
      : h('div', { class: 'wa-preview-grid' }, field(t('wa.kontakt'), contactSel, preview.suggested_contact ? t('wa.erkannt', { name: preview.suggested_contact.name }) : null), field(t('wa.name'), nameInput), field(t('wa.beziehung'), relation)),
    h('div', { class: 'wa-draft-actions' }, go, h('button', { class: 'btn ghost', type: 'button', onClick: () => card.remove() }, t('wa.verwerfen'))),
    status);
}

function watchImport(card, chat) {
  const draw = (c) => {
    const merged = c.media?.merged ? t('wa.neueNachrichtenErgaenzt', { de: de(c.media.added) }) : t('wa.nachrichtenImportiert', { de: de(c.message_count) });
    clear(card,
      h('header', {}, h('span', { class: 'wa-avatar' }, icon('check', 18)), h('div', {}, h('strong', {}, c.title), h('span', { class: 'muted small' }, merged))),
      h('div', { class: 'wa-preview-status' }, h('span', { class: 'small' }, t('wa.medien2')), mediaState(c.media)),
      h('div', { class: 'wa-draft-actions' },
        c.contact_id ? h('a', { class: 'btn primary small', href: `#/whatsapp/kontakt/${c.contact_id}` }, t('wa.kontaktAnsehen')) : null,
        h('a', { class: 'btn small', href: '#/whatsapp' }, t('wa.zurUebersicht'))));
    card.className = 'wa-preview glass done';
    if (['wartet', 'laeuft'].includes(c.media?.state) && card.isConnected) {
      setTimeout(() => whenDropdownsClosed(async () => { if (card.isConnected) { try { draw(await get(`/whatsapp/chats/${c.id}`)); } catch { /* später erneut */ } } }), 1500);
    }
  };
  draw(chat);
}
