// Kleine UI-Werkzeuge: DOM-Helfer, Icons, Meldungen, Dialoge, Markdown, Formatierung.
// i18n: all texts from the catalog
import { lang, locale, t } from './i18n.js';

export function h(tag, attrs = {}, ...children) {
  const el = document.createElement(tag);
  for (const [key, value] of Object.entries(attrs || {})) {
    if (value === null || value === undefined || value === false) continue;
    // Addresses come from web pages and feeds too – never one that runs a script
    if (key === 'href' && /^(javascript|vbscript):/i.test(String(value).replace(/[\x00-\x20]/g, ''))) continue;
    if (key === 'class') el.className = value;
    else if (key === 'html') el.innerHTML = value;
    else if (key === 'dataset') Object.assign(el.dataset, value);
    else if (key === 'style' && typeof value === 'object') {
      for (const [prop, v] of Object.entries(value)) el.style.setProperty(prop, v);
    } else if (key.startsWith('on') && typeof value === 'function') el.addEventListener(key.slice(2).toLowerCase(), value);
    else if (value === true) el.setAttribute(key, '');
    else el.setAttribute(key, value);
  }
  append(el, children);
  return el;
}

function append(el, children) {
  for (const child of children.flat(Infinity)) {
    if (child === null || child === undefined || child === false) continue;
    el.append(child instanceof Node ? child : document.createTextNode(String(child)));
  }
}

export function clear(el, ...children) {
  el.replaceChildren();
  append(el, children);
  return el;
}

// --- Ausklappmenüs offen halten ------------------------------------------------------------------------
// Seiten mit Live-Daten (Lokale KI, Feintuning, Radar, Recherche …) bauen sich im Hintergrund neu auf. Ersetzt
// das ein gerade geöffnetes Ausklappmenü (<select>), klappt es sofort wieder zu. Deshalb merkt sich Ægis, wann
// ein Menü offen ist, und Hintergrund-Auffrischungen warten mit whenDropdownsClosed(), bis es wieder zu ist.
const DROPDOWN_MAX_OPEN = 60000; // spätestens dann wird wieder aufgefrischt, falls das Schließen unbemerkt blieb
const OPEN_KEYS = new Set([' ', 'Enter', 'ArrowDown', 'ArrowUp', 'F4']);
let openDropdown = null;
let openedAt = 0;
let releaseTimer = 0;
const waitingForDropdown = new Set();

const isDropdown = (el) => el instanceof HTMLSelectElement && !el.disabled && !el.multiple && !(el.size > 1);

function markDropdownOpen(select) {
  openDropdown = select;
  openedAt = Date.now();
  clearTimeout(releaseTimer);
  releaseTimer = setTimeout(releaseDropdown, DROPDOWN_MAX_OPEN);
}

function releaseDropdown() {
  if (!openDropdown) return;
  openDropdown = null;
  clearTimeout(releaseTimer);
  if (!waitingForDropdown.size) return;
  const waiting = [...waitingForDropdown];
  waitingForDropdown.clear();
  // Erst nach den Ereignissen der Auswahl selbst (change, click) – die eigene Reaktion der Seite kommt zuerst
  setTimeout(() => waiting.forEach((fn) => { try { fn(); } catch { /* nächster Durchlauf */ } }), 0);
}

/** Ist gerade ein Ausklappmenü geöffnet (optional: innerhalb von scope)? */
export function dropdownOpen(scope = null) {
  if (openDropdown && (!openDropdown.isConnected || Date.now() - openedAt > DROPDOWN_MAX_OPEN)) releaseDropdown();
  return Boolean(openDropdown && (!scope || scope.contains(openDropdown)));
}

/**
 * Für Hintergrund-Auffrischungen: führt fn sofort aus – oder, solange ein Ausklappmenü offen ist, einmal danach.
 * Mehrfache Aufrufe mit derselben Funktion zählen einmal.
 */
/** Vergrößerung für große Monitore (js/scale.js): Bildpunkte im Fenster (getBoundingClientRect, clientX) ÷ zoomK()
 *  = CSS-Pixel für style.left/top. Ohne Vergrößerung 1. */
export const zoomK = () => window.aegisScale?.k || 1;

export function whenDropdownsClosed(fn) {
  if (!dropdownOpen()) return fn();
  waitingForDropdown.add(fn);
  return undefined;
}

if (typeof document !== 'undefined') {
  document.addEventListener('pointerdown', (event) => {
    const select = event.target?.closest?.('select');
    if (select && isDropdown(select)) markDropdownOpen(select);
    else releaseDropdown();
  }, true);
  document.addEventListener('keydown', (event) => {
    const select = event.target;
    if (!(select instanceof HTMLSelectElement)) return;
    if (['Escape', 'Tab'].includes(event.key)) releaseDropdown();
    else if (isDropdown(select) && (OPEN_KEYS.has(event.key) || (event.altKey && event.key === 'ArrowDown'))) markDropdownOpen(select);
  }, true);
  document.addEventListener('change', (event) => { if (event.target === openDropdown) releaseDropdown(); }, true);
  document.addEventListener('focusout', (event) => { if (event.target === openDropdown) releaseDropdown(); }, true);
}

const ICONS = {
  home: 'M3.5 11 12 4l8.5 7M5.5 9.5V20h5v-6h3v6h5V9.5',
  flask: 'M9 3h6M10 3v6.2L4.6 18.4A2 2 0 0 0 6.3 21.4h11.4a2 2 0 0 0 1.7-3L14 9.2V3M7.2 15h9.6',
  image: 'M5 4h14a2 2 0 0 1 2 2v12a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V6a2 2 0 0 1 2-2Zm-2 12 5-5 4 4 3-3 6 6M15.5 9.5a1.5 1.5 0 1 0 0-.01',
  landmark: 'M3 21h18M5 21V10M9.5 21V10M14.5 21V10M19 21V10M2.5 10h19L12 3 2.5 10Z',
  chat: 'M21 12a8 8 0 0 1-11.8 7L4 20l1.1-4.4A8 8 0 1 1 21 12Z',
  bubbles: 'M14.5 4.5a6.5 6.5 0 0 1 5.6 9.8l.9 3.2-3.3-.9a6.5 6.5 0 0 1-9.6-5.5M9.5 9.5a6.5 6.5 0 0 0-5.7 9.6L3 22l3-.8a6.5 6.5 0 1 0 3.5-11.7Z',
  heart: 'M12 20s-7.5-4.6-9-9.4A4.8 4.8 0 0 1 12 7.2a4.8 4.8 0 0 1 9 3.4C19.5 15.4 12 20 12 20Z',
  pen: 'M15 4l5 5-11 11H4v-5L15 4ZM13 6l5 5',
  share: 'M12 15V3M8 7l4-4 4 4M6 11H5a1 1 0 0 0-1 1v8a1 1 0 0 0 1 1h14a1 1 0 0 0 1-1v-8a1 1 0 0 0-1-1h-1',
  call: 'M6.6 3.5h2.6l1.6 4.2-2 1.5a12.500 12.500 0 0 0 6 6l1.500-2 4.200 1.600v2.600a2.100 2.100 0 0 1-2.300 2.100A16.800 16.800 0 0 1 4.500 5.800 2.100 2.100 0 0 1 6.600 3.500Z',
  phone: 'M8 2.5h8a2 2 0 0 1 2 2v15a2 2 0 0 1-2 2H8a2 2 0 0 1-2-2v-15a2 2 0 0 1 2-2ZM11 18.5h2',
  monitor: 'M3.5 5h17v11h-17zM9 20h6M12 16v4',
  book: 'M4 5a2 2 0 0 1 2-2h13v16H6a2 2 0 0 0-2 2V5Zm0 14a2 2 0 0 1 2-2h13M9 7h6',
  tasks: 'M9 6h11M9 12h11M9 18h11M4 6l1 1 2-2M4 12l1 1 2-2M4 18l1 1 2-2',
  spark: 'M12 3l1.8 5.2L19 10l-5.2 1.8L12 17l-1.8-5.2L5 10l5.2-1.8L12 3Zm7 12 .8 2.2L22 18l-2.2.8L19 21l-.8-2.2L16 18l2.2-.8L19 15Z',
  users: 'M16 19v-1a4 4 0 0 0-4-4H7a4 4 0 0 0-4 4v1M9.5 10a3.5 3.5 0 1 0 0-7 3.5 3.5 0 0 0 0 7ZM21 19v-1a4 4 0 0 0-3-3.9M15.5 3.2a3.5 3.5 0 0 1 0 6.6',
  settings: 'M12 15a3 3 0 1 0 0-6 3 3 0 0 0 0 6Zm7.4-3a7.4 7.4 0 0 0-.1-1.2l2-1.6-2-3.4-2.4 1a7.3 7.3 0 0 0-2-1.2L14.5 3h-4l-.4 2.6a7.3 7.3 0 0 0-2 1.2l-2.4-1-2 3.4 2 1.6a7.4 7.4 0 0 0 0 2.4l-2 1.6 2 3.4 2.4-1a7.3 7.3 0 0 0 2 1.2l.4 2.6h4l.4-2.6a7.3 7.3 0 0 0 2-1.2l2.4 1 2-3.4-2-1.6c.1-.4.1-.8.1-1.2Z',
  list: 'M8 6h13M8 12h13M8 18h13M3.5 6h.01M3.5 12h.01M3.5 18h.01',
  plus: 'M12 5v14M5 12h14',
  send: 'M5 12h13M13 6l6 6-6 6',
  clip: 'M21 11.5 12.5 20a5.5 5.5 0 0 1-7.8-7.8l8.6-8.5a3.7 3.7 0 0 1 5.2 5.2l-8.5 8.5a1.8 1.8 0 0 1-2.6-2.6l7.8-7.8',
  search: 'M11 18a7 7 0 1 0 0-14 7 7 0 0 0 0 14Zm10 3-5-5',
  trash: 'M4 7h16M10 11v6M14 11v6M6 7l1 13h10l1-13M9 7V4h6v3',
  edit: 'M4 20h4L19 9l-4-4L4 16v4ZM13.5 6.5l4 4',
  x: 'M6 6l12 12M18 6 6 18',
  chevron: 'M9 6l6 6-6 6',
  down: 'M6 9l6 6 6-6',
  up: 'M6 15l6-6 6 6',
  grip: 'M9 5.5h.01M15 5.5h.01M9 12h.01M15 12h.01M9 18.5h.01M15 18.5h.01',
  sun: 'M12 16a4 4 0 1 0 0-8 4 4 0 0 0 0 8ZM12 2v2M12 20v2M4.9 4.9l1.4 1.4M17.7 17.7l1.4 1.4M2 12h2M20 12h2M4.9 19.1l1.4-1.4M17.7 6.3l1.4-1.4',
  moon: 'M20 14.5A8 8 0 1 1 9.5 4a6.5 6.5 0 0 0 10.5 10.5Z',
  logout: 'M9 4H5v16h4M15 8l4 4-4 4M19 12H9',
  bell: 'M6 16V11a6 6 0 1 1 12 0v5l2 2H4l2-2ZM10 20a2 2 0 0 0 4 0',
  file: 'M14 3H6v18h12V7l-4-4ZM14 3v4h4M9 13h6M9 17h6',
  download: 'M12 4v11M7 11l5 5 5-5M5 20h14',
  external: 'M14 5h5v5M19 5l-8 8M11 6H5v13h13v-6',
  clock: 'M12 21a9 9 0 1 0 0-18 9 9 0 0 0 0 18ZM12 7v5l3 2',
  cpu: 'M8 8h8v8H8zM4 10h2M4 14h2M18 10h2M18 14h2M10 4v2M14 4v2M10 18v2M14 18v2M6 6h12v12H6z',
  tool: 'M14.5 6.5a4 4 0 0 0-5.3 5.3L3 18l3 3 6.2-6.2a4 4 0 0 0 5.3-5.3l-2.6 2.6-2.3-.7-.7-2.3 2.6-2.6Z',
  shield: 'M12 3 5 6v5.5c0 4.3 2.9 7.6 7 9.5 4.1-1.9 7-5.2 7-9.5V6l-7-3ZM9 12l2 2 4-4',
  upload: 'M12 16V5M7 9l5-5 5 5M5 20h14',
  refresh: 'M20 11a8 8 0 0 0-14.6-4M4 4v4h4M4 13a8 8 0 0 0 14.6 4M20 20v-4h-4',
  telegram: 'M21 4 3 11l6 2 2 6 3-4 4 3 3-14ZM9 13l8-6',
  mail: 'M3 6h18v12H3zM3 7l9 7 9-7',
  calendar: 'M4 6h16v14H4zM4 10h16M8 3v4M16 3v4',
  globe: 'M12 21a9 9 0 1 0 0-18 9 9 0 0 0 0 18ZM3 12h18M12 3c2.5 2.6 3.8 5.6 3.8 9s-1.3 6.4-3.8 9c-2.5-2.6-3.8-5.6-3.8-9S9.5 5.600 12 3Z',
  scale: 'M12 4v16M7 20h10M5 8h14M5 8l-2.500 6a3 3 0 0 0 5 0L5 8Zm14 0-2.500 6a3 3 0 0 0 5 0L19 8Z',
  notes: 'M6 3h12v18H6zM9 8h6M9 12h6M9 16h3',
  letter: 'M4 5h16v14H4zM7 9h4M7 13h10M7 16h7',
  doc: 'M14 3H6v18h12V7l-4-4ZM14 3v4h4M9 12h6M9 16h4',
  eye: 'M2.5 12s3.500-6.500 9.500-6.500S21.500 12 21.500 12s-3.500 6.500-9.500 6.500S2.500 12 2.500 12ZM12 9.200a2.800 2.800 0 1 0 0 5.600 2.800 2.800 0 0 0 0-5.600Z',
  keyboard: 'M3 6.500h18v11H3zM6.500 10h.01M10 10h.01M14 10h.01M17.500 10h.01M8 14h8',
  key: 'M7.5 10.500a5 5 0 1 0 0 10 5 5 0 0 0 0-10zM20.500 3l-9.400 9.400M15.500 8l3 3 3-3-3-3',
  lock: 'M6 11h12v9H6zM9 11V8a3 3 0 0 1 6 0v3',
  panel: 'M4 5h16v14H4zM15 5v14',
  alert: 'M12 4 3 19h18L12 4ZM12 10v4M12 16.500v.01',
  user: 'M12 12a4 4 0 1 0 0-8 4 4 0 0 0 0 8ZM5 20a7 7 0 0 1 14 0',
  check: 'M5 12.500 10 17.500 19 7',
  layers: 'M12 4 3 8.500l9 4.500 9-4.500L12 4ZM3 13l9 4.500 9-4.500',
  stop: 'M7 7h10v10H7z',
  calc: 'M6 3h12v18H6zM9 7h6M9 11h.01M12 11h.01M15 11h.01M9 14.500h.01M12 14.500h.01M15 14.500h.01M9 18h6',
  memory: 'M9 3a3.500 3.500 0 0 0-3.500 3.500A3.500 3.500 0 0 0 4 13a3.500 3.500 0 0 0 3 5 3 3 0 0 0 5 1V4.500A2.900 2.900 0 0 0 9 3Zm3 1.500A2.900 2.900 0 0 1 15 3a3.500 3.500 0 0 1 3.500 3.500A3.500 3.500 0 0 1 20 13a3.500 3.500 0 0 1-3 5 3 3 0 0 1-5 1',
  archive: 'M3 4.500h18V9H3zM5 9v10.500h14V9M10 13h4',
  copy: 'M9 9h11v11H9zM5 15H4V4h11v1',
  thumbUp: 'M7 10v11H3V10h4ZM7 10l4-8c1.7 0 3 1.3 3 3v4h5.2a2 2 0 0 1 2 2.3l-1.4 8A2 2 0 0 1 17.8 21H7',
  thumbDown: 'M17 14V3h4v11h-4ZM17 14l-4 8c-1.7 0-3-1.3-3-3v-4H4.8a2 2 0 0 1-2-2.3l1.4-8A2 2 0 0 1 6.2 3H17',
  menu: 'M4 7h16M4 12h16M4 17h16',
  more: 'M5.5 12h.01M12 12h.01M18.5 12h.01',
  plug: 'M9 3v5M15 3v5M6.5 8h11v3.5a5.5 5.5 0 0 1-11 0V8ZM12 17v4',
  terminal: 'M3.5 5.5h17v13h-17zM7.5 9.500 10.500 12l-3 2.500M12.500 15h4',
  minus: 'M6 12h12',
  maximize: 'M5 5h14v14H5z',
  restore: 'M8.5 8.5h10v10h-10zM5.5 15.5v-10h10',
  expand: 'M4.5 9V4.5H9M15 4.5h4.5V9M19.5 15v4.5H15M9 19.5H4.5V15',
  sidebar: 'M3.5 5.5h17v13h-17zM14.5 5.5v13',
  chart: 'M4 20V4M4 20h16M8 16v-5M12 16V8M16 16v-3',
  table: 'M4 5h16v14H4zM4 10h16M4 15h16M10 5v14',
  play: 'M8 5.500v13l10-6.500-10-6.500Z',
  pause: 'M8 5v14M16 5v14',
  bolt: 'M13 3 5 13.500h6L10 21l9-11h-6l0-7Z',
  slides: 'M3 5h18v11H3zM12 16v4M8 20h8M7 9h6M7 12h4',
  snow: 'M12 2v20M3.300 7l17.400 10M20.700 7 3.300 17M9.500 3.500 12 6l2.500-2.500M9.500 20.500 12 18l2.500 2.500M3.600 10.500 7 9.600 6.100 6.200M20.400 13.500l-3.400.9.9 3.400M20.400 10.500 17 9.600l.9-3.400M3.600 13.500l3.400.9-.9 3.400',
  gift: 'M4 11h16v9a1 1 0 0 1-1 1H5a1 1 0 0 1-1-1ZM3 7h18v4H3ZM12 7v14M12 7S10.500 3 8 3a2 2 0 0 0 0 4ZM12 7s1.500-4 4-4a2 2 0 0 1 0 4Z',
  sunrise: 'M12 4v3M5.600 8.600l1.800 1.800M18.400 8.600l-1.800 1.800M3 17h18M7 17a5 5 0 0 1 10 0M6 21h12',
  command: 'M9 9h6v6H9zM9 9V7a2 2 0 1 0-2 2h2Zm6 0V7a2 2 0 1 1 2 2h-2ZM9 15v2a2 2 0 1 1-2-2h2Zm6 0v2a2 2 0 1 0 2-2h-2Z',
  retry: 'M4 12a8 8 0 0 1 13.700-5.600L20 8.500M20 4v4.500h-4.500M20 12a8 8 0 0 1-13.700 5.600L4 15.500M4 20v-4.500h4.500',
  info: 'M12 21a9 9 0 1 0 0-18 9 9 0 0 0 0 18ZM12 11v5M12 7.600v.01',
  radar: 'M21 12a9 9 0 1 1-9-9M17 12a5 5 0 1 1-5-5M12 12l6-6M12 12h.01',
  building: 'M4 21V5l8-2v18M12 8h8v13M3 21h18M7.500 8h1M7.500 12h1M7.500 16h1M15.500 12h1M15.500 16h1',
  // Verkehrskamera am Mast: Gehäuse, Linse, Halter
  cctv: 'M3.500 7.500 15 4.200l1.600 5.400L5.100 12.900ZM16.300 8.500l3.700-1.100M9.500 11.200 10.700 15H6v6M4 21h4M13.500 6.300h.01',
  server: 'M4 4h16v6H4zM4 14h16v6H4zM8 7h.01M8 17h.01M12 7h4M12 17h4',
  shuffle: 'M3 7h3.500c2 0 3.200 1 4.300 2.700l2.400 4.600C14.300 16 15.500 17 17.500 17H21M3 17h3.500c1.300 0 2.300-.4 3.100-1.300M13.900 8.300C14.700 7.400 15.700 7 17 7h4M18 4l3 3-3 3M18 14l3 3-3 3',
  sliders: 'M4 7h9M17 7h3M4 12h3M11 12h9M4 17h11M19 17h1M15 9a2 2 0 1 0 0-4 2 2 0 0 0 0 4ZM9 14a2 2 0 1 0 0-4 2 2 0 0 0 0 4ZM17 19a2 2 0 1 0 0-4 2 2 0 0 0 0 4Z',
  arrow: 'M5 12h14M13 6l6 6-6 6',
  mappin: 'M12 21s-6.500-5.800-6.500-10.500a6.500 6.500 0 0 1 13 0C18.500 15.200 12 21 12 21ZM12 13a2.500 2.500 0 1 0 0-5 2.500 2.500 0 0 0 0 5Z',
  network: 'M8.500 12a2.500 2.500 0 1 1-5 0 2.500 2.500 0 1 1 5 0ZM20.500 6a2.500 2.500 0 1 1-5 0 2.500 2.500 0 1 1 5 0ZM20.500 18a2.500 2.500 0 1 1-5 0 2.500 2.500 0 1 1 5 0ZM8.200 10.800l7.600-3.600M8.200 13.200l7.600 3.600',
  mic: 'M12 3a3 3 0 0 0-3 3v6a3 3 0 0 0 6 0V6a3 3 0 0 0-3-3ZM5.500 11a6.500 6.500 0 0 0 13 0M12 17.500V21M8.500 21h7',
  volume: 'M4 9.500h3.500L12 5.500v13l-4.500-4H4v-5ZM15.500 9a4.200 4.200 0 0 1 0 6M18 6.500a7.800 7.800 0 0 1 0 11',
  pulse: 'M3 12h4l2.500-6 4 12 2.500-6h5',
  star: 'M12 3.500l2.600 5.300 5.900.900-4.300 4.100 1 5.800L12 16.900 6.800 19.600l1-5.800L3.500 9.700l5.900-.900L12 3.500Z',
  code: 'M8.500 7 3.500 12l5 5M15.500 7l5 5-5 5M13.500 4.500l-3 15',
  rss: 'M5 5a14 14 0 0 1 14 14M5 11a8 8 0 0 1 8 8M6 18.500a.500.500 0 1 0 0-.010',
  folder: 'M3 6.500A1.500 1.500 0 0 1 4.500 5H9l2 2.500h8.500A1.500 1.500 0 0 1 21 9v9.500a1.500 1.500 0 0 1-1.500 1.500h-15A1.500 1.500 0 0 1 3 18.500v-12Z',
  // Neue Symbole für Widgets (2026-12-08) und Vorschau der Diagrammarten (v-…)
  grid: 'M4 4h7v7H4zM13 4h7v7h-7zM4 13h7v7H4zM13 13h7v7h-7z',
  resize: 'M14 4h6v6M10 20H4v-6M20 4l-7 7M4 20l7-7',
  trend: 'M3 17l6-6 4 4 8-8M15 7h6v6',
  gauge: 'M12 14l4-4M3.300 19a10 10 0 1 1 17.400 0M12 14h.01',
  pie: 'M21 12A9 9 0 1 1 12 3v9h9ZM15 3.500A9 9 0 0 1 20.500 9H15V3.500Z',
  target: 'M12 21a9 9 0 1 0 0-18 9 9 0 0 0 0 18ZM12 17a5 5 0 1 0 0-10 5 5 0 0 0 0 10ZM12 13a1 1 0 1 0 0-2 1 1 0 0 0 0 2Z',
  rocket: 'M5 15c-1.500 1.300-2 5-2 5s3.700-.5 5-2c.7-.8.7-2.100-.1-2.900a2.100 2.100 0 0 0-2.900-.1ZM12 15l-3-3a22 22 0 0 1 2-3.900A12.900 12.900 0 0 1 22 2c0 2.700-.8 7.500-6 11a22.400 22.400 0 0 1-4 2ZM9 12H4s.5-3 2-4c1.600-1.100 5 0 5 0M12 15v5s3-.5 4-2c1.100-1.600 0-5 0-5',
  flame: 'M8.500 14.500A2.500 2.500 0 0 0 11 12c0-1.400-.5-2-1-3-1.100-2.100-.2-4.100 2-6 .5 2.500 2 4.900 4 6.500 2 1.600 3 3.500 3 5.500a7 7 0 1 1-14 0c0-1.200.4-2.300 1-3a2.500 2.500 0 0 0 2.500 2.500Z',
  trophy: 'M8 21h8M12 17v4M7 4h10v5a5 5 0 0 1-10 0V4ZM7 6H4a3 3 0 0 0 3 4M17 6h3a3 3 0 0 1-3 4',
  crown: 'M5 18h14M3.500 7.500 8 11.500l4-6.500 4 6.500 4.500-4L18.500 18h-13L3.500 7.500Z',
  gem: 'M6 3h12l4 6-10 12L2 9l4-6ZM2 9h20M12 21 8 9l4-6 4 6-4 12',
  leaf: 'M11 20A7 7 0 0 1 9.800 6.100C15.500 5 17 4.500 19 2c1 2 2 4.200 2 8 0 5.500-4.800 10-10 10ZM2 21c0-3 1.900-5.400 5.100-6 2.400-.5 4.900-2 5.900-3',
  compass: 'M12 21a9 9 0 1 0 0-18 9 9 0 0 0 0 18ZM15.500 8.500l-2 5-5 2 2-5 5-2Z',
  planet: 'M12 17a5 5 0 1 0 0-10 5 5 0 0 0 0 10ZM16.900 9.600C20 8.600 22 8.800 22.300 9.700c.5 1.600-3.800 4.300-9.600 6.200S2 18 1.700 16.400c-.3-.9 1.300-2.200 4-3.300',
  atom: 'M12 12h.01M19.800 4.200c-1.600-1.600-6.100.3-10 4.200s-5.800 8.400-4.200 10 6.100-.3 10-4.200 5.800-8.400 4.200-10ZM4.200 4.200c-1.600 1.600.3 6.100 4.200 10s8.400 5.800 10 4.200-.3-6.100-4.200-10-8.400-5.800-10-4.200Z',
  cube: 'M12 3 20 7.500v9L12 21l-8-4.500v-9L12 3ZM4 7.500l8 4.500 8-4.500M12 12v9',
  infinity: 'M7 9a3 3 0 1 0 0 6c2.500 0 7.500-6 10-6a3 3 0 1 1 0 6c-2.500 0-7.500-6-10-6Z',
  bulb: 'M9 18h6M10 21h4M12 3a6 6 0 0 0-3.500 10.900c.6.500 1 1.200 1 2.100h5c0-.9.4-1.600 1-2.100A6 6 0 0 0 12 3Z',
  coffee: 'M4 8h13v5a5 5 0 0 1-5 5H9a5 5 0 0 1-5-5V8ZM17 9h1.500a2.500 2.500 0 0 1 0 5H17M7 3v2M11 3v2M15 3v2M4 21h14',
  wave: 'M2 12c2.500-5 4.500-5 6.500 0s4 5 6.500 0 4.500-5 6.500 0',
  palette: 'M12 3a9 9 0 0 0 0 18c1.100 0 1.800-.8 1.800-1.700 0-.5-.2-.9-.5-1.200-.3-.3-.5-.7-.5-1.200 0-.9.8-1.700 1.700-1.700H16a5 5 0 0 0 5-5c0-3.900-4-7.200-9-7.200ZM7.500 12h.01M9.500 8h.01M14.500 8h.01',
  'v-saeulen': 'M4 20h16M5.500 20v-7h3v7M10.500 20V6h3v14M15.500 20V10h3v10',
  'v-flaeche': 'M3 20h18M3 19V14l5-6 4 3 4-5 5 4v9H3Z',
  'v-linie': 'M3 20h18M3 16l5-6 4 3 4-6 5 4',
  'v-punkte': 'M3 21h18M6 21v-6M12 21V9M18 21v-9M7.500 13.500a1.500 1.500 0 1 1-3 0 1.500 1.500 0 1 1 3 0ZM13.500 7.500a1.500 1.500 0 1 1-3 0 1.500 1.500 0 1 1 3 0ZM19.500 10.500a1.500 1.500 0 1 1-3 0 1.500 1.500 0 1 1 3 0Z',
  'v-radial': 'M12 12V3a9 9 0 0 1 7.800 4.500L12 12ZM12 12h6a6 6 0 0 1-3 5.200L12 12ZM12 12l-2.500 4.300A5 5 0 0 1 7 12h5ZM12 12 9 6.800A6 6 0 0 1 12 6v6Z',
  'v-kumuliert': 'M3 20h18M3 19c5 0 6-2 9-5s5-7 9-9',
  'v-ring': 'M12 3a9 9 0 1 1-9 9M12 7.500A4.500 4.500 0 1 1 7.500 12M3 12h4.500M12 3v4.500',
  'v-halbring': 'M3 17a9 9 0 0 1 18 0M7.500 17a4.500 4.500 0 0 1 9 0M3 17h4.500M16.500 17H21M12 8v4.500',
  'v-kuchen': 'M21 12A9 9 0 1 1 12 3v9h9ZM15 3.500A9 9 0 0 1 20.500 9H15V3.500Z',
  'v-balken': 'M3 9h18v6H3zM10 9v6M15 9v6M3 19h8M3 5h12',
  'v-kacheln': 'M4 4h4v4H4zM10 4h4v4h-4zM16 4h4v4h-4zM4 10h4v4H4zM10 10h4v4h-4zM16 10h4v4h-4zM4 16h4v4H4zM10 16h4v4h-4z',
  'v-kalender': 'M4 5h16v15H4zM4 10h16M9 5v15M14 5v15M4 15h16',
  'v-wochen': 'M4 20h16M5.500 20v-5h3v5M10.500 20v-9h3v9M15.500 20V7h3v13',
  'v-linien': 'M3 9l4-3 4 2 4-3 6 2M3 19l4-4 4 2 4-5 6 3',
};

/** The path of an icon, for drawing it on a canvas (new Path2D(iconPath('user')), 24 × 24). */
export const iconPath = (name) => ICONS[name] || ICONS.spark;

export function icon(name, size = 18) {
  const svg = document.createElementNS('http://www.w3.org/2000/svg', 'svg');
  svg.setAttribute('viewBox', '0 0 24 24');
  svg.setAttribute('width', size);
  svg.setAttribute('height', size);
  svg.setAttribute('fill', 'none');
  svg.setAttribute('stroke', 'currentColor');
  svg.setAttribute('stroke-width', '1.7');
  svg.setAttribute('stroke-linecap', 'round');
  svg.setAttribute('stroke-linejoin', 'round');
  svg.setAttribute('aria-hidden', 'true');
  svg.classList.add('icon');
  const path = document.createElementNS('http://www.w3.org/2000/svg', 'path');
  path.setAttribute('d', ICONS[name] || ICONS.spark);
  svg.append(path);
  return svg;
}

// --- Tab-Leiste: eigene Symbole mit Umriss (normal) und gefüllt (aktiv) – wie in WhatsApp und Instagram -----------
// Beide Fassungen stehen im DOM, CSS blendet je nach .tab.active um (docs/ui-guidelines.md).
const rr = (x, y, s, r) => `M${x + r} ${y}h${s - 2 * r}a${r} ${r} 0 0 1 ${r} ${r}v${s - 2 * r}a${r} ${r} 0 0 1-${r} ${r}h-${s - 2 * r}a${r} ${r} 0 0 1-${r}-${r}v-${s - 2 * r}a${r} ${r} 0 0 1 ${r}-${r}Z`;
const GRID = [rr(3.5, 3.5, 7.5, 2), rr(13, 3.5, 7.5, 2), rr(3.5, 13, 7.5, 2), rr(13, 13, 7.5, 2)].join('');
export const TAB_ICONS = {
  home: { line: 'M4 10.6 12 4l8 6.6V19a1.5 1.5 0 0 1-1.5 1.5h-3.8v-5.2a1 1 0 0 0-1-1h-3.4a1 1 0 0 0-1 1v5.2H5.5A1.5 1.5 0 0 1 4 19v-8.4Z',
    fill: 'M4 10.6 12 4l8 6.6V19a1.5 1.5 0 0 1-1.5 1.5h-3.8v-5.2a1 1 0 0 0-1-1h-3.4a1 1 0 0 0-1 1v5.2H5.5A1.5 1.5 0 0 1 4 19v-8.4Z' },
  chat: { line: 'M12 3.8c4.8 0 8.6 3.4 8.6 7.6S16.8 19 12 19c-1.2 0-2.4-.2-3.4-.6L4 19.8l1.3-3.9C4.1 14.6 3.4 13 3.4 11.4 3.4 7.2 7.2 3.8 12 3.8Z',
    fill: 'M12 3.8c4.8 0 8.6 3.4 8.6 7.6S16.8 19 12 19c-1.2 0-2.4-.2-3.4-.6L4 19.8l1.3-3.9C4.1 14.6 3.4 13 3.4 11.4 3.4 7.2 7.2 3.8 12 3.8Z',
    extra: 'M8.3 11.4h.01M12 11.4h.01M15.7 11.4h.01' },
  users: { line: 'M9.5 11a3.6 3.6 0 1 0 0-7.2 3.6 3.6 0 0 0 0 7.2ZM2.8 20c0-3.5 3-5.9 6.7-5.9s6.7 2.4 6.7 5.9M16.2 4.1a3.5 3.5 0 0 1 0 6.6M18.4 14.5c1.7.7 2.8 2.6 2.8 4.9',
    fill: 'M9.5 11a3.6 3.6 0 1 0 0-7.2 3.6 3.6 0 0 0 0 7.2ZM2.8 19.6c0-3.4 3-5.5 6.7-5.5s6.7 2.1 6.7 5.5v.4H2.8v-.4Z',
    extra: 'M16.2 4.1a3.5 3.5 0 0 1 0 6.6M18.4 14.5c1.7.7 2.8 2.6 2.8 4.9' },
  book: { line: 'M5 5.4A2.4 2.4 0 0 1 7.4 3h11.1v14H7.4A2.4 2.4 0 0 0 5 19.4v-14ZM5 19.4A2.4 2.4 0 0 0 7.4 21h11.1M9 7.5h5.5',
    fill: 'M7.4 3h11.1v14H7.4A2.4 2.4 0 0 0 5 19.4v-14A2.4 2.4 0 0 1 7.4 3Z',
    extra: 'M5 19.4A2.4 2.4 0 0 0 7.4 21h11.1' },
  grid: { line: GRID, fill: GRID },
};

function tabSvg(d, filled, extra) {
  const svg = icon('spark', 26);
  svg.querySelector('path').setAttribute('d', d);
  svg.setAttribute('stroke-width', '1.8');
  if (filled) { svg.setAttribute('fill', 'currentColor'); svg.classList.add('ti-fill'); } else svg.classList.add('ti-line');
  if (extra) {
    const more = document.createElementNS('http://www.w3.org/2000/svg', 'path');
    more.setAttribute('d', extra);
    // Punkte in der gefüllten Sprechblase: in Hintergrundfarbe ausgespart
    if (filled && extra.includes('h.01')) { more.setAttribute('stroke', 'var(--tab-bg, #fff)'); more.setAttribute('stroke-width', '2.4'); }
    more.setAttribute('fill', 'none');
    svg.append(more);
  }
  return svg;
}

/** Symbol für die Tab-Leiste: Umriss und gefüllte Fassung übereinander (Name aus TAB_ICONS, sonst normales Icon). */
export function tabIcon(name) {
  const spec = TAB_ICONS[name];
  if (!spec) return h('span', { class: 'tab-icon' }, icon(name, 26));
  return h('span', { class: 'tab-icon' }, tabSvg(spec.line, false, null),
    tabSvg(spec.fill, true, spec.extra));
}

export function orb(size = 28, extraClass = '') {
  return h('span', { class: `orb ${extraClass}`, style: { '--orb-size': `${size}px` }, 'aria-hidden': 'true' },
    h('img', { src: '/static/img/aegis-orb.svg', alt: '', width: size, height: size }));
}

export function toast(message, kind = 'info') {
  const el = h('div', { class: `toast ${kind}`, role: kind === 'error' ? 'alert' : 'status' }, icon(kind === 'error' ? 'alert' : 'check', 16), h('span', {}, message));
  document.getElementById('toasts').append(el);
  const gone = () => { el.classList.add('out'); setTimeout(() => el.remove(), 260); };
  setTimeout(() => el.classList.add('out'), kind === 'error' ? 5200 : 2800);
  setTimeout(() => el.remove(), kind === 'error' ? 5600 : 3200);
  // Handy: Meldung oben wie eine Mitteilung – antippen oder nach oben wischen blendet sie aus
  let startY = null;
  el.addEventListener('touchstart', (event) => { startY = event.touches[0].clientY; }, { passive: true });
  el.addEventListener('touchmove', (event) => {
    if (startY === null) return;
    const dy = Math.min(0, event.touches[0].clientY - startY);
    el.style.transition = 'none';
    el.style.transform = `translateY(${dy}px)`;
  }, { passive: true });
  el.addEventListener('touchend', (event) => {
    const dy = startY === null ? 0 : event.changedTouches[0].clientY - startY;
    startY = null;
    el.style.transition = '';
    if (dy < -24) { el.style.transform = 'translateY(-140%)'; gone(); } else el.style.transform = '';
  });
  el.addEventListener('click', () => { if (window.matchMedia('(hover: none)').matches) gone(); });
}

/** Handy (schmales Fenster): Dialoge erscheinen als Blatt von unten, das sich nach unten wegwischen lässt. */
const phoneSheet = () => window.matchMedia('(max-width: 820px)').matches;
const calmMotion = () => window.matchMedia('(prefers-reduced-motion: reduce)').matches;

/**
 * Blatt nach unten wegziehen (Bottom-Sheet wie in iOS-Apps): ab 110 px oder mit Schwung schließt es, sonst federt es
 * zurück. Gezogen wird nur, solange darin nichts nach oben gescrollt ist – sonst scrollt der Inhalt wie gewohnt.
 */
export function dragToClose(sheet, close, { handle = sheet } = {}) {
  let start = null;
  const atTop = (target) => {
    for (let el = target; el && el !== sheet.parentElement; el = el.parentElement) {
      if (el.scrollTop > 0 && el.scrollHeight > el.clientHeight + 1) return false;
    }
    return true;
  };
  handle.addEventListener('touchstart', (event) => {
    const tag = event.target?.tagName;
    if (event.touches.length !== 1 || ['INPUT', 'TEXTAREA', 'SELECT'].includes(tag) || !atTop(event.target)) { start = null; return; }
    start = { x: event.touches[0].clientX, y: event.touches[0].clientY, t: performance.now(), dy: 0, moved: false };
  }, { passive: true });
  handle.addEventListener('touchmove', (event) => {
    if (!start) return;
    const dy = event.touches[0].clientY - start.y;
    const dx = event.touches[0].clientX - start.x;
    if (!start.moved && dy < -4) { start = null; return; } // nach oben: Inhalt scrollt
    if (!start.moved && Math.abs(dx) > 8 && Math.abs(dx) > dy) { start = null; return; } // zur Seite: z. B. Zeile wischen
    if (dy <= 0) return;
    start.moved = true;
    start.dy = dy;
    event.preventDefault();
    sheet.style.transition = 'none';
    sheet.style.transform = `translateY(${dy}px)`;
  }, { passive: false });
  const end = () => {
    if (!start) return;
    const { dy, t, moved } = start;
    start = null;
    if (!moved) return;
    sheet.style.transition = '';
    const speed = dy / Math.max(1, performance.now() - t);
    if (dy > 110 || (speed > 0.6 && dy > 30)) close(dy);
    else sheet.style.transform = '';
  };
  handle.addEventListener('touchend', end);
  handle.addEventListener('touchcancel', end);
}

// --- Doppeltippen ohne Folgen ------------------------------------------------------------------------------------
// Schließt ein Tipp ein Blatt (X, daneben tippen), landet der zweite Tipp eines Doppeltipps sonst auf dem, was darunter
// liegt – ein Knopf, eine Zeile, ein anderes Fenster. Deshalb verschluckt Ægis für einen Augenblick nach dem Schließen
// Tipps mit dem Finger (Maus und Tastatur nie).
let lastPointer = 'mouse';
let ghostUntil = 0;
document.addEventListener('pointerdown', (event) => { lastPointer = event.pointerType || 'mouse'; }, true);
document.addEventListener('click', (event) => {
  if (lastPointer === 'touch' && performance.now() < ghostUntil) { event.preventDefault(); event.stopPropagation(); }
}, true);
/** Nach dem Schließen per Finger: Tipps der nächsten Augenblicke treffen nichts darunter. */
export function swallowGhostTaps(ms = 380) {
  if (lastPointer === 'touch') ghostUntil = performance.now() + ms;
}

// Enter in a dialog closes it on key down. A button that got the focus back at that moment would receive the rest of the same key
// press and open its dialog again, so the focus goes back only when the key is up.
let pressed = '';
window.addEventListener('keydown', (event) => { if (event.key === 'Enter' || event.key === ' ') pressed = event.key; }, true);
window.addEventListener('keyup', () => { pressed = ''; }, true);
window.addEventListener('blur', () => { pressed = ''; });
function giveFocusBack(opener) {
  if (!pressed) { opener.focus({ preventScroll: true }); return; }
  window.addEventListener('keyup', () => {
    const now = document.activeElement;
    if (opener.isConnected && (!now || now === document.body || now.closest('.overlay.closing'))) opener.focus({ preventScroll: true });
  }, { once: true });
}

/** Tab stays inside a dialog: from the last element to the first and back. */
export function trapTab(event, box) {
  const stops = [...box.querySelectorAll('a[href], button:not([disabled]), input:not([disabled]), select:not([disabled]), textarea:not([disabled]), summary, [tabindex="0"]')]
    .filter((el) => el.getClientRects().length);
  if (!stops.length) { event.preventDefault(); return; }
  const at = stops.indexOf(document.activeElement);
  const edge = event.shiftKey ? at <= 0 : at === stops.length - 1 || at < 0;
  if (!edge) return;
  event.preventDefault();
  stops.at(event.shiftKey ? -1 : 0).focus();
}

export function modal({ title, body, actions = [], wide = false, onClose, sheetClass = '' }) {
  let closed = false;
  const opener = document.activeElement;  // gets the focus back when the dialog closes
  const touch = window.matchMedia('(hover: none)').matches;
  const close = () => {
    if (closed) return;
    closed = true;
    document.removeEventListener('keydown', onKey);
    window.removeEventListener('hashchange', close);
    swallowGhostTaps();
    onClose?.();
    // Not into a text field on the phone: that would open the keyboard
    if (opener?.isConnected && opener !== document.body && !(touch && opener.matches('input, textarea'))) giveFocusBack(opener);
    if (!phoneSheet() || calmMotion()) { overlay.remove(); return; }
    // Blatt fährt nach unten weg, der Hintergrund blendet aus
    overlay.classList.add('closing');
    box.style.transition = 'transform .22s cubic-bezier(.4, 0, 1, 1)';
    box.style.transform = 'translateY(105%)';
    setTimeout(() => overlay.remove(), 230);
  };
  const onKey = (event) => {
    if (overlay !== [...document.querySelectorAll('.overlay:not(.closing)')].at(-1)) return;  // only the dialog on top reacts
    if (event.key === 'Escape') close();
    else if (event.key === 'Tab') trapTab(event, box);
  };
  const footer = h('div', { class: 'modal-actions' }, actions.map((action) => {
    const button = h('button', { class: `btn ${action.kind || ''}`, type: 'button' }, action.label);
    button.addEventListener('click', async () => {
      button.disabled = true;
      try { if ((await action.run?.(close)) !== false) close(); } catch (error) { toast(error.message, 'error'); }
      button.disabled = false;
    });
    return button;
  }));
  const head = h('header', {}, h('span', { class: 'sheet-grabber', 'aria-hidden': 'true' }), h('h2', {}, title),
    h('button', { class: 'icon-btn sheet-close', type: 'button', title: t('common.close'), 'aria-label': t('common.close'), onClick: close }, icon('x')));
  const box = h('div', { class: `modal glass ${wide ? 'wide' : ''} ${sheetClass}`, role: 'dialog', 'aria-modal': 'true', 'aria-label': title, tabindex: '-1' },
    head, h('div', { class: 'modal-body' }, body), actions.length ? footer : null);
  const overlay = h('div', { class: 'overlay', onMousedown: (event) => { if (event.target === overlay) close(); } }, box);
  // Daneben ziehen bewegt nichts (sonst federt auf dem iPhone die ganze App mit)
  overlay.addEventListener('touchmove', (event) => { if (event.target === overlay && event.cancelable) event.preventDefault(); }, { passive: false });
  document.body.append(overlay);
  document.addEventListener('keydown', onKey);
  // Führt ein Link im Fenster woandershin, geht das Fenster mit zu (es bliebe sonst über der neuen Seite stehen)
  window.addEventListener('hashchange', close);
  dragToClose(box, close);
  // Auf dem Handy öffnet ein Feld nicht ungefragt die Tastatur (sie würde das halbe Blatt verdecken)
  const first = !phoneSheet() || !touch ? box.querySelector('.modal-body :is(input, textarea, select)') || footer.querySelector('button') : null;
  (first || box).focus({ preventScroll: !first });
  return { close, overlay };
}

/**
 * Aktionsblatt wie in iOS (z. B. lange auf einen Chat drücken): Liste von Aktionen plus „Abbrechen“.
 * actions: [{ label, icon?, danger?, run }]. Am Rechner erscheint es als kleiner Dialog.
 */
export function actionSheet({ title, actions }) {
  let dialog = null;
  const rows = h('div', { class: 'action-list' }, actions.map((action) => h('button', {
    class: `action-row ${action.danger ? 'danger' : ''}`, type: 'button',
    onClick: async () => { dialog.close(); try { await action.run?.(); } catch (error) { toast(error.message, 'error'); } },
  }, action.icon ? icon(action.icon, 19) : null, h('span', {}, action.label))));
  dialog = modal({ title, body: rows, sheetClass: 'action-sheet', actions: [{ label: t('common.cancel') }] });
  return dialog;
}

export function confirmDialog(title, text, label = t('common.delete')) {
  return new Promise((resolve) => {
    let done = false;
    modal({
      title, body: h('p', { class: 'muted' }, text), onClose: () => { if (!done) resolve(false); },
      actions: [{ label: t('common.cancel') }, { label, kind: 'danger', run: () => { done = true; resolve(true); } }],
    });
  });
}

/** Kleiner Dialog mit einem Textfeld. Liefert den eingegebenen Text oder null. */
export function promptDialog(title, label, value = '', confirmLabel = t('common.save')) {
  return new Promise((resolve) => {
    let done = false;
    const input = h('input', { type: 'text', value, maxlength: 120 });
    const finish = (result) => { done = true; resolve(result); };
    const dialog = modal({
      title, body: h('div', { class: 'form' }, field(label, input)), onClose: () => { if (!done) resolve(null); },
      actions: [{ label: t('common.cancel') }, { label: confirmLabel, kind: 'primary', run: () => finish(input.value.trim()) }],
    });
    input.addEventListener('keydown', (event) => { if (event.key === 'Enter') { finish(input.value.trim()); dialog.close(); } });
    input.select();
  });
}

const SVG_TAGS = new Set(['svg', 'rect', 'path', 'line', 'polyline', 'circle', 'text']);
const SVG_ATTRS = new Set(['xmlns', 'viewBox', 'role', 'aria-label', 'font-family', 'class', 'x', 'y', 'rx', 'width', 'height',
  'fill', 'fill-opacity', 'd', 'x1', 'y1', 'x2', 'y2', 'stroke', 'stroke-width', 'stroke-linejoin', 'stroke-linecap',
  'points', 'cx', 'cy', 'r', 'font-size', 'font-weight', 'text-anchor', 'data-tip']);

/** Übernimmt ein vom Server gezeichnetes Diagramm – nur bekannte Formen und Attribute, nichts Ausführbares. */
export function safeSvg(markup) {
  const doc = new DOMParser().parseFromString(markup || '', 'image/svg+xml');
  const root = doc.documentElement;
  if (!root || root.nodeName !== 'svg' || doc.querySelector('parsererror')) return null;
  const clean = (el) => {
    for (const child of [...el.children]) { if (SVG_TAGS.has(child.nodeName)) clean(child); else child.remove(); }
    for (const attr of [...el.attributes]) {
      if (!SVG_ATTRS.has(attr.name) || /url\(|javascript:|expression/i.test(attr.value)) el.removeAttribute(attr.name);
    }
  };
  clean(root);
  root.removeAttribute('width');
  root.removeAttribute('height');
  return document.importNode(root, true);
}

/** Diagramm vom Server (gleiches Layout wie im Chat) mit Hinweis beim Zeigen und Tabelle als Alternative. */
export function chartCard(chart) {
  const svg = safeSvg(chart.svg);
  if (!svg) return null;
  const tip = h('div', { class: 'chart-tip', hidden: true });
  const plot = h('div', { class: 'chart-plot' }, svg, tip);
  plot.addEventListener('pointermove', (event) => {
    const mark = event.target.closest?.('[data-tip]');
    if (!mark) { tip.hidden = true; return; }
    tip.textContent = mark.getAttribute('data-tip');
    tip.hidden = false;
    const box = plot.getBoundingClientRect();
    const k = zoomK();
    tip.style.left = `${Math.min(Math.max((event.clientX - box.left) / k, 70), box.width / k - 70)}px`;
    tip.style.top = `${(event.clientY - box.top) / k - 10}px`;
  });
  plot.addEventListener('pointerleave', () => { tip.hidden = true; });
  const [head = [], ...rows] = chart.table || [];
  const table = h('div', { class: 'table-wrap chart-table', hidden: true }, h('table', {},
    h('thead', {}, h('tr', {}, head.map((cell) => h('th', {}, cell)))),
    h('tbody', {}, rows.map((row) => h('tr', {}, row.map((cell, index) => h(index ? 'td' : 'th', {}, cell)))))));
  const toggleLabel = h('span', {}, t('ui.showTable'));
  return h('figure', { class: 'chart-card', onClick: (event) => event.stopPropagation() }, plot, table,
    h('figcaption', {},
      rows.length ? h('button', {
        class: 'link', type: 'button',
        onClick: () => { table.hidden = !table.hidden; toggleLabel.textContent = table.hidden ? t('ui.showTable') : t('ui.hideTable'); },
      }, icon('table', 13), toggleLabel) : null,
      chart.file ? h('a', { class: 'link', href: chart.file.url, download: chart.file.name }, icon('download', 13), t('ui.saveImage')) : null));
}

export function field(label, control, help) {
  return h('label', { class: 'field' }, h('span', { class: 'field-label' }, label), control,
    help ? h('span', { class: 'field-help' }, help) : null);
}

// --- Formatierung -----------------------------------------------------------
// Language of numbers and dates follows the interface language (js/i18n.js, nightly list L1)
let nf = null;
let nfLocale = '';
export const num = (value) => {
  if (nfLocale !== locale()) { nfLocale = locale(); nf = new Intl.NumberFormat(nfLocale); }
  return nf.format(Math.round(value || 0));
};

export function compact(value) {
  if (value >= 1_000_000) return t('num.million', { n: (value / 1_000_000).toLocaleString(locale(), { maximumFractionDigits: 1 }) });
  if (value >= 10_000) return `${Math.round(value / 1000)}k`;
  if (value >= 1000) return `${(value / 1000).toLocaleString(locale(), { maximumFractionDigits: 1 })}k`;
  return String(Math.round(value || 0));
}

export function bytes(value) {
  if (value >= 1024 * 1024) return `${(value / 1024 / 1024).toLocaleString(locale(), { maximumFractionDigits: 1 })} MB`;
  if (value >= 1024) return `${Math.round(value / 1024)} KB`;
  return `${value} B`;
}

export function duration(ms) {
  if (ms === undefined || ms === null) return '';
  return ms < 1000 ? `${ms} ms` : `${(ms / 1000).toLocaleString(locale(), { maximumFractionDigits: 1 })} s`;
}

export function dateTime(ts) {
  if (!ts) return '–';
  return new Date(ts * 1000).toLocaleString(locale(), { day: '2-digit', month: '2-digit', year: 'numeric', hour: '2-digit', minute: '2-digit' });
}

export function relTime(ts) {
  const diff = Date.now() / 1000 - ts;
  if (diff < 60) return t('time.justNow');
  if (diff < 3600) return t('time.minutesAgo', { n: Math.floor(diff / 60) });
  if (diff < 86400) return t('time.hoursAgo', { n: Math.floor(diff / 3600) });
  if (diff < 172800) return t('time.yesterday');
  return new Date(ts * 1000).toLocaleDateString(locale(), { day: '2-digit', month: '2-digit' });
}

/** Zeitpunkt in der nahen Zukunft oder Vergangenheit: „heute, 08:00“, „morgen, 08:00“, „Mo., 16.11., 08:00“. */
export function whenLabel(value) {
  if (!value) return '';
  const date = typeof value === 'number' ? new Date(value * 1000) : new Date(value);
  if (Number.isNaN(date.getTime())) return String(value);
  const time = date.toLocaleTimeString(locale(), { hour: '2-digit', minute: '2-digit' });
  const startOf = (d) => new Date(d.getFullYear(), d.getMonth(), d.getDate()).getTime();
  const days = Math.round((startOf(date) - startOf(new Date())) / 86400000);
  const at = (day) => t('time.dayAt', { day, time });
  if (days === 0) return at(t('time.today'));
  if (days === 1) return at(t('time.tomorrow'));
  if (days === -1) return at(t('time.yesterday'));
  return at(date.toLocaleDateString(locale(), { weekday: 'short', day: '2-digit', month: '2-digit' }));
}

export function isoDateLabel(iso) {
  if (!iso) return '';
  const [y, m, d] = iso.split('-');
  if (lang() !== 'de' && y && m && d) {
    return new Date(Number(y), Number(m) - 1, Number(d)).toLocaleDateString(locale(), { day: '2-digit', month: '2-digit', year: 'numeric' });
  }
  return `${d}.${m}.${y}`;
}

export const initials = (name) => (name || '?').split(/\s+/).map((part) => part[0]).slice(0, 2).join('').toUpperCase();

// --- Markdown ---------------------------------------------------------------
const esc = (text) => text.replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;').replace(/"/g, '&quot;');

function inline(text, cites) {
  let out = esc(text);
  out = out.replace(/`([^`]+)`/g, '<code>$1</code>');
  out = out.replace(/\[([^\]]+)\]\(((?:https?:\/\/|\/api\/files\/|\/#\/|#\/)[^\s)]+)\)/g,
    (_, label, url) => `<a href="${url}" target="_blank" rel="noopener noreferrer">${label}</a>`);
  out = out.replace(/\*\*([^*]+)\*\*/g, '<strong>$1</strong>');
  out = out.replace(/(^|[^*\w])\*([^*\n]+)\*(?![*\w])/g, '$1<em>$2</em>');
  out = out.replace(/\[(\d{1,3})\]/g, (match, n) => (cites && cites.has(Number(n))
    ? `<button type="button" class="cite" data-cite="${n}" title="${t('ui.showSource', { n })}">${n}</button>` : match));
  return out;
}

/** Wandelt Markdown in HTML um. Der Text wird zuerst vollständig maskiert; es entstehen nur bekannte Tags. */
export function markdown(source, cites = null) {
  const lines = (source || '').replace(/\r\n/g, '\n').split('\n');
  const html = [];
  let i = 0;
  const isTableRow = (line) => /^\s*\|.*\|\s*$/.test(line);
  while (i < lines.length) {
    const line = lines[i];
    if (/^```/.test(line)) {
      const code = [];
      i += 1;
      while (i < lines.length && !/^```/.test(lines[i])) code.push(lines[i++]);
      i += 1;
      html.push(`<pre><code>${esc(code.join('\n'))}</code></pre>`);
    } else if (/^#{1,6}\s/.test(line)) {
      const level = Math.min(line.match(/^#+/)[0].length + 2, 6);
      html.push(`<h${level}>${inline(line.replace(/^#+\s*/, ''), cites)}</h${level}>`);
      i += 1;
    } else if (isTableRow(line) && i + 1 < lines.length && /^\s*\|?[\s:|-]+\|?\s*$/.test(lines[i + 1])) {
      const cells = (row) => row.trim().replace(/^\||\|$/g, '').split('|').map((cell) => inline(cell.trim(), cites));
      const head = cells(line);
      i += 2;
      const rows = [];
      while (i < lines.length && isTableRow(lines[i])) rows.push(cells(lines[i++]));
      html.push(`<div class="table-wrap"><table><thead><tr>${head.map((c) => `<th>${c}</th>`).join('')}</tr></thead><tbody>${
        rows.map((row) => `<tr>${row.map((c) => `<td>${c}</td>`).join('')}</tr>`).join('')}</tbody></table></div>`);
    } else if (/^\s*([-*•]|\d+[.)])\s+/.test(line)) {
      const ordered = /^\s*\d+[.)]\s+/.test(line);
      const items = [];
      while (i < lines.length && /^\s*([-*•]|\d+[.)])\s+/.test(lines[i])) {
        const parts = [lines[i].replace(/^\s*([-*•]|\d+[.)])\s+/, '')];
        i += 1;
        // Indented lines under an item keep their line breaks (e.g. the change list of a desktop step)
        while (i < lines.length && /^\s{2,}\S/.test(lines[i]) && !/^\s*([-*•]|\d+[.)])\s+/.test(lines[i])) parts.push(lines[i++].trim());
        items.push(`<li>${parts.map((part) => inline(part, cites)).join('<br>')}</li>`);
      }
      html.push(ordered ? `<ol>${items.join('')}</ol>` : `<ul>${items.join('')}</ul>`);
    } else if (/^\s*>\s?/.test(line)) {
      const quote = [];
      while (i < lines.length && /^\s*>\s?/.test(lines[i])) quote.push(lines[i++].replace(/^\s*>\s?/, ''));
      html.push(`<blockquote>${inline(quote.join(' '), cites)}</blockquote>`);
    } else if (/^\s*(-{3,}|\*{3,})\s*$/.test(line)) {
      html.push('<hr>');
      i += 1;
    } else if (!line.trim()) {
      i += 1;
    } else {
      const para = [];
      while (i < lines.length && lines[i].trim() && !/^(```|#{1,6}\s|\s*([-*•]|\d+[.)])\s+|\s*>)/.test(lines[i])
        && !(isTableRow(lines[i]) && i + 1 < lines.length && /^\s*\|?[\s:|-]+\|?\s*$/.test(lines[i + 1]))) para.push(lines[i++]);
      html.push(`<p>${para.map((l) => inline(l, cites)).join('<br>')}</p>`);
    }
  }
  return html.join('');
}
