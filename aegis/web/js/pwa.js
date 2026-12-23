// Ægis als App: Service Worker, Installation, Update-Hinweis, Zähler am App-Symbol, Verbindungsstatus,
// Touch-Gesten. Alles hier ist eine Ergänzung – ohne Service Worker läuft Ægis normal im Browser.
// i18n: all texts from the catalog
import { h, icon, modal, toast } from './ui.js';
import { t } from './i18n.js';

let installPrompt = null;
let updateRequested = false;
const subscribers = new Set();
const notify = () => subscribers.forEach((fn) => { try { fn(); } catch { /* egal */ } });

/** Läuft Ægis in der Mac-App? Die App spielt `window.aegisDesktop` vor jeder Seite ein. */
export const desktopApp = () => window.aegisDesktop || null;

/** Touch-Gerät ohne Maus (Handy, Tablet): Enter macht dort eine neue Zeile, Fokus öffnet keine Tastatur ungefragt. */
export const isTouch = () => window.matchMedia('(hover: none) and (pointer: coarse)').matches;
export const isStandalone = () => window.matchMedia('(display-mode: standalone)').matches || navigator.standalone === true;
export const isIOS = () => /iPhone|iPad|iPod/.test(navigator.userAgent) || (navigator.platform === 'MacIntel' && navigator.maxTouchPoints > 1);

/**
 * How can Ægis be installed on this device?
 * 'installiert' (already runs as an app), 'knopf' (the browser offers the installation), 'ios' (Safari: share menu),
 * 'https' (insecure connection – installation not possible), 'browser' (the browser's menu).
 */
export function installMode() {
  if (desktopApp() || isStandalone()) return 'installiert';
  if (installPrompt) return 'knopf';
  if (!window.isSecureContext) return 'https';
  if (isIOS()) return 'ios';
  return 'browser';
}

export function onInstallChange(fn) {
  subscribers.add(fn);
  return () => subscribers.delete(fn);
}

window.addEventListener('beforeinstallprompt', (event) => {
  event.preventDefault(); // eigener Knopf statt der Leiste des Browsers
  installPrompt = event;
  notify();
});
window.addEventListener('appinstalled', () => { installPrompt = null; notify(); });

/** Installation starten – mit Knopf des Browsers, sonst mit einer Anleitung für dieses Gerät. */
export async function install() {
  if (installPrompt) {
    const prompt = installPrompt;
    installPrompt = null;
    await prompt.prompt();
    const { outcome } = await prompt.userChoice;
    notify();
    return outcome === 'accepted';
  }
  showInstallHelp();
  return false;
}

export function installSteps(mode = installMode()) {
  if (mode === 'ios') {
    return [
      ['share', t('pwa.inSafariUntenIPad')],
      ['plus', t('pwa.zumHomeBildschirmWaehlen')],
      ['check', t('pwa.hinzufuegenGisStartetAb')],
    ];
  }
  if (mode === 'https') {
    return [
      ['lock', t('pwa.alsAppInstallierenLaesst')],
      ['settings', t('pwa.dieAdministrationRichtetDas')],
    ];
  }
  return [
    ['menu', t('pwa.imMenueDesBrowsers')],
    ['check', t('pwa.chromeEdgeUndSamsung')],
  ];
}

export function showInstallHelp() {
  const mode = installMode();
  modal({
    title: mode === 'https' ? t('pwa.installationBrauchtHTTPS') : t('pwa.gisAlsAppInstallieren'),
    body: h('ol', { class: 'install-steps' }, installSteps(mode).map(([glyph, text]) => h('li', {}, h('span', { class: 'step-icon' }, icon(glyph, 18)), h('span', {}, text)))),
    actions: [{ label: t('pwa.verstanden'), kind: 'primary' }],
  });
}

// --- Service Worker und Updates ----------------------------------------------------------------
function offerUpdate(worker) {
  if (document.querySelector('.update-bar')) return;
  const button = h('button', {
    class: 'btn primary', type: 'button',
    onClick: () => { updateRequested = true; button.disabled = true; worker.postMessage('aegis:aktualisieren'); },
  }, t('pwa.aktualisieren'));
  const bar = h('div', { class: 'update-bar', role: 'status' }, icon('spark', 17),
    h('span', {}, t('pwa.eineNeueVersionVon')), button,
    h('button', { class: 'icon-btn', type: 'button', title: t('pwa.spaeter'), onClick: () => bar.remove() }, icon('x', 15)));
  document.body.append(bar);
}

export function registerServiceWorker() {
  if (desktopApp()) {
    // Die Mac-App bringt Updates selbst mit – kein Offline-Speicher, alte Registrierungen entfernen
    navigator.serviceWorker?.getRegistrations?.().then((all) => all.forEach((r) => r.unregister())).catch(() => {});
    window.addEventListener('aegis:desktop', (event) => { if (event.detail?.message) toast(event.detail.message); });
    return;
  }
  if (!('serviceWorker' in navigator) || !window.isSecureContext) return;
  // Nur nach „Aktualisieren“ neu laden – nicht schon beim allerersten Einrichten
  navigator.serviceWorker.addEventListener('controllerchange', () => { if (updateRequested) window.location.reload(); });
  navigator.serviceWorker.register('/sw.js', { scope: '/' }).then((registration) => {
    const watch = (worker) => worker?.addEventListener('statechange', () => {
      if (worker.state === 'installed' && navigator.serviceWorker.controller) offerUpdate(worker);
    });
    if (registration.waiting && navigator.serviceWorker.controller) offerUpdate(registration.waiting);
    watch(registration.installing);
    registration.addEventListener('updatefound', () => watch(registration.installing));
    // Beim Zurückkehren in die App nach einer neuen Version schauen
    document.addEventListener('visibilitychange', () => {
      if (document.visibilityState === 'visible') registration.update().catch(() => {});
    });
  }).catch(() => { /* z. B. privates Fenster – Ægis läuft trotzdem */ });
}

/** Zahl ungelesener Benachrichtigungen am App-Symbol (Android, Windows, macOS, iOS ab 16.4). */
export function setBadge(count) {
  if (desktopApp()) { desktopApp().setBadge(count); return; } // Zähler am Dock-Symbol
  try {
    const result = count > 0 ? navigator.setAppBadge?.(count) : navigator.clearAppBadge?.();
    result?.catch?.(() => {});
  } catch { /* nicht unterstützt */ }
}

// --- Verbindung ------------------------------------------------------------------------------
let reachable = true;
let offlineText = null;
function syncConnection() {
  const offline = !navigator.onLine || !reachable;
  if (offline && offlineText) offlineText.textContent = t('pwa.offlineEsGehtWeiter'); // built before the language is loaded
  document.documentElement.classList.toggle('offline', offline);
}
export function watchConnection() {
  offlineText = h('span', {});
  const bar = h('div', { class: 'offline-bar', role: 'status', 'aria-live': 'polite' }, icon('alert', 15), offlineText);
  document.body.append(bar);
  window.addEventListener('online', syncConnection);
  window.addEventListener('offline', syncConnection);
  window.addEventListener('aegis:connection', (event) => { reachable = event.detail; syncConnection(); });
  syncConnection();
}

// --- Darstellung ------------------------------------------------------------------------------
export function syncDisplayClasses(theme) {
  const root = document.documentElement;
  root.classList.toggle('standalone', isStandalone());
  root.classList.toggle('ios', isIOS());
  root.classList.toggle('touch', isTouch());
  root.classList.toggle('light-ui', theme === 'light');
  watchShortViewport();
  syncThemeColor();
}

/** Farbe für Statusleiste/Fensterrand. Ist die Seite auf dem iPhone zu kurz (siehe unten), die Farbe der Tab-Leiste
 *  (--chart-surface, in app.css #151a2b / #f7f8fb). */
function syncThemeColor() {
  const root = document.documentElement;
  const short = root.classList.contains('ios-kurz');
  const color = root.classList.contains('light-ui') ? (short ? '#f7f8fb' : '#e9edf7') : (short ? '#151a2b' : '#060914');
  document.querySelector('meta[name="theme-color"]')?.setAttribute('content', color);
}

/**
 * Zu kurze Seite in der iPhone-App (2026-12-01, endgültig 0.62.1). Seit iOS 26 bekommt die Home-Bildschirm-App nur
 * Bildschirm minus Statusleiste als Fläche (iPhone 16 Pro: 812 von 874 Punkten; WebKit-Fehler 301994). Den Streifen
 * darunter malt iOS selbst über die Seite – in der Hintergrundfarbe der Seite, beim Start gemerkt. Ein Screenshot
 * mit 0.62.0 zeigt es: Eine bis 874 gestreckte Oberfläche (0.60.2, „ios-voll“) verschwand unten unter dem Streifen,
 * samt halben Tab-Symbolen. Darum: Die Oberfläche endet an der gemeldeten Kante, die Tab-Leiste sitzt direkt darüber
 * (ohne eigenen Home-Leisten-Abstand – die Home-Leiste liegt im Streifen), und Seitenhintergrund + theme-color haben
 * die Farbe der Tab-Leiste. So malt iOS den Streifen als Verlängerung der Tab-Leiste, wie bei nativen Apps.
 */
export function shortViewportGap({ ios, standalone, innerWidth, innerHeight, screenWidth, screenHeight }) {
  if (!ios || !standalone || !screenWidth || !screenHeight || !innerHeight) return 0;
  const portrait = innerHeight >= innerWidth;
  const full = portrait ? Math.max(screenWidth, screenHeight) : Math.min(screenWidth, screenHeight);
  const gap = Math.round(full - innerHeight);
  if (gap <= 4) return 0;      // füllt den Bildschirm: alles richtig
  if (gap > 120) return null;  // Tastatur, geteilter Bildschirm, Fenster auf dem iPad: nicht entscheidbar, Stand behalten
  return gap >= 16 ? gap : 0;
}

let shortWatched = false;
let viewport = null;
/** Für Profil → Anzeige: was die iPhone-App misst (Bildschirm, Seite) und ob sie ausgleicht. */
export const viewportReport = () => viewport;
function checkShortViewport() {
  const root = document.documentElement;
  if (root.classList.contains('keyboard')) return;
  const gap = shortViewportGap({
    ios: isIOS(), standalone: isStandalone(), innerWidth: window.innerWidth, innerHeight: window.innerHeight,
    screenWidth: window.screen?.width, screenHeight: window.screen?.height,
  });
  if (gap === null) return;
  const was = root.classList.contains('ios-kurz');
  viewport = { screen: window.innerHeight + gap, page: window.innerHeight, mode: gap > 0 ? 'streifen' : 'keiner' };
  root.classList.toggle('ios-kurz', gap > 0);
  if (was !== gap > 0) syncThemeColor();
}
function watchShortViewport() {
  checkShortViewport();
  if (shortWatched) return;
  shortWatched = true;
  const later = () => setTimeout(checkShortViewport, 250); // nach dem Drehen stehen die Maße erst etwas später fest
  window.addEventListener('resize', later);
  window.addEventListener('orientationchange', later);
}

/** Bildschirmtastatur offen? Dann blendet die App die Tab-Leiste aus, damit mehr Platz bleibt. */
export function watchKeyboard() {
  const textLike = (el) => el && (el.tagName === 'TEXTAREA' || el.isContentEditable
    || (el.tagName === 'INPUT' && !['checkbox', 'radio', 'button', 'submit', 'file', 'range', 'color'].includes(el.type)));
  let timer;
  document.addEventListener('focusin', (event) => {
    if (!isTouch() || !textLike(event.target)) return;
    clearTimeout(timer);
    document.documentElement.classList.add('keyboard');
  });
  document.addEventListener('focusout', () => {
    clearTimeout(timer);
    timer = setTimeout(() => {
      if (!textLike(document.activeElement)) document.documentElement.classList.remove('keyboard');
    }, 120);
  });
}

/** Wischen vom linken Rand öffnet das Menü, nach links wischen schließt es. */
export function watchSwipe(root) {
  let start = null;
  window.addEventListener('touchstart', (event) => {
    if (event.touches.length !== 1) { start = null; return; }
    const touch = event.touches[0];
    const open = root.classList.contains('menu-open');
    if (window.innerWidth > 820 || (!open && touch.clientX > 28)) { start = null; return; }
    start = { x: touch.clientX, y: touch.clientY, open };
  }, { passive: true });
  window.addEventListener('touchend', (event) => {
    if (!start) return;
    const touch = event.changedTouches[0];
    const dx = touch.clientX - start.x;
    const dy = Math.abs(touch.clientY - start.y);
    if (dy < 60 && !start.open && dx > 60) root.classList.add('menu-open');
    if (dy < 60 && start.open && dx < -60) root.classList.remove('menu-open');
    start = null;
  }, { passive: true });
}
