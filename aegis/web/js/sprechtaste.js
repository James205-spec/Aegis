// Push-to-talk in the Mac and PC app (nightly list D15): the computer reports when the key goes down and up
// (aegis/zugriff/sprechtaste.py), this page records, has it understood and sends it to the chat – also while the window
// of Ægis is in the background. „Stopp“ ends what Ægis is doing on this computer.
// i18n: all texts from the catalog
import { get, post } from './api.js';
import { t } from './i18n.js';
import { h, icon, toast } from './ui.js';
import { Recorder, micErrorText, micSupported, transcribe } from './voice.js';

const WAIT = 20;
const PAGE = Math.random().toString(36).slice(2);  // only one open page listens
let running = false;
let pill = null;
let recorder = null;

function show(key, tone = '') {
  if (!pill) { pill = h('div', { class: 'talk-pill glass', role: 'status' }); document.body.append(pill); }
  pill.className = `talk-pill glass ${tone}`;
  pill.replaceChildren(icon('mic', 16), h('span', {}, t(key)));
}

function hide() { pill?.remove(); pill = null; }

/** Where the words go: the chat with the running live session, else the open chat, else a new one. */
async function deliver(text) {
  let session = null;
  try { session = (await get('/zugriff/sitzungen')).sitzungen.find((s) => s.aktiv && s.conversation_id); } catch { /* then the open chat */ }
  const event = new CustomEvent('aegis:gesprochen', { cancelable: true, detail: { text, conversation_id: session?.conversation_id || '' } });
  if (!window.dispatchEvent(event)) return;  // the open chat has taken it
  if (session) {
    try { sessionStorage.setItem('aegis-pending-prompt', JSON.stringify({ conversation: session.conversation_id, text })); } catch { /* then say it again */ }
    location.hash = `#/chat/${session.conversation_id}`;
  } else {
    location.hash = `#/chat?text=${encodeURIComponent(text)}&senden=1`;
  }
}

async function start() {
  if (recorder) return;
  if (!micSupported()) { toast(t('chat.noMic'), 'error'); return; }
  const mine = new Recorder({ silenceMs: 1e9 });  // the key decides when it ends, not a pause
  recorder = mine;
  show('zugriff.sprechen.hoert', 'on');
  try { await mine.start(); } catch (error) {
    if (recorder === mine) recorder = null;
    hide();
    toast(micErrorText(error), 'error');
    post('/zugriff/gesprochen', { text: '' }).catch(() => {});
  }
}

async function finish() {
  const mine = recorder;
  if (!mine) return;
  recorder = null;
  show('zugriff.sprechen.versteht');
  let text = '';
  try {
    const file = await mine.stop();
    if (file && file.size >= 1200) text = ((await transcribe(file)).text || '').trim();
    const { stopp } = await post('/zugriff/gesprochen', { text });
    if (stopp) {
      window.dispatchEvent(new CustomEvent('aegis:gesprochen-stopp'));
      window.dispatchEvent(new CustomEvent('aegis:zugriff-sitzung', { detail: { alle: true } }));
      toast(t('zugriff.sprechen.gestoppt'));
    } else if (text) {
      await deliver(text);
    } else {
      toast(t('zugriff.sprechen.nichts'));
    }
  } catch (error) {
    toast(error.message, 'error');
    post('/zugriff/gesprochen', { text: '' }).catch(() => {});  // steps go on
  } finally { hide(); }
}

/** Just switched on: ask for the microphone now, not in the middle of the first sentence. */
export async function askForMicrophone() {
  if (!micSupported()) { toast(t('chat.noMic'), 'error'); return; }
  try { (await navigator.mediaDevices.getUserMedia({ audio: true })).getTracks().forEach((track) => track.stop()); } catch (error) { toast(micErrorText(error), 'error'); }
}

/** Wait for the key as long as it is switched on for this computer. Anywhere else (phone, Pi, browser) it ends at once. */
export async function watchTalkKey() {
  if (running) return;
  running = true;
  let nr = 0;
  try {
    let state = await get(`/zugriff/sprechtaste?seite=${PAGE}`);
    nr = state.nr;
    while (state.an) {
      state = await get(`/zugriff/sprechtaste?nr=${nr}&warten=${WAIT}&seite=${PAGE}`);
      if (state.nr === nr) continue;
      nr = state.nr;
      if (state.gedrueckt) start(); else finish();
    }
  } catch { setTimeout(watchTalkKey, 15000); }  // Ægis restarts: try again
  running = false;
}
