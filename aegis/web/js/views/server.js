// Einstellungen → Server: Daten vom Mac (oder einem anderen Ægis) auf den zentralen Raspberry Pi übertragen –
// und danach abgleichen: Die Mac-App rechnet selbst, der Pi rechnet für iPhone & Co., beide bleiben auf demselben Stand.
// i18n: all texts from the catalog
import { del, get, post } from '../api.js';
import { bytes, clear, confirmDialog, dateTime, field, h, icon, num, relTime, toast, whenLabel } from '../ui.js';
import { lazy, locale, t } from '../i18n.js';

const STEPS = lazy(() => [
  ['pruefen', t('server.serverPruefen')],
  ['packen', t('server.datenbankenVerschluesseltVerpacken')],
  ['senden', t('server.uebertragen')],
  ['uebernehmen', t('server.aufDemServerNeu')],
]);

const desktop = () => window.aegisDesktop || null;
const count = (n, one, many) => `${num(n)} ${n === 1 ? one : many}`;

function summaryFacts(s) {
  return h('dl', { class: 'facts umzug-facts' },
    h('dt', {}, t('server.konten')), h('dd', {}, num(s.users)),
    h('dt', {}, t('server.wissensdatenbanken')), h('dd', {}, num(s.knowledge_bases)),
    h('dt', {}, t('server.dokumente')), h('dd', {}, num(s.documents)),
    h('dt', {}, t('server.gespraeche')), h('dd', {}, num(s.conversations)),
    h('dt', {}, t('server.aufgaben')), h('dd', {}, num(s.todos)),
    h('dt', {}, t('server.datenmengeVerschluesselt')), h('dd', {}, bytes(s.bytes || 0)));
}

const pending = (n) => (n ? t('server.aufDenAbgleich', { count: count(n, t('server.aenderungWartet'), t('server.aenderungenWarten')) }) : t('server.allesAbgeglichen'));

// „Alles nachholen“: Beide Seiten vergleichen, welche Einträge sie kennen, und Fehlendes in beide Richtungen nachliefern
const TABLE_NAMES = lazy(() => ({
  social_messages: t('server.whatsappNachrichten'), social_chats: t('server.whatsappChats'), social_contacts: t('server.whatsappKontakte'),
  social_media: t('server.whatsappBilder'), social_sources: t('server.whatsappQuellen'), social_source_chats: t('server.whatsappChatauswahl'),
  documents: t('server.dokumente'), knowledge_bases: t('server.wissensdatenbanken'), messages: t('server.chatNachrichten'), conversations: t('server.gespraeche'),
  todos: t('server.aufgaben'), audit_log: t('server.protokolleintraege'), kb_contacts: t('server.kontaktVerknuepfungen'), notifications: t('server.mitteilungen'),
}));
function fullSummary(result) {
  const sum = (key) => {
    const out = {};
    Object.values(result.databases || {}).forEach((part) => Object.entries(part[key] || {}).forEach(([table, n]) => { out[table] = (out[table] || 0) + n; }));
    return Object.entries(out).sort((a, b) => b[1] - a[1]).map(([table, n]) => `${num(n)} ${TABLE_NAMES[table] || table}`).join(', ');
  };
  const parts = [];
  if (result.sent) parts.push(t('server.anDenPiNachgeliefert', { sum: sum('tables') }));
  if (result.fetched) parts.push(t('server.vomPiGeholt', { v1: sum('fetched_tables') || num(result.fetched) }));
  return parts.length ? parts.join(' · ') : t('server.beideSeitenHattenAlles');
}

function fullFacts(full) {
  if (!full) return [];
  if (full.state === 'laeuft') return [h('dt', {}, t('server.allesNachholen')), h('dd', {}, h('span', { class: 'spinner' }), ` ${full.message || t('server.laeuft')}`)];
  return [
    h('dt', {}, t('server.vollstaendigGeprueft')), h('dd', { title: dateTime(full.last_full) }, full.last_full ? `${relTime(full.last_full)} – ${fullSummary(full.last_result || {})}` : t('server.nochNicht')),
  ];
}

// --- Abgleich ---------------------------------------------------------------------------------
function whereItRuns() {
  return h('dl', { class: 'facts wide sync-roles' },
    h('dt', {}, t('server.macApp')), h('dd', {}, t('server.rechnetSelbstChatWissenssuche')),
    h('dt', {}, t('server.iphoneCo')), h('dd', {}, t('server.rechnenUeberDenPi')),
    h('dt', {}, t('server.abgleich')), h('dd', {}, t('server.wenigeSekundenNachJeder')),
    h('dt', {}, t('server.allesNachholen')), h('dd', {}, t('server.einmalTaeglichUndAuf')));
}

function clientPanel(state, rerender) {
  const c = state.client;
  const ok = !c.last_error;
  const now = h('button', { class: 'btn primary', type: 'button' }, icon('refresh', 16), t('server.jetztAbgleichen'));
  now.addEventListener('click', async () => {
    now.disabled = true;
    try {
      const result = await post('/sync/now');
      toast(result.sent || result.received
        ? t('server.abgeglichenGesendetEmpfangen', { count: count(result.sent, t('server.aenderung'), t('server.aenderungen')), count2: count(result.received, t('server.aenderung'), t('server.aenderungen')) })
        : t('server.allesIstAufDem'));
    } catch (error) { toast(error.message, 'error'); }
    rerender();
  });
  const full = state.full || {};
  const fetchAll = h('button', { class: 'btn', type: 'button', disabled: full.state === 'laeuft' ? true : null,
    title: t('server.vergleichtAlleEintraegeChats') },
  full.state === 'laeuft' ? h('span', { class: 'spinner' }) : icon('download', 16), t('server.allesNachholen'));
  fetchAll.addEventListener('click', async () => {
    fetchAll.disabled = true;
    try {
      let job = await post('/sync/full');
      rerender();
      while (job.state === 'laeuft') {
        await new Promise((resolve) => { setTimeout(resolve, 800); });
        job = await get('/sync/full');
      }
      if (job.state === 'fehler') toast(job.message, 'error');
      else toast(job.sent || job.fetched ? t('server.nachgeholtAnDenPi', { v1: num(job.sent || 0), v2: num(job.fetched || 0) }) : t('server.esFehlteNichtsBeide'));
    } catch (error) { toast(error.message, 'error'); }
    rerender();
  });
  const off = h('button', { class: 'btn ghost', type: 'button' }, t('server.trennen'));
  off.addEventListener('click', async () => {
    if (!await confirmDialog(t('server.abgleichMitDemPi'), t('server.dieDatenBleibenAuf'), t('server.trennen'))) return;
    try { await post('/sync/disconnect'); toast(t('server.abgleichBeendet')); } catch (error) { toast(error.message, 'error'); }
    rerender();
  });
  return h('section', { class: 'panel glass sync-panel' },
    h('div', { class: 'sync-head' },
      h('span', { class: `sync-dot ${ok ? 'ok' : 'warn'}` }, state.running ? h('span', { class: 'spinner' }) : icon(ok ? 'check' : 'alert', 14)),
      h('div', {},
        h('h3', {}, t('server.abgleichMit', { v1: c.server_name || t('server.demPi') })),
        h('p', { class: 'muted small' }, ok ? t('server.dieseMacAppRechnet') : t('server.derPiIstGerade')))),
    h('dl', { class: 'facts sync-facts' },
      h('dt', {}, t('server.server')), h('dd', {}, h('code', {}, c.url)),
      h('dt', {}, t('server.zuletztAbgeglichen')), h('dd', { title: dateTime(c.last_ok) }, c.last_ok ? relTime(c.last_ok) : t('server.nochNie')),
      h('dt', {}, t('server.stand')), h('dd', {}, pending(c.pending)),
      h('dt', {}, t('server.gekoppeltSeit')), h('dd', {}, dateTime(c.connected_at)),
      ...fullFacts(full)),
    c.last_error ? h('p', { class: 'form-error' }, icon('alert', 14), c.last_error) : null,
    full.state === 'fehler' ? h('p', { class: 'form-error' }, icon('alert', 14), full.message) : null,
    h('div', { class: 'row' }, now, fetchAll, off),
    whereItRuns());
}

function devicesPanel(state, rerender) {
  const list = h('ul', { class: 'device-list' }, state.devices.map((device) => {
    const remove = h('button', { class: 'btn ghost small', type: 'button', disabled: device.revoked ? true : null }, device.revoked ? t('server.entkoppelt') : t('server.entkoppeln'));
    remove.addEventListener('click', async () => {
      if (!await confirmDialog(t('server.entkoppeln2', { name: device.name }), t('server.dasGeraetGleichtDanach'), t('server.entkoppeln'))) return;
      try { await del(`/sync/devices/${device.id}`); toast(t('server.geraetEntkoppelt')); } catch (error) { toast(error.message, 'error'); }
      rerender();
    });
    return h('li', { class: device.revoked ? 'revoked' : '' }, icon('cpu', 18),
      h('div', {}, h('strong', {}, device.name),
        h('span', { class: 'muted small' }, device.last_seen ? t('server.zuletztAbgeglichen2', { last_seen: relTime(device.last_seen), v2: device.last_ip ? ` · ${device.last_ip}` : '' }) : t('server.nochNichtAbgeglichen'))),
      remove);
  }));
  return h('section', { class: 'panel glass sync-panel' },
    h('h3', {}, t('server.gekoppelteMacApps')),
    h('p', { class: 'muted' }, t('server.dieseGeraeteRechnenSelbst')),
    list, whereItRuns());
}

function connectPanel(rerender) {
  const address = h('input', { type: 'text', autocomplete: 'off', spellcheck: 'false', placeholder: 'aegis-pi.tail1234.ts.net' });
  const email = h('input', { type: 'email', autocomplete: 'off' });
  const password = h('input', { type: 'password', autocomplete: 'off' });
  const status = h('div', { class: 'sync-connect-status' });
  const start = h('button', { class: 'btn primary', type: 'button' }, icon('network', 16), t('server.verbindenUndAbgleichen'));
  let timer = null;
  const draw = (job) => {
    start.disabled = job.state === 'laeuft';
    if (job.state === 'laeuft') {
      clear(status, h('div', { class: 'umzug-progress' }, h('p', { class: 'muted small' }, h('span', { class: 'spinner' }), ` ${job.message}`),
        job.progress ? h('div', { class: 'umzug-bar', role: 'progressbar' }, h('i', { style: { width: `${job.progress}%` } })) : null));
    } else if (job.state === 'fehler') {
      clear(status, h('p', { class: 'form-error' }, icon('alert', 14), job.message));
    } else if (job.state === 'fertig') {
      clear(status, h('div', { class: 'umzug-done' },
        h('p', { class: 'ok-line' }, icon('check', 15), h('strong', {}, t('server.mitGekoppelt', { v1: job.server_name || t('server.demPi') }))),
        h('p', { class: 'muted' }, t('server.dieseMacAppHat')),
        h('div', { class: 'row' }, h('button', { class: 'btn primary', type: 'button', onClick: () => window.location.reload() }, t('server.neuAnmelden')))));
    }
  };
  const poll = async () => {
    try {
      const job = await get('/sync/connect');
      draw(job);
      if (job.state === 'laeuft') timer = setTimeout(poll, 400);
    } catch (error) {
      // Nach der Übernahme gilt die alte Anmeldung nicht mehr
      if (error.status === 401) draw({ state: 'fertig' }); else toast(error.message, 'error');
    }
  };
  start.addEventListener('click', async () => {
    try {
      clearTimeout(timer);
      draw(await post('/sync/connect', { address: address.value, email: email.value, password: password.value }));
      timer = setTimeout(poll, 300);
    } catch (error) { toast(error.message, 'error'); }
  });
  return h('section', { class: 'panel glass sync-panel' },
    h('h3', {}, t('server.mitEinemBestehendenPi')),
    h('p', { class: 'muted' }, t('server.laeuftGisSchonAuf')),
    h('div', { class: 'form' },
      field(t('server.adresseDesPi'), address, t('server.tailscaleNameZB')),
      h('div', { class: 'form-row' },
        field(t('server.eMailAdministratorAuf'), email),
        field(t('server.passwort'), password)),
      h('p', { class: 'note' }, icon('info', 14), t('server.dieDatenDieserMac')),
      h('div', { class: 'row' }, start)),
    status);
}

// --- Automatische Updates (Pi) ------------------------------------------------------------------
const UPDATE_STATES = lazy(() => ({
  aktuell: ['ok', 'check', t('server.aufDemNeuestenStand')],
  aktualisiert: ['ok', 'check', t('server.aktualisiert')],
  wartet: ['wait', 'clock', t('server.neueVersionWartet')],
  laeuft: ['busy', 'refresh', t('server.wirdAktualisiert')],
  neu: ['wait', 'clock', t('server.erstePruefungStehtAn')],
  pausiert: ['wait', 'pause', t('server.pausiert')],
  zurueckgerollt: ['warn', 'alert', t('server.updateZurueckgenommen')],
  fehler: ['warn', 'alert', t('server.problem')],
  aus: ['wait', 'pause', t('server.ausgeschaltet')],
}));
const versionLabel = (v) => (v ? `${v.version || '–'}${v.commit ? ` · ${v.commit}` : ''}` : '–');

function updatePanel(state, rerender) {
  const onPi = state.ort === 'server';
  const title = onPi ? t('server.automatischeUpdatesVon', { v1: state.server || t('server.demPi') }) : t('server.automatischeUpdates');
  if (!state.eingerichtet) {
    return h('section', { class: 'panel glass update-panel' },
      h('h3', {}, title),
      h('p', { class: 'muted' }, state.meldung || t('server.nichtEingerichtet')),
      h('p', { class: 'note' }, icon('info', 14), h('span', {}, t('server.einrichtenAufDemPi'), h('code', {}, 'git pull && sudo ./deploy/install.sh'), t('server.imRepoKlonAusfuehren'))));
  }
  const key = state.pausiert && !['laeuft', 'zurueckgerollt', 'fehler'].includes(state.zustand) ? 'pausiert' : state.zustand;
  const [tone, glyph, label] = UPDATE_STATES[key] || UPDATE_STATES.neu;
  const installed = state.installiert || { version: state.version_laufend };
  const available = state.verfuegbar;
  const newer = available && available.commit && installed.commit && available.commit !== installed.commit;
  const last = state.letztes_update;
  const failed = state.zustand === 'zurueckgerollt' ? state.fehlgeschlagen : null;

  const status = h('p', { class: 'muted small update-watch' });
  const check = h('button', { class: 'btn primary', type: 'button', disabled: state.zustand === 'laeuft' || state.angefordert ? true : null },
    icon('refresh', 16), state.angefordert ? t('server.pruefungAngefordert') : t('server.jetztNachUpdatesSuchen'));
  const toggle = h('button', { class: 'btn ghost', type: 'button' }, icon(state.pausiert ? 'play' : 'pause', 16), state.pausiert ? t('server.fortsetzen') : t('server.pausieren'));

  // Nach „Jetzt suchen“: dranbleiben, bis der Server mit der neuen Version zurück ist (er startet dabei kurz neu)
  const watch = (startVersion, startChecked) => {
    let rounds = 0;
    const tick = async () => {
      rounds += 1;
      try {
        const now = await get('/server-update');
        const running = now.version_laufend || (now.installiert || {}).version;
        if (!onPi && running && running !== startVersion) {
          clear(status, icon('check', 14), t('server.aktualisiertAufDieSeite', { running }));
          setTimeout(() => window.location.reload(), 1500);
          return;
        }
        if (now.geprueft_am && now.geprueft_am !== startChecked && now.zustand !== 'laeuft' && !now.angefordert) {
          toast(now.meldung || t('server.geprueft'));
          rerender();
          return;
        }
        clear(status, h('span', { class: 'spinner' }), now.zustand === 'laeuft' ? ` ${now.meldung}` : t('server.suchtNachEinerNeuen'));
      } catch {
        clear(status, h('span', { class: 'spinner' }), t('server.gisStartetGeradeNeu'));
      }
      if (rounds < 120) setTimeout(tick, 3000); else rerender();
    };
    setTimeout(tick, 2000);
  };

  check.addEventListener('click', async () => {
    check.disabled = true;
    try {
      const result = await post('/server-update/pruefen');
      clear(status, h('span', { class: 'spinner' }), t('server.pruefungAngefordertGisSucht'));
      watch(state.version_laufend || installed.version, result.geprueft_am || state.geprueft_am);
    } catch (error) { toast(error.message, 'error'); check.disabled = false; }
  });
  toggle.addEventListener('click', async () => {
    try {
      await post('/server-update/pause', { pausiert: !state.pausiert });
      toast(state.pausiert ? t('server.automatischeUpdatesLaufenWieder') : t('server.automatischeUpdatesSindPausiert'));
    } catch (error) { toast(error.message, 'error'); }
    rerender();
  });

  const history = (state.verlauf || []).slice(0, 6);
  return h('section', { class: 'panel glass update-panel' },
    h('div', { class: 'sync-head' },
      h('span', { class: `sync-dot ${tone === 'ok' ? 'ok' : tone === 'warn' ? 'warn' : 'wait'}` }, tone === 'busy' ? h('span', { class: 'spinner' }) : icon(glyph, 14)),
      h('div', {},
        h('h3', {}, title, h('span', { class: `update-badge ${tone}` }, label)),
        h('p', { class: 'muted small' }, state.meldung || ''))),
    h('dl', { class: 'facts sync-facts' },
      h('dt', {}, t('server.installiert')), h('dd', {}, h('code', {}, versionLabel(installed))),
      newer ? h('dt', {}, t('server.neuesteVersion')) : null,
      newer ? h('dd', {}, h('code', {}, versionLabel(available)), available.zeit ? h('span', { class: 'muted small' }, t('server.veroeffentlicht', { zeit: relTime(available.zeit) })) : null) : null,
      h('dt', {}, t('server.zuletztGeprueft')), h('dd', { title: state.geprueft_am ? dateTime(state.geprueft_am) : '' }, state.geprueft_am ? relTime(state.geprueft_am) : t('server.nochNie')),
      h('dt', {}, t('server.naechstePruefung')), h('dd', {}, state.pausiert ? 'pausiert' : state.naechste_pruefung ? whenLabel(state.naechste_pruefung) : t('server.alleMinuten', { v1: state.intervall_min || 15 })),
      h('dt', {}, t('server.letztesUpdate')), h('dd', {}, last ? `${last.von || '–'} → ${last.auf} · ${relTime(last.am)}` : t('server.nochKeins')),
      h('dt', {}, t('server.quelle')), state.quelle === 'freigabe'
        ? h('dd', {}, t('server.githubNurFreigaben'), h('code', {}, 'v…'), t('server.neueVersionenKommenWenn'))
        : h('dd', {}, t('server.githubZweig'), h('code', {}, state.zweig || 'main'), t('server.jederNeueStandOhne'))),
    failed ? h('p', { class: 'form-error' }, icon('alert', 14), t('server.versionLiessSichNicht', { v1: failed.version || failed.commit, v2: failed.fehler || t('server.unbekannterFehler') })) : null,
    h('div', { class: 'row' }, check, toggle),
    status,
    history.length ? h('ul', { class: 'update-history' }, history.map((item) =>
      h('li', { class: item.art },
        icon(item.art === 'aktualisiert' ? 'check' : 'alert', 14),
        h('span', {}, item.text),
        h('time', { class: 'muted small', title: dateTime(item.am) }, relTime(item.am))))) : null,
    h('dl', { class: 'facts wide' },
      h('dt', {}, t('server.wann')), h('dd', {}, state.quelle === 'freigabe'
        ? t('server.alleMinutenEinBlick', { v1: state.intervall_min || 15 })
        : t('server.alleMinutenEinBlick2', { v1: state.intervall_min || 15 })),
      h('dt', {}, t('server.sicher')), h('dd', {}, t('server.vorDemNeustartWerden')),
      h('dt', {}, t('server.ausfall')), h('dd', {}, t('server.gisIstBeimNeustart'))));
}

// --- Dieses Gerät (Mac/PC): den Stand des Pi holen und selbst bauen --------------------------------------------------
export const DEVICE_STATES = lazy(() => ({
  aktuell: ['ok', 'check', t('server.aufDemStandDes')],
  verfuegbar: ['wait', 'download', t('server.neuerStandAufDem')],
  laedt: ['busy', 'download', t('server.laedtVomPi')],
  baut: ['busy', 'refresh', t('server.bautGerade')],
  bereit: ['wait', 'clock', t('server.gebautWartetAufNeustart')],
  tauscht: ['busy', 'refresh', t('server.startetNeu')],
  fehler: ['warn', 'alert', t('server.problem')],
  unbekannt: ['wait', 'info', t('server.updateUnbekannt')],
}));
/** Ohne Server holt sich das Gerät den Stand direkt von GitHub – dann heißen einige Zustände anders. */
const DIRECT_STATES = lazy(() => ({
  aktuell: ['ok', 'check', t('server.neuesterStand')],
  verfuegbar: ['wait', 'download', t('server.neuerStandAufGithub')],
  laedt: ['busy', 'download', t('server.laedtVonGithub')],
}));
const deviceState = (state) => (state.quelle === 'github' && DIRECT_STATES[state.zustand]) || DEVICE_STATES[state.zustand] || DEVICE_STATES.aktuell;
const shortStand = (commit) => (commit || '').slice(0, 7);

/** „Jetzt aktualisieren“ / „Jetzt neu starten“ – im Bereich Updates und im Hinweis oben. */
export function deviceAction(state, done) {
  const release = state.freigabe;
  const canStart = ['verfuegbar', 'bereit', 'fehler'].includes(state.zustand) && release;
  const button = h('button', { class: 'btn primary', type: 'button', disabled: canStart ? null : true },
    icon(state.zustand === 'bereit' ? 'refresh' : 'download', 16),
    state.zustand === 'bereit' ? t('server.jetztNeuStarten') : state.zustand === 'fehler' ? t('server.nochEinmalVersuchen') : t('server.jetztAktualisieren'));
  button.addEventListener('click', async () => {
    button.disabled = true;
    try {
      const result = await post('/server-update/geraet/jetzt');
      toast(result.meldung || t('server.gestartet'));
    } catch (error) { toast(error.message, 'error'); }
    done?.();
  });
  return button;
}

function devicePanel(state, rerender) {
  const name = state.geraet === 'windows' ? t('server.diesemPC') : t('server.diesemMac');
  const direct = state.quelle === 'github';
  const [tone, glyph, label] = deviceState(state);
  const release = state.freigabe;
  const failed = state.fehlgeschlagen;
  const here = shortStand(state.stand_hier);
  const now = deviceAction(state, rerender);
  const check = h('button', { class: 'btn ghost', type: 'button' }, icon('refresh', 16), direct ? t('server.jetztNachsehen') : t('server.beimPiNachsehen'));
  check.addEventListener('click', async () => {
    check.disabled = true;
    await get('/server-update/geraet?frisch=1').catch((error) => toast(error.message, 'error'));
    rerender();
  });
  const mode = h('select', { 'aria-label': t('server.modus') },
    h('option', { value: 'automatisch', selected: state.modus === 'automatisch' ? true : null }, t('server.automatischSobaldNichtsLaeuft')),
    h('option', { value: 'von_hand', selected: state.modus === 'von_hand' ? true : null }, t('server.nurAufKnopfdruck')));
  mode.addEventListener('change', async () => {
    try { await post('/server-update/geraet/modus', { modus: mode.value }); toast(t('server.gespeichert')); } catch (error) { toast(error.message, 'error'); }
  });
  // Solange gebaut wird, alle paar Sekunden nachsehen – der Bau läuft im Hintergrund weiter
  if (['laedt', 'baut', 'tauscht'].includes(state.zustand)) setTimeout(() => { if (document.body.contains(now)) rerender(); }, 8000);
  const history = (state.verlauf || []).slice(0, 5);
  return h('section', { class: 'panel glass update-panel device-update' },
    h('div', { class: 'sync-head' },
      h('span', { class: `sync-dot ${tone === 'ok' ? 'ok' : tone === 'warn' ? 'warn' : 'wait'}` }, tone === 'busy' ? h('span', { class: 'spinner' }) : icon(glyph, 14)),
      h('div', {},
        h('h3', {}, t('server.updatesAuf', { name }), h('span', { class: `update-badge ${tone}` }, label)),
        h('p', { class: 'muted small' }, state.meldung || ''))),
    h('dl', { class: 'facts sync-facts' },
      h('dt', {}, t('server.laeuftHier')), h('dd', {}, here ? h('code', {}, t('server.stand2', { here })) : h('span', { class: 'muted' }, t('server.standUnbekanntAeltereApp')), h('span', { class: 'muted small' }, t('server.version', { v1: state.version_hier || '–' }))),
      h('dt', {}, direct ? t('server.standAufGithub') : t('server.standAufDemPi')), h('dd', {}, release
        ? [h('code', {}, t('server.stand3', { v1: release.stand || shortStand(release.commit) })), h('span', { class: 'muted small' }, t('server.version2', { v1: release.zeit ? t('server.von', { zeit: relTime(release.zeit) }) : '', v2: release.version || '–' }))]
        : t('server.nochKeiner')),
      h('dt', {}, t('server.zuletztGeprueft')), h('dd', { title: state.geprueft_am ? dateTime(state.geprueft_am) : '' }, state.geprueft_am ? relTime(state.geprueft_am) : t('server.nochNie')),
      h('dt', {}, t('server.neuStarten')), h('dd', {}, mode)),
    failed && state.zustand === 'fehler' ? h('p', { class: 'form-error' }, icon('alert', 14), t('server.stand4', { v1: shortStand(failed.commit) || failed.version || '', fehler: failed.fehler, v3: state.naechster_versuch
      ? t('server.gisVersuchtEsVon', { v1: state.naechster_versuch * 1000 <= Date.now() ? t('server.soon') : t('server.umUhr', { v1: new Date(state.naechster_versuch * 1000).toLocaleTimeString(locale(), { hour: '2-digit', minute: '2-digit' }) }), v2: (failed.versuche || 1) + 1 })
      : t('server.imModusNurAuf') })) : null,
    state.geraet === 'windows' ? h('ul', { class: 'update-guards' },
      h('li', { class: state.ohne_nachfrage ? 'ok' : 'warn' }, icon(state.ohne_nachfrage ? 'check' : 'alert', 14),
        state.ohne_nachfrage ? t('server.updatesOhneNachfrageEingerichtet')
          : t('server.updatesOhneNachfrageNoch')),
      h('li', { class: state.auch_geschlossen ? 'ok' : 'warn' }, icon(state.auch_geschlossen ? 'check' : 'alert', 14),
        state.auch_geschlossen ? t('server.auchBeiGeschlossenerApp')
          : t('server.auchBeiGeschlossenerApp2'))) : null,
    h('div', { class: 'row' }, now, check),
    history.length ? h('ul', { class: 'update-history' }, history.map((item) =>
      h('li', { class: item.art === 'fehler' ? 'fehler' : 'aktualisiert' },
        icon(item.art === 'fehler' ? 'alert' : 'check', 14),
        h('span', {}, item.text),
        h('time', { class: 'muted small', title: dateTime(item.am) }, relTime(item.am))))) : null,
    h('dl', { class: 'facts wide' },
      h('dt', {}, t('server.wie')), h('dd', {}, t(direct ? 'server.ohneServerVonGithub' : 'server.derPiHoltSich', { v1: state.geraet === 'windows' ? t('server.derPC') : t('server.derMac') })),
      h('dt', {}, t('server.wann')), h('dd', {}, t('server.gisLaeuftWaehrendDes')),
      h('dt', {}, t('server.sicher')), h('dd', {}, state.geraet === 'windows'
        ? t('server.scheitertEtwasBleibtDie')
        : t('server.dieBisherigeAppBleibt'))));
}

/** Wie Updates laufen: GitHub → Pi → Mac und PC, ohne Server GitHub → Mac und PC. Das eigene Gerät ist hervorgehoben. */
function flowPanel(where, direct) {
  const steps = [
    ['github', 'upload', t('server.githubZweigMain'), t('server.aenderungenSammelnSichHier')],
    direct ? null : ['pi', 'server', t('server.raspberryPi'), t('server.holtSichAlle15')],
    ['geraete', 'download', t('server.macUndPC'), direct ? t('server.holenDenStandSelbst') : t('server.sehenDenNeuenStand')],
  ].filter(Boolean);
  return h('section', { class: 'panel glass update-flow' },
    h('h3', {}, t('server.soKommenUpdates')),
    h('ol', { class: 'update-flow-steps' }, steps.map(([id, glyph, title, text]) =>
      h('li', { class: id === where ? 'here' : '' },
        h('span', { class: 'step-icon' }, icon(glyph, 18)),
        h('div', {}, h('strong', {}, title, id === where ? h('span', { class: 'update-badge ok' }, t('server.diesesGeraet')) : null), h('p', { class: 'muted small' }, text))))));
}

/** Einstellungen → Updates: eigener Bereich auf Mac, PC und Pi. */
export async function renderUpdatesTab(content) {
  const [sync, updates, device] = await Promise.all([get('/sync').catch(() => ({})), loadUpdates(), loadDevice()]);
  const rerender = () => { clear(content); renderUpdatesTab(content).catch((error) => toast(error.message, 'error')); };
  const where = device ? 'geraete' : sync.client ? '' : 'pi';
  content.append(...[
    device ? devicePanel(device, rerender) : null,
    // Without a server there is nothing to set up "on the Pi"
    updates && (updates.eingerichtet || device?.quelle !== 'github') ? updatePanel(updates, rerender) : null,
    flowPanel(where, device?.quelle === 'github'),
  ].filter(Boolean));
}

/** Für den Hinweis oben: nur auf Mac/PC und nur, wenn es etwas zu tun gibt. */
export async function loadDeviceUpdate() {
  return loadDevice();
}

function updatesHint(device, updates) {
  const [tone, , label] = device ? deviceState(device) : [updates?.zustand === 'fehler' || updates?.zustand === 'zurueckgerollt' ? 'warn' : 'ok', '', updates ? (UPDATE_STATES[updates.zustand] || UPDATE_STATES.neu)[2] : ''];
  return h('section', { class: 'panel glass' },
    h('h3', {}, t('server.updates'), label ? h('span', { class: `update-badge ${tone}` }, label) : null),
    h('p', { class: 'muted' }, t('server.wieSichPiMac')),
    h('div', { class: 'row' }, h('a', { class: 'btn', href: '#/einstellungen?tab=updates' }, icon('refresh', 16), t('server.zuDenUpdates'))));
}

async function loadDevice() {
  try { const state = await get('/server-update/geraet'); return state.zustaendig ? state : null; } catch { return null; }
}

async function loadUpdates() {
  try { return await get('/server-update'); } catch { return null; }
}

export async function renderServerTab(content) {
  const [info, sync, updates, device] = await Promise.all([get('/migration'), get('/sync'), loadUpdates(), loadDevice()]);
  if (sync.client) {
    const rerender = () => { clear(content); renderServerTab(content).catch((error) => toast(error.message, 'error')); };
    content.append(...[clientPanel(sync, rerender), updatesHint(device), securityPanel()].filter(Boolean));
    return;
  }
  const isDesktop = info.mode === 'desktop' || Boolean(desktop());
  const connected = desktop()?.server || '';
  const status = h('div', { class: 'umzug-status' });
  const address = h('input', { type: 'text', autocomplete: 'off', spellcheck: 'false', placeholder: 'aegis-pi.tail1234.ts.net', value: info.push.server_url || '' });
  const code = h('input', { type: 'text', autocomplete: 'off', spellcheck: 'false', class: 'mono', placeholder: 'XXXX-XXXX-XXXX-XXXX-XXXX', maxlength: 29 });
  const start = h('button', { class: 'btn primary', type: 'button' }, icon('upload', 16), t('server.datenUebertragen'));
  const keepSync = h('input', { type: 'checkbox', checked: isDesktop ? true : null });
  let timer = null;
  let last = info.push;
  const rerenderAll = () => { clearTimeout(timer); clear(content); renderServerTab(content).catch((error) => toast(error.message, 'error')); };
  // Nach einem Fehler: Sobald Adresse oder Code geändert werden, verschwindet die alte Meldung
  const reset = () => { if (last?.state === 'fehler') { last = null; clear(status); } };
  address.addEventListener('input', reset);
  code.addEventListener('input', reset);

  function drawStatus(state) {
    last = state;
    if (!state || state.state === 'bereit') { clear(status); return; }
    const current = STEPS.findIndex(([id]) => id === state.step);
    const done = state.state === 'fertig';
    const percent = state.total ? Math.round((100 * state.sent) / state.total) : 0;
    const steps = h('ol', { class: 'umzug-steps' }, STEPS.map(([id, label], index) => {
      const cls = done || index < current ? 'done' : index === current ? (state.state === 'fehler' ? 'failed' : 'active') : '';
      return h('li', { class: cls },
        h('span', { class: 'dot' }, cls === 'done' ? icon('check', 12) : cls === 'failed' ? icon('x', 12) : cls === 'active' ? h('span', { class: 'spinner' }) : null),
        h('span', {}, label, id === 'senden' && state.total ? h('small', { class: 'muted' }, t('server.sentOfTotal', { sent: bytes(state.sent), total: bytes(state.total) })) : null));
    }));
    const bar = state.state === 'laeuft' && state.step === 'senden'
      ? h('div', { class: 'umzug-bar', role: 'progressbar', 'aria-valuenow': String(percent) }, h('i', { style: { width: `${percent}%` } })) : null;
    let result = null;
    if (state.state === 'fehler') {
      result = h('p', { class: 'form-error' }, icon('alert', 14), state.message);
    } else if (done) {
      const bridge = desktop();
      result = h('div', { class: 'umzug-done' },
        h('p', { class: 'ok-line' }, icon('check', 15), h('strong', {}, t('server.alleDatenSindAuf', { v1: state.server_name || t('server.demServer') }))),
        state.paired ? h('p', { class: 'note ok' }, icon('refresh', 14), h('span', {}, h('strong', {}, t('server.abgleichEingerichtet')), t('server.dieseMacAppRechnet2'))) : null,
        state.pair_requested && !state.paired ? h('p', { class: 'note' }, icon('info', 14), t('server.derServerUnterstuetztDen')) : null,
        state.summary ? h('p', { class: 'muted' }, t('server.mitUndAufDem', { count: count(state.summary.users, t('server.konto'), t('server.konten')), count2: count(state.summary.knowledge_bases, t('server.wissensdatenbank'), t('server.wissensdatenbanken')), count3: count(state.summary.documents, t('server.dokument'), t('server.dokumenten')), count4: count(state.summary.conversations, t('server.gespraech'), t('server.gespraechen')) })) : null,
        state.certificate_verified === false ? h('p', { class: 'note' }, icon('info', 14), t('server.dasZertifikatDesServers')) : null,
        state.paired
          ? h('p', { class: 'note' }, icon('server', 14), h('span', {}, t('server.iphone'), h('code', {}, state.server_url), t('server.inSafariOeffnenUnd')))
          : bridge?.setServer
            ? h('div', { class: 'row' }, h('button', { class: 'btn primary', type: 'button', onClick: () => bridge.setServer(state.server_url) }, icon('server', 16), t('server.macAppJetztMit')))
            : h('p', { class: 'note' }, icon('server', 14), h('span', {}, t('server.jetztAufJedemGeraet'), h('code', {}, state.server_url), t('server.inSafariOeffnenUnd'))),
        state.paired ? h('div', { class: 'row' }, h('button', { class: 'btn primary', type: 'button', onClick: () => { clear(content); renderServerTab(content); } }, icon('refresh', 16), t('server.abgleichAnsehen'))) : null);
    }
    clear(status, h('div', { class: 'umzug-progress' }, steps, bar, state.state === 'laeuft' ? h('p', { class: 'muted small' }, state.message) : null), result);
    start.disabled = state.state === 'laeuft';
  }

  async function poll() {
    try {
      const state = await get('/migration/push');
      drawStatus(state);
      if (state.state === 'laeuft') timer = setTimeout(poll, 500);
    } catch (error) { toast(error.message, 'error'); }
  }

  start.addEventListener('click', async () => {
    try {
      clearTimeout(timer);
      drawStatus(await post('/migration/push', { address: address.value, code: code.value, sync: keepSync.checked }));
      timer = setTimeout(poll, 300);
    } catch (error) { toast(error.message, 'error'); }
  });

  content.append(...[
    updates && updates.eingerichtet ? updatesHint(null, updates) : null,
    sync.devices.length ? devicesPanel(sync, rerenderAll) : null,
    h('section', { class: 'panel glass' },
      h('h3', {}, isDesktop ? t('server.aufDenRaspberryPi') : t('server.datenAufEinenAnderen')),
      h('p', { class: 'muted' }, isDesktop
        ? t('server.derPiWirdZum')
        : t('server.uebertraegtAlleKontenEinstellungen')),
      h('ol', { class: 'howto' },
        h('li', {}, t('server.aufDemPiInstallieren'), h('code', {}, 'sudo ./deploy/install.sh --tailscale')),
        h('li', {}, t('server.amEndeZeigtDer')),
        h('li', {}, t('server.beidesHierEintragenUnd'))),
      connected ? h('p', { class: 'note' }, icon('check', 14), h('span', {}, t('server.dieseMacAppIst'), h('code', {}, connected), t('server.connectedEnd'))) : null,
      h('div', { class: 'form' },
        h('div', { class: 'form-row' },
          field(t('server.adresseDesServers'), address, t('server.tailscaleNameEmpfohlenOder')),
          field(t('server.uebernahmeCode'), code, t('server.stehtAmEndeDer'))),
        h('label', { class: 'check-row' }, keepSync, h('span', {}, t('server.danachWeiterAbgleichen'),
          h('small', {}, t('server.dieMacAppRechnet')))),
        h('div', { class: 'row' }, start)),
      status,
      h('p', { class: 'note' }, icon('shield', 14), t('server.endeZuEndeVerschluesselt'))),
    h('section', { class: 'panel glass' }, h('h3', {}, t('server.wasUebertragenWird')), summaryFacts(info.summary),
      h('p', { class: 'muted small' }, t('server.anmeldungenAufDiesemGeraet'))),
    isDesktop && sync.role === 'aus' ? connectPanel(rerenderAll) : null,
    securityPanel()].filter(Boolean));

  if (info.push.state && info.push.state !== 'bereit') {
    drawStatus(info.push);
    if (info.push.state === 'laeuft') timer = setTimeout(poll, 500);
  }
}

function securityPanel() {
  return h('section', { class: 'panel glass' }, h('h3', {}, t('server.sicherheitImTailscaleNetz')),
    h('dl', { class: 'facts wide' },
      h('dt', {}, t('server.erreichbarkeit')), h('dd', {}, t('server.mitTailscaleNurAus')),
      h('dt', {}, t('server.verbindung')), h('dd', {}, t('server.wireguardVerschluesseltDurchTailscale')),
      h('dt', {}, t('server.anmeldung')), h('dd', {}, t('server.jedesGeraetMeldetSich')),
      h('dt', {}, t('server.abgleich')), h('dd', {}, t('server.nurGekoppelteMacApps')),
      h('dt', {}, t('server.datenAufDemPi')), h('dd', {}, t('server.sqlcipherMitAES256'))));
}
