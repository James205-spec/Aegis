// Ægis als App – Service Worker. Der Server setzt Version und Dateiliste ein (siehe app.py: /sw.js).
//
// * Die App-Hülle (Seite, Skripte, Stile, Symbole) liegt auf dem Gerät: Ægis startet sofort,
//   auch bei schlechtem Netz, und zeigt ohne Verbindung einen Offline-Hinweis statt einer Fehlerseite.
// * Firmendaten – alles unter /api/ – werden nie auf dem Gerät gespeichert, sondern immer frisch geladen.
// * „Teilen“ aus anderen Apps: Text und Dateien landen im Eingabefeld eines neuen Chats.
const VERSION = '__AEGIS_VERSION__';
const PRECACHE = __AEGIS_PRECACHE__;
const SHELL = `aegis-shell-${VERSION}`;
const SHARE = 'aegis-geteilt';

self.addEventListener('install', (event) => {
  event.waitUntil(caches.open(SHELL).then((cache) => cache.addAll(PRECACHE.map((url) => new Request(url, { cache: 'reload' })))));
});

self.addEventListener('activate', (event) => {
  event.waitUntil((async () => {
    for (const key of await caches.keys()) {
      if (key.startsWith('aegis-shell-') && key !== SHELL) await caches.delete(key);
    }
    await self.clients.claim();
  })());
});

// Eine neue Version wartet, bis die App zustimmt („Neue Version – Aktualisieren“).
self.addEventListener('message', (event) => {
  if (event.data === 'aegis:aktualisieren') self.skipWaiting();
  if (event.data === 'aegis:version') event.source?.postMessage({ type: 'aegis:version', version: VERSION });
});

self.addEventListener('fetch', (event) => {
  const { request } = event;
  const url = new URL(request.url);
  if (url.origin !== self.location.origin) return;
  if (request.method === 'POST' && url.pathname === '/teilen') {
    event.respondWith(receiveShare(request));
    return;
  }
  if (request.method !== 'GET' || url.pathname.startsWith('/api/')) return; // immer übers Netz
  if (request.mode === 'navigate' && url.pathname === '/') event.respondWith(shell(request));
  else if (url.pathname.startsWith('/static/') || url.pathname === '/manifest.webmanifest') event.respondWith(asset(request));
});

/** Die App-Hülle kommt sofort vom Gerät; ohne Speicher (z. B. direkt nach dem Löschen) übers Netz. */
async function shell(request) {
  const cached = await caches.match('/', { cacheName: SHELL });
  if (cached) return cached;
  try {
    return await fetch(request);
  } catch {
    return offlinePage();
  }
}

async function asset(request) {
  const cache = await caches.open(SHELL);
  const cached = await cache.match(request, { ignoreSearch: true });
  if (cached) return cached;
  const response = await fetch(request);
  if (response.ok) cache.put(request, response.clone());
  return response;
}

function offlinePage() {
  const html = `<!doctype html><html lang="de"><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>Ægis – offline</title><style>body{margin:0;min-height:100vh;display:grid;place-items:center;background:#060914;color:#f1f3f9;
font:16px/1.5 -apple-system,BlinkMacSystemFont,"Segoe UI",Roboto,sans-serif;text-align:center;padding:24px}p{color:#b9c0d3}</style>
<main><h1>Keine Verbindung</h1><p>Ægis ist gerade nicht erreichbar. Bitte prüfen Sie das Netz und laden Sie die Seite neu.</p></main></html>`;
  return new Response(html, { status: 503, headers: { 'Content-Type': 'text/html; charset=utf-8' } });
}

/** Geteilte Inhalte kurz ablegen; die App holt sie im neuen Chat ab und löscht sie sofort. */
async function receiveShare(request) {
  try {
    const form = await request.formData();
    const cache = await caches.open(SHARE);
    for (const key of await cache.keys()) await cache.delete(key);
    const files = form.getAll('dateien').filter((file) => file instanceof File && file.size > 0).slice(0, 10);
    const meta = {
      title: String(form.get('title') || ''), text: String(form.get('text') || ''), url: String(form.get('url') || ''),
      files: files.map((file, index) => ({ key: `/geteilt/datei-${index}`, name: file.name || `Datei ${index + 1}`, type: file.type })),
    };
    await Promise.all(files.map((file, index) => cache.put(meta.files[index].key, new Response(file, {
      headers: { 'Content-Type': file.type || 'application/octet-stream' },
    }))));
    await cache.put('/geteilt/inhalt', new Response(JSON.stringify(meta), { headers: { 'Content-Type': 'application/json' } }));
    return Response.redirect('/#/chat?geteilt=1', 303);
  } catch {
    return Response.redirect('/#/chat', 303);
  }
}

// --- Mitteilungen (Web-Push) ----------------------------------------------------------------
// Der Server schickt Ende-zu-Ende-verschlüsselt: { title, body, url, tag, badge, urgent }.
self.addEventListener('push', (event) => {
  let data = {};
  try { data = event.data ? event.data.json() : {}; } catch { data = { body: event.data?.text() || '' }; }
  const url = sameOriginPath(data.url);
  event.waitUntil((async () => {
    if (typeof data.badge === 'number' && self.navigator.setAppBadge) {
      try { await (data.badge > 0 ? self.navigator.setAppBadge(data.badge) : self.navigator.clearAppBadge()); } catch { /* egal */ }
    }
    // Ist Ægis gerade offen und sichtbar, aktualisiert sich die Glocke selbst – trotzdem zeigen (iOS verlangt es)
    const open = await self.clients.matchAll({ type: 'window', includeUncontrolled: true });
    open.forEach((client) => client.postMessage({ type: 'aegis:push', url }));
    await self.registration.showNotification(String(data.title || 'Ægis'), {
      body: String(data.body || 'Es gibt etwas Neues für Sie.'),
      icon: '/static/img/icons/icon-192.png',
      badge: '/static/img/icons/badge-96.png',
      tag: String(data.tag || 'aegis'),
      data: { url },
      requireInteraction: Boolean(data.urgent),
      lang: 'de',
    });
  })());
});

self.addEventListener('notificationclick', (event) => {
  event.notification.close();
  const url = sameOriginPath(event.notification.data?.url);
  event.waitUntil((async () => {
    const all = await self.clients.matchAll({ type: 'window', includeUncontrolled: true });
    const client = all.find((c) => new URL(c.url).origin === self.location.origin);
    if (client) {
      await client.focus();
      client.postMessage({ type: 'aegis:navigate', url });
      return;
    }
    await self.clients.openWindow(url);
  })());
});

// Der Browser hat das Abo erneuert (z. B. nach einem Update): beim Server neu anmelden
self.addEventListener('pushsubscriptionchange', (event) => {
  event.waitUntil((async () => {
    const old = event.oldSubscription;
    const key = old?.options?.applicationServerKey;
    const fresh = event.newSubscription || (key ? await self.registration.pushManager.subscribe({ userVisibleOnly: true, applicationServerKey: key }) : null);
    if (!fresh) return;
    await fetch('/api/push/subscribe', {
      method: 'POST', credentials: 'same-origin', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ subscription: fresh.toJSON(), label: 'Gerät (erneuert)' }),
    });
    if (old?.endpoint) {
      await fetch('/api/push/unsubscribe', {
        method: 'POST', credentials: 'same-origin', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ endpoint: old.endpoint }),
      });
    }
  })().catch(() => {}));
});

/** Nur Pfade dieser Ægis-Instanz öffnen – nie eine fremde Adresse aus einer Mitteilung. */
function sameOriginPath(value) {
  try {
    const url = new URL(String(value || '/#/chat'), self.location.origin);
    return url.origin === self.location.origin ? url.pathname + url.search + url.hash : '/#/chat';
  } catch {
    return '/#/chat';
  }
}
