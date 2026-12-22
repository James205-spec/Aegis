// Ablage auf dem Rechner: Dateien, die Ægis auf diesem Gerät ablegen soll.
//
// Läuft das Backend auf dem Mac selbst, legt es die Dateien direkt im Ægis-Ordner ab – hier bleibt nichts zu tun.
// Läuft es auf einem Server (Raspberry Pi), warten die Dateien in einer Warteschlange: Die Mac-App holt sie still
// in ihren Ægis-Ordner, Browser und Handy zeigen eine Karte mit „Speichern“.
// i18n: all texts from the catalog
import { get, post } from './api.js';
import { bytes, h, icon, toast } from './ui.js';
import { t, tn } from './i18n.js';

const desktop = () => window.aegisDesktop || null;
const inFlight = new Set();
const shownInTray = new Set();
let timer = null;
let started = false;

export function deviceLabel() {
  if (desktop()) return 'Mac';
  const ua = navigator.userAgent;
  if (/iPhone/.test(ua)) return 'iPhone';
  if (/iPad/.test(ua) || (/Macintosh/.test(ua) && navigator.maxTouchPoints > 1)) return 'iPad';
  if (/Android/.test(ua)) return 'Android';
  return 'Browser';
}

/** Meldung „Abgelegt …“ mit „Im Finder zeigen“ (Mac-App) – länger sichtbar als ein normaler Hinweis. */
export function droppedToast(name, path) {
  const app = desktop();
  const el = h('div', { class: 'toast drop-toast' }, icon('folder', 16),
    h('span', {}, h('strong', {}, name), h('small', {}, path ? t('drops.abgelegtIn', { replace: path.replace(/\/[^/]+$/, '') }) : t('drops.gespeichert'))),
    app?.revealFile && path ? h('button', { class: 'btn small', type: 'button', onClick: () => app.revealFile(path) }, t('drops.imFinderZeigen')) : null);
  document.getElementById('toasts')?.append(el);
  setTimeout(() => el.classList.add('out'), 6500);
  setTimeout(() => el.remove(), 7000);
}

function saveInBrowser(drop) {
  const link = h('a', { href: drop.url, download: drop.name, hidden: true });
  document.body.append(link);
  link.click();
  link.remove();
}

async function markDelivered(drop, path) {
  try { await post(`/drops/${drop.id}/delivered`, { path: path || '', device: deviceLabel() }); } catch { /* nächster Abgleich */ }
}

// --- Karte für Browser und Handy ------------------------------------------------------
function tray() {
  let el = document.getElementById('drop-tray');
  if (!el) {
    el = h('aside', { id: 'drop-tray', class: 'drop-tray', role: 'region', 'aria-label': t('drops.dateienVonGis') });
    document.body.append(el);
  }
  return el;
}

function renderTray(pending) {
  const fresh = pending.filter((drop) => !inFlight.has(drop.id));
  const el = tray();
  el.replaceChildren();
  if (!fresh.length) { el.remove(); return; }
  el.append(...[
    h('header', {}, icon('folder', 16), h('strong', {}, fresh.length === 1 ? t('drops.gisHatEineDatei') : tn('drops.gisHatDateienFuer', fresh.length))),
    h('ul', {}, fresh.slice(0, 5).map((drop) => h('li', {},
      h('span', { class: 'drop-name' }, h('strong', {}, drop.name), h('small', {}, `${drop.subfolder ? `${drop.subfolder} · ` : ''}${bytes(drop.size)}`)),
      h('button', {
        class: 'btn primary small', type: 'button',
        onClick: async () => {
          inFlight.add(drop.id);
          saveInBrowser(drop);
          await markDelivered(drop, '');
          toast(`${drop.name} gespeichert.`);
          check();
        },
      }, icon('download', 14), t('common.save')),
      h('button', {
        class: 'icon-btn', type: 'button', title: t('drops.verwerfen'), 'aria-label': t('drops.discardName', { name: drop.name }),
        onClick: async () => { inFlight.add(drop.id); try { await post(`/drops/${drop.id}/dismiss`); } catch { /* egal */ } check(); },
      }, icon('x', 14))))),
    fresh.length > 5 ? h('p', { class: 'muted small' }, t('drops.undWeitereUnterProfil', { v1: fresh.length - 5 })) : null,
  ].filter(Boolean));
  fresh.forEach((drop) => shownInTray.add(drop.id));
}

// --- Abgleich -------------------------------------------------------------------------
export async function check() {
  let data;
  try { data = await get('/drops?pending=true'); } catch { return; }
  const pending = data.drops || [];
  const app = desktop();
  if (app?.saveFile) {
    // Mac-App mit Ægis auf dem Pi: still in den Ægis-Ordner, die App meldet sich mit „aegis:desktop“ zurück
    for (const drop of pending) {
      if (inFlight.has(drop.id)) continue;
      inFlight.add(drop.id);
      app.saveFile({ id: drop.id, url: drop.url, name: drop.name, subfolder: drop.subfolder });
    }
    return;
  }
  renderTray(pending);
}

function onDesktopEvent(event) {
  const detail = event.detail || {};
  if (detail.type !== 'drop' || !detail.id) return;
  if (detail.ok) {
    markDelivered({ id: detail.id }, detail.path);
    droppedToast(detail.name || t('drops.datei'), detail.path);
  } else {
    inFlight.delete(detail.id);
    toast(t('drops.konnteNichtAbgelegtWerden', { v1: detail.name || t('drops.datei'), v2: detail.error || t('drops.unbekannterFehler') }), 'error');
  }
}

/** Startet den Abgleich (nach der Anmeldung). Danach alle 45 Sekunden und beim Zurückkehren in die App. */
export function watchDrops() {
  check();
  if (started) return;
  started = true;
  window.addEventListener('aegis:desktop', onDesktopEvent);
  document.addEventListener('visibilitychange', () => { if (document.visibilityState === 'visible') check(); });
  timer = setInterval(() => { if (document.visibilityState === 'visible') check(); }, 45000);
}

export function stopDrops() {
  clearInterval(timer);
  timer = null;
  started = false;
  window.removeEventListener('aegis:desktop', onDesktopEvent);
  document.getElementById('drop-tray')?.remove();
}

/** Zeile unter einer Antwort: wohin Ægis die Datei gelegt hat. */
export function dropChips(list) {
  if (!list?.length) return null;
  const app = desktop();
  return h('div', { class: 'drops' }, list.map((drop) => {
    const placed = drop.status === 'abgelegt' && drop.path;
    return h('div', { class: `drop-chip ${placed ? 'placed' : 'waiting'}` },
      icon('folder', 18),
      h('span', {}, h('strong', {}, drop.name),
        h('small', {}, placed ? t('drops.aufDemRechnerAbgelegt', { path: drop.path }) : t('drops.fuerIhreGeraeteBereit', { v1: drop.subfolder ? `${drop.subfolder}/` : '' }))),
      placed && app?.revealFile
        ? h('button', { class: 'act', type: 'button', onClick: (event) => { event.stopPropagation(); app.revealFile(drop.path); } }, t('drops.imFinderZeigen'))
        : h('a', { class: 'act', href: drop.url, download: drop.name, onClick: (event) => event.stopPropagation() }, icon('download', 13), t('common.save')));
  }));
}
