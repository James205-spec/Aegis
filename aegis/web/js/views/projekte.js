// Projekte des Coding-Agents: ein Projektordner je App (virtuell in Ægis oder ein freigegebener Ordner), Vorschau,
// Localhost zum Testen, Aufgaben, Auto-Modus (Kai arbeitet selbstständig weiter, schreibt Tests, fragt per Telegram),
// Fragen beantworten, Verlauf mit Akten. Anheften bringt das Projekt auf die Startseite.
// i18n: all texts from the catalog
import { api, del, get, patch, post } from '../api.js';
import { navigate, state } from '../app.js';
import { avatar } from '../avatar.js';
import { clear, confirmDialog, dateTime, h, icon, markdown, modal, relTime, toast, whenDropdownsClosed } from '../ui.js';
import { loadTeamCss, minutesLabel, newProjectDialog, progressBar, teamTabs, tint } from './team-parts.js';
import { codePanel, loadTeamPlusCss, syncAvatarPngs } from './team-plus.js';
import { t, tn } from '../i18n.js';

loadTeamCss();
loadTeamPlusCss();
if (!document.getElementById('projekte-css')) {
  document.head.append(h('link', { id: 'projekte-css', rel: 'stylesheet', href: '/static/css/projekte.css' }));
}

export async function renderProjekte(main, parts) {
  const page = h('div', { class: 'page wide projekte' });
  clear(main, page);
  if (parts[0]) return detailView(page, parts[0]);
  return listView(page);
}

/** Kleine Vorschau als Kachelbild: die App selbst, verkleinert und ohne Klicks. */
function thumb(project) {
  if (!project.preview_url) {
    return h('div', { class: 'pj-thumb empty' }, icon('code', 26), h('small', {}, project.files ? t('projects.dateien', { files: project.files }) : t('projects.empty')));
  }
  return h('div', { class: 'pj-thumb' }, h('iframe', { src: project.preview_url, loading: 'lazy', tabindex: '-1', title: t('projects.vorschau', { name: project.name }), sandbox: 'allow-scripts', 'aria-hidden': 'true' }));
}

function badges(project) {
  return [
    project.running ? h('span', { class: 'pj-badge live' }, h('i', { class: 'tm-dot ok' }), project.running.auto ? t('projects.autoRundeLaeuft') : t('projects.kaiArbeitet')) : null,
    project.auto ? h('span', { class: 'pj-badge auto' }, icon('refresh', 11), tn('projects.autoRunde', project.rounds)) : null,
    project.paused ? h('span', { class: 'pj-badge warn', title: project.paused }, icon('pause', 11), t('widgets.agentStatus.pausiert')) : null,
    project.live?.running ? h('span', { class: 'pj-badge live' }, icon('globe', 11), t('projects.localhostAn')) : null,
    project.last_tests ? h('span', { class: `pj-badge ${project.last_tests.ok ? 'ok' : 'bad'}` }, icon(project.last_tests.ok ? 'check' : 'alert', 11),
      `${project.last_tests.bestanden}/${project.last_tests.bestanden + project.last_tests.fehlgeschlagen} Tests`) : null,
    project.open_questions ? h('span', { class: 'pj-badge warn' }, icon('chat', 11), tn('projects.frage', project.open_questions)) : null,
    project.folder ? h('span', { class: 'pj-badge', title: project.folder }, icon('folder', 11), t('projects.ordner')) : null,
  ];
}

export function projectCard(project, { compact = false } = {}) {
  return h('a', { class: `pj-card glass ${compact ? 'compact' : ''}`, href: `#/projekte/${project.id}`, style: tint(project.agent?.avatar) },
    thumb(project),
    h('div', { class: 'pj-card-body' },
      h('div', { class: 'pj-card-head' }, project.agent ? avatar(project.agent.avatar, { size: 26 }) : null, h('strong', {}, project.name),
        project.pinned ? h('span', { class: 'pj-pin', title: t('projects.aufDerStartseite') }, icon('star', 12)) : null),
      !compact && project.description ? h('p', {}, project.description) : null,
      h('div', { class: 'pj-badges' }, badges(project)),
      h('small', { class: 'muted' }, t('projects.dateienGeaendert', { files: project.files, updated_at: relTime(project.updated_at) }))));
}

async function listView(page) {
  const grid = h('div', { class: 'pj-grid' });
  async function load() {
    const list = await get('/team/projekte');
    clear(grid, list.length ? list.map((p) => projectCard(p)) : h('div', { class: 'tm-empty glass', style: { 'grid-column': '1 / -1' } }, icon('code', 28),
      h('strong', {}, t('projects.nochKeineProjekte')),
      h('span', {}, t('projects.einProjektIstEin')),
      h('button', { class: 'btn primary', type: 'button', onClick: newProjectDialog }, icon('plus', 15), t('projects.neuesProjekt'))));
  }
  page.append(
    teamTabs('projekte'),
    h('div', { class: 'page-head' }, h('div', {}, h('h1', {}, t('projects.projekte')),
      h('p', { class: 'muted' }, t('projects.projektordnerDeinesCodingAgents'))),
    h('div', { class: 'tm-row-actions' }, h('button', { class: 'btn primary', type: 'button', onClick: newProjectDialog }, icon('plus', 15), t('projects.neuesProjekt')))),
    grid);
  await load();
  const timer = setInterval(() => { if (page.isConnected && document.visibilityState === 'visible') whenDropdownsClosed(() => load().catch(() => {})); }, 20000);
  return () => clearInterval(timer);
}


async function detailView(page, id) {
  let p = await get(`/team/projekte/${id}`);
  let liveInfo = null;
  const body = h('div', {});
  syncAvatarPngs(p.agent ? [p.agent] : []);

  async function reload() {
    p = await get(`/team/projekte/${id}`);
    if (page.isConnected) draw();
  }
  async function act(fn, message) {
    try { const result = await fn(); if (message) toast(message); await reload(); return result; } catch (error) { toast(error.message, 'error'); return null; }
  }

  // --- Kopf ------------------------------------------------------------------------------------------------------------
  function hero() {
    const agent = p.agent || { name: 'Kai', avatar: {} };
    return h('section', { class: 'pj-hero glass', style: tint(agent.avatar) },
      h('a', { class: 'link small back', href: '#/projekte' }, icon('chevron', 12), t('projects.projekte2')),
      h('div', { class: 'pj-hero-main' },
        avatar(agent.avatar, { size: 64, status: p.running ? 'arbeitet' : '' }),
        h('div', {}, h('div', { class: 'akte-label' }, icon('code', 13), t('projects.projekt'), p.folder ? h('span', { class: 'tm-kind', title: p.folder }, icon('folder', 11), p.folder) : h('span', { class: 'tm-kind' }, t('projects.virtuellerOrdnerInGis'))),
          h('h1', {}, p.name),
          h('p', { class: 'muted' }, p.description || t('projects.bautDiesesProjekt', { name: agent.name })),
          h('div', { class: 'pj-badges' }, badges(p)))),
      h('div', { class: 'akte-actions' },
        h('button', { class: 'btn', type: 'button', onClick: () => act(() => patch(`/team/projekte/${id}`, { pinned: !p.pinned }), p.pinned ? t('projects.vonDerStartseiteGeloest') : t('projects.aufDerStartseiteAngeheftet')) }, icon('star', 15), p.pinned ? t('projects.loesen') : t('projects.aufStartseiteAnheften')),
        h('button', { class: 'btn', type: 'button', onClick: openChat }, icon('chat', 15), t('projects.mitChatten', { name: agent.name })),
        h('a', { class: 'btn', href: `/api/team/code/${encodeURIComponent(p.workspace)}/zip?name=${encodeURIComponent(p.name)}` }, icon('download', 15), t('projects.alsZIP')),
        h('button', { class: 'btn', type: 'button', onClick: editProject }, icon('edit', 15)),
        h('button', { class: 'btn danger', type: 'button', onClick: remove }, icon('trash', 15))),
      p.running ? runningBanner(p.running, agent) : null);
  }
  function runningBanner(task, agent) {
    const last = task.steps?.[task.steps.length - 1];
    return h('div', { class: 'pj-running' },
      h('div', {}, h('strong', {}, `${t('projects.nameWorking', { name: agent.name })}${task.auto ? t('projects.imAutoModus') : ''}`), h('span', { class: 'muted small' }, t('projects.seit', { target: task.target, minutesLabel: minutesLabel(Math.round(task.used_minutes)), v3: task.stopping ? (task.stop_mode === 'abbrechen' ? t('projects.wirdAbgebrochen') : t('projects.schliesstGeradeAb')) : '' }))),
      progressBar(task),
      last ? h('small', { class: 'muted' }, last.text) : null,
      h('div', { class: 'tm-row-actions' },
        task.stopping ? null : h('button', { class: 'btn small', type: 'button', onClick: () => act(() => post(`/team/tasks/${task.id}/stop`, { cancel: false }), t('projects.schliesstJetztAbUnd', { name: agent.name })) }, icon('check', 12), t('projects.jetztAbschliessen')),
        h('button', { class: 'btn small danger-ghost', type: 'button', onClick: () => act(() => post(`/team/tasks/${task.id}/stop`, { cancel: true }), t('projects.aufgabeAbgebrochen')) }, icon('x', 12), t('common.cancel'))));
  }

  // --- Neue Aufgabe -----------------------------------------------------------------------------------------------------
  function taskBox() {
    const text = h('textarea', { rows: 3, placeholder: t('projects.wasSollAlsNaechstes', { v1: p.agent?.name || 'Kai' }) });
    const send = async () => {
      if (!text.value.trim()) { text.focus(); return; }
      const task = await act(() => post(`/team/projekte/${id}/aufgabe`, { instruction: text.value }), t('projects.hatDieAufgabeUebernommen', { v1: p.agent?.name || 'Kai' }));
      if (task) text.value = '';
    };
    text.addEventListener('keydown', (e) => { if (e.key === 'Enter' && (e.metaKey || e.ctrlKey)) send(); });
    return h('section', { class: 'panel glass pj-task' }, h('h3', {}, icon('send', 15), t('projects.neueAufgabe')),
      text, h('div', { class: 'pj-task-row' }, h('small', { class: 'muted' }, t('projects.ohneZeitlimitKaiArbeitet')),
        h('button', { class: 'btn primary', type: 'button', onClick: send }, icon('send', 14), t('projects.beauftragen'))));
  }

  // --- Localhost --------------------------------------------------------------------------------------------------------
  function livePanel() {
    const panel = h('section', { class: 'panel glass pj-live' });
    const command = h('input', { type: 'text', placeholder: t('projects.automatischZBNpm'), value: p.command || '' });
    let frame = null;
    function paint() {
      const info = liveInfo || { ...p.live, url: p.live_url, allowed: true };
      const on = info.running || info.mode === 'static';
      const url = info.url || p.live_url;
      const addr = `${location.origin}${url}`;
      frame = on ? h('iframe', { class: 'pj-live-frame', src: url, title: t('projects.localhost', { name: p.name }), sandbox: 'allow-scripts allow-forms allow-modals allow-popups allow-downloads' }) : null;
      clear(panel,
        h('h3', {}, icon('globe', 15), t('projects.localhost2'), h('small', {}, info.running ? t('projects.laeuftPort', { port: info.port }) : info.mode === 'static' ? t('projects.statischeSeite') : info.mode === 'server' ? t('projects.serverBereitZumStart') : '')),
        h('div', { class: 'pj-urlbar' },
          h('span', { class: `tm-dot ${on ? 'ok' : 'off'}` }),
          h('input', { type: 'text', readonly: true, value: on ? addr : t('projects.nichtGestartet'), 'aria-label': t('projects.adresse'), onFocus: (e) => e.target.select() }),
          on ? h('button', { class: 'icon-btn', type: 'button', title: t('projects.neuLaden'), onClick: () => { if (frame) frame.src = url; } }, icon('refresh', 15)) : null,
          on ? h('a', { class: 'icon-btn', href: url, target: '_blank', rel: 'noopener', title: t('projects.imNeuenTabAuch') }, icon('external', 15)) : null),
        frame || h('div', { class: 'pj-live-empty' }, icon('globe', 26),
          h('p', {}, info.error || (info.mode === 'none' || !p.files ? t('projects.nochKeineAppIm') : t('projects.starteDenTestserverUm')))),
        info.allowed === false ? h('p', { class: 'muted small' }, t('projects.testserverSindInDen')) : null,
        h('div', { class: 'pj-live-row' },
          info.running ? h('button', { class: 'btn', type: 'button', onClick: () => live('stop') }, icon('stop', 14), t('projects.stoppen'))
            : h('button', { class: 'btn primary', type: 'button', onClick: () => live('start') }, icon('play', 14), info.mode === 'static' ? t('projects.neuLaden') : t('projects.serverStarten')),
          h('label', { class: 'pj-cmd' }, h('span', {}, t('projects.startbefehl')), command),
          h('button', { class: 'btn small', type: 'button', onClick: saveCommand }, t('projects.uebernehmen'))),
        info.log?.length ? h('details', { class: 'pj-log', open: Boolean(info.error) }, h('summary', {}, icon('list', 12), t('projects.protokollZeilen', { logCount: info.log.length })),
          h('pre', {}, info.log.slice(-60).join('\n'))) : null);
    }
    async function live(action) {
      clear(panel.querySelector('.pj-live-row') || panel, h('span', { class: 'muted small' }, action === 'start' ? t('projects.starteBisZu25') : t('projects.stoppe')));
      try { liveInfo = await post(`/team/projekte/${id}/live/${action}`); } catch (error) { toast(error.message, 'error'); }
      paint();
    }
    async function saveCommand() {
      await act(() => patch(`/team/projekte/${id}`, { command: command.value }), command.value ? t('projects.startbefehlGespeichert') : t('projects.startbefehlWirdWiederErkannt'));
    }
    get(`/team/projekte/${id}/live`).then((info) => { liveInfo = info; if (panel.isConnected) paint(); }).catch(() => {});
    paint();
    return panel;
  }

  // --- Auto-Modus -------------------------------------------------------------------------------------------------------
  function autoPanel() {
    const box = h('input', { type: 'checkbox', checked: p.auto });
    const goal = h('textarea', { rows: 3, placeholder: t('projects.zielZBDie') }, p.goal || '');
    box.addEventListener('change', () => act(() => patch(`/team/projekte/${id}`, { auto: box.checked, goal: goal.value }),
      box.checked ? t('projects.autoModusAnLegt', { v1: p.agent?.name || 'Kai' }) : t('projects.autoModusAus')));
    return h('section', { class: `panel glass pj-auto ${p.auto ? 'on' : ''}` },
      h('div', { class: 'pj-auto-head' }, h('h3', {}, icon('refresh', 15), t('projects.autoModus')), h('label', { class: 'switch' }, box, h('i'))),
      h('p', { class: 'muted small' }, t('projects.hatFreieHandEr', { v1: p.agent?.name || 'Kai' })),
      h('label', { class: 'field' }, h('span', { class: 'field-label' }, t('projects.ziel')), goal),
      h('div', { class: 'pj-auto-row' },
        h('button', { class: 'btn small', type: 'button', onClick: () => act(() => patch(`/team/projekte/${id}`, { goal: goal.value }), t('projects.gespeichert')) }, t('projects.zielSpeichern'))),
      h('div', { class: 'pj-auto-stats' },
        h('div', {}, h('b', {}, p.rounds), h('span', {}, t('projects.runden'))),
        h('div', {}, h('b', {}, p.history.filter((x) => x.auto && x.ok).length), h('span', {}, t('projects.worked'))),
        h('div', {}, h('b', {}, p.last_round_at ? relTime(p.last_round_at) : '–'), h('span', {}, t('projects.letzteRunde')))),
      p.paused ? h('p', { class: 'error-line small' }, icon('pause', 13), p.paused) : null);
  }

  // --- Fragen -----------------------------------------------------------------------------------------------------------
  function questionsPanel() {
    if (!p.questions.length) return null;
    return h('section', { class: 'panel glass pj-questions' }, h('h3', {}, icon('chat', 15), t('projects.fragenVon'), p.agent?.name || 'Kai',
      h('small', {}, p.open_questions ? t('projects.openCount', { n: p.open_questions }) : t('projects.alleBeantwortet'))),
    p.questions.map((q) => {
      if (q.answer) return h('div', { class: 'pj-q done' }, h('p', {}, h('strong', {}, q.question)), h('p', { class: 'small' }, icon('check', 11), ' ', q.answer), h('small', { class: 'muted' }, relTime(q.answered_at)));
      const input = h('textarea', { rows: 2, placeholder: t('projects.antwort') });
      return h('div', { class: 'pj-q open' }, h('p', {}, h('strong', {}, q.question)),
        h('small', { class: 'muted' }, `${relTime(q.asked_at)}${q.via_telegram ? t('projects.auchPerTelegramDort') : ''}`),
        input, h('button', { class: 'btn small primary', type: 'button', onClick: () => act(() => post(`/team/fragen/${q.id}/antwort`, { text: input.value }), t('projects.dankeDieAntwortKommt')) }, icon('send', 12), t('projects.antworten')));
    }));
  }

  // --- Tests ------------------------------------------------------------------------------------------------------------
  function testsPanel() {
    const out = h('div', {});
    const tests = p.last_tests;
    async function runTests(button) {
      button.disabled = true;
      clear(out, h('p', { class: 'muted small' }, t('projects.testsLaufen')));
      try {
        const result = await post(`/team/projekte/${id}/tests`);
        clear(out, result.laeufe.map((r) => h('details', { class: `pj-test ${r.ok ? 'ok' : 'bad'}` },
          h('summary', {}, icon(r.ok ? 'check' : 'alert', 13), h('strong', {}, r.art), h('span', {}, t('projects.gruenRotS', { bestanden: r.bestanden, fehlgeschlagen: r.fehlgeschlagen, sekunden: r.sekunden }))),
          h('pre', {}, r.ausgabe))));
        p.last_tests = result;
      } catch (error) { clear(out, h('p', { class: 'error-line small' }, icon('alert', 13), error.message)); }
      button.disabled = false;
    }
    return h('section', { class: 'panel glass pj-tests' }, h('h3', {}, icon('check', 15), t('projects.tests')),
      tests ? h('div', { class: `pj-test-sum ${tests.ok ? 'ok' : 'bad'}` }, h('b', {}, `${tests.bestanden}/${tests.bestanden + tests.fehlgeschlagen}`), h('span', {}, tests.ok ? t('projects.alleGruen') : t('projects.testsFailed', { n: tests.fehlgeschlagen })))
        : h('p', { class: 'muted small' }, p.tests.length ? t('projects.gefunden', { tests: p.tests.join(', ') }) : t('projects.nochKeineTestsKai')),
      out,
      p.tests.length ? h('button', { class: 'btn small', type: 'button', onClick: (e) => runTests(e.currentTarget) }, icon('play', 12), t('projects.testsAusfuehren')) : null);
  }

  // --- Ordner -----------------------------------------------------------------------------------------------------------
  function folderPanel() {
    const dirInput = h('input', { type: 'file', webkitdirectory: true, multiple: true, hidden: true });
    const zipInput = h('input', { type: 'file', accept: '.zip,application/zip', hidden: true });
    async function upload(files) {
      if (!files.length) return;
      const form = new FormData();
      for (const file of files) {
        form.append('files', file, file.name);
        form.append('paths', file.webkitRelativePath || file.name);
      }
      const result = await act(() => api(`/team/projekte/${id}/hochladen`, { method: 'POST', form }));
      if (result) toast(t('projects.dateienUebernommen', { uebernommen: result.uebernommen, v2: result.uebersprungen ? t('projects.uebersprungenVerstecktAbhaengigkeitenZu', { uebersprungen: result.uebersprungen }) : '' }));
    }
    dirInput.addEventListener('change', () => upload([...dirInput.files]));
    zipInput.addEventListener('change', () => upload([...zipInput.files]));
    return h('section', { class: 'panel glass pj-folder' }, h('h3', {}, icon('folder', 15), t('projects.projektordner')),
      p.folder ? h('p', { class: 'small' }, t('projects.verbundenMit'), h('code', {}, p.folder), t('projects.vorJederAufgabeLiest'))
        : h('p', { class: 'muted small' }, t('projects.virtuellerOrdnerInGis2')),
      h('div', { class: 'tm-row-actions' },
        h('button', { class: 'btn small', type: 'button', onClick: () => dirInput.click() }, icon('upload', 12), t('projects.ordnerHochladen')),
        h('button', { class: 'btn small', type: 'button', onClick: () => zipInput.click() }, icon('upload', 12), t('projects.zipHochladen')),
        p.folder ? h('button', { class: 'btn small', type: 'button', onClick: () => act(() => post(`/team/projekte/${id}/ordner/einlesen`), t('projects.ordnerEingelesen')) }, icon('refresh', 12), t('projects.einlesen')) : null,
        p.folder ? h('button', { class: 'btn small', type: 'button', onClick: () => act(() => post(`/team/projekte/${id}/ordner/schreiben`), t('projects.inDenOrdnerGeschrieben')) }, icon('download', 12), t('projects.zurueckschreiben')) : null),
      dirInput, zipInput);
  }

  // --- Verlauf ----------------------------------------------------------------------------------------------------------
  function historyPanel() {
    if (!p.history.length && !p.tasks.length) return null;
    return h('section', { class: 'panel glass pj-history' }, h('h3', {}, icon('clock', 15), t('projects.verlauf'), h('small', {}, t('projects.aufgabenUndRunden', { historyCount: p.history.length }))),
      h('ol', { class: 'pj-timeline' }, p.history.map((x) => h('li', { class: x.ok ? 'ok' : 'bad' },
        h('i', {}, icon(x.ok ? 'check' : 'x', 11)),
        h('div', {}, h('div', { class: 'pj-tl-head' }, x.auto ? h('span', { class: 'pj-badge auto' }, 'Auto') : null, h('strong', {}, x.title), h('time', {}, dateTime(x.ts))),
          x.summary ? h('p', { class: 'small' }, x.summary) : null,
          h('div', { class: 'pj-tl-meta' },
            x.tests ? h('span', { class: x.tests.ok ? 'ok' : 'bad' }, t('projects.tests2', { bestanden: x.tests.bestanden, v2: x.tests.bestanden + x.tests.fehlgeschlagen })) : null,
            x.akte_id ? h('a', { href: `#/akten/${x.akte_id}` }, t('projects.akteMitArbeitsbericht'), icon('chevron', 10)) : null))))));
  }

  function notesPanel() {
    if (!p.notes) return null;
    return h('details', { class: 'panel glass pj-notes' }, h('summary', {}, icon('notes', 15), h('strong', {}, 'PROJEKT.md'), h('small', { class: 'muted' }, t('projects.kaisStandIdeenUnd'))),
      h('div', { class: 'md small', html: markdown(p.notes) }));
  }

  async function openChat() {
    try { const { conversation_id: conv } = await post(`/team/projekte/${id}/chat`); navigate(`#/chat/${conv}`); } catch (error) { toast(error.message, 'error'); }
  }
  function editProject() {
    const name = h('input', { type: 'text', value: p.name, maxlength: 80 });
    const text = h('textarea', { rows: 3 }, p.description || '');
    const folder = h('input', { type: 'text', value: p.folder || '', placeholder: t('projects.leerVirtuellerOrdner') });
    const admin = state.user?.role === 'admin';
    modal({
      title: t('projects.projektBearbeiten'),
      body: h('div', { class: 'editor-form' }, h('label', { class: 'field' }, h('span', { class: 'field-label' }, t('projects.name')), name),
        h('label', { class: 'field' }, h('span', { class: 'field-label' }, t('projects.beschreibung')), text),
        admin ? h('label', { class: 'field' }, h('span', { class: 'field-label' }, t('projects.ordnerAufDemGis')), folder) : null),
      actions: [{ label: t('common.cancel') }, { label: t('common.save'), kind: 'primary', run: () => act(() => patch(`/team/projekte/${id}`, { name: name.value, description: text.value, ...(admin ? { folder: folder.value } : {}) }), t('projects.gespeichert')) }],
    });
  }
  async function remove() {
    if (!await confirmDialog(t('projects.projektLoeschen'), t('projects.wirdMitAllenDateien', { name: p.name }))) return;
    try { await del(`/team/projekte/${id}`); toast(t('projects.projektGeloescht')); navigate('#/projekte'); } catch (error) { toast(error.message, 'error'); }
  }

  // Eingaben, Localhost und Dateivorschau bleiben beim Auffrischen stehen (kein Neuladen der laufenden App)
  let taskEl = null;
  let liveEl = null;
  let filesEl = null;
  let filesSig = null;
  function draw() {
    taskEl = taskEl || taskBox();
    const sig = (p.file_list || []).map((f) => `${f.path}:${f.size}`).join('|');
    if (!liveEl || (sig !== filesSig && !liveInfo?.running)) liveEl = livePanel();
    if (sig !== filesSig) {
      filesSig = sig;
      filesEl = p.file_list?.length ? codePanel({ ...p, files: p.file_list }, { title: p.name }) : null;
    }
    clear(body, hero(),
      h('div', { class: 'pj-layout' },
        h('div', { class: 'pj-main' }, taskEl, liveEl, filesEl, historyPanel()),
        h('aside', { class: 'pj-side' }, autoPanel(), questionsPanel(), testsPanel(), folderPanel(), notesPanel())));
  }
  draw();
  page.append(body);
  // Auffrischen, solange Kai arbeitet – nicht beim Tippen
  const timer = setInterval(() => {
    if (!page.isConnected || document.visibilityState !== 'visible') return;
    const typing = ['INPUT', 'TEXTAREA', 'SELECT'].includes(document.activeElement?.tagName);
    const drafts = [...page.querySelectorAll('.pj-q textarea, .pj-auto textarea')].some((item) => item.value !== item.defaultValue);
    if (typing || drafts || document.querySelector('.overlay')) return;
    if (p.running || p.auto) whenDropdownsClosed(() => reload().catch(() => {}));
  }, 12000);
  return () => clearInterval(timer);
}
