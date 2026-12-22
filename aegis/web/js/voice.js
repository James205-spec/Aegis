// Sprache im Browser: Mikrofon aufnehmen (mit Erkennung von Sprechpausen) und Antworten abspielen.
// Erkennung und Stimme liefert der Server (Voxtral); der Browser nimmt nur auf und spielt ab.
// i18n: all texts from the catalog
import { ApiError, api, post } from './api.js';
import { t } from './i18n.js';

let statusCache = null;

/** Was der Server gerade kann (Spracherkennung, Sprachausgabe, Denkmodell). */
export function voiceStatus(refresh = false) {
  if (!statusCache || refresh) {
    statusCache = api('/voice/status').catch(() => ({ enabled: false, stt: false, tts: false }));
  }
  return statusCache;
}

export function micSupported() {
  return !!(navigator.mediaDevices?.getUserMedia && window.MediaRecorder);
}

function pickMime() {
  const types = ['audio/webm;codecs=opus', 'audio/mp4', 'audio/ogg;codecs=opus', 'audio/webm', 'audio/aac'];
  return types.find((type) => window.MediaRecorder?.isTypeSupported?.(type)) || '';
}

function extensionFor(mime) {
  if (mime.includes('mp4') || mime.includes('aac')) return 'm4a';
  if (mime.includes('ogg')) return 'ogg';
  return 'webm';
}

export function micErrorText(error) {
  if (error?.name === 'NotAllowedError' || error?.name === 'SecurityError') {
    return window.isSecureContext
      ? t('voice.derZugriffAufDas')
      : t('voice.dasMikrofonFunktioniertNur');
  }
  if (error?.name === 'NotFoundError') return t('voice.esWurdeKeinMikrofon');
  return t('voice.dasMikrofonKonnteNicht');
}

/**
 * Nimmt auf, meldet laufend die Lautstärke und erkennt, wann der Nutzer aufgehört hat zu sprechen.
 * onSilence wird einmal aufgerufen, nachdem gesprochen wurde und danach `silenceMs` Ruhe war.
 */
export class Recorder {
  constructor({ onLevel = () => {}, onSilence = () => {}, silenceMs = 1400, maxMs = 120000 } = {}) {
    Object.assign(this, { onLevel, onSilence, silenceMs, maxMs });
    this.chunks = [];
    this.spoke = false;
  }

  async start() {
    this.stream = await navigator.mediaDevices.getUserMedia({
      audio: { echoCancellation: true, noiseSuppression: true, autoGainControl: true, channelCount: 1 },
    });
    this.mime = pickMime();
    this.recorder = new MediaRecorder(this.stream, this.mime ? { mimeType: this.mime } : undefined);
    this.mime = this.recorder.mimeType || this.mime || 'audio/webm';
    this.recorder.ondataavailable = (event) => { if (event.data?.size) this.chunks.push(event.data); };
    this.recorder.start(250);
    this.started = performance.now();
    try {
      const Context = window.AudioContext || window.webkitAudioContext;
      this.context = new Context();
      if (this.context.state === 'suspended') await this.context.resume();
      const source = this.context.createMediaStreamSource(this.stream);
      this.analyser = this.context.createAnalyser();
      this.analyser.fftSize = 1024;
      source.connect(this.analyser);
      this.samples = new Float32Array(this.analyser.fftSize);
      this.floor = 0.01;
      this.loud = 0;
      this.quietSince = 0;
      this.watch();
    } catch { /* ohne Pegel: Aufnahme endet per Knopf */ }
  }

  watch() {
    if (!this.analyser || this.done) return;
    this.analyser.getFloatTimeDomainData(this.samples);
    let sum = 0;
    for (const value of this.samples) sum += value * value;
    const rms = Math.sqrt(sum / this.samples.length);
    const now = performance.now();
    // Grundrauschen langsam mitführen, damit Lüfter und Straßenlärm nicht als Sprache zählen
    if (rms < this.floor * 1.5 || now - this.started < 400) this.floor = this.floor * 0.95 + rms * 0.05;
    const threshold = Math.max(0.012, this.floor * 2.6);
    this.onLevel(Math.min(1, rms / Math.max(threshold * 4, 0.08)));
    if (rms > threshold) {
      this.loud += 1;
      this.quietSince = 0;
      if (this.loud > 6) this.spoke = true; // gut 100 ms Sprache
    } else {
      this.loud = Math.max(0, this.loud - 1);
      if (!this.quietSince) this.quietSince = now;
      if (this.spoke && now - this.quietSince > this.silenceMs) { this.fire(); return; }
    }
    if (now - this.started > this.maxMs) { this.fire(); return; }
    this.raf = requestAnimationFrame(() => this.watch());
  }

  fire() {
    if (this.fired) return;
    this.fired = true;
    this.onSilence();
  }

  /** Beendet die Aufnahme und liefert sie als Datei (oder null, wenn nichts aufgenommen wurde). */
  stop() {
    this.done = true;
    cancelAnimationFrame(this.raf);
    return new Promise((resolve) => {
      const finish = () => {
        this.release();
        const blob = this.chunks.length ? new Blob(this.chunks, { type: this.mime }) : null;
        resolve(blob ? new File([blob], `aufnahme.${extensionFor(this.mime)}`, { type: this.mime }) : null);
      };
      if (!this.recorder || this.recorder.state === 'inactive') { finish(); return; }
      this.recorder.onstop = finish;
      try { this.recorder.stop(); } catch { finish(); }
    });
  }

  cancel() {
    this.done = true;
    cancelAnimationFrame(this.raf);
    try { if (this.recorder?.state !== 'inactive') this.recorder.stop(); } catch { /* schon beendet */ }
    this.release();
  }

  release() {
    this.stream?.getTracks().forEach((track) => track.stop());
    this.context?.close().catch(() => {});
    this.stream = null;
    this.context = null;
  }
}

export async function transcribe(file) {
  const form = new FormData();
  form.append('file', file, file.name);
  return api('/voice/transcribe', { method: 'POST', form });
}

// Kurze Stille: Ein Abspielen direkt beim Antippen schaltet die Tonausgabe auf iPhone und iPad frei.
const SILENCE = 'data:audio/wav;base64,UklGRiQAAABXQVZFZm10IBAAAAABAAEAQB8AAEAfAAABAAgAZGF0YQAAAAA=';

/** Spielt Antworten Stück für Stück ab: das nächste Stück wird geladen, während das aktuelle läuft. */
export class Speaker {
  constructor() {
    this.audio = new Audio();
    this.audio.setAttribute('playsinline', '');
    this.token = 0;
    this.speaking = false;
  }

  unlock() {
    if (this.unlocked) return;
    this.unlocked = true;
    try {
      this.audio.src = SILENCE;
      const playing = this.audio.play();
      playing?.catch?.(() => {});
    } catch { /* kein Ton möglich */ }
  }

  async load(text, signal) {
    let response;
    try {
      response = await fetch('/api/voice/speak', {
        method: 'POST', credentials: 'same-origin', signal,
        headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ text }),
      });
    } catch (error) {
      if (error.name === 'AbortError') throw error;
      throw new ApiError(t('voice.derServerIstNicht'), 0);
    }
    if (!response.ok) {
      let message = t('voice.fehler', { status: response.status });
      try { message = (await response.json()).detail || message; } catch { /* keine JSON-Antwort */ }
      throw new ApiError(message, response.status);
    }
    return URL.createObjectURL(await response.blob());
  }

  play(url) {
    return new Promise((resolve, reject) => {
      const done = () => { cleanup(); resolve(); };
      const fail = () => { cleanup(); reject(new Error(t('voice.dieAntwortKonnteNicht'))); };
      const cleanup = () => {
        this.audio.removeEventListener('ended', done);
        this.audio.removeEventListener('error', fail);
        this.audio.removeEventListener('pause', paused);
      };
      const paused = () => { if (!this.audio.ended) done(); };
      this.audio.addEventListener('ended', done);
      this.audio.addEventListener('error', fail);
      this.audio.addEventListener('pause', paused);
      this.audio.src = url;
      this.audio.play().catch(fail);
    });
  }

  /** Liest eine Antwort (Markdown) vor. Löst auf, wenn alles gesagt wurde oder stop() kam. */
  async say(markdownText, { onStart } = {}) {
    this.stop();
    const token = ++this.token;
    const controller = new AbortController();
    this.controller = controller;
    const { parts } = await post('/voice/script', { text: markdownText });
    if (token !== this.token || !parts.length) return;
    this.speaking = true;
    const urls = [];
    try {
      let next = this.load(parts[0], controller.signal);
      for (let index = 0; index < parts.length; index += 1) {
        const url = await next;
        urls.push(url);
        if (token !== this.token) return;
        if (index + 1 < parts.length) next = this.load(parts[index + 1], controller.signal);
        if (index === 0) onStart?.();
        await this.play(url);
        if (token !== this.token) return;
      }
    } catch (error) {
      if (error.name !== 'AbortError' && token === this.token) throw error;
    } finally {
      if (token === this.token) this.speaking = false;
      urls.forEach((url) => URL.revokeObjectURL(url));
    }
  }

  stop() {
    this.token += 1;
    this.speaking = false;
    this.controller?.abort();
    try { this.audio.pause(); } catch { /* nichts zu stoppen */ }
  }
}

export const speaker = new Speaker();
