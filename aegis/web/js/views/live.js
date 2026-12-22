// Watch a live session of the Mac or PC from the phone (nightly list D18): the screen, the last steps, a big stop button.
// i18n: all texts from the catalog
import { get, post } from '../api.js';
import { t } from '../i18n.js';
import { clear, h, icon, toast } from '../ui.js';

const EVERY = 1000;

export async function renderLive(main, id) {
  let state = null;
  if (id) state = await get(`/zugriff/sitzungen/${encodeURIComponent(id)}/live`);
  else {
    const [first] = (await get('/zugriff/sitzungen')).sitzungen;
    if (first) state = await get(`/zugriff/sitzungen/${encodeURIComponent(first.id)}/live`);
  }
  const back = (s) => h('a', { class: 'back', href: s?.conversation_id ? `#/chat/${s.conversation_id}` : '#/chat' }, icon('chevron', 15), t('live.back'));
  if (!state) {
    clear(main, h('div', { class: 'page' }, back(), h('header', { class: 'page-head' }, h('h1', {}, t('live.title'))),
      h('div', { class: 'empty glass' }, icon('monitor', 28), h('h2', {}, t('live.none')), h('p', { class: 'muted' }, t('live.noneHelp')))));
    return null;
  }

  const sid = state.sitzung.id;
  const img = h('img', { alt: t('live.alt', { geraet: state.sitzung.geraet }), title: t('live.zoom'), hidden: true });
  const note = h('p', {});
  const screen = h('div', { class: 'live-screen' }, img, note);
  img.addEventListener('click', () => screen.classList.toggle('big'));
  const dot = h('span', { class: 'zg-live-dot', 'aria-hidden': 'true' });
  const line = h('span', { class: 'grow', role: 'status' });
  const status = h('div', { class: 'live-line' }, dot, line);
  const stop = h('button', { class: 'btn danger-fill live-stop', type: 'button' }, icon('stop', 18), t('live.stop'));
  const steps = h('ol', { class: 'zg-steps' });
  const page = h('div', { class: 'page live' }, back(state.sitzung),
    h('header', { class: 'page-head' }, h('h1', {}, t('live.on', { geraet: state.sitzung.geraet }))),
    screen, status, stop,
    h('section', { class: 'panel glass' }, h('h3', {}, t('live.steps')), steps));
  let shown = 0;

  function draw() {
    const { sitzung: s, bild } = state;
    const picture = s.aktiv && !s.hier && bild && !bild.verborgen;
    if (picture && bild.nr !== shown) {
      const next = new Image();  // load first, then swap: no flicker
      next.onload = () => { img.src = next.src; img.hidden = false; note.hidden = true; shown = bild.nr; };
      next.src = `/api/zugriff/sitzungen/${encodeURIComponent(sid)}/bild?nr=${bild.nr}`;
    }
    if (!picture) {
      note.textContent = t(!s.aktiv ? 'live.ended' : s.hier ? 'live.own' : bild?.verborgen ? 'live.hidden' : 'live.noPicture');
      note.hidden = false; img.hidden = true; shown = 0;
    }
    status.hidden = !s.aktiv;  // the picture says that it is over
    stop.hidden = !s.aktiv;
    line.textContent = [t('live.left', { minuten: Math.max(1, Math.round((s.ends_at * 1000 - Date.now()) / 60000)) }),
      bild?.programm ? t('live.front', { programm: bild.programm }) : ''].filter(Boolean).join(' · ');
    clear(steps, state.schritte.length ? state.schritte.map((step) => h('li', { class: step.ok === null ? '' : step.ok ? 'ok' : 'bad' },
      step.ok === null ? icon('clock', 13) : icon(step.ok ? 'check' : 'x', 13), h('span', {}, step.text))) : h('li', { class: 'muted' }, h('span', {}, t('live.noSteps'))));
  }

  async function load() { state = await get(`/zugriff/sitzungen/${encodeURIComponent(sid)}/live`); if (page.isConnected) draw(); }
  stop.addEventListener('click', async () => {
    stop.disabled = true;
    try { await post(`/zugriff/sitzungen/${encodeURIComponent(sid)}/beenden`, {}); toast(t('live.ended')); await load(); } catch (error) { toast(error.message, 'error'); }
    stop.disabled = false;
  });
  draw();
  clear(main, page);
  let timer = null;
  const tick = async () => {
    if (!page.isConnected) return;
    if (!document.hidden) { try { await load(); } catch { /* connection lost: next round */ } }
    if (page.isConnected && state.sitzung.aktiv) timer = setTimeout(tick, EVERY);
  };
  timer = setTimeout(tick, EVERY);
  return () => clearTimeout(timer);
}
