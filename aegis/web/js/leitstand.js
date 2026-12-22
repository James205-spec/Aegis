// Leitstand „Läuft gerade“: ein Knopf oben in der Seitenleiste. Er pulsiert, solange etwas im Hintergrund arbeitet
// (Telegram-Anfragen, Training, Tiefenrecherche, KI-Team, Projekte, OSINT, Downloads, Wissen einlesen – alles aus aegis/progress.py),
// zeigt die Zahl und öffnet eine Übersicht mit Fortschrittsbalken und Sprung an die Stelle.
// i18n: all texts from the catalog
import { get } from './api.js';
import { clear, h, icon, whenDropdownsClosed, zoomK } from './ui.js';
import { t } from './i18n.js';

const GROUP_ICONS = { anfragen: 'telegram', team: 'users', projekte: 'code', training: 'layers', research: 'spark', osint: 'radar', downloads: 'download', wissen: 'book' };
let data = { groups: [], count: 0 };
let timer = null;
let button = null;
let panel = null;

async function refresh() {
  try { data = await get('/laeuft'); } catch { return; }
  paint();
}

function paint() {
  if (button?.isConnected) {
    button.classList.toggle('busy', data.count > 0);
    button.title = data.count ? t('live.laeuftGerade', { count: data.count, v2: data.count === 1 ? t('live.vorgang') : t('live.vorgaenge') }) : t('live.laeuftGeradeNichtsIm');
    const badge = button.querySelector('.live-count');
    badge.textContent = data.count > 9 ? '9+' : String(data.count || '');
  }
  if (panel?.isConnected) fill();
}

function schedule() {
  clearTimeout(timer);
  // offen: alle 4 s, sonst alle 8 s – eine Telegram-Anfrage dauert oft nur Sekunden und soll trotzdem auftauchen
  const wait = panel?.isConnected ? 4000 : 8000;
  timer = setTimeout(() => whenDropdownsClosed(async () => {
    if (button?.isConnected && document.visibilityState !== 'hidden') await refresh();
    if (button?.isConnected) schedule();
  }), wait);
}

export function liveItem(entry, key) {
  const pct = entry.prozent;
  return h('a', { class: 'live-item', href: entry.link || '#/start' },
    h('span', { class: 'live-item-icon' }, icon(GROUP_ICONS[key] || 'pulse', 15)),
    h('span', { class: 'live-item-body' },
      h('span', { class: 'live-item-head' }, h('strong', {}, entry.titel),
        pct !== null && pct !== undefined ? h('b', {}, `${Math.round(pct)} %`) : null),
      h('span', { class: `live-bar ${pct === null || pct === undefined ? 'unknown' : ''}` },
        h('i', { style: { width: pct === null || pct === undefined ? '35%' : `${Math.max(3, Math.min(100, pct))}%` } })),
      entry.stand ? h('small', {}, entry.stand) : null));
}

function fill() {
  clear(panel,
    h('div', { class: 'live-head' }, h('h3', {}, t('live.laeuftGerade2')),
      h('span', { class: 'muted small' }, data.count ? t('live.live', { count: data.count, v2: data.count === 1 ? t('live.vorgang') : t('live.vorgaenge') }) : t('live.allQuiet'))),
    data.count ? data.groups.map((group) => h('section', { class: 'live-group' },
      h('h4', {}, group.label), group.items.map((entry) => liveItem(entry, group.key))))
      : h('div', { class: 'live-empty' }, icon('check', 22),
        h('p', {}, t('live.geradeLaeuftNichtsIm')),
        h('small', { class: 'muted' }, t('live.anfragenUeberTelegramTrainings'))));
}

function toggle() {
  if (panel?.isConnected) { panel.remove(); return; }
  document.querySelector('.popover')?.remove();
  panel = h('div', { class: 'popover glass live-panel', role: 'dialog', 'aria-label': t('live.laeuftGerade2') });
  fill();
  document.body.append(panel);
  const k = zoomK();
  const rect = button.getBoundingClientRect();
  const vw = window.innerWidth / k; // Fensterbreite in CSS-Pixeln der (evtl. vergrößerten) Seite
  const width = Math.min(380, vw - 24);
  panel.style.width = `${width}px`;
  panel.style.left = `${Math.max(12, Math.min(rect.left / k, vw - width - 12))}px`;
  panel.style.top = `${rect.bottom / k + 8}px`;
  const close = (event) => {
    if (!panel.contains(event.target) && !button.contains(event.target) || event.target.closest('a')) {
      panel.remove();
      document.removeEventListener('click', close, true);
    }
  };
  setTimeout(() => document.addEventListener('click', close, true));
  refresh();
  schedule();
}

export function liveButton() {
  button = h('button', { class: 'btn live-btn', type: 'button', 'aria-label': t('live.laeuftGerade2'), onClick: toggle },
    h('span', { class: 'live-pulse', 'aria-hidden': 'true' }), icon('pulse', 16), h('span', { class: 'live-count', 'aria-hidden': 'true' }));
  paint();
  refresh();
  schedule();
  return button;
}
