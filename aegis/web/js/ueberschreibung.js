// Sicherheits-Überschreibung: rotes Banner, solange der Admin die Sicherheitsregeln aufgehoben hat (mit Restzeit und
// „Jetzt beenden“), und der Abschnitt in Einstellungen → Sicherheit (Admin-Passwort, Dauer, Telegram, Protokoll).
// Einschalten geht hier bewusst nicht – nur mit dem getippten Satz im Chat.
import { get, post, put } from './api.js';
import { clear, field, h, icon, relTime, toast, whenDropdownsClosed } from './ui.js';
import { lazy, locale, t } from './i18n.js';

// Wie aegis/ueberschreibung.py (_START): Das Kommando erscheint auch im eigenen Fenster nie mit Passwort
const START = /^\s*[„"'»]?\s*(?:ü|ue|u)berschreib\S*\s+(?:die\s+|alle\s+)?sicherheit/i;
export const MASK = 'Überschreibe Sicherheitsrichtlinie, Passwort ••••••••';
export function maskOverride(text) { return START.test(text || '') ? MASK : text; }

const clock = (ts) => new Date(ts * 1000).toLocaleTimeString(locale(), { hour: '2-digit', minute: '2-digit' });
function left(data) {
  const offset = (data.jetzt || Date.now() / 1000) - data._loaded;  // Uhr des Servers, nicht die des Geräts
  const seconds = Math.max(0, Math.round(data.bis - (Date.now() / 1000 + offset)));
  return `${Math.floor(seconds / 60)}:${String(seconds % 60).padStart(2, '0')}`;
}

// --- Banner ----------------------------------------------------------------------------------------------------
let current = null;
let pollTimer = null;
let tickTimer = null;

async function refresh() {
  let data;
  try { data = await get('/ueberschreibung'); } catch { return; }
  data._loaded = Date.now() / 1000;
  current = data;
  draw();
}

async function endNow(button) {
  if (button) button.disabled = true;
  try {
    current = { ...(await post('/ueberschreibung/beenden', {})), _loaded: Date.now() / 1000 };
    toast(t('override.dieSicherheitsregelnGeltenWieder'));
  } catch (error) { toast(error.message, 'error'); }
  draw();
  window.dispatchEvent(new CustomEvent('aegis:ueberschreibung-geaendert'));
}

function draw() {
  const old = document.querySelector('.override-bar');
  document.body.classList.toggle('override-active', !!current?.aktiv);
  clearInterval(tickTimer);
  if (!current?.aktiv) { old?.remove(); return; }
  const time = h('b', { class: 'override-left' }, left(current));
  const bar = h('div', { class: 'update-bar override-bar', role: 'alert' },
    icon('shield', 17),
    h('span', {}, h('strong', {}, t('override.sicherheitsregelnAufgehoben')), t('override.noch'), time, t('override.bisUhr', { clock: clock(current.bis) })),
    h('a', { class: 'btn ghost', href: '#/einstellungen?tab=sicherheit' }, t('common.details')),
    h('button', { class: 'btn danger-fill', type: 'button', onClick: (e) => endNow(e.currentTarget) }, icon('x', 14), t('override.jetztBeenden')));
  if (old) old.replaceWith(bar); else document.body.append(bar);
  tickTimer = setInterval(() => {
    time.textContent = left(current);
    if (time.textContent === '0:00') { clearInterval(tickTimer); setTimeout(refresh, 1500); }
  }, 1000);
}

/** Nach der Anmeldung: Stand holen und regelmäßig nachsehen (auch, wenn in Telegram eingeschaltet wurde). */
export function watchOverride() {
  refresh();
  clearInterval(pollTimer);
  pollTimer = setInterval(() => whenDropdownsClosed(refresh), 15000);
  if (!watchOverride.listening) window.addEventListener('aegis:ueberschreibung', refresh);
  watchOverride.listening = true;
}

// --- Einstellungen → Sicherheit ---------------------------------------------------------------------------------
const ACTIONS = lazy(() => ({
  ueberschreibung_start: ['shield', t('override.aufgehoben')], ueberschreibung_ende: ['check', t('override.wiederInKraft')],
  ueberschreibung_genutzt: ['bolt', t('override.uebersprungen')], ueberschreibung_fehlversuch: ['alert', t('override.falschesPasswort')],
  ueberschreibung_gesperrt: ['alert', t('override.gesperrt')], ueberschreibung_abgelehnt: ['x', t('override.abgelehnt')],
  ueberschreibung_passwort_gesetzt: ['key', t('override.passwortFestgelegt')], ueberschreibung_passwort_geaendert: ['key', t('override.passwortGeaendert')],
  ueberschreibung_passwort_entfernt: ['trash', t('override.passwortEntfernt')], ueberschreibung_einstellung: ['settings', t('override.einstellung')],
  ueberschreibung_einstellung_abgelehnt: ['x', t('override.einstellungAbgelehnt')],
}));

export async function renderOverrideSection(content) {
  const box = h('section', { class: 'panel glass ov-panel' }, h('span', { class: 'spinner' }));
  content.append(box);
  let data = await get('/ueberschreibung');
  data._loaded = Date.now() / 1000;
  const onChange = () => refresh().then(async () => { data = await get('/ueberschreibung'); data._loaded = Date.now() / 1000; draw(); });
  window.addEventListener('aegis:ueberschreibung-geaendert', onChange);

  function pill() {
    if (data.aktiv) return h('span', { class: 'ov-pill bad' }, icon('shield', 12), t('override.aktivBisUhr', { clock: clock(data.bis) }));
    if (data.gesperrt_bis) return h('span', { class: 'ov-pill warn' }, icon('alert', 12), t('override.gesperrtBisUhr', { clock: clock(data.gesperrt_bis) }));
    if (!data.eingerichtet) return h('span', { class: 'ov-pill off' }, t('override.keinPasswortFestgelegt'));
    return h('span', { class: 'ov-pill ok' }, icon('check', 12), t('override.alleRegelnGelten'));
  }

  function passwordForm() {
    const login = h('input', { type: 'password', autocomplete: 'current-password', placeholder: t('override.ihrAnmeldepasswort') });
    const pw = h('input', { type: 'password', autocomplete: 'new-password', placeholder: t('override.mind10ZeichenBuchstaben') });
    const pw2 = h('input', { type: 'password', autocomplete: 'new-password', placeholder: t('override.nochEinmal') });
    const error = h('p', { class: 'form-error', hidden: true });
    const fail = (message) => { error.hidden = false; clear(error, icon('alert', 14), message); };
    const save = h('button', { class: 'btn primary', type: 'button', onClick: async () => {
      error.hidden = true;
      if (pw.value !== pw2.value) { fail(t('override.dieBeidenPasswoerterStimmen')); return; }
      save.disabled = true;
      try {
        data = { ...(await put('/ueberschreibung/passwort', { anmeldepasswort: login.value, passwort: pw.value })), _loaded: Date.now() / 1000 };
        toast(data.eingerichtet ? t('override.adminPasswortGespeichertNur') : t('override.gespeichert'));
        draw();
      } catch (e) { fail(e.message); save.disabled = false; }
    } }, icon('key', 14), data.eingerichtet ? t('override.passwortAendern') : t('override.passwortFestlegen'));
    const remove = data.eingerichtet ? h('button', { class: 'btn danger', type: 'button', onClick: async () => {
      error.hidden = true;
      if (!login.value) { fail(t('override.zumEntfernenBitteIhr')); return; }
      try {
        data = { ...(await post('/ueberschreibung/passwort/entfernen', { anmeldepasswort: login.value })), _loaded: Date.now() / 1000 };
        toast(t('override.adminPasswortEntferntDie'));
        refresh();
        draw();
      } catch (e) { fail(e.message); }
    } }, icon('trash', 14), t('override.entfernen')) : null;
    return h('div', { class: 'form ov-form' },
      field(t('override.ihrAnmeldepasswort'), login, t('override.zurBestaetigungDassWirklich')),
      h('div', { class: 'form-row' },
        field(data.eingerichtet ? t('override.neuesAdminPasswort') : t('override.adminPasswort'), pw, t('override.nichtIhrAnmeldepasswortWird')),
        field(t('override.wiederholen'), pw2)),
      error, h('div', { class: 'row' }, save, remove));
  }

  function options() {
    const minutes = h('select', { onChange: async (e) => {
      try { data = { ...(await put('/ueberschreibung/einstellungen', { minuten: Number(e.target.value) })), _loaded: Date.now() / 1000 }; toast(t('override.giltKuenftigMinuten', { minuten: data.minuten })); draw(); } catch (error) { toast(error.message, 'error'); }
    } }, [5, 10, 15, 20, 30, 45, 60].concat([data.minuten]).filter((v, i, all) => all.indexOf(v) === i).sort((a, b) => a - b)
      .map((m) => h('option', { value: m, selected: m === data.minuten }, t('override.minuten', { m }))));
    const tg = h('label', { class: 'switch' }, h('input', { type: 'checkbox', checked: data.telegram, onChange: async (e) => {
      try { data = { ...(await put('/ueberschreibung/einstellungen', { telegram: e.target.checked })), _loaded: Date.now() / 1000 }; toast(data.telegram ? t('override.auchPerTelegramEinschaltbar') : t('override.perTelegramNichtMehr')); draw(); } catch (error) { toast(error.message, 'error'); }
    } }), h('i'));
    return h('div', { class: 'form' },
      field(t('override.dauer'), minutes, t('override.danachGeltenDieRegeln')),
      h('div', { class: 'field switch-field' },
        h('div', {}, h('span', { class: 'field-label' }, t('override.auchPerTelegramEinschalten')),
          h('span', { class: 'field-help' }, t('override.ausInTelegramLaesst'))),
        tg));
  }

  function rules() {
    return h('div', { class: 'ov-rules' },
      h('div', { class: 'ov-col' }, h('h4', {}, icon('bolt', 14), t('override.wirdAufgehoben')),
        h('ul', {}, data.aufhebbar.map((r) => h('li', {}, h('strong', {}, r.titel), h('span', {}, r.text))))),
      h('div', { class: 'ov-col fixed' }, h('h4', {}, icon('shield', 14), t('override.giltImmerAuchWaehrend')),
        h('ul', {}, data.fest.map((r) => h('li', {}, h('strong', {}, r.titel), h('span', {}, r.text))))));
  }

  function protocol() {
    if (!data.protokoll?.length) return h('p', { class: 'muted small' }, t('override.nochKeineEintraege'));
    return h('ul', { class: 'ov-log' }, data.protokoll.slice(0, 10).map((row) => {
      const [name, label] = ACTIONS[row.action] || ['info', row.action];
      return h('li', { class: row.action.replace('ueberschreibung_', 'ov-') }, icon(name, 13), h('b', {}, label),
        h('span', { class: 'grow' }, row.detail || ''), h('small', { class: 'muted' }, relTime(row.ts)));
    }));
  }

  function draw() {
    if (!box.isConnected && box.dataset.drawn) { window.removeEventListener('aegis:ueberschreibung-geaendert', onChange); return; }
    box.dataset.drawn = '1';
    clear(box,
      h('header', { class: 'ov-head' }, h('div', {}, h('h3', {}, icon('shield', 18), t('override.sicherheitsUeberschreibung')),
        h('p', { class: 'muted' }, t('override.mitEinemEigenenAdmin'))), pill()),
      data.aktiv ? h('div', { class: 'ov-active' }, icon('alert', 16),
        h('span', { class: 'grow' }, t('override.aufgehobenSeitUhrBis', { v1: data.kanal === 'telegram' ? t('override.inTelegram') : t('override.imChat'), clock: clock(data.seit), clock3: clock(data.bis) }),
          (data.genutzt || []).length ? t('override.bisherOhneRueckfrage', { genutztCount: data.genutzt.length }) : ''),
        h('button', { class: 'btn danger-fill', type: 'button', onClick: (e) => endNow(e.currentTarget) }, t('override.jetztBeenden'))) : null,
      h('div', { class: 'ov-command' }, h('span', { class: 'muted small' }, t('override.imChatSelbstTippen')),
        h('code', {}, 'Überschreibe Sicherheitsrichtlinie, Passwort …'),
        h('span', { class: 'muted small' }, t('override.beenden')), h('code', {}, 'Überschreibung beenden')),
      h('p', { class: 'note' }, icon('shield', 14), t('override.wirktNurWennSie') + data.max_versuche + t('override.fehlversuchenIst15Minuten')),
      h('h4', { class: 'sub-head' }, data.eingerichtet ? t('override.adminPasswortAendern') : t('override.adminPasswortFestlegen')), passwordForm(),
      h('h4', { class: 'sub-head' }, t('override.dauerUndTelegram')), options(),
      rules(),
      h('h4', { class: 'sub-head' }, t('override.protokoll')), protocol());
  }
  draw();
}
