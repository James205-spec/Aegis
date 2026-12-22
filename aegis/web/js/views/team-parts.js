// Bausteine für Startseite, AI Team und Akten: Status eines Mitarbeiters, Auftragszeile, Beobachtung, Akten-Karte
// und der Dialog „Auftrag geben“.
// i18n: all texts from the catalog
import { get, patch, post } from '../api.js';
import { navigate, state } from '../app.js';
import { avatar, BACKGROUNDS } from '../avatar.js';
import { clear, h, icon, modal, relTime, toast } from '../ui.js';
import { lazy, locale, t } from '../i18n.js';

/**
 * Einem Mitarbeiter eine Frage oder Aufgabe schicken (0.82.0): öffnet seinen Chat und schickt den Text sofort ab.
 * Ohne Mitarbeiter übernimmt Ægis im normalen Chat.
 */
export async function askAgent(agent, text) {
  const value = (text || '').trim();
  if (!value) return;
  if (!agent) { navigate(`#/chat?text=${encodeURIComponent(value)}&senden=1`); return; }
  const { conversation_id: id } = await post(`/team/agents/${agent.id}/chat`);
  try { sessionStorage.setItem('aegis-pending-prompt', JSON.stringify({ conversation: id, text: value })); } catch { /* ohne Speicher: Text erneut eingeben */ }
  navigate(`#/chat/${id}`);
}

/** Die Konnektoren eines Mitarbeiters als kleine Markensymbole (Gmail, GitHub …). */
export function connectorIcons(list, brandIcon, { size = 22, max = 6 } = {}) {
  if (!list?.length) return null;
  const shown = list.slice(0, max);
  return h('span', { class: 'tc-conns', title: t('teamparts.konnektoren', { map: list.map((c) => c.name).join(', ') }) },
    shown.map((c) => h('span', { class: `tc-conn ${c.enabled ? '' : 'off'}` }, brandIcon(c.icon, size))),
    list.length > max ? h('small', {}, `+${list.length - max}`) : null);
}

export function loadTeamCss() {
  if (!document.getElementById('team-css')) {
    document.head.append(h('link', { id: 'team-css', rel: 'stylesheet', href: '/static/css/team.css' }));
  }
}

export const KIND_ICONS = { person: 'user', firma: 'building', domain: 'globe', ip: 'network', frei: 'tasks', code: 'code', routine: 'sunrise' };
export const KIND_LABELS = lazy(() => ({ person: t('teamparts.person'), firma: t('teamparts.firma'), domain: t('teamparts.domain'), ip: t('teamparts.ipAdresse'), frei: t('teamparts.auftrag'), code: t('teamparts.programm'), routine: t('teamparts.tagesroutine') }));
export const RUNTIME_LABELS = lazy(() => ({ lokal: t('teamparts.lokal'), api: 'API', auto: t('teamparts.automatisch') }));

export function tint(av) {
  const [c1, c2] = BACKGROUNDS[av?.background] || BACKGROUNDS.nacht;
  return { '--tc1': c1, '--tc2': c2 };
}

/** arbeitet | wartet | bereit | pausiert – für Statuspunkt und Text. */
export function statusOf(agent) {
  if (!agent.enabled) return 'pausiert';
  if (agent.current?.status === 'laeuft') return 'arbeitet';
  if (agent.current?.status === 'wartet') return 'wartet';
  return 'bereit';
}

export function doingText(agent) {
  const c = agent.current;
  const status = statusOf(agent);
  if (status === 'pausiert') return t('teamparts.doing.paused');
  if (!c) return agent.stats?.watches ? t('teamparts.doing.readyWatching', { n: agent.stats.watches }) : t('teamparts.doing.ready');
  if (c.status === 'wartet') return `${c.kind_label} ${c.target} – ${c.phase_label || t('teamparts.doing.waiting')}`;
  return `${c.kind_label} ${c.target} – ${c.phase_label || t('teamparts.doing.running')}`;
}

/** Ein Einstieg ins KI-Team: Team · Projekte · Akten als Reiter oben auf allen drei Seiten. */
export function teamTabs(active, counts = {}) {
  const tabs = [['team', '#/team', 'users', t('teamparts.team')], ['projekte', '#/projekte', 'code', t('teamparts.projekte')], ['akten', '#/akten', 'folder', t('teamparts.akten')]];
  return h('nav', { class: 'team-tabs', 'aria-label': t('teamparts.aiTeam') }, tabs.map(([id, href, ic, label]) => h('a', {
    href, class: id === active ? 'active' : '', ...(id === active ? { 'aria-current': 'page' } : {}),
  }, icon(ic, 15), label, counts[id] ? h('span', { class: 'tm-new' }, counts[id]) : null)));
}

/** Programmiert der Mitarbeiter (Code-Werkzeuge)? Dann ohne Zeitbudget – er arbeitet, bis er fertig ist. */
export const isCoder = (agent) => (agent?.tools || []).some((tool) => tool.startsWith('code_'));

/** Neues Projekt für den Coding-Agent – auf Wunsch gleich mit der ersten Aufgabe. */
export function newProjectDialog({ agent = null } = {}) {
  const name = h('input', { type: 'text', maxlength: 80, placeholder: t('teamparts.zBWetterApp') });
  const text = h('textarea', { rows: 3, placeholder: t('teamparts.worumGehtEsWas') });
  const first = h('textarea', { rows: 3, placeholder: t('teamparts.optionalWasSollGleich', { v1: agent?.name || 'Kai' }) });
  const folder = h('input', { type: 'text', placeholder: t('teamparts.folderPlaceholder') });
  const pin = h('input', { type: 'checkbox', checked: true });
  const admin = state.user?.role === 'admin';
  return modal({
    title: t('teamparts.neuesProjekt'),
    body: h('div', { class: 'editor-form' },
      h('label', { class: 'field' }, h('span', { class: 'field-label' }, t('teamparts.name')), name),
      h('label', { class: 'field' }, h('span', { class: 'field-label' }, t('teamparts.beschreibung')), text),
      h('label', { class: 'field' }, h('span', { class: 'field-label' }, t('teamparts.ersteAufgabeOptional')), first),
      admin ? h('label', { class: 'field' }, h('span', { class: 'field-label' }, t('teamparts.ordnerAufDemGis')), folder,
        h('small', { class: 'muted' }, t('teamparts.leerLassenKaiLegt'))) : null,
      h('label', { class: 'switch-row radar-check' }, pin, t('teamparts.aufDerStartseiteAnheften'))),
    actions: [{ label: t('common.cancel') }, {
      label: t('teamparts.anlegen'), kind: 'primary', run: async () => {
        const project = await post('/team/projekte', { name: name.value, description: text.value, folder: admin ? folder.value : '', pinned: pin.checked, ...(agent ? { agent_id: agent.id } : {}) });
        if (first.value.trim()) await post(`/team/projekte/${project.id}/aufgabe`, { instruction: first.value.trim() });
        toast(first.value.trim() ? t('teamparts.projektAngelegtLegtLos', { name: project.name, v2: project.agent?.name || 'Kai' }) : t('teamparts.projektAngelegt', { name: project.name }));
        navigate(`#/projekte/${project.id}`);
      },
    }],
  });
}

export const minutesLabel = (m) => (m < 1 ? t('teamparts.unter1Min') : m >= 60 ? (m % 60 ? t('teamparts.stdMin', { floor: Math.floor(m / 60), v2: m % 60 }) : t('teamparts.std', { v1: m / 60 })) : t('teamparts.min', { m }));
const clock = (ts) => new Date(ts * 1000).toLocaleTimeString(locale(), { hour: '2-digit', minute: '2-digit' });
export const dayDate = (ts) => new Date(ts * 1000).toLocaleDateString(locale(), { day: '2-digit', month: '2-digit', year: 'numeric' });

export function nextRunLabel(ts) {
  if (!ts) return '–';
  const diff = ts - Date.now() / 1000;
  if (diff <= 0) return t('teamparts.sobaldDerRechnerAn');
  if (diff < 86400) return t('teamparts.todayAt', { time: clock(ts) });
  const days = Math.round(diff / 86400);
  return days === 1 ? t('teamparts.tomorrow') : t('teamparts.inTagen', { days, v2: new Date(ts * 1000).toLocaleDateString(locale(), { day: '2-digit', month: '2-digit' }) });
}

export function progressBar(task) {
  const value = task.status === 'wartet' ? 4 : task.progress;
  return h('div', { class: `tm-progress ${task.status}`, role: 'progressbar', 'aria-valuenow': value, 'aria-valuemin': 0, 'aria-valuemax': 100 },
    h('i', { style: { width: `${Math.max(3, value)}%` } }));
}

// Was nach „Abbrechen“/„Jetzt abschließen“ wirklich passiert ist – auf Mac/PC setzt der Pi es um (seit 0.65.0)
export function stopToast(done, cancel, name) {
  if (!cancel) return t('teamparts.schliesstJetztAbUnd', { name });
  return done?.status === 'abgebrochen' ? t('teamparts.auftragAbgebrochenAlleArbeiten')
    : t('teamparts.wirdAbgebrochenDerPi');
}

export function taskRow(task, agents, onChange) {
  const agent = agents.find((a) => a.id === task.agent_id) || { name: '?', avatar: {} };
  const last = task.steps?.[task.steps.length - 1];
  const research = task.research;
  const meta = [
    h('span', {}, task.round > 1 ? t('teamparts.runde', { round: task.round }) : task.channel === 'telegram' ? t('teamparts.perTelegram') : t('teamparts.auftrag')),
    task.budget_minutes ? h('span', {}, t('teamparts.zeitbudget', { minutesLabel: minutesLabel(task.budget_minutes) }))
      : task.status === 'laeuft' ? h('span', {}, t('teamparts.seitDabei', { minutesLabel: minutesLabel(Math.round(task.used_minutes)) })) : null,
    task.deadline && task.status === 'laeuft' ? h('span', {}, t('teamparts.fertigGegenUhr', { clock: clock(task.deadline) })) : null,
    task.stopping ? h('span', {}, task.stop_mode === 'abbrechen' ? t('teamparts.wirdAbgebrochen') : t('teamparts.schliesstGeradeAb')) : null,
    research ? h('span', {}, t('teamparts.seitenFunde', { v1: research.counts?.pages ?? 0, v2: research.counts?.notes ?? 0 })) : null,
  ];
  const stop = async (cancel) => {
    try {
      const done = await post(`/team/tasks/${task.id}/stop`, { cancel });
      toast(stopToast(done, cancel, agent.name));
      onChange?.();
    } catch (error) { toast(error.message, 'error'); }
  };
  return h('div', { class: `task-row ${task.status}` },
    avatar(agent.avatar, { size: 42, status: task.status === 'laeuft' ? 'arbeitet' : 'wartet' }),
    h('div', { class: 'task-main' },
      h('div', { class: 'task-line' }, h('span', { class: 'tm-kind' }, icon(KIND_ICONS[task.kind] || 'tasks', 12), task.kind_label),
        h('strong', {}, task.target), h('span', { class: 'muted small' }, `${agent.name} · ${task.phase_label || task.status_label}`)),
      progressBar(task),
      h('div', { class: 'task-meta' }, meta),
      last ? h('div', { class: 'task-step', title: last.text }, last.text) : null),
    h('div', { class: 'task-side' },
      task.status === 'laeuft' && !task.stopping ? h('button', { class: 'btn', type: 'button', title: t('teamparts.jetztAufhoerenUndMit'), onClick: () => stop(false) }, icon('check', 14), t('teamparts.jetztAbschliessen')) : null,
      h('button', { class: 'btn danger-ghost', type: 'button', title: t('teamparts.auftragAbbrechenOhneAkte'), onClick: () => stop(true) }, icon('x', 14), t('common.cancel'))));
}

export function watchCard(watch, onChange) {
  const toggle = async (body, message) => {
    try { await patch(`/team/watches/${watch.id}`, body); toast(message); onChange?.(); } catch (error) { toast(error.message, 'error'); }
  };
  const steps = 5;
  return h('div', { class: `watch-card glass ${watch.enabled ? '' : 'off'}` },
    h('div', { class: 'watch-top' }, avatar(watch.agent_avatar, { size: 34 }),
      h('div', {}, h('strong', { title: watch.target }, watch.target), h('small', {}, `${watch.kind_label} · ${watch.agent_name} · ${watch.rounds} ${watch.rounds === 1 ? t('teamparts.runde2') : t('teamparts.runden')}`)),
      watch.running ? h('span', { class: 'tm-kind' }, h('i', { class: 'tm-dot ok' }), t('teamparts.searching')) : null),
    h('div', { class: 'watch-rounds', title: watch.cadence_label }, Array.from({ length: steps }, (_, i) => h('i', { class: i < Math.min(watch.rounds, steps) ? 'done' : i === Math.min(watch.rounds, steps) ? 'next' : '' }))),
    h('div', { class: 'watch-foot' },
      h('span', {}, watch.enabled ? t('teamparts.naechsteRunde', { nextRunLabel: nextRunLabel(watch.next_run) }) : t('teamparts.doing.paused')),
      h('span', { class: 'tm-row-actions' },
        watch.enabled ? h('button', { class: 'icon-btn', type: 'button', title: t('teamparts.jetztEineRundeSuchen'), onClick: () => toggle({ run_now: true }, t('teamparts.dieNaechsteRundeStartet')) }, icon('refresh', 14)) : null,
        h('a', { class: 'icon-btn', href: `#/akten?beobachtung=${watch.id}`, title: t('teamparts.akten2', { akten: watch.akten }) }, icon('folder', 14)),
        h('button', { class: 'icon-btn', type: 'button', title: watch.enabled ? t('teamparts.nichtMehrImBlick') : t('teamparts.wiederImBlickBehalten'), onClick: () => toggle({ enabled: !watch.enabled }, watch.enabled ? t('teamparts.wirdNichtMehrBeobachtet', { target: watch.target }) : t('teamparts.istWiederImBlick', { target: watch.target })) },
          icon(watch.enabled ? 'pause' : 'play', 14)))));
}

export function akteCard(akte) {
  const s = akte.stats || {};
  const by = akte.agent || { name: 'Ægis', avatar: {} };
  return h('a', { class: `akte-card glass ${akte.read ? '' : 'unread'}`, href: `#/akten/${akte.id}`, style: tint(by.avatar) },
    h('div', { class: 'akte-tab' }),
    akte.pinned ? h('span', { class: 'akte-pin', title: t('teamparts.angeheftet') }, icon('star', 15)) : null,
    akte.preview_url ? h('div', { class: 'akte-thumb', 'aria-hidden': 'true' },
      h('iframe', { src: akte.preview_url, sandbox: 'allow-scripts', loading: 'lazy', tabindex: '-1', title: t('teamparts.vorschau', { title: akte.title }) }),
      h('span', { class: 'akte-thumb-label' }, icon('eye', 11), t('teamparts.vorschau2'))) : null,
    h('div', { class: 'akte-body' },
      h('div', { class: 'akte-head' },
        h('span', { class: 'tm-kind' }, icon(KIND_ICONS[akte.kind] || 'file', 12), akte.kind_label),
        akte.round > 1 ? h('span', { class: 'tm-kind' }, t('teamparts.runde', { round: akte.round })) : null,
        akte.new_count ? h('span', { class: 'tm-new' }, t('start.newCount', { n: akte.new_count })) : null,
        !akte.read ? h('span', { class: 'tm-new' }, t('teamparts.unread')) : null,
        akte.risk ? h('span', { class: `badge risk-${akte.risk}` }, t('teamparts.risiko', { risk: akte.risk })) : null),
      h('h3', {}, akte.title),
      h('p', {}, akte.summary),
      h('div', { class: 'akte-figures' },
        s.minutes !== undefined ? h('span', {}, h('b', {}, minutesLabel(s.minutes || 0)), ` ${akte.preview_url ? t('files.worked') : t('files.searched')}`) : null,
        s.sources ? h('span', {}, h('b', {}, s.sources), t('teamparts.quellen')) : null,
        s.findings ? h('span', {}, h('b', {}, s.findings), t('teamparts.funde')) : null)),
    h('div', { class: 'akte-foot' }, avatar(by.avatar, { size: 22 }), h('span', {}, by.name),
      akte.has_pdf ? h('span', { class: 'tm-kind' }, icon('file', 11), 'PDF') : null, h('time', {}, relTime(akte.created_at))));
}

const HOURS = lazy(() => [[30, t('teamparts.30Min')], [60, t('teamparts.1Std')], [120, t('teamparts.2Std')], [240, t('teamparts.4Std')], [480, t('teamparts.8Std')], [720, t('teamparts.12Std')]]);
const KINDS = lazy(() => [['person', t('teamparts.person')], ['firma', t('teamparts.firma')], ['domain', t('teamparts.domain')], ['ip', 'IP'], ['frei', t('teamparts.frei')]]);
const PLACEHOLDER = lazy(() => ({ person: t('teamparts.vorUndNachnameZ'), firma: t('teamparts.zBPolarsternLogistik'), domain: t('teamparts.zBPolarsternLogistik2'), ip: 'z. B. 185.199.108.153' }));
const RADII = [2, 5, 10, 25, 50, 100];
// Soziale Netzwerke und Personensuchmaschinen ruft Ægis bei OSINT nie ab – solche Links werden markiert, nicht gelesen
const SOCIAL = /(^|\.)(linkedin|xing|facebook|instagram|tiktok|twitter|threads|snapchat|pinterest|youtube|yasni|spokeo|pipl|stayfriends)\.|(^|\.)x\.com$/i;
const WEBSITE_HELP = lazy(() => ({
  person: t('teamparts.firmenVereinsGemeindeOder'),
  firma: t('teamparts.websiteDerFirmaOder'),
  domain: t('teamparts.weitereWebsitesDieMit'),
}));

export function hostOf(url) {
  try { return new URL(/^https?:\/\//i.test(url) ? url : `https://${url}`).hostname.replace(/^www\./, '').toLowerCase(); } catch { return ''; }
}

/** Anhaltspunkte für einen OSINT-Auftrag: Ort (mit Kartensuche), Websites, Firma, Geburtsjahr, weitere Hinweise. */
export function hintsPanel(getKind, preset = {}) {
  let place = preset.location || null;
  let radius = place?.radius_km || 10;
  const sites = [...(preset.websites || [])];
  const where = h('input', { type: 'search', value: preset.ort || '', placeholder: t('teamparts.ortGemeindeOderPostleitzahl'), autocomplete: 'off', enterkeyhint: 'search', 'aria-label': t('teamparts.ort') });
  const findBtn = h('button', { class: 'btn', type: 'button' }, icon('search', 14), t('teamparts.aufDerKarteSuchen'));
  const results = h('div', { class: 'hint-places' });
  const mapBox = h('div', { class: 'hint-map' });
  const siteInput = h('input', { type: 'text', placeholder: t('teamparts.zBLandfrauenTreene'), autocomplete: 'off', inputmode: 'url', 'aria-label': t('teamparts.website') });
  const siteAdd = h('button', { class: 'btn', type: 'button' }, icon('plus', 14), t('teamparts.hinzufuegen'));
  const siteList = h('div', { class: 'hint-sites' });
  const company = h('input', { type: 'text', maxlength: 160, value: preset.firma || '', placeholder: t('teamparts.zBWendelmoorLandtechnik'), autocomplete: 'off', 'aria-label': t('teamparts.firmaDerPerson') });
  const birth = h('input', { type: 'text', maxlength: 4, inputmode: 'numeric', value: preset.geburtsjahr || '', placeholder: 'z. B. 1979', 'aria-label': t('teamparts.geburtsjahr') });
  const more = h('textarea', { rows: 3, placeholder: t('teamparts.allesWasHilftBeruf'), 'aria-label': t('teamparts.weitereAnhaltspunkte') });
  more.value = preset.weitere || '';
  const box = h('section', { class: 'mission-hints' });

  function drawMap() {
    if (!place) { clear(mapBox); return; }
    const img = h('img', { alt: t('teamparts.karteUmkreisKm', { v1: place.name || place.label, radius }), src: `/api/osint/map.png?lat=${place.lat}&lon=${place.lon}&radius=${radius}` });
    img.addEventListener('error', () => img.remove());
    const sel = h('select', { 'aria-label': t('teamparts.umkreis') }, RADII.map((r) => h('option', { value: r, selected: r === radius }, `${r} km`)));
    sel.addEventListener('change', () => { radius = Number(sel.value); drawMap(); });
    clear(mapBox, img, h('div', { class: 'hint-map-label glass' }, icon('check', 13),
      h('span', {}, h('strong', {}, place.name || place.label), h('small', {}, [place.county, place.state].filter(Boolean).join(' · '))),
      h('label', { class: 'hint-radius' }, h('span', {}, t('teamparts.umkreis')), sel),
      h('button', { class: 'icon-btn', type: 'button', title: t('teamparts.ortEntfernen'), onClick: () => { place = null; drawMap(); } }, icon('x', 13))));
  }
  function choose(p) {
    place = p;
    if (p.extent_km) radius = RADII.find((r) => r >= Math.min(p.extent_km, 100)) || 100;
    where.value = p.name || p.label;
    clear(results);
    drawMap();
  }
  async function findPlaces() {
    const q = where.value.trim();
    if (q.length < 2) { toast(t('teamparts.bitteEinenOrtEingeben'), 'error'); return; }
    findBtn.disabled = true;
    clear(results, h('p', { class: 'muted small' }, h('span', { class: 'spinner' }), t('teamparts.sucheInOpenStreetMap')));
    try {
      const found = await get(`/osint/places?q=${encodeURIComponent(q)}`);
      if (!found.length) clear(results, h('p', { class: 'muted small' }, t('teamparts.nichtAufDerKarte')));
      else if (found.length === 1) choose(found[0]);
      else clear(results, found.map((p) => h('button', { type: 'button', class: 'hint-place', onClick: () => choose(p) },
        icon('globe', 13), h('span', {}, h('strong', {}, p.name || p.label), h('small', {}, p.label)))));
    } catch (error) { clear(results, h('p', { class: 'muted small' }, t('teamparts.kartensucheGeradeNichtMoeglich'))); console.warn(error); }
    findBtn.disabled = false;
  }
  findBtn.addEventListener('click', findPlaces);
  where.addEventListener('keydown', (event) => { if (event.key === 'Enter') { event.preventDefault(); findPlaces(); } });
  where.addEventListener('input', () => { if (place && where.value.trim() !== (place.name || place.label)) { place = null; drawMap(); } });

  function drawSites() {
    clear(siteList, sites.map((url, i) => {
      const social = SOCIAL.test(hostOf(url));
      return h('span', { class: `hint-site ${social ? 'blocked' : ''}`, title: social ? t('teamparts.sozialeNetzwerkeRuftGis') : url },
        icon(social ? 'lock' : 'globe', 12), h('span', {}, url.replace(/^https?:\/\/(www\.)?/i, '')),
        social ? h('small', {}, t('teamparts.wirdNichtAbgerufen')) : null,
        h('button', { type: 'button', class: 'icon-btn', title: t('teamparts.entfernen'), onClick: () => { sites.splice(i, 1); drawSites(); } }, icon('x', 12)));
    }));
  }
  function addSites() {
    const parts = siteInput.value.split(/[\s,;]+/).map((x) => x.trim()).filter(Boolean);
    const bad = parts.filter((x) => !hostOf(x) || !hostOf(x).includes('.'));
    parts.filter((x) => !bad.includes(x)).forEach((x) => { if (!sites.includes(x) && sites.length < 8) sites.push(x); });
    siteInput.value = bad.join(' ');
    if (bad.length) toast(t('teamparts.dasSiehtNichtNach'), 'error');
    drawSites();
  }
  siteAdd.addEventListener('click', addSites);
  siteInput.addEventListener('keydown', (event) => { if (event.key === 'Enter' || event.key === ',') { event.preventDefault(); addSites(); } });
  siteInput.addEventListener('paste', () => setTimeout(() => { if (/\s/.test(siteInput.value.trim())) addSites(); }, 0));

  function draw() {
    const kind = getKind();
    const person = kind === 'person';
    clear(box,
      h('div', { class: 'mission-hints-head' }, h('h3', {}, icon('spark', 15), t('teamparts.anhaltspunkte')),
        h('p', { class: 'muted small' }, person ? t('teamparts.allesOptionalAberJeder')
          : t('teamparts.allesOptionalJederHinweis'))),
      kind === 'person' || kind === 'firma' ? h('div', { class: 'field' },
        h('span', { class: 'field-label' }, person ? t('teamparts.wohnOderArbeitsort') : t('teamparts.sitzOderOrt')),
        h('div', { class: 'input-row' }, where, findBtn), results, mapBox) : null,
      kind !== 'ip' ? h('div', { class: 'field' },
        h('span', { class: 'field-label' }, person ? t('teamparts.websitesAufDenenDie') : t('teamparts.bekannteWebsites')),
        h('div', { class: 'input-row' }, siteInput, siteAdd), siteList,
        h('span', { class: 'field-help' }, WEBSITE_HELP[kind] || '', t('teamparts.sozialeNetzwerkeRuftGis2'))) : null,
      person ? h('div', { class: 'two-cols' },
        h('label', { class: 'field' }, h('span', { class: 'field-label' }, t('teamparts.firmaDerPerson')), company),
        h('label', { class: 'field' }, h('span', { class: 'field-label' }, t('teamparts.geburtsjahr')), birth)) : null,
      h('label', { class: 'field' }, h('span', { class: 'field-label' }, t('teamparts.weitereAnhaltspunkte')), more));
    drawMap();
    drawSites();
  }

  function collect() {
    if (siteInput.value.trim()) addSites();
    const kind = getKind();
    const out = {};
    if ((kind === 'person' || kind === 'firma') && where.value.trim()) out.ort = where.value.trim();
    if ((kind === 'person' || kind === 'firma') && place) out.location = { ...place, radius_km: radius };
    if (kind !== 'ip' && sites.length) out.websites = [...sites];
    if (kind === 'person' && company.value.trim()) out.firma = company.value.trim();
    if (kind === 'person' && birth.value.trim()) {
      if (!/^(19|20)\d{2}$/.test(birth.value.trim())) throw new Error(t('teamparts.geburtsjahrBitteVierstelligAngeben'));
      out.geburtsjahr = birth.value.trim();
    }
    if (more.value.trim()) out.weitere = more.value.trim().slice(0, 1000);
    return out;
  }
  return { el: box, draw, collect, count: () => Object.keys(collect()).length };
}

/** Dialog „Auftrag geben“: Art, Ziel, Zeitbudget, Anlass, Anhaltspunkte (Ort, Websites …), danach im Blick behalten. */
export function missionDialog(agent, { compute, onDone, preset = {} } = {}) {
  const missions = agent.settings?.missions;
  const data = { kind: preset.kind || (missions ? 'firma' : 'frei'), minutes: Math.round((agent.settings?.default_hours || 1) * 60), watch: false };
  const target = h('input', { type: 'text', value: preset.target || '', autocomplete: 'off' });
  const note = h('textarea', { rows: 3, placeholder: t('teamparts.geschaeftlicherAnlassZB') });
  const instruction = h('textarea', { rows: 8, placeholder: t('teamparts.wasSollErledigtWerden') });
  const watch = h('input', { type: 'checkbox' });
  const kinds = h('div', { class: 'mission-kinds', role: 'radiogroup', 'aria-label': t('teamparts.artDesAuftrags') });
  const hours = h('div', { class: 'mission-hours', role: 'radiogroup', 'aria-label': t('teamparts.zeitbudget2') });
  const fields = h('div', { class: 'mission-form' });
  const osintKind = () => data.kind !== 'frei';
  const hints = hintsPanel(() => data.kind, preset.hints || {});
  const coder = isCoder(agent) && !missions;
  const projectSel = h('select', { 'aria-label': t('teamparts.projekt') }, h('option', { value: '' }, t('teamparts.ohneProjektEigenerArbeitsplatz')));
  if (coder) {
    get('/team/projekte').then((list) => list.forEach((p) => projectSel.append(h('option', { value: p.id, selected: p.id === preset.project }, p.name)))).catch(() => {});
    instruction.placeholder = t('teamparts.wasSollGebautWerden');
  }
  function draw() {
    kinds.replaceChildren(...KINDS.filter(([k]) => missions || k === 'frei').map(([k, label]) => h('button', {
      type: 'button', class: data.kind === k ? 'active' : '', role: 'radio', 'aria-checked': String(data.kind === k),
      onClick: () => { data.kind = k; draw(); },
    }, icon(KIND_ICONS[k], 18), label)));
    hours.replaceChildren(...HOURS.map(([m, label]) => h('button', {
      type: 'button', class: data.minutes === m ? 'active' : '', role: 'radio', 'aria-checked': String(data.minutes === m),
      onClick: () => { data.minutes = m; draw(); },
    }, label)));
    target.placeholder = PLACEHOLDER[data.kind] || '';
    const waiting = compute && !compute.lokal && agent.runtime === 'lokal';
    const main = h('div', { class: 'mission-main' },
      missions ? h('div', { class: 'field' }, h('span', { class: 'field-label' }, t('teamparts.was')), kinds) : null,
      osintKind() ? h('label', { class: 'field' }, h('span', { class: 'field-label' }, KIND_LABELS[data.kind]), target) : h('label', { class: 'field' }, h('span', { class: 'field-label' }, t('teamparts.auftrag')), instruction),
      coder ? h('label', { class: 'field' }, h('span', { class: 'field-label' }, t('teamparts.inWelchemProjekt')), projectSel,
        h('span', { class: 'field-help' }, t('teamparts.ohneZeitlimit'), agent.name, t('teamparts.bautGisPrueftNach'), agent.name, t('teamparts.bessertNachUndMeldet')),
        h('button', { class: 'btn small', type: 'button', onClick: () => { dialog.close?.(); newProjectDialog({ agent }); } }, icon('plus', 13), t('teamparts.neuesProjektAnlegen')))
        : h('div', { class: 'field' }, h('span', { class: 'field-label' }, t('teamparts.wieLange')), hours,
          osintKind() ? h('span', { class: 'field-help' }, t('teamparts.erstDieStandardpruefungDann'), agent.name, t('teamparts.dieAkte')) : null),
      osintKind() ? h('label', { class: 'field' }, h('span', { class: 'field-label' }, data.kind === 'person' ? t('teamparts.anlassPflichtBeiPersonen') : t('teamparts.anlassOptional')), note) : null,
      osintKind() ? h('label', { class: 'switch-row' }, h('span', {}, t('teamparts.danachImBlickBehalten'), h('small', {}, t('teamparts.neueRundenNach1'))), watch) : null);
    if (osintKind()) hints.draw();
    fields.classList.toggle('with-hints', osintKind());
    fields.replaceChildren(
      h('div', { class: 'mission-who' }, avatar(agent.avatar, { size: 48, status: waiting ? 'wartet' : 'bereit' }),
        h('div', {}, h('strong', {}, agent.name, agent.role ? h('span', { class: 'muted' }, ` · ${agent.role}`) : null), h('p', {}, waiting
          ? t('teamparts.derRechnerIstGerade')
          : osintKind() ? t('teamparts.jeMehrDuSchon')
            : t('teamparts.arbeitetDenAuftragMit')))),
      h('div', { class: 'mission-cols' }, main, osintKind() ? hints.el : null));
  }
  draw();
  const dialog = modal({
    title: t('teamparts.auftragAn', { name: agent.name }), body: fields, wide: true,
    actions: [{ label: t('common.cancel') }, {
      label: t('teamparts.auftragGeben'), kind: 'primary',
      run: async () => {
        if (coder && projectSel.value) {
          const task = await post(`/team/projekte/${projectSel.value}/aufgabe`, { instruction: instruction.value.trim() });
          toast(t('teamparts.verstandenIchMeldeMich', { name: agent.name }));
          onDone?.(task);
          navigate(`#/projekte/${projectSel.value}`);
          return;
        }
        const body = osintKind()
          ? { kind: data.kind, target: target.value.trim(), minutes: data.minutes, note: note.value.trim(), watch: watch.checked, hints: hints.collect() }
          : { kind: coder ? 'code' : 'frei', instruction: instruction.value.trim(), ...(coder ? {} : { minutes: data.minutes }) };
        const task = await post(`/team/agents/${agent.id}/tasks`, body);
        toast(task.budget_minutes ? t('teamparts.verstanden', { name: agent.name, kind_label: task.kind_label, target: task.target, minutesLabel: minutesLabel(task.budget_minutes) }) : t('teamparts.verstandenIchMeldeMich2', { name: agent.name, target: task.target }));
        onDone?.(task);
      },
    }],
  });
  dialog.overlay.querySelector('.modal')?.classList.add('mission-modal');
  return dialog;
}
