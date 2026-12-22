// Translation framework (nightly list L1, 0.91.0).
// i18n: all texts from the catalog
//
//   t('shell.newChat')                 → "Neuer Chat" / "New chat"
//   t('time.minutesAgo', { n: 5 })     → "vor 5 Min." / "5 min ago"
//   t('nav.start', null, 'Start')      → the third argument is used when no catalog has the key
//
// Catalogs live in /static/i18n/<code>.json (flat keys, `{name}` placeholders). German is the source language and is
// always loaded as the fallback, so a key that is missing in another catalog shows German instead of the bare key.
// The language is the user's choice from Profile → Sprache (stored on the server, the same on every device); without
// a choice the browser language decides. `locale()` gives the matching locale for dates and numbers.
//
// New strings: add the key to every catalog in aegis/web/i18n/ (tests/test_i18n.py checks that they match).

export const LANGUAGES = {
  de: { label: 'Deutsch', locale: 'de-DE' },
  en: { label: 'English', locale: 'en-US' },
};
const SOURCE = 'de';
const STORE = 'aegis-lang';
const catalogs = {};
let current = SOURCE;
let choice = '';  // '' = follow the browser
let generation = 0;  // grows whenever texts may have changed (language switch, catalogs loaded)

/** The language the browser prefers, if Ægis has a catalog for it (otherwise German). */
export function browserLanguage() {
  const wanted = (navigator.languages && navigator.languages.length ? navigator.languages : [navigator.language || ''])
    .map((tag) => String(tag || '').toLowerCase().split('-')[0]);
  return wanted.find((code) => LANGUAGES[code]) || SOURCE;
}

export const lang = () => current;
export const languageChoice = () => choice;

/** Locale for Intl/toLocale*: German as de-DE; English follows the browser's English variant (en-GB, en-US …). */
export function locale() {
  if (current === 'en') {
    const tag = (navigator.languages || [navigator.language || '']).find((item) => /^en-/i.test(item || ''));
    return tag || LANGUAGES.en.locale;
  }
  return LANGUAGES[current]?.locale || 'de-DE';
}

async function load(code) {
  if (catalogs[code]) return catalogs[code];
  try {
    const response = await fetch(`/static/i18n/${code}.json`, { credentials: 'same-origin' });
    catalogs[code] = response.ok ? await response.json() : {};
  } catch {
    catalogs[code] = {};  // offline without cache: German texts from the code (fallback argument) stay
  }
  return catalogs[code];
}

/**
 * Switch to `wanted` ('' = browser language). Loads the catalog(s) first, then sets <html lang> and tells open pages
 * via the event 'aegis:lang'. Remembered on this device too, so the login page already speaks the right language.
 */
export async function setLanguage(wanted = '') {
  choice = LANGUAGES[wanted] ? wanted : '';
  const code = choice || browserLanguage();
  await Promise.all([load(SOURCE), load(code)]);
  const changed = code !== current;
  current = code;
  generation += 1;
  document.documentElement.lang = code;
  try { if (choice) localStorage.setItem(STORE, choice); else localStorage.removeItem(STORE); } catch { /* no storage */ }
  if (changed) window.dispatchEvent(new CustomEvent('aegis:lang', { detail: { lang: code } }));
  return code;
}

/** Start: the choice remembered on this device (before login), otherwise the browser language. */
export function initLanguage() {
  let stored = '';
  try { stored = localStorage.getItem(STORE) || ''; } catch { /* no storage */ }
  return setLanguage(stored);
}

function fill(text, vars) {
  if (!vars) return text;
  return text.replace(/\{(\w+)\}/g, (match, name) => (vars[name] !== undefined && vars[name] !== null ? String(vars[name]) : match));
}

/** Translate `key`; `vars` fill `{placeholders}`; `fallback` is used when no catalog knows the key. */
export function t(key, vars = null, fallback = undefined) {
  const text = catalogs[current]?.[key] ?? catalogs[SOURCE]?.[key] ?? fallback ?? key;
  return fill(text, vars);
}

/** Does the current catalog itself have the key (not only German)? */
export const has = (key) => Boolean(catalogs[current]?.[key]);

/** Count-dependent text: `${key}.one` for 1, otherwise `${key}.other`; `{n}` is filled with the count. */
export function tn(key, n, vars = null) {
  return t(`${key}.${n === 1 ? 'one' : 'other'}`, { n, ...(vars || {}) });
}

/**
 * Text with DOM nodes in it, e.g. tNodes('chat.aboutContact', { name: h('strong', {}, name) }) for
 * "Conversation about {name} – …": returns an array of strings and nodes for h(), so the word order stays the language's.
 */
export function tNodes(key, nodes) {
  const text = t(key);
  const parts = [];
  let last = 0;
  text.replace(/\{(\w+)\}/g, (match, name, at) => {
    parts.push(text.slice(last, at), nodes && name in nodes ? nodes[name] : match);
    last = at + match.length;
    return match;
  });
  parts.push(text.slice(last));
  return parts.filter((part) => part !== '');
}

/** The German source text of `key` (or undefined) – e.g. to tell a standard label sent by the server from a custom one. */
export const sourceText = (key) => catalogs[SOURCE]?.[key];

/** A name the server sends in German: translated when it is exactly the catalog's German text, otherwise shown as sent. */
export const fromServer = (key, text) => (text && sourceText(key) === text ? t(key) : text);

/** Tools as `/api/tools` sends them, with name and category in the user's language (`tool.<name>`, `toolcat.<category>`). */
export const localTools = (tools) => (tools || []).map((tool) => ({ ...tool,
  label: fromServer(`tool.${tool.name}`, tool.label) || tool.name, category: t(`toolcat.${tool.category}`, null, tool.category) }));

/**
 * A module-level table of texts (array or object) that is built again when the language changes, e.g.
 *   const TABS = lazy(() => [['start', t('nav.start')], …]);
 * Module code runs before the catalogs are loaded, so such tables can't call t() directly. Reads go to a fresh copy
 * per language; the table must not be changed from outside.
 */
export function lazy(make) {
  let built = -1;
  let value;
  const now = () => { if (built !== generation) { value = make(); built = generation; } return value; };
  const target = Array.isArray(make()) ? [] : {};
  return new Proxy(target, {
    get: (_, key) => { const v = now(); const item = Reflect.get(v, key); return typeof item === 'function' && key !== 'constructor' ? item.bind(v) : item; },
    has: (_, key) => Reflect.has(now(), key),
    ownKeys: () => Reflect.ownKeys(now()),
    getOwnPropertyDescriptor: (_, key) => {
      const desc = Reflect.getOwnPropertyDescriptor(now(), key);
      if (desc && key !== 'length') desc.configurable = true;
      return desc;
    },
  });
}
