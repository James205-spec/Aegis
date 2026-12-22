// Accessibility for the whole interface (roadmap A1): names for screen readers, arrow keys, focus, announcements, contrast.
// i18n: all texts from the catalog
//
// Works from the outside on what the pages build, so a new page gets it without doing anything. What only a page can know –
// a text for a button with just an icon, an `h1`, a real <button> instead of a clickable <div> – is in docs/ui-guidelines.md
// and checked by e2e/zugang.mjs.
import { t } from './i18n.js';
import { h, modal } from './ui.js';

const CONTRAST_KEY = 'aegis-kontrast';
const GROUPS = '.segmented, [role="tablist"], [role="radiogroup"], .action-list, .popover, nav, .settings-nav';
const FOCUSABLE = 'a[href], button:not([disabled]), input:not([disabled]):not([type="hidden"]), select:not([disabled]), textarea:not([disabled]), summary, [tabindex="0"]';
const TYPING = 'input:not([type="checkbox"], [type="radio"], [type="range"], [type="button"]), textarea, select, [contenteditable="true"], .term-screen-pane';

const visible = (el) => el.getClientRects().length > 0 && getComputedStyle(el).visibility !== 'hidden';
const once = (el, name, value) => { if (el.getAttribute(name) !== value) el.setAttribute(name, value); };

let keyboard = false;     // last input came from the keyboard: only then the focus is moved
let last = null;          // what had the focus, to find it again after a page has redrawn itself
let ids = 0;

// --- Contrast -----------------------------------------------------------------------------------------------------------
export const contrastChoice = () => { try { return localStorage.getItem(CONTRAST_KEY) || 'auto'; } catch { return 'auto'; } };

/** 'auto' follows the system (“Increase contrast” on Mac and iPhone, contrast themes on Windows), 'hoch' is always on. */
export function setContrast(choice) {
  try { if (choice === 'hoch') localStorage.setItem(CONTRAST_KEY, choice); else localStorage.removeItem(CONTRAST_KEY); } catch { /* private window */ }
  applyContrast(choice);
}
const wantsMore = window.matchMedia('(prefers-contrast: more)');
function applyContrast(choice = contrastChoice()) {
  if (choice === 'hoch' || wantsMore.matches) document.documentElement.dataset.kontrast = 'hoch';
  else delete document.documentElement.dataset.kontrast;
}
applyContrast();
wantsMore.addEventListener?.('change', () => applyContrast());

// --- Announcements --------------------------------------------------------------------------------------------------------
let speaker = null;
/** Said by the screen reader without moving the focus. Nothing is shown. */
export function announce(text) {
  if (!speaker) { speaker = h('div', { class: 'sr-only', id: 'ansage', role: 'status', 'aria-live': 'polite' }); document.body.append(speaker); }
  speaker.textContent = '';
  setTimeout(() => { speaker.textContent = text; }, 60);  // the same sentence twice is announced twice
}

/** After every page change: window title, announcement and – with the keyboard – the focus on the new page. */
export function pageShown(main) {
  tidy();
  const title = main.querySelector('h1')?.textContent.trim();
  document.title = title ? `${title} – Ægis` : 'Ægis';
  if (title) announce(title);
  const active = document.activeElement;
  if (keyboard && !main.contains(active) && !active?.closest('.overlay, .popover')) focusMain();
}

export function focusMain() {
  const main = document.getElementById('main');
  const target = main?.querySelector('h1') || main;
  if (!target) return;
  if (!target.hasAttribute('tabindex')) target.setAttribute('tabindex', '-1');
  target.focus({ preventScroll: true });
}

// --- Names and states -------------------------------------------------------------------------------------------------------
const ours = new WeakSet();  // states set here; what a page sets itself stays as it is
function state(el, name, value) {
  if (el.hasAttribute(name) && !ours.has(el)) return;
  ours.add(el);
  once(el, name, String(value));
}

function tidyGroups(scope) {
  for (const group of scope.querySelectorAll('.segmented, [role="tablist"], [role="radiogroup"]')) {
    const buttons = [...group.children].filter((el) => el.tagName === 'BUTTON');
    if (!buttons.length) continue;
    if (!group.hasAttribute('role')) group.setAttribute('role', 'group');
    const kind = { tablist: ['tab', 'aria-selected'], radiogroup: ['radio', 'aria-checked'] }[group.getAttribute('role')] || [null, 'aria-pressed'];
    for (const button of buttons) {
      if (kind[0] && !button.hasAttribute('role')) button.setAttribute('role', kind[0]);
      if (['tab', 'radio', null].includes(button.getAttribute('role'))) state(button, kind[1], button.classList.contains('active'));
    }
  }
  for (const link of document.querySelectorAll('nav a')) {
    if (link.classList.contains('active')) once(link, 'aria-current', 'page');
    else if (link.hasAttribute('aria-current')) link.removeAttribute('aria-current');
  }
}

/** Fields whose text stands beside them instead of in a <label>: connect the two. */
function tidyFields(scope) {
  for (const el of scope.querySelectorAll('input:not([type="hidden"]), select, textarea')) {
    if (el.hasAttribute('aria-label') || el.hasAttribute('aria-labelledby') || el.title || el.placeholder) continue;
    if ([...(el.labels || [])].some((label) => label.textContent.trim())) continue;
    const row = el.closest('.switch-field, .sk-toggle, .field, li, tr, article, header, section');
    const text = row?.querySelector('.field-label, strong, h3, h4, label:not(.switch), td');
    if (!text?.textContent.trim()) continue;
    text.id ||= `zg-${++ids}`;
    el.setAttribute('aria-labelledby', text.id);
    const help = row.querySelector('.field-help');
    if (help) { help.id ||= `zg-${++ids}`; el.setAttribute('aria-describedby', help.id); }
  }
}

/** Things that react to a click but are no buttons: reachable with Tab, Enter and Space work (see `press`). */
const FAKE = 'tr.clickable:not([tabindex]), [role="button"]:not([tabindex]):not(button)';
function tidyClickables(scope) {
  for (const el of scope.querySelectorAll(FAKE)) {
    if (el.parentElement?.closest('button, a, [role="button"]')) continue;  // a menu inside a card: its page has the same actions
    el.tabIndex = 0;
    el.dataset.taste = '';
  }
  for (const box of scope.querySelectorAll('.table-wrap')) {
    if (box.scrollWidth > box.clientWidth + 1) once(box, 'tabindex', '0');  // sideways scrolling with the arrow keys
    else if (box.getAttribute('tabindex') === '0') box.removeAttribute('tabindex');
  }
  for (const cell of scope.querySelectorAll('th:empty')) cell.append(h('span', { class: 'sr-only' }, t('a11y.moreColumn')));
}

/** Headings without gaps (h1 → h3 is read as level 2), so jumping from heading to heading makes sense. */
function tidyHeadings(scope) {
  const open = [];
  for (const el of scope.querySelectorAll('h1, h2, h3, h4, h5')) {
    const own = Number(el.tagName[1]);
    while (open.length && open.at(-1)[0] >= own) open.pop();
    const level = open.length ? open.at(-1)[1] + 1 : own === 1 ? 1 : 2;
    open.push([own, level]);
    if (level !== own) once(el, 'aria-level', String(level));
    else if (el.hasAttribute('aria-level')) el.removeAttribute('aria-level');
  }
}

function tidy() {
  tidyGroups(document.body);
  tidyFields(document.body);
  tidyClickables(document.body);
  const main = document.getElementById('main');
  if (main) tidyHeadings(main);
}

let waiting = 0;
const later = () => { waiting ||= setTimeout(() => { waiting = 0; tidy(); }, 250); };

// --- Keyboard ----------------------------------------------------------------------------------------------------------------
const signature = (el) => [el.tagName, el.getAttribute('href') || '', el.name || '', el.getAttribute('aria-label') || el.title || el.textContent.trim().slice(0, 80)].join('|');

/** The page has redrawn the part with the focus (live data): put it on the same button again instead of losing the place. */
function keepFocus() {
  if (!last || last.el.isConnected || document.activeElement !== document.body) return;
  if (location.hash !== last.hash || Date.now() - last.gone > 4000) { last = null; return; }
  last.gone ||= Date.now();
  const same = [...document.querySelectorAll(last.el.tagName)].filter((el) => signature(el) === last.sig && visible(el) && !el.closest('[inert]'));
  (same[last.index] || same[0])?.focus({ preventScroll: true });
}

function remember(el) {
  if (!keyboard || !el?.matches?.(FOCUSABLE) || el.closest('.overlay')) { last = null; return; }
  const sig = signature(el);
  last = { el, sig, hash: location.hash, gone: 0, index: [...document.querySelectorAll(el.tagName)].filter((other) => signature(other) === sig).indexOf(el) };
}

function arrows(event) {
  const group = event.target.closest?.(GROUPS);
  if (!group || event.target.matches(TYPING) || event.altKey || event.ctrlKey || event.metaKey || event.shiftKey) return false;
  const column = !group.matches('.segmented, [role="tablist"], [role="radiogroup"], .tabbar');
  const step = { ArrowDown: 1, ArrowUp: -1, ...(column ? {} : { ArrowRight: 1, ArrowLeft: -1 }) }[event.key];
  if (!step && !['Home', 'End'].includes(event.key)) return false;
  const items = [...group.querySelectorAll('a[href], button:not([disabled])')].filter(visible);
  const at = items.indexOf(event.target);
  if (at < 0 || items.length < 2) return false;
  items[step ? (at + step + items.length) % items.length : event.key === 'Home' ? 0 : items.length - 1].focus();
  return true;
}

function closePopover() {
  const pop = [...document.querySelectorAll('.popover')].filter(visible).at(-1);
  if (!pop) return false;
  const back = popoverFrom;
  pop.remove();
  if (back?.isConnected) back.focus({ preventScroll: true });
  return true;
}
let popoverFrom = null;

export function shortcutsDialog() {
  const key = /Mac|iPhone|iPad/.test(navigator.platform || '') ? '⌘' : t('shell.ctrl');
  const rows = [[[key, 'K'], 'search'], [['Tab'], 'tab'], [['↑', '↓', '←', '→'], 'arrows'], [['Enter'], 'enter'], [['Esc'], 'escape'], [['/'], 'slash'], [['?'], 'help']];
  modal({
    title: t('a11y.shortcuts'),
    body: h('dl', { class: 'shortcuts' }, rows.map(([keys, id]) => [h('dt', {}, keys.map((k) => h('kbd', {}, k))), h('dd', {}, t(`a11y.key.${id}`))])),
    actions: [{ label: t('common.close') }],
  });
}

function onKey(event) {
  if (event.defaultPrevented) return;
  const handled = arrows(event)
    || (event.key === 'Escape' && !document.querySelector('.overlay') && closePopover())
    || (event.key === '?' && !event.ctrlKey && !event.metaKey && !event.target.matches?.(TYPING) && !document.querySelector('.overlay, .term-window')
      && (shortcutsDialog(), true));
  if (handled) { event.preventDefault(); event.stopImmediatePropagation(); }
}

/** Enter and Space on something that only looks like a button. */
function press(event) {
  if (!['Enter', ' '].includes(event.key) || !event.target.matches?.('[data-taste]')) return;
  event.preventDefault();
  event.stopPropagation();
  event.target.click();
}

/** First stop of the Tab key: past the sidebar straight to the content. */
export function skipLink() {
  return h('a', { class: 'skip-link', href: '#main', onClick: (event) => { event.preventDefault(); keyboard = true; focusMain(); } }, t('a11y.skip'));
}

export function watchAccess() {
  document.addEventListener('keydown', (event) => { if (!['Shift', 'Control', 'Alt', 'Meta'].includes(event.key)) keyboard = true; press(event); }, true);
  document.addEventListener('pointerdown', () => { keyboard = false; last = null; }, true);
  document.addEventListener('focusin', (event) => remember(event.target));
  document.addEventListener('keydown', onKey);
  document.addEventListener('click', () => { setTimeout(tidy); later(); });
  new MutationObserver((changes) => {
    for (const change of changes) {
      for (const node of change.addedNodes) {
        if (!keyboard || !node.classList?.contains('popover')) continue;
        popoverFrom = last?.el || document.activeElement;
        requestAnimationFrame(() => [...node.querySelectorAll(FOCUSABLE)].find(visible)?.focus({ preventScroll: true }));
      }
    }
    keepFocus();
    later();
  }).observe(document.body, { childList: true, subtree: true });
}
