// AI Team: KI-Mitarbeiter mit Avatar, Persönlichkeit, eigener Datenbank und eigenen Werkzeugen. Übersicht mit
// laufenden Aufträgen und Beobachtungen, Profil je Mitarbeiter, Editor mit Avatar-Studio.
// i18n: all texts from the catalog
import { del, get, post, put } from '../api.js';
import { navigate } from '../app.js';
import { avatar, BACKGROUNDS, CHARACTERS, LABELS, MASCOTS, randomAvatar, randomMascot, setTeamLook, shrinkImage, teamLook } from '../avatar.js';
import { brandIcon } from '../brand-icons.js';
import { mascotFor } from '../mascots.js';
import { onLongPress } from '../native.js';
import { actionSheet, clear, confirmDialog, h, icon, relTime, toast, whenDropdownsClosed } from '../ui.js';
import {
  akteCard, askAgent, connectorIcons, doingText, isCoder, loadTeamCss, missionDialog, newProjectDialog, progressBar, RUNTIME_LABELS, statusOf, taskRow,
  teamTabs, tint, watchCard,
} from './team-parts.js';
import { collabPanel, loadTeamPlusCss, notebookPanel } from './team-plus.js';
import { lazy, localTools, t } from '../i18n.js';

// Tool names and categories in the team metadata come from the server in German
const localMeta = (meta) => ({ ...meta, tools: Object.fromEntries(Object.entries(meta.tools || {})
  .map(([cat, list]) => [t(`toolcat.${cat}`, null, cat), localTools(list)])) });

loadTeamCss();
loadTeamPlusCss();

const STATUS_TEXT = lazy(() => ({ arbeitet: t('widgets.agentStatus.arbeitet'), wartet: t('team.status.wartet'), bereit: t('widgets.agentStatus.bereit'), pausiert: t('widgets.agentStatus.pausiert') }));

export async function renderTeam(main, parts) {
  const page = h('div', { class: 'page wide team' });
  clear(main, page);
  if (parts[0] === 'neu') return editorView(page, null);
  if (parts[0] && parts[1] === 'bearbeiten') return editorView(page, parts[0]);
  if (parts[0]) return profileView(page, parts[0]);
  return overviewView(page);
}

function poll(page, refresh, ms = 10000) {
  const timer = setInterval(() => {
    if (page.isConnected && document.visibilityState === 'visible' && !document.querySelector('.overlay')) whenDropdownsClosed(refresh);
  }, ms);
  return () => clearInterval(timer);
}

function computePill(compute) {
  return h('span', { class: 'tm-pill', title: compute.reason || '' }, h('i', { class: `tm-dot ${compute.lokal ? 'ok' : 'off'}` }),
    compute.lokal ? t('team.rechnerAn', { v1: compute.model_label || compute.model }) : compute.model ? t('team.rechnerAusLokaleMitarbeiter') : t('team.keinLokalesModellGewaehlt'));
}

function chatWith(agent) {
  return async () => {
    try { const { conversation_id: id } = await post(`/team/agents/${agent.id}/chat`); navigate(`#/chat/${id}`); } catch (error) { toast(error.message, 'error'); }
  };
}

// --- Übersicht --------------------------------------------------------------------------------------------------
// 0.82.0: oben „Frag dein Team“ – eine Zeile für alles, Ægis
// sucht den passenden Mitarbeiter oder du tippst ihn an. Jede Karte hat ihr eigenes Eingabefeld, Konnektoren als
// Symbole und weniger Zahlen; Bearbeiten & Co. per „…“ oder langem Drücken.
const STATUS_PILL = lazy(() => ({ arbeitet: t('widgets.agentStatus.arbeitet'), wartet: t('widgets.agentStatus.wartet'), bereit: t('widgets.agentStatus.bereit'), pausiert: t('widgets.agentStatus.pausiert') }));

function inlineAsk(placeholder, onSend, { label = t('team.senden'), cls = '' } = {}) {
  const input = h('input', { type: 'text', placeholder, 'aria-label': placeholder, enterkeyhint: 'send' });
  let busy = false;
  const send = async () => {
    const text = input.value.trim();
    if (!text || busy) return;
    busy = true;
    try { await onSend(text); input.value = ''; } catch (error) { toast(error.message, 'error'); } finally { busy = false; }
  };
  input.addEventListener('keydown', (event) => { if (event.key === 'Enter') { event.preventDefault(); send(); } });
  return h('div', { class: `tc-ask ${cls}` }, input, h('button', { class: 'icon-btn tc-send', type: 'button', title: label, 'aria-label': label, onClick: send }, icon('send', 16)));
}

function agentMenu(agent, { canManage, compute, refresh }) {
  return actionSheet({
    title: agent.name,
    actions: [
      { label: t('team.profilOeffnen'), icon: 'user', run: () => navigate(`#/team/${agent.id}`) },
      agent.enabled ? { label: t('team.auftragGeben'), icon: 'send', run: () => missionDialog(agent, { compute, onDone: refresh }) } : null,
      { label: t('team.mitChatten', { name: agent.name }), icon: 'chat', run: chatWith(agent) },
      isCoder(agent) && agent.enabled ? { label: t('team.neuesProjekt'), icon: 'code', run: () => newProjectDialog({ agent }) } : null,
      agent.routine ? { label: t('team.tagesroutineJetzt'), icon: 'sunrise', run: async () => { await post(`/team/agents/${agent.id}/routine`); toast(t('team.tagesroutineGestartet')); refresh(); } } : null,
      canManage ? { label: t('team.bearbeiten'), icon: 'edit', run: () => navigate(`#/team/${agent.id}/bearbeiten`) } : null,
      canManage ? { label: t('team.konnektorenZuteilen'), icon: 'plug', run: () => navigate(`#/team/${agent.id}/bearbeiten?abschnitt=konnektoren`) } : null,
    ].filter(Boolean),
  });
}

function lookMenu() {
  const now = teamLook();
  return actionSheet({
    title: t('team.darstellungDesTeams'),
    actions: [
      { label: t('team.maskottchenWeicheFigurenDie', { v1: now === 'maskottchen' ? '✓ ' : '' }), icon: 'spark', run: () => setTeamLook('maskottchen') },
      { label: t('team.figurenDieGezeichnetenAvatare', { v1: now === 'figuren' ? '✓ ' : '' }), icon: 'user', run: () => setTeamLook('figuren') },
    ],
  });
}

/** „Frag dein Team“: eine Zeile für Fragen und Aufgaben – automatisch an den Passenden oder an den angetippten. */
function askTeamBar(agents) {
  const ready = agents.filter((a) => a.enabled);
  let target = '';
  const chips = h('div', { class: 'ask-chips', role: 'radiogroup', 'aria-label': t('team.anWen') });
  const hint = h('small', { class: 'ask-hint muted' }, t('team.gisGibtEsAn'));
  const drawChips = () => clear(chips,
    h('button', { type: 'button', role: 'radio', class: `ask-chip ${target ? '' : 'active'}`, 'aria-checked': String(!target), onClick: () => { target = ''; drawChips(); } },
      icon('spark', 13), t('team.automatisch')),
    ready.map((a) => h('button', {
      type: 'button', role: 'radio', class: `ask-chip ${target === a.id ? 'active' : ''}`, 'aria-checked': String(target === a.id), onClick: () => { target = a.id; drawChips(); },
    }, avatar(a.avatar, { size: 20 }), a.name)));
  drawChips();
  const send = async (text) => {
    let agent = ready.find((a) => a.id === target) || null;
    if (!agent) {
      const hit = await post('/team/zuordnen', { text });
      agent = hit.agent ? ready.find((a) => a.id === hit.agent.id) || hit.agent : null;
      toast(agent ? t('team.uebernimmt', { name: agent.name, reason: hit.reason }) : t('team.gisUebernimmtSelbstKein'));
    }
    await askAgent(agent, text);
  };
  const research = ready.find((a) => a.settings?.missions);
  return h('section', { class: 'ask-team glass' },
    h('div', { class: 'ask-team-top' },
      h('div', { class: 'ask-stack', 'aria-hidden': 'true' }, ready.slice(0, 4).map((a) => avatar(a.avatar, { size: 34 }))),
      h('div', {}, h('strong', {}, t('team.fragDeinTeam')), hint)),
    inlineAsk(research ? t('team.wasSollErledigtWerden', { name: research.name }) : t('team.wasSollErledigtWerden2'), send, { label: t('team.anDasTeamSchicken'), cls: 'big' }),
    chips);
}

async function overviewView(page) {
  let data = await get('/team');
  const head = h('div', { class: 'page-head' });
  const askBox = h('div', {});
  const grid = h('div', { class: 'team-grid' });
  const running = h('div', {});
  const watching = h('div', {});
  const done = h('div', {});

  function card(agent) {
    const status = statusOf(agent);
    const c = agent.current;
    const open = () => navigate(`#/team/${agent.id}`);
    const menu = () => agentMenu(agent, { canManage: data.can_manage, compute: data.compute, refresh });
    const el = h('article', {
      class: `team-card glass tc-${status}`, style: tint(mascotFor(agent.avatar) || agent.avatar), tabindex: 0,
      onClick: (event) => { if (!event.target.closest('button, input, a')) open(); },
      onKeydown: (event) => { if (event.key === 'Enter' && !event.target.closest('input')) open(); },
    },
    h('div', { class: 'team-card-top' },
      h('div', { class: 'tc-stage' }, avatar(agent.avatar, { size: 84, status, title: STATUS_TEXT[status] })),
      h('div', { class: 'tc-who' }, h('h3', {}, agent.name), h('p', {}, agent.role || t('team.kiMitarbeiter')),
        h('span', { class: `tc-pill ${status}` }, h('i'), STATUS_PILL[status])),
      h('button', { class: 'icon-btn tc-more', type: 'button', title: t('team.mehr'), 'aria-label': t('team.mehrZu', { name: agent.name }), onClick: menu }, icon('more', 18))),
    h('div', { class: 'tm-chips' },
      h('span', { class: 'tm-kind' }, icon(agent.runtime === 'api' ? 'globe' : 'cpu', 12), RUNTIME_LABELS[agent.runtime] || agent.runtime),
      agent.runtime !== 'api' && agent.local_model ? h('span', { class: 'tm-kind tm-local-model', title: t('team.eigenesLokalesModell', { local_model: agent.local_model }) }, icon('layers', 12), agent.local_model_label) : null,
      h('span', { class: 'tm-kind' }, icon('tool', 12), t('team.werkzeuge', { toolsCount: agent.tools.length })),
      agent.kb ? h('span', { class: 'tm-kind' }, icon('book', 12), t('team.eigeneDatenbank')) : null,
      agent.routine_rhythm !== 'aus' ? h('span', { class: 'tm-kind' }, icon('sunrise', 12), t('team.tagesroutine')) : null,
      connectorIcons(agent.connectors, brandIcon, { size: 18 })),
    h('div', { class: 'team-doing' },
      h('div', {}, h('span', {}, STATUS_TEXT[status]), c ? h('b', {}, `${c.progress} %`) : null),
      h('b', {}, doingText(agent)), c ? progressBar(c) : null),
    h('div', { class: 'tc-facts' },
      h('span', {}, h('b', {}, agent.stats.akten), t('team.akten')), h('span', {}, h('b', {}, agent.stats.watches), t('team.imBlick')),
      h('span', {}, h('b', {}, agent.stats.running + agent.stats.waiting), t('team.auftraege'))),
    agent.enabled ? inlineAsk(t('team.frag', { name: agent.name }), (text) => askAgent(agent, text), { label: t('team.anSchicken', { name: agent.name }) }) : null,
    h('div', { class: 'tm-row-actions' },
      h('button', { class: 'btn primary', type: 'button', disabled: !agent.enabled, onClick: () => missionDialog(agent, { compute: data.compute, onDone: refresh }) }, icon('send', 14), t('team.auftragGeben')),
      isCoder(agent) ? h('button', { class: 'btn', type: 'button', disabled: !agent.enabled, onClick: () => newProjectDialog({ agent }) }, icon('code', 14), t('team.neuesProjekt')) : null,
      h('button', { class: 'btn', type: 'button', onClick: chatWith(agent) }, icon('chat', 14), t('team.chat'))));
    onLongPress(el, menu);
    return el;
  }

  function draw() {
    const coder = data.agents.find((a) => isCoder(a) && a.enabled);
    const busy = data.agents.filter((a) => statusOf(a) === 'arbeitet').length;
    clear(head, h('div', {}, h('h1', {}, t('team.aiTeam')),
      h('p', { class: 'muted' }, busy ? t('team.vonArbeitenGeradeErgebnisse', { busy, agentsCount: data.agents.length })
        : t('team.gibEinenAuftragFrag'))),
    h('div', { class: 'tm-row-actions' }, computePill(data.compute),
      coder ? h('button', { class: 'btn', type: 'button', onClick: () => newProjectDialog({ agent: coder }) }, icon('code', 15), t('team.neuesProjekt')) : null,
      data.can_manage ? h('a', { class: 'btn', href: '#/team/neu' }, icon('plus', 15), t('team.mitarbeiterAnlegen')) : null,
      h('button', { class: 'btn tm-look', type: 'button', title: t('team.darstellungMaskottchenOderFiguren'), 'aria-label': t('team.darstellungDesTeams'), onClick: lookMenu }, icon('spark', 15))));
    tabs.replaceWith(tabs = teamTabs('team', { akten: data.unread }));
    // Das Eingabefeld bleibt beim Auffrischen stehen (sonst ginge Getipptes verloren)
    if (!askBox.firstChild && data.agents.some((a) => a.enabled)) clear(askBox, askTeamBar(data.agents));
    const typing = grid.contains(document.activeElement) && document.activeElement.tagName === 'INPUT' && document.activeElement.value;
    if (!typing) {
      clear(grid, data.agents.map(card), data.can_manage ? h('a', { class: 'team-card new glass', href: '#/team/neu' },
        h('span', { class: 'team-new-ico' }, icon('plus', 28)), h('h3', {}, t('team.neuerMitarbeiter')),
        h('p', { class: 'muted small' }, t('team.vorlageWaehlenMaskottchenAussuchen'))) : null);
    }
    clear(running, data.tasks.length ? [h('div', { class: 'tm-section' }, h('h2', {}, icon('pulse', 18), t('team.laeuftGerade'), h('small', {}, `${data.tasks.length}`))),
      h('div', { class: 'task-list' }, data.tasks.map((item) => taskRow(item, data.agents, refresh)))] : null);
    const watches = data.watches;
    clear(watching, h('div', { class: 'tm-section' }, h('h2', {}, icon('eye', 18), t('team.imBlick2'), h('small', {}, watches.filter((w) => w.enabled).length ? t('skills.activeCount', { n: watches.filter((w) => w.enabled).length }) : ''))),
      watches.length ? h('div', { class: 'watch-list' }, watches.map((w) => watchCard(w, refresh)))
        : h('div', { class: 'tm-empty glass' }, icon('eye', 22), h('span', {}, t('team.nochNichtsImBlick'))));
    clear(done, data.recent_tasks.length ? [h('div', { class: 'tm-section' }, h('h2', {}, icon('check', 18), t('team.zuletztErledigt')), h('a', { href: '#/akten' }, t('team.alleAkten'), icon('chevron', 12))),
      h('div', { class: 'akten-grid' }, data.akten.slice(0, 3).map(akteCard))] : null);
  }
  async function refresh() {
    try { data = await get('/team'); if (page.isConnected) draw(); } catch { /* nächster Versuch */ }
  }
  let tabs = teamTabs('team', { akten: data.unread });
  page.append(tabs, head, askBox, running, grid, watching, done);
  draw();
  const relook = () => { if (page.isConnected) { clear(askBox); draw(); } };
  window.addEventListener('aegis:team-look', relook);
  const stop = poll(page, refresh);
  return () => { stop(); window.removeEventListener('aegis:team-look', relook); };
}

// --- Profil -----------------------------------------------------------------------------------------------------
async function profileView(page, id) {
  let [agent, overview, meta] = await Promise.all([get(`/team/agents/${id}`), get('/team'), get('/team/meta').then(localMeta)]);
  const body = h('div', {});
  const notebook = notebookPanel(agent);
  const toolLabel = Object.fromEntries(Object.values(meta.tools).flat().map((item) => [item.name, item.label]));
  const toolCat = Object.fromEntries(Object.entries(meta.tools).flatMap(([cat, list]) => list.map((item) => [item.name, cat])));

  function draw() {
    const status = statusOf({ ...agent, current: agent.tasks.find((task) => ['laeuft', 'wartet'].includes(task.status)) || null });
    const active = agent.tasks.filter((task) => ['laeuft', 'wartet'].includes(task.status));
    const history = agent.tasks.filter((task) => !['laeuft', 'wartet'].includes(task.status)).slice(0, 8);
    const grouped = {};
    agent.tools.forEach((name) => { (grouped[toolCat[name] || t('team.weitere')] ||= []).push(name); });
    clear(body,
      h('a', { class: 'link small back', href: '#/team' }, icon('chevron', 12), t('team.aiTeam2')),
      h('section', { class: 'member-hero glass', style: tint(agent.avatar) },
        avatar(agent.avatar, { size: 148, status }),
        h('div', {},
          h('h1', {}, agent.name), h('div', { class: 'member-role' }, agent.role || t('team.kiMitarbeiter'), ' · ', STATUS_TEXT[status]),
          agent.personality ? h('blockquote', {}, agent.personality) : null,
          h('div', { class: 'tm-chips' },
            h('span', { class: 'tm-kind' }, icon(agent.runtime === 'api' ? 'globe' : 'cpu', 12), RUNTIME_LABELS[agent.runtime], agent.runtime === 'api' && agent.model ? ` · ${agent.model}` : ''),
            agent.runtime !== 'api' ? h('span', { class: 'tm-kind tm-local-model', title: agent.local_model ? t('team.eigenesLokalesModell', { local_model: agent.local_model }) : t('team.nimmtDasLokaleModell') }, icon('layers', 12), agent.local_model ? agent.local_model_label : t('team.lokalesModellWieGis')) : null,
            agent.kb ? h('a', { class: 'tm-kind', href: `#/wissen/${agent.kb.id}` }, icon('book', 12), t('team.dokumente', { name: agent.kb.name, documents: agent.kb.documents })) : null,
            h('span', { class: 'tm-kind' }, icon('tool', 12), t('team.werkzeuge', { toolsCount: agent.tools.length })),
            agent.routine_rhythm !== 'aus' ? h('span', { class: 'tm-kind' }, icon('sunrise', 12), t('team.tagesroutine2', { v1: meta.rhythms[agent.routine_rhythm] || '' })) : null,
            agent.settings.telegram_reports ? h('span', { class: 'tm-kind' }, icon('telegram', 12), t('team.berichtePerTelegram')) : null,
            connectorIcons(agent.connectors, brandIcon, { size: 18 })),
          agent.enabled ? inlineAsk(t('team.fragOderGibEine', { name: agent.name }), (text) => askAgent(agent, text), { label: t('team.anSchicken', { name: agent.name }), cls: 'big member-ask' }) : null,
          h('div', { class: 'tm-row-actions' },
            h('button', { class: 'btn primary', type: 'button', disabled: !agent.enabled, onClick: () => missionDialog(agent, { compute: overview.compute, onDone: refresh }) }, icon('send', 15), t('team.auftragGeben')),
            isCoder(agent) ? h('button', { class: 'btn', type: 'button', disabled: !agent.enabled, onClick: () => newProjectDialog({ agent }) }, icon('code', 15), t('team.neuesProjekt')) : null,
            h('button', { class: 'btn', type: 'button', onClick: chatWith(agent) }, icon('chat', 15), t('team.mitChatten', { name: agent.name })),
            agent.routine ? h('button', {
              class: 'btn', type: 'button', onClick: async () => {
                try { await post(`/team/agents/${agent.id}/routine`); toast(t('team.tagesroutineGestartet')); refresh(); } catch (error) { toast(error.message, 'error'); }
              },
            }, icon('sunrise', 15), t('team.routineJetzt')) : null,
            overview.can_manage ? h('a', { class: 'btn', href: `#/team/${agent.id}/bearbeiten` }, icon('edit', 15), t('team.bearbeiten')) : null))),
      h('div', { class: 'member-grid' },
        h('div', { class: 'editor-form' },
          active.length ? [h('div', { class: 'tm-section' }, h('h2', {}, icon('pulse', 18), t('team.laeuftGerade'))), h('div', { class: 'task-list' }, active.map((item) => taskRow(item, [agent], refresh)))] : null,
          h('div', { class: 'tm-section' }, h('h2', {}, icon('folder', 18), t('team.akten2'), h('small', {}, agent.akten.length || '')), agent.akten.length ? h('a', { href: `#/akten?mitarbeiter=${agent.id}` }, t('team.alle'), icon('chevron', 12)) : null),
          agent.akten.length ? h('div', { class: 'akten-grid' }, agent.akten.slice(0, 6).map(akteCard))
            : h('div', { class: 'tm-empty glass' }, icon('folder', 22), h('span', {}, t('team.hatNochKeineAkte', { name: agent.name }))),
          agent.watches.length ? [h('div', { class: 'tm-section' }, h('h2', {}, icon('eye', 18), t('team.imBlick2'))), h('div', { class: 'watch-list' }, agent.watches.map((w) => watchCard(w, refresh)))] : null),
        h('div', { class: 'editor-form' },
          collabPanel(agent.tasks.flatMap((item) => item.handoffs || []).slice(0, 6)),
          notebook,
          agent.instructions ? h('section', { class: 'panel glass' }, h('h3', {}, icon('list', 16), t('team.aufgabenbereich')), h('p', { class: 'muted small', style: { 'white-space': 'pre-line' } }, agent.instructions)) : null,
          h('section', { class: 'panel glass' }, h('h3', {}, icon('plug', 16), t('team.konnektoren'), h('small', {}, agent.connectors.length ? `${agent.connectors.length}` : '')),
            agent.connectors.length ? h('div', { class: 'member-conns' }, agent.connectors.map((c) => h('span', { class: `member-conn ${c.enabled ? '' : 'off'}`, title: c.service }, brandIcon(c.icon, 24), c.name)))
              : h('p', { class: 'muted small' }, t('team.hatKeineFestZugeteilten', { name: agent.name })),
            overview.can_manage ? h('a', { class: 'link small', href: `#/team/${agent.id}/bearbeiten?abschnitt=konnektoren` }, icon('plus', 12), t('team.konnektorenZuteilen2')) : null),
          h('section', { class: 'panel glass member-tools' }, h('h3', {}, icon('tool', 16), t('team.werkzeuge2')),
            Object.entries(grouped).map(([cat, names]) => [h('h4', {}, cat), h('div', { class: 'tag-cloud' }, names.map((n) => h('span', { class: 'tag' }, toolLabel[n] || n)))])),
          history.length ? h('section', { class: 'panel glass' }, h('h3', {}, icon('clock', 16), t('team.verlauf')),
            h('ul', { class: 'timeline' }, history.map((task) => h('li', { class: task.akte_id ? 'has-new' : '' },
              task.akte_id ? h('a', { href: `#/akten/${task.akte_id}` }, `${task.kind_label} ${task.target}`) : h('strong', {}, `${task.kind_label} ${task.target}`),
              h('small', {}, `${task.status_label}${task.round > 1 ? t('team.runde', { round: task.round }) : ''} · ${relTime(task.finished_at || task.created_at)}${task.error ? ` · ${task.error}` : ''}`))))) : null)));
  }
  async function refresh() {
    try { [agent, overview] = await Promise.all([get(`/team/agents/${id}`), get('/team')]); if (page.isConnected) draw(); } catch { /* nächster Versuch */ }
  }
  draw();
  page.append(body);
  return poll(page, refresh);
}

// --- Editor mit Avatar-Studio -----------------------------------------------------------------------------------
async function editorView(page, id) {
  const [meta, models, existing] = await Promise.all([get('/team/meta').then(localMeta), get('/models').catch(() => []), id ? get(`/team/agents/${id}`) : null]);
  const form = existing ? {
    preset: existing.preset, name: existing.name, role: existing.role, avatar: { ...existing.avatar }, personality: existing.personality,
    instructions: existing.instructions, tools: [...existing.tools], keywords: existing.keywords.join(', '), kb_ids: [...existing.kb_ids],
    runtime: existing.runtime, provider: existing.provider, model: existing.model, routine: existing.routine, routine_rhythm: existing.routine_rhythm,
    settings: { ...existing.settings }, enabled: existing.enabled,
  } : {
    preset: 'assistenz', name: '', role: meta.roles.assistenz.role, avatar: { mascot: meta.roles.assistenz.mascot || 'tropfen', background: MASCOTS[meta.roles.assistenz.mascot || 'tropfen'].background, badge: '' }, personality: '', instructions: '',
    tools: [...meta.roles.assistenz.tools], keywords: meta.roles.assistenz.keywords.join(', '), kb_ids: [], runtime: 'lokal', provider: '', model: '',
    routine: meta.roles.assistenz.routine, routine_rhythm: 'aus', settings: { telegram_reports: true, default_hours: 1, missions: false }, enabled: true,
  };
  const builderSample = randomAvatar(meta.avatar);
  const preview = h('div', { class: 'studio-preview' });
  const studio = h('aside', { class: 'studio glass' });
  const right = h('div', { class: 'editor-form' });

  function drawPreview() {
    const shown = mascotFor(form.avatar);
    clear(preview, avatar(form.avatar, { size: 168, raw: true, status: 'bereit' }), h('strong', {}, form.name || t('team.neuerMitarbeiter')), h('span', {}, form.role || t('team.kiMitarbeiter')),
      !form.avatar.mascot && !form.avatar.image && teamLook() === 'maskottchen' && shown ? h('div', { class: 'studio-look-note' }, avatar(shown, { size: 34 }),
        h('span', {}, t('team.imMaskottchenLookErscheint', { v1: form.name || 'er', label: MASCOTS[shown.mascot].label }))) : null);
  }
  function setAvatar(key, value) {
    form.avatar = { ...form.avatar, [key]: value };
    delete form.avatar.image;
    if (!['background', 'badge'].includes(key)) { delete form.avatar.character; delete form.avatar.mascot; }
    drawPreview();
    drawStudio();
  }
  // Die Charakter-Auswahl hängt nicht von der Figur ab: einmal bauen, danach nur „aktiv“ umschalten – sonst zeichnet
  // jeder Klick im Studio alle Charaktere (SVG mit Leuchtfiltern) neu
  let characters = null;
  function characterGroup(a) {
    if (!characters) {
      const pick = (c) => () => {
        const cur = form.avatar;
        if (c) form.avatar = { character: c, background: CHARACTERS[c].background, badge: cur.badge || '' };
        else {
          if (!cur.character && !cur.mascot) return;  // schon im Baukasten
          const base = randomAvatar(meta.avatar);
          form.avatar = { ...base, background: cur.background || base.background, badge: cur.badge || '' };
        }
        drawPreview(); drawStudio();
      };
      characters = group(t('team.charakter'), [
        h('button', { type: 'button', class: 'studio-opt studio-char', 'data-char': '', title: t('team.baukastenFrisurAusdruckKleidung'), onClick: pick('') },
          avatar({ ...builderSample, background: 'nacht', badge: '' }, { size: 38, raw: true }), h('small', {}, t('team.baukasten'))),
        ...(meta.avatar.character || Object.keys(CHARACTERS)).map((c) => h('button', {
          type: 'button', class: 'studio-opt studio-char', 'data-char': c, title: `${CHARACTERS[c].label}: ${CHARACTERS[c].hint}`, onClick: pick(c),
        }, avatar({ character: c, background: CHARACTERS[c].background }, { size: 38, raw: true }), h('small', {}, CHARACTERS[c].label.replace(/ \(.*\)/, '')))),
      ]);
    }
    characters.querySelectorAll('.studio-char').forEach((btn) => {
      const on = !a.mascot && (btn.dataset.char || '') === (a.character || '');
      btn.classList.toggle('active', on);
      btn.setAttribute('aria-pressed', String(on));
    });
    return characters;
  }
  // Maskottchen (0.82.0): einmal bauen, danach nur „aktiv“ umschalten – wie bei den Charakteren
  let mascots = null;
  function mascotGroup(a) {
    if (!mascots) {
      mascots = group(t('team.maskottchen'), (meta.avatar.mascot || Object.keys(MASCOTS)).map((m) => h('button', {
        type: 'button', class: 'studio-opt studio-mascot', 'data-mascot': m, title: `${MASCOTS[m].label}: ${MASCOTS[m].hint}`,
        onClick: () => {
          const cur = form.avatar;
          form.avatar = { mascot: m, background: cur.mascot ? cur.background : MASCOTS[m].background, badge: cur.badge || '' };
          drawPreview(); drawStudio();
        },
      }, avatar({ mascot: m, background: MASCOTS[m].background }, { size: 44 }), h('small', {}, MASCOTS[m].label))));
    }
    mascots.querySelectorAll('.studio-mascot').forEach((btn) => {
      const on = btn.dataset.mascot === a.mascot;
      btn.classList.toggle('active', on);
      btn.setAttribute('aria-pressed', String(on));
    });
    return mascots;
  }
  function group(label, options) { return h('div', { class: 'studio-group' }, h('span', {}, label), h('div', { class: 'studio-options' }, options)); }
  function drawStudio() {
    const a = form.avatar;
    const opt = (key, value, content, title) => h('button', { type: 'button', class: `studio-opt ${a[key] === value ? 'active' : ''}`, title, 'aria-pressed': String(a[key] === value), onClick: () => setAvatar(key, value) }, content);
    const sw = (key, color) => opt(key, color, h('span', { class: 'studio-swatch', style: { background: color } }), color);
    const fileInput = h('input', { type: 'file', accept: 'image/png,image/jpeg,image/webp', hidden: true });
    fileInput.addEventListener('change', async () => {
      const file = fileInput.files?.[0];
      if (!file) return;
      try { form.avatar = { image: await shrinkImage(file), background: form.avatar.background || 'nacht' }; drawPreview(); drawStudio(); } catch (error) { toast(error.message, 'error'); }
    });
    clear(studio, preview,
      h('div', { class: 'studio-actions' },
        h('button', { class: 'btn', type: 'button', onClick: () => { form.avatar = a.mascot ? randomMascot(meta.avatar) : randomAvatar(meta.avatar); drawPreview(); drawStudio(); } }, icon('refresh', 14), t('team.wuerfeln')),
        a.image ? h('button', { class: 'btn', type: 'button', onClick: () => { form.avatar = randomAvatar(meta.avatar); drawPreview(); drawStudio(); } }, icon('x', 14), t('team.bildEntfernen'))
          : h('button', { class: 'btn', type: 'button', onClick: () => fileInput.click() }, icon('upload', 14), t('team.eigenesBild')), fileInput),
      a.image ? null : mascotGroup(a),
      a.image ? null : characterGroup(a),
      a.image ? h('p', { class: 'muted small' }, t('team.eigenesBildAuf256')) : a.mascot ? [
        h('p', { class: 'muted small' }, t('team.dieFarbeWaehlstDu', { label: MASCOTS[a.mascot]?.label, hint: MASCOTS[a.mascot]?.hint })),
        group(t('team.abzeichen'), meta.avatar.badge.map((v) => opt('badge', v, v ? icon(v, 16) : h('span', { class: 'small' }, '–'), v || t('team.keinAbzeichen')))),
      ] : a.character ? [
        h('p', { class: 'muted small' }, t('team.abzeichenUndHintergrundSind', { v1: CHARACTERS[a.character]?.label || a.character, v2: CHARACTERS[a.character]?.hint || '' })),
        group(t('team.abzeichen'), meta.avatar.badge.map((v) => opt('badge', v, v ? icon(v, 16) : h('span', { class: 'small' }, '–'), v || t('team.keinAbzeichen')))),
      ] : [
        group(t('team.frisur'), meta.avatar.hair.map((v) => opt('hair', v, avatar({ ...a, hair: v, accessory: 'keins', badge: '' }, { size: 38, raw: true }), LABELS.hair[v]))),
        group(t('team.haarfarbe'), meta.avatar.hair_color.map((c) => sw('hair_color', c))),
        group(t('team.hautton'), meta.avatar.skin.map((c) => sw('skin', c))),
        group(t('team.ausdruck'), meta.avatar.expression.map((v) => opt('expression', v, avatar({ ...a, expression: v, badge: '' }, { size: 38, raw: true }), LABELS.expression[v]))),
        group(t('team.accessoire'), meta.avatar.accessory.map((v) => opt('accessory', v, h('span', { class: 'studio-opt text' }, LABELS.accessory[v]), LABELS.accessory[v]))),
        group(t('team.kleidung'), meta.avatar.shirt.map((c) => sw('shirt', c))),
        group(t('team.abzeichen'), meta.avatar.badge.map((v) => opt('badge', v, v ? icon(v, 16) : h('span', { class: 'small' }, '–'), v || t('team.keinAbzeichen')))),
      ],
      group(a.mascot ? t('team.farbe') : t('team.hintergrund'), meta.avatar.background.map((v) => {
        const [c1, c2] = BACKGROUNDS[v] || ['#24324f', '#3987e5'];
        return h('button', { type: 'button', class: `studio-opt ${a.background === v ? 'active' : ''}`, title: LABELS.background[v], onClick: () => { form.avatar = { ...form.avatar, background: v }; drawPreview(); drawStudio(); } },
          h('span', { class: 'studio-swatch', style: { background: `linear-gradient(135deg, ${c1}, ${c2})` } }));
      })));
  }

  function applyRole(key) {
    const r = meta.roles[key];
    form.preset = key;
    form.role = r.role;
    form.tools = [...r.tools];
    form.keywords = r.keywords.join(', ');
    form.routine = r.routine;
    form.settings = { ...form.settings, missions: !!r.missions };
    if (r.icon && !form.avatar.image) form.avatar = { ...form.avatar, badge: meta.avatar.badge.includes(r.icon) ? r.icon : '' };
    if (form.avatar.mascot && r.mascot && MASCOTS[r.mascot]) form.avatar = { ...form.avatar, mascot: r.mascot, background: MASCOTS[r.mascot].background };
    if (!form.name || Object.values(meta.roles).some((x) => x.names.includes(form.name))) form.name = r.names[0];
    drawPreview();
    drawStudio();
    drawForm();
  }

  function drawForm() {
    const bind = (key, el, after) => { el.addEventListener('input', () => { form[key] = el.value; after?.(); }); return el; };
    const name = bind('name', h('input', { type: 'text', value: form.name, maxlength: 40, placeholder: t('team.zBVera') }), drawPreview);
    const roleInput = bind('role', h('input', { type: 'text', value: form.role, maxlength: 60, placeholder: t('team.zBRechercheagentin') }), drawPreview);
    const personality = bind('personality', h('textarea', { rows: 4, placeholder: t('team.wieArbeitetUndSpricht') }));
    personality.value = form.personality;
    const instructions = bind('instructions', h('textarea', { rows: 5, placeholder: t('team.wofuerIstDerMitarbeiter') }));
    instructions.value = form.instructions;
    const keywords = bind('keywords', h('input', { type: 'text', value: form.keywords, placeholder: t('team.zBRecherchierHintergrund') }));
    const routine = bind('routine', h('textarea', { rows: 3, placeholder: t('team.wasSollDerMitarbeiter') }));
    routine.value = form.routine;
    const rhythm = h('select', {}, Object.entries(meta.rhythms).map(([k, label]) => h('option', { value: k, selected: form.routine_rhythm === k }, label)));
    rhythm.addEventListener('change', () => { form.routine_rhythm = rhythm.value; });
    const hours = h('select', {}, [[0.5, t('team.30Minuten')], [1, t('team.1Stunde')], [2, t('team.2Stunden')], [4, t('team.4Stunden')], [8, t('team.8Stunden')]].map(([v, l]) => h('option', { value: v, selected: Number(form.settings.default_hours) === v }, l)));
    hours.addEventListener('change', () => { form.settings.default_hours = Number(hours.value); });
    const traits = h('div', { class: 'trait-row' }, meta.traits.map((item) => {
      const on = form.personality.toLowerCase().includes(item);
      return h('button', {
        type: 'button', class: on ? 'active' : '', onClick: () => {
          const has = form.personality.toLowerCase().includes(item);
          form.personality = has ? form.personality.replace(new RegExp(`,?\\s*${item}`, 'i'), '').replace(/^,\s*/, '').trim()
            : (form.personality ? `${form.personality.replace(/[.\s]+$/, '')}, ${item}` : item[0].toUpperCase() + item.slice(1));
          drawForm();
        },
      }, item);
    }));
    const runtime = h('div', { class: 'segmented', role: 'radiogroup' }, Object.entries(meta.runtimes).map(([k, label]) => h('button', {
      type: 'button', class: form.runtime === k ? 'active' : '', onClick: () => { form.runtime = k; drawForm(); },
    }, icon(k === 'api' ? 'globe' : k === 'auto' ? 'refresh' : 'cpu', 14), RUNTIME_LABELS[k] || label.split(' (')[0])));
    const modelSel = h('select', {}, h('option', { value: '' }, t('team.standardmodellVonGis')),
      models.filter((m) => m.provider !== 'ollama').map((m) => h('option', { value: `${m.provider}|${m.model}`, selected: form.provider === m.provider && form.model === m.model }, `${m.provider_label} · ${m.model}`)));
    modelSel.addEventListener('change', () => { [form.provider, form.model] = modelSel.value ? modelSel.value.split('|') : ['', '']; });
    // Eigenes lokales Modell je Mitarbeiter (2026-11-27) – Exemplare legt man unter Labor → Lokale KI an
    const ownLocal = form.settings.local_model || '';
    const localSel = h('select', { 'aria-label': t('team.lokalesModellDesMitarbeiters') },
      h('option', { value: '', selected: !ownLocal }, meta.ai_local_model ? t('team.wieGisGerade', { v1: meta.ai_local_label || meta.ai_local_model }) : t('team.wieGisModellDes')),
      (meta.local_models || []).map((m) => h('option', { value: m.name, selected: m.name === ownLocal },
        `${m.label}${m.label !== m.name ? ` · ${m.name}` : ''}${m.nodes.length ? t('team.auf', { nodes: m.nodes.join(', ') }) : t('team.liegtGeradeAufKeinem')}`)));
    localSel.addEventListener('change', () => { form.settings.local_model = localSel.value; });
    const check = (getter, setter) => { const el = h('input', { type: 'checkbox', checked: getter() }); el.addEventListener('change', () => setter(el.checked)); return el; };
    const toolGroups = h('div', { class: 'tool-groups' }, Object.entries(meta.tools).map(([cat, list]) => {
      const count = list.filter((tool) => form.tools.includes(tool.name)).length;
      return h('div', { class: 'tool-group' },
        h('header', {}, h('span', {}, cat, h('small', { class: 'muted' }, ` ${count}/${list.length}`)),
          h('button', { type: 'button', onClick: () => { const all = count < list.length; form.tools = all ? [...new Set([...form.tools, ...list.map((item) => item.name)])] : form.tools.filter((n) => !list.some((item) => item.name === n)); drawForm(); } }, count < list.length ? t('team.toolsAll') : t('team.toolsNone'))),
        list.map((tool) => h('label', {}, check(() => form.tools.includes(tool.name), (on) => { form.tools = on ? [...form.tools, tool.name] : form.tools.filter((n) => n !== tool.name); }), tool.label)));
    }));
    const kbs = meta.kbs.filter((kb) => kb.id !== existing?.kb_id);
    clear(right,
      !existing ? h('section', { class: 'panel glass' }, h('h3', {}, icon('spark', 16), t('team.vorlage'), h('small', {}, t('team.setztRolleWerkzeugeUnd'))),
        h('div', { class: 'role-picker' }, Object.entries(meta.roles).map(([k, r]) => h('button', { type: 'button', class: `role-opt ${form.preset === k ? 'active' : ''}`, onClick: () => applyRole(k) },
          icon(r.icon, 18), h('strong', {}, r.label), h('small', {}, r.description))))) : null,
      h('section', { class: 'panel glass' }, h('h3', {}, icon('user', 16), t('team.nameUndRolle')),
        h('div', { class: 'two-cols' }, h('label', { class: 'field' }, h('span', { class: 'field-label' }, t('team.name')), name), h('label', { class: 'field' }, h('span', { class: 'field-label' }, t('team.rolle')), roleInput)),
        h('div', { class: 'name-row' }, h('span', { class: 'muted small' }, t('team.vorschlaege')), (meta.roles[form.preset]?.names || meta.roles.eigene.names).map((n) => h('button', { type: 'button', onClick: () => { form.name = n; drawPreview(); drawForm(); } }, n)))),
      h('section', { class: 'panel glass' }, h('h3', {}, icon('heart', 16), t('team.persoenlichkeit')), traits,
        h('label', { class: 'field' }, personality),
        h('label', { class: 'field' }, h('span', { class: 'field-label' }, t('team.aufgabenbereichUndRegeln')), instructions)),
      h('section', { class: 'panel glass' }, h('h3', {}, icon('cpu', 16), t('team.woRechnetDerMitarbeiter')), runtime,
        h('p', { class: 'muted small' }, form.runtime === 'lokal' ? t('team.lokalAufDeinemRechner')
          : form.runtime === 'api' ? t('team.ueberEinenCloudAnbieter')
            : t('team.lokalWennDerRechner')),
        form.runtime !== 'api' ? h('label', { class: 'field' }, h('span', { class: 'field-label' }, t('team.lokalesModell')), localSel,
          h('span', { class: 'field-help' }, t('team.jederMitarbeiterKannSein'),
            h('a', { href: '#/lokal' }, t('team.laborLokaleKI')), (meta.local_models || []).length ? '.' : t('team.dortZuerstEinModell'))) : null,
        form.runtime !== 'lokal' ? h('label', { class: 'field' }, h('span', { class: 'field-label' }, form.runtime === 'auto' ? t('team.apiModellWennDer') : t('team.modell')), modelSel) : null,
        h('label', { class: 'field' }, h('span', { class: 'field-label' }, t('team.zeitbudgetWennNichtsGesagt')), hours)),
      h('section', { class: 'panel glass' }, h('h3', {}, icon('tool', 16), t('team.werkzeuge2'), h('small', {}, t('team.ausgewaehlt', { toolsCount: form.tools.length }))), toolGroups),
      connectorPanel(),
      h('section', { class: 'panel glass' }, h('h3', {}, icon('book', 16), t('team.datenbank')),
        h('p', { class: 'muted small' }, existing?.kb ? t('team.eigeneDatenbankAES256', { name: existing.kb.name, documents: existing.kb.documents })
          : t('team.beimAnlegenBekommtDer')),
        kbs.length ? h('div', { class: 'field' }, h('span', { class: 'field-label' }, t('team.zusaetzlichLesenDarfEr')),
          h('div', { class: 'tool-group' }, kbs.map((kb) => h('label', {}, check(() => form.kb_ids.includes(kb.id), (on) => { form.kb_ids = on ? [...form.kb_ids, kb.id] : form.kb_ids.filter((x) => x !== kb.id); }), kb.name)))) : null),
      h('section', { class: 'panel glass' }, h('h3', {}, icon('telegram', 16), t('team.telegramUndAuftraege')),
        h('label', { class: 'field' }, h('span', { class: 'field-label' }, t('team.stichwoerter')), keywords, h('span', { class: 'field-help' }, t('team.nachrichtenMitDiesenWoertern'))),
        h('label', { class: 'switch-row' }, h('span', {}, t('team.rechercheauftraegeAnnehmen'), h('small', {}, t('team.personenFirmenDomainsUnd'))), check(() => !!form.settings.missions, (on) => { form.settings.missions = on; })),
        h('label', { class: 'switch-row' }, h('span', {}, t('team.berichtePerTelegram'), h('small', {}, t('team.berichtUndAkteAls'))), check(() => !!form.settings.telegram_reports, (on) => { form.settings.telegram_reports = on; })),
        existing ? h('label', { class: 'switch-row' }, h('span', {}, t('team.aktiv'), h('small', {}, t('team.pausierteMitarbeiterNehmenKeine'))), check(() => form.enabled, (on) => { form.enabled = on; })) : null),
      h('section', { class: 'panel glass' }, h('h3', {}, icon('sunrise', 16), t('team.tagesroutine')),
        h('label', { class: 'field' }, routine), h('label', { class: 'field' }, h('span', { class: 'field-label' }, t('team.rhythmus')), rhythm),
        h('p', { class: 'muted small' }, t('team.laeuftEinmalAmTag'))),
      h('div', { class: 'tm-row-actions' },
        h('button', { class: 'btn primary', type: 'button', onClick: save }, icon('check', 15), existing ? t('common.save') : t('team.createName', { name: form.name || t('team.mitarbeiter') })),
        h('a', { class: 'btn', href: existing ? `#/team/${existing.id}` : '#/team' }, t('common.cancel')),
        existing ? h('button', { class: 'btn danger', type: 'button', onClick: remove }, icon('trash', 15), t('team.entfernen')) : null));
  }

  // Konnektoren (0.82.0): verbundene Dienste fest zuteilen – der Mitarbeiter sieht und nutzt dann genau diese
  function connectorPanel() {
    const conns = meta.connectors || { connected: [], catalog: [] };
    const chosen = form.settings.connectors || [];
    const toggle = (id) => {
      const list = form.settings.connectors || [];
      form.settings = { ...form.settings, connectors: list.includes(id) ? list.filter((x) => x !== id) : [...list, id] };
      drawForm();
    };
    const have = new Set(conns.connected.map((c) => c.type));
    const wanted = (meta.roles[form.preset]?.connectors || []).filter((item) => !have.has(item));
    const byType = Object.fromEntries(conns.catalog.map((c) => [c.type, c]));
    const who = form.name || t('team.derMitarbeiter');
    return h('section', { class: 'panel glass', id: 'konnektoren' },
      h('h3', {}, icon('plug', 16), t('team.konnektoren'), h('small', {}, chosen.length ? t('team.assignedCount', { n: chosen.length }) : t('team.keineFestZugeteilt'))),
      h('p', { class: 'muted small' }, t('team.diensteDieSelbstNutzen', { who })
        + t('team.zugangsdatenBleibenVerschluesseltIm')
        + (chosen.length ? t('team.dasWerkzeugKonnektorKommt') : t('team.ohneAuswahlGiltWie'))),
      conns.connected.length ? h('div', { class: 'conn-pick' }, conns.connected.map((c) => {
        const on = chosen.includes(c.id);
        return h('button', { type: 'button', class: `conn-opt ${on ? 'active' : ''}`, 'aria-pressed': String(on), onClick: () => toggle(c.id) },
          brandIcon(c.icon, 30), h('span', {}, h('strong', {}, c.name), h('small', {}, `${c.service}${c.enabled ? '' : t('team.aus')}`)),
          h('i', { class: 'conn-check' }, icon('check', 12)));
      })) : h('p', { class: 'muted small' }, t('team.nochKeineKonnektorenVerbunden')),
      wanted.length ? [h('span', { class: 'field-label' }, t('team.passtZuNochNicht', { v1: meta.roles[form.preset]?.label || t('team.dieserRolle') })),
        h('div', { class: 'conn-pick' }, wanted.filter((item) => byType[item]).map((item) => h('a', { class: 'conn-opt suggest', href: `#/skills/konnektor/${item}` },
          brandIcon(byType[item].icon, 30), h('span', {}, h('strong', {}, byType[item].name), h('small', {}, t('team.verbindenUnterSkills'))), icon('plus', 16))))] : null);
  }

  async function save() {
    const body = { ...form, keywords: form.keywords.split(',').map((k) => k.trim()).filter(Boolean) };
    try {
      const saved = existing ? await put(`/team/agents/${existing.id}`, body) : await post('/team/agents', body);
      toast(existing ? t('team.gespeichert') : t('team.istJetztImTeam', { name: saved.name }));
      navigate(`#/team/${saved.id}`);
    } catch (error) { toast(error.message, 'error'); }
  }
  async function remove() {
    if (!await confirmDialog(`${existing.name} entfernen?`, t('team.aktenBleibenErhaltenDie'), t('team.entfernen'))) return;
    try { await del(`/team/agents/${existing.id}`); toast(t('team.wurdeEntfernt', { name: existing.name })); navigate('#/team'); } catch (error) { toast(error.message, 'error'); }
  }

  drawPreview();
  drawStudio();
  drawForm();
  if (/abschnitt=konnektoren/.test(location.hash)) {
    requestAnimationFrame(() => right.querySelector('#konnektoren')?.scrollIntoView({ block: 'start', behavior: 'instant' }));
  }
  page.append(h('div', { class: 'page-head' }, h('div', {},
    h('a', { class: 'link small', href: existing ? `#/team/${existing.id}` : '#/team' }, icon('chevron', 12), existing ? ` ${existing.name}` : t('team.aiTeam2')),
    h('h1', {}, existing ? t('team.editName', { name: existing.name }) : t('team.neuerKIMitarbeiter')),
    h('p', { class: 'muted' }, t('team.avatarGestaltenPersoenlichkeitBeschreiben')))),
  h('div', { class: 'editor' }, studio, right));
  return null;
}
