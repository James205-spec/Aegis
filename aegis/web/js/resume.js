// Zurück an die richtige Stelle: Ægis merkt sich je Bereich die zuletzt offene Unterseite (Chat, Recherche-Akte,
// Tiefenrecherche, Feintuning-Lauf …). Wer über die Seitenleiste zurückkommt, landet wieder dort – und nach dem
// Schließen und erneuten Öffnen des Fensters an der zuletzt offenen Stelle. Gemerkt wird nur die Adresse in der
// App (z. B. „#/recherche/tief“), keine Inhalte.
// i18n: all texts from the catalog
const KEY = 'aegis-zuletzt';
const MAX_AGE = 12 * 3600 * 1000; // danach beginnt Ægis wieder auf der Startseite

function load() {
  try { return JSON.parse(localStorage.getItem(KEY) || '{}') || {}; } catch { return {}; }
}

function save(data) {
  try { localStorage.setItem(KEY, JSON.stringify(data)); } catch { /* ohne Speicher: nur für diese Sitzung nicht */ }
}

let cache = null;
const data = () => { cache = cache || load(); return cache; };

/** Merkt sich die aktuelle Adresse für Benutzer und Bereich. */
export function remember(userId, hash, section) {
  if (!userId || !section || !hash || !hash.startsWith('#/')) return;
  const all = data();
  const mine = all[userId] && typeof all[userId] === 'object' ? all[userId] : { sections: {} };
  mine.last = hash;
  mine.at = Date.now();
  mine.sections = { ...(mine.sections || {}), [section]: hash };
  all[userId] = mine;
  save(all);
}

const fresh = (mine) => mine && Date.now() - (mine.at || 0) < MAX_AGE;

/** Zuletzt offene Unterseite eines Bereichs (oder null). */
export function lastIn(userId, section) {
  const mine = data()[userId];
  return fresh(mine) ? (mine.sections || {})[section] || null : null;
}

/** Zuletzt offene Stelle überhaupt – für den Start des Fensters. */
export function lastPlace(userId) {
  const mine = data()[userId];
  return fresh(mine) ? mine.last || null : null;
}

/** Wird beim Start eine „leere“ Adresse geöffnet (Fenster neu, App vom Home-Bildschirm), geht es dort weiter? */
export function isEntry(hash) {
  return !hash || hash === '#' || hash === '#/' || hash === '#/start';
}
