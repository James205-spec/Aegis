// AI Team, Ausbau: Notizbuch (eigene Datenbank je Mitarbeiter: Wissen, Gedanken, Mitschriften), Code-Projekte des
// Coding-Agents mit Live-Vorschau und Zusammenarbeit (wer hat wem was übergeben).
// i18n: all texts from the catalog
import { get, post, put } from '../api.js';
import { avatar, avatarSvg } from '../avatar.js';
import { clear, h, icon, markdown, modal, relTime, toast } from '../ui.js';
import { lazy, t, tn } from '../i18n.js';

export function loadTeamPlusCss() {
  if (!document.getElementById('team-plus-css')) {
    document.head.append(h('link', { id: 'team-plus-css', rel: 'stylesheet', href: '/static/css/team-plus.css' }));
  }
}

const NOTE_TABS = lazy(() => [['', t('teamplus.alles'), 'book'], ['wissen', t('teamplus.wissen'), 'spark'], ['gedanke', t('teamplus.gedanken'), 'pen'], ['mitschrift', t('teamplus.mitschriften'), 'list'], ['akte', t('teamplus.akten'), 'folder']]);
const NOTE_LABEL = lazy(() => ({ wissen: t('teamplus.wissen'), gedanke: t('teamplus.gedanke'), mitschrift: t('teamplus.mitschrift'), akte: t('teamplus.akte'), dokument: t('teamplus.dokument') }));

/** Notizbuch eines Mitarbeiters: Reiter, Suche, Einträge zum Aufklappen, eigene Notiz ergänzen. */
export function notebookPanel(agent) {
  const panel = h('section', { class: 'panel glass notebook' });
  const list = h('div', { class: 'nb-list' });
  const tabs = h('div', { class: 'nb-tabs', role: 'tablist' });
  const search = h('input', { type: 'search', placeholder: t('teamplus.imNotizbuchSuchen'), class: 'nb-search' });
  let kind = '';
  let timer = null;

  async function load() {
    try {
      const data = await get(`/team/agents/${agent.id}/notes?art=${kind}&q=${encodeURIComponent(search.value.trim())}`);
      clear(tabs, NOTE_TABS.map(([key, label, ic]) => h('button', {
        type: 'button', role: 'tab', class: kind === key ? 'active' : '', 'aria-selected': String(kind === key),
        onClick: () => { kind = key; load(); },
      }, icon(ic, 13), label, key ? h('small', {}, data.counts[key] || 0) : null)));
      clear(list, data.notes.length ? data.notes.map(noteRow) : h('div', { class: 'tm-empty' }, icon('book', 20),
        h('span', {}, kind || search.value ? t('teamplus.nichtsGefunden') : t('teamplus.hatNochNichtsNotiert', { name: agent.name, name2: agent.name }))));
    } catch (error) { clear(list, h('p', { class: 'muted small' }, error.message)); }
  }
  function noteRow(note) {
    const row = h('details', { class: `nb-note nb-${note.kind}` },
      h('summary', {}, h('span', { class: `nb-tag nb-tag-${note.kind}` }, NOTE_LABEL[note.kind] || note.kind), h('strong', {}, note.title), h('small', {}, relTime(note.created_at))),
      note.text ? h('div', { class: 'md small', html: markdown(note.text) }) : h('p', { class: 'muted small' }, note.filename));
    return row;
  }
  function addNote() {
    const kindSel = h('select', {}, [['wissen', t('teamplus.wissen')], ['gedanke', t('teamplus.gedanke')], ['mitschrift', t('teamplus.mitschrift')]].map(([v, l]) => h('option', { value: v }, l)));
    const title = h('input', { type: 'text', placeholder: t('teamplus.titel'), maxlength: 90 });
    const text = h('textarea', { rows: 6, placeholder: t('teamplus.inhaltMarkdown') });
    modal({
      title: t('teamplus.notizFuer', { name: agent.name }),
      body: h('div', { class: 'editor-form' }, h('label', { class: 'field' }, h('span', { class: 'field-label' }, t('teamplus.art')), kindSel),
        h('label', { class: 'field' }, h('span', { class: 'field-label' }, t('teamplus.titel')), title), h('label', { class: 'field' }, text)),
      actions: [{ label: t('common.cancel') }, {
        label: t('teamplus.ablegen'), kind: 'primary', run: async () => {
          await post(`/team/agents/${agent.id}/notes`, { kind: kindSel.value, title: title.value, text: text.value });
          toast(t('teamplus.imNotizbuchVonAbgelegt', { name: agent.name }));
          load();
        },
      }],
    });
  }
  search.addEventListener('input', () => { clearTimeout(timer); timer = setTimeout(load, 300); });
  clear(panel,
    h('h3', {}, icon('book', 16), t('teamplus.notizbuch'), h('small', {}, t('teamplus.eigeneDatenbankTeamAES', { name: agent.name }))),
    h('div', { class: 'nb-bar' }, tabs, h('div', { class: 'nb-tools' }, search,
      h('button', { class: 'btn small', type: 'button', onClick: addNote }, icon('plus', 13), t('teamplus.notiz')))),
    list);
  load();
  return panel;
}

/** Code-Projekt: Live-Vorschau (HTML) im abgeschotteten Rahmen, Dateien, ZIP. */
export function codePanel(info, { title = t('teamplus.projekt'), by = '' } = {}) {
  if (!info || !info.files?.length) return null;
  const viewer = h('pre', { class: 'code-view' });
  const frame = info.preview_url ? h('iframe', { class: 'code-frame', src: info.preview_url, sandbox: 'allow-scripts allow-forms allow-modals allow-popups', title: t('teamplus.vorschau', { preview: info.preview }), loading: 'lazy' }) : null;
  const stage = h('div', { class: 'code-stage' }, frame || viewer);
  const ws = encodeURIComponent(info.workspace);
  let current = info.preview || '';
  async function show(path) {
    current = path;
    files.querySelectorAll('button').forEach((b) => b.classList.toggle('active', b.dataset.path === path));
    if (frame && path === info.preview) { clear(stage, frame); return; }
    try {
      const response = await fetch(`/api/team/code/${ws}/datei?path=${encodeURIComponent(path)}`, { credentials: 'same-origin' });
      viewer.textContent = response.ok ? await response.text() : t('teamplus.dateiNichtLesbar');
    } catch { viewer.textContent = t('teamplus.dateiNichtLesbar'); }
    clear(stage, viewer);
  }
  const files = h('div', { class: 'code-files' }, info.files.map((f) => h('button', {
    type: 'button', 'data-path': f.path, class: f.path === current ? 'active' : '', onClick: () => show(f.path),
  }, icon(f.previewable ? 'eye' : 'code', 12), h('span', {}, f.path), h('small', {}, f.binary ? t('teamplus.datei') : `${Math.max(1, Math.round(f.size / 1024))} KB`))));
  if (!frame && info.files[0]) setTimeout(() => show(info.files[0].path));
  return h('section', { class: 'panel glass code-panel' },
    h('h3', {}, icon('code', 16), by ? t('teamplus.vonGebaut', { by }) : t('teamplus.dateien'), h('small', {}, tn('teamplus.datei2', info.files.length))),
    h('div', { class: 'code-layout' }, files, stage),
    h('div', { class: 'tm-row-actions' },
      info.preview_url ? h('a', { class: 'btn', href: info.preview_url, target: '_blank', rel: 'noopener' }, icon('eye', 14), t('teamplus.vorschauGross')) : null,
      h('a', { class: 'btn', href: `/api/team/code/${ws}/zip?name=${encodeURIComponent(title)}` }, icon('download', 14), t('teamplus.alsZIP'))));
}

/** Zusammenarbeit: Übergaben an Kollegen mit Status und Ergebnis. */
export function collabPanel(handoffs, agentsById = {}) {
  if (!handoffs?.length) return null;
  const label = { fertig: t('teamplus.delivered'), fehler: t('teamplus.nichtGeklappt'), laeuft: t('widgets.agentStatus.arbeitet'), wartet: t('widgets.agentStatus.wartet') };
  return h('section', { class: 'panel glass collab' }, h('h3', {}, icon('users', 15), t('teamplus.zusammenarbeit')),
    h('ul', { class: 'collab-list' }, handoffs.map((item) => h('li', { class: `collab-${item.status}` },
      h('div', {}, h('strong', {}, item.agent), h('span', { class: `collab-state` }, label[item.status] || item.status)),
      h('p', { class: 'small' }, item.what),
      item.files?.length ? h('small', { class: 'muted' }, item.files.slice(0, 4).join(', ')) : null,
      item.akte_id ? h('a', { class: 'small', href: `#/akten/${item.akte_id}` }, t('teamplus.akteVon'), item.agent, ' ', icon('chevron', 10)) : null))));
}

/** Vorschau-Karte im Chat: was der Coding-Agent gebaut hat – gleich ansehen, groß öffnen, als ZIP oder als Projekt. */
export function previewCard(item) {
  loadTeamPlusCss();
  const ws = encodeURIComponent(item.workspace);
  const stage = h('div', { class: 'pv-stage' }, h('div', { class: 'pv-loading' }, icon('eye', 18), t('teamplus.vorschauWirdGeladen')));
  const head = h('div', { class: 'pv-head' });
  const actions = h('div', { class: 'pv-actions' });
  const card = h('section', { class: 'pv-card' }, head, stage, actions);
  let info = null;
  async function load() {
    try {
      info = await get(`/team/code/${ws}`);
    } catch (error) {
      clear(stage, h('p', { class: 'muted small' }, error.message));
      return;
    }
    const entry = info.files.find((f) => f.path === item.path) ? item.path : info.preview;
    const url = info.preview_url && entry === info.preview ? info.preview_url : info.preview_url?.replace(/[^/]+$/, encodeURIComponent(entry || ''));
    clear(head, icon('code', 15), h('strong', {}, entry || t('teamplus.dateien')),
      h('small', {}, tn('teamplus.datei2', info.files.length)),
      item.project ? h('a', { class: 'pv-project', href: `#/projekte/${item.project.id}` }, icon('folder', 12), item.project.name) : null);
    clear(stage, url ? h('iframe', { class: 'pv-frame', src: url, title: t('teamplus.vorschau2', { entry }), loading: 'lazy', sandbox: 'allow-scripts allow-forms allow-modals allow-popups' })
      : h('p', { class: 'muted small' }, t('teamplus.keineHTMLDateiDie')));
    clear(actions,
      h('button', { class: 'btn small', type: 'button', onClick: () => big(entry) }, icon('eye', 13), t('teamplus.grossOeffnen')),
      url ? h('a', { class: 'btn small', href: url, target: '_blank', rel: 'noopener' }, icon('external', 13), t('teamplus.neuerTab')) : null,
      h('a', { class: 'btn small', href: `/api/team/code/${ws}/zip` }, icon('download', 13), t('teamplus.alsZIP')),
      item.project ? h('a', { class: 'btn small primary', href: `#/projekte/${item.project.id}` }, icon('folder', 13), t('teamplus.zumProjekt'))
        : h('button', { class: 'btn small primary', type: 'button', onClick: saveAsProject }, icon('folder', 13), t('teamplus.alsProjektSpeichern')));
  }
  function big() {
    modal({ title: item.project ? t('teamplus.projekt2', { name: item.project.name }) : t('teamplus.vorschau3'), wide: true, body: h('div', { class: 'pv-big' }, codePanel(info, { title: item.project?.name || t('teamplus.vorschau3') })) });
  }
  async function saveAsProject() {
    const name = h('input', { type: 'text', maxlength: 80, placeholder: t('teamplus.zBWetterApp') });
    const text = h('textarea', { rows: 3, placeholder: t('teamplus.worumGehtEsOptional') });
    modal({
      title: t('teamplus.alsProjektSpeichern'),
      body: h('div', { class: 'editor-form' }, h('p', { class: 'muted small' }, t('teamplus.kaiArbeitetDannIn')),
        h('label', { class: 'field' }, h('span', { class: 'field-label' }, t('teamplus.name')), name), h('label', { class: 'field' }, text)),
      actions: [{ label: t('common.cancel') }, {
        label: t('common.save'), kind: 'primary', run: async () => {
          const project = await post('/team/projekte/aus-arbeitsplatz', { workspace: item.workspace, name: name.value, description: text.value });
          toast(t('teamplus.projektAngelegt', { name: project.name }));
          location.hash = `#/projekte/${project.id}`;
        },
      }],
    });
  }
  load();
  return card;
}

const REQ_LABEL = lazy(() => ({ user: t('teamplus.auftragVon'), agent: t('teamplus.auftragVonKollege'), auto: t('teamplus.autoModus') }));

/** Arbeitsbericht: Wer hat beauftragt, welche Kollegen wurden angefunkt (mit Auftrag und Ergebnis), alle Schritte, Tests. */
export function workReportPanel(work, { agent, agentsById = {} } = {}) {
  loadTeamPlusCss();
  if (!work || (!work.steps?.length && !work.colleagues?.length && !work.tests && work.requester?.kind !== 'agent')) return null;
  const req = work.requester || {};
  const reqAgent = agentsById[req.agent_id];
  const tools = (work.steps || []).filter((s) => s.kind === 'tool');
  const failed = tools.filter((s) => !s.ok).length;
  const counts = Object.entries(work.tool_counts || {}).sort((a, b) => b[1] - a[1]).slice(0, 8);
  const max = Math.max(1, ...counts.map(([, n]) => n));
  const flow = h('div', { class: 'wr-flow' },
    h('div', { class: 'wr-node' }, reqAgent ? avatar(reqAgent.avatar, { size: 40 }) : h('span', { class: 'wr-ico' }, icon(req.kind === 'auto' ? 'refresh' : 'user', 18)),
      h('strong', {}, req.name || t('teamplus.auftraggeber')), h('small', {}, req.kind === 'auto' ? t('teamplus.autoModus') : req.kind === 'agent' ? (req.role || t('teamplus.kollege')) : t('teamplus.auftraggeber'))),
    h('i', { class: 'wr-arrow' }),
    h('div', { class: 'wr-node main' }, agent ? avatar(agent.avatar, { size: 48 }) : null, h('strong', {}, agent?.name || ''), h('small', {}, agent?.role || '')),
    (work.colleagues || []).length ? [h('i', { class: 'wr-arrow' }), h('div', { class: 'wr-stack' }, work.colleagues.map((c) => h('div', { class: `wr-node small wr-${c.status}` },
      avatar(agentsById[c.agent_id]?.avatar || {}, { size: 32 }), h('strong', {}, c.agent), h('small', {}, c.status === 'fertig' ? t('teamplus.delivered') : c.status === 'fehler' ? t('teamplus.nichtGeklappt') : t('widgets.agentStatus.arbeitet')))))] : null);
  const kpis = h('div', { class: 'wr-kpis' },
    h('div', {}, h('b', {}, tools.length), h('span', {}, t('teamplus.arbeitsschritte'))),
    h('div', {}, h('b', {}, (work.colleagues || []).length), h('span', {}, t('teamplus.kollegenAngefunkt'))),
    work.tests ? h('div', { class: work.tests.ok ? 'ok' : 'bad' }, h('b', {}, `${work.tests.bestanden}/${work.tests.bestanden + work.tests.fehlgeschlagen}`), h('span', {}, t('teamplus.testsGruen'))) : null,
    failed ? h('div', { class: 'bad' }, h('b', {}, failed), h('span', {}, t('teamplus.schritteMitFehler'))) : null,
    (work.questions || []).length ? h('div', {}, h('b', {}, work.questions.length), h('span', {}, t('teamplus.rueckfragen'))) : null);
  return h('section', { class: 'panel glass work-report' },
    h('h3', {}, icon('list', 16), t('teamplus.arbeitsbericht'), work.project ? h('a', { class: 'wr-proj', href: `#/projekte/${work.project.id}` }, icon('folder', 12), work.project.name) : null),
    flow, kpis,
    h('div', { class: 'wr-request' }, h('span', {}, REQ_LABEL[req.kind] || t('teamplus.auftrag'), req.kind !== 'auto' ? ` ${req.name}` : ''), h('p', {}, (req.text || '').slice(0, 600))),
    (work.colleagues || []).map((c) => h('details', { class: `wr-colleague wr-${c.status}`, open: true },
      h('summary', {}, avatar(agentsById[c.agent_id]?.avatar || {}, { size: 30 }), h('div', {}, h('strong', {}, c.agent), h('small', {}, t('teamplus.angefunktVon', { v1: c.by || agent?.name || '' }))),
        h('span', { class: 'collab-state' }, c.status === 'fertig' ? t('teamplus.delivered') : c.status === 'fehler' ? t('teamplus.nichtGeklappt') : t('widgets.agentStatus.arbeitet'))),
      h('div', { class: 'wr-col-body' },
        h('div', { class: 'wr-q' }, h('span', {}, t('teamplus.auftragVon2', { v1: c.by || agent?.name || '' })), h('p', {}, c.instruction || c.what)),
        c.answer ? h('div', { class: 'wr-a' }, h('span', {}, t('teamplus.ergebnisVon', { agent: c.agent })), h('div', { class: 'md small', html: markdown(c.answer.slice(0, 2400)) })) : null,
        c.error ? h('p', { class: 'error-line small' }, icon('alert', 13), c.error) : null,
        c.files?.length ? h('small', { class: 'muted' }, icon('code', 11), ' ', c.files.slice(0, 8).join(', ')) : null,
        c.akte_id ? h('a', { class: 'small', href: `#/akten/${c.akte_id}` }, t('teamplus.akteVon2', { agent: c.agent }), icon('chevron', 10)) : null))),
    counts.length ? h('div', { class: 'wr-tools' }, h('h4', {}, t('teamplus.werkzeuge')), counts.map(([label, n]) => h('div', { class: 'wr-bar' },
      h('span', {}, label), h('i', { style: { '--w': `${Math.round((n / max) * 100)}%` } }), h('b', {}, n)))) : null,
    tools.length ? h('details', { class: 'wr-steps', open: tools.length <= 12 },
      h('summary', {}, icon('bolt', 13), t('teamplus.alleSchritte', { toolsCount: tools.length }), failed ? h('span', { class: 'bad' }, t('teamplus.mitFehler', { failed })) : null),
      h('ol', {}, (work.steps || []).slice(0, 120).map((s) => s.kind === 'note' ? h('li', { class: 'wr-note' }, s.text)
        : h('li', { class: s.ok ? 'ok' : 'bad' }, h('i', {}, icon(s.ok ? 'check' : 'x', 11)), h('strong', {}, s.label), s.detail ? h('span', {}, s.detail) : null,
          s.ms >= 1000 ? h('small', {}, `${(s.ms / 1000).toFixed(1)} s`) : null)))) : null,
    work.tests?.laeufe?.length ? h('div', { class: 'wr-tests' }, h('h4', {}, t('teamplus.tests')), work.tests.laeufe.map((r) => h('div', { class: r.ok ? 'ok' : 'bad' },
      icon(r.ok ? 'check' : 'alert', 13), h('strong', {}, r.art), h('span', {}, t('teamplus.bestandenFehlgeschlagenS', { bestanden: r.bestanden, fehlgeschlagen: r.fehlgeschlagen, sekunden: r.sekunden }))))) : null,
    (work.questions || []).length ? h('div', { class: 'wr-questions' }, h('h4', {}, t('teamplus.rueckfragen')), work.questions.map((q) => h('p', { class: 'small' },
      h('strong', {}, q.question), h('br'), q.answer ? t('teamplus.antwort', { answer: q.answer }) : h('span', { class: 'muted' }, t('teamplus.nochOffen'))))) : null);
}

/** Profilbilder als PNG ablegen, damit die PDF-Berichte sie zeigen (nur fehlende oder geänderte). */
const synced = new Set(); // „Mitarbeiter:Avatar-Prüfsumme“, die in dieser Sitzung schon abgeglichen sind
export async function syncAvatarPngs(agents) {
  try {
    const todo = [];
    for (const agent of agents || []) {
      const hash = await digest(JSON.stringify(agent.avatar || {}));
      if (!synced.has(`${agent.id}:${hash}`)) todo.push({ agent, hash });
    }
    if (!todo.length) return; // nichts Neues: kein Abruf bei jedem Auffrischen der Startseite
    const known = await get('/team/bilder');
    for (const { agent, hash } of todo) {
      if (known[agent.id] !== hash) {
        const png = await avatarPng(agent.avatar || {});
        if (png) await put(`/team/agents/${agent.id}/bild`, { png, hash });
      }
      synced.add(`${agent.id}:${hash}`);
    }
  } catch { /* ohne Bild zeigt das PDF ein Monogramm */ }
}

async function digest(text) {
  const data = new TextEncoder().encode(text);
  const buf = await crypto.subtle.digest('SHA-1', data);
  return [...new Uint8Array(buf)].map((b) => b.toString(16).padStart(2, '0')).join('');
}

async function avatarPng(data, size = 256) {
  let src;
  if (data.image) src = data.image;
  else {
    const svg = avatarSvg(data);
    svg.setAttribute('xmlns', 'http://www.w3.org/2000/svg');
    svg.setAttribute('width', size);
    svg.setAttribute('height', size);
    src = `data:image/svg+xml;charset=utf-8,${encodeURIComponent(new XMLSerializer().serializeToString(svg))}`;
  }
  const img = new Image();
  img.decoding = 'async';
  await new Promise((resolve, reject) => { img.onload = resolve; img.onerror = reject; img.src = src; });
  const canvas = document.createElement('canvas');
  canvas.width = size;
  canvas.height = size;
  const ctx = canvas.getContext('2d');
  ctx.beginPath();
  ctx.arc(size / 2, size / 2, size / 2, 0, Math.PI * 2);
  ctx.clip();
  ctx.drawImage(img, 0, 0, size, size);
  return canvas.toDataURL('image/png');
}
