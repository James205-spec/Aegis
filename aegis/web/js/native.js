// Ægis fühlt sich an wie eine App, nicht wie eine Website (2026-12-01). Verbindliche Regeln: docs/ui-guidelines.md.
//
// * Seiten im Speicher: Wer zu einem schon besuchten Bereich zurückkehrt, sieht ihn sofort so, wie er ihn verlassen hat
//   (samt Scrollstelle). Ægis baut die Seite unsichtbar frisch auf und tauscht sie aus, sobald die Daten vom Pi da
//   sind – kein Warten auf eine leere Fläche. Nur im Arbeitsspeicher; Abmelden oder Schließen löscht alles.
// * Platzhalter (Skeleton) statt leerer Fläche beim ersten Besuch.
// * Handy: Kopfleiste mit Titel beim Scrollen (große Titel wie in iOS), vom linken Rand zurückwischen (die vorige
//   Seite liegt sichtbar darunter), Ziehen zum Aktualisieren, lange drücken für Aktionen.
// i18n: all texts from the catalog
import { h, icon, zoomK } from './ui.js';
import { isIOS, isStandalone } from './pwa.js';
import { t } from './i18n.js';

export const isPhone = () => window.matchMedia('(max-width: 820px)').matches;
const calm = () => window.matchMedia('(prefers-reduced-motion: reduce)').matches;
const overlayOpen = () => Boolean(document.querySelector('.overlay, .palette-overlay, .term-window.open'));

// --- Seiten im Speicher ---------------------------------------------------------------------------------------------
const MAX_PAGES = 8;
const MAX_AGE = 20 * 60 * 1000;  // älter: lieber frisch laden als veraltete Zahlen zeigen
const pages = new Map();         // Adresse → { node, scroll: [[element, top]], at }

/** Gescrollte Stellen in einer Seite merken (gehen beim Aushängen aus dem DOM verloren). */
function scrollState(node) {
  const out = [];
  if (node.scrollTop) out.push([node, node.scrollTop]);
  const walker = document.createTreeWalker(node, NodeFilter.SHOW_ELEMENT);
  for (let el = walker.nextNode(), n = 0; el && n < 4000; el = walker.nextNode(), n += 1) {
    if (el.scrollTop) out.push([el, el.scrollTop]);
  }
  return out;
}
const restoreScroll = (state) => state.forEach(([el, top]) => { el.scrollTop = top; });

/** Verlassene Seite merken (vor dem Aushängen aufrufen, solange sie noch im DOM steht). */
export function keepPage(hash, node) {
  if (!hash || !node?.firstElementChild || node.classList.contains('is-rendering') || node.querySelector(':scope > .skeleton-page')) return;
  const scroll = scrollState(node);
  node.removeAttribute('id');
  pages.delete(hash);
  pages.set(hash, { node, scroll, at: Date.now() });
  while (pages.size > MAX_PAGES) pages.delete(pages.keys().next().value);
}

export function keptPage(hash) {
  const kept = pages.get(hash);
  if (kept && Date.now() - kept.at > MAX_AGE) { pages.delete(hash); return null; }
  return kept || null;
}

/** Seiten im Speicher auf Handy und Tablet – dort hängt alles am Pi. Mac und PC rechnen selbst und antworten sofort. */
export const pageMemory = () => isPhone() || document.documentElement.classList.contains('touch');

/** Abmelden, Sitzung abgelaufen: nichts von der Firma bleibt im Speicher. */
export function forgetPages() {
  pages.forEach((kept) => kept.node.remove());
  pages.clear();
  document.querySelectorAll('.main-snapshot').forEach((el) => el.remove());
}

/** Gemerkte Seite als ruhendes Bild genau über einen Bereich legen. */
function placeOver(node, box, z) {
  const k = zoomK();
  const r = box.getBoundingClientRect();
  node.classList.add('main-snapshot');
  node.inert = true;
  node.setAttribute('aria-hidden', 'true');
  Object.assign(node.style, {
    position: 'fixed', left: `${r.left / k}px`, top: `${r.top / k}px`, width: `${r.width / k}px`, height: `${r.height / k}px`,
    zIndex: String(z), transform: '', transition: '',
  });
}
function release(node) {
  node.remove();
  node.classList.remove('main-snapshot', 'back-peek');
  node.inert = false;
  node.removeAttribute('aria-hidden');
  node.removeAttribute('style');
}

/**
 * Zeigt die gemerkte Seite sofort, während `main` unsichtbar frisch aufgebaut wird. Liefert reveal(): tauscht aus
 * (spätestens nach 6 Sekunden von selbst, damit nie etwas hängen bleibt).
 */
export function coverWith(main, kept) {
  document.querySelectorAll('.main-snapshot').forEach((el) => { if (el !== kept.node) el.remove(); });
  placeOver(kept.node, main, 15);
  kept.node.classList.remove('back-peek');
  if (kept.node.parentElement !== main.parentElement) main.parentElement.append(kept.node);
  restoreScroll(kept.scroll);
  main.classList.add('is-rendering');
  const top = kept.scroll.find(([el]) => el === kept.node)?.[1] || 0;
  let done = false;
  const reveal = () => {
    if (done) return;
    done = true;
    clearTimeout(timer);
    release(kept.node);
    main.classList.remove('is-rendering');
    main.classList.add('no-enter');  // gleicher Inhalt: kein Einblenden, kein Flackern
    // Einblend-Bewegungen der frisch aufgebauten Seite sofort beenden (Dauer-Animationen wie Lade-Kreisel laufen weiter)
    main.getAnimations?.({ subtree: true }).forEach((anim) => {
      try { if (anim.effect?.getComputedTiming().iterations !== Infinity) anim.finish(); } catch { /* egal */ }
    });
    if (top) main.scrollTop = top;
  };
  const timer = setTimeout(reveal, 6000);
  return reveal;
}

// --- Platzhalter beim ersten Besuch -------------------------------------------------------------------------------
/** Ist `main` nach kurzer Zeit noch leer (Daten unterwegs), steht dort ein Platzhalter statt einer leeren Fläche. */
export function skeletonLater(main, delay = 120) {
  const timer = setTimeout(() => {
    if (!main.isConnected || main.firstChild) return;
    main.append(h('div', { class: 'page skeleton-page', 'aria-busy': 'true', 'aria-label': t('native.wirdGeladen') },
      h('div', { class: 'sk sk-title' }), h('div', { class: 'sk sk-line' }), h('div', { class: 'sk sk-card' }),
      h('div', { class: 'sk sk-card short' }), h('div', { class: 'sk sk-card' })));
  }, delay);
  return () => clearTimeout(timer);
}

// --- Art des Seitenwechsels -----------------------------------------------------------------------------------------
const parts = (hash) => (hash || '').replace(/^#\/?/, '').split('?')[0].split('/').filter(Boolean);

/** 'push' (deeper into the same area), 'pop' (back), otherwise 'tab' (another area: no movement, as in apps). */
export function navKind(from, to, sectionOf) {
  const a = parts(from);
  const b = parts(to);
  if (!a.length || sectionOf(a[0]) !== sectionOf(b[0] || 'start')) return 'tab';
  if (b.length > a.length) return 'push';
  if (b.length < a.length) return 'pop';
  return 'tab';
}

/** Wohin „zurück“ führt: der Zurück-Link der Seite, sonst eine Ebene höher (nicht im Chat – dort gibt es keine). */
export function backTarget(main, hash) {
  const link = main?.querySelector('.back[href], .back-link[href]');
  if (link) return link.getAttribute('href');
  const p = parts(hash);
  if (p.length > 1 && p[0] !== 'chat') return `#/${p.slice(0, -1).map(encodeURIComponent).join('/')}`;
  return null;
}

// --- Kopfleiste mit Titel (große Titel wie in iOS) -------------------------------------------------------------------
/** Erscheint oben, sobald der große Seitentitel aus dem Bild gescrollt ist; mit Zurück-Pfeil auf Unterseiten. */
export function appBar(onBack) {
  const title = h('strong', { class: 'appbar-title' });
  // The bar is built before the text catalog has arrived, so attach() fills in the label (also after a language change).
  const backLabel = h('span');
  const back = h('button', { class: 'appbar-back', type: 'button', hidden: true, onClick: () => onBack() }, icon('chevron', 22), backLabel);
  const bar = h('header', { class: 'appbar', 'aria-hidden': 'true' }, back, title);
  let main = null;
  let heading = null;
  const sync = () => {
    if (!main) return;
    if (!heading?.isConnected) heading = main.querySelector('.page-head h1, .page > h1, .page header h1');
    const text = heading?.textContent?.trim() || '';
    if (title.textContent !== text) title.textContent = text;
    const k = zoomK();
    const show = Boolean(text) && heading.getBoundingClientRect().bottom / k < main.getBoundingClientRect().top / k + 6;
    bar.classList.toggle('show', show);
    bar.setAttribute('aria-hidden', show ? 'false' : 'true');
  };
  const onScroll = () => requestAnimationFrame(sync);
  return {
    el: bar,
    /** Nach jedem Seitenwechsel: neue Seite beobachten. */
    attach(nextMain, backHref) {
      main?.removeEventListener('scroll', onScroll);
      main = nextMain;
      heading = null;
      back.hidden = !backHref;
      backLabel.textContent = t('native.zurueck');
      back.setAttribute('aria-label', backLabel.textContent);
      main.addEventListener('scroll', onScroll, { passive: true });
      sync();
    },
    sync,
  };
}

// --- Vom linken Rand zurückwischen --------------------------------------------------------------------------------
/**
 * Wie in iOS: Daumen am linken Rand, nach rechts ziehen – die Seite folgt dem Finger, darunter liegt die vorige Seite
 * (wenn sie im Speicher ist). Loslassen nach einem Drittel oder mit Schwung führt zurück.
 * Safari im Browser hat dafür eine eigene Geste – dort bleibt es bei der des Browsers.
 */
export function watchBackSwipe({ main, target, go, menuOpen }) {
  if (isIOS() && !isStandalone()) return;
  let s = null;
  window.addEventListener('touchstart', (event) => {
    s = null;
    if (event.touches.length !== 1 || !isPhone() || menuOpen() || overlayOpen()) return;
    const touch = event.touches[0];
    if (touch.clientX > 24) return;
    const href = target();
    if (!href) return;
    s = { x: touch.clientX, y: touch.clientY, t: performance.now(), href, dx: 0, active: false, peek: null };
  }, { passive: true });
  window.addEventListener('touchmove', (event) => {
    if (!s) return;
    const touch = event.touches[0];
    const dx = touch.clientX - s.x;
    const dy = touch.clientY - s.y;
    if (!s.active) {
      if (Math.abs(dy) > 12 && Math.abs(dy) > dx) { s = null; return; }  // senkrecht: normales Scrollen
      if (dx < 10) return;
      s.active = true;
      const el = main();
      const kept = keptPage(s.href);
      if (kept && el) {
        s.peek = kept.node;
        placeOver(kept.node, el, 14);
        kept.node.classList.add('back-peek');
        el.parentElement.append(kept.node);
        restoreScroll(kept.scroll);
      }
      el?.classList.add('swiping');
    }
    event.preventDefault();
    s.dx = Math.max(0, dx);
    const el = main();
    if (el) el.style.transform = `translateX(${s.dx}px)`;
    if (s.peek) s.peek.style.transform = `translateX(${-30 + (s.dx / window.innerWidth) * 30}%)`;
  }, { passive: false });
  const end = () => {
    if (!s?.active) { s = null; return; }
    const { dx, t: startedAt, href, peek } = s;
    s = null;
    const el = main();
    const width = el?.getBoundingClientRect().width / zoomK() || window.innerWidth;
    const go_ = dx > width / 3 || (dx > 40 && dx / (performance.now() - startedAt) > 0.45);
    if (!el) return;
    el.style.transition = 'transform .2s cubic-bezier(.2, .8, .2, 1)';
    if (peek) peek.style.transition = 'transform .2s cubic-bezier(.2, .8, .2, 1)';
    el.style.transform = go_ ? `translateX(${width}px)` : '';
    if (peek) peek.style.transform = go_ ? 'translateX(0)' : 'translateX(-30%)';
    setTimeout(() => {
      el.classList.remove('swiping');
      if (go_) go(href, { swiped: true });
      else { el.style.transition = ''; if (peek) release(peek); }
    }, 200);
  };
  window.addEventListener('touchend', end);
  window.addEventListener('touchcancel', end);
}

// --- Ziehen zum Aktualisieren -------------------------------------------------------------------------------------
/** Ganz oben nach unten ziehen lädt die Seite frisch (wie in Instagram und Mail). */
export function watchPullToRefresh({ main, refresh, menuOpen }) {
  const spinner = h('div', { class: 'ptr', 'aria-hidden': 'true' }, icon('refresh', 20));
  document.body.append(spinner);
  let s = null;
  let busy = false;
  const blocked = (target, box) => {
    if (target.closest?.('input, textarea, select, canvas, [contenteditable], [data-no-pull], .tabbar, .appbar, .sidebar')) return true;
    for (let el = target; el && el !== box.parentElement; el = el.parentElement) {
      if (el.scrollTop > 0) return true;  // irgendetwas darüber ist gescrollt: normales Scrollen
    }
    return false;
  };
  window.addEventListener('touchstart', (event) => {
    s = null;
    const box = main();
    if (busy || event.touches.length !== 1 || !isPhone() || !box || !box.contains(event.target) || menuOpen() || overlayOpen()
      || document.documentElement.classList.contains('keyboard') || blocked(event.target, box)) return;
    if (event.touches[0].clientX < 24) return;  // Rand gehört dem Zurückwischen
    s = { y: event.touches[0].clientY, x: event.touches[0].clientX, pull: 0, active: false };
  }, { passive: true });
  window.addEventListener('touchmove', (event) => {
    if (!s) return;
    const dy = event.touches[0].clientY - s.y;
    const dx = event.touches[0].clientX - s.x;
    if (!s.active) {
      if (dy < 0 || Math.abs(dx) > Math.abs(dy)) { s = null; return; }
      if (dy < 8) return;
      s.active = true;
      spinner.classList.add('pulling');
    }
    event.preventDefault();
    s.pull = Math.min(120, dy * 0.5);
    spinner.style.transform = `translate(-50%, ${s.pull}px) rotate(${s.pull * 3}deg)`;
    spinner.style.opacity = String(Math.min(1, s.pull / 60));
    spinner.classList.toggle('ready', s.pull >= 64);
  }, { passive: false });
  const end = async () => {
    if (!s?.active) { s = null; return; }
    const ready = s.pull >= 64;
    s = null;
    spinner.classList.remove('pulling', 'ready');
    if (!ready) { spinner.removeAttribute('style'); return; }
    busy = true;
    spinner.classList.add('spinning');
    spinner.style.transform = 'translate(-50%, 70px)';
    spinner.style.opacity = '1';
    const started = Date.now();
    try { await refresh(); } finally {
      setTimeout(() => { busy = false; spinner.classList.remove('spinning'); spinner.removeAttribute('style'); }, Math.max(0, 450 - (Date.now() - started)));
    }
  };
  window.addEventListener('touchend', end);
  window.addEventListener('touchcancel', end);
}

// --- Lange drücken ------------------------------------------------------------------------------------------------
/** Lange auf ein Element drücken (Handy): fn() statt Klick, z. B. ein Aktionsblatt mit Umbenennen/Löschen. */
export function onLongPress(el, fn, delay = 480) {
  let timer = 0;
  let start = null;
  let fired = false;
  el.addEventListener('touchstart', (event) => {
    if (event.touches.length !== 1) return;
    fired = false;
    start = { x: event.touches[0].clientX, y: event.touches[0].clientY };
    timer = setTimeout(() => { fired = true; el.classList.remove('pressing'); navigator.vibrate?.(8); fn(event); }, delay);
    el.classList.add('pressing');
  }, { passive: true });
  el.addEventListener('touchmove', (event) => {
    if (!start) return;
    const touch = event.touches[0];
    if (Math.hypot(touch.clientX - start.x, touch.clientY - start.y) > 10) { clearTimeout(timer); el.classList.remove('pressing'); }
  }, { passive: true });
  const stop = () => { clearTimeout(timer); start = null; el.classList.remove('pressing'); };
  // Loslassen nach dem langen Drücken: keine Maus-Ereignisse hinterher (sonst schlösse ein Tipp das Aktionsblatt gleich)
  el.addEventListener('touchend', (event) => { if (fired && event.cancelable) event.preventDefault(); stop(); }, { passive: false });
  el.addEventListener('touchcancel', stop);
  // Nach dem langen Drücken keinen Klick mehr auslösen, und kein Kontextmenü des Systems
  el.addEventListener('click', (event) => { if (fired) { event.preventDefault(); event.stopPropagation(); fired = false; } }, true);
  el.addEventListener('contextmenu', (event) => { if (window.matchMedia('(hover: none)').matches) event.preventDefault(); });
}

// --- Zeile zur Seite wischen → Aktionen (wie in WhatsApp und Mail) -------------------------------------------------
let openSwipe = null;  // höchstens eine Zeile steht offen
const closeOpenSwipe = () => { openSwipe?.(); openSwipe = null; };
document.addEventListener('touchstart', (event) => {
  if (openSwipe && !event.target.closest?.('.swipe-row.open')) closeOpenSwipe();
}, { passive: true, capture: true });

/**
 * Handy: Zeile nach links wischen legt Knöpfe frei (z. B. Umbenennen, Löschen). Antippen der offenen Zeile
 * schließt sie wieder, statt sie zu öffnen. Am Rechner bleibt die Zeile, wie sie ist. Gibt das Element zurück, das in
 * die Liste gehört. actions: [{ label, icon, danger?, run }]
 */
export function swipeActions(row, actions) {
  if (!isPhone() || !window.matchMedia('(hover: none) and (pointer: coarse)').matches) return row;
  const buttons = actions.map((action) => h('button', {
    class: `swipe-btn ${action.danger ? 'danger' : ''}`, type: 'button', tabindex: '-1',
    onClick: async (event) => { event.preventDefault(); event.stopPropagation(); closeOpenSwipe(); await action.run(); },
  }, icon(action.icon, 18), h('span', {}, action.label)));
  const wrap = h('div', { class: 'swipe-row' }, h('div', { class: 'swipe-actions', 'aria-hidden': 'true' }, buttons), row);
  const width = () => buttons.length * 76;
  let s = null;
  let shown = 0;  // 0 = zu, sonst -Breite
  const set = (x, animate) => {
    row.style.transition = animate ? 'transform .22s cubic-bezier(.2, .9, .25, 1)' : 'none';
    row.style.transform = x ? `translateX(${x}px)` : '';
  };
  const close = () => { shown = 0; set(0, true); wrap.classList.remove('open'); };
  row.addEventListener('touchstart', (event) => {
    if (event.touches.length !== 1) { s = null; return; }
    const touch = event.touches[0];
    if (touch.clientX < 24) { s = null; return; }  // Rand gehört dem Zurückwischen
    s = { x: touch.clientX, y: touch.clientY, active: false, dx: 0 };
  }, { passive: true });
  row.addEventListener('touchmove', (event) => {
    if (!s) return;
    const touch = event.touches[0];
    const dx = touch.clientX - s.x;
    const dy = touch.clientY - s.y;
    if (!s.active) {
      if (Math.abs(dy) > 10 && Math.abs(dy) > Math.abs(dx)) { s = null; return; }  // senkrecht: Liste scrollt
      if (Math.abs(dx) < 10) return;
      if (!shown && dx > 0) { s = null; return; }
      s.active = true;
      if (openSwipe && openSwipe !== close) closeOpenSwipe();
    }
    if (event.cancelable) event.preventDefault();
    s.dx = dx;
    const x = Math.min(0, Math.max(-width() - 40, shown + dx));
    set(x, false);
  }, { passive: false });
  const end = () => {
    if (!s?.active) { s = null; return; }
    const x = shown + s.dx;
    s = null;
    if (x < -width() / 2) {
      shown = -width(); set(shown, true); wrap.classList.add('open'); openSwipe = close;
    } else { close(); if (openSwipe === close) openSwipe = null; }
  };
  row.addEventListener('touchend', end);
  row.addEventListener('touchcancel', end);
  // Offene Zeile antippen: nur zuklappen, nicht öffnen
  row.addEventListener('click', (event) => {
    if (!shown) return;
    event.preventDefault(); event.stopPropagation(); close(); if (openSwipe === close) openSwipe = null;
  }, true);
  return wrap;
}

// --- Tastatur beim Scrollen weg (wie in WhatsApp) -----------------------------------------------------------------
/**
 * Wer mit offener Tastatur durch die Seite zieht, will lesen, nicht tippen: Die Tastatur geht weg, der Text bleibt.
 * Ziehen im Eingabefeld selbst (langer Text) lässt sie offen.
 */
export function dismissKeyboardOnDrag() {
  let s = null;
  window.addEventListener('touchstart', (event) => {
    s = null;
    const active = document.activeElement;
    if (!isPhone() || event.touches.length !== 1 || !active?.matches?.('input, textarea, [contenteditable="true"]')) return;
    if (active.contains(event.target) || event.target.closest?.('.composer, select')) return;
    s = { y: event.touches[0].clientY, el: active };
  }, { passive: true });
  window.addEventListener('touchmove', (event) => {
    if (!s) return;
    if (Math.abs(event.touches[0].clientY - s.y) > 28) { s.el.blur(); s = null; }
  }, { passive: true });
}

// --- Kein Zoomen der Oberfläche in der App ------------------------------------------------------------------------
/** Als App vom Home-Bildschirm: Zwei-Finger-Zoom und Doppeltippen vergrößern nicht die Bedienelemente. */
export function lockZoom() {
  if (!isStandalone()) return;
  for (const name of ['gesturestart', 'gesturechange']) document.addEventListener(name, (event) => event.preventDefault(), { passive: false });
}

export { calm as reducedMotion };
