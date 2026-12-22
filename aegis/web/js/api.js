// i18n: all texts from the catalog
import { lang, t } from './i18n.js';
// Zugriff auf die Ægis-API. Die Sitzung liegt in einem HttpOnly-Cookie.

export class ApiError extends Error {
  constructor(message, status) {
    super(message);
    this.status = status;
  }
}

// Verbindungsstatus für den Offline-Hinweis (pwa.js): nur bei Änderungen melden
let online = true;
function reachable(value) {
  if (value === online) return;
  online = value;
  window.dispatchEvent(new CustomEvent('aegis:connection', { detail: value }));
}

async function parseError(response) {
  let message = t('api.fehler', { status: response.status });
  try {
    const data = await response.json();
    if (typeof data.detail === 'string') message = data.detail;
    else if (Array.isArray(data.detail)) message = t('api.bitteDieEingabenPruefen');
  } catch { /* keine JSON-Antwort */ }
  return new ApiError(message, response.status);
}

export async function api(path, { method = 'GET', body, form } = {}) {
  // The server answers error messages in the language the user sees (aegis/servertext.py)
  const options = { method, credentials: 'same-origin', headers: { 'X-Aegis-Lang': lang() } };
  if (form) options.body = form;
  else if (body !== undefined) {
    options.headers['Content-Type'] = 'application/json';
    options.body = JSON.stringify(body);
  }
  let response;
  try {
    response = await fetch(`/api${path}`, options);
  } catch {
    reachable(false);
    throw new ApiError(t('api.derServerIstNicht'), 0);
  }
  reachable(true);
  if (response.status === 401 && !path.startsWith('/auth/')) {
    window.dispatchEvent(new CustomEvent('aegis:unauthorized'));
  }
  if (!response.ok) throw await parseError(response);
  return response.json();
}

export const get = (path) => api(path);
export const post = (path, body) => api(path, { method: 'POST', body: body ?? {} });
export const put = (path, body) => api(path, { method: 'PUT', body });
export const patch = (path, body) => api(path, { method: 'PATCH', body });
export const del = (path) => api(path, { method: 'DELETE' });

/** Sendet eine Chat-Nachricht und ruft onEvent für jedes gestreamte Ereignis auf. */
export function streamMessage(conversationId, payload, onEvent, signal) {
  return streamEvents(`/api/conversations/${conversationId}/messages`, {
    method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(payload),
  }, onEvent, signal);
}

/** Schließt sich an eine laufende Antwort an: erst alles Bisherige, dann live der Rest (sonst nur {type: 'idle'}). */
export function watchMessage(conversationId, onEvent, signal) {
  return streamEvents(`/api/conversations/${conversationId}/live`, { method: 'GET' }, onEvent, signal);
}

async function streamEvents(url, init, onEvent, signal) {
  let response;
  try {
    const headers = { ...(init.headers || {}), 'X-Aegis-Lang': lang() };
    response = await fetch(url, { credentials: 'same-origin', signal, ...init, headers });
  } catch (error) {
    if (error.name === 'AbortError') throw error;
    reachable(false);
    throw new ApiError(t('api.derServerIstNicht2'), 0);
  }
  reachable(true);
  if (!response.ok) throw await parseError(response);
  const reader = response.body.getReader();
  const decoder = new TextDecoder();
  let buffer = '';
  for (;;) {
    const { value, done } = await reader.read();
    if (done) break;
    buffer += decoder.decode(value, { stream: true });
    let index;
    while ((index = buffer.indexOf('\n\n')) !== -1) {
      const block = buffer.slice(0, index);
      buffer = buffer.slice(index + 2);
      for (const line of block.split('\n')) {
        if (line.startsWith('data: ')) onEvent(JSON.parse(line.slice(6)));
      }
    }
  }
}
