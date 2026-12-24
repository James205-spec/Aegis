// Einstieg: Anmeldung, Rahmen (Seitenleiste), Hash-Routing, Befehlspalette.
// i18n: all texts from the catalog
import { del, get, patch, post, put } from './api.js';
import { actionSheet, clear, confirmDialog, dragToClose, h, icon, initials, orb, promptDialog, relTime, swallowGhostTaps, tabIcon, toast, whenDropdownsClosed, zoomK } from './ui.js';
import { isEntry, lastIn, lastPlace, remember } from './resume.js';
import { LOGIN_LANGUAGE, renderAuth } from './views/auth.js';
import { renderChat } from './views/chat.js';
import { renderKnowledge, renderSource } from './views/knowledge.js';
import { renderSearchQuality } from './views/suchqualitaet.js';
import { renderTodos } from './views/todos.js';
import { renderSkills } from './views/skills.js';
import { renderTrading } from './views/trading.js';
import { renderVerkehrskameras } from './views/verkehrskameras.js';
import { renderSchedules } from './views/schedules.js';
import { renderAudit, renderSettings, renderUsers } from './views/admin.js';
import { renderProfile } from './views/profile.js';
import { renderIphoneWidget } from './views/iphone-widget.js';
import { renderOsint } from './views/osint.js';
import { renderWhatsapp } from './views/whatsapp.js';
import { renderMails } from './views/mails.js';
import { renderAufnahmen } from './views/aufnahmen.js';
import { renderRadar } from './views/radar.js';
import { renderFinetune } from './views/finetune.js';
import { renderLokal } from './views/lokal.js';
import { renderHardwareCheck } from './views/lokal-hardware.js';
import { renderModellordner } from './views/lokal-ordner.js';
import { renderStart } from './views/start.js';
import { closeTerminal, openTerminal } from './views/terminal.js';
import { renderTeam } from './views/team.js';
import { renderAkten } from './views/akten.js';
import { renderProjekte } from './views/projekte.js';
import { renderLabor } from './views/labor.js';
import { renderNavShop } from './views/navshop.js';
import { renderVerbrauch } from './views/verbrauch.js';
import { renderEinrichten } from './views/einrichten.js';
import { renderZustand } from './views/zustand.js';
import { renderNetz } from './views/netz.js';
import { renderWeihnachten } from './views/weihnachten.js';
import { forgetPlaces } from './netzgraph.js';
import { renderLive } from './views/live.js';
import { liveButton } from './leitstand.js';
import { avatar } from './avatar.js';
import { deviceAction, loadDeviceUpdate } from './views/server.js';
import { watchOverride } from './ueberschreibung.js';
import {
  desktopApp, install, installMode, isStandalone, onInstallChange, registerServiceWorker, setBadge, syncDisplayClasses, watchConnection, watchKeyboard,
} from './pwa.js';
import {
  appBar, backTarget, coverWith, dismissKeyboardOnDrag, forgetPages, isPhone, keepPage, keptPage, lockZoom, navKind, onLongPress, pageMemory, skeletonLater, swipeActions, watchBackSwipe, watchPullToRefresh,
} from './native.js';
import { stopDrops, watchDrops } from './drops.js';
import { pageShown, shortcutsDialog, skipLink, watchAccess } from './zugang.js';
import { applyFarbwelt } from './farben.js';
import { applyWinter } from './winter.js';
import { initLanguage, setLanguage, t } from './i18n.js';
import { watchTalkKey } from './sprechtaste.js';
import { enablePush, pushSupport, currentSubscription, watchPushMessages } from './push.js';

export const state = { user: null, company: '', features: {}, conversations: [], cleanup: null, convQuery: '', nav: null };
// Role names in the interface language (getters, so every page that reads ROLE_LABELS[role] follows a language switch)
export const ROLE_LABELS = Object.defineProperties({}, Object.fromEntries(['admin', 'manager', 'mitarbeiter']
  .map((id) => [id, { get: () => t(`role.${id}`), enumerable: true }])));
const root = document.getElementById('app');
const MAC = /Mac|iPhone|iPad/.test(navigator.platform || '');

// --- Farbschema ---------------------------------------------------------------
function applyTheme(theme) {
  if (theme) document.documentElement.dataset.theme = theme;
  else delete document.documentElement.dataset.theme;
  syncDisplayClasses(currentTheme());
}
function currentTheme() {
  return document.documentElement.dataset.theme
    || (window.matchMedia('(prefers-color-scheme: light)').matches ? 'light' : 'dark');
}
function toggleTheme() {
  const next = currentTheme() === 'dark' ? 'light' : 'dark';
  applyTheme(next);
  try { localStorage.setItem('aegis-theme', next); } catch { /* egal */ }
  document.querySelectorAll('.theme-btn').forEach((button) => button.replaceChildren(icon(next === 'dark' ? 'sun' : 'moon')));
}
try { applyTheme(localStorage.getItem('aegis-theme')); } catch { applyTheme(null); /* ohne Speicher: Systemvorgabe */ }
window.matchMedia('(prefers-color-scheme: light)').addEventListener?.('change', () => syncDisplayClasses(currentTheme()));

// --- Routing --------------------------------------------------------------------
export function navigate(hash) {
  if (location.hash === hash) route();
  else location.hash = hash;
}

function parseHash() {
  const raw = location.hash.replace(/^#\/?/, '');
  const [path, query = ''] = raw.split('?');
  return { parts: path.split('/').filter(Boolean).map(decodeURIComponent), query: new URLSearchParams(query) };
}

// Hauptnavigation (0.49.0): Startseite und KI-Team vorn; Lokale KI und Feintuning stecken im Labor
// (die Adressen #/lokal und #/feintuning bleiben, im Labor als Karten).
const BASE_NAV = [
  { id: 'start', icon: 'home' },
  { id: 'chat', icon: 'chat' },
  { id: 'team', icon: 'users' },
  { id: 'akten', icon: 'folder' },
  { id: 'projekte', icon: 'code' },
  { id: 'wissen', icon: 'book' },
  { id: 'recherche', icon: 'radar', feature: 'osint' },
  { id: 'whatsapp', icon: 'bubbles', feature: 'whatsapp' },
  { id: 'mails', icon: 'mail', feature: 'mail' },
  { id: 'aufnahmen', icon: 'mic', feature: 'aufnahmen' },
  { id: 'radar', icon: 'pulse', feature: 'radar' },
  { id: 'aufgaben', icon: 'tasks' },
  { id: 'auftraege', icon: 'clock' },
  { id: 'trading', icon: 'trend', feature: 'trading' },
  { id: 'skills', icon: 'spark' },
  { id: 'labor', icon: 'flask' },
];  // labels: catalog keys nav.<id>
// Unterseiten, bei denen ein Navigationspunkt aktiv bleibt
const NAV_ALIASES = { quelle: 'wissen', lokal: 'labor', feintuning: 'labor', akten: 'team', projekte: 'team', live: 'chat' };
// Tab-Leiste auf dem Handy: die vier häufigsten Ziele, alles andere (Wissen, Recherche, Labor …) unter „Mehr“.
// Ausdrücklich benannt – sonst rutscht jeder neue Bereich ohne Schalter in die Leiste (so geschehen mit „Lokale KI“).
const TAB_IDS = ['start', 'chat', 'team', 'wissen'];  // Akten und Projekte sind Reiter unter „AI Team“
const TABS = TAB_IDS.map((id) => BASE_NAV.find((item) => item.id === id));
// Symbole der Tab-Leiste: eigene Fassungen mit Umriss/gefüllt (ui.js TAB_ICONS), „Mehr“ als Raster wie ein App-Menü
const TAB_ICON = { start: 'home', chat: 'chat', team: 'users', wissen: 'book', more: 'grid' };
const ADMIN_NAV = [
  { id: 'benutzer', icon: 'users' },
  { id: 'einstellungen', icon: 'settings' },
  { id: 'protokoll', icon: 'list' },
];

// --- Linke Spalte zum Selbstzusammenstellen (aegis/navigation.py) ----------------------------------------------------
// Katalog und eigene Auswahl kommen vom Server (gleicht sich zwischen allen Geräten ab). BASE_NAV/ADMIN_NAV oben sind
// nur noch der Notfall, falls /api/navigation nicht antwortet – dann sieht die Spalte aus wie früher.
function fallbackNav() {
  const items = [...BASE_NAV.filter((item) => !item.feature || state.features?.[item.feature])
    .map((item) => ({ ...item, admin: false, category: 'Arbeiten' })),
  ...(state.user?.role === 'admin' ? ADMIN_NAV.map((item) => ({ ...item, admin: true, category: 'Verwaltung' })) : [])]
    .map((item) => ({ ...item, href: `#/${item.id}`, description: '', pinned: true, new: false }));
  return { items, pinned: items.map((item) => item.id), custom: false, new_count: 0, categories: ['Arbeiten', 'Verwaltung'], fallback: true };
}
// Labels and categories in the interface language (catalog keys nav.<id> and navcat.<category>, js/i18n.js); the
// server keeps sending German, which also stays the fallback for entries without a key (e.g. new ones).
function translateNav(nav) {
  const cat = (name) => t(`navcat.${name}`, null, name);
  return { ...nav, categories: (nav.categories || []).map(cat),
    items: (nav.items || []).map((item) => ({ ...item, label: t(`nav.${item.id}`, null, item.label),
      description: t(`navdesc.${item.id}`, null, item.description), category: cat(item.category) })) };
}
export async function loadNav() {
  try { state.nav = translateNav(await get('/navigation')); } catch { if (!state.nav) state.nav = translateNav(fallbackNav()); }
  return state.nav;
}
export function pinnedItems() {
  const byId = new Map((state.nav?.items || []).map((item) => [item.id, item]));
  return (state.nav?.pinned || []).map((id) => byId.get(id)).filter(Boolean);
}
// Gerade gezogener Eintrag (Seitenleiste ↔ Shop), für beide Seiten sichtbar
export const navDrag = { id: null, from: null };
let navSaveNo = 0;
/** Neue Reihenfolge sofort zeigen, im Hintergrund speichern (die letzte Änderung gewinnt). */
export function setPinned(ids) {
  if (!state.nav || state.nav.fallback) { toast(t('shell.navSaveFailed'), 'error'); return; }
  state.nav.pinned = [...ids];
  state.nav.items.forEach((item) => { item.pinned = ids.includes(item.id); });
  renderNav();
  window.dispatchEvent(new CustomEvent('aegis:nav-changed'));
  const no = ++navSaveNo;
  put('/navigation', { pinned: ids }).then((data) => {
    if (no !== navSaveNo) return;
    state.nav = translateNav(data);
    renderNav();
    window.dispatchEvent(new CustomEvent('aegis:nav-changed'));
  }).catch((error) => { toast(error.message, 'error'); loadNav().then(() => { renderNav(); window.dispatchEvent(new CustomEvent('aegis:nav-changed')); }); });
}
export function pinItem(id, index = null) {
  const rest = state.nav.pinned.filter((item) => item !== id);
  rest.splice(index === null ? rest.length : Math.max(0, Math.min(rest.length, index)), 0, id);
  setPinned(rest);
}
export function unpinItem(id) { setPinned(state.nav.pinned.filter((item) => item !== id)); }
export function navEditing() { return parseHash().parts[0] === 'seitenleiste'; }

/** Aktiver Eintrag: die längste passende Adresse („recherche/tief“ schlägt „recherche“), sonst Unterseiten-Alias. */
function markActive() {
  const raw = location.hash.replace(/^#\/?/, '') || 'start';
  const fits = (key) => raw === key || ['/', '?', '&'].some((sep) => raw.startsWith(key + sep));
  let best = null;
  let bestLen = -1;
  root.querySelectorAll('.side-nav .nav-item[data-href]').forEach((link) => {
    const key = link.dataset.href.replace(/^#\/?/, '');
    if (fits(key) && key.length > bestLen) { best = link; bestLen = key.length; }
  });
  if (!best) {
    const alias = NAV_ALIASES[raw.split(/[/?]/)[0]];
    if (alias) best = root.querySelector(`.side-nav .nav-item[data-nav="${alias}"]`);
  }
  root.querySelectorAll('.side-nav .nav-item').forEach((link) => link.classList.toggle('active', link === best));
}

function navLink(item, editing) {
  const link = h('a', {
    class: 'nav-item', href: item.href, dataset: { nav: item.id, href: item.href }, title: editing ? t('shell.dragToMove', { label: item.label }) : railOn() ? item.label : null,
    draggable: editing ? 'true' : null,
  }, icon(item.icon), h('span', {}, item.label),
  item.id === 'labor' && state.features?.lokal ? h('i', { class: 'nav-local', title: t('shell.localMode') }) : null,
  editing ? h('button', {
    class: 'nav-remove', type: 'button', title: t('shell.unpinTitle', { label: item.label }), 'aria-label': t('shell.unpinAria', { label: item.label }),
    onClick: (event) => { event.preventDefault(); event.stopPropagation(); unpinItem(item.id); },
  }, icon('x', 13)) : null);
  if (editing) {
    link.addEventListener('dragstart', (event) => {
      navDrag.id = item.id;
      navDrag.from = 'side';
      event.dataTransfer.effectAllowed = 'move';
      event.dataTransfer.setData('text/plain', item.label);
      document.body.classList.add('nav-dragging', 'nav-dragging-side');
      requestAnimationFrame(() => link.classList.add('dragging'));
    });
    link.addEventListener('dragend', endNavDrag);
  }
  return link;
}
export function endNavDrag() {
  navDrag.id = null;
  navDrag.from = null;
  document.body.classList.remove('nav-dragging', 'nav-dragging-side', 'nav-dragging-shop');
  root.querySelectorAll('.nav-item.dragging, .drop-before, .drop-after').forEach((el) => el.classList.remove('dragging', 'drop-before', 'drop-after'));
  root.querySelector('.side-nav')?.classList.remove('drop-on', 'drop-end');
}

/** Wohin der gezogene Eintrag in der Spalte käme: vor oder hinter den nächstgelegenen Eintrag (auch zweispaltig). */
function dropSlot(box, x, y) {
  const links = [...box.querySelectorAll('.nav-item')].filter((link) => link.dataset.nav !== navDrag.id);
  let best = null;
  let bestDist = Infinity;
  for (const link of links) {
    const r = link.getBoundingClientRect();
    const dx = Math.max(r.left - x, 0, x - r.right);
    const dy = Math.max(r.top - y, 0, y - r.bottom);
    const dist = dx * dx + dy * dy * 4;
    if (dist < bestDist) { bestDist = dist; best = { link, r }; }
  }
  if (!best) return { link: null, after: true };
  const { r } = best;
  const sameRow = y >= r.top && y <= r.bottom;
  const after = sameRow && r.width < box.getBoundingClientRect().width * 0.7 ? x > r.left + r.width / 2 : y > r.top + r.height / 2;
  return { link: best.link, after };
}

function watchNavDrop(box) {
  box.addEventListener('dragover', (event) => {
    if (!navDrag.id || !navEditing()) return;
    event.preventDefault();
    event.dataTransfer.dropEffect = navDrag.from === 'shop' ? 'copy' : 'move';
    box.querySelectorAll('.drop-before, .drop-after').forEach((el) => el.classList.remove('drop-before', 'drop-after'));
    const slot = dropSlot(box, event.clientX, event.clientY);
    box.classList.add('drop-on');
    box.classList.toggle('drop-end', !slot.link);
    slot.link?.classList.add(slot.after ? 'drop-after' : 'drop-before');
  });
  box.addEventListener('dragleave', (event) => {
    if (box.contains(event.relatedTarget)) return;
    box.classList.remove('drop-on', 'drop-end');
    box.querySelectorAll('.drop-before, .drop-after').forEach((el) => el.classList.remove('drop-before', 'drop-after'));
  });
  box.addEventListener('drop', (event) => {
    if (!navDrag.id) return;
    event.preventDefault();
    const slot = dropSlot(box, event.clientX, event.clientY);
    const order = [...box.querySelectorAll('.nav-item')].map((link) => link.dataset.nav).filter((id) => id !== navDrag.id);
    let index = slot.link ? order.indexOf(slot.link.dataset.nav) + (slot.after ? 1 : 0) : order.length;
    if (index < 0) index = order.length;
    // Reihenfolge der Spalte: sichtbare Einträge in DOM-Reihenfolge, dazu gerade nicht sichtbare (bleiben hinten)
    const id = navDrag.id;
    order.splice(index, 0, id);
    const hidden = state.nav.pinned.filter((item) => !order.includes(item) && item !== id);
    endNavDrag();
    setPinned([...order, ...hidden]);
  });
}

// --- Linke Spalte 0.82.0: einklappbar (nur Symbole), Verwaltung zuklappbar, Team-Leiste -------------------------
const RAIL_KEY = 'aegis.spalte.schmal';
const FOLD_KEY = 'aegis.spalte.verwaltung-zu';
function readFlag(key) { try { return localStorage.getItem(key) === '1'; } catch { return false; } }
function writeFlag(key, on) { try { localStorage.setItem(key, on ? '1' : '0'); } catch { /* privater Modus */ } }
function railOn() { return readFlag(RAIL_KEY) && !isPhone(); }
function adminFolded() { return readFlag(FOLD_KEY); }
function setAdminFolded(on) { writeFlag(FOLD_KEY, on); }
function applyRail() {
  const on = railOn();
  root.querySelector('.layout')?.classList.toggle('schmal', on);
  const btn = root.querySelector('.rail-btn');
  if (btn) { btn.title = on ? t('shell.railOpen') : t('shell.railClose'); btn.setAttribute('aria-pressed', String(on)); }
}
function toggleRail() { writeFlag(RAIL_KEY, !readFlag(RAIL_KEY)); applyRail(); renderNav(); renderSideTeam(); }

// Team-Leiste: wer im KI-Team ist und wer gerade arbeitet – ein Tipp öffnet den Mitarbeiter. Leichte Liste
// (/api/team/kurz), nur wenn „AI Team“ in der Spalte steht; aufgefrischt mit der Spalte und alle 30 s, solange sichtbar.
let sideTeam = { agents: null, at: 0, loading: false };
async function loadSideTeam(force = false) {
  if (sideTeam.loading || (!force && Date.now() - sideTeam.at < 25000)) return;
  sideTeam.loading = true;
  try { sideTeam = { agents: (await get('/team/kurz')).agents, at: Date.now(), loading: false }; } catch { sideTeam.loading = false; sideTeam.at = Date.now(); }
  renderSideTeam();
}
const SIDE_STATUS = ['arbeitet', 'wartet', 'bereit', 'pausiert'];  // catalog keys team.status.<status>
function renderSideTeam() {
  const box = document.getElementById('side-team');
  if (!box) return;
  const shown = state.nav && pinnedItems().some((item) => item.id === 'team') && !navEditing();
  if (!shown) { clear(box); box.hidden = true; return; }
  if (!sideTeam.agents) { box.hidden = true; loadSideTeam(); return; }
  const agents = sideTeam.agents;
  box.hidden = !agents.length;
  const busy = agents.filter((a) => a.status === 'arbeitet').length;
  const current = location.hash.match(/^#\/team\/([^/?]+)/)?.[1];
  clear(box,
    h('a', { class: 'nav-label side-team-head', href: '#/team' }, h('span', {}, t('shell.yourTeam')),
      busy ? h('small', { class: 'side-team-busy' }, h('i'), t('shell.teamBusy', { n: busy })) : h('small', {}, `${agents.length}`)),
    h('div', { class: 'side-team-row' }, agents.slice(0, 8).map((a) => h('a', {
      class: `side-agent ${a.id === current ? 'active' : ''}`, href: `#/team/${a.id}`, title: `${a.name}${a.role ? ` · ${a.role}` : ''} – ${SIDE_STATUS.includes(a.status) ? t(`team.status.${a.status}`) : a.status}`,
    }, avatar(a.avatar, { size: 38, status: a.status }), h('span', {}, a.name)))));
}

function renderNav() {
  const box = document.getElementById('side-nav');
  if (!box || !state.nav) return;
  const editing = navEditing();
  const items = pinnedItems();
  const main = items.filter((item) => !item.admin);
  const admin = items.filter((item) => item.admin);
  box.classList.toggle('editing', editing);
  box.closest('.sidebar')?.classList.toggle('nav-editing', editing);
  clear(box,
    editing ? h('div', { class: 'nav-edit-hint' }, icon('settings', 13), h('span', {}, t('shell.editHint'))) : null,
    h('nav', { 'aria-label': t('shell.mainNav') }, main.map((item) => navLink(item, editing))),
    editing ? h('div', { class: 'nav-drop-end' }, icon('plus', 14), t('shell.dropHere')) : null,
    admin.length ? [
      h('button', {
        class: `nav-label nav-fold ${adminFolded() && !editing ? 'folded' : ''}`, type: 'button', 'aria-expanded': String(!adminFolded() || editing),
        onClick: () => { setAdminFolded(!adminFolded()); renderNav(); },
      }, h('span', {}, t('navcat.Verwaltung')), icon('chevron', 11)),
      adminFolded() && !editing && !admin.some((item) => location.hash.startsWith(item.href)) ? null
        : h('nav', { 'aria-label': t('navcat.Verwaltung') }, admin.map((item) => navLink(item, editing))),
    ] : null);
  renderSideTeam();
  const gear = root.querySelector('.gear-btn');
  if (gear) {
    gear.classList.toggle('active', editing);
    gear.classList.toggle('has-new', !editing && (state.nav.new_count || 0) > 0);
    const fresh = state.nav.new_count || 0;
    gear.title = editing ? t('common.done') : fresh === 1 ? t('shell.customizeNew1') : fresh ? t('shell.customizeNewN', { n: fresh }) : t('shell.customize');
  }
  markActive();
}
let navReturn = '#/start';
/** Zahnrad: Shop öffnen bzw. (im Shop) zurück dorthin, wo man vorher war. */
export function toggleNavShop() {
  if (navEditing()) navigate(navReturn);
  else { navReturn = location.hash && !location.hash.startsWith('#/seitenleiste') ? location.hash : '#/start'; navigate('#/seitenleiste'); }
}
export function leaveNavShop() { navigate(navReturn); }

let convTimer = 0;
export async function refreshConversations() {
  try {
    state.conversations = await get('/conversations');
  } catch { state.conversations = []; }
  renderConversationList();
  // Schreibt Ægis noch irgendwo (auch ohne zuzusehen): Verlauf nachziehen, bis alles fertig ist
  clearTimeout(convTimer);
  if (state.conversations.some((conv) => conv.running)) {
    convTimer = setTimeout(() => whenDropdownsClosed(() => { if (state.user) refreshConversations(); }), 4000);
  }
}

// --- Verlauf: nach Tagen gruppiert, durchsuchbar, umbenennen und löschen -------------
function dayGroup(ts) {
  const now = new Date();
  const today = new Date(now.getFullYear(), now.getMonth(), now.getDate()).getTime() / 1000;
  if (ts >= today) return t('history.today');
  if (ts >= today - 86400) return t('history.yesterday');
  if (ts >= today - 7 * 86400) return t('history.week');
  return t('history.older');
}

function conversationRow(conv, active) {
  const act = (handler) => async (event) => {
    event.preventDefault();
    event.stopPropagation();
    try { await handler(); } catch (error) { toast(error.message, 'error'); }
  };
  const rename = async () => {
    const next = await promptDialog(t('conv.renameTitle'), t('conv.titleLabel'), conv.title);
    if (!next) return;
    await patch(`/conversations/${conv.id}`, { title: next });
    if (conv.id === active) navigate(`#/chat/${conv.id}`);
    refreshConversations();
  };
  const remove = async () => {
    if (!await confirmDialog(t('conv.deleteTitle'), t('conv.deleteText', { title: conv.title }))) return;
    await del(`/conversations/${conv.id}`);
    if (conv.id === active) navigate('#/chat');
    refreshConversations();
  };
  const row = h('a', { class: `conv ${conv.id === active ? 'active' : ''}`, href: `#/chat/${conv.id}`, title: conv.title },
    conv.dossier_id ? icon('folder', 14) : conv.social_contact_id ? icon('bubbles', 14) : conv.channel === 'telegram' ? icon('telegram', 14) : conv.channel === 'auftrag' ? icon('clock', 14) : null,
    h('span', { class: 'conv-title' }, conv.title),
    conv.running ? h('span', { class: 'conv-live', title: t('conv.running') }, h('span', { class: 'spinner' })) : null,
    h('span', { class: 'conv-time' }, relTime(conv.updated_at)),
    h('span', { class: 'conv-actions' },
      h('button', { class: 'icon-btn', type: 'button', title: t('common.rename'), onClick: act(rename) }, icon('edit', 13)),
      h('button', { class: 'icon-btn', type: 'button', title: t('conv.delete'), onClick: act(remove) }, icon('trash', 13))));
  // Handy: lange drücken → Aktionsblatt (wie in WhatsApp)
  onLongPress(row, () => actionSheet({
    title: conv.title,
    actions: [{ label: t('common.open'), icon: 'chat', run: () => navigate(`#/chat/${conv.id}`) },
      { label: t('common.rename'), icon: 'edit', run: rename }, { label: t('common.delete'), icon: 'trash', danger: true, run: remove }],
  }));
  // Handy: nach links wischen → Umbenennen und Löschen (wie in WhatsApp)
  return swipeActions(row, [{ label: t('common.rename'), icon: 'edit', run: () => rename().catch((error) => toast(error.message, 'error')) },
    { label: t('common.delete'), icon: 'trash', danger: true, run: () => remove().catch((error) => toast(error.message, 'error')) }]);
}

function renderConversationList() {
  const list = document.getElementById('conversation-list');
  if (!list) return;
  const { parts } = parseHash();
  const active = parts[0] === 'chat' ? parts[1] : null;
  const search = document.getElementById('conversation-search');
  if (search) search.hidden = state.conversations.length < 5 && !state.convQuery;
  const needle = state.convQuery.trim().toLowerCase();
  const shown = needle ? state.conversations.filter((conv) => conv.title.toLowerCase().includes(needle)) : state.conversations;
  if (!shown.length) {
    clear(list, h('p', { class: 'muted small pad' }, needle ? t('conv.noneFound') : t('conv.none')));
    return;
  }
  let group = '';
  clear(list, shown.map((conv) => {
    const row = conversationRow(conv, active);
    const label = dayGroup(conv.updated_at);
    if (label === group) return row;
    group = label;
    return [h('div', { class: 'conv-group' }, label), row];
  }));
}

let lastNoticeId = null;
let bellCache = null;  // { at, data } – beim Seitenwechsel nicht jedes Mal neu beim Pi fragen
async function renderBell(button, { fresh = true } = {}) {
  let data;
  const uid = state.user?.id;
  if (!fresh && bellCache?.uid === uid && Date.now() - bellCache.at < 30000) data = bellCache.data;
  else {
    try { data = await get('/notifications'); } catch { return; }
    bellCache = { uid, at: Date.now(), data };
  }
  if (!button.isConnected) return;
  announce(data.items);
  button.classList.toggle('has-unread', data.unread > 0);
  root.querySelector('.tab.more')?.classList.toggle('has-unread', data.unread > 0);
  setBadge(data.unread);
  button.onclick = async () => {
    // Glocke noch einmal antippen schließt die Liste wieder (statt sie neu zu öffnen)
    const open = document.querySelector('.popover.notifications');
    if (open) { open.remove(); return; }
    document.querySelector('.popover')?.remove();
    const pop = h('div', { class: 'popover glass notifications' },
      h('h3', {}, t('notify.title')),
      data.items.length ? data.items.map((item) => h('a', { class: `notice ${item.read ? '' : 'unread'}`, href: item.link || '#/aufgaben' },
        h('span', {}, item.text), h('time', {}, relTime(item.created_at))))
        : h('p', { class: 'muted small' }, t('notify.none')));
    document.body.append(pop);
    const k = zoomK();
    const rect = button.getBoundingClientRect();
    pop.style.left = `${Math.max(12, rect.left / k)}px`;
    pop.style.bottom = `${(window.innerHeight - rect.top) / k + 8}px`;
    const dismiss = () => { pop.remove(); document.removeEventListener('click', close, true); swallowGhostTaps(); };
    const close = (event) => {
      if (!pop.isConnected) { document.removeEventListener('click', close, true); return; }
      if (button.contains(event.target)) {  // Glocke: zu, und nicht gleich wieder auf
        event.preventDefault(); event.stopPropagation(); dismiss(); return;
      }
      if (!pop.contains(event.target)) {
        // Handy: Blatt daneben antippen schließt nur das Blatt und löst nichts darunter aus (wie ein Hintergrund)
        if (window.matchMedia('(hover: none)').matches) { event.preventDefault(); event.stopPropagation(); }
        dismiss();
      } else if (event.target.closest('a')) dismiss();
    };
    setTimeout(() => document.addEventListener('click', close, true));
    // Handy: Blatt von unten – nach unten wegziehen schließt es
    pop.prepend(h('span', { class: 'sheet-grabber', 'aria-hidden': 'true' }));
    dragToClose(pop, dismiss);
    if (data.unread) {
      await post('/notifications/read');
      button.classList.remove('has-unread');
      root.querySelector('.tab.more')?.classList.remove('has-unread');
      data.unread = 0;
      setBadge(0);
    }
  };
}

/** Mac-App: neue Benachrichtigungen als Mitteilung im Mitteilungszentrum (Web-Push gibt es dort nicht). */
function announce(items) {
  const newest = items.reduce((max, item) => Math.max(max, item.id), 0);
  if (lastNoticeId !== null && desktopApp()?.notify) {
    items.filter((item) => !item.read && item.id > lastNoticeId).slice(0, 3).reverse()
      .forEach((item) => desktopApp().notify({ title: 'Ægis', body: item.text, url: `/${item.link || '#/chat'}` }));
  }
  lastNoticeId = Math.max(lastNoticeId ?? 0, newest);
}

/** Glocke regelmäßig auffrischen – in der Mac-App immer, im Browser nur, solange Ægis sichtbar ist. */
function watchNotifications() {
  setInterval(() => {
    if (!state.user || (!desktopApp() && document.visibilityState !== 'visible')) return;
    const bell = root.querySelector('.bell');
    if (bell) renderBell(bell);
  }, desktopApp() ? 30000 : 60000);
  watchPushMessages(() => window.dispatchEvent(new CustomEvent('aegis:refresh')));
}

/** Einmal je Gerät anbieten, Mitteilungen einzuschalten – vor allem in der installierten App auf dem Handy. */
async function offerPush() {
  try { if (localStorage.getItem('aegis-push-gefragt')) return; } catch { return; }
  if (!isStandalone() || pushSupport() !== 'ok' || Notification.permission !== 'default' || !state.features?.push) return;
  if (await currentSubscription() || document.querySelector('.push-bar')) return;
  const remember = () => { try { localStorage.setItem('aegis-push-gefragt', '1'); } catch { /* egal */ } };
  const bar = h('div', { class: 'update-bar push-bar', role: 'status' }, icon('bell', 17),
    h('span', {}, t('push.offer')),
    h('button', {
      class: 'btn primary', type: 'button',
      onClick: async () => {
        remember();
        bar.remove();
        try { await enablePush(); toast(t('push.on')); } catch (error) { toast(error.message, 'error'); }
      },
    }, t('push.enable')),
    h('button', { class: 'icon-btn', type: 'button', title: t('push.notNow'), onClick: () => { remember(); bar.remove(); } }, icon('x', 15)));
  document.body.append(bar);
}

/** Mac/PC: Der Pi (ohne Server: GitHub) hat einen neuen Stand, er wird gerade gebaut, ist fertig oder gescheitert – oben ein Hinweis mit
 *  „Jetzt aktualisieren“ bzw. „Jetzt neu starten“. Wegklicken gilt für diesen Stand und Zustand. */
let deviceTimer = null;
async function offerDeviceUpdate() {
  if (state.user?.role !== 'admin') return;
  const device = await loadDeviceUpdate().catch(() => null);
  const old = document.querySelector('.device-update-bar');
  if (!device || !['verfuegbar', 'baut', 'bereit', 'fehler'].includes(device.zustand)) { old?.remove(); return; }
  const release = device.freigabe || {};
  const stand = release.stand || (release.commit || '').slice(0, 7);
  const key = `${device.zustand}:${release.commit || ''}`;
  let dismissed = '';
  try { dismissed = sessionStorage.getItem('aegis-geraete-update') || ''; } catch { /* egal */ }
  if (dismissed === key || old?.dataset.key === key) return;
  old?.remove();
  const texts = {
    verfuegbar: device.quelle === 'github' ? t('update.availableDirect', { stand })
      : t(device.geraet === 'windows' ? 'update.availablePc' : 'update.availableMac', { stand }),
    baut: t('update.building', { stand }),
    bereit: t('update.ready', { stand }),
    fehler: t('update.failed', { stand }),
  };
  const refresh = () => setTimeout(offerDeviceUpdate, 1500);
  const bar = h('div', { class: 'update-bar device-update-bar', role: 'status', 'data-key': key },
    icon(device.zustand === 'fehler' ? 'alert' : device.zustand === 'baut' ? 'refresh' : 'download', 17),
    h('span', {}, texts[device.zustand]),
    device.zustand === 'baut' ? null : deviceAction(device, refresh),
    h('a', { class: 'btn ghost', href: '#/einstellungen?tab=updates' }, t('common.details')),
    h('button', {
      class: 'icon-btn', type: 'button', title: t('common.hide'),
      onClick: () => { try { sessionStorage.setItem('aegis-geraete-update', key); } catch { /* egal */ } bar.remove(); },
    }, icon('x', 15)));
  document.body.append(bar);
}

function watchDeviceUpdate() {
  setTimeout(offerDeviceUpdate, 4000);
  if (!deviceTimer) deviceTimer = setInterval(() => { if (state.user) offerDeviceUpdate(); }, 120000);
}

// --- Befehlspalette (Strg/⌘ + K) -------------------------------------------------
/** Auszug mit hervorgehobenen Suchwörtern – als Textknoten, nie als HTML. */
function highlight(text, words) {
  const clean = (words || []).filter((w) => w.length > 1).map((w) => w.replace(/[.*+?^${}()|[\]\\]/g, '\\$&'));
  if (!clean.length) return text;
  return text.split(new RegExp(`(${clean.join('|')})`, 'gi')).map((part, i) => (i % 2 ? h('mark', {}, part) : part));
}

function openPalette() {
  if (!state.user || document.querySelector('.palette')) return;
  const ACTIONS = t('palette.actions');
  const GOTO = t('palette.goto');
  const CONVS = t('palette.conversations');
  const entries = [
    { group: ACTIONS, icon: 'plus', title: t('shell.newChat'), run: () => navigate('#/chat') },
    { group: ACTIONS, icon: 'clock', title: t('palette.planJob'), run: () => navigate('#/auftraege?neu=1') },
    { group: ACTIONS, icon: 'users', title: t('palette.teamTask'), run: () => navigate('#/team') },
    { group: ACTIONS, icon: 'plus', title: t('palette.teamNew'), run: () => navigate('#/team/neu') },
    { group: ACTIONS, icon: 'folder', title: t('palette.teamFiles'), run: () => navigate('#/akten') },
    { group: ACTIONS, icon: currentTheme() === 'dark' ? 'sun' : 'moon', title: t('shell.theme'), run: toggleTheme },
    { group: ACTIONS, icon: 'keyboard', title: t('a11y.shortcuts'), run: shortcutsDialog },
    { group: ACTIONS, icon: 'settings', title: t('palette.shop'), run: () => navigate('#/seitenleiste') },
    { group: ACTIONS, icon: 'shield', title: state.features?.lokal ? t('palette.localOff') : t('palette.localOn'), run: () => navigate('#/lokal') },
    { group: ACTIONS, icon: 'table', title: t('palette.modelFit'), run: () => navigate('#/lokal/passt') },
    { group: ACTIONS, icon: 'cpu', title: t('palette.hardware'), run: () => navigate('#/lokal/hardware') },
    { group: ACTIONS, icon: 'folder', title: t('palette.modelFolder'), run: () => navigate('#/lokal/ordner') },
    ...(installMode() === 'installiert' ? [] : [{ group: ACTIONS, icon: 'phone', title: t('palette.install'), run: install }]),
    ...(state.user?.role === 'admin' ? [{ group: ACTIONS, icon: 'refresh', title: t('palette.updates'), run: () => navigate('#/einstellungen?tab=updates') },
      { group: ACTIONS, icon: 'rocket', title: t('setup.title'), run: () => navigate('#/einrichten') }] : []),
    ...(state.features?.osint ? [
      { group: ACTIONS, icon: 'radar', title: t('palette.newResearch'), run: () => navigate('#/recherche') },
      { group: ACTIONS, icon: 'folder', title: t('palette.researchFiles'), run: () => navigate('#/recherche/akten') },
    ] : []),
    ...(state.features?.mail ? [
      { group: ACTIONS, icon: 'mail', title: t('palette.mailInvoices'), run: () => navigate('#/mails/rechnungen') },
      { group: ACTIONS, icon: 'tasks', title: t('palette.mailTasks'), run: () => navigate('#/mails/aufgaben') },
      { group: ACTIONS, icon: 'server', title: t('palette.mailSources'), run: () => navigate('#/mails/quellen') },
    ] : []),
    ...(state.features?.whatsapp ? [
      { group: ACTIONS, icon: 'upload', title: t('palette.waImport'), run: () => navigate('#/whatsapp/import') },
      { group: ACTIONS, icon: 'user', title: t('palette.waMe'), run: () => navigate('#/whatsapp/ich') },
      { group: ACTIONS, icon: 'pen', title: t('palette.waDrafts'), run: () => navigate('#/whatsapp/entwuerfe') },
      { group: ACTIONS, icon: 'sun', title: t('palette.wellbeing'), run: () => navigate('#/whatsapp/befinden') },
    ] : []),
    ...(state.features?.finetune ? [
      { group: ACTIONS, icon: 'layers', title: t('palette.finetune'), run: () => navigate('#/feintuning') },
    ] : []),
    ...(state.features?.radar ? [
      { group: ACTIONS, icon: 'pulse', title: t('palette.radarNew'), run: () => navigate('#/radar') },
      { group: ACTIONS, icon: 'rss', title: t('palette.radarSources'), run: () => navigate('#/radar/quellen') },
    ] : []),
    // Alles aus dem Katalog – auch, was gerade nicht in der Spalte steht
    ...(state.nav?.items || fallbackNav().items).filter((item, i, all) => all.findIndex((other) => other.href === item.href) === i)
      .map((item) => ({ group: GOTO, icon: item.icon, title: item.label, run: () => navigate(item.href) })),
    ...(state.nav?.items?.some((item) => item.id === 'profil') ? [] : [{ group: GOTO, icon: 'user', title: t('palette.profile'), run: () => navigate('#/profil') }]),
    ...state.conversations.map((conv) => ({
      group: CONVS, icon: conv.channel === 'telegram' ? 'telegram' : conv.channel === 'auftrag' ? 'clock' : 'chat',
      title: conv.title, hint: relTime(conv.updated_at), run: () => navigate(`#/chat/${conv.id}`),
    })),
  ];
  let shown = [];
  let index = 0;
  const input = h('input', {
    type: 'text', placeholder: t('palette.placeholder'), 'aria-label': t('palette.aria'), autocomplete: 'off',
    role: 'combobox', 'aria-expanded': 'true', 'aria-controls': 'palette-list', 'aria-autocomplete': 'list',
  });
  const list = h('div', { class: 'palette-list', id: 'palette-list', role: 'listbox', 'aria-label': t('a11y.results') });
  const opener = document.activeElement;
  const close = () => { overlay.remove(); if (opener?.isConnected && !opener.matches('input, textarea')) opener.focus({ preventScroll: true }); };
  const choose = (entry) => { close(); entry.run(); };
  const mark = (next) => {
    index = (next + shown.length) % shown.length;
    list.querySelectorAll('.menu-row').forEach((row) => {
      const active = Number(row.dataset.index) === index;
      row.classList.toggle('active', active);
      row.setAttribute('aria-selected', String(active));
      if (active) { row.scrollIntoView({ block: 'nearest' }); input.setAttribute('aria-activedescendant', row.id); }
    });
  };
  const draw = () => {
    const words = input.value.toLowerCase().split(/\s+/).filter(Boolean);
    shown = entries.filter((entry) => words.every((word) => entry.title.toLowerCase().includes(word)));
    if (!words.length) shown = shown.filter((entry, position) => entry.group !== CONVS || position < entries.length - state.conversations.length + 6);
    else {
      const text = input.value.trim();
      const low = text.toLowerCase();
      // Was mit dem Suchwort beginnt („aufg“ → Aufgaben), steht oben – Enter springt dorthin, nicht zu „E-Mails: Aufgaben …“
      const best = shown.filter((entry) => entry.group !== CONVS && entry.title.toLowerCase().startsWith(low));
      if (best.length) shown = [...best.map((entry) => ({ ...entry, group: t('palette.best') })), ...shown.filter((entry) => !best.includes(entry))];
      const was = remoteFor.toLowerCase();
      if (was && (low.startsWith(was) || was.startsWith(low))) shown.push(...remote);
      shown.push({ group: t('palette.knowledge'), icon: 'search', title: t('palette.searchKnowledge', { text }), run: () => navigate(`#/wissen?q=${encodeURIComponent(text)}`) });
    }
    index = 0;
    let group = '';
    clear(list, shown.length ? shown.map((entry, position) => {
      const row = h('button', {
        class: `menu-row ${position === 0 ? 'active' : ''}`, type: 'button', role: 'option', id: `palette-${position}`, tabindex: '-1', 'aria-selected': String(position === 0), dataset: { index: position },
        onClick: () => choose(entry), onMouseenter: () => mark(position),
      }, icon(entry.icon, 17), h('span', { class: entry.snippet ? 'palette-hit' : null }, h('strong', {}, entry.title),
        entry.snippet ? h('em', { class: 'palette-snippet' }, highlight(entry.snippet, entry.words)) : null),
      entry.hint ? h('small', {}, entry.hint) : null);
      if (entry.group === group) return row;
      group = entry.group;
      return [h('h3', { role: 'presentation' }, group), row];
    }) : h('p', { class: 'muted small pad' }, t('palette.nothing')));
    input.setAttribute('aria-activedescendant', shown.length ? 'palette-0' : '');
  };
  // Überall-Suche (aegis/search.py): Inhalte aus Chats, Akten, Projekten, Aufgaben, Kontakten und dem Wissen
  let remote = [];
  let remoteFor = '';
  let searchTimer = null;
  let searchSeq = 0;
  const findRemote = () => {
    clearTimeout(searchTimer);
    const text = input.value.trim();
    if (text.length < 2) { remote = []; remoteFor = ''; return; }
    searchTimer = setTimeout(async () => {
      const seq = ++searchSeq;
      list.classList.add('searching');
      try {
        const data = await get(`/suche?q=${encodeURIComponent(text)}`);
        if (seq !== searchSeq || !overlay.isConnected) return;
        remoteFor = text;
        const listed = new Set(state.conversations.map((conv) => `#/chat/${conv.id}`));
        remote = data.groups.flatMap((group) => group.items.filter((item) => !(item.hint === 'Titel' && listed.has(item.link))).map((item) => ({
          group: t('palette.foundIn', { label: group.label }), icon: group.icon, title: item.title, hint: item.date || item.hint,
          snippet: item.snippet, words: data.words || [], run: () => navigate(item.link),
        })));
        const keep = shown[index];
        draw();
        const again = keep ? shown.indexOf(keep) : -1;
        if (again > 0) mark(again);
      } catch { /* Suche ist ein Zusatz – Befehle gehen weiter */ } finally { if (seq === searchSeq) list.classList.remove('searching'); }
    }, 180);
  };
  input.addEventListener('input', () => { draw(); findRemote(); });
  input.addEventListener('keydown', (event) => {
    if (event.key === 'ArrowDown') mark(index + 1);
    else if (event.key === 'ArrowUp') mark(index - 1);
    else if (event.key === 'Enter' && shown[index]) choose(shown[index]);
    else if (event.key === 'Escape') close();
    else return;
    event.preventDefault();
  });
  const overlay = h('div', { class: 'overlay palette-overlay', onMousedown: (event) => { if (event.target === overlay) close(); } },
    h('div', { class: 'palette glass', role: 'dialog', 'aria-modal': 'true', 'aria-label': t('palette.dialog') },
      h('div', { class: 'palette-input' }, icon('search', 18), input, h('kbd', {}, 'Esc')), list));
  document.body.append(overlay);
  draw();
  input.focus();
}

// --- Rahmen ---------------------------------------------------------------------
let shellKey = '';
let stopInstallWatch = null;

function buildShell() {
  const bell = h('button', { class: 'icon-btn bell', type: 'button', title: t('notify.title') }, icon('bell'));
  const search = h('input', {
    id: 'conversation-search', type: 'search', class: 'conv-search', placeholder: t('shell.searchHistory'), 'aria-label': t('shell.searchHistory'),
    value: state.convQuery, hidden: true,
    onInput: (event) => { state.convQuery = event.target.value; renderConversationList(); },
  });
  const installRow = h('button', { class: 'install-row', type: 'button', hidden: true, onClick: install },
    icon('phone', 17), h('span', {}, h('strong', {}, t('shell.install')), h('small', {}, t('shell.installHint'))));
  const syncInstall = () => { installRow.hidden = !['knopf', 'ios'].includes(installMode()); };
  syncInstall();
  stopInstallWatch?.();
  stopInstallWatch = onInstallChange(syncInstall);
  const sideNav = h('div', { class: 'side-nav', id: 'side-nav' });
  watchNavDrop(sideNav);
  const sidebar = h('aside', { class: 'sidebar glass' },
    h('div', { class: 'side-top' },
      h('a', { class: 'brand', href: '#/start' }, orb(34), h('div', {}, h('strong', {}, 'Ægis'), h('span', {}, state.company))),
      h('button', { class: 'icon-btn rail-btn', type: 'button', title: t('shell.railClose'), 'aria-label': t('shell.railAria'), onClick: toggleRail }, icon('sidebar', 17))),
    h('button', { class: 'side-search search-btn', type: 'button', title: t('shell.searchAllKey', { key: MAC ? '⌘' : t('shell.ctrl') }), 'aria-label': t('shell.searchAll'), onClick: openPalette },
      icon('search', 15), h('span', {}, t('shell.search')), h('kbd', {}, MAC ? '⌘K' : `${t('shell.ctrl')} K`)),
    h('div', { class: 'side-actions' },
      h('a', { class: 'btn primary new-chat', href: '#/chat', title: t('shell.newChat') }, icon('plus', 16), h('span', {}, t('shell.newChat'))),
      liveButton(),
      h('button', { class: 'btn gear-btn', type: 'button', title: t('shell.customize'), 'aria-label': t('shell.customize'), onClick: toggleNavShop },
        icon('settings', 16), h('i', { class: 'gear-dot', 'aria-hidden': 'true' }))),
    h('div', { class: 'side-scroll' },
      sideNav,
      h('div', { class: 'side-team', id: 'side-team', hidden: true }),
      h('div', { class: 'nav-label side-history-label' }, t('shell.history')),
      search,
      h('div', { id: 'conversation-list', class: 'conversations' })),
    installRow,
    h('footer', {},
      h('a', { class: 'me', href: '#/profil', title: t('shell.profile') },
        h('span', { class: 'avatar' }, initials(state.user.name)),
        h('span', { class: 'me-text' }, h('strong', {}, state.user.name), h('span', {}, ROLE_LABELS[state.user.role]))),
      h('div', { class: 'me-actions' }, bell,
        h('button', { class: 'icon-btn theme-btn', type: 'button', title: t('shell.theme'), onClick: toggleTheme }, icon(currentTheme() === 'dark' ? 'sun' : 'moon')),
        h('button', {
          class: 'icon-btn', type: 'button', title: t('shell.logout'),
          onClick: async () => { await post('/auth/logout'); state.user = null; stopDrops(); forgetPages(); forgetPlaces(); closeTerminal(); shellKey = ''; location.hash = ''; boot(); },
        }, icon('logout')))));
  const tabbar = h('nav', { class: 'tabbar', 'aria-label': t('shell.quickNav') },
    TABS.map((item) => h('a', { class: 'tab', href: `#/${item.id}`, dataset: { nav: item.id } }, tabIcon(TAB_ICON[item.id] || item.icon), h('span', {}, t(`nav.${item.id}`)))),
    h('button', { class: 'tab more', type: 'button', 'aria-label': t('shell.moreAria'), onClick: () => setMenu(!root.classList.contains('menu-open')) },
      tabIcon(TAB_ICON.more), h('span', {}, t('shell.more'))));
  const scrim = h('div', { class: 'scrim', 'aria-hidden': 'true', onClick: () => setMenu(false) });
  // Handy: „Mehr“ ist ein Blatt von unten mit Griff – nach unten wegziehen schließt es (wie in iOS-Apps)
  sidebar.prepend(h('span', { class: 'sheet-grabber', 'aria-hidden': 'true' }));
  dragToClose(sidebar, () => { sidebar.style.transform = ''; setMenu(false); });
  clear(root, skipLink(), h('div', { class: 'layout' }, sidebar, scrim, bar.el, h('main', { class: 'main', id: 'main' }), tabbar));
  sidebar.addEventListener('click', backToLastPlace);
  tabbar.addEventListener('click', backToLastPlace);
  tabbar.addEventListener('click', tapActiveTab);
  applyRail();
  sideTeam.at = 0;
  renderNav();
}

/** Menü-Blatt „Mehr“ auf- und zuklappen; der Reiter „Mehr“ leuchtet, solange es offen ist. */
function setMenu(open) {
  root.classList.toggle('menu-open', open);
  const more = root.querySelector('.tab.more');
  if (more) more.classList.toggle('active', open || !TABS.some((tab) => tab.id === currentSection()));
}

/** Aktiven Reiter noch einmal antippen: nach oben scrollen (wie in WhatsApp und Instagram); ganz oben → Übersicht. */
function tapActiveTab(event) {
  const link = event.target.closest('a.tab[data-nav]');
  const main = document.getElementById('main');
  if (!link || link.dataset.nav !== currentSection() || !(main?.scrollTop > 0)) return;
  event.preventDefault();
  main.scrollTo({ top: 0, behavior: 'smooth' });
}

// Kopfleiste mit Seitentitel (Handy): erscheint beim Scrollen, Zurück-Pfeil auf Unterseiten
const bar = appBar(() => { const target = backTarget(document.getElementById('main'), location.hash); if (target) goBack(target); });
let skipEnter = false;
/** Zurück: mit Wisch-Bewegung schon animiert – die neue Seite kommt dann ohne eigene Bewegung. */
function goBack(href, { swiped = false } = {}) {
  skipEnter = swiped;
  navigate(href);
}

/** Klick auf einen anderen Bereich in der Seitenleiste: dort weiter, wo man war (z. B. im laufenden Chat oder in
 * der offenen Tiefenrecherche). Ein zweiter Klick im selben Bereich führt zu dessen Übersicht. */
function backToLastPlace(event) {
  const link = event.target.closest('a.nav-item, a.tab[data-nav]');
  if (!link || event.metaKey || event.ctrlKey || event.shiftKey || event.button) return;
  // Eigene Spalte (aegis/navigation.py): Einträge wie „Tiefenrecherchen“ (#/recherche/tief) führen direkt dorthin;
  // nur Bereichs-Einträge (#/recherche) gehen an die zuletzt offene Stelle des Bereichs
  const href = link.getAttribute('href') || '';
  if (/^#\/[^/?]+[/?]/.test(href)) return;
  const section = NAV_ALIASES[href.slice(2)] || href.slice(2) || link.dataset.nav;
  if (section === currentSection()) return;
  const saved = lastIn(state.user?.id, section);
  if (!saved || saved === link.getAttribute('href')) return;
  event.preventDefault();
  root.classList.remove('menu-open');
  navigate(saved);
}

function currentSection() {
  const { parts } = parseHash();
  return NAV_ALIASES[parts[0]] || parts[0] || 'start';
}

/** Die Seitenleiste bleibt stehen; nur der Inhalt wird je Seite neu aufgebaut. */
function shell() {
  const key = [state.user.id, state.user.name, state.user.role, state.company, JSON.stringify(state.features)].join('|');
  if (key !== shellKey || !document.getElementById('main')) { buildShell(); shellKey = key; }
  const { parts } = parseHash();
  const current = NAV_ALIASES[parts[0]] || parts[0] || 'start';
  root.querySelectorAll('.tab[data-nav]').forEach((item) => {
    item.classList.toggle('active', current === item.dataset.nav);
  });
  renderNav();
  setMenu(false);
  renderBell(root.querySelector('.bell'), { fresh: false });
  renderConversationList();
  const main = h('main', { class: 'main', id: 'main' });
  document.getElementById('main').replaceWith(main);
  return main;
}

// Zuletzt aufgebaute Seite: wird beim Verlassen im Speicher gehalten (native.js), damit der Rückweg sofort geht
let shownHash = '';
let routeNo = 0;

async function route() {
  if (!state.user) return;
  // Terminal ist ein eigenes Fenster über der App (views/terminal.js), keine Seite: „#/terminal“ öffnet es im
  // Vollbild, die Adresse springt zurück auf die Seite dahinter – die bleibt stehen, wie sie war.
  if (/^#\/terminal(\/|$)/.test(location.hash)) {
    history.replaceState(history.state, '', shownHash || '#/start');
    openTerminal();
    if (shownHash && document.getElementById('main')) return;
  }
  const no = ++routeNo;
  const hash = location.hash || '#/start';
  const leaving = document.getElementById('main');
  if (leaving && shownHash && !navEditing() && pageMemory()) keepPage(shownHash, leaving);
  const kind = navKind(shownHash, hash, (part) => NAV_ALIASES[part] || part);
  shownHash = hash;
  state.cleanup?.();
  state.cleanup = null;
  document.querySelectorAll('.popover, .palette-overlay').forEach((el) => el.remove());
  const { parts, query } = parseHash();
  const view = parts[0] || 'start';
  const adminOnly = ['benutzer', 'einstellungen', 'protokoll', 'verbrauch', 'zustand', 'einrichten'];
  if (adminOnly.includes(view) && state.user.role !== 'admin') { navigate('#/start'); return; }
  const main = shell();
  remember(state.user.id, location.hash || '#/start', currentSection());
  // Schon besucht: sofort das letzte Bild der Seite, frisch aufgebaut wird unsichtbar dahinter. Sonst Platzhalter.
  const kept = pageMemory() ? keptPage(hash) : null;
  const reveal = kept ? coverWith(main, kept) : null;
  const stopSkeleton = kept ? () => {} : skeletonLater(main, isPhone() ? 120 : 300);
  if (!kept && isPhone() && !skipEnter) main.classList.add(`nav-${kind}`);
  skipEnter = false;
  try {
    if (view === 'start') {
      const cleanup = await renderStart(main, query);
      if (main.isConnected) state.cleanup = cleanup; else cleanup?.();
    } else if (view === 'chat') {
      const cleanup = await renderChat(main, parts[1] || null, query);
      if (main.isConnected) state.cleanup = cleanup; else cleanup?.();
    } else if (view === 'team') {
      const cleanup = await renderTeam(main, parts.slice(1));
      if (main.isConnected) state.cleanup = cleanup; else cleanup?.();
    } else if (view === 'akten') {
      const cleanup = await renderAkten(main, parts.slice(1), query);
      if (main.isConnected) state.cleanup = cleanup; else cleanup?.();
    } else if (view === 'projekte') {
      const cleanup = await renderProjekte(main, parts.slice(1), query);
      if (main.isConnected) state.cleanup = cleanup; else cleanup?.();
    } else if (view === 'labor') await renderLabor(main);
    else if (view === 'seitenleiste') {
      const cleanup = await renderNavShop(main);
      if (main.isConnected) state.cleanup = cleanup; else cleanup?.();
    }
    else if (view === 'wissen' && parts[2] === 'suchqualitaet' && state.user?.role === 'admin') {
      const cleanup = await renderSearchQuality(main, parts[1]);
      if (main.isConnected) state.cleanup = cleanup; else cleanup?.();
    } else if (view === 'wissen') await renderKnowledge(main, parts[1] || null, query);
    else if (view === 'quelle') await renderSource(main, parts[1], parts[2], query);
    else if (view === 'recherche' && state.features?.osint) {
      const cleanup = await renderOsint(main, parts.slice(1), query);
      if (main.isConnected) state.cleanup = cleanup; else cleanup?.();
    } else if (view === 'whatsapp' && state.features?.whatsapp) {
      const cleanup = await renderWhatsapp(main, parts.slice(1), query);
      if (main.isConnected) state.cleanup = cleanup; else cleanup?.();
    } else if (view === 'mails' && state.features?.mail) {
      const cleanup = await renderMails(main, parts.slice(1), query);
      if (main.isConnected) state.cleanup = cleanup; else cleanup?.();
    } else if (view === 'aufnahmen' && state.features?.aufnahmen) {
      const cleanup = await renderAufnahmen(main, parts.slice(1), query);
      if (main.isConnected) state.cleanup = cleanup; else cleanup?.();
    } else if (view === 'radar' && state.features?.radar) {
      const cleanup = await renderRadar(main, parts.slice(1), query);
      if (main.isConnected) state.cleanup = cleanup; else cleanup?.();
    } else if (view === 'feintuning' && state.features?.finetune) {
      const cleanup = await renderFinetune(main, parts.slice(1), query);
      if (main.isConnected) state.cleanup = cleanup; else cleanup?.();
    } else if (view === 'lokal' && parts[1] === 'hardware') {
      const cleanup = await renderHardwareCheck(main);
      if (main.isConnected) state.cleanup = cleanup; else cleanup?.();
    } else if (view === 'lokal' && parts[1] === 'ordner') {
      const cleanup = await renderModellordner(main);
      if (main.isConnected) state.cleanup = cleanup; else cleanup?.();
    } else if (view === 'lokal') {
      const cleanup = await renderLokal(main, parts.slice(1));
      if (main.isConnected) state.cleanup = cleanup; else cleanup?.();
    } else if (view === 'aufgaben') await renderTodos(main);
    else if (view === 'auftraege') await renderSchedules(main, query);
    else if (view === 'skills') {
      const cleanup = await renderSkills(main, parts.slice(1), query);
      if (main.isConnected) state.cleanup = cleanup; else cleanup?.();
    }
    else if (view === 'verkehrskameras' && state.features?.osint) {
      const cleanup = await renderVerkehrskameras(main, query);
      if (main.isConnected) state.cleanup = cleanup; else cleanup?.();
    }
    else if (view === 'trading' && state.features?.trading) {
      const cleanup = await renderTrading(main, parts.slice(1), query);
      if (main.isConnected) state.cleanup = cleanup; else cleanup?.();
    }
    else if (view === 'netz') {
      const cleanup = await renderNetz(main, query);
      if (main.isConnected) state.cleanup = cleanup; else cleanup?.();
    }
    else if (view === 'weihnachten') {
      const cleanup = await renderWeihnachten(main, parts.slice(1), query);
      if (main.isConnected) state.cleanup = cleanup; else cleanup?.();
    }
    else if (view === 'benutzer') await renderUsers(main);
    else if (view === 'einstellungen') await renderSettings(main, query);
    else if (view === 'protokoll') await renderAudit(main);
    else if (view === 'verbrauch') await renderVerbrauch(main, query);
    else if (view === 'zustand') {
      const cleanup = await renderZustand(main);
      if (main.isConnected) state.cleanup = cleanup; else cleanup?.();
    }
    else if (view === 'einrichten') {
      const cleanup = await renderEinrichten(main);
      if (main.isConnected) state.cleanup = cleanup; else cleanup?.();
    }
    else if (view === 'live') {
      const cleanup = await renderLive(main, parts[1] || '');
      if (main.isConnected) state.cleanup = cleanup; else cleanup?.();
    }
    else if (view === 'profil' && parts[1] === 'widget') await renderIphoneWidget(main);
    else if (view === 'profil') await renderProfile(main);
    else navigate('#/start');
  } catch (error) {
    if (error.status === 401) return;
    // Gemerkte Unterseite gibt es nicht mehr (gelöscht): zur Übersicht des Bereichs statt Fehlerseite
    if (error.status === 404 && parts.length > 1 && main.isConnected) { history.replaceState(null, '', `#/${parts[0]}`); route(); return; }
    clear(main, h('div', { class: 'page' }, h('div', { class: 'empty glass' }, icon('alert', 28), h('h2', {}, t('shell.pageError')), h('p', { class: 'muted' }, error.message))));
  } finally {
    stopSkeleton();
    reveal?.();
    if (no === routeNo && main.isConnected) { bar.attach(main, backTarget(main, hash)); pageShown(main); }
  }
}

/** Ziehen zum Aktualisieren: dieselbe Seite frisch vom Server – das alte Bild bleibt bis dahin stehen. */
async function refreshPage() {
  await route();
  window.dispatchEvent(new CustomEvent('aegis:refresh'));
}

// Ohne Verbindung: freundlicher Hinweis statt Fehlerseite, neuer Versuch automatisch
let retryTimer;
let retryDelay = 3000;
function showUnreachable(error) {
  shellKey = '';
  const offline = error.status === 0;
  clear(root, h('div', { class: 'auth-wrap' }, h('div', { class: 'auth-card glass unreachable' }, orb(64, offline ? '' : 'float'),
    h('h1', {}, offline ? t('offline.title') : 'Ægis'),
    h('p', { class: 'muted' }, offline ? t('offline.text') : error.message),
    h('button', { class: 'btn primary block', type: 'button', onClick: () => { retryDelay = 3000; boot(); } }, icon('refresh', 16), t('common.retry')),
    h('p', { class: 'auth-foot' }, icon('lock', 13), t('offline.foot')))));
  clearTimeout(retryTimer);
  retryTimer = setTimeout(boot, retryDelay);
  retryDelay = Math.min(retryDelay * 2, 30000);
}

const languageReady = initLanguage();  // catalogs load while /auth/status is on its way

/** The account's language; one picked on the sign-in page becomes the account's choice if it has none yet. */
async function adoptLanguage(own) {
  let picked = '';
  try { picked = sessionStorage.getItem(LOGIN_LANGUAGE) || ''; sessionStorage.removeItem(LOGIN_LANGUAGE); } catch { /* private mode */ }
  if (!own && picked) {
    put('/sprache', { sprache: picked }).catch(() => {});
    await setLanguage(picked);
    return;
  }
  await setLanguage(own);
}

async function boot() {
  let status;
  try {
    [status] = await Promise.all([get('/auth/status'), languageReady]);
  } catch (error) {
    showUnreachable(error);
    return;
  }
  clearTimeout(retryTimer);
  retryDelay = 3000;
  state.company = status.company_name;
  state.user = status.user;
  state.features = status.features || {};
  if (status.user && status.farbwelt) applyFarbwelt(status.farbwelt); // vom Server: auf allen Geräten dieselbe
  applyWinter(status.winter);  // snow and winter colours in December (aegis/winter.py)
  if (status.user) await adoptLanguage(status.sprache || '');  // also from the server: the same on every device
  document.title = 'Ægis';
  shellKey = '';
  forgetPlaces();
  forgetPages();  // anderer Nutzer oder neu angemeldet: keine alten Seiten im Speicher
  bellCache = null;
  shownHash = '';
  if (!status.user) {
    state.nav = null;
    document.querySelector('.override-bar')?.remove();
    renderAuth(root, status, boot);
    return;
  }
  await Promise.all([refreshConversations(), loadNav()]);
  // Fenster neu geöffnet (App, Home-Bildschirm): an der zuletzt offenen Stelle weitermachen
  const resumeAt = isEntry(location.hash) ? lastPlace(state.user.id) : null;
  if (resumeAt && resumeAt !== location.hash) history.replaceState(null, '', resumeAt);
  route();
  watchDrops();
  setTimeout(offerPush, 1500);
  setTimeout(watchTalkKey, 1200);  // push-to-talk in the Mac and PC app
  watchDeviceUpdate();
  watchOverride();  // Sicherheitsregeln aufgehoben: rotes Banner mit Restzeit und „Jetzt beenden“
}

window.addEventListener('hashchange', route);
// Company or household renamed in the guided first start: the sidebar shows it at once
window.addEventListener('aegis:company', (event) => {
  state.company = event.detail;
  document.querySelectorAll('.sidebar .brand span:not(.orb)').forEach((el) => { el.textContent = state.company; });
});
// Language switched (Profile → Sprache): rebuild the frame and the page in the new language
window.addEventListener('aegis:lang', () => {
  if (!state.user) return;
  shellKey = '';
  forgetPages();
  shownHash = '';
  loadNav().then(() => route());
});
// Unterseiten wechseln oft ohne Neuaufbau (history.replaceState, z. B. neuer Chat, Reiter in Einstellungen oder
// Recherche) – auch die merkt sich Ægis, damit es beim Zurückkehren genau dort weitergeht
for (const name of ['replaceState', 'pushState']) {
  const original = history[name].bind(history);
  history[name] = (...args) => {
    original(...args);
    if (name === 'replaceState' && shownHash) shownHash = location.hash || '#/start';  // Seite merkt sich unter ihrer echten Adresse
    if (state.user) remember(state.user.id, location.hash || '#/start', currentSection());
  };
}
window.addEventListener('online', () => { if (!state.user) { retryDelay = 3000; boot(); } });
window.addEventListener('keydown', (event) => {
  if ((event.ctrlKey || event.metaKey) && !event.altKey && event.key.toLowerCase() === 'k') {
    event.preventDefault();
    openPalette();
  }
  if (event.key === 'Escape' && root.classList.contains('menu-open')) setMenu(false);
});
// Lokal-Modus umgeschaltet (Lokale KI, Chat): Punkt an „Lokale KI“ in der Navigation nachziehen
window.addEventListener('aegis:lokal', () => {
  root.querySelectorAll('.nav-item[data-nav="labor"]').forEach((link) => {
    const dot = link.querySelector('.nav-local');
    if (state.features?.lokal && !dot) link.append(h('i', { class: 'nav-local', title: t('shell.localMode') }));
    if (!state.features?.lokal && dot) dot.remove();
  });
});
window.addEventListener('aegis:refresh', () => {
  if (!state.user) return;
  const bell = root.querySelector('.bell');
  if (bell) renderBell(bell);
  refreshConversations();
  if (!navEditing() && !navDrag.id) loadNav().then(renderNav);
});
// Spalte auf einem anderen Gerät geändert (Abgleich) oder im Chat: beim Zurückkehren ins Fenster nachziehen
window.addEventListener('focus', () => { if (state.user && !navEditing() && !navDrag.id) loadNav().then(renderNav); });
// Team-Leiste frisch halten (leichte Liste, nur sichtbar und mit offenen Menüs ungestört)
setInterval(() => {
  if (state.user && document.visibilityState === 'visible' && document.getElementById('side-team') && !document.getElementById('side-team').hidden) {
    whenDropdownsClosed(() => loadSideTeam());
  }
}, 30000);
window.addEventListener('aegis:team-look', () => { renderSideTeam(); });
window.addEventListener('aegis:nav', () => { if (state.user) loadNav().then(() => { renderNav(); window.dispatchEvent(new CustomEvent('aegis:nav-changed')); }); });
window.addEventListener('aegis:unauthorized', () => {
  if (state.user) { state.user = null; stopDrops(); forgetPages(); forgetPlaces(); closeTerminal(); toast(t('shell.sessionExpired'), 'error'); boot(); }
});
// Fenster ohne Fokus oder verdeckt: Zierbewegungen anhalten (html.ruhig, siehe app.css), 3D-Szenen zeichnen seltener
// (widgets3d.js). Kurze Verzögerung, damit ein Klick in ein Menü oder Dialogfenster nichts zucken lässt.
let calmTimer = 0;
function watchCalm() {
  const set = (calm) => {
    clearTimeout(calmTimer);
    if (!calm) { document.documentElement.classList.remove('ruhig'); return; }
    calmTimer = setTimeout(() => document.documentElement.classList.add('ruhig'), 2000);
  };
  window.addEventListener('blur', () => set(true));
  window.addEventListener('focus', () => set(false));
  document.addEventListener('visibilitychange', () => set(document.visibilityState !== 'visible' || !document.hasFocus()));
}
watchCalm();
languageReady.finally(registerServiceWorker);  // its “new version” bar needs the texts
watchConnection();
watchKeyboard();
watchAccess();
lockZoom();
dismissKeyboardOnDrag();
const menuOpen = () => root.classList.contains('menu-open');
watchBackSwipe({ main: () => document.getElementById('main'), target: () => backTarget(document.getElementById('main'), location.hash), go: goBack, menuOpen });
watchPullToRefresh({ main: () => document.getElementById('main'), refresh: refreshPage, menuOpen });
watchNotifications();
boot();
