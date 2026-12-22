// Akten: alle Ergebnisse des KI-Teams – als Karten mit Filtern und Suche, im Detail mit Kurzfazit, Kennzahlen,
// Neuem seit der letzten Runde, Verlauf über alle Runden, dem ganzen Bericht und dem PDF.
// i18n: all texts from the catalog
import { del, get, patch, post } from '../api.js';
import { navigate } from '../app.js';
import { avatar } from '../avatar.js';
import { clear, confirmDialog, dateTime, h, icon, markdown, toast } from '../ui.js';
import { akteCard, dayDate, KIND_ICONS, loadTeamCss, minutesLabel, nextRunLabel, teamTabs, tint } from './team-parts.js';
import { codePanel, collabPanel, loadTeamPlusCss, syncAvatarPngs, workReportPanel } from './team-plus.js';
import { lazy, t, tn } from '../i18n.js';

loadTeamCss();
loadTeamPlusCss();

const FILTERS = lazy(() => [['', t('files.alle')], ['person', t('files.personen')], ['firma', t('files.firmen')], ['domain', t('files.domains')], ['ip', t('files.ipAdressen')], ['frei', t('files.auftraege')], ['code', t('files.programme')], ['routine', t('files.routinen')]]);

// Titel und Zeile darunter stehen schon im Kopf der Seite
const withoutHead = (text) => (text || '').replace(/^# .*\n+(?:\*[^\n]*\*\n+)?/, '').replace(/^## Kurzfazit\n[\s\S]*?(?=\n## |$)/, '').trimStart();

export async function renderAkten(main, parts, query) {
  const page = h('div', { class: 'page wide akten' });
  clear(main, page);
  if (parts[0]) return detailView(page, parts[0]);
  return listView(page, query);
}

async function listView(page, query) {
  const filter = { art: '', q: '', agent: query?.get('mitarbeiter') || '', beobachtung: query?.get('beobachtung') || '', ungelesen: query?.get('ungelesen') === '1' };
  const overview = await get('/team');
  const grid = h('div', { class: 'akten-grid' });
  const kinds = h('div', { class: 'segmented', role: 'tablist' });
  const count = h('span', { class: 'muted small' });
  const search = h('input', { type: 'search', placeholder: t('files.inAktenSuchenName'), 'aria-label': t('files.aktenDurchsuchen') });
  const agentSel = h('select', { 'aria-label': t('files.mitarbeiter') }, h('option', { value: '' }, t('files.alleMitarbeiter')),
    overview.agents.map((a) => h('option', { value: a.id, selected: filter.agent === a.id }, a.name)));
  const unread = h('input', { type: 'checkbox', checked: filter.ungelesen });
  const watch = overview.watches.find((w) => w.id === filter.beobachtung);
  let timer;
  async function load() {
    const params = new URLSearchParams();
    for (const [key, value] of Object.entries({ art: filter.art, q: filter.q, agent: filter.agent, beobachtung: filter.beobachtung })) if (value) params.set(key, value);
    if (filter.ungelesen) params.set('ungelesen', 'true');
    const akten = await get(`/team/akten?${params}`);
    count.textContent = tn('files.count', akten.length);
    clear(grid, akten.length ? akten.map(akteCard) : h('div', { class: 'tm-empty glass', style: { 'grid-column': '1 / -1' } }, icon('folder', 26),
      h('strong', {}, filter.q || filter.art || filter.agent || filter.ungelesen ? t('files.keineAktePasstDazu') : t('files.nochKeineAkten')),
      h('span', {}, t('files.gibEinemMitarbeiterEinen')),
      h('a', { class: 'btn primary', href: '#/team' }, icon('users', 15), t('files.zumAITeam'))));
  }
  function drawKinds() {
    clear(kinds, FILTERS.map(([k, label]) => h('button', { type: 'button', class: filter.art === k ? 'active' : '', onClick: () => { filter.art = k; drawKinds(); load(); } }, k ? icon(KIND_ICONS[k], 14) : null, label)));
  }
  search.addEventListener('input', () => { clearTimeout(timer); timer = setTimeout(() => { filter.q = search.value.trim(); load(); }, 250); });
  agentSel.addEventListener('change', () => { filter.agent = agentSel.value; load(); });
  unread.addEventListener('change', () => { filter.ungelesen = unread.checked; load(); });
  drawKinds();
  page.append(...[
    teamTabs('akten'),
    h('div', { class: 'page-head' }, h('div', {}, h('h1', {}, t('teamparts.akten')),
      h('p', { class: 'muted' }, t('files.wasDeinKITeam'))),
    h('div', { class: 'tm-row-actions' }, count, h('a', { class: 'btn', href: '#/team' }, icon('users', 15), t('files.aiTeam')))),
    watch ? h('div', { class: 'dossier-banner' }, icon('eye', 16), h('span', {}, t('files.aktenDerBeobachtung'), h('strong', {}, watch.target), t('files.rundenNaechste', { rounds: watch.rounds, nextRunLabel: nextRunLabel(watch.next_run) })),
      h('a', { class: 'link', href: '#/akten' }, t('files.alleAkten'), icon('x', 12))) : null,
    h('div', { class: 'akten-tools' }, search, kinds, agentSel, h('label', { class: 'radar-check switch-row' }, unread, t('files.nurUngelesene'))),
    grid].filter(Boolean));  // append(null) würde „null“ als Text zeigen
  await load();
  return () => clearTimeout(timer);
}

async function detailView(page, id) {
  let akte = await get(`/team/akten/${id}`);
  const overview = await get('/team').catch(() => ({ agents: [] }));
  const agentsById = Object.fromEntries((overview.agents || []).map((a) => [a.id, a]));
  syncAvatarPngs(overview.agents);
  const body = h('div', {});
  function draw() {
    const s = akte.stats || {};
    const data = akte.data || {};
    const by = akte.agent || { name: 'Ægis', role: '', avatar: {} };
    const items = (data.items || []).slice(0, 14);
    const fresh = new Set(data.new || []);
    const pdfUrl = `/api/team/akten/${akte.id}/pdf`;
    const work = data.work || {};
    const built = akte.code && !['person', 'firma', 'domain', 'ip'].includes(akte.kind);
    const tests = work.tests;
    // Programmieraufträge: was Kai wirklich gemacht hat (Runden, Dateien, Tests) statt Recherche-Zahlen
    const kpis = built ? [
      [minutesLabel(s.minutes || 0), t('files.worked')],
      [akte.code.files.length, akte.code.files.length === 1 ? t('files.datei') : t('files.dateien')],
      work.rounds?.length ? [work.rounds.filter((r) => (r.diff?.neu?.length || 0) + (r.diff?.geaendert?.length || 0) + (r.diff?.geloescht?.length || 0) > 0).length, t('files.rundenMitAenderungen')] : [(work.steps || []).filter((x) => x.kind === 'tool').length, t('files.arbeitsschritte')],
      tests ? [`${tests.bestanden}/${tests.bestanden + tests.fehlgeschlagen}`, tests.ok ? t('files.testsGruen') : t('files.testsBestanden'), tests.ok ? '' : 'new'] : ['–', t('files.keineTests')],
    ] : [
      [minutesLabel(s.minutes || 0), t('files.searched')], [s.pages ?? 0, t('files.seitenGelesen')], [s.sources ?? 0, t('files.quellen')], [s.findings ?? 0, t('files.funde')],
      akte.round > 1 ? [akte.new_count, t('files.neuSeitLetzterRunde'), 'new'] : null,
    ].filter(Boolean);
    clear(body,
      h('a', { class: 'link small back', href: '#/akten' }, icon('chevron', 12), t('files.akten2')),
      h('section', { class: 'akte-hero glass', style: tint(by.avatar) },
        h('div', { class: 'akte-label' }, icon(KIND_ICONS[akte.kind] || 'file', 14), t('files.akte2', { kind_label: akte.kind_label }),
          akte.round > 1 ? h('span', { class: 'tm-kind' }, t('files.runde', { round: akte.round })) : null,
          akte.risk ? h('span', { class: `badge risk-${akte.risk}` }, t('files.risiko', { risk: akte.risk })) : null,
          akte.pinned ? h('span', { class: 'tm-kind' }, icon('star', 11), t('files.pinned')) : null),
        h('h1', {}, akte.title),
        h('div', { class: 'akte-by' }, avatar(by.avatar, { size: 40 }),
          h('span', {}, h('strong', {}, by.name), by.role ? ` · ${by.role}` : '', ` · ${dateTime(akte.created_at)}`),
          data.approach ? h('span', { class: 'tm-kind' }, icon('spark', 11), t('files.ansatz', { approach: data.approach })) : null),
        h('div', { class: 'akte-kpis' }, kpis.map(([value, label, cls]) => h('div', { class: cls || '' }, h('b', {}, value), h('span', {}, label)))),
        h('div', { class: 'akte-summary' }, h('h4', {}, icon('spark', 13), t('files.kurzfazit')), akte.summary),
        h('div', { class: 'akte-actions' },
          akte.has_pdf ? h('a', { class: 'btn primary', href: pdfUrl, target: '_blank', rel: 'noopener' }, icon('file', 15), t('files.pdfOeffnen')) : null,
          akte.has_pdf ? h('a', { class: 'btn', href: `${pdfUrl}?download=true` }, icon('download', 15), t('files.herunterladen')) : null,
          h('button', { class: 'btn', type: 'button', onClick: toTelegram }, icon('telegram', 15), t('files.anTelegram')),
          ['person', 'firma', 'domain', 'ip'].includes(akte.kind) && !akte.watch?.enabled ? h('button', { class: 'btn', type: 'button', onClick: keepWatching }, icon('eye', 15), t('files.imBlickBehalten')) : null,
          h('button', { class: 'btn', type: 'button', onClick: () => toggle({ pinned: !akte.pinned }) }, icon('star', 15), akte.pinned ? t('files.loesen') : t('files.anheften')),
          akte.agent ? h('button', { class: 'btn', type: 'button', onClick: ask }, icon('chat', 15), t('files.askName', { name: by.name })) : null,
          h('button', { class: 'btn danger', type: 'button', onClick: remove }, icon('trash', 15)))),
      akte.code ? codePanel(akte.code, { title: akte.title, by: akte.code.by }) : null,
      workReportPanel(data.work, { agent: akte.agent, agentsById }),
      h('div', { class: 'akte-layout' },
        h('article', { class: 'akte-doc glass' }, h('div', { class: 'md', html: markdown(data.work?.steps?.length ? withoutHead(akte.markdown).replace(/\n?## Arbeitsschritte\n[\s\S]*?(?=\n## |$)/, '') : withoutHead(akte.markdown)) })),
        h('aside', { class: 'akte-side' },
          data.work?.colleagues?.length ? null : collabPanel(data.handoffs),
          akte.watch ? h('section', { class: 'panel glass' }, h('h3', {}, icon('eye', 15), t('files.imBlick')),
            h('p', { class: 'muted small' }, akte.watch.enabled ? t('files.rundenNaechste2', { rounds: akte.watch.rounds, nextRunLabel: nextRunLabel(akte.watch.next_run), cadence_label: akte.watch.cadence_label }) : t('files.beobachtungPausiert')),
            h('div', { class: 'tm-row-actions' },
              akte.watch.enabled ? h('button', { class: 'btn', type: 'button', onClick: () => watchPatch({ run_now: true }, t('files.dieNaechsteRundeStartet')) }, icon('refresh', 14), t('files.jetztSuchen')) : null,
              h('button', { class: 'btn', type: 'button', onClick: () => watchPatch({ enabled: !akte.watch.enabled }, akte.watch.enabled ? t('files.beobachtungBeendet') : t('files.wiederImBlick')) }, icon(akte.watch.enabled ? 'pause' : 'play', 14), akte.watch.enabled ? t('files.beenden') : t('files.fortsetzen')))) : null,
          (akte.timeline || []).length > 1 ? h('section', { class: 'panel glass' }, h('h3', {}, icon('clock', 15), t('files.verlauf')),
            h('ul', { class: 'timeline' }, akte.timeline.map((step) => h('li', { class: `${step.id === akte.id ? 'current' : ''} ${step.new_count ? 'has-new' : ''}` },
              step.id === akte.id ? h('strong', {}, step.round > 1 ? t('files.runde', { round: step.round }) : t('files.ersteRecherche')) : h('a', { href: `#/akten/${step.id}` }, step.round > 1 ? t('files.runde', { round: step.round }) : t('files.ersteRecherche')),
              h('small', {}, `${dayDate(step.created_at)}${step.round > 1 ? t('files.neu', { new_count: step.new_count }) : ''}`))))) : null,
          items.length ? h('section', { class: 'panel glass' }, h('h3', {}, icon('list', 15), t('files.funde')),
            h('ul', { class: 'akte-findings' }, items.map((item) => h('li', { class: fresh.has(item.text) ? 'neu' : '' }, item.text.length > 220 ? `${item.text.slice(0, 220)} …` : item.text)))) : null)));
  }
  async function reload() { akte = await get(`/team/akten/${id}`); if (page.isConnected) draw(); }
  async function toggle(body) { try { await patch(`/team/akten/${akte.id}`, body); await reload(); } catch (error) { toast(error.message, 'error'); } }
  async function watchPatch(body, message) { try { await patch(`/team/watches/${akte.watch.id}`, body); toast(message); await reload(); } catch (error) { toast(error.message, 'error'); } }
  async function keepWatching() {
    try {
      const watch = await post('/team/watches', { task_id: akte.task_id });
      toast(t('files.behaeltImBlickNaechste', { agent_name: watch.agent_name, target: watch.target, nextRunLabel: nextRunLabel(watch.next_run) }));
      await reload();
    } catch (error) { toast(error.message, 'error'); }
  }
  async function toTelegram() {
    try { await post(`/team/akten/${akte.id}/telegram`); toast(t('files.berichtUndPDFSind')); } catch (error) { toast(error.message, 'error'); }
  }
  async function ask() {
    try {
      const { conversation_id: conv } = await post(`/team/agents/${akte.agent.id}/chat`);
      navigate(`#/chat/${conv}?text=${encodeURIComponent(t('files.zurAkte', { title: akte.title }))}`);
    } catch (error) { toast(error.message, 'error'); }
  }
  async function remove() {
    if (!await confirmDialog(t('files.akteLoeschen'), t('files.wirdMitDemPDF', { title: akte.title }))) return;
    try { await del(`/team/akten/${akte.id}`); toast(t('files.akteGeloescht')); navigate('#/akten'); } catch (error) { toast(error.message, 'error'); }
  }
  draw();
  page.append(body);
  return null;
}
