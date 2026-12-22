// Livebilder der Verkehrskameras (aegis/verkehrskameras.py) für Kamerawand und Startseiten-Widget „Lieblingskameras“.
// Bilder holt immer Ægis ab (…/bild) – die Seite lädt nichts von fremden Servern. Gezeigt wird ein Bild nur, solange
// die Kachel sichtbar ist; höchstens drei Bilder laden gleichzeitig, damit ein langsamer Pi nicht zugeschüttet wird.
// i18n: all texts from the catalog
import { h, icon } from './ui.js';
import { locale, t } from './i18n.js';

const PARALLEL = 3;
let running = 0;
const waiting = [];

function slot(job) {
  return new Promise((resolve) => {
    const start = async () => {
      running += 1;
      try { resolve(await job()); } finally {
        running -= 1;
        waiting.shift()?.();
      }
    };
    if (running < PARALLEL) start(); else waiting.push(start);
  });
}

/** Kachel mit Livebild: base = …/kamera/<id> oder …/merkliste/<id>; every = Sekunden bis zum nächsten Bild. */
export function liveTile(base, { every = 30, caption = null, onOpen = null, badge = null, className = '' } = {}) {
  const img = h('img', { class: 'vk-tile-img', alt: '', draggable: 'false' });
  const wait = h('div', { class: 'vk-tile-wait' }, h('span', { class: 'vk-spin' }));
  const frame = h('div', { class: 'vk-tile-frame' }, img, wait, badge);
  const stamp = h('small', { class: 'vk-tile-stamp' });
  const tile = h(onOpen ? 'button' : 'div', { class: `vk-tile ${className}`, type: onOpen ? 'button' : undefined, onClick: onOpen || undefined },
    frame, caption ? h('div', { class: 'vk-tile-cap' }, caption, stamp) : stamp);
  let url = '';
  let loaded = 0;
  let visible = false;
  let timer = 0;

  async function load() {
    if (!tile.isConnected) return stop();
    if (!visible || document.visibilityState !== 'visible') return;
    if (Date.now() - loaded < every * 900) return;
    loaded = Date.now();
    try {
      const response = await slot(() => fetch(`${base}/bild?t=${Date.now()}`, { credentials: 'same-origin' }));
      if (!response.ok) throw new Error((await response.json().catch(() => ({}))).detail || t('camera.fehler', { status: response.status }));
      const blob = await response.blob();
      if (!tile.isConnected) return stop();
      if (url) URL.revokeObjectURL(url);
      url = URL.createObjectURL(blob);
      img.src = url;
      wait.remove();
      tile.classList.remove('bad');
      stamp.textContent = new Date().toLocaleTimeString(locale(), { hour: '2-digit', minute: '2-digit', second: '2-digit' });
    } catch (error) {
      tile.classList.add('bad');
      frame.querySelector('.vk-tile-err')?.remove();
      wait.remove();
      frame.append(h('div', { class: 'vk-tile-err', title: error.message }, icon('alert', 18), h('small', {}, t('camera.geradeKeinBild'))));
    }
  }

  function stop() {
    clearInterval(timer);
    observer.disconnect();
    if (url) URL.revokeObjectURL(url);
    url = '';
  }

  const observer = new IntersectionObserver((entries) => {
    visible = entries.some((e) => e.isIntersecting);
    if (visible) load();
  }, { rootMargin: '120px' });
  observer.observe(tile);
  timer = setInterval(load, every * 1000);
  tile.refresh = () => { loaded = 0; load(); };
  tile.stop = stop;
  return tile;
}
