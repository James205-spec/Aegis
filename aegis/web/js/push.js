// Mitteilungen aufs Handy und an den Rechner.
//
// * Browser und installierte App (iPhone ab iOS 16.4 vom Home-Bildschirm, Android, Mac, Windows): Web-Push über
//   den Service Worker – kommt auch an, wenn Ægis geschlossen ist.
// * Mac-App: Die App zeigt Mitteilungen selbst im Mitteilungszentrum von macOS (solange sie läuft).
// i18n: all texts from the catalog
import { get, post } from './api.js';
import { desktopApp, isIOS, isStandalone } from './pwa.js';
import { t } from './i18n.js';

/**
 * What is possible on this device?
 * 'ok' (web push available), 'desktop' (Mac app: own notifications), 'ios-install' (iPhone/iPad: add to the home
 * screen first), 'ios-update' (iOS older than 16.4), 'https' (only via HTTPS), 'denied' (refused in the system),
 * 'unsupported' (the browser can't do it).
 */
export function pushSupport() {
  if (desktopApp()) return 'desktop';
  if (!window.isSecureContext) return 'https';
  const capable = 'serviceWorker' in navigator && 'PushManager' in window && 'Notification' in window;
  if (isIOS() && !isStandalone()) return 'ios-install';
  if (!capable) return isIOS() ? 'ios-update' : 'unsupported';
  if (Notification.permission === 'denied') return 'denied';
  return 'ok';
}

/** Kurzer Name dieses Geräts für die Geräteliste. */
export function deviceLabel() {
  const ua = navigator.userAgent;
  const browser = /Edg\//.test(ua) ? 'Edge' : /Firefox\//.test(ua) ? 'Firefox' : /Chrome\//.test(ua) ? 'Chrome' : 'Safari';
  if (/iPhone/.test(ua)) return 'iPhone';
  if (/iPad/.test(ua) || (navigator.platform === 'MacIntel' && navigator.maxTouchPoints > 1)) return 'iPad';
  if (/Android/.test(ua)) return t('push.android', { browser });
  if (/Macintosh/.test(ua)) return t('push.mac', { browser });
  if (/Windows/.test(ua)) return t('push.windows', { browser });
  return `${/Linux/.test(ua) ? 'Linux' : t('push.geraet')} (${browser})`;
}

function keyBytes(base64url) {
  const text = base64url.replace(/-/g, '+').replace(/_/g, '/');
  const raw = atob(text + '='.repeat((4 - (text.length % 4)) % 4));
  return Uint8Array.from(raw, (c) => c.charCodeAt(0));
}

async function registration() {
  const existing = await navigator.serviceWorker.getRegistration('/');
  return existing || navigator.serviceWorker.register('/sw.js', { scope: '/' });
}

/** Das Abo dieses Geräts, falls Mitteilungen hier eingeschaltet sind. */
export async function currentSubscription() {
  if (pushSupport() !== 'ok') return null;
  try {
    const reg = await navigator.serviceWorker.getRegistration('/');
    return (await reg?.pushManager.getSubscription()) || null;
  } catch {
    return null;
  }
}

/** Mitteilungen auf diesem Gerät einschalten. Muss direkt aus einem Tipp/Klick heraus aufgerufen werden (iOS). */
export async function enablePush(publicKey) {
  if (desktopApp()) {
    desktopApp().requestNotifications?.();
    return true;
  }
  const support = pushSupport();
  if (support !== 'ok') throw new Error(supportText(support));
  // Die Berechtigung zuerst – Safari verlangt, dass sie unmittelbar auf den Tipp folgt
  const permission = await Notification.requestPermission();
  if (permission !== 'granted') throw new Error(t('push.mitteilungenWurdenNichtErlaubt'));
  const reg = await registration();
  await navigator.serviceWorker.ready;
  const key = publicKey || (await get('/push')).public_key;
  let subscription = await reg.pushManager.getSubscription();
  // Abo mit altem Serverschlüssel (z. B. nach Umzug auf einen anderen Server) ersetzen
  if (subscription && subscription.options?.applicationServerKey) {
    const current = new Uint8Array(subscription.options.applicationServerKey);
    const wanted = keyBytes(key);
    if (current.length !== wanted.length || current.some((byte, i) => byte !== wanted[i])) {
      await subscription.unsubscribe();
      subscription = null;
    }
  }
  subscription = subscription || await reg.pushManager.subscribe({ userVisibleOnly: true, applicationServerKey: keyBytes(key) });
  await post('/push/subscribe', { subscription: subscription.toJSON(), label: deviceLabel() });
  return true;
}

export async function disablePush() {
  const subscription = await currentSubscription();
  if (!subscription) return;
  try { await post('/push/unsubscribe', { endpoint: subscription.endpoint }); } catch { /* Server nicht erreichbar */ }
  await subscription.unsubscribe();
}

export function supportText(support = pushSupport()) {
  return {
    desktop: t('push.dieMacAppZeigt'),
    https: t('push.mitteilungenGibtEsNur'),
    'ios-install': t('push.aufDemIPhoneUnd'),
    'ios-update': t('push.fuerMitteilungenBrauchtDas'),
    denied: t('push.mitteilungenSindFuerGis'),
    unsupported: t('push.dieserBrowserKannKeine'),
    ok: '',
  }[support];
}

/** Nachrichten des Service Workers: Mitteilung angetippt → Seite öffnen; neue Mitteilung → Glocke auffrischen. */
export function watchPushMessages(onPush) {
  navigator.serviceWorker?.addEventListener?.('message', (event) => {
    const data = event.data || {};
    if (data.type === 'aegis:navigate' && typeof data.url === 'string' && data.url.startsWith('/')) {
      const hash = data.url.includes('#') ? data.url.slice(data.url.indexOf('#')) : '#/chat';
      if (window.location.hash !== hash) window.location.hash = hash;
    }
    if (data.type === 'aegis:push') onPush?.();
  });
}

/** Mitteilung, wenn Ægis im Hintergrund fertig wird (z. B. lange Antwort, während ein anderer Tab offen ist). */
export async function localNotice(title, body, url) {
  if (document.visibilityState === 'visible') return;
  if (desktopApp()) { desktopApp().notify?.({ title, body, url }); return; }
  if (pushSupport() !== 'ok' || Notification.permission !== 'granted') return;
  try {
    const reg = await navigator.serviceWorker.getRegistration('/');
    await reg?.showNotification(title, { body, icon: '/static/img/icons/icon-192.png', badge: '/static/img/icons/badge-96.png', data: { url }, tag: 'aegis-antwort' });
  } catch { /* egal */ }
}
