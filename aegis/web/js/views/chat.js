// Chat: gestreamte Antwort mit Schreib-Animation, daneben der Arbeitsbereich („Mein Tag“ und „Diese Antwort“).
// i18n: all texts from the catalog
import { api, del, get, patch, post, streamMessage, watchMessage } from '../api.js';
import { refreshConversations, state } from '../app.js';
import { bytes, chartCard, clear, compact, duration, h, icon, isoDateLabel, markdown, modal, num, orb, promptDialog, toast, whenLabel, zoomK } from '../ui.js';
import { check as checkDrops, dropChips } from '../drops.js';
import { install, installMode, isTouch } from '../pwa.js';
import { localNotice } from '../push.js';
import { Recorder, micErrorText, micSupported, speaker, transcribe, voiceStatus } from '../voice.js';
import { avatar as agentAvatar } from '../avatar.js';
import { loadTeamCss } from './team-parts.js';
import { previewCard } from './team-plus.js';
import { liveBand, zugriffCard } from '../zugriff.js';
import { maskOverride } from '../ueberschreibung.js';
import { feedbackButtons } from '../feedback.js';
import { announce } from '../zugang.js';
import { locale, sourceText, t, tn, tNodes } from '../i18n.js';

// Feste Reihenfolge und feste Farben je Kategorie (siehe --series-* in app.css).
const SEGMENTS = [
  { key: 'system' },
  { key: 'tools' },
  { key: 'history' },
  { key: 'user' },
  { key: 'knowledge' },
  { key: 'tool_results' },
  { key: 'answer' },
];
const TOOL_ICONS = {
  seitenleiste: 'settings', search_knowledge: 'search', werkzeuge_laden: 'layers', list_knowledge_bases: 'layers', read_document: 'doc', create_todo: 'tasks',
  list_todos: 'tasks', update_todo: 'tasks', list_colleagues: 'users', save_note: 'notes', search_notes: 'notes',
  create_reminder: 'bell', notify_user: 'bell', calculate: 'calc', date_calculate: 'calendar', create_file: 'file',
  fetch_webpage: 'globe', web_search: 'globe', send_telegram_message: 'telegram', send_email: 'mail', load_skill: 'spark',
  create_skill: 'spark', create_chart: 'chart', create_calendar_event: 'calendar', remember: 'memory', forget: 'memory',
  search_conversations: 'chat', read_attachment: 'clip', analyze_table: 'table', schedule_task: 'clock',
  list_scheduled_tasks: 'clock', cancel_scheduled_task: 'clock', osint_domain: 'globe', osint_company: 'building',
  osint_ip: 'server', osint_sanctions: 'scale', osint_file_metadata: 'file', osint_report: 'doc', osint_dossiers: 'folder',
  osint_dossier_read: 'folder', osint_dossier_create: 'folder', osint_dossier_add: 'folder',
  whatsapp_contacts: 'users', whatsapp_contact: 'user', whatsapp_search: 'search', whatsapp_overview: 'heart',
  whatsapp_my_profile: 'user', whatsapp_draft: 'pen',
};
const PROVIDER_NAMES = { mistral: 'Mistral AI', openai: 'OpenAI', anthropic: 'Anthropic' };  // custom/demo: catalog chat.provider.<id>
const providerName = (id) => PROVIDER_NAMES[id] || (['custom', 'demo'].includes(id) ? t(`chat.provider.${id}`) : id);
// Befehle für das „/“-Menü. Jeder Befehl gehört zu einem Tool und erscheint nur, wenn es verfügbar ist.
const COMMANDS = [
  { key: 'web', tool: 'web_search', icon: 'globe', },
  { key: 'merken', tool: 'remember', icon: 'memory', },
  { key: 'auftrag', tool: 'schedule_task', icon: 'clock', },
  { key: 'diagramm', tool: 'create_chart', icon: 'chart', },
  { key: 'aufgabe', tool: 'create_todo', icon: 'tasks', },
  { key: 'firma', tool: 'osint_company', icon: 'building', },
  { key: 'domain', tool: 'osint_domain', icon: 'globe', },
  { key: 'akte', tool: 'osint_dossier_create', icon: 'folder', },
  { key: 'whatsapp', tool: 'whatsapp_overview', icon: 'heart', },
  { key: 'entwurf', tool: 'whatsapp_draft', icon: 'pen', },
  { key: 'termin', tool: 'create_calendar_event', icon: 'calendar', },
];
const FILE_ICONS = { pdf: 'doc', pptx: 'slides', ics: 'calendar', png: 'chart', csv: 'table', xlsx: 'table' };
// Tool names in the interface language: the server sends the German label; a standard label (the one in the catalog)
// is translated via tool.<name>, a special one (e.g. "Firmenwissen vorab durchsucht") stays as sent until L4.
const toolLabel = (name, label) => (label && sourceText(`tool.${name}`) === label ? t(`tool.${name}`) : label || name);
const toolCategory = (category) => t(`toolcat.${category}`, null, category);

const calmMotion = () => window.matchMedia('(prefers-reduced-motion: reduce)').matches;

function argSummary(args) {
  if (!args) return '';
  const value = args.query ?? args.title ?? args.expression ?? args.document ?? args.url ?? args.slug ?? args.filename
    ?? args.recipient ?? args.to ?? args.text ?? args.prompt ?? args.name ?? Object.values(args)[0];
  if (value === undefined || value === null) return '';
  const text = typeof value === 'string' ? value : JSON.stringify(value);
  return text.length > 90 ? `${text.slice(0, 88)}…` : text;
}

const isWeb = (source) => source.kind === 'web';
const webUrl = (source) => (/^https?:\/\//i.test(source.url || '') ? source.url : null);

function sourcePlace(source) {
  if (isWeb(source)) return source.kb_name;
  return `${source.paged ? t('chat.page', { n: source.page }) : t('chat.section', { n: source.page })} · ${source.kb_name}`;
}

function openSource(source) {
  if (isWeb(source)) {
    modal({
      title: t('chat.sourceN', { n: source.n }),
      wide: true,
      body: h('div', { class: 'source-detail' },
        h('div', { class: 'source-head' }, icon('globe', 20),
          h('div', {}, h('strong', {}, source.title), h('span', { class: 'muted' }, `${t('chat.webpage')} · ${source.kb_name}`))),
        source.excerpt ? h('blockquote', { class: 'excerpt' }, source.excerpt) : null,
        h('p', { class: 'muted small' }, t('chat.webHint')),
        webUrl(source) ? h('div', { class: 'row' },
          h('a', { class: 'btn primary', href: webUrl(source), target: '_blank', rel: 'noopener noreferrer' }, icon('external', 16), t('chat.openWebpage'))) : null),
    });
    return;
  }
  const fileUrl = `/api/kb/${source.kb_id}/documents/${source.doc_id}/file${source.paged ? `#page=${source.page}` : ''}`;
  modal({
    title: t('chat.sourceN', { n: source.n }),
    wide: true,
    body: h('div', { class: 'source-detail' },
      h('div', { class: 'source-head' }, icon('file', 20),
        h('div', {}, h('strong', {}, source.title), h('span', { class: 'muted' }, sourcePlace(source)))),
      source.score !== null && source.score !== undefined
        ? h('div', { class: 'relevance' }, h('span', {}, t('chat.similarity')),
          h('div', { class: 'meter' }, h('i', { style: { width: `${Math.round(source.score * 100)}%` } })),
          h('b', {}, `${Math.round(source.score * 100)} %`)) : null,
      h('blockquote', { class: 'excerpt' }, source.excerpt),
      h('p', { class: 'muted small' }, t('chat.docHint')),
      h('div', { class: 'row' },
        h('a', { class: 'btn primary', href: source.url.replace(/^.*#/, '#'), target: '_blank', rel: 'noopener' }, icon('external', 16), t('chat.openPassage')),
        h('a', { class: 'btn', href: fileUrl, target: '_blank', rel: 'noopener' }, icon('file', 16), t('chat.originalFile')))),
  });
}

/** Schließt offenen Fettdruck am Textende, damit beim Schreiben keine Sternchen aufblitzen. */
function tidyPartial(text) {
  const lastLine = text.slice(text.lastIndexOf('\n') + 1);
  return (lastLine.match(/\*\*/g) || []).length % 2 ? `${text}**` : text;
}

/** Lässt die zuletzt geschriebenen Zeichen weich einblenden und setzt die Schreibmarke ans Textende. */
function decorateTail(root) {
  const caret = h('span', { class: 'caret' });
  const walker = document.createTreeWalker(root, NodeFilter.SHOW_TEXT);
  const nodes = [];
  while (walker.nextNode()) if (walker.currentNode.data.trim()) nodes.push(walker.currentNode);
  if (!nodes.length) { root.append(caret); return; }
  const last = nodes[nodes.length - 1];
  const host = last.parentNode.closest('.cite')?.parentNode || last.parentNode;
  let level = 3;
  for (let i = nodes.length - 1; i >= 0 && level > 0; i -= 1) {
    let node = nodes[i];
    if (node.parentNode.closest('.cite')) continue;
    while (level > 0 && node.data.length) {
      const take = Math.min(5, node.data.length);
      const tail = take === node.data.length ? node : node.splitText(node.data.length - take);
      const span = h('span', { class: `fresh f${level}` });
      tail.replaceWith(span);
      span.append(tail);
      level -= 1;
      if (tail === node) break;
    }
  }
  host.append(caret);
}

export async function renderChat(main, conversationId, query = new URLSearchParams()) {
  const view = {
    convId: conversationId, messages: [], models: [], kbs: [], skills: [], tools: [], overview: null,
    model: null, kbFilter: new Set(), attachments: [], live: null, selected: null, alive: true,
    tab: 'day', stick: true, setup: null,
  };

  const [models, kbs, skills, tools, voice] = await Promise.all([get('/models'), get('/kb'), get('/skills'), get('/tools'), voiceStatus(true)]);
  Object.assign(view, { models, kbs, tools, voice, skills: skills.filter((skill) => skill.enabled !== 0 && skill.enabled !== false) });
  // #/chat?modell=ollama:aegis-richtlinien:v1 – z. B. „Im Chat ausprobieren“ nach einem Feintuning
  const wanted = query?.get?.('modell');
  view.model = (wanted && models.find((m) => `${m.provider}:${m.model}` === wanted)) || models.find((m) => m.default) || models[0] || null;
  let title = t('shell.newChat');
  let dossier = null;
  let social = null;
  let agent = null;
  let resume = false;
  if (conversationId) {
    let data;
    try {
      data = await get(`/conversations/${conversationId}`);
    } catch (error) {
      // gemerkter Chat (Rückkehr an die letzte Stelle) gibt es nicht mehr: neuer Chat statt Fehlerseite
      if (error.status === 404) { history.replaceState(null, '', '#/chat'); return renderChat(main, null, query); }
      throw error;
    }
    view.messages = data.messages;
    resume = !!data.running;
    title = data.conversation.title;
    dossier = data.conversation.dossier || null;
    social = data.conversation.social_contact || null;
    agent = data.conversation.agent || null;
    if (agent) loadTeamCss();
    if (view.messages.length) view.tab = 'answer';
  }
  const toolReady = (name) => view.tools.some((tool) => tool.name === name && tool.enabled && !tool.note);

  // --- Gerüst ---------------------------------------------------------------
  const titleEl = h('h1', {}, title);
  const titleBtn = h('button', { class: 'chat-title', type: 'button', title: t('conv.renameTitle'), onClick: () => rename() }, titleEl, icon('edit', 13));
  const scroller = h('div', { class: 'messages', id: 'messages' });
  const thread = h('div', { class: 'thread' });
  const toBottom = h('button', {
    class: 'to-bottom', type: 'button', title: t('chat.toBottom'), hidden: true,
    onClick: () => { view.stick = true; scroller.scrollTo({ top: scroller.scrollHeight, behavior: calmMotion() ? 'auto' : 'smooth' }); },
  }, icon('down', 16));
  scroller.addEventListener('scroll', () => {
    view.stick = scroller.scrollHeight - scroller.scrollTop - scroller.clientHeight < 90;
    toBottom.hidden = view.stick || !view.messages.length;
  });
  const follow = () => { if (view.stick) scroller.scrollTop = scroller.scrollHeight; };

  const chipArc = h('span', { class: 'chip-ring', html: '<svg viewBox="0 0 20 20"><circle class="ring-track" cx="10" cy="10" r="7.5"/><circle class="ring-value" cx="10" cy="10" r="7.5" transform="rotate(-90 10 10)"/></svg>' });
  const chipText = h('span', {}, '0 %');
  const ctxChip = h('button', {
    class: 'ctx-chip', type: 'button',
    onClick: () => {
      if (!chat.classList.contains('rail-hidden') && view.tab === 'answer') { chat.classList.add('rail-hidden'); return; }
      chat.classList.remove('rail-hidden');
      setTab('answer');
    },
  }, chipArc, chipText);
  // Lokal-Modus: sichtbar, dass nichts das Haus verlässt (aegis/localai)
  const localPill = h('a', { class: 'local-pill', href: '#/lokal', title: t('chat.localPill'), hidden: !state.features?.lokal },
    icon('shield', 13), t('chat.local'));
  // Schalter API ↔ Lokal direkt im Chat (nur Administratoren dürfen den Modus wechseln, alle anderen sehen die Plakette)
  const modeBtn = (mode, glyph, label, title) => h('button', {
    type: 'button', role: 'radio', 'data-mode': mode, title, onClick: () => switchMode(mode),
  }, icon(glyph, 13), h('span', {}, label));
  const modeButtons = [
    modeBtn('standard', 'globe', 'API', t('chat.modeApi')),
    modeBtn('lokal', 'shield', t('chat.local'), t('chat.modeLocal')),
  ];
  const modeSwitch = h('div', { class: 'mode-switch', role: 'radiogroup', 'aria-label': t('chat.modeAria') }, modeButtons);
  const paintMode = () => {
    const lokal = !!state.features?.lokal;
    modeSwitch.classList.toggle('is-lokal', lokal);
    modeButtons.forEach((button) => {
      const on = (button.dataset.mode === 'lokal') === lokal;
      button.classList.toggle('active', on);
      button.setAttribute('aria-checked', on ? 'true' : 'false');
    });
  };
  paintMode();
  async function switchMode(mode) {
    if ((mode === 'lokal') === !!state.features?.lokal || modeSwitch.classList.contains('busy')) return;
    if (view.live) { toast(t('chat.waitSwitch')); return; }
    modeSwitch.classList.add('busy');
    try {
      const result = await post('/lokal/modus', { mode, model: '' });
      toast(mode === 'lokal' ? t('chat.localOn', { model: view.models?.find((m) => m.model === result.model)?.label || result.model }) : t('chat.apiOn'), 'ok');
      (result.notes || []).forEach((note) => toast(note));
      state.features = { ...state.features, lokal: mode === 'lokal' };
      paintMode();
      await syncLocalPill();
    } catch (error) {
      toast(error.message, 'error');
    } finally { modeSwitch.classList.remove('busy'); }
  }
  const onModeEvent = () => { if (!chat.isConnected) { window.removeEventListener('aegis:lokal', onModeEvent); return; } paintMode(); localPill.hidden = !state.features?.lokal; };
  window.addEventListener('aegis:lokal', onModeEvent);
  const syncLocalPill = async () => {
    try { state.features = (await get('/auth/status')).features || state.features; } catch { return; }
    localPill.hidden = !state.features.lokal;
    paintMode();
    window.dispatchEvent(new CustomEvent('aegis:lokal'));
    // Modellauswahl nachziehen: im Lokal-Modus die lokalen Modelle, sonst die der Cloud-Anbieter
    try {
      view.models = await get('/models');
      view.model = view.models.find((m) => m.default) || view.models[0] || null;
      clear(modelSelect, ...modelOptions());
      updateContext();
      warmUp();
    } catch { /* Auswahl bleibt, wie sie war */ }
  };
  const railToggle = h('button', {
    class: 'icon-btn', type: 'button', title: t('chat.toggleRail'),
    onClick: () => chat.classList.toggle('rail-hidden'),
  }, icon('panel'));

  const slash = h('div', { class: 'slash glass', hidden: true, role: 'listbox', 'aria-label': t('chat.commandsSkills') });
  const textarea = h('textarea', {
    rows: 1, 'aria-label': t('chat.message'), enterkeyhint: isTouch() ? 'enter' : 'send',
    placeholder: window.innerWidth < 600 ? t('chat.placeholderShort') : t('chat.placeholder'),
    onInput: () => {
      autosize();
      const match = textarea.value.match(/^\/([\wäöüÄÖÜß-]*)$/);
      if (match) openSlash(match[1]); else closeSlash();
    },
    onKeydown: (event) => {
      if (!slash.hidden && slashKey(event)) return;
      // Auf dem Handy macht Enter eine neue Zeile – gesendet wird mit dem Pfeil
      if (event.key === 'Enter' && !event.shiftKey && !event.isComposing && !isTouch()) { event.preventDefault(); send(); }
    },
  });
  const sendBtn = h('button', { class: 'send', type: 'button', title: t('chat.send'), onClick: () => (view.live ? stop() : send()) }, icon('send', 18));
  const micBtn = view.voice.enabled ? h('button', {
    class: 'mic-btn', type: 'button', title: t('chat.talk'), 'aria-label': t('chat.talk'),
    onClick: () => startTalk(),
  }, icon('mic', 18)) : null;
  const fileInput = h('input', { type: 'file', hidden: true, multiple: true, onChange: () => { uploadFiles([...fileInput.files]); fileInput.value = ''; } });
  const chips = h('div', { class: 'chips' });
  // Modellauswahl unten im Chat: Cloud-Modelle und lokale Modelle (eigene Exemplare mit ihrem Namen) in Gruppen
  const modelOptions = () => {
    const option = (m) => h('option', { value: view.models.indexOf(m), selected: m === view.model, title: m.label && m.label !== m.model ? m.model : null }, m.label || m.model);
    const groups = [...new Set(view.models.map((m) => m.group || m.provider_label || ''))];
    if (groups.length < 2) return view.models.map(option);
    return groups.map((group) => h('optgroup', { label: group === 'Lokal' ? t('chat.localGroup') : group },
      view.models.filter((m) => (m.group || m.provider_label || '') === group).map(option)));
  };
  // Lokales Modell gewählt: gleich in den (Grafik-)Speicher holen, damit die erste Antwort ohne Ladezeit beginnt
  const warmDot = h('span', { class: 'warm-dot', hidden: true, title: '' });
  let warmFor = '';
  const warmUp = async () => {
    const m = view.model;
    if (!m || m.provider !== 'ollama') { warmDot.hidden = true; return; }
    const key = m.model;
    warmFor = key;
    Object.assign(warmDot, { hidden: false, className: 'warm-dot loading', title: t('chat.warming', { model: m.label || m.model }) });
    try {
      const result = await post('/lokal/vorladen', { model: key });
      if (warmFor !== key) return;
      if (result.off) { warmDot.hidden = true; return; }
      warmDot.className = `warm-dot ${result.ok ? 'ready' : 'off'}`;
      warmDot.title = result.ok
        ? [t('chat.warmed', { model: result.node ? `${result.label || key} (${result.node})` : result.label || key }), result.seconds ? t('chat.warmedIn', { s: result.seconds.toLocaleString(locale()) }) : '', t('chat.warmedEnd')].join('')
        : (result.message || t('chat.warmFailed'));
    } catch { if (warmFor === key) warmDot.hidden = true; }
  };
  const modelSelect = h('select', { class: 'model-select', title: t('chat.model'), 'aria-label': t('chat.model'), onChange: () => { view.model = view.models[Number(modelSelect.value)]; updateContext(); warmUp(); if (view.tab === 'answer') drawRail(); } },
    modelOptions());
  const kbBtn = h('button', { class: 'tool-btn kb', type: 'button', onClick: (event) => openKbMenu(event.currentTarget) });
  const composer = h('div', { class: 'composer glass' },
    chips, textarea,
    h('div', { class: 'composer-bar' },
      h('button', { class: 'tool-btn', type: 'button', title: t('chat.attach'), onClick: () => fileInput.click() }, icon('clip', 16), t('chat.file')),
      kbBtn,
      h('button', { class: 'tool-btn', type: 'button', title: t('chat.commandsSkills'), onClick: () => { if (slash.hidden) openSlash(''); else closeSlash(); textarea.focus(); } }, icon('bolt', 16), t('chat.commands')),
      h('span', { class: 'grow' }),
      // Gespräch mit einem KI-Mitarbeiter: er rechnet mit seinem eigenen Modell (AI Team → Bearbeiten), nicht mit dieser Auswahl
      view.models.length && !agent ? h('label', { class: 'model-pick' }, icon('cpu', 14), modelSelect, warmDot) : null,
      micBtn, sendBtn),
    fileInput);
  if (!agent) warmUp();
  // --- Gespräch per Sprache: Voxtral hört zu, das Denkmodell antwortet, Voxtral spricht ------------------
  const talkBars = h('div', { class: 'talk-bars', 'aria-hidden': 'true' }, [0, 1, 2, 3, 4].map(() => h('i')));
  const talkLabel = h('strong', {}, t('chat.listening'));
  const talkHint = h('span', { class: 'talk-hint' }, t('chat.listeningHint'));
  const talkAction = h('button', { class: 'btn', type: 'button', onClick: () => talkPrimary() }, icon('send', 15), t('common.done'));
  const talkPanel = h('div', { class: 'talk glass', hidden: true, role: 'region', 'aria-label': t('chat.talkAria'), 'aria-live': 'polite' },
    h('div', { class: 'talk-orb' }, orb(46, 'talk-orb-img'), talkBars),
    h('div', { class: 'talk-text' }, talkLabel, talkHint),
    h('div', { class: 'talk-actions' }, talkAction,
      h('button', { class: 'btn ghost', type: 'button', title: t('chat.endTalk'), onClick: () => endTalk() }, icon('x', 15), t('chat.end'))));
  const tabButtons = {
    day: h('button', { type: 'button', role: 'tab', onClick: () => setTab('day') }, icon('sunrise', 15), t('chat.myDay')),
    answer: h('button', { type: 'button', role: 'tab', onClick: () => setTab('answer') }, icon('layers', 15), t('chat.thisAnswer')),
  };
  const railBody = h('div', { class: 'rail-body' });
  const rail = h('aside', { class: 'rail glass', 'aria-label': t('chat.workspace') },
    h('header', { class: 'rail-head' },
      h('div', { class: 'segmented', role: 'tablist' }, tabButtons.day, tabButtons.answer),
      h('button', { class: 'icon-btn rail-close', type: 'button', title: t('common.close'), onClick: () => chat.classList.add('rail-hidden') }, icon('x', 16))),
    railBody);
  const chat = h('div', { class: 'chat' },
    h('section', { class: 'chat-main' },
      h('header', { class: 'chat-head' }, titleBtn, h('span', { class: 'grow' }), state.user?.role === 'admin' ? modeSwitch : localPill, ctxChip, railToggle),
      dossier ? h('a', { class: 'dossier-banner', href: `#/recherche/akte/${dossier.id}` }, icon('folder', 16),
        h('span', {}, tNodes('chat.aboutDossier', { title: h('strong', {}, dossier.title) })),
        h('span', { class: 'link' }, t('chat.openFile'), icon('chevron', 13))) : null,
      social ? h('a', { class: 'dossier-banner social-banner', href: `#/whatsapp/kontakt/${social.id}` }, icon('bubbles', 16),
        h('span', {}, tNodes('chat.aboutContact', { name: h('strong', {}, social.name) })),
        h('span', { class: 'link' }, t('chat.openContact'), icon('chevron', 13))) : null,
      agent ? h('a', { class: 'dossier-banner agent-banner', href: `#/team/${agent.id}` }, agentAvatar(agent.avatar, { size: 26 }),
        h('span', {}, tNodes('chat.withAgent', { name: [h('strong', {}, agent.name), agent.role ? ` (${agent.role})` : ''] })),
        h('span', { class: 'link' }, t('chat.openProfile'), icon('chevron', 13))) : null,
      scroller,
      h('div', { class: 'composer-wrap' }, toBottom, slash, talkPanel, liveBand(() => view.convId), composer,
        h('p', { class: 'disclaimer' },
          h('span', {}, t('chat.disclaimer')),
          h('span', { class: 'keys' }, h('kbd', {}, '↵'), ` ${t('chat.keySend')}`, h('kbd', {}, '/'), ` ${t('chat.keyCommands')}`, h('kbd', {}, `${t('shell.ctrl')} K`), ` ${t('chat.keySearch')}`)))),
    rail);
  if (window.innerWidth < 1100) chat.classList.add('rail-hidden');
  clear(main, chat);

  function autosize() {
    textarea.style.height = 'auto';
    textarea.style.height = `${Math.min(textarea.scrollHeight, 220)}px`;
  }

  function fill(text, sendNow = false) {
    textarea.value = text;
    autosize();
    closeSlash();
    textarea.focus();
    textarea.setSelectionRange(text.length, text.length);
    if (sendNow) send();
  }

  function syncTitle() {
    titleBtn.disabled = !view.convId;
    titleBtn.classList.toggle('plain', !view.convId);
  }
  syncTitle();

  async function rename() {
    if (!view.convId) return;
    const next = await promptDialog(t('conv.renameTitle'), t('conv.titleLabel'), titleEl.textContent);
    if (!next) return;
    try {
      const result = await patch(`/conversations/${view.convId}`, { title: next });
      titleEl.textContent = result.title;
      refreshConversations();
    } catch (error) { toast(error.message, 'error'); }
  }

  function updateKbButton() {
    const label = !view.kbs.length ? t('chat.kbNone')
      : view.kbFilter.size ? t('chat.kbSome', { n: view.kbFilter.size, total: view.kbs.length }) : t('chat.kbAuto');
    clear(kbBtn, icon('book', 16), label);
    kbBtn.disabled = !view.kbs.length;
  }
  updateKbButton();

  function popover(anchor, content) {
    document.querySelector('.popover')?.remove();
    const pop = h('div', { class: 'popover glass' }, content);
    document.body.append(pop);
    const k = zoomK();
    const rect = anchor.getBoundingClientRect();
    pop.style.left = `${Math.min(rect.left / k, window.innerWidth / k - pop.offsetWidth - 12)}px`;
    pop.style.bottom = `${(window.innerHeight - rect.top) / k + 8}px`;
    const close = (event) => {
      if (!pop.contains(event.target)) { pop.remove(); document.removeEventListener('mousedown', close, true); }
    };
    setTimeout(() => document.addEventListener('mousedown', close, true));
    return pop;
  }

  function openKbMenu(anchor) {
    popover(anchor, [h('h3', {}, t('chat.kbWhere')),
      h('p', { class: 'muted small pop-hint' }, view.kbFilter.size ? t('chat.kbChoice') : t('chat.kbAutoHint')),
      view.kbs.map((kb) => h('label', { class: 'check-row' },
        h('input', {
          type: 'checkbox', checked: !view.kbFilter.size || view.kbFilter.has(kb.id),
          onChange: (event) => {
            if (!view.kbFilter.size) view.kbs.forEach((item) => view.kbFilter.add(item.id));
            if (event.target.checked) view.kbFilter.add(kb.id); else view.kbFilter.delete(kb.id);
            if (view.kbFilter.size === view.kbs.length || !view.kbFilter.size) view.kbFilter.clear();
            updateKbButton();
            if (view.tab === 'answer') drawRail();
          },
        }),
        h('span', {}, h('strong', {}, kb.name), h('small', {}, tn('chat.docs', kb.documents)))))]);
  }

  // --- „/“-Menü: Befehle und Skills, mit Tastatur bedienbar ---------------------
  let slashEntries = [];
  let slashIndex = 0;

  function openSlash(query) {
    const needle = query.toLowerCase();
    const commands = COMMANDS.filter((command) => toolReady(command.tool)).map((command) => ({
      ...command, group: t('chat.commands'), title: t(`chat.cmd.${command.key}`), text: t(`chat.cmd.${command.key}.text`), insert: t(`chat.cmd.${command.key}.insert`),
    }));
    const skillEntries = view.skills.map((skill) => ({
      key: skill.slug || '', icon: skill.icon, title: skill.name, text: skill.description, group: t('chat.skills'),
      insert: t('chat.useSkill', { name: skill.name }),
    }));
    slashEntries = [...commands, ...skillEntries].filter((entry) => !needle
      || entry.key.toLowerCase().includes(needle) || entry.title.toLowerCase().includes(needle));
    slashIndex = 0;
    if (!slashEntries.length) { closeSlash(); return; }
    let group = '';
    clear(slash, slashEntries.map((entry, index) => {
      const row = h('button', {
        class: `menu-row ${index === 0 ? 'active' : ''}`, type: 'button', role: 'option', dataset: { index },
        onClick: () => fill(entry.insert),
        onMouseenter: () => markSlash(index),
      }, icon(entry.icon, 18), h('span', {}, h('strong', {}, entry.title), h('small', {}, entry.text)),
      entry.key ? h('code', {}, `/${entry.key}`) : null);
      if (entry.group === group) return row;
      group = entry.group;
      return [h('h3', {}, group), row];
    }));
    slash.hidden = false;
    slash.scrollTop = 0;
  }

  function closeSlash() { slash.hidden = true; }

  function markSlash(index) {
    slashIndex = (index + slashEntries.length) % slashEntries.length;
    slash.querySelectorAll('.menu-row').forEach((row) => {
      const active = Number(row.dataset.index) === slashIndex;
      row.classList.toggle('active', active);
      if (active) row.scrollIntoView({ block: 'nearest' });
    });
  }

  function slashKey(event) {
    if (event.key === 'ArrowDown') markSlash(slashIndex + 1);
    else if (event.key === 'ArrowUp') markSlash(slashIndex - 1);
    else if (event.key === 'Enter' || event.key === 'Tab') fill(slashEntries[slashIndex].insert);
    else if (event.key === 'Escape') closeSlash();
    else return false;
    event.preventDefault();
    return true;
  }
  const outsideSlash = (event) => { if (!slash.hidden && !composer.contains(event.target) && !slash.contains(event.target)) closeSlash(); };
  document.addEventListener('mousedown', outsideSlash);

  async function uploadFiles(files) {
    for (const file of files) {
      const chip = h('span', { class: 'chip loading' }, icon('clip', 14), file.name);
      chips.append(chip);
      const form = new FormData();
      form.append('file', file);
      try {
        const info = await api('/attachments', { method: 'POST', form });
        view.attachments.push(info);
        chip.classList.remove('loading');
        chip.append(h('button', {
          class: 'chip-x', type: 'button', title: t('chat.remove'),
          onClick: () => { view.attachments = view.attachments.filter((a) => a.id !== info.id); chip.remove(); },
        }, icon('x', 12)));
      } catch (error) {
        chip.remove();
        toast(`${file.name}: ${error.message}`, 'error');
      }
    }
  }
  /** „Teilen“ aus einer anderen App (Handy): Text und Dateien übernehmen, die Ablage sofort leeren. */
  async function importShared(params) {
    let text = params.get('text') || '';
    const files = [];
    if (params.get('geteilt') && 'caches' in window) {
      try {
        const cache = await caches.open('aegis-geteilt');
        const meta = await (await cache.match('/geteilt/inhalt'))?.json();
        if (meta) {
          text = [meta.title, meta.text, meta.url].map((part) => part.trim()).filter((part, index, all) => part && all.indexOf(part) === index).join('\n');
          for (const file of meta.files) {
            const response = await cache.match(file.key);
            if (response) files.push(new File([await response.blob()], file.name, { type: file.type }));
          }
        }
        await caches.delete('aegis-geteilt');
      } catch { /* nichts geteilt */ }
    }
    const sendNow = params.get('senden') === '1';
    if (params.get('text') || params.get('geteilt')) history.replaceState(null, '', view.convId ? `#/chat/${view.convId}` : '#/chat');
    if (!text && !files.length) return;
    if (sendNow && text && !files.length) { send(text); return; }  // von der Startseite: gleich fragen
    if (text) fill(text);
    if (files.length) await uploadFiles(files);
    toast(files.length ? tn('chat.sharedFiles', files.length) : t('chat.sharedText'));
  }

  composer.addEventListener('dragover', (event) => { event.preventDefault(); composer.classList.add('drop'); });
  composer.addEventListener('dragleave', () => composer.classList.remove('drop'));
  composer.addEventListener('drop', (event) => {
    event.preventDefault();
    composer.classList.remove('drop');
    uploadFiles([...event.dataTransfer.files]);
  });

  // --- Nachrichten ----------------------------------------------------------
  function stepRow(step, live = false) {
    if (step.kind === 'note') return h('li', { class: 'step note' }, h('span', { class: 'step-icon' }, icon('chat', 14)), h('div', {}, h('em', {}, step.text)));
    const running = live && step.ok === undefined;
    return h('li', { class: `step ${running ? 'running' : step.ok ? 'ok' : 'failed'}` },
      h('span', { class: 'step-icon' }, running ? h('span', { class: 'spinner' }) : icon(TOOL_ICONS[step.name] || 'tool', 14)),
      h('div', {},
        h('div', { class: 'step-title' }, h('strong', {}, toolLabel(step.name, step.label)), argSummary(step.args) ? h('span', { class: 'step-arg' }, argSummary(step.args)) : null),
        step.result ? h('div', { class: 'step-result' }, step.ok ? null : icon('alert', 12), step.result) : null),
      step.ms !== undefined ? h('time', {}, duration(step.ms)) : null);
  }

  function sourceCards(sources) {
    if (!sources?.length) return null;
    const cited = sources.filter((s) => s.cited);
    const shown = cited.length ? cited : sources;
    const rest = cited.length ? sources.filter((s) => !s.cited) : [];
    const card = (source) => h('button', {
      class: `source-card ${isWeb(source) ? 'web' : ''}`, type: 'button', title: t('chat.checkSource'),
      onClick: (event) => { event.stopPropagation(); openSource(source); },
    },
    h('span', { class: 'source-n' }, source.n),
    h('span', { class: 'source-text' }, h('strong', {}, source.title), h('small', {}, sourcePlace(source))),
    icon(isWeb(source) ? 'globe' : 'file', 14));
    return h('div', { class: 'sources' },
      h('div', { class: 'sources-label' }, icon('shield', 14), t('chat.sources')),
      h('div', { class: 'source-grid' }, shown.map(card)),
      rest.length ? h('details', { class: 'more-sources' }, h('summary', {}, tn('chat.moreSources', rest.length)), h('div', { class: 'source-grid' }, rest.map(card))) : null);
  }

  /** Welche Datenbanken Ægis für diese Antwort genommen hat – und welche bewusst nicht. */
  function routeLine(route) {
    if (!route || (!route.used?.length && !route.excluded?.length && !route.contacts?.length)) return null;
    if (!route.focus?.length && !route.topics?.length && !route.manual && !route.everything && !route.excluded?.length && !route.contacts?.length) return null;
    const who = [...(route.focus || []).map((f) => f.name), ...(route.topics || []).map((t) => `„${t.name}“`)];
    return h('div', { class: 'route-line', title: route.excluded?.length ? t('chat.notUsedList', { list: route.excluded.map((e) => `${e.name} (${e.why})`).join(', ') }) : '' },
      icon('book', 13),
      h('span', {}, route.used.length ? tNodes('chat.searchedIn', { list: route.used.map((u, i) => [i ? ', ' : '', h('strong', {}, u.name)]) }) : t('chat.noDb')),
      who.length ? h('span', { class: 'muted' }, ` · ${route.sticky ? t('chat.stillAbout') : t('chat.recognized')}: ${who.join(', ')}`) : null,
      route.manual ? h('span', { class: 'muted' }, ` · ${t('chat.yourChoice')}`) : null,
      route.contacts?.length ? h('span', { class: 'tag person' }, icon('chat', 11), t('chat.waFile', { list: route.contacts.join(', ') })) : null,
      route.excluded?.length && !route.manual ? h('span', { class: 'route-off' }, icon('x', 11), t('chat.notUsed', { list: route.excluded.map((e) => e.name).join(', ') })) : null);
  }

  // Modell-Routing: ein anderes lokales Modell passte klar besser zur Frage (aegis/localai/routing.py)
  function modelRouteLine(route) {
    if (!route?.model) return null;
    return h('div', { class: 'route-line model-route', title: route.matched?.length ? t('chat.routeTitle', { terms: route.matched.join(', '), score: Math.round(route.score * 100), from: Math.round((route.from_score || 0) * 100) }) : '' },
      icon('shuffle', 13),
      h('span', {}, route.from_label ? tNodes('chat.routeInstead', { model: h('strong', {}, route.label), from: route.from_label }) : tNodes('chat.routeTo', { model: h('strong', {}, route.label) })),
      route.area ? h('span', { class: 'tag' }, route.area) : null,
      route.reason ? h('span', { class: 'muted' }, ` · ${route.reason}`) : null);
  }

  /** What Ægis remembered for this answer (aegis/netz/erinnern.py) – each entry opens in the knowledge net. */
  function memoryLine(memory) {
    if (!memory?.length) return null;
    return h('div', { class: 'route-line nz-memory' }, icon('memory', 13), h('span', {}, t('chat.remembered')),
      memory.slice(0, 6).map((m) => h('a', { href: `#/netz?k=${encodeURIComponent(m.id)}` }, m.name)));
  }

  /** „Nur lokal“-Datenbanken: lokal beantwortet – oder für die API-Antwort ausgeblendet. */
  function privacyLine(p) {
    if (!p?.kbs?.length) return null;
    const names = p.kbs.map((n) => `„${n}“`).join(', ');
    if (p.switched) {
      return h('div', { class: 'privacy-line', title: t('chat.reason', { reason: p.reason }) }, icon('lock', 13),
        h('span', {}, tNodes('chat.privacyLocal', { names: h('strong', {}, names) })));
    }
    return h('div', { class: 'privacy-line hidden-kb', title: t('chat.reason', { reason: p.reason }) }, icon('lock', 13),
      h('span', {}, p.hint || t('chat.privacyHidden', { names, reason: p.reason })));
  }

  function loadBadge(meta) {
    if (meta.load_seconds == null || meta.provider !== 'ollama') return null;
    const loaded = meta.load_seconds >= 0.5;
    return h('span', { class: `load-badge ${loaded ? 'loaded' : 'warm'}`, title: loaded ? t('chat.loadedTitle') : t('chat.warmTitle') },
      icon('memory', 12), loaded ? t('chat.loadedIn', { s: Number(meta.load_seconds).toLocaleString(locale()) }) : t('chat.inMemory'));
  }

  function fileChips(files) {
    if (!files?.length) return null;
    // Von Ægis erzeugte Bilder (z. B. das 3D-Standortmodell) erscheinen als Vorschau, alles andere als Datei
    const images = files.filter((file) => file.mime === 'image/png' || file.mime === 'image/jpeg');  // JPEG: Bildschirmfotos vom Desktop-Zugriff
    const chip = (file) => h('a', {
      class: 'file-chip', href: file.url, download: file.name, onClick: (event) => event.stopPropagation(),
    }, icon(FILE_ICONS[file.name.split('.').pop().toLowerCase()] || 'file', 18),
    h('span', {}, h('strong', {}, file.name), h('small', {}, bytes(file.size), file.kb ? ` · ${t('chat.filedIn', { kb: file.kb.name })}` : '')), icon('download', 14));
    const filed = files.filter((file) => file.kb);
    return h('div', { class: 'files' },
      images.map((file) => h('figure', { class: 'file-image' }, h('img', { src: file.url, alt: file.name.replace(/\.(png|jpg)$/, ''), loading: 'lazy' }), h('figcaption', {}, chip(file)))),
      files.filter((file) => !images.includes(file)).map(chip),
      filed.length ? h('a', { class: 'filed-note', href: `#/wissen/${filed[0].kb.id}?von=aegis`, onClick: (event) => event.stopPropagation() },
        icon('book', 13), t('chat.findFiled', { kb: filed[0].kb.name })) : null);
  }

  /** Checked citations (aegis/rag/belege.py): source marks that are not covered or undecided look different. */
  function wireCitations(body, sources, check = null) {
    const claims = check?.claims || [];
    const marks = claims.flatMap((claim) => claim.marks.map((n) => ({ n, claim })));
    const buttons = [...body.querySelectorAll('.cite')];
    if (marks.length === buttons.length && marks.every((mark, i) => mark.n === Number(buttons[i].dataset.cite))) {
      buttons.forEach((button, i) => {
        const { claim } = marks[i];
        button.classList.add(`cite-${claim.status}`);
        if (claim.status !== 'belegt') button.title = `${t(`chat.cite.${claim.status}`)}: ${citeReason(claim)}`;
      });
    }
    buttons.forEach((button) => {
      const source = sources.find((s) => s.n === Number(button.dataset.cite));
      button.addEventListener('click', (event) => {
        event.stopPropagation();
        if (source) { openSource(source); return; }
        const line = button.closest('.bubble')?.querySelector('details.cite-check');  // a source that does not exist
        if (line) line.open = true;
      });
    });
  }

  function citeReason(claim) {
    if (claim.reason?.startsWith('modell:')) return claim.reason.slice(7) || t('chat.cite.why.modell');
    return t(`chat.cite.why.${claim.reason || 'modell'}`, { numbers: (claim.missing || []).join(', ') });
  }

  /** One line below the answer: how many sentences with a source were compared with it, and which ones do not fit. */
  function citationLine(message) {
    const check = message.meta?.citations;
    if (!check?.total) return null;
    const odd = [...check.claims].filter((claim) => claim.status !== 'belegt').sort((a, b) => (b.status === 'fehlt') - (a.status === 'fehlt'));
    const state = check.fehlt ? 'fehlt' : check.offen ? 'offen' : 'belegt';
    const head = [icon(state === 'fehlt' ? 'alert' : 'shield', 14), h('span', {}, odd.length
      ? [t('chat.cite.head', { ok: check.belegt, total: check.total }), check.fehlt ? ` · ${tn('chat.cite.bad', check.fehlt)}` : '', check.offen ? ` · ${tn('chat.cite.open', check.offen)}` : ''].join('')
      : tn('chat.cite.allGood', check.total))];
    if (!odd.length) return h('div', { class: 'cite-check belegt' }, head);
    const closer = check.mode !== 'genau' && message.meta.provider !== 'demo' && typeof message.id === 'number'
      && (message.meta.sources || []).some((source) => !isWeb(source));
    return h('details', { class: `cite-check ${state}`, open: message.citationsOpen || null }, h('summary', {}, head, icon('chevron', 13)),
      h('ul', {}, odd.map((claim) => h('li', { class: claim.status }, h('span', { class: 'cite-sentence' }, claim.text, ' ', h('span', { class: 'muted' }, claim.marks.map((n) => `[${n}]`).join(' '))),
        h('small', {}, h('b', {}, t(`chat.cite.${claim.status}`)), ` – ${citeReason(claim)}`)))),
      closer ? h('button', { class: 'btn small', type: 'button', onClick: (event) => checkClosely(message, event.currentTarget) }, icon('search', 14), t('chat.cite.closer')) : null);
  }

  async function checkClosely(message, button) {
    button.disabled = true;
    button.lastChild.textContent = t('chat.cite.checking');
    try {
      const result = await post(`/messages/${message.id}/citations`, {});
      Object.assign(message, { content: result.content, meta: result.meta, citationsOpen: true });
      if (!result.second_look) toast(t('chat.cite.noModel'), 'error');
      thread.querySelector(`.msg[data-id="${message.id}"]`)?.replaceWith(messageEl(message));
    } catch (error) {
      toast(error.message, 'error');
      button.disabled = false;
      button.lastChild.textContent = t('chat.cite.closer');
    }
  }

  function addCodeCopy(body) {
    body.querySelectorAll('pre').forEach((pre) => {
      pre.append(h('button', {
        class: 'copy-code', type: 'button', title: t('chat.copyCode'),
        onClick: (event) => {
          event.stopPropagation();
          navigator.clipboard?.writeText(pre.querySelector('code')?.textContent || '').then(() => toast(t('chat.codeCopied')));
        },
      }, icon('copy', 13)));
    });
  }

  /** „Neu erzeugen“ gibt es nur für die letzte Antwort – und nicht, wenn an der Frage Dateien hingen. */
  function canRegenerate(message) {
    const last = view.messages[view.messages.length - 1];
    const question = view.messages[view.messages.length - 2];
    return last === message && typeof message.id === 'number' && question?.role === 'user' && !question.meta?.attachments?.length
      && !message.meta?.ueberschreibung;  // maskiertes Kommando nie erneut senden
  }

  function messageEl(message, mode = '') {
    if (message.role === 'user') {
      return h('article', { class: `msg user ${mode}` }, h('div', { class: 'bubble' },
        message.meta?.attachments?.length ? h('div', { class: 'chips' }, message.meta.attachments.map((a) => h('span', { class: 'chip' }, icon('clip', 14), a.name))) : null,
        message.meta?.voice ? h('span', { class: 'spoken' }, icon('mic', 12), t('chat.spoken')) : null,
        h('div', { class: 'text' }, message.content)));
    }
    const meta = message.meta || {};
    const sources = meta.sources || [];
    const body = h('div', { class: 'md', html: markdown(message.content, new Set([...sources.map((s) => s.n), ...(meta.citations?.claims || []).filter((c) => c.reason === 'quelle').flatMap((c) => c.marks)])) });
    wireCitations(body, sources, meta.citations);
    addCodeCopy(body);
    const toolSteps = (meta.steps || []).filter((s) => s.kind === 'tool');
    const chartFiles = new Set((meta.charts || []).map((chart) => chart.file?.id));
    const droppedFiles = new Set((meta.drops || []).map((drop) => drop.file_id));
    const files = (meta.files || []).filter((file) => !chartFiles.has(file.id) && !droppedFiles.has(file.id));
    return h('article', {
      class: `msg assistant ${mode} ${meta.error ? 'error' : ''} ${view.selected === message.id ? 'selected' : ''}`,
      dataset: { id: message.id },
      onClick: (event) => {
        if (event.target.closest('a, button, summary, input') || String(window.getSelection())) return;
        select(message.id, true);
      },
    },
    meta.agent?.avatar ? agentAvatar(meta.agent.avatar, { size: 28, title: meta.agent.name }) : orb(28),
    h('div', { class: 'bubble' },
      toolSteps.length ? h('details', { class: 'steps-summary' },
        h('summary', {}, icon('bolt', 14), tn('chat.steps', toolSteps.length),
          h('span', { class: 'muted' }, toolSteps.map((s) => toolLabel(s.name, s.label)).filter((v, i, a) => a.indexOf(v) === i).join(' · ')), icon('chevron', 13)),
        h('ol', { class: 'steps' }, meta.steps.map((s) => stepRow(s)))) : null,
      meta.error ? h('div', { class: 'error-line' }, icon('alert', 16), h('span', {}, message.content)) : body,
      meta.error ? null : memoryLine(meta.memory),
      meta.error ? null : routeLine(meta.route),
      meta.error ? null : modelRouteLine(meta.model_route),
      meta.error ? null : privacyLine(meta.kb_privacy),
      (meta.previews || []).map(previewCard),
      (meta.zugriffe || []).map(zugriffCard),
      (meta.charts || []).map(chartCard),
      meta.error ? null : citationLine(message),
      sourceCards(sources), fileChips(files), dropChips(meta.drops),
      meta.model ? h('footer', { class: 'msg-meta' },
        h('button', {
          class: 'act', type: 'button', title: t('chat.copyAnswer'),
          onClick: () => navigator.clipboard?.writeText(message.content).then(() => toast(t('chat.answerCopied'))),
        }, icon('copy', 13), t('chat.copy')),
        meta.error ? null : feedbackButtons(message),
        canRegenerate(message) ? h('button', { class: 'act regen', type: 'button', title: t('chat.regenTitle'), onClick: () => regenerate() }, icon('retry', 13), t('chat.regen')) : null,
        view.voice.enabled && view.voice.tts && !meta.error ? h('button', {
          class: 'act read-aloud', type: 'button', title: t('chat.readTitle'),
          onClick: (event) => readAloud(message, event.currentTarget),
        }, icon('volume', 13), t('chat.read')) : null,
        h('span', { class: 'grow' }),
        meta.stopped ? h('span', { class: 'stopped' }, icon('stop', 11), t('chat.stopped')) : null,
        meta.lean ? h('span', { class: 'lean-badge', title: leanTitle(meta.lean) }, icon('bolt', 12), meta.lean.kind === 'kurz' ? t('chat.quick') : t('chat.toolsOf', { n: meta.lean.tools, total: meta.lean.available })) : null,
        h('span', { title: meta.model_label ? meta.model : null }, icon('cpu', 12), meta.model_label || meta.model),
        loadBadge(meta),
        meta.node ? h('span', { class: 'node-badge', title: meta.remote ? t('chat.remoteTitle', { node: meta.remote }) : t('chat.nodeTitle') }, icon(meta.remote ? 'network' : 'server', 12), meta.remote ? t('chat.onNode', { node: meta.node }) : meta.node) : null,
        meta.usage ? h('span', {}, `${meta.usage.estimated ? '≈ ' : ''}${t('chat.tokens', { n: num(meta.usage.prompt_tokens + meta.usage.completion_tokens) })}`) : null,
        meta.duration_ms ? h('span', {}, icon('clock', 12), duration(meta.duration_ms)) : null) : null));
  }

  function leanTitle(lean) {
    const parts = [lean.kind === 'kurz' ? t('chat.leanShort') : t('chat.leanTools', { n: lean.tools, total: lean.available })];
    if (lean.loaded?.length) parts.push(t('chat.leanLoaded', { list: lean.loaded.join(', ') }));
    if (lean.prefetch) parts.push(tn('chat.leanPrefetch', lean.prefetch));
    parts.push(lean.think === true ? t('chat.thinkOn') : lean.think === false ? t('chat.thinkOff') : t('chat.thinkAuto'));
    return parts.join(' · ');
  }

  // --- Startansicht -----------------------------------------------------------
  function onboarding() {
    if (state.user.role !== 'admin' || !view.setup) return null;
    let hiddenByUser = false;
    try { hiddenByUser = localStorage.getItem('aegis-setup-hidden') === '1'; } catch { /* ohne Speicher */ }
    const steps = [
      { done: view.models.length > 0, label: t('chat.setup.provider'), text: t('chat.setup.provider.text'), href: '#/einstellungen' },
      { done: view.kbs.length > 0, label: t('chat.setup.knowledge'), text: t('chat.setup.knowledge.text'), href: '#/wissen' },
      { done: view.setup.users > 1, label: t('chat.setup.team'), text: t('chat.setup.team.text'), href: '#/benutzer' },
      { done: view.setup.telegram, label: t('chat.setup.telegram'), text: t('chat.setup.telegram.text'), href: '#/einstellungen' },
    ];
    const open = steps.filter((item) => !item.done).length;
    if (!open || hiddenByUser) return null;
    const box = h('section', { class: 'setup glass', 'aria-label': t('chat.firstSteps') },
      h('header', {}, h('strong', {}, t('chat.firstSteps')), h('span', { class: 'muted small' }, t('chat.stepsDone', { n: steps.length - open, total: steps.length })),
        h('span', { class: 'grow' }),
        h('button', {
          class: 'link small', type: 'button',
          onClick: () => { try { localStorage.setItem('aegis-setup-hidden', '1'); } catch { /* egal */ } box.remove(); },
        }, t('common.hide'))),
      h('div', { class: 'setup-steps' }, steps.map((item) => h('a', { class: `setup-step ${item.done ? 'done' : ''}`, href: item.href },
        h('span', { class: 'setup-mark' }, item.done ? icon('check', 13) : null),
        h('span', {}, h('strong', {}, item.label), h('small', {}, item.text))))));
    return box;
  }

  /** Auf dem Handy einmalig: Hinweis, dass sich Ægis als App installieren lässt. */
  function installHint() {
    let dismissed = false;
    try { dismissed = localStorage.getItem('aegis-app-hinweis') === 'weg'; } catch { /* egal */ }
    if (dismissed || window.innerWidth > 820 || !['knopf', 'ios'].includes(installMode())) return null;
    const box = h('div', { class: 'install-hint glass' },
      h('span', { class: 'idea-icon' }, icon('phone', 18)),
      h('span', { class: 'grow' }, h('strong', {}, t('chat.appTitle')), h('small', {}, t('chat.appText'))),
      h('button', {
        class: 'icon-btn', type: 'button', title: t('chat.dontShow'),
        onClick: () => { box.remove(); try { localStorage.setItem('aegis-app-hinweis', 'weg'); } catch { /* egal */ } },
      }, icon('x', 15)),
      h('button', { class: 'btn primary', type: 'button', onClick: async () => { if (await install()) box.remove(); } }, icon('download', 15), t('chat.install')));
    return box;
  }

  function emptyState() {
    const hour = new Date().getHours();
    const greeting = hour < 11 ? t('chat.morning') : hour < 18 ? t('chat.day') : t('chat.evening');
    const ideas = [
      { icon: 'search', title: t('chat.idea.kb'), text: view.kbs.length ? t('chat.idea.kb.text') : t('chat.idea.kb.none'), prompt: t('chat.idea.kb.prompt') },
      toolReady('web_search')
        ? { icon: 'globe', title: t('chat.idea.web'), text: t('chat.idea.web.text'), prompt: t('chat.cmd.web.insert') }
        : { icon: 'mail', title: t('chat.idea.mail'), text: t('chat.idea.mail.text'), prompt: t('chat.idea.mail.prompt') },
      { icon: 'tasks', title: t('chat.idea.tasks'), text: t('chat.idea.tasks.text'), prompt: t('chat.idea.tasks.prompt'), send: true },
      { icon: 'clock', title: t('chat.cmd.auftrag'), text: t('chat.idea.job.text'), prompt: t('chat.idea.job.prompt') },
      { icon: 'notes', title: t('chat.idea.minutes'), text: t('chat.idea.minutes.text'), prompt: t('chat.idea.minutes.prompt') },
      { icon: 'chart', title: t('chat.cmd.diagramm'), text: t('chat.idea.chart.text'), prompt: t('chat.idea.chart.prompt') },
    ];
    return h('div', { class: 'hero' },
      orb(96, 'float glow'),
      h('h2', {}, `${greeting}, ${state.user.name.split(' ')[0]}.`),
      h('p', { class: 'muted' }, t('chat.intro')),
      !view.models.length ? h('div', { class: 'callout' }, icon('key', 18),
        h('span', {}, state.user.role === 'admin' ? `${t('chat.noProvider')} ` : t('chat.noProviderUser')),
        state.user.role === 'admin' ? h('a', { href: '#/einstellungen' }, t('chat.enterKey')) : null) : null,
      installHint(),
      h('div', { class: 'ideas' }, ideas.map((idea, index) => h('button', {
        class: 'idea glass', type: 'button', style: { '--i': String(index) },
        onClick: () => fill(idea.prompt, idea.send),
      }, h('span', { class: 'idea-icon' }, icon(idea.icon, 18)), h('strong', {}, idea.title), h('span', {}, idea.text)))),
      onboarding());
  }

  function drawMessages() {
    if (!view.messages.length && !view.live) { clear(scroller, emptyState()); toBottom.hidden = true; return; }
    clear(thread, view.messages.map((message) => messageEl(message)), view.live ? view.live.el : null);
    clear(scroller, thread);
    view.stick = true;
    scroller.scrollTop = scroller.scrollHeight;
  }

  function select(id, show = false) {
    view.selected = id;
    thread.querySelectorAll('.msg.assistant').forEach((el) => el.classList.toggle('selected', Number(el.dataset.id) === id));
    updateContext();
    if (show && view.tab !== 'answer') setTab('answer'); else if (view.tab === 'answer') drawRail();
  }

  // --- Kontextanzeige (kompakt) ----------------------------------------------
  const context = (() => {
    const RADIUS = 17;
    const LENGTH = 2 * Math.PI * RADIUS;
    const gauge = h('div', { class: 'ring-mini', html: `<svg viewBox="0 0 44 44" role="img"><circle class="ring-track" cx="22" cy="22" r="${RADIUS}"/><circle class="ring-value" cx="22" cy="22" r="${RADIUS}" transform="rotate(-90 22 22)"/></svg>` });
    const arc = gauge.querySelector('.ring-value');
    const percent = h('strong', {});
    const tokens = h('span', { class: 'muted small' });
    const status = h('span', { class: 'status' });
    const tip = h('div', { class: 'viz-tip', hidden: true });
    const bar = h('div', { class: 'stack', role: 'img', 'aria-label': t('chat.ctxMix') });
    const segs = SEGMENTS.map((segment, index) => {
      const seg = h('i', { class: `seg s${index + 1}`, tabindex: '0', hidden: true });
      const show = () => {
        clear(tip, h('strong', {}, t(`chat.seg.${segment.key}`)), h('span', {}, seg.dataset.info), h('small', {}, t(`chat.seg.${segment.key}.hint`)));
        tip.hidden = false;
        const box = bar.getBoundingClientRect();
        const rect = seg.getBoundingClientRect();
        const k = zoomK();
        tip.style.left = `${Math.max(0, Math.min((rect.left - box.left + rect.width / 2) / k - 110, box.width / k - 220))}px`;
      };
      seg.addEventListener('mouseenter', show);
      seg.addEventListener('focus', show);
      seg.addEventListener('mouseleave', () => { tip.hidden = true; });
      seg.addEventListener('blur', () => { tip.hidden = true; });
      bar.append(seg);
      return seg;
    });
    const legend = h('tbody', {});
    const facts = h('dl', { class: 'facts' });
    const more = h('details', { class: 'ctx-more' }, h('summary', {}, t('chat.ctxMore'), icon('chevron', 13)),
      h('table', { class: 'legend' }, legend), facts,
      h('p', { class: 'muted small' }, t('chat.ctxEstimate')));
    const stackWrap = h('div', { class: 'stack-wrap' }, bar, tip);
    const el = h('section', { class: 'ctx-card' },
      h('h3', {}, icon('layers', 14), t('chat.ctx'), h('span', { class: 'grow' }), status),
      h('div', { class: 'ctx-top' }, gauge, h('div', { class: 'ctx-num' }, percent, tokens)),
      stackWrap, more);

    function update({ used, total, breakdown, estimated, meta, live }) {
      const share = total ? Math.min(used / total, 1) : 0;
      const visible = used > 0 ? Math.max(share, 0.02) : 0;
      const level = share >= 0.9 ? 'critical' : share >= 0.7 ? 'warn' : '';
      const pct = share * 100;
      const pctText = `${pct < 10 ? pct.toLocaleString(locale(), { maximumFractionDigits: 1 }) : Math.round(pct)} %`;
      el.className = `ctx-card ${level}`;
      arc.setAttribute('stroke-dasharray', `${(visible * LENGTH).toFixed(1)} ${LENGTH.toFixed(1)}`);
      gauge.querySelector('svg').setAttribute('aria-label', t('chat.ctxAria', { pct: pctText }));
      percent.textContent = t('chat.ctxUsed', { pct: pctText });
      tokens.textContent = total ? `${estimated && used ? '≈ ' : ''}${t('chat.tokensOf', { n: num(used), total: num(total) })}` : t('chat.noModel');
      status.className = `status ${level || 'ok'}`;
      clear(status, live ? [h('span', { class: 'dot' }), 'live'] : level ? [icon('alert', 13), level === 'critical' ? t('chat.almostFull') : t('chat.filling')] : total ? t('chat.free', { n: compact(Math.max(total - used, 0)) }) : null);
      status.classList.toggle('live', !!live);

      const sum = SEGMENTS.reduce((acc, s) => acc + (breakdown?.[s.key] || 0), 0);
      stackWrap.hidden = !sum;
      more.hidden = !sum && !meta;
      SEGMENTS.forEach((segment, index) => {
        const value = breakdown?.[segment.key] || 0;
        segs[index].hidden = !value;
        segs[index].style.flexGrow = String(value);
        segs[index].dataset.info = `≈ ${t('chat.tokens', { n: num(value) })} · ${sum ? ((value / sum) * 100).toLocaleString(locale(), { maximumFractionDigits: 1 }) : 0} %`;
      });
      clear(legend, SEGMENTS.map((segment, index) => {
        const value = breakdown?.[segment.key] || 0;
        return h('tr', { class: value ? '' : 'zero', title: t(`chat.seg.${segment.key}.hint`) },
          h('td', {}, h('i', { class: `swatch s${index + 1}` }), t(`chat.seg.${segment.key}`)),
          h('td', { class: 'n' }, value ? `≈ ${num(value)}` : '–'),
          h('td', { class: 'n muted' }, value ? `${Math.round((value / sum) * 100)} %` : ''));
      }));
      const usage = meta?.usage || {};
      clear(facts, meta ? [
        h('dt', {}, t('chat.provider')), h('dd', {}, providerName(meta.provider) || '–'),
        h('dt', {}, t('chat.model')), h('dd', {}, meta.model_label ? `${meta.model_label} (${meta.model})` : meta.model || '–'),
        usage.calls ? [h('dt', {}, t('chat.calls')), h('dd', {}, usage.calls)] : null,
        usage.calls ? [h('dt', {}, t('chat.inputTotal')), h('dd', {}, `${usage.estimated ? '≈ ' : ''}${t('chat.tokens', { n: num(usage.prompt_tokens) })}`)] : null,
        usage.calls ? [h('dt', {}, t('chat.outputTotal')), h('dd', {}, `${usage.estimated ? '≈ ' : ''}${t('chat.tokens', { n: num(usage.completion_tokens) })}`)] : null,
        meta.duration_ms ? [h('dt', {}, t('chat.duration')), h('dd', {}, duration(meta.duration_ms))] : null,
        meta.lean ? [h('dt', { class: 'full' }, t('chat.leanChat')), h('dd', { class: 'full' }, leanTitle(meta.lean))] : null] : null);

      chipArc.querySelector('.ring-value').setAttribute('stroke-dasharray', `${(visible * 47.1).toFixed(1)} 47.1`);
      chipText.textContent = pctText;
      ctxChip.className = `ctx-chip ${level} ${live ? 'live' : ''}`;
      ctxChip.title = t('chat.ctxChip', { pct: pctText });
    }
    return { el, update };
  })();

  function currentMeta() {
    if (view.live) return view.live.meta;
    const message = view.messages.find((m) => m.id === view.selected) || [...view.messages].reverse().find((m) => m.role === 'assistant');
    return message?.meta?.breakdown ? message.meta : null;
  }

  function updateContext() {
    const meta = currentMeta();
    if (!meta || !meta.breakdown) {
      context.update({ used: 0, total: view.model?.context_window || 0, breakdown: null, estimated: false, meta: null, live: false });
      return;
    }
    const usage = meta.usage || {};
    const sum = SEGMENTS.reduce((acc, s) => acc + (meta.breakdown[s.key] || 0), 0);
    const used = view.live ? Math.max(sum, usage.last_prompt_tokens || 0) : (meta.context_used || sum);
    context.update({ used, total: meta.context_window, breakdown: meta.breakdown, estimated: !!view.live || usage.estimated, meta, live: !!view.live });
  }

  // --- Arbeitsbereich ----------------------------------------------------------
  function section(title, iconName, ...children) {
    return h('section', { class: 'ctx-section' }, h('h3', {}, icon(iconName, 14), title), children);
  }

  function setTab(tab) {
    view.tab = tab;
    drawRail();
  }

  function drawRail() {
    for (const [id, button] of Object.entries(tabButtons)) {
      button.classList.toggle('active', id === view.tab);
      button.setAttribute('aria-selected', String(id === view.tab));
    }
    rail.dataset.tab = view.tab;
    if (view.tab === 'day') drawDay(); else drawAnswer();
  }

  function drawAnswer() {
    const meta = currentMeta();
    if (!meta) {
      const kbList = view.kbFilter.size ? view.kbs.filter((kb) => view.kbFilter.has(kb.id)) : view.kbs;
      const active = view.tools.filter((tool) => tool.enabled && !tool.note);
      const categories = [...new Set(active.map((tool) => tool.category))];
      clear(railBody, context.el,
        h('p', { class: 'muted small' }, t('chat.railIntro')),
        section(t('chat.model'), 'cpu', view.model
          ? h('dl', { class: 'facts' }, h('dt', {}, t('chat.provider')), h('dd', {}, providerName(view.model.provider)),
            h('dt', {}, t('chat.model')), h('dd', {}, view.model.label && view.model.label !== view.model.model ? `${view.model.label} (${view.model.model})` : view.model.model), h('dt', {}, t('chat.ctx')), h('dd', {}, t('chat.tokens', { n: num(view.model.context_window || 0) })))
          : h('p', { class: 'muted small' }, t('chat.noProviderShort'))),
        section(t('chat.kbAccess'), 'book', kbList.length
          ? h('ul', { class: 'kb-list' }, kbList.map((kb) => h('li', {}, h('span', {}, kb.name), h('small', {}, t('chat.kbStats', { docs: kb.documents, chunks: num(kb.chunks) })))))
          : h('p', { class: 'muted small' }, t('chat.noKb'))),
        section(t('chat.abilities', { n: active.length }), 'bolt', h('ul', { class: 'cap-list' }, categories.map((category) => h('li', {},
          h('span', {}, toolCategory(category)), h('small', {}, active.filter((tool) => tool.category === category).map((tool) => toolLabel(tool.name, tool.label)).join(', ')))))));
      return;
    }
    const steps = meta.steps || [];
    const sources = meta.sources || [];
    const live = !!view.live;
    clear(railBody, context.el,
      steps.length ? section(t('chat.flow'), 'bolt', h('ol', { class: 'steps ablauf' }, steps.map((s) => stepRow(s, live)))) : null,
      sources.length ? section(t('chat.ctxSources', { n: sources.length }), 'shield', h('ul', { class: 'ctx-sources' }, sources.map((source) => h('li', {},
        h('button', { type: 'button', class: source.cited ? 'cited' : '', onClick: () => openSource(source) },
          h('span', { class: 'source-n' }, source.n),
          h('span', { class: 'source-text' }, h('strong', {}, source.title),
            h('small', {}, sourcePlace(source)),
            source.score !== null && source.score !== undefined
              ? h('span', { class: 'meter', title: t('chat.similarityPct', { pct: Math.round(source.score * 100) }) }, h('i', { style: { width: `${Math.round(source.score * 100)}%` } })) : null),
          h('span', { class: 'ctx-flag' }, source.cited ? t('chat.cited') : isWeb(source) ? t('chat.web') : source.score !== null && source.score !== undefined ? `${Math.round(source.score * 100)} %` : t('chat.keyword'))))))) : null,
      meta.route ? section(t('chat.dbChoice'), 'book',
        meta.route.focus?.length ? h('p', { class: 'small' }, `${meta.route.sticky ? t('chat.stillFocus') : t('chat.recognizedCap')}: `, meta.route.focus.map((f) => h('span', { class: 'tag person' }, f.name))) : null,
        h('ul', { class: 'route-list ok' }, (meta.route.used || []).map((u) => h('li', {}, h('strong', {}, u.name), h('small', {}, u.why)))),
        meta.route.excluded?.length ? h('ul', { class: 'route-list off' }, meta.route.excluded.map((e) => h('li', {}, h('strong', {}, e.name), h('small', {}, e.why)))) : null)
        : meta.knowledge_bases?.length ? section(t('chat.kbAccess'), 'book', h('div', { class: 'tag-cloud' }, meta.knowledge_bases.map((name) => h('span', { class: 'tag' }, name)))) : null,
      !steps.length && !sources.length && !live ? h('p', { class: 'muted small' }, t('chat.noTools')) : null);
  }

  async function loadOverview() {
    try { view.overview = await get('/overview'); } catch { return; }
    if (view.alive && view.tab === 'day') drawDay();
  }

  function drawDay() {
    const data = view.overview;
    const today = new Date().toLocaleDateString(locale(), { weekday: 'long', day: 'numeric', month: 'long' });
    if (!data) { clear(railBody, h('div', { class: 'day-head' }, h('strong', {}, today)), h('p', { class: 'muted small' }, h('span', { class: 'spinner' }), ` ${t('chat.loading')}`)); return; }
    const summary = [
      data.todo_count ? tn('chat.openTasks', data.todo_count) : t('chat.noOpenTasks'),
      data.overdue_count ? t('chat.overdueN', { n: data.overdue_count }) : null,
      data.schedule_count ? tn('chat.jobsActive', data.schedule_count) : null,
    ].filter(Boolean).join(' · ');

    const todoRow = (todo) => {
      const row = h('li', { class: `day-item ${todo.overdue ? 'overdue' : ''}` },
        h('button', {
          class: 'check', type: 'button', title: t('chat.markDone'),
          onClick: async () => {
            row.classList.add('done');
            try { await patch(`/todos/${todo.id}`, { status: 'erledigt' }); } catch (error) { toast(error.message, 'error'); }
            setTimeout(loadOverview, 380);
          },
        }, icon('check', 12)),
        h('a', { class: 'day-text', href: '#/aufgaben' }, h('strong', {}, todo.title),
          h('small', {}, todo.due_date ? (todo.overdue ? t('chat.overdueSince', { date: isoDateLabel(todo.due_date) }) : t('chat.dueOn', { date: isoDateLabel(todo.due_date) })) : t('chat.noDate'))),
        todo.priority === 'hoch' ? h('span', { class: 'prio', title: t('chat.highPrioTitle') }, t('chat.high')) : null);
      return row;
    };

    const memoryInput = h('input', { type: 'text', placeholder: t('chat.memoryPlaceholder'), maxlength: 300, 'aria-label': t('chat.memoryAria') });
    const memoryForm = h('form', {
      class: 'inline-form',
      onSubmit: async (event) => {
        event.preventDefault();
        if (!memoryInput.value.trim()) return;
        try { await post('/memories', { text: memoryInput.value }); await loadOverview(); } catch (error) { toast(error.message, 'error'); }
      },
    }, memoryInput, h('button', { class: 'icon-btn', type: 'submit', title: t('chat.cmd.merken') }, icon('plus', 16)));

    clear(railBody,
      h('div', { class: 'day-head' }, h('strong', {}, today), h('span', { class: 'muted small' }, summary)),
      h('section', { class: 'ctx-section' },
        h('h3', {}, icon('tasks', 14), t('chat.tasks'), h('span', { class: 'grow' }), h('a', { href: '#/aufgaben' }, t('chat.all'))),
        data.todos.length ? h('ul', { class: 'day-list' }, data.todos.map(todoRow))
          : h('p', { class: 'muted small' }, t('chat.allDone')),
        data.todo_count > data.todos.length ? h('a', { class: 'small', href: '#/aufgaben' }, t('chat.showMore', { n: data.todo_count - data.todos.length })) : null),
      h('section', { class: 'ctx-section' },
        h('h3', {}, icon('clock', 14), t('chat.plannedJobs'), h('span', { class: 'grow' }), h('a', { href: '#/auftraege' }, t('chat.manage'))),
        data.schedules.length ? h('ul', { class: 'day-list' }, data.schedules.map((plan) => h('li', { class: 'day-item' },
          h('span', { class: 'day-icon' }, icon('clock', 13)),
          h('a', { class: 'day-text', href: '#/auftraege' }, h('strong', {}, plan.title),
            h('small', {}, plan.next_run ? `${whenLabel(plan.next_run)} · ${plan.description}` : plan.description)))))
          : [h('p', { class: 'muted small' }, t('chat.jobsHint')),
            h('button', { class: 'btn small-btn', type: 'button', onClick: () => fill(t('chat.briefingPrompt')) }, icon('sunrise', 15), t('chat.briefing'))]),
      data.reminders.length ? h('section', { class: 'ctx-section' },
        h('h3', {}, icon('bell', 14), t('chat.reminders')),
        h('ul', { class: 'day-list' }, data.reminders.map((reminder) => h('li', { class: 'day-item' },
          h('span', { class: 'day-icon' }, icon('bell', 13)),
          h('span', { class: 'day-text' }, h('strong', {}, reminder.text), h('small', {}, whenLabel(reminder.due_at))))))) : null,
      h('section', { class: 'ctx-section' },
        h('h3', {}, icon('memory', 14), t('chat.memory'), h('span', { class: 'grow' }), data.memories.length > 5 ? h('a', { href: '#/profil' }, t('chat.allN', { n: data.memories.length })) : null),
        data.memories.length ? h('ul', { class: 'memory-list' }, data.memories.slice(0, 5).map((memory) => h('li', {},
          h('span', {}, memory.text),
          h('button', {
            class: 'chip-x', type: 'button', title: t('chat.forget'),
            onClick: async () => { try { await del(`/memories/${memory.id}`); } catch (error) { toast(error.message, 'error'); } loadOverview(); },
          }, icon('x', 12)))))
          : h('p', { class: 'muted small' }, t('chat.memoryHint')),
        memoryForm));
  }

  // --- Senden ---------------------------------------------------------------
  function setBusy(busy) {
    sendBtn.classList.toggle('stop', busy);
    sendBtn.title = busy ? t('chat.stopAnswer') : t('chat.send');
    clear(sendBtn, icon(busy ? 'stop' : 'send', busy ? 16 : 18));
  }

  async function stop() {
    if (!view.live || view.live.stopping) return;
    view.live.stopping = true;
    try { await post(`/conversations/${view.convId}/stop`); } catch (error) { toast(error.message, 'error'); }
  }

  async function regenerate() {
    if (view.live) return;
    try {
      const { text } = await del(`/conversations/${view.convId}/last-exchange`);
      let index = view.messages.length - 1;
      while (index > 0 && view.messages[index].role !== 'user') index -= 1;
      view.messages.splice(index);
      view.selected = null;
      drawMessages();
      send(text);
    } catch (error) { toast(error.message, 'error'); }
  }

  async function send(override, { voice = false } = {}) {
    const text = (typeof override === 'string' ? override : textarea.value).trim();
    if (!text || view.live) return;
    if (chips.querySelector('.loading')) { toast(t('chat.waitFile')); return; }
    closeSlash();
    if (typeof override !== 'string') { textarea.value = ''; autosize(); }
    try {
      if (!view.convId) {
        const conv = await post('/conversations');
        view.convId = conv.id;
        history.replaceState(null, '', `#/chat/${conv.id}`);
        syncTitle();
        refreshConversations();
      }
    } catch (error) { toast(error.message, 'error'); textarea.value = text; return; }

    const attachments = view.attachments;
    view.attachments = [];
    clear(chips);
    // Sicherheits-Überschreibung: Das Passwort steht auch im eigenen Fenster nie im Klartext
    const question = { id: `tmp-${Date.now()}`, role: 'user', content: maskOverride(text), meta: { ...(attachments.length ? { attachments } : {}), ...(voice ? { voice: true } : {}) } };
    const first = !view.messages.length;
    view.messages.push(question);
    const live = beginLive();
    if (first) { clear(thread); clear(scroller, thread); }
    thread.querySelectorAll('.regen').forEach((button) => button.remove());
    thread.append(messageEl(question, 'enter'), live.el);
    scroller.scrollTop = scroller.scrollHeight;
    updateContext();
    setTab('answer');

    const payload = { text, attachment_ids: attachments.map((a) => a.id) };
    if (voice) payload.voice = true;
    if (view.kbFilter.size) payload.kb_ids = [...view.kbFilter];
    if (view.model) Object.assign(payload, { provider: view.model.provider, model: view.model.model });
    await pump(live, (onEvent, signal) => streamMessage(view.convId, payload, onEvent, signal), { question, text });
  }

  /** Wieder anschließen: Die Antwort lief auf dem Server weiter, während man woanders war (anderer Bereich, Fenster
   * zu, Handy gesperrt). Erst kommt alles Bisherige, dann live der Rest. Läuft nichts mehr, steht sie im Verlauf. */
  async function reattach() {
    if (!view.alive || view.live || !view.convId) return;
    const live = beginLive({ resumed: true });  // setzt view.live sofort – kein zweites Anschließen
    thread.querySelectorAll('.regen').forEach((button) => button.remove());
    if (!view.messages.length) clear(scroller, thread);
    thread.append(live.el);
    follow();
    updateContext();
    setTab('answer');
    await pump(live, (onEvent, signal) => watchMessage(view.convId, onEvent, signal), { resumed: true });
  }

  /** Läuft nichts mehr: den gespeicherten Verlauf holen (die Antwort ist inzwischen fertig). */
  async function reloadMessages() {
    if (!view.alive || !view.convId) return false;
    try {
      const data = await get(`/conversations/${view.convId}`);
      if (!view.alive || view.live) return false;
      view.messages = data.messages;
      view.selected = null;
      drawMessages();
      updateContext();
      drawRail();
      if (data.running) { reattach(); return true; }
      return true;
    } catch { return false; }
  }

  /** Stream lesen. Reißt die Verbindung ab (Handy im Hintergrund, WLAN weg), läuft die Antwort auf dem Server weiter –
   * dann neu anschließen, statt sie verloren zu geben. */
  async function pump(live, streamer, { question = null, text = '', resumed = false } = {}) {
    let broken = false;
    let busyElsewhere = false;
    try {
      await streamer(live.onEvent, live.abort.signal);
      if (view.live === live && live.idle) {
        // nichts mehr am Laufen: Die Antwort ist schon fertig und steht im Verlauf
        dropLive(live);
        await reloadMessages();
        return;
      }
      if (view.live === live && !live.final) broken = true;
      else if (view.live === live) await live.done;
    } catch (error) {
      if (!view.alive) return;
      if (error.status === 409 && question) busyElsewhere = true;  // lief schon (z. B. aus einem anderen Fenster)
      else if (error.name === 'AbortError' || !error.status) broken = true;
      else {
        dropLive(live);
        toast(error.message, 'error');
      }
    } finally {
      if (view.alive && !broken && !busyElsewhere) {
        await refreshConversations();
        const conv = state.conversations.find((c) => c.id === view.convId);
        if (conv) titleEl.textContent = conv.title;
        if (!isTouch() && !talk.active) textarea.focus();
      }
    }
    if (!view.alive) return;
    if (busyElsewhere) {
      dropLive(live);
      const index = view.messages.indexOf(question);
      if (index >= 0) view.messages.splice(index, 1);
      drawMessages();
      if (!textarea.value) { textarea.value = text; autosize(); }
      toast(t('chat.stillWorking'));
      await reloadMessages();
      return;
    }
    if (broken) {
      dropLive(live);
      // Der Server schreibt weiter: kurz warten (Netz kommt nach dem Entsperren oft erst nach einem Moment zurück)
      for (const wait of [300, 1500, 4000, 10000]) {
        await new Promise((resolve) => setTimeout(resolve, wait));
        if (!view.alive || view.live) return;
        if (await reloadMessages()) return;
      }
      if (view.alive && !resumed) toast(t('chat.connLost'), 'error');
    }
  }

  function dropLive(live) {
    if (view.live !== live) return;
    cancelAnimationFrame(live.raf);
    view.live = null;
    live.el.remove();
    setBusy(false);
    updateContext();
    drawRail();
  }

  /** Blase für die entstehende Antwort samt Ereignis-Verarbeitung (für neue Fragen und fürs Wiederanschließen). */
  function beginLive({ resumed = false } = {}) {
    const body = h('div', { class: 'md' });
    const statusText = h('span', { class: 'shimmer' }, resumed ? t('chat.stillOnIt') : t('chat.thinking'));
    const status = h('div', { class: 'thinking' }, statusText);
    const stepsEl = h('ol', { class: 'steps live-steps' });
    const liveOrb = orb(28, 'pulse');
    const stepEls = new Map();
    let finished;
    const live = {
      target: '', shown: 0, raf: 0, last: 0, final: null, stopping: false, idle: false, resumed, seen: Date.now(),
      abort: new AbortController(),
      done: new Promise((resolve) => { finished = resolve; }),
      meta: { steps: [], sources: [], files: [], breakdown: null, usage: {}, provider: view.model?.provider, model: view.model?.model, context_window: view.model?.context_window || 0 },
      el: h('article', { class: 'msg assistant live enter' }, liveOrb, h('div', { class: 'bubble' }, stepsEl, status, body)),
    };
    view.live = live;
    view.selected = null;
    view.stick = true;
    setBusy(true);

    const cites = () => new Set(live.meta.sources.map((s) => s.n));
    const setStatus = (label) => { status.hidden = false; statusText.textContent = label; };

    const paint = () => {
      body.innerHTML = markdown(tidyPartial(live.target.slice(0, Math.floor(live.shown))), cites());
      decorateTail(body);
      follow();
    };

    const settle = (message) => {
      cancelAnimationFrame(live.raf);
      view.live = null;
      if (!message) { live.el.remove(); setBusy(false); finished(); reloadMessages(); return; }
      view.messages.push(message);
      view.selected = message.id;
      const el = messageEl(message, 'settled');
      live.el.replaceWith(el);
      announce(t('a11y.answer', { text: (el.querySelector('.md')?.textContent || '').trim().slice(0, 1200) }));  // read out once, complete
      el.classList.add('selected');
      setBusy(false);
      updateContext();
      drawRail();
      follow();
      loadOverview();
      finished();
    };

    // Der Text läuft gleichmäßig nach, auch wenn das Modell ihn stoßweise liefert.
    const tick = (now) => {
      live.raf = 0;
      if (!view.alive || view.live !== live) return;
      const elapsed = Math.min(now - (live.last || now), 80) || 16;
      live.last = now;
      const remaining = live.target.length - live.shown;
      if (remaining > 0) {
        const perFrame = live.final ? Math.max(8, remaining / 8) : Math.max(1.2, remaining / 16);
        live.shown = Math.min(live.target.length, live.shown + perFrame * (elapsed / 16.7));
        paint();
        if (live.meta.breakdown) live.meta.breakdown.answer = Math.round(live.shown / 3.6);
        updateContext();
      }
      if (live.shown >= live.target.length) {
        live.last = 0;
        if (live.final) settle(live.final);
        return;
      }
      live.raf = requestAnimationFrame(tick);
    };
    const run = () => {
      if (calmMotion()) { live.shown = live.target.length; paint(); if (live.final) settle(live.final); return; }
      if (!live.raf) live.raf = requestAnimationFrame(tick);
    };

    live.onEvent = (event) => {
      if (!view.alive || view.live !== live) return;
      live.seen = Date.now();
      if (event.type === 'idle') {
        live.idle = true;
      } else if (event.type === 'start') {
        if (!live.listed) { live.listed = true; refreshConversations(); }  // Seitenleiste: „Ægis schreibt hier“
        Object.assign(live.meta, { provider: event.provider, model: event.model, model_label: event.model_label || '', context_window: event.context_window || live.meta.context_window, breakdown: event.breakdown || live.meta.breakdown, knowledge_bases: event.knowledge_bases || live.meta.knowledge_bases, route: event.route || live.meta.route, memory: event.memory || live.meta.memory });
        if (event.kb_privacy) { live.meta.kb_privacy = event.kb_privacy; if (event.kb_privacy.switched && !live.target) setStatus(t('chat.statusLocalKb')); }
        if (event.model_route) { live.meta.model_route = event.model_route; if (!live.target) setStatus(`${t('chat.takesOver', { model: event.model_route.label })}${event.model_route.area ? ` · ${event.model_route.area}` : ''}`); }
        if (event.remote) { live.meta.remote = event.remote; if (!live.target) setStatus(t('chat.runsOn', { node: event.remote })); }
        updateContext();
        drawRail();
      } else if (event.type === 'delta') {
        if (!live.target) { status.hidden = true; liveOrb.classList.replace('pulse', 'writing'); }
        live.target += event.text;
        // Beim Wiederanschließen kommt der bisherige Text in einem Stück: sofort zeigen, nicht neu tippen
        if (live.resumed && !live.shown) { live.shown = live.target.length; paint(); }
        run();
      } else if (event.type === 'check') {  // answer complete, now each sentence is compared with its source
        setStatus(t('chat.cite.running'));
        follow();
      } else if (event.type === 'reset') {
        // Schon Gezeigtes war Nachdenken des Modells: sichtbaren Text neu setzen
        live.target = event.text || '';
        live.shown = Math.min(live.shown, live.target.length);
        paint();
      } else if (event.type === 'note') {
        cancelAnimationFrame(live.raf);
        Object.assign(live, { target: '', shown: 0, raf: 0, last: 0 });
        clear(body);
        const step = { kind: 'note', text: event.text };
        live.meta.steps.push(step);
        if (live.meta.breakdown) live.meta.breakdown.answer = 0;
        const row = stepRow(step, true);
        row.classList.add('enter');
        stepsEl.append(row);
        follow();
      } else if (event.type === 'step') {
        liveOrb.classList.replace('writing', 'pulse');
        setStatus(toolLabel(event.name, event.label));
        const step = { kind: 'tool', id: event.id, name: event.name, label: event.label, args: event.args };
        live.meta.steps.push(step);
        const row = stepRow(step, true);
        row.classList.add('enter');
        stepEls.set(event.id, row);
        stepsEl.append(row);
        follow();
        drawRail();
      } else if (event.type === 'step_done') {
        const step = live.meta.steps.find((s) => s.id === event.id);
        if (step) {
          Object.assign(step, { ok: event.ok, ms: event.ms, result: event.result });
          const row = stepRow(step, true);
          row.classList.add('landed');
          stepEls.get(event.id)?.replaceWith(row);
          stepEls.set(event.id, row);
        }
        live.meta.sources = event.sources;
        live.meta.files = event.files;
        live.meta.drops = event.drops || [];
        live.meta.breakdown = { ...event.breakdown, answer: live.meta.breakdown?.answer || 0 };
        setStatus(t('chat.writing'));
        updateContext();
        drawRail();
        follow();
      } else if (event.type === 'done') {
        live.final = event.message;
        if (event.ueberschreibung) window.dispatchEvent(new CustomEvent('aegis:ueberschreibung'));  // Banner sofort
        if (event.message?.meta?.drops?.some((drop) => drop.status !== 'abgelegt')) checkDrops();
        if (event.message?.meta?.shortcut || event.message?.meta?.steps?.some((s) => s.name === 'local_ai_mode')) syncLocalPill();
        // Seitenleiste im Chat angepasst (Werkzeug „seitenleiste“): linke Spalte sofort nachziehen
        if (event.message?.meta?.steps?.some((s) => s.name === 'seitenleiste')) window.dispatchEvent(new CustomEvent('aegis:nav'));
        // Fertig, während Ægis im Hintergrund lief: kurze Mitteilung
        localNotice(t('chat.answered'), String(event.message?.content || '').replace(/[#*_`>\[\]]/g, '').slice(0, 140), `/#/chat/${view.convId}`);
        if (live.shown >= live.target.length) settle(event.message); else run();
      } else if (event.type === 'error' || event.type === 'stopped') {
        settle(event.message);
      }
    };
    return live;
  }

  // Zurück im Fenster (Tab, App, Handy entsperrt): Hängt der Stream, neu anschließen; lief nichts, Verlauf auffrischen
  const onVisible = () => {
    if (document.visibilityState !== 'visible' || !view.alive || !view.convId) return;
    if (view.live) {
      if (Date.now() - view.live.seen > 20000) view.live.abort.abort();
      return;
    }
    get(`/conversations/${view.convId}`).then((data) => { if (data.running && view.alive && !view.live) reattach(); }).catch(() => {});
  };
  document.addEventListener('visibilitychange', onVisible);
  window.addEventListener('online', onVisible);
  // Desktop-Zugriff fertig (erlaubt im Chat oder in Telegram): Ergebnis-Nachricht ins Bild holen
  const onZugriff = (event) => {
    if (event.detail?.conversation_id !== view.convId) return;
    if (!view.live) { reloadMessages(); return; }
    setTimeout(() => onZugriff(event), 500);  // Antwort läuft noch: danach nachladen
  };
  window.addEventListener('aegis:zugriff', onZugriff);

  // --- Push-to-talk of the Mac and PC app (js/sprechtaste.js) --------------------
  const onSpoken = async (event) => {
    const wanted = event.detail.conversation_id;
    if (!view.alive || (wanted && wanted !== view.convId)) return;
    event.preventDefault();
    if (view.live) {  // speaking into a running answer replaces it
      try { await post(`/conversations/${view.convId}/stop`); } catch { /* it has just ended */ }
      for (let i = 0; i < 50 && view.live; i += 1) await new Promise((done) => { setTimeout(done, 100); });
    }
    if (view.alive) send(event.detail.text, { voice: true });
  };
  const onSpokenStop = () => { if (view.live && view.convId) post(`/conversations/${view.convId}/stop`).catch(() => {}); };
  window.addEventListener('aegis:gesprochen', onSpoken);
  window.addEventListener('aegis:gesprochen-stopp', onSpokenStop);

  // --- Sprache -----------------------------------------------------------------
  const talk = { active: false, phase: '', recorder: null };

  function setPhase(phase, label, hint) {
    talk.phase = phase;
    talkPanel.dataset.phase = phase;
    talkLabel.textContent = label;
    talkHint.textContent = hint;
    talkAction.hidden = !['listening', 'speaking'].includes(phase);
    clear(talkAction, icon(phase === 'speaking' ? 'mic' : 'send', 15), phase === 'speaking' ? t('chat.interrupt') : t('common.done'));
  }

  function level(value) {
    talkBars.querySelectorAll('i').forEach((bar, index) => {
      const shape = [0.55, 0.8, 1, 0.8, 0.55][index];
      bar.style.transform = `scaleY(${Math.max(0.12, Math.min(1, value * shape * 1.6))})`;
    });
  }

  function startTalk() {
    speaker.unlock(); // muss direkt im Antippen passieren (iPhone)
    if (talk.active) return;
    if (!micSupported()) { toast(t('chat.noMic'), 'error'); return; }
    if (!view.voice.stt) { toast(view.voice.stt_error || t('chat.noStt'), 'error'); return; }
    if (view.live) { toast(t('chat.waitAnswer')); return; }
    talk.active = true;
    closeSlash();
    talkPanel.hidden = false;
    composer.hidden = true;
    micBtn?.classList.add('on');
    listen();
  }

  async function listen() {
    if (!talk.active) return;
    setPhase('listening', t('chat.listening'), t('chat.listeningHint'));
    level(0);
    const recorder = new Recorder({ onLevel: level, onSilence: () => { if (talk.recorder === recorder) hear(); } });
    talk.recorder = recorder;
    try {
      await recorder.start();
    } catch (error) {
      talk.recorder = null;
      toast(micErrorText(error), 'error');
      endTalk();
    }
  }

  async function hear() {
    const recorder = talk.recorder;
    if (!recorder) return;
    talk.recorder = null;
    const spoke = recorder.spoke;
    const file = await recorder.stop();
    level(0);
    if (!talk.active) return;
    if (!file || file.size < 1200 || (!spoke && recorder.analyser)) {
      setPhase('listening', t('chat.heardNothing'), t('chat.again'));
      setTimeout(listen, 900);
      return;
    }
    setPhase('transcribing', t('chat.understanding'), t('chat.transcribing'));
    let text = '';
    try {
      ({ text } = await transcribe(file));
    } catch (error) {
      toast(error.message, 'error');
      endTalk();
      return;
    }
    if (!talk.active) return;
    text = (text || '').trim();
    if (!text) {
      setPhase('listening', t('chat.notUnderstood'), t('chat.again'));
      setTimeout(listen, 900);
      return;
    }
    if (text.length < 40) {  // „Stopp“ ends live sessions on the Mac or PC (nightly list D15)
      const { stopp, beendet } = await post('/zugriff/gesprochen', { text }).catch(() => ({}));
      if (stopp && beendet) {
        window.dispatchEvent(new CustomEvent('aegis:zugriff-sitzung', { detail: { alle: true } }));
        toast(t('zugriff.sprechen.gestoppt'));
        endTalk();
        return;
      }
    }
    setPhase('thinking', t('chat.thinkingDots'), t('chat.quote', { text: text.length > 120 ? `${text.slice(0, 117)}…` : text }));
    await send(text, { voice: true });
    if (!talk.active) return;
    const answer = view.messages[view.messages.length - 1];
    if (answer?.role === 'assistant' && !answer.meta?.error && view.voice.tts) {
      setPhase('speaking', t('chat.speaking'), t('chat.speakingHint'));
      try {
        await speaker.say(answer.content);
      } catch (error) {
        toast(error.message, 'error');
      }
    }
    if (talk.active) listen();
  }

  function talkPrimary() {
    if (talk.phase === 'listening' && talk.recorder) hear();
    else if (talk.phase === 'speaking') { speaker.stop(); }
  }

  function endTalk() {
    talk.active = false;
    talk.recorder?.cancel();
    talk.recorder = null;
    speaker.stop();
    talkPanel.hidden = true;
    composer.hidden = false;
    micBtn?.classList.remove('on');
  }

  async function readAloud(message, button) {
    speaker.unlock();
    if (button.classList.contains('playing')) { speaker.stop(); return; }
    thread.querySelectorAll('.read-aloud.playing').forEach((other) => other.classList.remove('playing'));
    button.classList.add('playing', 'loading');
    clear(button, h('span', { class: 'spinner' }), t('chat.loadingShort'));
    try {
      await speaker.say(message.content, { onStart: () => { button.classList.remove('loading'); clear(button, icon('stop', 13), t('chat.stop')); } });
    } catch (error) {
      toast(error.message, 'error');
    } finally {
      button.classList.remove('playing', 'loading');
      clear(button, icon('volume', 13), t('chat.read'));
    }
  }

  drawMessages();
  updateContext();
  drawRail();
  loadOverview();
  if (state.user.role === 'admin' && !view.messages.length) {
    Promise.all([get('/users'), get('/telegram/status')]).then(([users, telegram]) => {
      view.setup = { users: users.length, telegram: !!telegram.running };
      if (view.alive && !view.messages.length && !view.live) drawMessages();
    }).catch(() => {});
  }
  if (!isTouch()) textarea.focus();
  importShared(query);
  let pending = null;
  try {
    pending = JSON.parse(sessionStorage.getItem('aegis-pending-prompt') || 'null');
    sessionStorage.removeItem('aegis-pending-prompt');
  } catch { pending = null; }
  if (pending && pending.conversation === conversationId && pending.text) send(pending.text);
  else if (resume) reattach();  // Antwort lief weiter, während man woanders war
  return () => {
    view.alive = false;
    document.removeEventListener('visibilitychange', onVisible);
    window.removeEventListener('online', onVisible);
    window.removeEventListener('aegis:zugriff', onZugriff);
    window.removeEventListener('aegis:gesprochen', onSpoken);
    window.removeEventListener('aegis:gesprochen-stopp', onSpokenStop);
    if (view.live) { view.live.abort.abort(); refreshConversations(); }  // läuft auf dem Server weiter
    if (talk.active) endTalk();
    speaker.stop();
    if (view.live) cancelAnimationFrame(view.live.raf);
    document.removeEventListener('mousedown', outsideSlash);
    document.querySelector('.popover')?.remove();
  };
}
